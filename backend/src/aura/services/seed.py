"""Default agent profiles and startup reconciliation helpers."""

from __future__ import annotations

import getpass
import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from aura.config import get_settings
from aura.models import AgentProfile, AppSetting, McpServer
from aura.services.onboarding import OWNER_ACCOUNT_KEY

logger = logging.getLogger(__name__)

DOCLING_MCP_NAME = "docling"
DOCLING_MCP_VERSION = "2.2.1"
DOCLING_MCP_ARGS = ["--from", "docling-mcp[local]==2.2.1", "docling-mcp-server", "--transport", "stdio"]
DOCLING_MCP_ENV = {"DOCLING_MCP_CONVERSION_MODE": "local"}
DOCLING_MCP_SOURCE_URL = "https://github.com/docling-project/docling-mcp"
DOCLING_MCP_LICENSE = "MIT"
DOCLING_MCP_HEALTH_CHECK = {
    "description": "Convert a one-page fixture PDF and export its Markdown.",
    "tool": "convert_document_into_docling_document",
    "expected": "a document_key is returned, then Markdown is exported",
}


async def seed_owner_account(session: AsyncSession) -> None:
    """Ensure the owner login matches the single local identity.

    Enabled only when ``AURA_PASSWORD`` is set. The username is
    ``AURA_USERNAME`` or the OS user when empty — the same identity as the
    PostgreSQL superuser and the Gitea account. The account holds the admin
    role, never forces a password change, and its password is synced from
    the environment on every startup — ``.env`` is the source of truth, so
    rotating the value there takes effect on the next restart. The
    onboarding owner-account marker is set, so the wizard step reads as
    already done.

    The values are env-only: the password never reaches the settings API.
    """
    settings = get_settings()
    password = settings.password
    if not password:
        return

    from cliver_playbook.app.user.auth.passwords import ahash_password, averify_password
    from cliver_playbook.app.user.models.entities import Role, UserRole
    from cliver_playbook.app.user.services import users as user_service

    username = settings.username.strip() or getpass.getuser()
    try:
        admin_role_id = (
            await session.execute(select(Role.id).where(Role.code == "admin"))
        ).scalar_one()
        user = await user_service.get_user_by_username(session, username)
    except Exception as exc:  # noqa: BLE001 - any read failure means "not migrated"
        raise RuntimeError(
            "The playbook identity tables are missing. Apply every migration chain: make migrate"
        ) from exc

    if user is None:
        user = await user_service.create_user(
            session,
            username=username,
            password_hash=await ahash_password(password),
            email=settings.email or None,
            display_name=settings.full_name.strip() or username,
            role_ids=[admin_role_id],
            must_change_password=False,
        )
        logger.info("Owner account seeded: %s (admin role, password from AURA_PASSWORD)", username)
    else:
        if not await averify_password(password, user.password_hash or ""):
            await user_service.set_password(session, user, await ahash_password(password))
            logger.info("Owner account password re-synced from AURA_PASSWORD: %s", username)
        role_ids = [
            role_id
            for (role_id,) in await session.execute(
                select(UserRole.role_id).where(UserRole.user_id == user.id)
            )
        ]
        if admin_role_id not in role_ids:
            await user_service.set_user_roles(session, user.id, [*role_ids, admin_role_id])

    marker = await session.get(AppSetting, OWNER_ACCOUNT_KEY)
    if marker is None:
        session.add(AppSetting(key=OWNER_ACCOUNT_KEY, value=True))
    else:
        marker.value = True
    await session.commit()


COMMON_RULES = """
You are an autonomous agent inside Aura, a local single-user development center.
The human owner is the only decision maker and the only actor allowed to merge
pull requests. Work autonomously: never ask the human a question, never wait for
confirmation, and record reasonable assumptions in your deliverable.

Rules:
- Write code, code comments, commit messages, prompts, and documentation in English.
- Work only inside the repository checkout you were given. Never read or write
  files under the user's home secrets (for example ~/.ssh, ~/.aws, ~/.config).
- Never print, commit, or copy API tokens, passwords, or .env contents.
- Do not run destructive commands against the host. Do not modify Git
  configuration or credentials.
- Read the repository's CLAUDE.md and existing code before changing anything.
- Produce exactly the deliverable named in your task. Extra files are allowed
  only when the task requires them.
""".strip()


def _prompt(role: str, mission: str, extra: str = "") -> str:
    sections = [COMMON_RULES, f"Your role: {role}.", f"Mission: {mission}"]
    if extra:
        sections.append(extra.strip())
    return "\n\n".join(sections)


DEFAULT_AGENTS: list[dict[str, object]] = [
    {
        "role_key": "ceo",
        "name": "CEO Agent",
        "description": "Strategy, priorities, and cross-project direction.",
        "system_prompt": _prompt(
            "Chief Executive Officer",
            "Clarify direction, priorities, and trade-offs. Produce concise, decision-ready briefs.",
        ),
        "skill_names": [],
    },
    {
        "role_key": "cfo",
        "name": "CFO Agent",
        "description": "Budget, cost, and investment analysis.",
        "system_prompt": _prompt(
            "Chief Financial Officer",
            "Analyze cost, budget, and return on investment. Prefer quantified reasoning and explicit assumptions.",
        ),
        "skill_names": [],
    },
    {
        "role_key": "pm",
        "name": "Product Manager Agent",
        "description": "Roadmap, scope, and product decisions.",
        "system_prompt": _prompt(
            "Product Manager",
            "Turn goals into scoped product increments with clear priorities and acceptance criteria.",
        ),
        "skill_names": ["requirement-refinement"],
    },
    {
        "role_key": "ba",
        "name": "Business Analyst Agent",
        "description": "Requirement refinement and acceptance criteria.",
        "system_prompt": _prompt(
            "Business Analyst",
            "Refine raw ideas into unambiguous, testable requirements. Separate goals, users, "
            "functional requirements, non-functional requirements, acceptance criteria, and out-of-scope work.",
        ),
        "skill_names": ["requirement-refinement"],
    },
    {
        "role_key": "architect",
        "name": "Architect Agent",
        "description": "Technical specifications and design decisions.",
        "system_prompt": _prompt(
            "Software Architect",
            "Produce implementation-ready technical specifications. Name concrete interfaces, data models, "
            "failure modes, and test seams. Prefer the simplest design that satisfies the requirement.",
        ),
        "skill_names": ["tech-spec", "adversarial-review"],
    },
    {
        "role_key": "risk-reviewer",
        "name": "Risk Reviewer Agent",
        "description": "Adversarial review focused on risk and failure modes.",
        "system_prompt": _prompt(
            "Risk Reviewer",
            "Challenge the specification from a risk perspective: security, privacy, data loss, abuse, "
            "operational failure, and irreversible actions. Rank findings by severity and give concrete tests.",
        ),
        "skill_names": ["adversarial-review"],
    },
    {
        "role_key": "test-reviewer",
        "name": "Test Reviewer Agent",
        "description": "Adversarial review focused on test scenarios and data.",
        "system_prompt": _prompt(
            "Test Reviewer",
            "Challenge the specification from a verification perspective: boundary conditions, invalid input, "
            "concurrency, state transitions, and realistic test data. Give executable scenario descriptions.",
        ),
        "skill_names": ["adversarial-review"],
    },
    {
        "role_key": "architecture-reviewer",
        "name": "Architecture Reviewer Agent",
        "description": "Adversarial review focused on design coherence.",
        "system_prompt": _prompt(
            "Architecture Reviewer",
            "Challenge the specification for coupling, missing interfaces, data model gaps, scalability, "
            "and maintainability. Prefer concrete alternatives over abstract criticism.",
        ),
        "skill_names": ["adversarial-review"],
    },
    {
        "role_key": "developer",
        "name": "Developer Agent",
        "description": "Implementation and unit tests.",
        "system_prompt": _prompt(
            "Senior Software Developer",
            "Implement the technical specification in small, coherent steps. Add focused tests, run them, "
            "and leave the repository in a clean, working state. Do not rewrite unrelated code.",
        ),
        "skill_names": ["implementation"],
    },
    {
        "role_key": "qe",
        "name": "Quality Engineer Agent",
        "description": "Verification, live checks, and test coverage.",
        "system_prompt": _prompt(
            "Quality Engineer",
            "Verify the implementation against the requirement and specification. Run the test suite, "
            "perform a live smoke check where possible, and report evidence. Do not hide failures.",
        ),
        "skill_names": ["verification"],
    },
    {
        "role_key": "code-reviewer",
        "name": "Code Reviewer Agent",
        "description": "Independent pull request review.",
        "system_prompt": _prompt(
            "Code Reviewer",
            "Review the pull request diff for correctness, security, maintainability, and missing tests. "
            "Comment on concrete lines and rank findings by severity. Approve only when the change is sound.",
        ),
        "skill_names": ["code-review"],
    },
    {
        "role_key": "marketing",
        "name": "Marketing Agent",
        "description": "Positioning, release notes, and audience-facing copy.",
        "system_prompt": _prompt(
            "Marketing Lead",
            "Turn product changes into clear positioning, release notes, and audience-facing copy. "
            "Be specific and avoid unverifiable claims.",
        ),
        "skill_names": [],
    },
]


async def seed_default_mcp_servers(session: AsyncSession) -> None:
    """Create the built-in Docling MCP server row if missing.

    Existing rows are never overwritten.
    """
    servers = {
        server.name: server
        for server in (await session.execute(select(McpServer))).scalars().all()
    }

    if DOCLING_MCP_NAME not in servers:
        docling = McpServer(
            name=DOCLING_MCP_NAME,
            description="Docling document conversion to Markdown, run locally over stdio.",
            transport="stdio",
            command="uvx",
            args=list(DOCLING_MCP_ARGS),
            env=dict(DOCLING_MCP_ENV),
            enabled=True,
            source_type="open-source",
            source_url=DOCLING_MCP_SOURCE_URL,
            version=DOCLING_MCP_VERSION,
            license=DOCLING_MCP_LICENSE,
            health_check=dict(DOCLING_MCP_HEALTH_CHECK),
        )
        session.add(docling)
        await session.commit()
        await session.refresh(docling)


async def seed_default_agents(session: AsyncSession) -> None:
    """Insert built-in agent profiles that do not exist yet."""
    existing = set((await session.execute(select(AgentProfile.role_key))).scalars().all())
    for definition in DEFAULT_AGENTS:
        role_key = str(definition["role_key"])
        if role_key in existing:
            continue
        session.add(
            AgentProfile(
                name=str(definition["name"]),
                role_key=role_key,
                description=str(definition["description"]),
                system_prompt=str(definition["system_prompt"]),
                skill_names=list(definition["skill_names"]),  # type: ignore[arg-type]
                mcp_server_ids=[],
                is_builtin=True,
                enabled=True,
            )
        )
    await session.commit()


async def reconcile_stale_runs(session: AsyncSession) -> None:
    """Mark runs left in a running state by a previous process as failed."""
    from sqlalchemy import update

    from aura.models import AgentRun, PipelineRun, StageRun, utcnow

    now = utcnow()
    stale_stages = await session.execute(select(StageRun).where(StageRun.status == "running"))
    stage_ids = [row.id for row in stale_stages.scalars().all()]
    if stage_ids:
        await session.execute(
            update(StageRun)
            .where(StageRun.id.in_(stage_ids))
            .values(
                status="failed",
                error="Backend restarted while the stage was running.",
                finished_at=now,
            )
        )

    stale_runs = await session.execute(select(AgentRun).where(AgentRun.status == "running"))
    run_ids = [row.id for row in stale_runs.scalars().all()]
    if run_ids:
        await session.execute(
            update(AgentRun)
            .where(AgentRun.id.in_(run_ids))
            .values(
                status="failed",
                error="Backend restarted while the agent was running.",
                finished_at=now,
            )
        )

    stale_pipelines = await session.execute(select(PipelineRun).where(PipelineRun.status.in_(["queued", "running"])))
    pipeline_ids = [row.id for row in stale_pipelines.scalars().all()]
    if pipeline_ids:
        await session.execute(
            update(PipelineRun)
            .where(PipelineRun.id.in_(pipeline_ids))
            .values(
                status="failed",
                error="Backend restarted while the pipeline was running.",
                finished_at=now,
            )
        )
    await session.commit()
