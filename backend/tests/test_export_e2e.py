"""End-to-end export of the real built-in harness.

This test drives the production exporter over the committed
``bundles/product-attribute-structuring`` recipe and the
``knowledge/amazon-us-eu-apparel`` dataset, runs the packaged
``scripts/check_package.py`` on the extracted zip, and proves that exporting
the same inputs twice is byte-identical. It uses a recording session that
serves the seeded Docling row, so no database or Docker is required.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any

from aura.models import McpServer
from aura.services.seed import (
    DOCLING_MCP_ARGS,
    DOCLING_MCP_ENV,
    DOCLING_MCP_HEALTH_CHECK,
    DOCLING_MCP_LICENSE,
    DOCLING_MCP_NAME,
    DOCLING_MCP_SOURCE_URL,
    DOCLING_MCP_VERSION,
)
from aura.services.skill_packages import SkillPackagesService


class _Result:
    def __init__(self, rows: list[McpServer]) -> None:
        self._rows = rows

    def scalars(self) -> _Result:
        return self

    def all(self) -> list[McpServer]:
        return list(self._rows)


class _ExportSession:
    """Serve MCP rows and record export writes without a database."""

    def __init__(self, servers: list[McpServer] | None = None) -> None:
        self.servers = list(servers or [])
        self.added: list[Any] = []
        self.commits = 0

    async def execute(self, statement: Any) -> _Result:
        entity = statement.column_descriptions[0].get("entity")
        if entity is None:
            return _Result([])
        return _Result([row for row in self.servers if isinstance(row, entity)])

    def add(self, row: Any) -> None:
        self.added.append(row)

    async def commit(self) -> None:
        self.commits += 1

    async def refresh(self, row: Any) -> None:
        return None


def seeded_docling_server() -> McpServer:
    """Build the Docling row ``seed_default_mcp_servers`` inserts, without a DB."""
    return McpServer(
        id="mcp-docling",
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


def make_session() -> _ExportSession:
    """Create a fresh session serving the seeded Docling row."""
    return _ExportSession([seeded_docling_server()])


def make_builtin_export_session(
    tmp_path: Path,
) -> tuple[SkillPackagesService, _ExportSession]:
    """Export the real built-in recipe with private roots and output isolated to tmp."""
    service = SkillPackagesService(
        private_bundles_dir=tmp_path / "var" / "bundles",
        private_knowledge_dir=tmp_path / "var" / "knowledge",
        exports_dir=tmp_path / "exports",
    )
    return service, make_session()


async def test_builtin_package_exports_and_validates(tmp_path: Path) -> None:
    service, session = make_builtin_export_session(tmp_path)
    row = await service.export(session, "product-attribute-structuring")
    assert row.status == "succeeded"
    assert session.added == [row]
    with zipfile.ZipFile(service.exports_dir / row.path) as archive:
        names = archive.namelist()
        assert "product-attribute-structuring/SKILL.md" in names
        assert "product-attribute-structuring/mcp.json" in names
        assert "product-attribute-structuring/references/knowledge/amazon-us-eu-apparel/manifest.json" in names
        assert "product-attribute-structuring/references/examples/clean-shirt/expected.compose_record.json" in names

        contents = {name: archive.read(name) for name in names}
        text = "\n".join(data.decode("utf-8", errors="ignore") for data in contents.values())
        # No credential-shaped token or absolute home path may leak into the
        # exported harness.
        for marker in ("sk-", "ghp_", "/Users/"):
            assert marker not in text
        # The pinned Docling server converts locally, so no literal service API
        # key may be exported in any form.
        assert "DOCLING_MCP_SERVICE_API_KEY" not in text

        mcp = json.loads(contents["product-attribute-structuring/mcp.json"])
        docling = mcp["mcpServers"]["docling"]
        assert docling["type"] == "stdio"
        assert docling["command"] == "uvx"
        assert docling["args"] == [
            "--from",
            "docling-mcp[local]==2.2.1",
            "docling-mcp-server",
            "--transport",
            "stdio",
        ]
        assert docling["env"] == {"DOCLING_MCP_CONVERSION_MODE": "local"}

        provenance_text = contents[
            "product-attribute-structuring/references/provenance.json"
        ].decode("utf-8")
        assert "created_at" not in provenance_text
        provenance = json.loads(provenance_text)
        assert provenance["package"] == {
            "name": "product-attribute-structuring",
            "version": "0.1.0",
        }

        assert row.manifest["package"] == "product-attribute-structuring"
        assert row.manifest["file_count"] == len(names)
        assert row.manifest["total_bytes"] == sum(len(data) for data in contents.values())
        assert [entry["path"] for entry in row.manifest["files"]] == names
        for entry in row.manifest["files"]:
            assert entry["sha256"] == hashlib.sha256(contents[entry["path"]]).hexdigest()

        extracted = tmp_path / "extracted"
        archive.extractall(extracted)

    package = extracted / "product-attribute-structuring"
    result = subprocess.run(
        [sys.executable, str(package / "scripts/check_package.py"), "--root", str(package)],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout)["valid"] is True

    second = await service.export(make_session(), "product-attribute-structuring")
    assert second.status == "succeeded"
    assert second.path != row.path
    assert second.sha256 == row.sha256
    assert second.manifest == row.manifest
    assert (service.exports_dir / second.path).read_bytes() == (
        service.exports_dir / row.path
    ).read_bytes()
