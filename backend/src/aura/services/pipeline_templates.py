"""Pipeline-template parsing, validation, and serialization.

Templates are stored in the ``pipeline_templates`` table as canonical YAML.
Built-in seeds remain Markdown under ``pipelines/*/PIPELINE.md`` and are
converted to YAML when seeded. Legacy Markdown rows are converted by the
Alembic data migration; the parser still accepts Markdown so seeds and
unconverted rows keep working.

This module owns the syntax only; skill existence and MCP references are
validated by the caller.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

import yaml
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from aura.config import get_settings
from aura.models import PipelineTemplate
from aura.services.skills_service import SkillsService

logger = logging.getLogger(__name__)

MAX_CONTENT_CHARS = 65536
MAX_NOTES_CHARS = 8000
MAX_STEPS = 12
NAME_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$")
STEP_NAME_RE = re.compile(r"^[a-z][a-z0-9_-]*$")
SKILL_NAME_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$")
KEY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
MCP_NAME_RE = re.compile(r"^[^\s,{}]+$")
HEADER = ("step", "title", "skill", "deliverable")
STEP_FIELDS = ("name", "title", "skill", "deliverable")
STEP_KEYS = frozenset(STEP_FIELDS)
PROTECTED_PREFIXES = {".git", ".aura", ".claude", "var", "node_modules", ".env"}
FRONTMATTER_KEYS = {
    "name",
    "description",
    "runner",
    "tools",
    "mcp",
    "commit",
    "result_status",
}
TEMPLATE_KEYS = FRONTMATTER_KEYS | {"notes", "steps"}
TOOLS = {"read-only", "all", "none"}
RUNNERS = {"cliver"}
RESULT_STATUSES = {"reported"}
SEPARATOR_RE = re.compile(r"^:?-{3,}:?$")


class TemplateError(ValueError):
    """A pipeline template is malformed or references an unavailable skill."""


class TemplateConflictError(ValueError):
    """A template with the same name already exists."""


@dataclass(frozen=True)
class TemplateStep:
    name: str
    title: str
    skill: str
    deliverable: str


@dataclass(frozen=True)
class ParsedTemplate:
    name: str
    description: str
    runner: str
    tools: str
    mcp: str
    commit: bool
    result_status: str
    steps: tuple[TemplateStep, ...]
    notes: str = ""


def parse_template(content: str) -> ParsedTemplate:
    """Parse and validate one template in either storage format.

    Canonical rows are YAML documents. Markdown with frontmatter and a step
    table is still accepted for seed files and pre-migration rows.
    """
    _check_content_size(content)
    if _looks_like_legacy_markdown(content):
        try:
            data = yaml.safe_load(content)
        except yaml.YAMLError:
            data = None
        if isinstance(data, dict) and "steps" in data:
            return _template_from_mapping(data)
        return parse_legacy_markdown(content)
    try:
        data = yaml.safe_load(content)
    except yaml.YAMLError as exc:
        raise TemplateError(f"Template is not valid YAML: {exc}") from exc
    if not isinstance(data, dict):
        raise TemplateError("Template must be a YAML mapping.")
    return _template_from_mapping(data)


def parse_legacy_markdown(content: str) -> ParsedTemplate:
    """Parse the pre-YAML Markdown format used by built-in seed files."""
    _check_content_size(content)
    frontmatter, body = _split_frontmatter(content)
    data = _parse_frontmatter(frontmatter)
    steps, notes = _parse_step_table(body)
    return _build_template(data, steps, notes)


def parse_definition(data: Mapping[str, Any]) -> ParsedTemplate:
    """Validate a structured create/update payload."""
    if not isinstance(data, Mapping):
        raise TemplateError("Template definition must be a mapping.")
    return _template_from_mapping(data)


def render_template(template: ParsedTemplate) -> str:
    """Serialize a template to the canonical YAML stored in the database."""
    data = {
        "name": template.name,
        "description": template.description,
        "runner": template.runner,
        "tools": template.tools,
        "mcp": template.mcp,
        "commit": template.commit,
        "result_status": template.result_status,
        "notes": template.notes,
        "steps": [
            {
                "name": step.name,
                "title": step.title,
                "skill": step.skill,
                "deliverable": step.deliverable,
            }
            for step in template.steps
        ],
    }
    content = yaml.safe_dump(data, sort_keys=False, allow_unicode=True, default_flow_style=False)
    _check_content_size(content)
    return content


def render_legacy_markdown(template: ParsedTemplate) -> str:
    """Render the previous Markdown format (used by the migration downgrade)."""
    frontmatter = {
        "name": template.name,
        "description": template.description,
        "runner": template.runner,
        "tools": template.tools,
        "mcp": template.mcp,
        "commit": template.commit,
        "result_status": template.result_status,
    }
    lines = [
        "---",
        yaml.safe_dump(frontmatter, sort_keys=False, allow_unicode=True).strip(),
        "---",
        "",
    ]
    if template.notes:
        lines.extend([template.notes, ""])
    lines.extend(
        [
            "| Step | Title | Skill | Deliverable |",
            "|------|-------|-------|-------------|",
        ]
    )
    lines.extend(
        f"| {step.name} | {step.title} | {step.skill} | {step.deliverable} |"
        for step in template.steps
    )
    return "\n".join(lines) + "\n"


def convert_legacy_template(content: str) -> str:
    """Convert a legacy Markdown row to canonical YAML; leave YAML untouched."""
    if not _looks_like_legacy_markdown(content):
        return content
    return render_template(parse_legacy_markdown(content))


def validate_skills(template: ParsedTemplate, available_skill_names: set[str]) -> None:
    """Reject a template that references a skill Aura cannot load."""
    missing = sorted({step.skill for step in template.steps if step.skill not in available_skill_names})
    if missing:
        raise TemplateError(
            "Skill not available: " + ", ".join(missing) + ". Install or enable it in Skills."
        )


def render_deliverable(path: str, key: str) -> str:
    """Replace ``{key}`` with the requirement key and re-run safety checks."""
    if not isinstance(key, str) or not KEY_RE.fullmatch(key):
        raise TemplateError("Requirement key is not safe for a deliverable path.")
    rendered = path.replace("{key}", key)
    _validate_deliverable(rendered, allow_placeholder=False)
    return rendered


def _template_from_mapping(data: Mapping[str, Any]) -> ParsedTemplate:
    unknown = sorted(str(key) for key in set(data) - TEMPLATE_KEYS)
    if unknown:
        raise TemplateError("Unknown template key(s): " + ", ".join(unknown))
    return _build_template(data, _steps_from_mapping(data.get("steps")), _validated_notes(data))


def _build_template(
    data: Mapping[str, Any],
    steps: list[TemplateStep],
    notes: str,
) -> ParsedTemplate:
    return ParsedTemplate(
        name=_validated_name(data),
        description=_validated_description(data),
        runner=_choice(data, "runner", "cliver", RUNNERS),
        tools=_choice(data, "tools", "read-only", TOOLS),
        mcp=_validated_mcp(data),
        commit=_validated_commit(data),
        result_status=_choice(data, "result_status", "reported", RESULT_STATUSES),
        steps=tuple(steps),
        notes=_validated_notes_text(notes),
    )


def _steps_from_mapping(value: Any) -> list[TemplateStep]:
    if not isinstance(value, list):
        raise TemplateError("Template must contain a 'steps' list.")
    if not value:
        raise TemplateError("Template step list must contain at least one step.")
    if len(value) > MAX_STEPS:
        raise TemplateError(f"Template can contain at most {MAX_STEPS} steps.")
    rows: list[list[str]] = []
    for index, step in enumerate(value, start=1):
        if not isinstance(step, dict):
            raise TemplateError(f"Step {index} must be a mapping.")
        unknown = sorted(str(key) for key in set(step) - STEP_KEYS)
        if unknown:
            raise TemplateError(f"Step {index} has unknown field(s): " + ", ".join(unknown))
        missing = [key for key in STEP_FIELDS if key not in step]
        if missing:
            raise TemplateError(f"Step {index} is missing field(s): " + ", ".join(missing))
        for key in STEP_FIELDS:
            if not isinstance(step[key], str):
                raise TemplateError(f"Step {index} field '{key}' must be a string.")
        rows.append([step[key] for key in STEP_FIELDS])
    return _validated_steps(rows)


def _looks_like_legacy_markdown(content: str) -> bool:
    lines = content.splitlines()
    return bool(lines) and lines[0].strip() == "---"


def _check_content_size(content: str) -> None:
    if len(content) > MAX_CONTENT_CHARS:
        raise TemplateError(f"Template content exceeds the {MAX_CONTENT_CHARS}-character limit.")


def _split_frontmatter(content: str) -> tuple[str, str]:
    lines = content.splitlines()
    if not lines or lines[0].strip() != "---":
        raise TemplateError("Template must start with YAML frontmatter between --- markers.")
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            return "\n".join(lines[1:index]), "\n".join(lines[index + 1 :])
    raise TemplateError("Template frontmatter is not closed with a --- line.")


def _parse_frontmatter(frontmatter: str) -> dict[str, Any]:
    try:
        data = yaml.safe_load(frontmatter)
    except yaml.YAMLError as exc:
        raise TemplateError(f"Template frontmatter is not valid YAML: {exc}") from exc
    if not isinstance(data, dict):
        raise TemplateError("Template frontmatter must be a flat mapping.")
    unknown = sorted(set(data) - FRONTMATTER_KEYS)
    if unknown:
        raise TemplateError("Unknown frontmatter key(s): " + ", ".join(str(key) for key in unknown))
    if any(isinstance(value, (dict, list)) for value in data.values()):
        raise TemplateError("Template frontmatter values must be flat scalars.")
    return data


def _validated_name(data: Mapping[str, Any]) -> str:
    name = data.get("name")
    if not isinstance(name, str) or not name.strip():
        raise TemplateError("Frontmatter 'name' is required.")
    name = name.strip()
    if len(name) > 64 or not NAME_RE.fullmatch(name):
        raise TemplateError(
            "Frontmatter 'name' must be lowercase letters, digits, and hyphens (max 64)."
        )
    return name


def _validated_description(data: Mapping[str, Any]) -> str:
    description = data.get("description")
    if not isinstance(description, str) or not description.strip():
        raise TemplateError("Frontmatter 'description' is required.")
    description = description.strip()
    if len(description) > 1000:
        raise TemplateError("Frontmatter 'description' must be at most 1000 characters.")
    return description


def _validated_notes(data: Mapping[str, Any]) -> str:
    value = data.get("notes", "")
    if not isinstance(value, str):
        raise TemplateError("Template 'notes' must be a string.")
    return _validated_notes_text(value)


def _validated_notes_text(value: str) -> str:
    value = value.strip()
    if len(value) > MAX_NOTES_CHARS:
        raise TemplateError(f"Template 'notes' must be at most {MAX_NOTES_CHARS} characters.")
    return value


def _choice(data: Mapping[str, Any], key: str, default: str, allowed: set[str]) -> str:
    value = data.get(key, default)
    if not isinstance(value, str) or value not in allowed:
        raise TemplateError(f"Frontmatter '{key}' must be one of: {', '.join(sorted(allowed))}.")
    return value


def _validated_commit(data: Mapping[str, Any]) -> bool:
    value = data.get("commit", True)
    if not isinstance(value, bool):
        raise TemplateError("Frontmatter 'commit' must be true or false.")
    return value


def _validated_mcp(data: Mapping[str, Any]) -> str:
    value = data.get("mcp", "none")
    if not isinstance(value, str) or not value.strip():
        raise TemplateError("Frontmatter 'mcp' must be 'none', 'all', or a comma-separated list.")
    value = value.strip()
    if value in {"none", "all"}:
        return value
    names = [name.strip() for name in value.split(",")]
    if any(not name or not MCP_NAME_RE.fullmatch(name) for name in names):
        raise TemplateError("Frontmatter 'mcp' must be 'none', 'all', or a comma-separated list.")
    return ",".join(names)


def _parse_step_table(body: str) -> tuple[list[TemplateStep], str]:
    lines = body.splitlines()
    for start in range(len(lines)):
        header = _cells(lines[start])
        if tuple(cell.lower() for cell in header) != HEADER:
            continue
        if start + 1 >= len(lines):
            raise TemplateError("Template step table is missing its separator row.")
        separator = _cells(lines[start + 1])
        if len(separator) != 4 or any(not SEPARATOR_RE.fullmatch(cell) for cell in separator):
            raise TemplateError("Template step table is missing its separator row.")
        rows: list[list[str]] = []
        for line in lines[start + 2 :]:
            if not line.lstrip().startswith("|"):
                break
            rows.append(_cells(line))
        if not rows:
            raise TemplateError("Template step table must contain at least one step.")
        if len(rows) > MAX_STEPS:
            raise TemplateError(f"Template can contain at most {MAX_STEPS} steps.")
        notes_lines = lines[:start] + lines[start + 2 + len(rows) :]
        return _validated_steps(rows), "\n".join(notes_lines).strip()
    raise TemplateError("Template must contain a step table with the required header.")


def _cells(line: str) -> list[str]:
    stripped = line.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|"):
        stripped = stripped[:-1]
    return [cell.strip() for cell in stripped.split("|")]


def _validated_steps(rows: list[list[str]]) -> list[TemplateStep]:
    steps: list[TemplateStep] = []
    names: set[str] = set()
    deliverables: set[str] = set()
    for row in rows:
        if len(row) != 4:
            raise TemplateError("Every template step row must have exactly four columns.")
        name, title, skill, deliverable = row
        if not STEP_NAME_RE.fullmatch(name) or len(name) > 60:
            raise TemplateError(f"Invalid step name '{name}'.")
        if not title or len(title) > 200:
            raise TemplateError(f"Step '{name}' needs a title of at most 200 characters.")
        if not SKILL_NAME_RE.fullmatch(skill) or len(skill) > 150:
            raise TemplateError(f"Step '{name}' has an invalid skill name.")
        _validate_deliverable(deliverable, allow_placeholder=True)
        if name in names:
            raise TemplateError(f"Duplicate step name '{name}'.")
        if deliverable in deliverables:
            raise TemplateError(f"Duplicate deliverable '{deliverable}'.")
        names.add(name)
        deliverables.add(deliverable)
        steps.append(TemplateStep(name=name, title=title, skill=skill, deliverable=deliverable))
    return steps


class PipelineTemplatesService:
    """CRUD and validation for database-backed templates."""

    async def list(
        self,
        session: AsyncSession,
        enabled_skill_names: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        rows = (
            (await session.execute(select(PipelineTemplate).order_by(PipelineTemplate.name))).scalars().all()
        )
        return [self._view(row, enabled_skill_names) for row in sorted(rows, key=lambda item: item.name)]

    async def get(self, session: AsyncSession, name: str) -> dict[str, Any]:
        if not isinstance(name, str) or not NAME_RE.fullmatch(name):
            raise KeyError("Template not found")
        row = await self._find(session, name)
        if row is None:
            raise KeyError("Template not found")
        view = self._view(row, None)
        view["content"] = row.content
        return view

    async def create(self, session: AsyncSession, definition: Mapping[str, Any]) -> PipelineTemplate:
        template = parse_definition(definition)
        validate_skills(template, self._available_skills())
        if await self._find(session, template.name) is not None:
            raise TemplateConflictError(f"Template '{template.name}' already exists.")
        row = PipelineTemplate(name=template.name, content=render_template(template), source="user")
        session.add(row)
        try:
            await session.commit()
        except IntegrityError as exc:
            await session.rollback()
            raise TemplateConflictError(f"Template '{template.name}' already exists.") from exc
        await session.refresh(row)
        return row

    async def update(
        self,
        session: AsyncSession,
        name: str,
        definition: Mapping[str, Any],
    ) -> PipelineTemplate:
        if not isinstance(name, str) or not NAME_RE.fullmatch(name):
            raise KeyError("Template not found")
        template = parse_definition(definition)
        if template.name != name:
            raise TemplateError("Template 'name' must match the template being updated.")
        validate_skills(template, self._available_skills())
        row = await self._find(session, name)
        if row is None:
            raise KeyError("Template not found")
        row.content = render_template(template)
        await session.commit()
        await session.refresh(row)
        return row

    def _view(self, row: PipelineTemplate, enabled_skill_names: set[str] | None) -> dict[str, Any]:
        view: dict[str, Any] = {
            "name": row.name,
            "description": "",
            "runner": "cliver",
            "tools": "read-only",
            "mcp": "none",
            "commit": True,
            "result_status": "reported",
            "notes": "",
            "steps": [],
            "source": row.source,
            "valid": True,
            "error": None,
            "template": None,
        }
        try:
            template = parse_template(row.content)
            if enabled_skill_names is not None:
                validate_skills(template, enabled_skill_names)
        except TemplateError as exc:
            view["valid"] = False
            view["error"] = str(exc)
            return view
        view.update(
            {
                "template": template,
                "description": template.description,
                "runner": template.runner,
                "tools": template.tools,
                "mcp": template.mcp,
                "commit": template.commit,
                "result_status": template.result_status,
                "notes": template.notes,
                "steps": [step.__dict__.copy() for step in template.steps],
            }
        )
        return view

    async def _find(self, session: AsyncSession, name: str) -> PipelineTemplate | None:
        rows = (await session.execute(select(PipelineTemplate).order_by(PipelineTemplate.name))).scalars().all()
        return next((row for row in rows if row.name == name), None)

    def _available_skills(self) -> set[str]:
        return {info.name for info in SkillsService().scan_filesystem()}


async def seed_pipeline_templates(session: AsyncSession, root: Path | None = None) -> None:
    """Insert built-in templates that do not exist yet.

    Seeds stay Markdown; they are stored as canonical YAML. Existing rows,
    including user edits to a built-in, are never touched. Malformed seeds and
    directory/name mismatches are logged and skipped.
    """
    directory = root or get_settings().pipelines_dir
    if not directory.exists():
        return
    added = False
    for seed_file in sorted(directory.glob("*/PIPELINE.md")):
        try:
            content = seed_file.read_text(encoding="utf-8")
            template = parse_template(content)
        except (OSError, UnicodeError, TemplateError) as exc:
            logger.warning("Skipping invalid pipeline seed %s: %s", seed_file, exc)
            continue
        if template.name != seed_file.parent.name:
            logger.warning(
                "Skipping pipeline seed %s: frontmatter name '%s' must match its directory.",
                seed_file,
                template.name,
            )
            continue
        if await PipelineTemplatesService()._find(session, template.name) is not None:
            continue
        session.add(
            PipelineTemplate(name=template.name, content=render_template(template), source="builtin")
        )
        added = True
    if added:
        await session.commit()


def _validate_deliverable(value: str, *, allow_placeholder: bool) -> None:
    if not value or len(value) > 300 or not value.endswith(".md"):
        raise TemplateError("Deliverable must be a relative .md path of at most 300 characters.")
    if "\\" in value:
        raise TemplateError("Deliverable must use POSIX separators.")
    rendered = value.replace("{key}", "REQ-KEY") if allow_placeholder else value
    if "{" in rendered or "}" in rendered:
        raise TemplateError("Deliverable may only use the {key} placeholder.")
    path = PurePosixPath(rendered)
    if path.is_absolute() or ".." in path.parts or not path.parts:
        raise TemplateError("Deliverable must stay inside the repository.")
    if any(part.startswith(".") for part in path.parts):
        raise TemplateError("Deliverable cannot contain hidden path segments.")
    if path.parts[0] in PROTECTED_PREFIXES:
        raise TemplateError("Deliverable uses a protected path.")
