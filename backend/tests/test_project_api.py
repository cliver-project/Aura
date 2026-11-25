"""Project category and project-pipeline API tests."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime

import httpx
import pytest

from aura.api import projects as projects_api
from aura.db import get_session
from aura.main import create_app
from aura.schemas import ProjectOut
from aura.services.project_pipelines import ProjectPipelineError
from aura.services.projects import list_projects


class FakeSession:
    async def execute(self, statement):  # noqa: ANN001, ANN202
        raise AssertionError("Unexpected query in an API test")


def _session_factory(session: FakeSession):
    async def _override() -> AsyncIterator[FakeSession]:
        yield session

    return _override


@pytest.fixture
def app():
    application = create_app(startup=False)
    application.dependency_overrides[get_session] = _session_factory(FakeSession())
    return application


async def _client(app) -> httpx.AsyncClient:  # noqa: ANN001
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def test_stored_pipelines_are_listed_by_kind(app) -> None:  # noqa: ANN001
    async with await _client(app) as client:
        response = await client.get("/api/project-pipelines?kind=harness")

    assert response.status_code == 200
    body = response.json()
    assert [pipeline["name"] for pipeline in body] == ["harness-builder"]
    assert body[0]["kind"] == "harness"
    assert [step["id"] for step in body[0]["steps"]] == [
        "basics",
        "input",
        "output",
        "skill",
        "pipeline",
        "server",
        "evals",
        "review",
    ]


async def test_project_pipeline_kind_is_validated(app) -> None:  # noqa: ANN001
    async with await _client(app) as client:
        response = await client.get("/api/project-pipelines?kind=agent")

    assert response.status_code == 400


async def test_project_list_passes_the_kind_filter(
    app, monkeypatch: pytest.MonkeyPatch
) -> None:  # noqa: ANN001
    calls: list[str | None] = []

    async def fake_list_projects(session, kind=None):  # noqa: ANN001, ANN202
        calls.append(kind)
        return []

    monkeypatch.setattr(projects_api, "list_projects", fake_list_projects)

    async with await _client(app) as client:
        response = await client.get("/api/projects?kind=harness")

    assert response.status_code == 200
    assert response.json() == []
    assert calls == ["harness"]


async def test_project_list_rejects_an_unknown_kind(app) -> None:  # noqa: ANN001
    async with await _client(app) as client:
        response = await client.get("/api/projects?kind=agent")

    assert response.status_code == 400


async def test_list_projects_rejects_an_unknown_kind_before_querying() -> None:
    with pytest.raises(ProjectPipelineError):
        # The validation happens before the session is touched.
        await list_projects(None, kind="agent")


def _project_out(kind: str, pipeline: str, template: str) -> ProjectOut:
    now = datetime.now(UTC)
    return ProjectOut(
        id="project-1",
        name="Storefront cutout",
        slug="my-cutout",
        description="",
        repo_owner="owner",
        repo_name="my-cutout",
        default_branch="main",
        template=template,
        kind=kind,
        pipeline_template=pipeline,
        status="active",
        ragflow_dataset_ids=[],
        created_at=now,
        updated_at=now,
        requirement_count=0,
        repo_url="",
    )


async def test_harness_projects_dispatch_to_the_harness_builder(
    app, monkeypatch: pytest.MonkeyPatch
) -> None:  # noqa: ANN001
    seen: dict = {}

    async def fake_create_harness(session, **kwargs):  # noqa: ANN001, ANN202
        seen.update(kwargs)
        return object()

    async def fake_out(session, project, count=None):  # noqa: ANN001, ANN202
        return _project_out(
            "harness", "harness-builder", "image-cutout-white-background"
        )

    monkeypatch.setattr(projects_api, "create_harness_project", fake_create_harness)
    monkeypatch.setattr(projects_api, "_to_out", fake_out)

    async with await _client(app) as client:
        response = await client.post(
            "/api/projects",
            json={
                "name": "Storefront cutout",
                "slug": "my-cutout",
                "kind": "harness",
                "template": "image-cutout-white-background",
            },
        )

    assert response.status_code == 201
    assert response.json()["kind"] == "harness"
    assert response.json()["pipeline_template"] == "harness-builder"
    assert seen == {
        "name": "Storefront cutout",
        "slug": "my-cutout",
        "description": "",
        "template": "image-cutout-white-background",
        "version": "0.1.0",
        "target": None,
    }


async def test_harness_projects_pass_version_and_target_to_the_builder(
    app, monkeypatch: pytest.MonkeyPatch
) -> None:  # noqa: ANN001
    seen: dict = {}
    target = {"platform": "workbuddy", "marketplaces": ["enterprise"]}

    async def fake_create_harness(session, **kwargs):  # noqa: ANN001, ANN202
        seen.update(kwargs)
        return object()

    async def fake_out(session, project, count=None):  # noqa: ANN001, ANN202
        return _project_out(
            "harness", "harness-builder", "image-cutout-white-background"
        )

    monkeypatch.setattr(projects_api, "create_harness_project", fake_create_harness)
    monkeypatch.setattr(projects_api, "_to_out", fake_out)

    async with await _client(app) as client:
        response = await client.post(
            "/api/projects",
            json={
                "name": "Storefront cutout",
                "slug": "my-cutout",
                "kind": "harness",
                "template": "image-cutout-white-background",
                "version": "1.2.0",
                "target": target,
            },
        )

    assert response.status_code == 201
    assert seen["version"] == "1.2.0"
    assert seen["target"] == target


async def test_code_projects_keep_the_existing_creation_path(
    app, monkeypatch: pytest.MonkeyPatch
) -> None:  # noqa: ANN001
    seen: dict = {}

    async def fake_create_project(session, **kwargs):  # noqa: ANN001, ANN202
        seen.update(kwargs)
        return object()

    async def fake_out(session, project, count=None):  # noqa: ANN001, ANN202
        return _project_out("code", "code-default", "python-web")

    monkeypatch.setattr(projects_api, "create_project", fake_create_project)
    monkeypatch.setattr(projects_api, "_to_out", fake_out)

    async with await _client(app) as client:
        response = await client.post(
            "/api/projects", json={"name": "Content site", "template": "python-web"}
        )

    assert response.status_code == 201
    assert seen["kind"] == "code"
    assert seen["pipeline_template"] == "code-default"
