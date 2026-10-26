from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from types import SimpleNamespace

import httpx
import pytest

from aura.api import pipeline as pipeline_api
from aura.api import pipeline_templates as templates_api
from aura.api import runs as runs_api
from aura.db import get_session
from aura.main import create_app
from aura.models import AgentRun, PipelineRun, StageRun
from aura.schemas import AgentRunOut, PipelineRunOut, StageRunOut
from aura.services.pipeline_templates import TemplateConflictError, TemplateError


class FakeSession:
    def __init__(self, rows: dict | None = None) -> None:
        self.rows = rows or {}
        self.commits = 0

    async def get(self, model, key):  # noqa: ANN001, ANN202
        return self.rows.get((model, key))

    async def execute(self, statement):  # noqa: ANN001, ANN202
        raise AssertionError("Unexpected query in an API test")

    async def commit(self) -> None:
        self.commits += 1

    async def refresh(self, row) -> None:  # noqa: ANN001
        return None

    async def rollback(self) -> None:
        return None


def _session_factory(session: FakeSession):
    async def _override() -> AsyncIterator[FakeSession]:
        yield session

    return _override


@pytest.fixture
def session() -> FakeSession:
    return FakeSession()


@pytest.fixture
def app(session: FakeSession):
    application = create_app(startup=False)
    application.dependency_overrides[get_session] = _session_factory(session)
    return application


async def _client(app) -> httpx.AsyncClient:  # noqa: ANN001
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


def _run_out(kind: str = "skill") -> PipelineRunOut:
    return PipelineRunOut(
        id="p1",
        project_id="proj",
        requirement_id="req",
        status="queued",
        auto_mode=True,
        created_at=datetime.now(UTC),
        kind=kind,
    )


def _agent_out() -> AgentRunOut:
    return AgentRunOut(
        id="a1",
        project_id="proj",
        stage="market",
        status="running",
        prompt="",
        system_prompt="",
        command="",
        workspace="",
        created_at=datetime.now(UTC),
    )


VIEW = {
    "name": "idea-report",
    "description": "Market report",
    "runner": "cliver",
    "tools": "read-only",
    "mcp": "none",
    "commit": True,
    "result_status": "reported",
    "notes": "Human documentation only.",
    "steps": [
        {
            "name": "market",
            "title": "Market",
            "skill": "market-analysis",
            "deliverable": "docs/reports/{key}-market.md",
        }
    ],
    "source": "builtin",
    "valid": True,
    "error": None,
    "template": object(),
}


class FakeTemplates:
    def __init__(self) -> None:
        self.created: list[dict] = []
        self.updated: list[tuple[str, dict]] = []

    async def list(self, session, enabled_skill_names=None):  # noqa: ANN001
        return [dict(VIEW)]

    async def get(self, session, name):  # noqa: ANN001
        if name == "missing":
            raise KeyError("Template not found")
        return {**VIEW, "content": "name: idea-report\nsteps:\n  - name: market\n"}

    async def create(self, session, definition):  # noqa: ANN001
        self.created.append(definition)
        if definition["name"] == "conflict":
            raise TemplateConflictError("Template 'idea-report' already exists.")
        if definition["name"] == "invalid":
            raise TemplateError("Template steps are missing.")
        return SimpleNamespace(name=definition["name"])

    async def update(self, session, name, definition):  # noqa: ANN001
        self.updated.append((name, definition))
        if definition["description"] == "invalid":
            raise TemplateError("Template steps are missing.")
        return SimpleNamespace(name=name)


class FakeSkills:
    async def list(self, session):  # noqa: ANN001
        return [SimpleNamespace(name="market-analysis", enabled=True)]


def _definition(**overrides: object) -> dict[str, object]:
    data: dict[str, object] = {
        "name": "idea-report",
        "description": "Market report",
        "steps": [
            {
                "name": "market",
                "title": "Market",
                "skill": "market-analysis",
                "deliverable": "docs/reports/{key}-market.md",
            }
        ],
    }
    data.update(overrides)
    return data


@pytest.fixture(autouse=True)
def _template_fakes(monkeypatch: pytest.MonkeyPatch) -> FakeTemplates:
    fake = FakeTemplates()
    monkeypatch.setattr(templates_api, "service", fake)
    monkeypatch.setattr(templates_api, "skills", FakeSkills())
    return fake


def test_pipeline_and_stage_outputs_expose_skill_fields() -> None:
    run = _run_out()
    assert run.kind == "skill"
    assert run.template is None
    assert run.commit_sha is None

    stage = StageRunOut(
        id="s1",
        pipeline_run_id="p1",
        stage="market",
        status="pending",
        attempt=1,
    )
    assert stage.title == ""


async def test_list_templates_returns_views_without_internal_objects(app) -> None:
    async with await _client(app) as client:
        response = await client.get("/api/pipeline-templates")

    assert response.status_code == 200
    payload = response.json()
    assert payload[0]["name"] == "idea-report"
    assert payload[0]["steps"][0]["skill"] == "market-analysis"
    assert "template" not in payload[0]
    assert "content" not in payload[0]
    assert "notes" not in payload[0]


async def test_get_template_returns_yaml_content_notes_and_404s_when_missing(app) -> None:
    async with await _client(app) as client:
        found = await client.get("/api/pipeline-templates/idea-report")
        missing = await client.get("/api/pipeline-templates/missing")

    assert found.status_code == 200
    assert found.json()["content"].startswith("name: idea-report")
    assert found.json()["notes"] == "Human documentation only."
    assert missing.status_code == 404
    assert missing.json()["detail"] == "Template not found"


async def test_create_template_passes_definition_to_service(app, _template_fakes) -> None:
    payload = _definition()

    async with await _client(app) as client:
        created = await client.post("/api/pipeline-templates", json=payload)

    assert created.status_code == 201
    assert created.json()["source"] == "builtin"
    assert _template_fakes.created[0]["name"] == "idea-report"
    assert _template_fakes.created[0]["steps"] == payload["steps"]
    assert _template_fakes.created[0]["runner"] == "cliver"


async def test_create_template_maps_invalid_and_conflict(app) -> None:
    async with await _client(app) as client:
        invalid = await client.post(
            "/api/pipeline-templates", json=_definition(name="invalid")
        )
        conflict = await client.post(
            "/api/pipeline-templates", json=_definition(name="conflict")
        )

    assert invalid.status_code == 400
    assert invalid.json()["detail"] == "Template steps are missing."
    assert conflict.status_code == 409
    assert "already exists" in conflict.json()["detail"]


async def test_create_template_rejects_malformed_definition(app) -> None:
    malformed = _definition()
    del malformed["steps"]
    extra_step_key = _definition(
        steps=[
            {
                "name": "market",
                "title": "Market",
                "skill": "market-analysis",
                "deliverable": "docs/reports/{key}-market.md",
                "extra": True,
            }
        ]
    )

    async with await _client(app) as client:
        missing_steps = await client.post("/api/pipeline-templates", json=malformed)
        unknown_step_key = await client.post(
            "/api/pipeline-templates", json=extra_step_key
        )

    assert missing_steps.status_code == 422
    assert unknown_step_key.status_code == 422


async def test_update_template_maps_200_400_and_404(app, _template_fakes) -> None:
    payload = _definition(description="Updated report")

    async with await _client(app) as client:
        updated = await client.put(
            "/api/pipeline-templates/idea-report", json=payload
        )
        invalid = await client.put(
            "/api/pipeline-templates/idea-report", json=_definition(description="invalid")
        )
        missing = await client.put(
            "/api/pipeline-templates/missing", json=payload
        )

    assert updated.status_code == 200
    assert updated.json()["name"] == "idea-report"
    assert [name for name, _ in _template_fakes.updated] == ["idea-report", "idea-report"]
    assert _template_fakes.updated[0][1]["description"] == "Updated report"
    assert invalid.status_code == 400
    assert missing.status_code == 404


async def test_start_skill_pipeline_returns_202(app, monkeypatch: pytest.MonkeyPatch, session) -> None:
    async def fake_start(_session, requirement_id, template):
        return SimpleNamespace(id="p1", kind="skill")

    async def fake_to_out(_session, _pipeline):
        return _run_out()

    monkeypatch.setattr(pipeline_api.skill_engine, "start", fake_start)
    monkeypatch.setattr(pipeline_api, "_to_out", fake_to_out)

    async with await _client(app) as client:
        response = await client.post(
            "/api/requirements/req/skill-pipeline", json={"template": "idea-report"}
        )

    assert response.status_code == 202
    assert response.json()["kind"] == "skill"


@pytest.mark.parametrize(
    ("error_name", "message", "status"),
    [
        ("SkillPipelineNotFound", "Requirement not found", 404),
        ("SkillPipelineConflict", "A pipeline is already running", 409),
        ("SkillPipelineError", "Frontmatter is missing.", 400),
    ],
)
async def test_start_skill_pipeline_maps_guards(
    app,
    monkeypatch: pytest.MonkeyPatch,
    error_name: str,
    message: str,
    status: int,
) -> None:
    error_type = getattr(pipeline_api, error_name)

    async def fake_start(*_args, **_kwargs):
        raise error_type(message)

    monkeypatch.setattr(pipeline_api.skill_engine, "start", fake_start)

    async with await _client(app) as client:
        response = await client.post(
            "/api/requirements/req/skill-pipeline", json={"template": "idea-report"}
        )

    assert response.status_code == status
    assert response.json()["detail"] == message


async def test_cancel_dispatches_on_run_kind(
    app, monkeypatch: pytest.MonkeyPatch, session: FakeSession
) -> None:
    calls: list[tuple[str, str]] = []

    async def fake_skill_cancel(_session, pipeline_id):
        calls.append(("skill", pipeline_id))

    async def fake_code_cancel(_session, pipeline_id):
        calls.append(("code", pipeline_id))

    async def fake_to_out(_session, pipeline):
        return _run_out(pipeline.kind)

    monkeypatch.setattr(pipeline_api.skill_engine, "cancel", fake_skill_cancel)
    monkeypatch.setattr(pipeline_api.engine, "cancel", fake_code_cancel)
    monkeypatch.setattr(pipeline_api, "_to_out", fake_to_out)

    session.rows[(PipelineRun, "skill-1")] = SimpleNamespace(id="skill-1", kind="skill")
    session.rows[(PipelineRun, "code-1")] = SimpleNamespace(id="code-1", kind="code")

    async with await _client(app) as client:
        skill_response = await client.post("/api/pipeline-runs/skill-1/cancel")
        code_response = await client.post("/api/pipeline-runs/code-1/cancel")

    assert skill_response.status_code == 200
    assert code_response.status_code == 200
    assert calls == [("skill", "skill-1"), ("code", "code-1")]


async def test_cancel_missing_run_returns_404(app) -> None:
    async with await _client(app) as client:
        response = await client.post("/api/pipeline-runs/absent/cancel")

    assert response.status_code == 404


async def test_merge_and_reject_refuse_skill_runs(
    app, monkeypatch: pytest.MonkeyPatch, session: FakeSession
) -> None:
    session.rows[(PipelineRun, "skill-1")] = SimpleNamespace(id="skill-1", kind="skill")
    called = False

    async def fake_merge(_session, _pipeline_id):
        nonlocal called
        called = True

    monkeypatch.setattr(pipeline_api.engine, "merge", fake_merge)

    async with await _client(app) as client:
        merged = await client.post("/api/pipeline-runs/skill-1/merge")
        rejected = await client.post(
            "/api/pipeline-runs/skill-1/reject", json={"reason": "no"}
        )

    assert merged.status_code == 409
    assert rejected.status_code == 409
    assert "Only coding pipelines" in merged.json()["detail"]
    assert called is False


async def test_merge_dispatches_code_runs(
    app, monkeypatch: pytest.MonkeyPatch, session: FakeSession
) -> None:
    pipeline = SimpleNamespace(id="code-1", kind="code")
    session.rows[(PipelineRun, "code-1")] = pipeline

    async def fake_merge(_session, _pipeline_id):
        return pipeline

    async def fake_to_out(_session, row):
        return _run_out(row.kind)

    monkeypatch.setattr(pipeline_api.engine, "merge", fake_merge)
    monkeypatch.setattr(pipeline_api, "_to_out", fake_to_out)

    async with await _client(app) as client:
        response = await client.post("/api/pipeline-runs/code-1/merge")

    assert response.status_code == 200
    assert response.json()["kind"] == "code"


async def test_agent_run_cancel_dispatches_to_skill_parent(
    app, monkeypatch: pytest.MonkeyPatch, session: FakeSession
) -> None:
    calls: list[str] = []

    async def fake_skill_cancel(_session, pipeline_id):
        calls.append(pipeline_id)

    def fake_runner_cancel(_run_id):
        calls.append("runner")

    def fake_to_out(_run, _prices):
        return _agent_out()

    async def fake_runtime(_session):
        return {}

    monkeypatch.setattr(runs_api.skill_engine, "cancel", fake_skill_cancel)
    monkeypatch.setattr(runs_api.ClaudeRunner, "cancel", staticmethod(fake_runner_cancel))
    monkeypatch.setattr(runs_api, "_to_out", fake_to_out)
    monkeypatch.setattr(runs_api.SettingsService, "effective_raw", fake_runtime)

    session.rows[(AgentRun, "a1")] = SimpleNamespace(
        id="a1", stage_run_id="s1", model_usage={}, cost_usd=None
    )
    session.rows[(StageRun, "s1")] = SimpleNamespace(id="s1", pipeline_run_id="p1")
    session.rows[(PipelineRun, "p1")] = SimpleNamespace(id="p1", kind="skill")

    async with await _client(app) as client:
        response = await client.post("/api/agent-runs/a1/cancel")

    assert response.status_code == 200
    assert calls == ["p1"]


async def test_agent_run_cancel_falls_back_to_runner(
    app, monkeypatch: pytest.MonkeyPatch, session: FakeSession
) -> None:
    calls: list[str] = []

    async def fake_skill_cancel(_session, pipeline_id):
        calls.append(pipeline_id)

    def fake_runner_cancel(run_id):
        calls.append(run_id)

    def fake_to_out(_run, _prices):
        return _agent_out()

    async def fake_runtime(_session):
        return {}

    monkeypatch.setattr(runs_api.skill_engine, "cancel", fake_skill_cancel)
    monkeypatch.setattr(runs_api.ClaudeRunner, "cancel", staticmethod(fake_runner_cancel))
    monkeypatch.setattr(runs_api, "_to_out", fake_to_out)
    monkeypatch.setattr(runs_api.SettingsService, "effective_raw", fake_runtime)

    session.rows[(AgentRun, "a2")] = SimpleNamespace(
        id="a2", stage_run_id=None, model_usage={}, cost_usd=None
    )

    async with await _client(app) as client:
        response = await client.post("/api/agent-runs/a2/cancel")

    assert response.status_code == 200
    assert calls == ["a2"]
