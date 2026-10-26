"""Pipeline template parsing and validation."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
import yaml

from aura.models import PipelineTemplate
from aura.services.pipeline_templates import (
    PipelineTemplatesService,
    TemplateConflictError,
    TemplateError,
    convert_legacy_template,
    parse_definition,
    parse_legacy_markdown,
    parse_template,
    render_deliverable,
    render_legacy_markdown,
    render_template,
    seed_pipeline_templates,
    validate_skills,
)
from aura.services.skills_service import SkillsService

VALID = """---
name: idea-report
description: Turn a raw business idea into a market, competitor, and economics report.
runner: cliver
tools: read-only
mcp: all
commit: true
result_status: reported
---

# Idea report

Human documentation only.

| Step | Title | Skill | Deliverable |
|------|-------|-------|-------------|
| market | Market landscape | market-analysis | docs/reports/{key}-market.md |
| competitors | Competitor landscape | competitor-scan | docs/reports/{key}-competitors.md |
| economics | Cost and revenue model | unit-economics | docs/reports/{key}-economics.md |
| report | Business report | business-report | docs/reports/{key}-business-report.md |
"""

YAML_TEMPLATE = """name: idea-report
description: Turn a raw business idea into a market, competitor, and economics report.
runner: cliver
tools: read-only
mcp: all
commit: true
result_status: reported
notes: |
  Human documentation only.
steps:
  - name: market
    title: Market landscape
    skill: market-analysis
    deliverable: docs/reports/{key}-market.md
  - name: competitors
    title: Competitor landscape
    skill: competitor-scan
    deliverable: docs/reports/{key}-competitors.md
  - name: economics
    title: Cost and revenue model
    skill: unit-economics
    deliverable: docs/reports/{key}-economics.md
  - name: report
    title: Business report
    skill: business-report
    deliverable: docs/reports/{key}-business-report.md
"""


def _definition(**overrides: object) -> dict[str, object]:
    data: dict[str, object] = {
        "name": "idea-report",
        "description": "Turn a raw business idea into a market, competitor, and economics report.",
        "runner": "cliver",
        "tools": "read-only",
        "mcp": "all",
        "commit": True,
        "result_status": "reported",
        "notes": "Human documentation only.",
        "steps": [
            {
                "name": "market",
                "title": "Market landscape",
                "skill": "market-analysis",
                "deliverable": "docs/reports/{key}-market.md",
            },
            {
                "name": "competitors",
                "title": "Competitor landscape",
                "skill": "competitor-scan",
                "deliverable": "docs/reports/{key}-competitors.md",
            },
            {
                "name": "economics",
                "title": "Cost and revenue model",
                "skill": "unit-economics",
                "deliverable": "docs/reports/{key}-economics.md",
            },
            {
                "name": "report",
                "title": "Business report",
                "skill": "business-report",
                "deliverable": "docs/reports/{key}-business-report.md",
            },
        ],
    }
    data.update(overrides)
    return data


def test_parses_legacy_markdown_template() -> None:
    template = parse_template(VALID)

    assert template.name == "idea-report"
    assert template.description == "Turn a raw business idea into a market, competitor, and economics report."
    assert template.runner == "cliver"
    assert template.tools == "read-only"
    assert template.mcp == "all"
    assert template.commit is True
    assert template.result_status == "reported"
    assert [step.name for step in template.steps] == ["market", "competitors", "economics", "report"]
    assert template.steps[0].title == "Market landscape"
    assert template.steps[0].skill == "market-analysis"
    assert template.steps[0].deliverable == "docs/reports/{key}-market.md"


def test_legacy_markdown_captures_body_as_notes() -> None:
    template = parse_legacy_markdown(VALID)

    assert template.notes == "# Idea report\n\nHuman documentation only."


def test_parses_yaml_template() -> None:
    template = parse_template(YAML_TEMPLATE)

    assert template.name == "idea-report"
    assert template.notes == "Human documentation only."
    assert [step.name for step in template.steps] == ["market", "competitors", "economics", "report"]
    assert template.steps[3].skill == "business-report"


def test_parse_definition_accepts_structured_mapping() -> None:
    template = parse_definition(_definition())

    assert template.name == "idea-report"
    assert template.notes == "Human documentation only."
    assert [step.name for step in template.steps] == ["market", "competitors", "economics", "report"]


def test_render_template_round_trips() -> None:
    template = parse_definition(_definition())

    rendered = render_template(template)

    stored = yaml.safe_load(rendered)
    assert stored["steps"][0]["skill"] == "market-analysis"
    assert stored["notes"] == "Human documentation only."
    assert parse_template(rendered) == template


def test_convert_legacy_template_returns_canonical_yaml() -> None:
    converted = convert_legacy_template(VALID)

    stored = yaml.safe_load(converted)
    assert stored["notes"] == "# Idea report\n\nHuman documentation only."
    assert stored["steps"][0]["name"] == "market"
    assert convert_legacy_template(converted) == converted


def test_convert_legacy_template_rejects_malformed_markdown() -> None:
    with pytest.raises(TemplateError):
        convert_legacy_template("---\nname: x\n---\n\nNo step table.\n")


def test_render_legacy_markdown_round_trips() -> None:
    template = parse_definition(_definition())

    markdown = render_legacy_markdown(template)

    assert markdown.startswith("---\n")
    assert parse_legacy_markdown(markdown) == template


@pytest.mark.parametrize(
    "content",
    [
        "no frontmatter\n",
        "---\nname: x\ndescription: y\n",
        "---\n- a\n- b\n---\n",
    ],
)
def test_rejects_missing_or_non_mapping_frontmatter(content: str) -> None:
    with pytest.raises(TemplateError):
        parse_template(content)


def test_rejects_unknown_frontmatter_key() -> None:
    content = VALID.replace("runner: cliver\n", "runner: cliver\ncomit: false\n", 1)
    with pytest.raises(TemplateError, match="comit"):
        parse_template(content)


def test_rejects_invalid_name() -> None:
    with pytest.raises(TemplateError, match="name"):
        parse_template(VALID.replace("name: idea-report", "name: Idea Report", 1))


@pytest.mark.parametrize(
    ("old", "new", "match"),
    [
        ("tools: read-only", "tools: everything", "tools"),
        ("mcp: all", "mcp: ,", "mcp"),
        ("runner: cliver", "runner: shell", "runner"),
        ("result_status: reported", "result_status: done", "result_status"),
        ("commit: true", "commit: maybe", "commit"),
    ],
)
def test_rejects_invalid_flags(old: str, new: str, match: str) -> None:
    with pytest.raises(TemplateError, match=match):
        parse_template(VALID.replace(old, new, 1))


def test_rejects_missing_step_table() -> None:
    content = VALID.split("| Step |", 1)[0]
    with pytest.raises(TemplateError, match="at least one|step"):
        parse_template(content)


def test_rejects_wrong_table_header() -> None:
    content = VALID.replace("| Step | Title | Skill | Deliverable |", "| Name | Title | Skill | Deliverable |")
    with pytest.raises(TemplateError, match="header"):
        parse_template(content)


def test_rejects_wrong_column_count() -> None:
    content = VALID.replace(
        "| market | Market landscape | market-analysis | docs/reports/{key}-market.md |",
        "| market | Market landscape | market-analysis |",
    )
    with pytest.raises(TemplateError, match="four columns"):
        parse_template(content)


def test_rejects_zero_steps() -> None:
    content = VALID.replace(
        "| market | Market landscape | market-analysis | docs/reports/{key}-market.md |\n"
        "| competitors | Competitor landscape | competitor-scan | docs/reports/{key}-competitors.md |\n"
        "| economics | Cost and revenue model | unit-economics | docs/reports/{key}-economics.md |\n"
        "| report | Business report | business-report | docs/reports/{key}-business-report.md |\n",
        "",
    )
    with pytest.raises(TemplateError, match="at least one"):
        parse_template(content)


def test_rejects_too_many_steps() -> None:
    rows = "".join(
        f"| step{i} | Title {i} | market-analysis | docs/reports/{{key}}-{i}.md |\n" for i in range(13)
    )
    content = VALID.split("| Step |", 1)[0] + (
        "| Step | Title | Skill | Deliverable |\n|------|-------|-------|-------------|\n" + rows
    )
    with pytest.raises(TemplateError, match="at most 12"):
        parse_template(content)


def test_rejects_duplicate_step_names() -> None:
    content = VALID.replace("| competitors | Competitor landscape |", "| market | Competitor landscape |")
    with pytest.raises(TemplateError, match="Duplicate step"):
        parse_template(content)


def test_rejects_invalid_step_name() -> None:
    content = VALID.replace("| market | Market landscape |", "| 1market | Market landscape |")
    with pytest.raises(TemplateError, match="step name"):
        parse_template(content)


def test_rejects_invalid_skill_name() -> None:
    content = VALID.replace("market-analysis | docs/reports", "Market Analysis | docs/reports", 1)
    with pytest.raises(TemplateError, match="skill"):
        parse_template(content)


def test_rejects_duplicate_deliverables() -> None:
    content = VALID.replace(
        "docs/reports/{key}-competitors.md", "docs/reports/{key}-market.md", 1
    )
    with pytest.raises(TemplateError, match="Duplicate deliverable"):
        parse_template(content)


@pytest.mark.parametrize(
    "deliverable",
    [
        "/tmp/report.md",
        "../report.md",
        "docs\\report.md",
        "docs/report.txt",
        ".git/report.md",
        ".aura/report.md",
        ".claude/report.md",
        "var/report.md",
        "node_modules/report.md",
        ".env",
        "docs/{slug}-report.md",
    ],
)
def test_rejects_unsafe_deliverable(deliverable: str) -> None:
    content = VALID.replace("docs/reports/{key}-market.md", deliverable, 1)
    with pytest.raises(TemplateError):
        parse_template(content)


def test_validate_skills_accepts_known_skill() -> None:
    template = parse_template(VALID)
    validate_skills(template, {"market-analysis", "competitor-scan", "unit-economics", "business-report"})


def test_validate_skills_rejects_missing_skill() -> None:
    template = parse_template(VALID)
    with pytest.raises(TemplateError, match="Skill not available"):
        validate_skills(template, {"market-analysis"})


def test_render_deliverable_replaces_key() -> None:
    assert render_deliverable("docs/reports/{key}-market.md", "REQ-001") == "docs/reports/REQ-001-market.md"


@pytest.mark.parametrize("key", ["../x", "a/b", "a\\b", ".hidden", "has space", ""])
def test_render_deliverable_rejects_unsafe_key(key: str) -> None:
    with pytest.raises(TemplateError):
        render_deliverable("docs/reports/{key}-market.md", key)


def test_rejects_oversized_content() -> None:
    with pytest.raises(TemplateError, match="65536"):
        parse_template(VALID + ("x" * 65536))


# --- YAML validation --------------------------------------------------------


def test_rejects_non_mapping_yaml() -> None:
    with pytest.raises(TemplateError, match="mapping"):
        parse_template("- a\n- b\n")


def test_rejects_unknown_yaml_key() -> None:
    content = YAML_TEMPLATE.replace("runner: cliver\n", "runner: cliver\ncomit: false\n", 1)
    with pytest.raises(TemplateError, match="comit"):
        parse_template(content)


def test_rejects_yaml_without_steps() -> None:
    with pytest.raises(TemplateError, match="steps"):
        parse_template(YAML_TEMPLATE.split("steps:", 1)[0])


def test_rejects_empty_yaml_steps() -> None:
    content = YAML_TEMPLATE.split("steps:", 1)[0] + "steps: []\n"
    with pytest.raises(TemplateError, match="at least one"):
        parse_template(content)


def test_rejects_yaml_step_not_a_mapping() -> None:
    content = YAML_TEMPLATE.split("steps:", 1)[0] + "steps:\n  - market\n"
    with pytest.raises(TemplateError, match="mapping"):
        parse_template(content)


def test_rejects_yaml_step_missing_field() -> None:
    content = YAML_TEMPLATE.replace("    title: Market landscape\n", "", 1)
    with pytest.raises(TemplateError, match="title"):
        parse_template(content)


def test_rejects_yaml_step_unknown_field() -> None:
    content = YAML_TEMPLATE.replace("    title: Market landscape\n", "    title: Market landscape\n    extra: x\n", 1)
    with pytest.raises(TemplateError, match="extra"):
        parse_template(content)


def test_rejects_yaml_step_non_string_field() -> None:
    content = YAML_TEMPLATE.replace("    title: Market landscape\n", "    title: 3\n", 1)
    with pytest.raises(TemplateError, match="title"):
        parse_template(content)


def test_rejects_yaml_too_many_steps() -> None:
    steps = "".join(
        f"  - name: step{i}\n    title: Title {i}\n    skill: market-analysis\n"
        f"    deliverable: docs/reports/{{key}}-{i}.md\n"
        for i in range(13)
    )
    content = YAML_TEMPLATE.split("steps:", 1)[0] + "steps:\n" + steps
    with pytest.raises(TemplateError, match="at most 12"):
        parse_template(content)


def test_rejects_non_string_notes() -> None:
    content = YAML_TEMPLATE.replace("notes: |\n  Human documentation only.\n", "notes: 42\n", 1)
    with pytest.raises(TemplateError, match="notes"):
        parse_template(content)


def test_rejects_oversized_notes() -> None:
    content = YAML_TEMPLATE.replace("  Human documentation only.\n", "  " + "x" * 8001 + "\n", 1)
    with pytest.raises(TemplateError, match="notes"):
        parse_template(content)


def test_rejects_malformed_yaml() -> None:
    with pytest.raises(TemplateError, match="valid YAML"):
        parse_template("name: [unclosed\n")


def test_parse_definition_rejects_unknown_key() -> None:
    with pytest.raises(TemplateError, match="comit"):
        parse_definition(_definition(comit=True))


def test_parse_definition_rejects_non_list_steps() -> None:
    with pytest.raises(TemplateError, match="steps"):
        parse_definition(_definition(steps="market"))


def test_parse_definition_rejects_empty_steps() -> None:
    with pytest.raises(TemplateError, match="at least one"):
        parse_definition(_definition(steps=[]))


# --- template service -------------------------------------------------------

SKILLS = {
    "market-analysis",
    "competitor-scan",
    "unit-economics",
    "business-report",
}


class _Result:
    def __init__(self, rows: list[PipelineTemplate]) -> None:
        self._rows = rows

    def scalars(self) -> _Result:
        return self

    def all(self) -> list[PipelineTemplate]:
        return self._rows


class _Session:
    def __init__(self, rows: list[PipelineTemplate] | None = None) -> None:
        self.rows = list(rows or [])
        self.added: list[PipelineTemplate] = []
        self.commits = 0

    async def execute(self, statement) -> _Result:  # noqa: ANN001
        return _Result(list(self.rows))

    def add(self, row: PipelineTemplate) -> None:
        self.rows.append(row)
        self.added.append(row)

    async def commit(self) -> None:
        self.commits += 1

    async def refresh(self, row: PipelineTemplate) -> None:
        return None


def _patch_skills(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        SkillsService,
        "scan_filesystem",
        lambda self: [SimpleNamespace(name=name) for name in SKILLS],
    )


def _row(name: str = "idea-report", content: str = YAML_TEMPLATE, source: str = "builtin") -> PipelineTemplate:
    return PipelineTemplate(id=f"id-{name}", name=name, content=content, source=source)


async def test_list_returns_invalid_rows_without_hiding_valid_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_skills(monkeypatch)
    session = _Session([_row(), _row("broken", "not a template", "user")])

    items = await PipelineTemplatesService().list(session, SKILLS)

    assert [item["name"] for item in items] == ["broken", "idea-report"]
    assert items[0]["valid"] is False
    assert items[0]["error"]
    assert items[1]["valid"] is True
    assert items[1]["template"].steps[0].skill == "market-analysis"
    assert items[1]["notes"] == "Human documentation only."


async def test_list_parses_legacy_markdown_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_skills(monkeypatch)
    session = _Session([_row(content=VALID)])

    items = await PipelineTemplatesService().list(session, SKILLS)

    assert items[0]["valid"] is True
    assert items[0]["template"].steps[0].name == "market"


async def test_list_marks_missing_or_disabled_skill_invalid(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_skills(monkeypatch)
    session = _Session([_row()])

    items = await PipelineTemplatesService().list(session, {"market-analysis"})

    assert items[0]["valid"] is False
    assert "competitor-scan" in items[0]["error"]


async def test_get_returns_content_for_invalid_template(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_skills(monkeypatch)
    session = _Session([_row("broken", "not a template", "user")])

    item = await PipelineTemplatesService().get(session, "broken")

    assert item["valid"] is False
    assert item["content"] == "not a template"
    assert item["source"] == "user"


async def test_get_missing_or_invalid_name_raises_key_error(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_skills(monkeypatch)
    service = PipelineTemplatesService()
    with pytest.raises(KeyError):
        await service.get(_Session(), "missing")
    with pytest.raises(KeyError):
        await service.get(_Session(), "../escape")


async def test_create_stores_canonical_yaml(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_skills(monkeypatch)
    session = _Session()
    template = await PipelineTemplatesService().create(session, _definition())

    assert template.source == "user"
    assert template.name == "idea-report"
    stored = yaml.safe_load(template.content)
    assert stored["name"] == "idea-report"
    assert stored["notes"] == "Human documentation only."
    assert stored["steps"][0]["skill"] == "market-analysis"
    assert session.added == [template]
    assert session.commits == 1


async def test_create_rejects_duplicate_name(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_skills(monkeypatch)
    with pytest.raises(TemplateConflictError):
        await PipelineTemplatesService().create(_Session([_row()]), _definition())


async def test_create_rejects_missing_skill(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_skills(monkeypatch)
    steps = [dict(_definition()["steps"][0])]  # type: ignore[index]
    steps[0]["skill"] = "other-skill"
    with pytest.raises(TemplateError, match="Skill not available"):
        await PipelineTemplatesService().create(_Session(), _definition(steps=steps))


async def test_update_replaces_content_and_keeps_source(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_skills(monkeypatch)
    session = _Session([_row()])
    definition = _definition(description="Updated description.")
    template = await PipelineTemplatesService().update(session, "idea-report", definition)

    stored = yaml.safe_load(template.content)
    assert stored["description"] == "Updated description."
    assert template.source == "builtin"
    assert session.commits == 1


async def test_update_rejects_name_mismatch(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_skills(monkeypatch)
    with pytest.raises(TemplateError, match="name"):
        await PipelineTemplatesService().update(_Session([_row()]), "other", _definition())


async def test_update_missing_row_raises_key_error(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_skills(monkeypatch)
    with pytest.raises(KeyError):
        await PipelineTemplatesService().update(_Session(), "idea-report", _definition())


def test_seed_stores_builtin_as_yaml_and_is_idempotent(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_skills(monkeypatch)
    seed = tmp_path / "idea-report"
    seed.mkdir()
    (seed / "PIPELINE.md").write_text(VALID, encoding="utf-8")

    async def scenario() -> None:
        session = _Session()
        await seed_pipeline_templates(session, tmp_path)
        await seed_pipeline_templates(session, tmp_path)
        assert len(session.added) == 1
        assert session.added[0].source == "builtin"
        stored = yaml.safe_load(session.added[0].content)
        assert stored["notes"] == "# Idea report\n\nHuman documentation only."
        assert stored["steps"][0]["name"] == "market"

    import asyncio

    asyncio.run(scenario())


def test_seed_never_overwrites_edited_row(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_skills(monkeypatch)
    seed = tmp_path / "idea-report"
    seed.mkdir()
    (seed / "PIPELINE.md").write_text(VALID, encoding="utf-8")

    async def scenario() -> None:
        session = _Session([_row(content="edited")])
        await seed_pipeline_templates(session, tmp_path)
        assert session.added == []
        assert session.rows[0].content == "edited"

    import asyncio

    asyncio.run(scenario())


def test_seed_skips_name_mismatch_and_malformed(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_skills(monkeypatch)
    for name, content in (("wrong", VALID), ("broken", "not a template")):
        seed = tmp_path / name
        seed.mkdir()
        (seed / "PIPELINE.md").write_text(content, encoding="utf-8")

    async def scenario() -> None:
        session = _Session()
        await seed_pipeline_templates(session, tmp_path)
        assert session.added == []

    import asyncio

    asyncio.run(scenario())
