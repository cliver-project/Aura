"""Harness builder service and API tests.

The builder edits owner-private recipes under ``var/bundles``. These tests use a
temporary private root and the real built-in image-cutout harness as the
template, so creation exercises the same files an export will later package.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest

from aura.api import harnesses as harnesses_api
from aura.db import get_session
from aura.main import create_app
from aura.models import Project
from aura.services.harness_builder import (
    HarnessBuilderService,
    HarnessConflict,
    HarnessNotFound,
    HarnessReadOnly,
    HarnessValidationError,
)
from aura.services.harness_mcp import HarnessMcpService
from aura.services.settings_service import SettingsService
from aura.services.skill_packages import SkillPackagesService

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = "image-cutout-white-background"


def make_service(tmp_path: Path) -> HarnessBuilderService:
    packages = SkillPackagesService(
        bundles_dir=REPO_ROOT / "bundles",
        private_bundles_dir=tmp_path / "private-bundles",
        knowledge_dir=REPO_ROOT / "knowledge",
        private_knowledge_dir=tmp_path / "private-knowledge",
        exports_dir=tmp_path / "exports",
    )
    return HarnessBuilderService(packages)


@pytest.fixture
def service(tmp_path: Path) -> HarnessBuilderService:
    return make_service(tmp_path)


@pytest.fixture
def created(service: HarnessBuilderService) -> dict[str, Any]:
    return service.create(
        name="my-cutout",
        template=TEMPLATE,
        description="Cut products out for our own storefront.",
        version="0.1.0",
    )


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_create_clones_and_rewrites_the_recipe(
    service: HarnessBuilderService, tmp_path: Path
) -> None:
    detail = service.create(
        name="my-cutout",
        template=TEMPLATE,
        description="Cut products out for our own storefront.",
        version="0.2.0",
    )

    root = tmp_path / "private-bundles" / "my-cutout"
    recipe = json.loads(_read(root / "recipe.json"))
    assert recipe["name"] == "my-cutout"
    assert recipe["version"] == "0.2.0"
    assert recipe["description"] == "Cut products out for our own storefront."
    assert recipe["skill_metadata"]["version"] == "0.2.0"
    skill = _read(root / "skill" / "SKILL.md")
    assert skill.startswith("---\nname: my-cutout\n")
    assert "image-cutout-white-background" not in skill
    pipeline = json.loads(_read(root / "skill" / "references" / "pipeline.json"))
    assert pipeline["name"] == "my-cutout"

    assert detail["name"] == "my-cutout"
    assert detail["source"] == "private"
    assert detail["editable"] is True
    assert detail["builder"]["template"] == TEMPLATE
    assert detail["builder"]["last_validation"] is None
    assert [server["name"] for server in detail["local_servers"]] == ["image-cutout"]
    assert len(detail["evals"]) == 5
    assert all(step["complete"] for step in detail["steps"] if step["id"] != "validated")
    assert next(step for step in detail["steps"] if step["id"] == "validated")[
        "complete"
    ] is False
    assert any(file["path"] == "builder.json" for file in detail["files"])


def test_create_rejects_names_that_would_hide_a_template(
    service: HarnessBuilderService,
) -> None:
    with pytest.raises(HarnessConflict):
        service.create(name=TEMPLATE, template=TEMPLATE)
    service.create(name="first", template=TEMPLATE)
    with pytest.raises(HarnessConflict):
        service.create(name="first", template=TEMPLATE)


def test_create_can_materialize_a_builtin_recipe_as_a_private_harness(
    service: HarnessBuilderService, tmp_path: Path
) -> None:
    detail = service.create(
        name=TEMPLATE, template=TEMPLATE, allow_builtin_shadow=True
    )

    root = tmp_path / "private-bundles" / TEMPLATE
    assert (root / "recipe.json").is_file()
    assert json.loads(_read(root / "recipe.json"))["name"] == TEMPLATE
    assert detail["source"] == "private"
    assert detail["editable"] is True
    assert len(detail["evals"]) == 5
    # The private bundle shadows the built-in recipe from now on.
    assert service.detail(TEMPLATE)["source"] == "private"


@pytest.mark.parametrize("name", ["With Space", "../escape", "UpperCase", "-leading"])
def test_create_rejects_invalid_names(service: HarnessBuilderService, name: str) -> None:
    with pytest.raises(HarnessValidationError):
        service.create(name=name, template=TEMPLATE)


def test_create_rejects_an_invalid_version(service: HarnessBuilderService) -> None:
    with pytest.raises(HarnessValidationError):
        service.create(name="my-cutout", template=TEMPLATE, version="v1")


def test_unknown_template_and_harness_are_not_found(
    service: HarnessBuilderService,
) -> None:
    with pytest.raises(HarnessValidationError):
        service.create(name="my-cutout", template="missing-template")
    with pytest.raises(HarnessNotFound):
        service.detail("missing-template")


def test_built_in_harnesses_are_read_only(service: HarnessBuilderService) -> None:
    detail = service.detail(TEMPLATE)
    assert detail["editable"] is False
    assert detail["builder"] is None
    with pytest.raises(HarnessReadOnly):
        service.update(TEMPLATE, {"description": "changed"})


def test_detail_tolerates_invalid_recipe_so_the_builder_can_repair_it(
    service: HarnessBuilderService, created: dict[str, Any], tmp_path: Path
) -> None:
    recipe_path = tmp_path / "private-bundles" / "my-cutout" / "recipe.json"
    recipe_path.write_text("{broken", encoding="utf-8")

    detail = service.detail("my-cutout")

    assert detail["valid"] is False
    assert detail["editable"] is True
    assert detail["skill_md"]
    assert not next(step for step in detail["steps"] if step["id"] == "basics")["complete"]


def test_update_metadata_invalidates_validation_and_can_revalidate(
    service: HarnessBuilderService, created: dict[str, Any], tmp_path: Path
) -> None:
    first = service.validate("my-cutout")
    assert first["valid"] is True
    assert first["checks"] == ["recipe", "package"]

    detail = service.update(
        "my-cutout",
        {
            "description": "A different product promise.",
            "version": "0.3.0",
            "target": {"platform": "shopify", "marketplaces": ["us"]},
        },
    )

    assert detail["description"] == "A different product promise."
    assert detail["version"] == "0.3.0"
    assert detail["target"] == {"platform": "shopify", "marketplaces": ["us"]}
    assert detail["builder"]["last_validation"] is None
    assert "A different product promise." in detail["skill_md"]
    second = service.validate("my-cutout")
    assert second["valid"] is True
    assert detail["steps"][-1]["id"] == "validated"


def test_validation_state_goes_stale_after_an_external_edit(
    service: HarnessBuilderService, created: dict[str, Any], tmp_path: Path
) -> None:
    assert service.validate("my-cutout")["valid"] is True
    detail = service.detail("my-cutout")
    assert next(step for step in detail["steps"] if step["id"] == "validated")[
        "complete"
    ] is True

    server = tmp_path / "private-bundles" / "my-cutout" / "mcp_servers" / "image_cutout" / "server.py"
    server.write_text(server.read_text(encoding="utf-8") + "\n# changed\n", encoding="utf-8")

    detail = service.detail("my-cutout")
    assert detail["builder"]["last_validation"]["stale"] is True
    assert next(step for step in detail["steps"] if step["id"] == "validated")[
        "complete"
    ] is False


def test_update_writes_skill_contracts_server_and_evals(
    service: HarnessBuilderService, created: dict[str, Any], tmp_path: Path
) -> None:
    root = tmp_path / "private-bundles" / "my-cutout"
    input_schema = dict(created["input_schema"])
    input_schema["title"] = "Our image input"
    expected = dict(created["evals"][0]["expected"])
    expected["min_subject_pixels"] = 2

    detail = service.update(
        "my-cutout",
        {
            "input_schema": input_schema,
            "local_servers": [
                {
                    "name": "image-cutout",
                    "source": created["local_servers"][0]["source"] + "\n# own build\n",
                    "requirements": (
                        "fastapi==0.148.0\n"
                        "mcp==2.3.0\n"
                        "pillow==13.0.0\n"
                        "rembg[cpu]==2.0.86\n"
                        "uvicorn==0.54.0\n"
                    ),
                }
            ],
            "evals": [
                {
                    "name": created["evals"][0]["name"],
                    "input": created["evals"][0]["input"],
                    "expected": expected,
                }
            ],
        },
    )

    disk_input = json.loads(
        _read(root / "skill" / "references" / "contracts" / "image-input.schema.json")
    )
    assert disk_input["title"] == "Our image input"
    assert "own build" in _read(
        root / "mcp_servers" / "image_cutout" / "server.py"
    )
    disk_expected = json.loads(
        _read(
            root
            / "evals"
            / created["evals"][0]["name"]
            / "expected.json"
        )
    )
    assert disk_expected["min_subject_pixels"] == 2
    assert service.validate("my-cutout")["valid"] is True
    assert detail["builder"]["last_validation"] is None


def test_pipeline_is_an_editable_step(
    service: HarnessBuilderService, created: dict[str, Any]
) -> None:
    assert next(step for step in created["steps"] if step["id"] == "pipeline")[
        "complete"
    ] is True
    pipeline = dict(created["pipeline"])
    pipeline["steps"] = [
        {**pipeline["steps"][0], "title": "Storefront cutout"},
        *pipeline["steps"][1:],
    ]

    detail = service.update("my-cutout", {"pipeline": pipeline})

    assert detail["pipeline"]["steps"][0]["title"] == "Storefront cutout"
    assert detail["builder"]["last_validation"] is None


def test_update_rejects_a_mismatched_skill_or_pipeline_name(
    service: HarnessBuilderService, created: dict[str, Any]
) -> None:
    with pytest.raises(HarnessValidationError):
        service.update(
            "my-cutout",
            {"skill_md": created["skill_md"].replace("name: my-cutout", "name: other")},
        )
    with pytest.raises(HarnessValidationError):
        service.update("my-cutout", {"pipeline": {**created["pipeline"], "name": "other"}})


def test_update_rejects_unknown_cases_servers_and_fields(
    service: HarnessBuilderService, created: dict[str, Any]
) -> None:
    with pytest.raises(HarnessValidationError):
        service.update("my-cutout", {"unknown": True})
    with pytest.raises(HarnessValidationError):
        service.update(
            "my-cutout",
            {
                "evals": [
                    {"name": "missing-case", "input": {"image_path": "input.png"}, "expected": {}}
                ]
            },
        )
    with pytest.raises(HarnessValidationError):
        service.update("my-cutout", {"local_servers": [{"name": "missing-server", "source": "x"}]})


def test_update_rejects_eval_input_escaping_the_case(
    service: HarnessBuilderService, created: dict[str, Any]
) -> None:
    with pytest.raises(HarnessValidationError):
        service.update(
            "my-cutout",
            {
                "evals": [
                    {
                        "name": created["evals"][0]["name"],
                        "input": {**created["evals"][0]["input"], "image_path": "../../outside.png"},
                        "expected": created["evals"][0]["expected"],
                    }
                ]
            },
        )


def test_update_refuses_to_write_through_a_symlink(
    service: HarnessBuilderService, created: dict[str, Any], tmp_path: Path
) -> None:
    root = tmp_path / "private-bundles" / "my-cutout"
    skill_path = root / "skill" / "SKILL.md"
    target = tmp_path / "outside.md"
    target.write_text(created["skill_md"], encoding="utf-8")
    skill_path.unlink()
    skill_path.symlink_to(target)

    with pytest.raises(HarnessValidationError):
        service.update("my-cutout", {"description": "changed"})
    assert _read(target) == created["skill_md"]


def test_validate_reports_a_broken_harness(
    service: HarnessBuilderService, created: dict[str, Any], tmp_path: Path
) -> None:
    root = tmp_path / "private-bundles" / "my-cutout"
    server = root / "mcp_servers" / "image_cutout" / "server.py"
    server.write_text("TOOL_NAME = 'wrong'\n", encoding="utf-8")

    result = service.validate("my-cutout")

    assert result["valid"] is False
    assert result["error"]
    assert result["checks"] == ["recipe", "package"]


def test_run_evals_normalizes_and_records_the_golden_cases(
    service: HarnessBuilderService, created: dict[str, Any]
) -> None:
    result = service.run_evals("my-cutout")

    assert result["status"] == "passed"
    assert result["passed"] == 5
    assert result["failed"] == 0
    assert len(result["cases"]) == 5
    assert all(case["status"] == "passed" for case in result["cases"])
    assert result["error"] is None

    detail = service.detail("my-cutout")
    recorded = detail["builder"]["last_eval_run"]
    assert recorded["status"] == "passed"
    assert recorded["passed"] == 5
    assert recorded["stale"] is False
    assert detail["builder"]["last_validation"] is None


def test_validation_preserves_the_recorded_eval_run(
    service: HarnessBuilderService, created: dict[str, Any]
) -> None:
    assert service.run_evals("my-cutout")["status"] == "passed"

    validation = service.validate("my-cutout")

    assert validation["valid"] is True
    detail = service.detail("my-cutout")
    assert detail["builder"]["last_validation"]["valid"] is True
    recorded = detail["builder"]["last_eval_run"]
    assert recorded is not None
    assert recorded["passed"] == 5
    assert recorded["stale"] is False


def test_run_evals_records_failed_cases_from_a_nonzero_runner(
    service: HarnessBuilderService, created: dict[str, Any], tmp_path: Path
) -> None:
    case = tmp_path / "private-bundles" / "my-cutout" / "evals" / created["evals"][0]["name"]
    expected = json.loads((case / "expected.json").read_text(encoding="utf-8"))
    expected["width"] = expected["width"] + 1
    (case / "expected.json").write_text(json.dumps(expected), encoding="utf-8")

    result = service.run_evals("my-cutout")

    assert result["status"] == "failed"
    assert result["failed"] == 1
    failed = next(case for case in result["cases"] if case["status"] == "failed")
    assert failed["failures"]
    assert service.detail("my-cutout")["builder"]["last_eval_run"]["status"] == "failed"


def test_run_evals_requires_a_shipped_runner(
    service: HarnessBuilderService, created: dict[str, Any], tmp_path: Path
) -> None:
    runner = tmp_path / "private-bundles" / "my-cutout" / "skill" / "scripts" / "run_evals.py"
    runner.unlink()

    with pytest.raises(HarnessValidationError):
        service.run_evals("my-cutout")


# -- API ---------------------------------------------------------------------


class FakeResult:
    def __init__(self, value: Any = None) -> None:
        self.value = value

    def scalar_one_or_none(self) -> Any:
        return self.value

    def scalars(self) -> FakeResult:
        return self

    def all(self) -> list[Any]:
        if isinstance(self.value, list):
            return self.value
        return [] if self.value is None else [self.value]


class FakeSession:
    def __init__(self, project: Any = None) -> None:
        self.project = project

    async def execute(self, statement: Any) -> FakeResult:  # noqa: ANN001
        return FakeResult(self.project)


def make_project(slug: str = "my-cutout") -> Project:
    now = datetime.now(UTC)
    return Project(
        id="project-1",
        name="Storefront cutout",
        slug=slug,
        description="",
        repo_owner="owner",
        repo_name=slug,
        default_branch="main",
        template=TEMPLATE,
        kind="harness",
        pipeline_template="harness-builder",
        status="active",
        ragflow_dataset_ids=[],
        created_at=now,
        updated_at=now,
    )


def _app(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, project: Any = None):  # noqa: ANN202
    service = make_service(tmp_path)
    monkeypatch.setattr(harnesses_api, "service", service)
    monkeypatch.setattr(harnesses_api, "mcp_service", HarnessMcpService(service))
    application = create_app(startup=False)

    async def _session() -> AsyncIterator[FakeSession]:
        yield FakeSession(project)

    application.dependency_overrides[get_session] = _session
    return application


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):  # noqa: ANN201
    return _app(monkeypatch, tmp_path)


async def _client(app) -> httpx.AsyncClient:  # noqa: ANN001
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def test_api_creates_lists_reads_edits_and_validates(app) -> None:  # noqa: ANN001
    async with await _client(app) as client:
        created = await client.post(
            "/api/harnesses",
            json={
                "name": "my-cutout",
                "template": TEMPLATE,
                "description": "Storefront cutouts",
            },
        )
        assert created.status_code == 201
        assert created.json()["editable"] is True

        listed = await client.get("/api/harnesses")
        assert listed.status_code == 200
        names = [item["name"] for item in listed.json()]
        assert "my-cutout" in names
        assert next(item for item in listed.json() if item["name"] == "my-cutout")[
            "local_mcp_servers"
        ] == ["image-cutout"]

        read = await client.get("/api/harnesses/my-cutout")
        assert read.status_code == 200
        assert read.json()["local_servers"][0]["name"] == "image-cutout"

        updated = await client.patch(
            "/api/harnesses/my-cutout", json={"description": "New promise"}
        )
        assert updated.status_code == 200
        assert updated.json()["description"] == "New promise"

        validated = await client.post("/api/harnesses/my-cutout/validate")
        assert validated.status_code == 200
        assert validated.json()["valid"] is True


async def test_api_reports_mcp_capabilities_and_client_integrations(app) -> None:  # noqa: ANN001
    async with await _client(app) as client:
        created = await client.post(
            "/api/harnesses",
            json={"name": "my-cutout", "template": TEMPLATE},
        )
        assert created.status_code == 201

        response = await client.get("/api/harnesses/my-cutout/mcp")

        assert response.status_code == 200
        payload = response.json()
        server = payload["servers"][0]
        assert server["transport"] == "streamable-http"
        assert server["endpoint"] == "http://127.0.0.1:8200/mcp/"
        assert [tool["name"] for tool in server["tools"]] == ["cutout_white_background"]
        assert [prompt["name"] for prompt in server["prompts"]] == ["prepare_cutout"]
        assert {item["client"] for item in payload["integrations"]} == {
            "workbuddy",
            "codex",
            "generic",
            "readme",
        }

        invalid = await client.get(
            "/api/harnesses/my-cutout/mcp", params={"base_url": "/mcp"}
        )
        assert invalid.status_code == 400
        missing = await client.get("/api/harnesses/missing/mcp")
        assert missing.status_code == 404


async def test_api_maps_builder_errors(app) -> None:  # noqa: ANN001
    async with await _client(app) as client:
        missing = await client.get("/api/harnesses/missing")
        assert missing.status_code == 404
        invalid = await client.post(
            "/api/harnesses",
            json={"name": "Bad Name", "template": TEMPLATE},
        )
        assert invalid.status_code == 400
        read_only = await client.patch(
            f"/api/harnesses/{TEMPLATE}", json={"description": "changed"}
        )
        assert read_only.status_code == 403
        created = await client.post(
            "/api/harnesses",
            json={"name": "my-cutout", "template": TEMPLATE},
        )
        assert created.status_code == 201
        conflict = await client.post(
            "/api/harnesses",
            json={"name": "my-cutout", "template": TEMPLATE},
        )
        assert conflict.status_code == 409


async def test_api_rejects_unknown_update_fields(app) -> None:  # noqa: ANN001
    async with await _client(app) as client:
        await client.post(
            "/api/harnesses",
            json={"name": "my-cutout", "template": TEMPLATE},
        )
        response = await client.patch(
            "/api/harnesses/my-cutout", json={"name": "renamed"}
        )
        assert response.status_code == 422


async def test_api_exposes_the_harness_project_repository(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:  # noqa: ANN001
    async def fake_effective(session: Any) -> dict[str, str]:  # noqa: ANN001
        return {"gitea_url": "http://gitea.local", "gitea_token": ""}

    monkeypatch.setattr(
        SettingsService, "effective_raw", staticmethod(fake_effective)
    )
    app = _app(monkeypatch, tmp_path, make_project())

    async with await _client(app) as client:
        await client.post(
            "/api/harnesses",
            json={"name": "my-cutout", "template": TEMPLATE},
        )
        detail = await client.get("/api/harnesses/my-cutout")
        listed = await client.get("/api/harnesses")

    assert detail.status_code == 200
    assert detail.json()["project_id"] == "project-1"
    assert detail.json()["repo_url"] == "http://gitea.local/owner/my-cutout"
    harness = next(item for item in listed.json() if item["name"] == "my-cutout")
    assert harness["project_id"] == "project-1"


async def test_api_runs_the_harness_evals(app) -> None:  # noqa: ANN001
    async with await _client(app) as client:
        await client.post(
            "/api/harnesses",
            json={"name": "my-cutout", "template": TEMPLATE},
        )
        response = await client.post("/api/harnesses/my-cutout/evals")
        missing = await client.post("/api/harnesses/missing/evals")

    assert response.status_code == 200
    assert response.json()["status"] == "passed"
    assert response.json()["passed"] == 5
    assert missing.status_code == 404


async def test_api_edits_and_validations_sync_the_repository(
    app, monkeypatch: pytest.MonkeyPatch
) -> None:  # noqa: ANN001
    messages: list[str] = []

    async def fake_sync(
        session, name, message, *, builder=None  # noqa: ANN001
    ):  # noqa: ANN202
        messages.append(message)
        return "abc123"

    monkeypatch.setattr(harnesses_api, "sync_harness_project", fake_sync)

    async with await _client(app) as client:
        await client.post(
            "/api/harnesses",
            json={"name": "my-cutout", "template": TEMPLATE},
        )
        updated = await client.patch(
            "/api/harnesses/my-cutout", json={"description": "New promise"}
        )
        validated = await client.post("/api/harnesses/my-cutout/validate")

    assert updated.status_code == 200
    assert validated.status_code == 200
    assert messages == [
        "builder: update my-cutout",
        "builder: validate my-cutout",
    ]
