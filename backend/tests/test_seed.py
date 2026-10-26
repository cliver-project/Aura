from aura.models import McpServer
from aura.services.seed import (
    DEFAULT_AGENTS,
    DOCLING_MCP_ARGS,
    DOCLING_MCP_ENV,
    DOCLING_MCP_HEALTH_CHECK,
    DOCLING_MCP_LICENSE,
    DOCLING_MCP_NAME,
    DOCLING_MCP_SOURCE_URL,
    DOCLING_MCP_VERSION,
    KNOWLEDGE_ROLE_KEYS,
    LEGACY_RAGFLOW_MCP_URL,
    RAGFLOW_MCP_HEADERS,
    RAGFLOW_MCP_NAME,
    RAGFLOW_MCP_URL,
    knowledge_mcp_ids,
    knowledge_skill_names,
    seed_default_mcp_servers,
)


def test_default_agent_roles_are_unique() -> None:
    roles = [str(agent["role_key"]) for agent in DEFAULT_AGENTS]
    assert len(roles) == len(set(roles))


def test_pipeline_roles_are_seeded() -> None:
    roles = {str(agent["role_key"]) for agent in DEFAULT_AGENTS}
    required = {
        "ba",
        "architect",
        "risk-reviewer",
        "test-reviewer",
        "architecture-reviewer",
        "developer",
        "qe",
        "code-reviewer",
    }
    assert required <= roles


def test_knowledge_roles_include_pipeline_roles() -> None:
    assert {"ba", "architect", "risk-reviewer", "test-reviewer", "architecture-reviewer"} <= KNOWLEDGE_ROLE_KEYS


def test_ragflow_mcp_defaults_use_standalone_sse() -> None:
    assert RAGFLOW_MCP_URL == "{{ragflow_mcp_url}}"
    assert RAGFLOW_MCP_HEADERS == {"api_key": "{{ragflow_api_key}}"}


def test_knowledge_defaults_are_idempotent() -> None:
    assert knowledge_skill_names("ba", ["knowledge-base"]) == ["knowledge-base"]
    assert knowledge_skill_names("ba", []) == ["knowledge-base"]
    assert knowledge_skill_names("developer", []) == []
    assert knowledge_mcp_ids("ba", "server-1", ["server-1"]) == ["server-1"]
    assert knowledge_mcp_ids("ba", "server-1", []) == ["server-1"]
    assert knowledge_mcp_ids("developer", "server-1", []) == []


def test_docling_mcp_definition_is_pinned() -> None:
    assert DOCLING_MCP_NAME == "docling"
    assert DOCLING_MCP_VERSION == "2.2.1"
    assert DOCLING_MCP_ARGS[:2] == ["--from", "docling-mcp[local]==2.2.1"]
    assert DOCLING_MCP_ARGS[2:] == ["docling-mcp-server", "--transport", "stdio"]
    assert DOCLING_MCP_ENV == {"DOCLING_MCP_CONVERSION_MODE": "local"}
    assert DOCLING_MCP_SOURCE_URL == "https://github.com/docling-project/docling-mcp"
    assert DOCLING_MCP_LICENSE == "MIT"
    assert DOCLING_MCP_HEALTH_CHECK == {
        "description": "Convert a one-page fixture PDF and export its Markdown.",
        "tool": "convert_document_into_docling_document",
        "expected": "a document_key is returned, then Markdown is exported",
    }


class _FakeScalars:
    def __init__(self, rows: list[McpServer]) -> None:
        self._rows = rows

    def all(self) -> list[McpServer]:
        return list(self._rows)


class _FakeResult:
    def __init__(self, rows: list[McpServer]) -> None:
        self._rows = rows

    def scalars(self) -> _FakeScalars:
        return _FakeScalars(self._rows)


class FakeSeedSession:
    def __init__(self, rows: list[McpServer] | None = None) -> None:
        self.rows: dict[str, McpServer] = {row.name: row for row in rows or []}
        self.added: list[McpServer] = []
        self.commits = 0

    async def execute(self, statement) -> _FakeResult:  # noqa: ANN001
        return _FakeResult(list(self.rows.values()))

    def add(self, row: McpServer) -> None:
        self.added.append(row)
        self.rows[row.name] = row

    async def commit(self) -> None:
        self.commits += 1

    async def refresh(self, row: McpServer) -> None:
        return None


def _docling_rows(session: FakeSeedSession) -> list[McpServer]:
    return [row for row in session.rows.values() if row.name == DOCLING_MCP_NAME]


async def test_seeding_twice_adds_one_docling_row() -> None:
    session = FakeSeedSession()

    ragflow = await seed_default_mcp_servers(session)
    await seed_default_mcp_servers(session)

    assert ragflow is not None
    assert ragflow.name == RAGFLOW_MCP_NAME
    assert [row.name for row in session.added].count(DOCLING_MCP_NAME) == 1
    docling_rows = _docling_rows(session)
    assert len(docling_rows) == 1
    docling = docling_rows[0]
    assert docling.transport == "stdio"
    assert docling.command == "uvx"
    assert docling.args == DOCLING_MCP_ARGS
    assert docling.env == DOCLING_MCP_ENV
    assert docling.enabled is True
    assert docling.source_type == "open-source"
    assert docling.source_url == DOCLING_MCP_SOURCE_URL
    assert docling.version == DOCLING_MCP_VERSION
    assert docling.license == DOCLING_MCP_LICENSE
    assert docling.health_check == DOCLING_MCP_HEALTH_CHECK


async def test_existing_docling_row_is_never_overwritten() -> None:
    existing = McpServer(
        name=DOCLING_MCP_NAME,
        description="Custom Docling setup.",
        transport="http",
        command="",
        args=[],
        env={},
        url="http://127.0.0.1:9999/mcp",
        headers={},
        enabled=False,
        source_type="custom",
        source_url="https://example.test/custom-docling",
        version="0.0.1",
        license="Apache-2.0",
        health_check={},
    )
    session = FakeSeedSession([existing])

    ragflow = await seed_default_mcp_servers(session)
    await seed_default_mcp_servers(session)

    assert ragflow is not None
    assert ragflow.name == RAGFLOW_MCP_NAME
    assert [row.name for row in session.added].count(DOCLING_MCP_NAME) == 0
    assert _docling_rows(session) == [existing]
    assert existing.transport == "http"
    assert existing.url == "http://127.0.0.1:9999/mcp"
    assert existing.enabled is False
    assert existing.source_type == "custom"
    assert existing.version == "0.0.1"
    assert existing.license == "Apache-2.0"
    assert existing.health_check == {}


async def test_legacy_ragflow_url_and_headers_are_repaired() -> None:
    existing = McpServer(
        name=RAGFLOW_MCP_NAME,
        description="",
        transport="http",
        url=LEGACY_RAGFLOW_MCP_URL,
        headers={"Authorization": "Bearer old"},
        enabled=True,
    )
    session = FakeSeedSession([existing])

    ragflow = await seed_default_mcp_servers(session)

    assert ragflow is existing
    assert existing.url == RAGFLOW_MCP_URL
    assert existing.transport == "sse"
    assert existing.headers == RAGFLOW_MCP_HEADERS
