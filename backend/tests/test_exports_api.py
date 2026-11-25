"""Export API tests: recipe listing, history, creation, and package download."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from aura.api import exports as exports_api
from aura.db import get_session
from aura.main import create_app
from aura.models import ExportBundle
from aura.services.skill_packages import PackageError, RecipeError

BASE_TIME = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


class FakeResult:
    def __init__(self, rows: list[ExportBundle]) -> None:
        self._rows = rows

    def scalars(self) -> FakeResult:
        return self

    def all(self) -> list[ExportBundle]:
        return list(self._rows)


class FakeSession:
    """Serve export rows without a database.

    ``execute`` applies the same ordering the endpoint asks the database for so
    list assertions cover the response contract.
    """

    def __init__(self, bundles: list[ExportBundle] | None = None) -> None:
        self.bundles = list(bundles or [])
        self.rows: dict[tuple[type, str], Any] = {}
        self.statements: list[Any] = []
        for row in self.bundles:
            self.rows[(ExportBundle, row.id)] = row

    async def get(self, model: type, key: str) -> Any:
        return self.rows.get((model, key))

    async def execute(self, statement: Any) -> FakeResult:
        self.statements.append(statement)
        ordered = sorted(
            self.bundles, key=lambda row: (row.created_at, row.id), reverse=True
        )
        return FakeResult(ordered)

    async def commit(self) -> None:
        return None

    async def rollback(self) -> None:
        return None

    async def refresh(self, row: ExportBundle) -> None:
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


def make_bundle_row(**overrides: Any) -> ExportBundle:
    data: dict[str, Any] = {
        "id": "bundle-1",
        "name": "demo",
        "version": "0.1.0",
        "status": "succeeded",
        "path": "bundle-1.zip",
        "sha256": "a" * 64,
        "manifest": {"recipe": "demo"},
        "error": None,
        "created_at": BASE_TIME,
        "finished_at": BASE_TIME + timedelta(seconds=1),
    }
    data.update(overrides)
    return ExportBundle(**data)


def add_bundle(session: FakeSession, row: ExportBundle) -> ExportBundle:
    session.bundles.append(row)
    session.rows[(ExportBundle, row.id)] = row
    return row


def use_exports_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    exports_dir = tmp_path / "exports"
    exports_dir.mkdir()
    monkeypatch.setattr(exports_api.service, "exports_dir", exports_dir)
    return exports_dir


RECIPE_VIEW: dict[str, Any] = {
    "name": "demo",
    "version": "0.1.0",
    "description": "Demo harness",
    "source": "builtin",
    "skill_name": "demo",
    "target": {"platform": "claude", "marketplaces": ["local"]},
    "mcp_servers": ["alpha"],
    "local_mcp_servers": [],
    "knowledge": ["kb"],
    "valid": True,
    "error": None,
}

INVALID_RECIPE_VIEW: dict[str, Any] = {
    "name": "broken",
    "version": "",
    "description": "",
    "source": "private",
    "skill_name": "broken",
    "target": {},
    "mcp_servers": [],
    "local_mcp_servers": [],
    "knowledge": [],
    "valid": False,
    "error": "recipe.json is invalid: name mismatch",
}


async def test_list_recipes_passes_views_through(app, monkeypatch: pytest.MonkeyPatch) -> None:
    views = [dict(RECIPE_VIEW), dict(INVALID_RECIPE_VIEW)]
    monkeypatch.setattr(exports_api.service, "list_recipes", lambda: views)

    async with await _client(app) as client:
        response = await client.get("/api/export-recipes")

    assert response.status_code == 200
    assert response.json() == views


async def test_list_recipes_returns_empty_list(app, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(exports_api.service, "list_recipes", lambda: [])

    async with await _client(app) as client:
        response = await client.get("/api/export-recipes")

    assert response.status_code == 200
    assert response.json() == []


async def test_create_export_returns_201_and_download_url(
    app, monkeypatch: pytest.MonkeyPatch
) -> None:
    row = make_bundle_row()
    calls: list[str] = []

    async def fake_export(_session, recipe):  # noqa: ANN001
        calls.append(recipe)
        return row

    monkeypatch.setattr(exports_api.service, "export", fake_export)

    async with await _client(app) as client:
        response = await client.post("/api/exports", json={"recipe": "demo"})

    assert response.status_code == 201
    payload = response.json()
    assert payload["id"] == row.id
    assert payload["name"] == "demo"
    assert payload["version"] == "0.1.0"
    assert payload["status"] == "succeeded"
    assert payload["sha256"] == row.sha256
    assert payload["manifest"] == {"recipe": "demo"}
    assert payload["error"] is None
    assert payload["download_url"] == f"/api/exports/{row.id}/download"
    assert calls == ["demo"]


@pytest.mark.parametrize(
    "overrides",
    [
        {"status": "failed", "path": "bundle-1.zip"},
        {"status": "succeeded", "path": ""},
    ],
)
async def test_create_export_omits_download_url_without_a_succeeded_file(
    app, monkeypatch: pytest.MonkeyPatch, overrides: dict[str, Any]
) -> None:
    row = make_bundle_row(**overrides)

    async def fake_export(_session, _recipe):  # noqa: ANN001
        return row

    monkeypatch.setattr(exports_api.service, "export", fake_export)

    async with await _client(app) as client:
        response = await client.post("/api/exports", json={"recipe": "demo"})

    assert response.status_code == 201
    assert response.json()["download_url"] == ""


async def test_create_export_maps_unknown_recipe_to_404(
    app, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fake_export(_session, _recipe):  # noqa: ANN001
        raise KeyError("Recipe not found")

    monkeypatch.setattr(exports_api.service, "export", fake_export)

    async with await _client(app) as client:
        response = await client.post("/api/exports", json={"recipe": "missing"})

    assert response.status_code == 404
    assert response.json()["detail"] == "Recipe not found"


@pytest.mark.parametrize("error_type", [RecipeError, PackageError])
async def test_create_export_maps_recipe_and_package_errors_to_400(
    app, monkeypatch: pytest.MonkeyPatch, error_type: type[ValueError]
) -> None:
    message = "recipe.json is invalid: name mismatch"

    async def fake_export(_session, _recipe):  # noqa: ANN001
        raise error_type(message)

    monkeypatch.setattr(exports_api.service, "export", fake_export)

    async with await _client(app) as client:
        response = await client.post("/api/exports", json={"recipe": "demo"})

    assert response.status_code == 400
    assert response.json()["detail"] == message


async def test_create_export_rejects_empty_recipe(
    app, monkeypatch: pytest.MonkeyPatch
) -> None:
    called = False

    async def fake_export(_session, _recipe):  # noqa: ANN001
        nonlocal called
        called = True
        return make_bundle_row()

    monkeypatch.setattr(exports_api.service, "export", fake_export)

    async with await _client(app) as client:
        response = await client.post("/api/exports", json={"recipe": ""})

    assert response.status_code == 422
    assert called is False


async def test_list_exports_returns_newest_first(app, session: FakeSession) -> None:
    add_bundle(session, make_bundle_row(id="b2", created_at=BASE_TIME + timedelta(minutes=1)))
    add_bundle(session, make_bundle_row(id="b4", created_at=BASE_TIME + timedelta(minutes=1)))
    add_bundle(session, make_bundle_row(id="b1", created_at=BASE_TIME))
    add_bundle(session, make_bundle_row(id="b3", created_at=BASE_TIME + timedelta(minutes=2)))

    async with await _client(app) as client:
        response = await client.get("/api/exports")

    assert response.status_code == 200
    payload = response.json()
    assert [item["id"] for item in payload] == ["b3", "b4", "b2", "b1"]
    assert payload[0]["download_url"] == "/api/exports/b3/download"
    sql = " ".join(str(session.statements[0]).split())
    assert "ORDER BY export_bundles.created_at DESC, export_bundles.id DESC" in sql


async def test_list_exports_returns_empty_history(app) -> None:
    async with await _client(app) as client:
        response = await client.get("/api/exports")

    assert response.status_code == 200
    assert response.json() == []


async def test_download_returns_zip_with_expected_filename(
    app, session: FakeSession, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    exports_dir = use_exports_dir(monkeypatch, tmp_path)
    data = b"PK\x03\x04 demo package"
    (exports_dir / "demo-0.1.0.zip").write_bytes(data)
    row = add_bundle(session, make_bundle_row(path="demo-0.1.0.zip"))

    async with await _client(app) as client:
        response = await client.get(f"/api/exports/{row.id}/download")

    assert response.status_code == 200
    assert response.content == data
    assert response.headers["content-type"] == "application/zip"
    assert response.headers["content-disposition"] == 'attachment; filename="demo-0.1.0.zip"'


@pytest.mark.parametrize(
    "overrides",
    [
        {"status": "failed", "path": "demo.zip"},
        {"status": "succeeded", "path": ""},
        {"status": "succeeded", "path": "absent.zip"},
    ],
)
async def test_download_returns_404_for_unavailable_bundles(
    app,
    session: FakeSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    overrides: dict[str, Any],
) -> None:
    use_exports_dir(monkeypatch, tmp_path)
    row = add_bundle(session, make_bundle_row(**overrides))

    async with await _client(app) as client:
        response = await client.get(f"/api/exports/{row.id}/download")

    assert response.status_code == 404


async def test_download_returns_404_for_missing_bundle(
    app, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    use_exports_dir(monkeypatch, tmp_path)

    async with await _client(app) as client:
        response = await client.get("/api/exports/missing/download")

    assert response.status_code == 404


async def test_download_rejects_directory_target(
    app, session: FakeSession, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    exports_dir = use_exports_dir(monkeypatch, tmp_path)
    (exports_dir / "demo.zip").mkdir()
    row = add_bundle(session, make_bundle_row(path="demo.zip"))

    async with await _client(app) as client:
        response = await client.get(f"/api/exports/{row.id}/download")

    assert response.status_code == 404


@pytest.mark.parametrize("path_kind", ["parent", "absolute"])
async def test_download_rejects_paths_outside_exports_dir(
    app,
    session: FakeSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    path_kind: str,
) -> None:
    use_exports_dir(monkeypatch, tmp_path)
    outside = tmp_path / "outside.zip"
    outside.write_bytes(b"do not serve")
    row = add_bundle(
        session,
        make_bundle_row(path="../outside.zip" if path_kind == "parent" else str(outside)),
    )

    async with await _client(app) as client:
        response = await client.get(f"/api/exports/{row.id}/download")

    assert response.status_code == 404
    assert response.content != b"do not serve"


async def test_download_rejects_symlink_escape(
    app, session: FakeSession, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    exports_dir = use_exports_dir(monkeypatch, tmp_path)
    outside = tmp_path / "outside.zip"
    outside.write_bytes(b"do not serve")
    (exports_dir / "demo.zip").symlink_to(outside)
    row = add_bundle(session, make_bundle_row(path="demo.zip"))

    async with await _client(app) as client:
        response = await client.get(f"/api/exports/{row.id}/download")

    assert response.status_code == 404
    assert response.content != b"do not serve"
