"""In-process skill pipelines built on cliver-core's ``SkillPipeline``.

Aura remains the deterministic orchestrator: it snapshots a Markdown
template, executes each step as an isolated skill run through cliver-core,
persists artifacts, and owns Git/Gitea side effects. No provider SDK is
used directly here; model access goes through the cliver binding.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from cliver_core import (
    SAFE_ENV_VARS,
    AgentCore,
    CLIverTool,
    ExecutionPolicy,
    FailurePolicy,
    ModelBindings,
    PipelineStep,
    Skill,
    SkillManager,
    SkillPipeline,
)
from cliver_core.events import (
    InferenceEvent,
    InferenceEventType,
    PipelineEvent,
    PipelineEventType,
    ToolEvent,
)
from cliver_core.mcp import MCPClient
from cliver_core.pipeline import PipelineContext, StepOutput
from cliver_core.tools import discover_builtin_tools
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from aura.db import SessionLocal
from aura.models import (
    AgentRun,
    Artifact,
    McpServer,
    PipelineRun,
    PipelineTemplate,
    Project,
    Requirement,
    RequirementVersion,
    StageRun,
    new_id,
    utcnow,
)
from aura.services.git_workspace import GitWorkspace
from aura.services.llm_binding import CliverConfigError, resolve_cliver_binding
from aura.services.mcp_service import build_mcp_config
from aura.services.pipeline import _semaphore
from aura.services.pipeline_templates import (
    MCP_NAME_RE,
    ParsedTemplate,
    TemplateError,
    TemplateStep,
    parse_template,
    render_deliverable,
    validate_skills,
)
from aura.services.pricing import model_usage_cost, prices_from_runtime
from aura.services.run_events import RunEventRecorder
from aura.services.settings_service import SettingsService
from aura.services.skills_service import SkillsService

logger = logging.getLogger(__name__)


class StepOutputError(RuntimeError):
    """A skill step returned no usable text."""


class BudgetExceeded(RuntimeError):
    """The per-run budget cap is already reached."""


class SkillPipelineError(ValueError):
    """The skill pipeline cannot start or continue; the API maps this to 400."""

    status_code = 400


class SkillPipelineNotFound(SkillPipelineError):
    """A requirement, project, or template does not exist."""

    status_code = 404


class SkillPipelineConflict(SkillPipelineError):
    """A run is already active or the requirement is terminal."""

    status_code = 409


PRIOR_RESULT_LIMIT = 20_000
TRUNCATION_MARKER = "\n\n[truncated; full text is in the artifact]"
READ_ONLY_TOOL_NAMES = frozenset({"Read", "LS", "Grep", "WebFetch"})
_PIPELINE_FORBIDDEN_DATA = frozenset(
    {"args", "result", "messages", "prompt", "prompts", "input", "content", "image", "images", "request"}
)


def build_base_input(
    *,
    template_name: str,
    project_name: str,
    project_slug: str,
    requirement_key: str,
    requirement_title: str,
    idea: str,
    step_title: str,
    deliverable: str,
) -> str:
    """Compose the document every step starts from."""
    return (
        f"# Pipeline: {template_name}\n"
        f"Project: {project_name} ({project_slug})\n"
        f"Requirement: {requirement_key} - {requirement_title}\n"
        f"Step: {step_title}\n"
        f"Deliverable: {deliverable}\n\n"
        "# Original idea\n"
        f"{idea.strip()}\n\n"
        "Write the complete deliverable as your final response. Do not create or modify\n"
        "files; Aura writes your response to the deliverable path. Base your analysis on\n"
        "the original idea and the previous results. Cite sources and state confidence\n"
        "where data is estimated.\n"
    )


def build_step_input(base: str, prior: Sequence[tuple[str, str, str]]) -> str:
    """Append prior step results, each capped, in template order."""
    if not prior:
        return base
    sections = [base.rstrip(), "", "# Previous results", ""]
    for title, name, content in prior:
        rendered = (
            content
            if len(content) <= PRIOR_RESULT_LIMIT
            else content[:PRIOR_RESULT_LIMIT] + TRUNCATION_MARKER
        )
        sections.extend([f"## {title} ({name})", rendered, ""])
    return "\n".join(sections)


def normalize_content(content: str | list[dict] | None) -> str:
    """Reduce cliver's content to text; never persist non-text payloads."""
    if isinstance(content, str):
        if not content.strip():
            raise StepOutputError("The model returned empty output.")
        return content
    if isinstance(content, list):
        parts = [
            block.get("text") or ""
            for block in content
            if isinstance(block, dict) and block.get("type") == "text"
        ]
        text = "\n".join(part for part in parts if part)
        if not text.strip():
            raise StepOutputError("The model returned non-text output.")
        return text
    raise StepOutputError("The model returned non-text output.")


def builtin_tools_for(mode: str) -> list[CLIverTool]:
    """Map a template's ``tools`` flag to cliver built-in tools."""
    tools = discover_builtin_tools()
    if mode == "all":
        return tools
    if mode == "none":
        return []
    if mode == "read-only":
        return [tool for tool in tools if tool.name in READ_ONLY_TOOL_NAMES]
    raise ValueError("Template tools mode must be one of: read-only, all, none.")


def parse_mcp_reference(value: str) -> tuple[str, list[str]]:
    """Parse ``mcp`` as ``none``, ``all``, or a comma-separated name list."""
    text = (value or "").strip()
    if text == "none":
        return "none", []
    if text == "all":
        return "all", []
    names: list[str] = []
    for token in text.split(","):
        name = token.strip()
        if not name or not MCP_NAME_RE.fullmatch(name) or name in {"none", "all"}:
            raise ValueError(
                "Template mcp must be 'none', 'all', or a comma-separated list of server names."
            )
        if name not in names:
            names.append(name)
    return "named", names


def cliver_mcp_configs(
    entries: dict[str, dict[str, Any]],
    warnings: list[str],
    *,
    cwd: Path | None = None,
    strict: bool = False,
) -> dict[str, dict[str, Any]]:
    """Translate Aura MCP entries into cliver-core server configs.

    Warnings and errors name the server only; configured env, headers, and
    URLs are never echoed, so secrets cannot leak into logs or the UI.
    """
    configs: dict[str, dict[str, Any]] = {}
    for name, entry in entries.items():
        server_type = str(entry.get("type") or "stdio").lower()
        if server_type == "stdio":
            command = entry.get("command")
            if not command:
                _mcp_problem(f"MCP server '{name}' has no command.", warnings, strict)
                continue
            config: dict[str, Any] = {
                "transport": "stdio",
                "command": str(command),
                "args": [str(arg) for arg in entry.get("args") or ()],
            }
            env = entry.get("env") or {}
            if env:
                merged = {key: os.environ[key] for key in SAFE_ENV_VARS if key in os.environ}
                merged.update({str(key): str(value) for key, value in env.items()})
                config["env"] = merged
            if cwd is not None:
                config["cwd"] = str(cwd)
            configs[name] = config
            continue
        if server_type in {"http", "streamable-http"}:
            url = entry.get("url")
            if not url:
                _mcp_problem(f"MCP server '{name}' has no URL.", warnings, strict)
                continue
            config = {"transport": "streamable-http", "url": str(url)}
            headers = entry.get("headers") or {}
            if headers:
                config["headers"] = {str(key): str(value) for key, value in headers.items()}
            configs[name] = config
            continue
        if server_type == "sse":
            _mcp_problem(
                f"MCP server '{name}' uses SSE, which skill pipelines do not support. "
                "Use stdio or streamable HTTP.",
                warnings,
                strict,
            )
            continue
        _mcp_problem(
            f"MCP server '{name}' uses unsupported transport '{server_type}'.",
            warnings,
            strict,
        )
    return configs


def map_usage(model: str, usage: Any) -> dict[str, dict[str, int]] | None:
    """Map cliver's usage to Aura's camelCase ``model_usage`` shape."""
    if usage is None:
        return None

    def value(key: str) -> int:
        raw = usage.get(key) if isinstance(usage, Mapping) else getattr(usage, key, None)
        return int(raw or 0)

    return {
        model: {
            "inputTokens": value("input_tokens"),
            "outputTokens": value("output_tokens"),
            "cacheReadInputTokens": value("cache_read_input_tokens"),
            "cacheCreationInputTokens": 0,
        }
    }


def step_cost(
    model: str,
    usage: Any,
    prices: Mapping[str, Mapping[str, float]],
) -> tuple[float, bool]:
    """Return ``(cost, unpriced)`` for one step.

    An absent usage or a model without a price row charges zero and marks the
    step unpriced, so the budget cap is under-counted rather than blocking.
    """
    model_usage = map_usage(model, usage)
    if model_usage is None:
        return 0.0, True
    cost = model_usage_cost(model, model_usage[model], prices)
    if cost is None:
        return 0.0, True
    return float(cost), False


def should_block_for_budget(total_cost: float, max_budget_usd: float) -> bool:
    """A non-positive cap is uncapped."""
    return max_budget_usd > 0 and total_cost >= max_budget_usd


def redact_secrets(text: str, secrets: Iterable[str]) -> str:
    """Replace known secret values, longest first, without logging them."""
    if not text:
        return text
    for secret in sorted({value for value in secrets if value}, key=len, reverse=True):
        text = text.replace(secret, "***")
    return text


def is_pipeline_event(event: Any) -> bool:
    return isinstance(event, PipelineEvent)


def event_payload(event: Any, *, secrets: Iterable[str] = ()) -> dict[str, Any]:
    """Serialize a cliver event for persistence without payload bodies.

    Tool args/results, prompts, message lists, image data, and MCP configs
    never reach the database. Error strings are redacted.
    """
    secret_values = tuple(secrets)
    if isinstance(event, PipelineEvent):
        payload: dict[str, Any] = {"type": event.event.value}
        if event.step_name is not None:
            payload["step"] = event.step_name
        if event.step_index is not None:
            payload["step_index"] = event.step_index
        if event.duration_ms is not None:
            payload["duration_ms"] = event.duration_ms
        for key, value in (event.data or {}).items():
            if key not in _PIPELINE_FORBIDDEN_DATA:
                payload[key] = value
        if event.error:
            payload["error"] = redact_secrets(event.error, secret_values)
        return payload
    if isinstance(event, ToolEvent):
        payload = {
            "type": event.event.value,
            "tool_name": event.tool_name,
            "tool_call_id": event.tool_call_id,
            "result_chars": len(event.result or ""),
        }
        if event.duration_ms is not None:
            payload["duration_ms"] = event.duration_ms
        if event.error:
            payload["error"] = redact_secrets(event.error, secret_values)
        return payload
    if isinstance(event, InferenceEvent):
        payload = {
            "type": event.event.value,
            "model": event.model,
            "provider": event.provider,
        }
        error = (event.data or {}).get("error")
        if isinstance(error, str) and error:
            payload["error"] = redact_secrets(error, secret_values)
        return payload
    enum = getattr(event, "event", None)
    return {"type": str(getattr(enum, "value", "event"))}


def _mcp_problem(message: str, warnings: list[str], strict: bool) -> None:
    if strict:
        raise ValueError(message)
    warnings.append(message)


def budget_error(step_name: str, total_cost: float, max_budget_usd: float) -> str | None:
    """The pre-step budget refusal, or ``None`` when the step may run."""
    if not should_block_for_budget(total_cost, max_budget_usd):
        return None
    return (
        f"Max budget of ${max_budget_usd:g} reached before step '{step_name}'; "
        "remaining steps skipped."
    )


def overshot_budget(total_cost: float, max_budget_usd: float) -> bool:
    """A final step may cross the cap; the report must not be committed."""
    return max_budget_usd > 0 and total_cost > max_budget_usd


def apply_success(pipeline: Any, requirement: Any, template: ParsedTemplate) -> None:
    """Apply the terminal success state shared by execution and tests."""
    pipeline.status = "done"
    pipeline.current_stage = template.steps[-1].name
    pipeline.finished_at = utcnow()
    requirement.status = template.result_status


def build_pipeline_steps(
    *,
    template: ParsedTemplate,
    skills: Mapping[str, Skill],
    project_name: str,
    project_slug: str,
    requirement_key: str,
    requirement_title: str,
    idea: str,
) -> list[PipelineStep]:
    """Build cliver steps whose input builders compose prior results.

    A runner is attached later by the executor, so this function stays pure
    and testable without an agent or database.
    """
    titles = {step.name: step.title for step in template.steps}
    steps: list[PipelineStep] = []
    for spec in template.steps:
        deliverable = render_deliverable(spec.deliverable, requirement_key)

        def input_builder(
            context: PipelineContext,
            spec: TemplateStep = spec,
            deliverable: str = deliverable,
        ) -> str:
            base = build_base_input(
                template_name=template.name,
                project_name=project_name,
                project_slug=project_slug,
                requirement_key=requirement_key,
                requirement_title=requirement_title,
                idea=idea,
                step_title=spec.title,
                deliverable=deliverable,
            )
            prior = [
                (titles[result.name], result.name, result.content)
                for result in context.results
                if result.error is None and result.name in titles
            ]
            return build_step_input(base, prior)

        steps.append(
            PipelineStep(
                name=spec.name,
                skill=skills[spec.skill],
                input_builder=input_builder,
                on_failure=FailurePolicy.STOP,
            )
        )
    return steps


def attach_runners(
    steps: Sequence[PipelineStep],
    factory: Callable[[str], Any],
) -> list[PipelineStep]:
    """Copy frozen cliver steps and attach the runner selected by step name."""
    return [replace(step, runner=factory(step.name)) for step in steps]


async def invoke_agent_step(
    *,
    agent: AgentCore,
    skill: Skill,
    step_input: str,
    policy: ExecutionPolicy,
    emit: Any,
    plan: RunPlan,
    total_cost: float,
    step_name: str,
) -> Any:
    """Run one skill under the shared concurrency cap and the run budget."""
    refusal = budget_error(step_name, total_cost, plan.max_budget_usd)
    if refusal is not None:
        raise BudgetExceeded(refusal)
    async with _semaphore(plan.max_concurrent_runs):
        async with asyncio.timeout(plan.agent_timeout_seconds):
            return await agent.run_skill(
                skill,
                step_input,
                execution_policy=policy,
                on_event=emit,
            )


@dataclass(frozen=True)
class RunPlan:
    """Everything a scheduled run needs, snapshotted at start."""

    template: ParsedTemplate
    skills: dict[str, Skill]
    manager: SkillManager
    binding: Any
    tools: list[CLIverTool]
    mcp_configs: dict[str, dict[str, Any]]
    mcp_named: tuple[str, ...]
    runtime: Mapping[str, Any]
    prices: dict[str, dict[str, float]]
    max_budget_usd: float
    max_concurrent_runs: int
    agent_timeout_seconds: int
    idea: str
    secrets: tuple[str, ...]


@dataclass
class _RunState:
    current_step: str | None = None
    agent_run_ids: dict[str, str] = field(default_factory=dict)
    recorders: dict[str, RunEventRecorder] = field(default_factory=dict)
    last_error: str | None = None
    total_cost: float = 0.0
    unpriced_steps: set[str] = field(default_factory=set)


class SkillPipelineService:
    """Start, execute, and cancel in-process cliver skill pipelines."""

    def __init__(
        self,
        git: GitWorkspace | None = None,
        skills: SkillsService | None = None,
        session_factory: Callable[[], Any] | None = None,
    ) -> None:
        self.git = git or GitWorkspace()
        self.skills = skills or SkillsService()
        # Injectable so state-transition tests do not need Postgres.
        self.session_factory = session_factory or SessionLocal
        self._tasks: dict[str, asyncio.Task] = {}

    async def start(
        self,
        session: AsyncSession,
        requirement_id: str,
        template_name: str,
    ) -> PipelineRun:
        requirement = await session.get(Requirement, requirement_id)
        if requirement is None:
            raise SkillPipelineNotFound("Requirement not found")
        project = await session.get(Project, requirement.project_id)
        if project is None:
            raise SkillPipelineNotFound("Project not found")
        if requirement.status == "done":
            raise SkillPipelineConflict(
                "Requirement is already delivered. Create a new requirement for follow-up work."
            )
        active = (
            await session.execute(
                select(PipelineRun).where(
                    PipelineRun.requirement_id == requirement.id,
                    PipelineRun.status.in_(["queued", "running", "awaiting_merge"]),
                )
            )
        ).scalar_one_or_none()
        if active is not None:
            raise SkillPipelineConflict("A pipeline is already running for this requirement")

        idea = await self._latest_idea(session, requirement)
        if not idea.strip():
            raise SkillPipelineError("Requirement is empty. Add an idea before starting a pipeline.")

        row = (
            await session.execute(select(PipelineTemplate).where(PipelineTemplate.name == template_name))
        ).scalar_one_or_none()
        if row is None:
            raise SkillPipelineNotFound("Pipeline template not found")
        try:
            template = parse_template(row.content)
        except TemplateError as exc:
            raise SkillPipelineError(str(exc)) from exc

        runtime = await SettingsService.effective_raw(session)
        try:
            binding = resolve_cliver_binding(runtime)
        except CliverConfigError as exc:
            raise SkillPipelineError(str(exc)) from exc

        infos = await self.skills.list(session)
        enabled = {info.name for info in infos if info.enabled}
        try:
            validate_skills(template, enabled)
        except TemplateError as exc:
            raise SkillPipelineError(str(exc)) from exc
        manager = SkillManager(
            sources=[
                str(self.skills.root),
                str(self.skills.user_root),
                str(self.skills.project_root),
            ]
        )
        loaded: dict[str, Skill] = {}
        for name in dict.fromkeys(step.skill for step in template.steps):
            skill = manager.get_skill(name)
            if skill is None:
                raise SkillPipelineError(
                    f"Skill not available: {name}. Install or enable it in Skills."
                )
            loaded[name] = skill

        try:
            tools = builtin_tools_for(template.tools)
        except ValueError as exc:
            raise SkillPipelineError(str(exc)) from exc

        pipeline_id = new_id()
        workspace = self.git.path_for(pipeline_id)
        try:
            mcp_configs, mcp_named, mcp_secrets, mcp_warnings = await self._resolve_mcp(
                session, template, runtime, workspace
            )
        except ValueError as exc:
            raise SkillPipelineError(str(exc)) from exc
        for warning in mcp_warnings:
            logger.warning(warning)

        secrets = tuple(
            dict.fromkeys(
                value
                for value in (
                    binding.api_key,
                    str(runtime.get("gitea_token") or ""),
                    str(runtime.get("gitea_password") or ""),
                    str(runtime.get("anthropic_auth_token") or ""),
                    str(runtime.get("cliver_api_key") or ""),
                    str(runtime.get("ragflow_api_key") or ""),
                    *mcp_secrets,
                )
                if value
            )
        )
        plan = RunPlan(
            template=template,
            skills=loaded,
            manager=manager,
            binding=binding,
            tools=tools,
            mcp_configs=mcp_configs,
            mcp_named=mcp_named,
            runtime=dict(runtime),
            prices=prices_from_runtime(runtime),
            max_budget_usd=_non_negative_float(runtime.get("max_budget_usd"), 10.0),
            max_concurrent_runs=_positive_int(runtime.get("max_concurrent_runs"), 3),
            agent_timeout_seconds=_positive_int(runtime.get("agent_timeout_seconds"), 3600),
            idea=idea,
            secrets=secrets,
        )

        pipeline = PipelineRun(
            id=pipeline_id,
            project_id=project.id,
            requirement_id=requirement.id,
            status="queued",
            current_stage=None,
            kind="skill",
            template=template.name,
            auto_mode=True,
        )
        session.add(pipeline)
        for index, step in enumerate(template.steps, start=1):
            session.add(
                StageRun(
                    pipeline_run_id=pipeline_id,
                    stage=step.name,
                    title=step.title,
                    position=index,
                    status="pending",
                )
            )
        await session.commit()
        await session.refresh(pipeline)
        try:
            self._schedule(pipeline.id, plan)
        except Exception as exc:  # noqa: BLE001 - the row must not stay queued
            pipeline.status = "failed"
            pipeline.error = f"Could not schedule the pipeline: {exc}"[:2000]
            pipeline.finished_at = utcnow()
            await session.commit()
            raise
        return pipeline

    def _schedule(self, pipeline_id: str, plan: RunPlan) -> None:
        self._tasks[pipeline_id] = asyncio.create_task(self._run(pipeline_id, plan))

    async def cancel(self, session: AsyncSession, pipeline_run_id: str) -> None:
        pipeline = await session.get(PipelineRun, pipeline_run_id)
        if pipeline is None:
            raise SkillPipelineNotFound("Pipeline not found")
        await self._mark_cancelled(pipeline_run_id)
        task = self._tasks.get(pipeline_run_id)
        if task is None or task.done():
            return
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await task

    # --- execution ----------------------------------------------------------

    async def _run(self, pipeline_id: str, plan: RunPlan) -> None:
        try:
            await self._execute(pipeline_id, plan)
        except asyncio.CancelledError:
            await self._mark_cancelled(pipeline_id)
            raise
        except Exception as exc:  # noqa: BLE001 - every failure must be visible
            message = redact_secrets(str(exc) or exc.__class__.__name__, plan.secrets)
            await self._mark_failed(pipeline_id, message)
        finally:
            self._tasks.pop(pipeline_id, None)

    async def _execute(self, pipeline_id: str, plan: RunPlan) -> None:
        async with self.session_factory() as session:
            pipeline = await session.get(PipelineRun, pipeline_id)
            if pipeline is None:
                return
            if pipeline.status == "cancelled":
                return
            pipeline.status = "running"
            pipeline.started_at = utcnow()
            await session.commit()
            requirement = await session.get(Requirement, pipeline.requirement_id)
            project = await session.get(Project, pipeline.project_id)
        if requirement is None or project is None:
            raise RuntimeError("Requirement or project is missing.")

        runtime = plan.runtime
        token = str(runtime.get("gitea_token") or "")
        username = str(runtime.get("gitea_user") or project.repo_owner)
        clone_url = (
            f"{str(runtime.get('gitea_url') or '').rstrip('/')}/"
            f"{project.repo_owner}/{project.repo_name}.git"
        )
        workspace: Path | None = None
        agent: AgentCore | None = None
        mcp_client: MCPClient | None = None
        state = _RunState()
        try:
            workspace = await self.git.prepare(
                clone_url,
                project.default_branch,
                pipeline_id,
                token=token,
                username=username,
            )
            if plan.mcp_configs:
                mcp_client = MCPClient(plan.mcp_configs)
                async with asyncio.timeout(60):
                    await mcp_client.start()
                    for name in plan.mcp_named:
                        if not await mcp_client.get_tools([name]):
                            raise RuntimeError(
                                f"MCP server '{name}' is unavailable or exposes no tools."
                            )
            agent = AgentCore(
                bindings=ModelBindings(llm=plan.binding),
                builtin_tools=plan.tools,
                mcp_client=mcp_client,
                skill_manager=plan.manager,
            )
            policy = ExecutionPolicy(
                cwd=workspace,
                read_paths=[workspace],
                write_paths=[workspace],
            )
            last = plan.template.steps[-1]
            specs = {spec.name: spec for spec in plan.template.steps}

            def make_runner(name: str) -> Any:
                return self._make_runner(
                    spec=specs[name],
                    plan=plan,
                    state=state,
                    agent=agent,
                    policy=policy,
                    pipeline_id=pipeline_id,
                    requirement=requirement,
                    last_step=last.name,
                )

            steps = attach_runners(
                build_pipeline_steps(
                    template=plan.template,
                    skills=plan.skills,
                    project_name=project.name,
                    project_slug=project.slug,
                    requirement_key=requirement.key,
                    requirement_title=requirement.title,
                    idea=plan.idea,
                ),
                make_runner,
            )

            async def emit(event: Any) -> None:
                strict = (
                    isinstance(event, PipelineEvent)
                    and event.event == PipelineEventType.STEP_START
                )
                try:
                    await self._handle_event(
                        event,
                        state=state,
                        plan=plan,
                        pipeline_id=pipeline_id,
                        workspace=workspace,
                    )
                except asyncio.CancelledError:
                    raise
                except Exception:  # noqa: BLE001
                    if strict:
                        raise
                    logger.exception("Failed to persist a skill pipeline event")

            first = plan.template.steps[0]
            pipeline_input = build_base_input(
                template_name=plan.template.name,
                project_name=project.name,
                project_slug=project.slug,
                requirement_key=requirement.key,
                requirement_title=requirement.title,
                idea=plan.idea,
                step_title=first.title,
                deliverable=render_deliverable(first.deliverable, requirement.key),
            )
            result = await SkillPipeline(steps, agent=agent, on_event=emit).run(pipeline_input)

            if not result.ok:
                failed = next((item.error for item in result.results if item.error), None)
                message = state.last_error or failed or "Pipeline stopped before completing."
                await self._mark_failed(pipeline_id, redact_secrets(message, plan.secrets))
                return
            if overshot_budget(state.total_cost, plan.max_budget_usd):
                await self._mark_failed(
                    pipeline_id,
                    f"Max budget of ${plan.max_budget_usd:g} exceeded after the final step; "
                    "the report was not committed.",
                )
                return

            commit_sha: str | None = None
            if plan.template.commit:
                final = result.final
                if final is None or not final.content.strip():
                    await self._mark_failed(
                        pipeline_id, "The final step produced no report to commit."
                    )
                    return
                rendered = render_deliverable(last.deliverable, requirement.key)
                target = (workspace / rendered).resolve()
                if not target.is_relative_to(workspace.resolve()):
                    raise RuntimeError("Final report path escapes the workspace.")
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(final.content, encoding="utf-8")
                commit_sha = await self.git.commit_paths(
                    workspace,
                    [rendered],
                    message=f"[Aura] {plan.template.name} report for {requirement.key}",
                )
                if commit_sha:
                    await self.git.push(
                        workspace,
                        project.default_branch,
                        token=token,
                        username=username,
                    )
            await self._finish_success(
                pipeline_id, requirement.id, plan.template, commit_sha
            )
        finally:
            if agent is not None:
                with contextlib.suppress(Exception):
                    await agent.aclose()
            if mcp_client is not None:
                with contextlib.suppress(Exception):
                    await mcp_client.close()
            if workspace is not None:
                self.git.cleanup(workspace)

    def _make_runner(
        self,
        *,
        spec: TemplateStep,
        plan: RunPlan,
        state: _RunState,
        agent: AgentCore,
        policy: ExecutionPolicy,
        pipeline_id: str,
        requirement: Requirement,
        last_step: str,
    ) -> Any:
        async def runner(step: Any, step_input: str, context: Any, emit: Any) -> StepOutput:
            agent_run_id = state.agent_run_ids.get(spec.name)
            if agent_run_id:
                async with self.session_factory() as session:
                    agent_run = await session.get(AgentRun, agent_run_id)
                    if agent_run is not None:
                        agent_run.prompt = step_input
                        await session.commit()
            response = await invoke_agent_step(
                agent=agent,
                skill=spec_skill(spec, plan),
                step_input=step_input,
                policy=policy,
                emit=emit,
                plan=plan,
                total_cost=state.total_cost,
                step_name=spec.name,
            )
            content = normalize_content(response.message.content)
            cost, unpriced = step_cost(plan.binding.model, response.usage, plan.prices)
            state.total_cost += cost
            if unpriced:
                state.unpriced_steps.add(spec.name)
                logger.warning(
                    "No price for model '%s'; the budget cap under-counts step '%s'.",
                    plan.binding.model,
                    spec.name,
                )
            await self._persist_step_success(
                pipeline_id=pipeline_id,
                agent_run_id=agent_run_id,
                requirement=requirement,
                spec=spec,
                content=content,
                usage=response.usage,
                model=plan.binding.model,
                cost=cost,
                is_last=spec.name == last_step,
                template_name=plan.template.name,
            )
            return StepOutput(content=content, usage=response.usage)

        return runner

    async def _persist_step_success(
        self,
        *,
        pipeline_id: str,
        agent_run_id: str | None,
        requirement: Requirement,
        spec: TemplateStep,
        content: str,
        usage: Any,
        model: str,
        cost: float,
        is_last: bool,
        template_name: str,
    ) -> None:
        path = render_deliverable(spec.deliverable, requirement.key)
        async with self.session_factory() as session:
            stage = (
                await session.execute(
                    select(StageRun).where(
                        StageRun.pipeline_run_id == pipeline_id,
                        StageRun.stage == spec.name,
                    )
                )
            ).scalar_one_or_none()
            if stage is not None:
                stage.status = "succeeded"
                stage.summary = content[:1000]
                stage.finished_at = utcnow()
            if agent_run_id is not None:
                agent_run = await session.get(AgentRun, agent_run_id)
                if agent_run is not None:
                    agent_run.status = "succeeded"
                    agent_run.result_text = content
                    agent_run.model_usage = map_usage(model, usage) or {}
                    agent_run.cost_usd = cost if usage else None
                    agent_run.exit_code = 0
                    agent_run.finished_at = utcnow()
            existing = (
                (await session.execute(select(Artifact).where(
                    Artifact.requirement_id == requirement.id,
                    Artifact.path == path,
                ))).scalars().all()
            )
            session.add(
                Artifact(
                    project_id=requirement.project_id,
                    requirement_id=requirement.id,
                    pipeline_run_id=pipeline_id,
                    kind="report" if is_last else "pipeline_step",
                    title=f"{template_name}: {spec.title}",
                    path=path,
                    version=len(existing) + 1,
                    content=content,
                )
            )
            await session.commit()

    async def _handle_event(
        self,
        event: Any,
        *,
        state: _RunState,
        plan: RunPlan,
        pipeline_id: str,
        workspace: Path,
    ) -> None:
        if isinstance(event, PipelineEvent):
            if event.event == PipelineEventType.STEP_START:
                spec = next(
                    (step for step in plan.template.steps if step.name == event.step_name),
                    None,
                )
                if spec is None:
                    raise RuntimeError(f"Unknown pipeline step: {event.step_name}")
                async with self.session_factory() as session:
                    stage = (
                        await session.execute(
                            select(StageRun).where(
                                StageRun.pipeline_run_id == pipeline_id,
                                StageRun.stage == spec.name,
                            )
                        )
                    ).scalar_one_or_none()
                    if stage is None:
                        raise RuntimeError(f"Missing stage row for step '{spec.name}'")
                    pipeline = await session.get(PipelineRun, pipeline_id)
                    if pipeline is None:
                        raise RuntimeError("Pipeline run disappeared while starting a step")
                    agent_run = AgentRun(
                        project_id=pipeline.project_id,
                        requirement_id=pipeline.requirement_id,
                        stage_run_id=stage.id,
                        stage=spec.name,
                        status="running",
                        prompt="",
                        system_prompt="",
                        command=f"cliver SkillPipeline {plan.template.name} step {spec.name}",
                        workspace=str(workspace),
                        log_path=None,
                        started_at=utcnow(),
                    )
                    session.add(agent_run)
                    stage.status = "running"
                    stage.started_at = utcnow()
                    stage.agent_run_id = agent_run.id
                    pipeline.current_stage = spec.name
                    await session.commit()
                    await session.refresh(agent_run)
                recorder = await RunEventRecorder.create(agent_run.id)
                state.current_step = spec.name
                state.agent_run_ids[spec.name] = agent_run.id
                state.recorders[spec.name] = recorder
                await self._safe_record(recorder, event_payload(event, secrets=plan.secrets))
                return
            if event.event == PipelineEventType.STEP_ERROR:
                state.last_error = redact_secrets(
                    event.error or f"Step '{event.step_name}' failed.", plan.secrets
                )
                await self._mark_step_failed(pipeline_id, event.step_name, state.last_error)
            await self._record_current(state, event, plan.secrets)
            return
        if isinstance(event, ToolEvent):
            await self._record_current(state, event, plan.secrets)
            return
        if isinstance(event, InferenceEvent) and event.event == InferenceEventType.ERROR:
            await self._record_current(state, event, plan.secrets)

    async def _record_current(
        self,
        state: _RunState,
        event: Any,
        secrets: tuple[str, ...],
    ) -> None:
        recorder = state.recorders.get(state.current_step or "")
        if recorder is None:
            return
        await self._safe_record(recorder, event_payload(event, secrets=secrets))

    async def _safe_record(self, recorder: RunEventRecorder, payload: dict[str, Any]) -> None:
        try:
            await recorder.record(payload)
        except Exception:  # noqa: BLE001 - event persistence must not fail inference
            logger.exception("Failed to record a skill pipeline event")

    async def _mark_step_failed(
        self,
        pipeline_id: str,
        step_name: str | None,
        message: str,
    ) -> None:
        if not step_name:
            return
        try:
            async with self.session_factory() as session:
                stage = (
                    await session.execute(
                        select(StageRun).where(
                            StageRun.pipeline_run_id == pipeline_id,
                            StageRun.stage == step_name,
                        )
                    )
                ).scalar_one_or_none()
                if stage is not None:
                    stage.status = "failed"
                    stage.error = message[:4000]
                    stage.finished_at = utcnow()
                    if stage.agent_run_id:
                        agent_run = await session.get(AgentRun, stage.agent_run_id)
                        if agent_run is not None:
                            agent_run.status = "failed"
                            agent_run.error = message[:4000]
                            agent_run.finished_at = utcnow()
                await session.commit()
        except Exception:  # noqa: BLE001 - the pipeline failure is already recorded
            logger.exception("Failed to mark step '%s' as failed", step_name)

    async def _finish_success(
        self,
        pipeline_id: str,
        requirement_id: str,
        template: ParsedTemplate,
        commit_sha: str | None,
    ) -> None:
        async with self.session_factory() as session:
            pipeline = await session.get(PipelineRun, pipeline_id)
            requirement = await session.get(Requirement, requirement_id)
            if pipeline is None or requirement is None:
                raise RuntimeError("Pipeline or requirement disappeared before completion.")
            apply_success(pipeline, requirement, template)
            pipeline.commit_sha = commit_sha
            await session.commit()

    async def _mark_failed(self, pipeline_id: str, message: str) -> None:
        async with self.session_factory() as session:
            pipeline = await session.get(PipelineRun, pipeline_id)
            if pipeline is None or pipeline.status in {"done", "cancelled", "rejected"}:
                return
            pipeline.status = "failed"
            pipeline.error = message[:2000]
            pipeline.finished_at = utcnow()
            await session.commit()

    async def _mark_cancelled(self, pipeline_id: str) -> None:
        async with self.session_factory() as session:
            pipeline = await session.get(PipelineRun, pipeline_id)
            if pipeline is None:
                return
            if pipeline.status not in {"done", "failed", "cancelled", "rejected"}:
                pipeline.status = "cancelled"
                pipeline.error = "Cancelled by the user."
                pipeline.finished_at = utcnow()
            stages = (
                (
                    await session.execute(
                        select(StageRun).where(
                            StageRun.pipeline_run_id == pipeline_id,
                            StageRun.status == "running",
                        )
                    )
                )
                .scalars()
                .all()
            )
            for stage in stages:
                stage.status = "cancelled"
                stage.finished_at = utcnow()
                if stage.agent_run_id:
                    agent_run = await session.get(AgentRun, stage.agent_run_id)
                    if agent_run is not None and agent_run.status == "running":
                        agent_run.status = "cancelled"
                        agent_run.finished_at = utcnow()
            await session.commit()

    # --- start helpers ------------------------------------------------------

    async def _latest_idea(self, session: AsyncSession, requirement: Requirement) -> str:
        version = (
            await session.execute(
                select(RequirementVersion)
                .where(RequirementVersion.requirement_id == requirement.id)
                .order_by(RequirementVersion.version.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if version is not None and version.content_md.strip():
            return version.content_md
        return requirement.initial_idea

    async def _resolve_mcp(
        self,
        session: AsyncSession,
        template: ParsedTemplate,
        runtime: Mapping[str, Any],
        workspace: Path,
    ) -> tuple[dict[str, dict[str, Any]], tuple[str, ...], tuple[str, ...], list[str]]:
        mode, names = parse_mcp_reference(template.mcp)
        if mode == "none":
            return {}, (), (), []
        rows = (
            (
                await session.execute(
                    select(McpServer).where(McpServer.enabled.is_(True))
                )
            )
            .scalars()
            .all()
        )
        by_name = {row.name: row for row in rows}
        if mode == "named":
            missing = [name for name in names if name not in by_name]
            if missing:
                raise ValueError("MCP server not enabled: " + ", ".join(missing))
            selected = [by_name[name] for name in names]
        else:
            selected = list(rows)
        entries, warnings = build_mcp_config(selected, runtime)
        servers = entries.get("mcpServers", {})
        if mode == "named":
            omitted = [name for name in names if name not in servers]
            if omitted:
                detail = "; ".join(warnings) if warnings else "missing credentials"
                raise ValueError(
                    "MCP server is not usable: " + ", ".join(omitted) + f" ({detail})"
                )
        configs = cliver_mcp_configs(
            servers,
            warnings,
            cwd=workspace,
            strict=(mode == "named"),
        )
        secrets: list[str] = []
        for entry in servers.values():
            secrets.extend(str(value) for value in (entry.get("env") or {}).values())
            secrets.extend(str(value) for value in (entry.get("headers") or {}).values())
        return configs, tuple(names), tuple(dict.fromkeys(secrets)), warnings


def spec_skill(spec: TemplateStep, plan: RunPlan) -> Skill:
    return plan.skills[spec.skill]


def _positive_int(value: Any, default: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return parsed if parsed > 0 else default


def _non_negative_float(value: Any, default: float) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    return parsed if parsed >= 0 else 0.0


skill_engine = SkillPipelineService()
