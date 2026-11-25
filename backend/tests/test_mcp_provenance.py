from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from types import SimpleNamespace

import httpx
import pytest

from aura.api.mcp import SOURCE_TYPES
from aura.db import get_session
from aura.main import create_app
from aura.models import McpServer
from aura.schemas import McpOut
from aura.services.mcp_service import masked_server

VALID_SOURCE_TYPES = {"", "open-source", "custom", "external"}


class FakeSession:
    def __init__(self, rows: dict | None = None) -> None:
        self.rows = rows or {}
        self.added: list = []
        self.commits = 0

    async def get(self, model, key):  # noqa: ANN001, ANN202
        return self.rows.get((model, key))

    async def execute(self, statement):  # noqa: ANN001, ANN202
        return _EmptyResult()

    def add(self, row) -> None:  # noqa: ANN001
        self.added.append(row)

    async def commit(self) -> None:
        self.commits += 1

    async def refresh(self, row) -> None:  # noqa: ANN001
        now = datetime.now(UTC)
        if getattr(row, "id", None) is None:
            row.id = "generated"
        if getattr(row, "created_at", None) is None:
            row.created_at = now
        if getattr(row, "updated_at", None) is None:
            row.updated_at = now

    async def rollback(self) -> None:
        return None


class _EmptyResult:
    def scalar_one_or_none(self):  # noqa: ANN202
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


def test_mcp_out_includes_provenance_defaults() -> None:
    out = McpOut(
        id="m1",
        name="docling",
        description="",
        transport="stdio",
        command="uvx",
        args=[],
        env={},
        url="",
        headers={},
        enabled=True,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    assert out.source_type == ""
    assert out.source_url == ""
    assert out.version == ""
    assert out.license == ""
    assert out.health_check == {}


def test_source_types_match_the_provenance_contract() -> None:
    assert SOURCE_TYPES == VALID_SOURCE_TYPES


def test_masked_server_exposes_provenance_and_masks_only_secrets() -> None:
    server = SimpleNamespace(
        id="m1",
        name="docling",
        description="Local document conversion.",
        transport="stdio",
        command="uvx",
        args=["--from", "docling-mcp[local]==2.2.1"],
        env={"DOCLING_MCP_CONVERSION_MODE": "local", "API_KEY": "secret"},
        url="",
        headers={"Authorization": "Bearer secret"},
        enabled=True,
        source_type="open-source",
        source_url="https://github.com/docling-project/docling-mcp",
        version="2.2.1",
        license="MIT",
        health_check={"tool": "convert_document_into_docling_document"},
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )

    masked = masked_server(server)

    assert masked["source_type"] == "open-source"
    assert masked["source_url"] == "https://github.com/docling-project/docling-mcp"
    assert masked["version"] == "2.2.1"
    assert masked["license"] == "MIT"
    assert masked["health_check"] == {"tool": "convert_document_into_docling_document"}
    assert masked["env"]["API_KEY"] == "********"
    assert masked["env"]["DOCLING_MCP_CONVERSION_MODE"] == "local"
    assert masked["headers"]["Authorization"] == "********"


async def test_create_rejects_unknown_source_type(app) -> None:
    async with await _client(app) as client:
        response = await client.post("/api/mcp-servers", json={"name": "x", "source_type": "vendor"})
    assert response.status_code == 422


async def test_update_rejects_unknown_source_type(app, session: FakeSession) -> None:
    session.rows[(McpServer, "m1")] = SimpleNamespace(id="m1", transport="stdio")

    async with await _client(app) as client:
        response = await client.patch("/api/mcp-servers/m1", json={"source_type": "vendor"})

    assert response.status_code == 422


@pytest.mark.parametrize(
    "field",
    ["description", "source_url", "version", "license", "health_check"],
)
async def test_update_rejects_explicit_null_for_non_nullable_field(
    app, session: FakeSession, field: str
) -> None:
    session.rows[(McpServer, "m1")] = SimpleNamespace(
        id="m1",
        description="Demo.",
        transport="stdio",
        source_url="https://example.com/mcp",
        version="1.0.0",
        license="MIT",
        health_check={},
    )

    async with await _client(app) as client:
        response = await client.patch("/api/mcp-servers/m1", json={field: None})

    assert response.status_code == 422
    assert field in response.json()["detail"]


async def test_create_persists_provenance_and_masks_secrets(app, session: FakeSession) -> None:
    payload = {
        "name": "docling",
        "transport": "stdio",
        "command": "uvx",
        "args": ["--from", "docling-mcp[local]==2.2.1"],
        "env": {"DOCLING_MCP_CONVERSION_MODE": "local", "API_KEY": "secret"},
        "source_type": "open-source",
        "source_url": "https://github.com/docling-project/docling-mcp",
        "version": "2.2.1",
        "license": "MIT",
        "health_check": {"tool": "convert_document_into_docling_document"},
    }

    async with await _client(app) as client:
        response = await client.post("/api/mcp-servers", json=payload)

    assert response.status_code == 201
    body = response.json()
    assert body["source_type"] == "open-source"
    assert body["source_url"] == "https://github.com/docling-project/docling-mcp"
    assert body["version"] == "2.2.1"
    assert body["license"] == "MIT"
    assert body["health_check"] == {"tool": "convert_document_into_docling_document"}
    assert body["env"]["API_KEY"] == "********"
    assert body["env"]["DOCLING_MCP_CONVERSION_MODE"] == "local"

    stored = session.added[0]
    assert stored.version == "2.2.1"
    assert stored.health_check == {"tool": "convert_document_into_docling_document"}
