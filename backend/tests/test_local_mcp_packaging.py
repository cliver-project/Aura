"""Bundled MCP server source packaging tests.

A harness may ship its own stdio MCP server instead of referencing a database
row. The exporter must copy that source tree, write a launch entry, and record
provenance in the package.
"""

from __future__ import annotations

import json
import zipfile
from pathlib import Path
from typing import Any

import pytest

from aura.services.skill_packages import (
    PackageError,
    RecipeError,
    SkillPackagesService,
)

CHECKER_STUB = """#!/usr/bin/env python3
raise SystemExit(0)
"""


def recipe_payload(name: str = "demo") -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "name": name,
        "version": "0.1.0",
        "description": "Demo harness with a bundled MCP server.",
        "skill_source": "skill",
        "skill_metadata": {
            "version": "0.1.0",
            "license": "proprietary",
            "source": "owner",
        },
        "mcp_servers": [],
        "local_mcp_servers": [
            {
                "name": "image-tools",
                "directory": "mcp_servers/image_tools",
                "entrypoint": "server.py",
                "version": "0.1.0",
                "license": "proprietary",
                "description": "Local image tools.",
                "env": {"PYTHONUNBUFFERED": "1"},
                "health_check": {"type": "stdio", "tool": "cutout"},
            }
        ],
        "knowledge": [],
        "evals": "evals",
        "target": {"platform": "generic", "marketplaces": ["local"]},
    }


def make_bundle(root: Path, name: str = "demo") -> Path:
    bundle = root / name
    (bundle / "skill/scripts").mkdir(parents=True)
    (bundle / "skill/references/contracts").mkdir(parents=True)
    (bundle / "mcp_servers/image_tools").mkdir(parents=True)
    (bundle / "evals/case-one").mkdir(parents=True)
    (bundle / "skill/SKILL.md").write_text(
        f"---\nname: {name}\ndescription: Demo skill.\n---\n\n# Demo\n",
        encoding="utf-8",
    )
    (bundle / "skill/scripts/check_package.py").write_text(CHECKER_STUB, encoding="utf-8")
    pipeline = {
        "schema_version": "1.0",
        "name": name,
        "capabilities": {
            "image.cutout": {"server": "image-tools", "tool": "cutout"},
        },
        "inputs": {"image": {"schema": "references/contracts/image-input.schema.json"}},
        "steps": [
            {
                "id": "cutout",
                "executor": "tool",
                "capability": "image.cutout",
                "input": {"path": "${inputs.image.path}"},
                "output": {
                    "schema": "references/contracts/cutout-result.schema.json",
                    "on_invalid": "stop",
                },
            }
        ],
    }
    (bundle / "skill/references/pipeline.json").write_text(
        json.dumps(pipeline), encoding="utf-8"
    )
    for contract in ("image-input", "cutout-result"):
        (bundle / f"skill/references/contracts/{contract}.schema.json").write_text(
            json.dumps({"schema_version": "1.0", "type": "object"}), encoding="utf-8"
        )
    (bundle / "mcp_servers/image_tools/server.py").write_text(
        "def cutout():\n    return None\n", encoding="utf-8"
    )
    (bundle / "mcp_servers/image_tools/requirements.txt").write_text(
        "pillow==13.0.0\n", encoding="utf-8"
    )
    (bundle / "evals/case-one/input.json").write_text("{}", encoding="utf-8")
    (bundle / "recipe.json").write_text(
        json.dumps(recipe_payload(name)), encoding="utf-8"
    )
    return bundle


def make_service(tmp_path: Path) -> SkillPackagesService:
    return SkillPackagesService(
        bundles_dir=tmp_path / "bundles",
        private_bundles_dir=tmp_path / "var/bundles",
        knowledge_dir=tmp_path / "knowledge",
        private_knowledge_dir=tmp_path / "var/knowledge",
        exports_dir=tmp_path / "exports",
    )


def write_recipe(bundle: Path, payload: dict[str, Any]) -> None:
    (bundle / "recipe.json").write_text(json.dumps(payload), encoding="utf-8")


def test_resolve_recipe_exposes_local_mcp_servers(tmp_path: Path) -> None:
    service = make_service(tmp_path)
    make_bundle(service.bundles_dir)
    recipe = service.resolve_recipe("demo")
    assert [server.name for server in recipe.local_mcp_servers] == ["image-tools"]
    assert recipe.local_mcp_servers[0].directory == "mcp_servers/image_tools"
    view = service.list_recipes()[0]
    assert view["local_mcp_servers"] == ["image-tools"]
    assert view["valid"] is True


def test_build_packages_local_mcp_source_and_launch_entry(tmp_path: Path) -> None:
    service = make_service(tmp_path)
    make_bundle(service.bundles_dir)
    recipe = service.resolve_recipe("demo")
    build = service.build(recipe, [], "bundle-1")
    with zipfile.ZipFile(build.zip_path) as archive:
        names = set(archive.namelist())
        mcp = json.loads(archive.read("demo/mcp.json"))
        provenance = json.loads(archive.read("demo/references/provenance.json"))
    assert "demo/mcp_servers/image_tools/server.py" in names
    assert "demo/mcp_servers/image_tools/requirements.txt" in names
    assert mcp == {
        "mcpServers": {
            "image-tools": {
                "type": "stdio",
                "command": "python3",
                "args": ["mcp_servers/image_tools/server.py"],
                "env": {"PYTHONUNBUFFERED": "1"},
            }
        }
    }
    assert provenance["mcp"] == [
        {
            "name": "image-tools",
            "version": "0.1.0",
            "source": "harness:demo/mcp_servers/image_tools",
            "license": "proprietary",
            "source_type": "generated",
            "transport": "stdio",
            "path": "mcp_servers/image_tools",
            "description": "Local image tools.",
            "tools": ["cutout"],
            "health_check": {"type": "stdio", "tool": "cutout"},
        }
    ]
    assert build.manifest["local_mcp_servers"] == provenance["mcp"]


def test_recipe_rejects_local_server_name_collision(tmp_path: Path) -> None:
    service = make_service(tmp_path)
    bundle = make_bundle(service.bundles_dir)
    payload = recipe_payload()
    payload["mcp_servers"] = ["image-tools"]
    write_recipe(bundle, payload)
    with pytest.raises(RecipeError, match="local MCP server"):
        service.resolve_recipe("demo")


@pytest.mark.parametrize(
    "directory",
    ["../escape", "mcp_servers/../../escape", "/tmp/escape", "mcp_servers\\image_tools"],
)
def test_recipe_rejects_escaping_local_server_directory(
    tmp_path: Path, directory: str
) -> None:
    service = make_service(tmp_path)
    bundle = make_bundle(service.bundles_dir)
    payload = recipe_payload()
    payload["local_mcp_servers"][0]["directory"] = directory
    write_recipe(bundle, payload)
    with pytest.raises(RecipeError, match="local MCP server"):
        service.resolve_recipe("demo")


def test_recipe_rejects_missing_local_server_entrypoint(tmp_path: Path) -> None:
    service = make_service(tmp_path)
    bundle = make_bundle(service.bundles_dir)
    payload = recipe_payload()
    payload["local_mcp_servers"][0]["entrypoint"] = "missing.py"
    write_recipe(bundle, payload)
    with pytest.raises(RecipeError, match="entrypoint"):
        service.resolve_recipe("demo")


def test_build_rejects_local_server_source_that_is_a_symlink(tmp_path: Path) -> None:
    service = make_service(tmp_path)
    bundle = make_bundle(service.bundles_dir)
    server = bundle / "mcp_servers" / "image_tools"
    target = tmp_path / "outside"
    target.mkdir()
    (target / "server.py").write_text("print('outside')\n", encoding="utf-8")
    (server / "server.py").unlink()
    (server / "server.py").symlink_to(target / "server.py")
    with pytest.raises((RecipeError, PackageError), match="symlink"):
        service.build(service.resolve_recipe("demo"), [], "bundle-1")
