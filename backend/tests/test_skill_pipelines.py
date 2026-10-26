"""Pure helpers for in-process skill pipelines."""

from __future__ import annotations

import pytest
from cliver_core.events import (
    InferenceEvent,
    InferenceEventType,
    PipelineEvent,
    PipelineEventType,
    ToolEvent,
    ToolEventType,
)
from cliver_core.messages import UsageInfo
from cliver_core.tools import discover_builtin_tools

from aura.services.skill_pipelines import (
    StepOutputError,
    build_base_input,
    build_step_input,
    builtin_tools_for,
    cliver_mcp_configs,
    event_payload,
    is_pipeline_event,
    map_usage,
    normalize_content,
    parse_mcp_reference,
    redact_secrets,
    should_block_for_budget,
    step_cost,
)

BASE = dict(
    template_name="idea-report",
    project_name="Aura",
    project_slug="aura",
    requirement_key="REQ-001",
    requirement_title="Idea report",
    idea="A marketplace for local farm produce.",
    step_title="Market landscape",
    deliverable="docs/reports/REQ-001-market.md",
)


def test_build_base_input_includes_context() -> None:
    text = build_base_input(**BASE)

    assert "# Pipeline: idea-report" in text
    assert "Project: Aura (aura)" in text
    assert "Requirement: REQ-001 - Idea report" in text
    assert "Step: Market landscape" in text
    assert "Deliverable: docs/reports/REQ-001-market.md" in text
    assert "A marketplace for local farm produce." in text
    assert "Write the complete deliverable as your final response." in text


def test_build_step_input_includes_prior_results_in_order() -> None:
    text = build_step_input(
        "base document",
        [
            ("Market landscape", "market", "market result"),
            ("Competitors", "competitors", "competitor result"),
        ],
    )

    assert text.startswith("base document")
    assert text.index("market result") < text.index("competitor result")
    assert "## Market landscape (market)" in text
    assert "## Competitors (competitors)" in text


def test_build_step_input_omits_previous_results_for_first_step() -> None:
    assert build_step_input("base document", []) == "base document"


def test_build_step_input_truncates_each_prior_result() -> None:
    full = "x" * 25_000
    text = build_step_input("base", [("One", "one", full)])

    assert full not in text
    assert "x" * 20_001 not in text
    assert text.count("[truncated; full text is in the artifact]") == 1
    assert "x" * 20_000 in text


def test_normalize_content_accepts_plain_string() -> None:
    assert normalize_content("  report body  ") == "  report body  "


def test_normalize_content_joins_text_blocks_and_ignores_images() -> None:
    content = [
        {"type": "image", "source": {"data": "AAAA"}},
        {"type": "text", "text": "first"},
        {"type": "text", "text": "second"},
    ]

    assert normalize_content(content) == "first\nsecond"


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (None, "non-text"),
        ([{"type": "image", "source": {"data": "AAAA"}}], "non-text"),
        ([], "non-text"),
        ("", "empty"),
        ("   \n\t ", "empty"),
    ],
)
def test_normalize_content_rejects_missing_text(content, message: str) -> None:
    with pytest.raises(StepOutputError, match=message):
        normalize_content(content)


def test_builtin_tools_for_read_only_is_the_named_subset() -> None:
    names = {tool.name for tool in builtin_tools_for("read-only")}

    assert names == {"Read", "LS", "Grep", "WebFetch"}


def test_builtin_tools_for_all_and_none() -> None:
    all_names = {tool.name for tool in builtin_tools_for("all")}
    assert all_names == {tool.name for tool in discover_builtin_tools()}
    assert {"Bash", "Write"} <= all_names
    assert builtin_tools_for("none") == []


def test_builtin_tools_rejects_unknown_mode() -> None:
    with pytest.raises(ValueError, match="tools"):
        builtin_tools_for("everything")


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("none", ("none", [])),
        (" all ", ("all", [])),
        ("search, knowledge", ("named", ["search", "knowledge"])),
        ("search,search", ("named", ["search"])),
    ],
)
def test_parse_mcp_reference(value: str, expected: tuple[str, list[str]]) -> None:
    assert parse_mcp_reference(value) == expected


@pytest.mark.parametrize("value", ["", "a,,b", "a b", "{x}", "a,", "none,a"])
def test_parse_mcp_reference_rejects_malformed(value: str) -> None:
    with pytest.raises(ValueError, match="mcp"):
        parse_mcp_reference(value)


def test_cliver_mcp_configs_transform_stdio(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AURA_SECRET_TOKEN", "top-secret")
    entries = {
        "search": {
            "command": "npx",
            "args": ["-y", "search-mcp"],
            "env": {"SEARCH_API_KEY": "abc"},
        }
    }

    configs = cliver_mcp_configs(entries, [], cwd=tmp_path)

    assert configs["search"]["transport"] == "stdio"
    assert configs["search"]["command"] == "npx"
    assert configs["search"]["args"] == ["-y", "search-mcp"]
    assert configs["search"]["cwd"] == str(tmp_path)
    env = configs["search"]["env"]
    assert env["SEARCH_API_KEY"] == "abc"
    assert env.get("PATH") == __import__("os").environ.get("PATH")
    assert "AURA_SECRET_TOKEN" not in env


def test_cliver_mcp_configs_omit_empty_stdio_env(tmp_path) -> None:
    configs = cliver_mcp_configs({"search": {"command": "search-mcp", "env": {}}}, [], cwd=tmp_path)

    assert "env" not in configs["search"]
    assert configs["search"]["cwd"] == str(tmp_path)


def test_cliver_mcp_configs_map_http(tmp_path) -> None:
    entries = {
        "knowledge": {
            "type": "http",
            "url": "http://127.0.0.1:9382/mcp",
            "headers": {"Authorization": "Bearer token"},
        }
    }

    configs = cliver_mcp_configs(entries, [], cwd=tmp_path)

    assert configs["knowledge"] == {
        "transport": "streamable-http",
        "url": "http://127.0.0.1:9382/mcp",
        "headers": {"Authorization": "Bearer token"},
    }


def test_cliver_mcp_configs_skips_sse_with_warning(tmp_path) -> None:
    warnings: list[str] = []
    entries = {"ragflow": {"type": "sse", "url": "http://127.0.0.1:9382/sse"}}

    configs = cliver_mcp_configs(entries, warnings, cwd=tmp_path)

    assert configs == {}
    assert len(warnings) == 1
    assert "ragflow" in warnings[0]
    assert "SSE" in warnings[0]
    assert "9382" not in warnings[0]


def test_cliver_mcp_configs_rejects_sse_when_strict(tmp_path) -> None:
    with pytest.raises(ValueError, match="SSE"):
        cliver_mcp_configs(
            {"ragflow": {"type": "sse", "url": "http://127.0.0.1:9382/sse"}},
            [],
            cwd=tmp_path,
            strict=True,
        )


def test_map_usage_returns_camel_case_model_usage() -> None:
    usage = UsageInfo(input_tokens=100, output_tokens=50, cache_read_input_tokens=10)

    assert map_usage("deepseek-chat", usage) == {
        "deepseek-chat": {
            "inputTokens": 100,
            "outputTokens": 50,
            "cacheReadInputTokens": 10,
            "cacheCreationInputTokens": 0,
        }
    }


def test_map_usage_without_usage_returns_none() -> None:
    assert map_usage("deepseek-chat", None) is None


def test_step_cost_prices_known_model() -> None:
    usage = UsageInfo(input_tokens=1_000_000, output_tokens=1_000_000)
    prices = {"m": {"input": 1.0, "output": 2.0, "cache_read": 0.5, "cache_write": 0.0}}

    assert step_cost("m", usage, prices) == (3.0, False)


def test_step_cost_marks_unpriced_or_missing_usage() -> None:
    usage = UsageInfo(input_tokens=100, output_tokens=100)

    assert step_cost("m", usage, {}) == (0.0, True)
    assert step_cost("m", None, {"m": {"input": 1.0, "output": 1.0}}) == (0.0, True)


@pytest.mark.parametrize(
    ("total", "cap", "blocked"),
    [(5.0, 5.0, True), (6.0, 5.0, True), (4.9, 5.0, False), (100.0, 0, False), (100.0, -1, False)],
)
def test_should_block_for_budget(total: float, cap: float, blocked: bool) -> None:
    assert should_block_for_budget(total, cap) is blocked


def test_event_payload_pipeline_is_flat_and_omits_payloads() -> None:
    event = PipelineEvent(
        event=PipelineEventType.STEP_END,
        step_name="market",
        step_index=1,
        data={"content_chars": 1200, "usage": {"input_tokens": 10}},
        duration_ms=42.5,
    )

    payload = event_payload(event)

    assert payload["type"] == "pipeline.step_end"
    assert payload["step"] == "market"
    assert payload["step_index"] == 1
    assert payload["duration_ms"] == 42.5
    assert payload["content_chars"] == 1200
    assert payload["usage"] == {"input_tokens": 10}
    assert "args" not in payload
    assert "result" not in payload


def test_event_payload_tool_omits_args_and_result_and_redacts_error() -> None:
    event = ToolEvent(
        event=ToolEventType.ERROR,
        tool_name="Read",
        tool_call_id="call-1",
        args={"file_path": "/secret"},
        result="abcdef",
        error="failed with key sk-123",
        duration_ms=5.0,
    )

    payload = event_payload(event, secrets=["sk-123"])

    assert payload["type"] == "tool.error"
    assert payload["tool_name"] == "Read"
    assert payload["tool_call_id"] == "call-1"
    assert payload["duration_ms"] == 5.0
    assert payload["result_chars"] == 6
    assert payload["error"] == "failed with key ***"
    assert "args" not in payload
    assert "result" not in payload
    assert "sk-123" not in str(payload)


def test_event_payload_inference_error_omits_messages() -> None:
    event = InferenceEvent(
        event=InferenceEventType.ERROR,
        model="deepseek-chat",
        provider="deepseek",
        data={"error": "bad key sk-1", "messages": [{"content": "secret prompt"}]},
    )

    payload = event_payload(event, secrets=["sk-1"])

    assert payload == {
        "type": "inference.error",
        "model": "deepseek-chat",
        "provider": "deepseek",
        "error": "bad key ***",
    }


def test_is_pipeline_event() -> None:
    pipeline = PipelineEvent(event=PipelineEventType.START)
    tool = ToolEvent(event=ToolEventType.START, tool_name="Read", tool_call_id="1")

    assert is_pipeline_event(pipeline) is True
    assert is_pipeline_event(tool) is False


def test_redact_secrets_prefers_longest_match() -> None:
    assert redact_secrets("token abc123 and abc", ["abc", "abc123"]) == "token *** and ***"


# --- service planning and guards -------------------------------------------

import asyncio  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from cliver_core import ModelBinding  # noqa: E402
from cliver_core.pipeline import PipelineContext, StepResult  # noqa: E402

import aura.services.skill_pipelines as skill_module  # noqa: E402
from aura.models import (  # noqa: E402
    AgentRun,
    McpServer,
    PipelineRun,
    PipelineTemplate,
    Project,
    Requirement,
    RequirementVersion,
    StageRun,
)
from aura.services.llm_binding import CliverConfigError  # noqa: E402
from aura.services.pipeline_templates import parse_template  # noqa: E402
from aura.services.skill_pipelines import (  # noqa: E402
    BudgetExceeded,
    SkillPipelineConflict,
    SkillPipelineError,
    SkillPipelineNotFound,
    SkillPipelineService,
    apply_success,
    attach_runners,
    budget_error,
    build_pipeline_steps,
    invoke_agent_step,
    overshot_budget,
)
from aura.services.skills_service import SkillInfo  # noqa: E402

TEMPLATE = """---
name: idea-report
description: Turn a raw business idea into a market, competitor, and economics report.
runner: cliver
tools: read-only
mcp: all
commit: true
result_status: reported
---

| Step | Title | Skill | Deliverable |
|------|-------|-------|-------------|
| market | Market landscape | market-analysis | docs/reports/{key}-market.md |
| competitors | Competitor landscape | competitor-scan | docs/reports/{key}-competitors.md |
| economics | Cost and revenue model | unit-economics | docs/reports/{key}-economics.md |
| report | Business report | business-report | docs/reports/{key}-business-report.md |
"""

SKILL_NAMES = ["market-analysis", "competitor-scan", "unit-economics", "business-report"]


class _Result:
    def __init__(self, rows) -> None:  # noqa: ANN001
        self._rows = list(rows)

    def scalars(self) -> _Result:
        return self

    def all(self) -> list:
        return list(self._rows)

    def first(self):
        return self._rows[0] if self._rows else None

    def scalar_one_or_none(self):
        return self._rows[0] if self._rows else None


class _Session:
    def __init__(self, *rows) -> None:  # noqa: ANN002
        self.rows = list(rows)
        self.added: list = []
        self.commits = 0

    async def get(self, model, key):  # noqa: ANN001
        return next(
            (
                row
                for row in self.rows
                if isinstance(row, model) and getattr(row, "id", None) == key
            ),
            None,
        )

    async def execute(self, statement):  # noqa: ANN001
        entity = statement.column_descriptions[0].get("entity")
        return _Result(row for row in self.rows if entity is not None and isinstance(row, entity))

    def add(self, row) -> None:  # noqa: ANN001
        self.rows.append(row)
        self.added.append(row)

    async def commit(self) -> None:
        self.commits += 1

    async def refresh(self, row) -> None:  # noqa: ANN001
        return None

    async def __aenter__(self) -> _Session:
        return self

    async def __aexit__(self, *_exc) -> bool:  # noqa: ANN002
        return False


def _requirement(**overrides) -> Requirement:
    values = dict(
        id="req-1",
        project_id="proj-1",
        key="REQ-001",
        title="Idea report",
        status="draft",
        initial_idea="A marketplace for local farm produce.",
    )
    values.update(overrides)
    return Requirement(**values)


def _project(**overrides) -> Project:
    values = dict(id="proj-1", name="Aura", slug="aura", repo_owner="aura", repo_name="aura")
    values.update(overrides)
    return Project(**values)


def _row(name="idea-report", content=TEMPLATE) -> PipelineTemplate:
    return PipelineTemplate(id=f"tpl-{name}", name=name, content=content, source="user")


def _skill_infos(enabled: set[str] | None = None) -> list[SkillInfo]:
    enabled = enabled if enabled is not None else set(SKILL_NAMES)
    return [
        SkillInfo(name=name, description="", path="/tmp", source="builtin", enabled=name in enabled)
        for name in SKILL_NAMES
    ]


class _FakeManager:
    def __init__(self, sources) -> None:  # noqa: ANN001
        self.sources = sources

    def get_skill(self, name: str) -> SimpleNamespace:
        return SimpleNamespace(name=name)


def _patch_start_dependencies(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(skill_module, "SkillManager", _FakeManager)
    monkeypatch.setattr(
        skill_module,
        "resolve_cliver_binding",
        lambda runtime: ModelBinding.llm(model="m", api_key="k", base_url="http://127.0.0.1", protocol="openai"),
    )

    async def fake_list(self, session):  # noqa: ANN001
        return _skill_infos()

    async def fake_settings(session):  # noqa: ANN001
        return {
            "gitea_url": "http://127.0.0.1:3000",
            "gitea_token": "token",
            "gitea_user": "aura",
            "max_budget_usd": 5.0,
            "max_concurrent_runs": 2,
            "agent_timeout_seconds": 30,
            "model_prices": {},
        }

    monkeypatch.setattr(skill_module.SkillsService, "list", fake_list)
    monkeypatch.setattr(skill_module.SettingsService, "effective_raw", fake_settings)


def _patch_schedule(service: SkillPipelineService) -> list:
    scheduled: list = []
    service._schedule = lambda pipeline_id, plan: scheduled.append((pipeline_id, plan))  # type: ignore[method-assign]
    return scheduled


async def test_start_creates_skill_run_and_pending_stages(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_start_dependencies(monkeypatch)
    session = _Session(_requirement(), _project(), _row())
    service = SkillPipelineService()
    scheduled = _patch_schedule(service)

    pipeline = await service.start(session, "req-1", "idea-report")

    assert pipeline.kind == "skill"
    assert pipeline.template == "idea-report"
    assert pipeline.status == "queued"
    stages = [row for row in session.added if isinstance(row, StageRun)]
    assert [row.stage for row in stages] == ["market", "competitors", "economics", "report"]
    assert [row.position for row in stages] == [1, 2, 3, 4]
    assert all(row.status == "pending" for row in stages)
    assert stages[0].title == "Market landscape"
    assert [pipeline.id] == [pipeline_id for pipeline_id, _ in scheduled]


async def test_start_snapshots_the_template_definition(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_start_dependencies(monkeypatch)
    row = _row()
    session = _Session(_requirement(), _project(), row)
    service = SkillPipelineService()
    scheduled = _patch_schedule(service)

    await service.start(session, "req-1", "idea-report")
    plan = scheduled[0][1]
    row.content = TEMPLATE.replace(
        "| market | Market landscape | market-analysis | docs/reports/{key}-market.md |\n"
        "| competitors | Competitor landscape | competitor-scan | docs/reports/{key}-competitors.md |\n",
        "| competitors | Competitor landscape | competitor-scan | docs/reports/{key}-competitors.md |\n"
        "| market | Market landscape | market-analysis | docs/reports/{key}-market.md |\n",
    )

    expected = ["market", "competitors", "economics", "report"]
    assert [step.name for step in plan.template.steps] == expected
    assert [stage.stage for stage in session.added if isinstance(stage, StageRun)] == expected


async def test_start_prefers_latest_version_content(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_start_dependencies(monkeypatch)
    version = RequirementVersion(
        id="v2", requirement_id="req-1", version=2, content_md="Updated idea from refinement."
    )
    session = _Session(_requirement(), _project(), _row(), version)
    service = SkillPipelineService()
    scheduled = _patch_schedule(service)

    await service.start(session, "req-1", "idea-report")

    assert scheduled[0][1].idea == "Updated idea from refinement."


async def test_start_falls_back_to_initial_idea(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_start_dependencies(monkeypatch)
    session = _Session(_requirement(), _project(), _row())
    service = SkillPipelineService()
    scheduled = _patch_schedule(service)

    await service.start(session, "req-1", "idea-report")

    assert scheduled[0][1].idea == "A marketplace for local farm produce."


async def test_start_guards(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_start_dependencies(monkeypatch)
    service = SkillPipelineService()

    with pytest.raises(SkillPipelineNotFound, match="Requirement"):
        await service.start(_Session(), "missing", "idea-report")

    with pytest.raises(SkillPipelineConflict, match="delivered"):
        await service.start(_Session(_requirement(status="done"), _project(), _row()), "req-1", "idea-report")

    active = PipelineRun(id="run-1", project_id="proj-1", requirement_id="req-1", status="running")
    with pytest.raises(SkillPipelineConflict, match="already"):
        await service.start(_Session(_requirement(), _project(), _row(), active), "req-1", "idea-report")

    with pytest.raises(SkillPipelineError, match="empty"):
        await service.start(
            _Session(_requirement(initial_idea="  "), _project(), _row()), "req-1", "idea-report"
        )

    with pytest.raises(SkillPipelineNotFound, match="template"):
        await service.start(_Session(_requirement(), _project()), "req-1", "idea-report")

    with pytest.raises(SkillPipelineError, match="Template"):
        await service.start(
            _Session(_requirement(), _project(), _row(content="not a template")), "req-1", "idea-report"
        )


async def test_start_rejects_missing_or_disabled_skill(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_start_dependencies(monkeypatch)
    service = SkillPipelineService()

    async def only_one(self, session):  # noqa: ANN001
        return _skill_infos({"market-analysis"})

    monkeypatch.setattr(skill_module.SkillsService, "list", only_one)

    with pytest.raises(SkillPipelineError, match="Skill not available"):
        await service.start(_Session(_requirement(), _project(), _row()), "req-1", "idea-report")


async def test_start_wraps_binding_config_error(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_start_dependencies(monkeypatch)

    def broken(runtime):
        raise CliverConfigError("cliver_model is empty. Set cliver_model in Settings.")

    monkeypatch.setattr(skill_module, "resolve_cliver_binding", broken)

    with pytest.raises(SkillPipelineError, match="Settings"):
        await SkillPipelineService().start(
            _Session(_requirement(), _project(), _row()), "req-1", "idea-report"
        )


async def test_start_rejects_missing_named_mcp_server(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_start_dependencies(monkeypatch)
    content = TEMPLATE.replace("mcp: all", "mcp: search", 1)
    with pytest.raises(SkillPipelineError, match="search"):
        await SkillPipelineService().start(
            _Session(_requirement(), _project(), _row(content=content)), "req-1", "idea-report"
        )


async def test_start_rejects_named_sse_mcp_server(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_start_dependencies(monkeypatch)
    content = TEMPLATE.replace("mcp: all", "mcp: ragflow", 1)
    server = McpServer(
        id="mcp-1",
        name="ragflow",
        transport="sse",
        url="http://127.0.0.1:9382/sse",
        enabled=True,
    )
    with pytest.raises(SkillPipelineError, match="SSE"):
        await SkillPipelineService().start(
            _Session(_requirement(), _project(), _row(content=content), server),
            "req-1",
            "idea-report",
        )


async def test_start_skips_sse_under_all(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_start_dependencies(monkeypatch)
    server = McpServer(
        id="mcp-1",
        name="ragflow",
        transport="sse",
        url="http://127.0.0.1:9382/sse",
        enabled=True,
    )
    service = SkillPipelineService()
    scheduled = _patch_schedule(service)

    await service.start(_Session(_requirement(), _project(), _row(), server), "req-1", "idea-report")

    assert scheduled[0][1].mcp_configs == {}


def test_build_pipeline_steps_composes_per_step_inputs() -> None:
    template = parse_template(TEMPLATE)
    skills = {name: SimpleNamespace(name=name) for name in SKILL_NAMES}
    steps = build_pipeline_steps(
        template=template,
        skills=skills,
        project_name="Aura",
        project_slug="aura",
        requirement_key="REQ-001",
        requirement_title="Idea report",
        idea="An idea.",
    )

    assert [step.name for step in steps] == ["market", "competitors", "economics", "report"]
    context = PipelineContext(
        input="base",
        results=(StepResult(name="market", content="market output"),),
    )
    rendered = steps[1].input_builder(context)
    assert "## Market landscape (market)" in rendered
    assert "market output" in rendered
    assert "Deliverable: docs/reports/REQ-001-competitors.md" in rendered


def test_attach_runners_replaces_steps_without_mutating_them() -> None:
    template = parse_template(TEMPLATE)
    skills = {name: SimpleNamespace(name=name) for name in SKILL_NAMES}
    steps = build_pipeline_steps(
        template=template,
        skills=skills,
        project_name="Aura",
        project_slug="aura",
        requirement_key="REQ-001",
        requirement_title="Idea report",
        idea="An idea.",
    )

    async def runner(step, step_input, context, emit):  # noqa: ANN001, ANN202
        return None

    attached = attach_runners(steps, lambda name: runner)

    assert [step.name for step in attached] == [step.name for step in steps]
    assert all(step.runner is None for step in steps)
    assert all(step.runner is runner for step in attached)
    assert attached[0] is not steps[0]


def test_budget_helpers() -> None:
    assert budget_error("market", 4.0, 5.0) is None
    message = budget_error("market", 5.0, 5.0)
    assert message is not None
    assert "Max budget of $5" in message
    assert "remaining steps skipped" in message
    assert budget_error("market", 100.0, 0) is None
    assert overshot_budget(5.0, 5.0) is False
    assert overshot_budget(5.1, 5.0) is True
    assert overshot_budget(100.0, 0) is False


def test_apply_success_sets_reported_and_finished() -> None:
    template = parse_template(TEMPLATE)
    pipeline = SimpleNamespace(status="running", current_stage=None, finished_at=None)
    requirement = SimpleNamespace(status="draft")

    apply_success(pipeline, requirement, template)

    assert pipeline.status == "done"
    assert pipeline.current_stage == "report"
    assert pipeline.finished_at is not None
    assert requirement.status == "reported"


async def test_invoke_agent_step_honors_budget_before_inference(monkeypatch: pytest.MonkeyPatch) -> None:
    called = False

    class Agent:
        async def run_skill(self, *args, **kwargs):  # noqa: ANN002, ANN003
            nonlocal called
            called = True

    plan = SimpleNamespace(max_budget_usd=5.0, max_concurrent_runs=1, agent_timeout_seconds=5)
    with pytest.raises(BudgetExceeded):
        await invoke_agent_step(
            agent=Agent(),
            skill=SimpleNamespace(name="market-analysis"),
            step_input="input",
            policy=SimpleNamespace(),
            emit=None,
            plan=plan,
            total_cost=5.0,
            step_name="market",
        )
    assert called is False


async def test_invoke_agent_step_shares_concurrency_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    # Mirror the real lazy module-global: one semaphore per limit, shared by
    # every concurrent step.
    sems: dict[int, asyncio.Semaphore] = {}

    def fake_semaphore(limit: int) -> asyncio.Semaphore:
        return sems.setdefault(limit, asyncio.Semaphore(limit))

    monkeypatch.setattr(skill_module, "_semaphore", fake_semaphore)
    active = 0
    peak = 0

    class Agent:
        async def run_skill(self, *args, **kwargs):  # noqa: ANN002, ANN003
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            await asyncio.sleep(0.01)
            active -= 1
            return "response"

    plan = SimpleNamespace(max_budget_usd=0, max_concurrent_runs=2, agent_timeout_seconds=5)
    results = await asyncio.gather(
        *[
            invoke_agent_step(
                agent=Agent(),
                skill=SimpleNamespace(name="market-analysis"),
                step_input=f"input {index}",
                policy=SimpleNamespace(),
                emit=None,
                plan=plan,
                total_cost=0.0,
                step_name="market",
            )
            for index in range(4)
        ]
    )

    assert results == ["response"] * 4
    assert peak == 2


async def test_invoke_agent_step_passes_policy_and_events() -> None:
    seen: dict = {}

    class Agent:
        async def run_skill(self, skill, step_input, *, execution_policy, on_event):  # noqa: ANN001
            seen.update(
                skill=skill.name,
                step_input=step_input,
                policy=execution_policy,
                on_event=on_event,
            )
            return "response"

    policy = SimpleNamespace()
    emit = object()
    plan = SimpleNamespace(max_budget_usd=0, max_concurrent_runs=1, agent_timeout_seconds=5)

    await invoke_agent_step(
        agent=Agent(),
        skill=SimpleNamespace(name="market-analysis"),
        step_input="input",
        policy=policy,
        emit=emit,
        plan=plan,
        total_cost=0.0,
        step_name="market",
    )

    assert seen == {
        "skill": "market-analysis",
        "step_input": "input",
        "policy": policy,
        "on_event": emit,
    }


async def test_mark_cancelled_updates_pipeline_stage_and_agent_run() -> None:
    pipeline = PipelineRun(
        id="p1",
        project_id="proj",
        requirement_id="req",
        status="running",
        kind="skill",
    )
    stage = StageRun(
        id="s1",
        pipeline_run_id="p1",
        stage="market",
        status="running",
        agent_run_id="a1",
    )
    agent_run = AgentRun(id="a1", project_id="proj", stage="market", status="running")
    session = _Session(pipeline, stage, agent_run)
    service = SkillPipelineService(session_factory=lambda: session)

    await service._mark_cancelled("p1")

    assert pipeline.status == "cancelled"
    assert stage.status == "cancelled"
    assert agent_run.status == "cancelled"
    assert pipeline.finished_at is not None
    assert stage.finished_at is not None
    assert agent_run.finished_at is not None
    assert session.commits == 1


async def test_mark_cancelled_keeps_a_terminal_pipeline_status() -> None:
    pipeline = PipelineRun(
        id="p1",
        project_id="proj",
        requirement_id="req",
        status="done",
        kind="skill",
    )
    session = _Session(pipeline)
    service = SkillPipelineService(session_factory=lambda: session)

    await service._mark_cancelled("p1")

    assert pipeline.status == "done"
    assert pipeline.error is None


async def test_finish_success_records_a_missing_commit_sha() -> None:
    pipeline = PipelineRun(
        id="p1",
        project_id="proj",
        requirement_id="req",
        status="running",
        kind="skill",
    )
    requirement = Requirement(
        id="req",
        project_id="proj",
        key="REQ-001",
        title="Idea",
        status="draft",
        initial_idea="An idea.",
    )
    session = _Session(pipeline, requirement)
    service = SkillPipelineService(session_factory=lambda: session)

    await service._finish_success("p1", "req", parse_template(TEMPLATE), None)

    assert pipeline.status == "done"
    assert pipeline.current_stage == "report"
    assert pipeline.commit_sha is None
    assert requirement.status == "reported"
    assert session.commits == 1


async def test_runner_rejects_blank_output_before_persisting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Agent:
        async def run_skill(self, *_args, **_kwargs):  # noqa: ANN002, ANN003
            return SimpleNamespace(
                message=SimpleNamespace(content="   "),
                usage=None,
            )

    persisted: list[dict] = []

    async def fake_persist(**kwargs):  # noqa: ANN003, ANN202
        persisted.append(kwargs)

    spec = SimpleNamespace(
        name="market",
        title="Market",
        skill="market-analysis",
        deliverable="docs/reports/{key}-market.md",
    )
    plan = SimpleNamespace(
        max_budget_usd=0,
        max_concurrent_runs=1,
        agent_timeout_seconds=5,
        binding=SimpleNamespace(model="test-model"),
        prices={},
        skills={"market-analysis": SimpleNamespace(name="market-analysis")},
        template=SimpleNamespace(name="idea-report"),
    )
    service = SkillPipelineService(session_factory=lambda: _Session())
    monkeypatch.setattr(service, "_persist_step_success", fake_persist)
    runner = service._make_runner(
        spec=spec,
        plan=plan,
        state=skill_module._RunState(),
        agent=Agent(),
        policy=SimpleNamespace(),
        pipeline_id="p1",
        requirement=SimpleNamespace(key="REQ-001"),
        last_step="report",
    )

    with pytest.raises(StepOutputError):
        await runner(None, "input", None, None)

    assert persisted == []
