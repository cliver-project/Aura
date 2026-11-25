"""Tests for export recipe resolution and listing.

Recipes live in ``bundles/<name>`` (built-in) and ``var/bundles/<name>``
(owner-private). Every test that reads or writes recipe content uses a tmp
fixture so the committed built-in recipe, skill, knowledge, and evals are never
touched.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import threading
import zipfile
from pathlib import Path
from typing import Any

import pytest

from aura.config import get_settings
from aura.models import ExportBundle, McpServer
from aura.services.skill_packages import (
    PackageError,
    Recipe,
    RecipeError,
    SkillPackagesService,
    _redact_error,
    _scan_text,
)


def recipe_payload(name: str, version: str = "0.1.0") -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "name": name,
        "version": version,
        "description": f"Demo recipe for {name}.",
        "skill_source": "skill",
        "skill_metadata": {
            "version": version,
            "license": "proprietary",
            "source": "owner",
        },
        "mcp_servers": ["docling"],
        "knowledge": ["demo-knowledge"],
        "evals": "evals",
        "target": {"platform": "demo", "marketplaces": ["MARKETPLACE"]},
    }


def write_recipe(bundle: Path, payload: dict[str, Any]) -> None:
    (bundle / "recipe.json").write_text(json.dumps(payload), encoding="utf-8")


def make_bundle(root: Path, name: str, version: str = "0.1.0") -> Path:
    """Create a valid bundle: recipe, matching skill front matter, and an eval case."""
    bundle = root / name
    (bundle / "skill").mkdir(parents=True)
    (bundle / "evals" / "case-one").mkdir(parents=True)
    (bundle / "skill" / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: Demo skill for {name}.\n---\n\n# Demo\n",
        encoding="utf-8",
    )
    write_recipe(bundle, recipe_payload(name, version))
    return bundle


def make_service(tmp_path: Path) -> SkillPackagesService:
    return SkillPackagesService(
        bundles_dir=tmp_path / "bundles",
        private_bundles_dir=tmp_path / "var/bundles",
        knowledge_dir=tmp_path / "knowledge",
        private_knowledge_dir=tmp_path / "var/knowledge",
        exports_dir=tmp_path / "exports",
    )


def test_private_recipe_overrides_builtin(tmp_path: Path) -> None:
    builtin = make_bundle(tmp_path / "bundles", "demo", version="0.1.0")
    private = make_bundle(tmp_path / "var/bundles", "demo", version="0.2.0")
    assert builtin != private
    service = make_service(tmp_path)
    views = service.list_recipes()
    assert [(v["name"], v["version"], v["source"]) for v in views] == [("demo", "0.2.0", "private")]
    assert service.resolve_recipe("demo").root == private


def test_recipe_name_traversal_is_rejected(tmp_path: Path) -> None:
    service = make_service(tmp_path)
    with pytest.raises(KeyError):
        service.resolve_recipe("../escape")


def test_invalid_recipe_is_listed_but_not_resolved(tmp_path: Path) -> None:
    bundle = make_bundle(tmp_path / "bundles", "demo")
    (bundle / "recipe.json").write_text('{"schema_version": "1.0"}')
    service = make_service(tmp_path)
    views = service.list_recipes()
    assert views[0]["valid"] is False
    assert views[0]["error"]
    with pytest.raises(RecipeError):
        service.resolve_recipe("demo")


def test_skill_name_must_match_recipe(tmp_path: Path) -> None:
    bundle = make_bundle(tmp_path / "bundles", "demo")
    (bundle / "skill/SKILL.md").write_text(
        "---\nname: other-skill\ndescription: Demo.\n---\n\n# Other\n"
    )
    service = make_service(tmp_path)
    with pytest.raises(RecipeError, match="SKILL.md"):
        service.resolve_recipe("demo")


def test_malformed_private_recipe_overrides_builtin(tmp_path: Path) -> None:
    make_bundle(tmp_path / "bundles", "demo", version="0.1.0")
    private = make_bundle(tmp_path / "var/bundles", "demo", version="0.2.0")
    (private / "recipe.json").write_text("{not json", encoding="utf-8")
    service = make_service(tmp_path)
    views = service.list_recipes()
    assert [(v["name"], v["source"], v["valid"]) for v in views] == [("demo", "private", False)]
    with pytest.raises(RecipeError):
        service.resolve_recipe("demo")


def test_resolve_recipe_bare_private_directory_does_not_shadow_builtin(tmp_path: Path) -> None:
    builtin = make_bundle(tmp_path / "bundles", "demo", version="0.1.0")
    (tmp_path / "var/bundles/demo").mkdir(parents=True)
    service = make_service(tmp_path)
    views = service.list_recipes()
    assert [(v["name"], v["version"], v["source"], v["valid"]) for v in views] == [
        ("demo", "0.1.0", "builtin", True)
    ]
    recipe = service.resolve_recipe("demo")
    assert recipe.source == "builtin"
    assert recipe.root == builtin


def test_resolve_recipe_bare_private_directory_without_builtin_is_missing(tmp_path: Path) -> None:
    (tmp_path / "var/bundles/demo").mkdir(parents=True)
    service = make_service(tmp_path)
    with pytest.raises(KeyError, match="Recipe not found"):
        service.resolve_recipe("demo")


def test_resolve_recipe_bare_builtin_directory_is_missing(tmp_path: Path) -> None:
    bundle = make_bundle(tmp_path / "bundles", "demo")
    (bundle / "recipe.json").unlink()
    service = make_service(tmp_path)
    with pytest.raises(KeyError, match="Recipe not found"):
        service.resolve_recipe("demo")


def test_resolve_recipe_missing_raises_key_error(tmp_path: Path) -> None:
    service = make_service(tmp_path)
    with pytest.raises(KeyError, match="Recipe not found"):
        service.resolve_recipe("missing")


def test_resolve_recipe_name_must_match_directory(tmp_path: Path) -> None:
    bundle = make_bundle(tmp_path / "bundles", "demo")
    write_recipe(bundle, recipe_payload("other-name"))
    service = make_service(tmp_path)
    with pytest.raises(RecipeError):
        service.resolve_recipe("demo")


def test_resolve_recipe_rejects_unknown_keys(tmp_path: Path) -> None:
    bundle = make_bundle(tmp_path / "bundles", "demo")
    payload = recipe_payload("demo")
    payload["unexpected"] = True
    write_recipe(bundle, payload)
    service = make_service(tmp_path)
    with pytest.raises(RecipeError, match="unexpected"):
        service.resolve_recipe("demo")


def test_list_recipes_defaults_description_to_empty(tmp_path: Path) -> None:
    bundle = make_bundle(tmp_path / "bundles", "demo")
    payload = recipe_payload("demo")
    del payload["description"]
    write_recipe(bundle, payload)
    service = make_service(tmp_path)
    assert service.list_recipes()[0]["valid"] is True
    assert service.resolve_recipe("demo").description == ""


def test_list_recipes_reports_full_valid_view(tmp_path: Path) -> None:
    make_bundle(tmp_path / "bundles", "demo", version="1.2.3")
    service = make_service(tmp_path)
    assert service.list_recipes() == [
        {
            "name": "demo",
            "version": "1.2.3",
            "description": "Demo recipe for demo.",
            "source": "builtin",
            "skill_name": "demo",
            "target": {"platform": "demo", "marketplaces": ["MARKETPLACE"]},
            "mcp_servers": ["docling"],
            "local_mcp_servers": [],
            "knowledge": ["demo-knowledge"],
            "valid": True,
            "error": None,
        }
    ]


def test_list_recipes_sorted_by_name(tmp_path: Path) -> None:
    make_bundle(tmp_path / "bundles", "zeta")
    make_bundle(tmp_path / "bundles", "alpha")
    make_bundle(tmp_path / "var/bundles", "beta")
    service = make_service(tmp_path)
    assert [view["name"] for view in service.list_recipes()] == ["alpha", "beta", "zeta"]


def test_list_recipes_service_defaults_follow_settings() -> None:
    service = SkillPackagesService()
    settings = get_settings()
    assert service.bundles_dir == settings.bundles_dir
    assert service.private_bundles_dir == settings.private_bundles_dir
    assert service.knowledge_dir == settings.knowledge_dir
    assert service.private_knowledge_dir == settings.private_knowledge_dir
    assert service.exports_dir == settings.exports_dir


def test_resolve_recipe_rejects_duplicate_mcp_servers(tmp_path: Path) -> None:
    bundle = make_bundle(tmp_path / "bundles", "demo")
    payload = recipe_payload("demo")
    payload["mcp_servers"] = ["docling", "docling"]
    write_recipe(bundle, payload)
    service = make_service(tmp_path)
    with pytest.raises(RecipeError):
        service.resolve_recipe("demo")


def test_resolve_recipe_rejects_duplicate_knowledge(tmp_path: Path) -> None:
    bundle = make_bundle(tmp_path / "bundles", "demo")
    payload = recipe_payload("demo")
    payload["knowledge"] = ["demo-knowledge", "demo-knowledge"]
    write_recipe(bundle, payload)
    service = make_service(tmp_path)
    with pytest.raises(RecipeError):
        service.resolve_recipe("demo")


def test_resolve_recipe_rejects_blank_mcp_server_name(tmp_path: Path) -> None:
    bundle = make_bundle(tmp_path / "bundles", "demo")
    payload = recipe_payload("demo")
    payload["mcp_servers"] = ["docling", "  "]
    write_recipe(bundle, payload)
    service = make_service(tmp_path)
    with pytest.raises(RecipeError):
        service.resolve_recipe("demo")


@pytest.mark.parametrize("version", ["1.0", "not-a-version", "v1.2.3", "1.2.3.4"])
def test_resolve_recipe_rejects_non_semver_version(tmp_path: Path, version: str) -> None:
    bundle = make_bundle(tmp_path / "bundles", "demo")
    payload = recipe_payload("demo")
    payload["version"] = version
    write_recipe(bundle, payload)
    service = make_service(tmp_path)
    with pytest.raises(RecipeError):
        service.resolve_recipe("demo")


@pytest.mark.parametrize("version", ["0.0.1", "1.2.3-rc.1", "1.2.3+build.5", "1.2.3-rc.1+build.5"])
def test_resolve_recipe_accepts_semver_versions(tmp_path: Path, version: str) -> None:
    make_bundle(tmp_path / "bundles", "demo", version=version)
    service = make_service(tmp_path)
    assert service.resolve_recipe("demo").version == version


def test_resolve_recipe_rejects_other_skill_source(tmp_path: Path) -> None:
    bundle = make_bundle(tmp_path / "bundles", "demo")
    payload = recipe_payload("demo")
    payload["skill_source"] = "skills"
    write_recipe(bundle, payload)
    service = make_service(tmp_path)
    with pytest.raises(RecipeError):
        service.resolve_recipe("demo")


@pytest.mark.parametrize("field", ["version", "license", "source"])
def test_resolve_recipe_rejects_empty_skill_metadata(tmp_path: Path, field: str) -> None:
    bundle = make_bundle(tmp_path / "bundles", "demo")
    payload = recipe_payload("demo")
    payload["skill_metadata"][field] = ""
    write_recipe(bundle, payload)
    service = make_service(tmp_path)
    with pytest.raises(RecipeError):
        service.resolve_recipe("demo")


def test_resolve_recipe_accepts_recipe_without_evals(tmp_path: Path) -> None:
    bundle = make_bundle(tmp_path / "bundles", "demo")
    payload = recipe_payload("demo")
    del payload["evals"]
    write_recipe(bundle, payload)
    service = make_service(tmp_path)
    recipe = service.resolve_recipe("demo")
    assert recipe.evals is None
    assert recipe.skill_source == (tmp_path / "bundles" / "demo" / "skill").resolve()


def test_resolve_recipe_rejects_evals_outside_recipe(tmp_path: Path) -> None:
    bundle = make_bundle(tmp_path / "bundles", "demo")
    (tmp_path / "bundles" / "outside").mkdir(parents=True)
    payload = recipe_payload("demo")
    payload["evals"] = "../outside"
    write_recipe(bundle, payload)
    service = make_service(tmp_path)
    with pytest.raises(RecipeError):
        service.resolve_recipe("demo")


def test_resolve_recipe_rejects_absolute_evals_path(tmp_path: Path) -> None:
    bundle = make_bundle(tmp_path / "bundles", "demo")
    payload = recipe_payload("demo")
    payload["evals"] = str(tmp_path / "bundles" / "demo" / "evals")
    write_recipe(bundle, payload)
    service = make_service(tmp_path)
    with pytest.raises(RecipeError):
        service.resolve_recipe("demo")


def test_resolve_recipe_rejects_missing_evals_directory(tmp_path: Path) -> None:
    bundle = make_bundle(tmp_path / "bundles", "demo")
    payload = recipe_payload("demo")
    payload["evals"] = "missing-evals"
    write_recipe(bundle, payload)
    service = make_service(tmp_path)
    with pytest.raises(RecipeError):
        service.resolve_recipe("demo")


@pytest.mark.parametrize(
    "target",
    [
        {"marketplaces": ["MARKETPLACE"]},
        {"platform": "demo"},
        {"platform": "", "marketplaces": ["MARKETPLACE"]},
        {"platform": "demo", "marketplaces": []},
        {"platform": "demo", "marketplaces": [""]},
    ],
)
def test_resolve_recipe_rejects_invalid_target(tmp_path: Path, target: dict[str, Any]) -> None:
    bundle = make_bundle(tmp_path / "bundles", "demo")
    payload = recipe_payload("demo")
    payload["target"] = target
    write_recipe(bundle, payload)
    service = make_service(tmp_path)
    with pytest.raises(RecipeError):
        service.resolve_recipe("demo")


def test_resolve_recipe_keeps_full_target_dict(tmp_path: Path) -> None:
    bundle = make_bundle(tmp_path / "bundles", "demo")
    payload = recipe_payload("demo")
    payload["target"] = {
        "platform": "amazon",
        "marketplaces": ["ATVPDKIKX0DER"],
        "category_scope": ["apparel"],
    }
    write_recipe(bundle, payload)
    service = make_service(tmp_path)
    assert service.resolve_recipe("demo").target == payload["target"]


def test_resolve_recipe_requires_skill_md(tmp_path: Path) -> None:
    bundle = make_bundle(tmp_path / "bundles", "demo")
    (bundle / "skill" / "SKILL.md").unlink()
    service = make_service(tmp_path)
    with pytest.raises(RecipeError, match="SKILL.md"):
        service.resolve_recipe("demo")


@pytest.mark.parametrize(
    "skill_text",
    [
        "# No front matter\n",
        "---\nname: demo\n---\n\n# Missing description\n",
        "---\nname: demo\ndescription: Demo.\nlicense: MIT\n---\n\n# Extra key\n",
        "---\nname: demo\ndescription: ''\n---\n\n# Empty description\n",
    ],
)
def test_resolve_recipe_rejects_invalid_skill_front_matter(tmp_path: Path, skill_text: str) -> None:
    bundle = make_bundle(tmp_path / "bundles", "demo")
    (bundle / "skill/SKILL.md").write_text(skill_text, encoding="utf-8")
    service = make_service(tmp_path)
    with pytest.raises(RecipeError, match="SKILL.md"):
        service.resolve_recipe("demo")


def test_resolve_recipe_rejects_symlinked_recipe_directory_escape(tmp_path: Path) -> None:
    outside = make_bundle(tmp_path / "outside", "demo")
    (tmp_path / "bundles").mkdir()
    (tmp_path / "bundles" / "demo").symlink_to(outside, target_is_directory=True)
    service = make_service(tmp_path)
    with pytest.raises(RecipeError):
        service.resolve_recipe("demo")


def test_resolve_recipe_rejects_symlinked_evals_escape(tmp_path: Path) -> None:
    bundle = make_bundle(tmp_path / "bundles", "demo")
    outside = tmp_path / "outside-evals"
    (outside / "case-one").mkdir(parents=True)
    shutil.rmtree(bundle / "evals")
    (bundle / "evals").symlink_to(outside, target_is_directory=True)
    service = make_service(tmp_path)
    with pytest.raises(RecipeError):
        service.resolve_recipe("demo")


def test_resolve_recipe_rejects_symlinked_skill_escape(tmp_path: Path) -> None:
    bundle = make_bundle(tmp_path / "bundles", "demo")
    outside = tmp_path / "outside-skill"
    outside.mkdir()
    (outside / "SKILL.md").write_text(
        "---\nname: demo\ndescription: Demo.\n---\n", encoding="utf-8"
    )
    shutil.rmtree(bundle / "skill")
    (bundle / "skill").symlink_to(outside, target_is_directory=True)
    service = make_service(tmp_path)
    with pytest.raises(RecipeError):
        service.resolve_recipe("demo")


def make_symlink_or_skip(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target, target_is_directory=True)
    except (NotImplementedError, OSError) as exc:  # platform without symlink support
        pytest.skip(f"symlinks unavailable: {exc}")


def test_list_recipes_survives_nul_evals_path(tmp_path: Path) -> None:
    bundle = make_bundle(tmp_path / "bundles", "demo")
    payload = recipe_payload("demo")
    payload["evals"] = "\x00"
    write_recipe(bundle, payload)
    service = make_service(tmp_path)
    views = service.list_recipes()
    assert views[0]["valid"] is False
    assert views[0]["error"]
    with pytest.raises(RecipeError):
        service.resolve_recipe("demo")


def test_list_recipes_survives_surrogate_evals_path(tmp_path: Path) -> None:
    bundle = make_bundle(tmp_path / "bundles", "demo")
    payload = recipe_payload("demo")
    payload["evals"] = "\ud800"
    write_recipe(bundle, payload)
    service = make_service(tmp_path)
    views = service.list_recipes()
    assert views[0]["valid"] is False
    assert views[0]["error"]
    with pytest.raises(RecipeError):
        service.resolve_recipe("demo")


def test_list_recipes_survives_skill_symlink_loop(tmp_path: Path) -> None:
    bundle = make_bundle(tmp_path / "bundles", "demo")
    skill_dir = bundle / "skill"
    shutil.rmtree(skill_dir)
    make_symlink_or_skip(skill_dir, skill_dir)
    service = make_service(tmp_path)
    views = service.list_recipes()
    assert views[0]["valid"] is False
    assert views[0]["error"]
    with pytest.raises(RecipeError):
        service.resolve_recipe("demo")


def test_list_recipes_survives_evals_symlink_loop(tmp_path: Path) -> None:
    bundle = make_bundle(tmp_path / "bundles", "demo")
    evals_dir = bundle / "evals"
    shutil.rmtree(evals_dir)
    make_symlink_or_skip(evals_dir, evals_dir)
    service = make_service(tmp_path)
    views = service.list_recipes()
    assert views[0]["valid"] is False
    assert views[0]["error"]
    with pytest.raises(RecipeError):
        service.resolve_recipe("demo")


# ---------------------------------------------------------------------------
# Package assembly (Task 11)
# ---------------------------------------------------------------------------

DEMO_SKILL = "demo-skill"
KNOWLEDGE_NAME = "amazon-us-eu-apparel"

CHECKER_STUB = (
    '"""Stub package checker used by assembly tests."""\n'
    "import json\n"
    "\n"
    'print(json.dumps({"valid": True}))\n'
)
FAILING_CHECKER_STUB = (
    "import sys\n"
    "\n"
    'print("stub failure: package is broken")\n'
    "sys.exit(1)\n"
)
LEAKY_FAILING_CHECKER_STUB = (
    "import sys\n"
    "\n"
    'print("checker exploded: sk-abcdefghijklmnopqrstuvwxyz")\n'
    'print("Authorization: Bearer abcdefghijklmnopqrstuvwxyz")\n'
    "sys.exit(1)\n"
)


def write_knowledge_dataset(
    root: Path,
    name: str,
    *,
    version: str = "2026.10.0",
    sensitivity: str = "internal",
) -> Path:
    dataset = root / name
    dataset.mkdir(parents=True, exist_ok=True)
    (dataset / "manifest.json").write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "name": name,
                "version": version,
                "sensitivity": sensitivity,
                "license": "owner-curated",
            }
        ),
        encoding="utf-8",
    )
    (dataset / "taxonomy.json").write_text('{"shirt": true}', encoding="utf-8")
    return dataset


def make_export_bundle(
    root: Path,
    name: str = DEMO_SKILL,
    *,
    knowledge: tuple[str, ...] = (KNOWLEDGE_NAME,),
    server: str = "demo",
) -> Path:
    """Create a bundle shaped for package assembly: skill, knowledge, and evals."""
    bundle = root / name
    (bundle / "skill/scripts").mkdir(parents=True)
    (bundle / "skill/references/contracts").mkdir(parents=True)
    (bundle / "evals/clean-shirt").mkdir(parents=True)
    (bundle / "skill/SKILL.md").write_text(
        f"---\nname: {name}\ndescription: Demo harness.\n---\n\n# Demo\n", encoding="utf-8"
    )
    (bundle / "skill/scripts/check_package.py").write_text(CHECKER_STUB, encoding="utf-8")
    pipeline = {
        "schema_version": "1.0",
        "name": name,
        "capabilities": {
            "document.extract_text": {"server": server, "tool": "tool_a", "then": "tool_b"},
        },
        "inputs": {"product": {"schema": "references/contracts/product-input.schema.json"}},
        "steps": [],
    }
    (bundle / "skill/references/pipeline.json").write_text(json.dumps(pipeline), encoding="utf-8")
    (bundle / "skill/references/contracts/step-result.schema.json").write_text(
        json.dumps({"schema_version": "1.0"}), encoding="utf-8"
    )
    (bundle / "evals/clean-shirt/source.txt").write_text("A navy cotton shirt.\n", encoding="utf-8")
    for dataset_name in knowledge:
        write_knowledge_dataset(bundle / "knowledge", dataset_name)
    payload = recipe_payload(name)
    payload["mcp_servers"] = [server]
    payload["knowledge"] = list(knowledge)
    write_recipe(bundle, payload)
    return bundle


def make_export_server(**overrides: Any) -> McpServer:
    values: dict[str, Any] = {
        "id": "mcp-demo",
        "name": "demo",
        "description": "Demo MCP server.",
        "transport": "stdio",
        "command": "demo-server",
        "args": ["--transport", "stdio"],
        "env": {},
        "url": "",
        "headers": {},
        "enabled": True,
        "source_type": "open-source",
        "source_url": "https://example.com/demo-mcp",
        "version": "1.2.3",
        "license": "MIT",
        "health_check": {
            "description": "Run tool_a.",
            "tool": "tool_a",
            "expected": "one result",
        },
    }
    values.update(overrides)
    return McpServer(**values)


def make_export_fixture(
    tmp_path: Path,
    *,
    env: dict[str, str] | None = None,
    knowledge: tuple[str, ...] = (KNOWLEDGE_NAME,),
    **server_overrides: Any,
) -> tuple[SkillPackagesService, Recipe, list[McpServer]]:
    service = make_service(tmp_path)
    make_export_bundle(service.bundles_dir, knowledge=knowledge)
    server_overrides.setdefault("env", dict(env or {}))
    server = make_export_server(**server_overrides)
    return service, service.resolve_recipe(DEMO_SKILL), [server]


def snapshot_tree(root: Path) -> dict[str, str]:
    snapshot: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if "__pycache__" in path.parts or path.suffix == ".pyc" or not path.is_file():
            continue
        snapshot[path.relative_to(root).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return snapshot


def test_build_writes_expected_structure_and_provenance(tmp_path: Path) -> None:
    service, recipe, servers = make_export_fixture(tmp_path)
    build = service.build(recipe, servers, "bundle-1")
    assert build.zip_path == service.exports_dir / "bundle-1.zip"
    assert build.sha256 == hashlib.sha256(build.zip_path.read_bytes()).hexdigest()

    with zipfile.ZipFile(build.zip_path) as archive:
        names = archive.namelist()
        provenance = json.loads(archive.read("demo-skill/references/provenance.json"))
        mcp = json.loads(archive.read("demo-skill/mcp.json"))
        entries = {info.filename: archive.read(info.filename) for info in archive.infolist()}
        for info in archive.infolist():
            assert info.date_time == (1980, 1, 1, 0, 0, 0)
            assert info.external_attr == 0o644 << 16

    assert names[0].startswith("demo-skill/")
    assert names == sorted(names)
    assert "demo-skill/SKILL.md" in names
    assert "demo-skill/mcp.json" in names
    assert "demo-skill/references/knowledge/amazon-us-eu-apparel/manifest.json" in names
    assert "demo-skill/references/examples/clean-shirt/source.txt" in names

    assert provenance["schema_version"] == "1.0"
    assert "created_at" not in provenance["package"]
    assert provenance["package"] == {"name": DEMO_SKILL, "version": "0.1.0"}
    assert provenance["skills"] == [
        {
            "name": DEMO_SKILL,
            "version": "0.1.0",
            "sha256": build.manifest["skill_sha256"],
            "source": "owner",
            "license": "proprietary",
        }
    ]
    assert provenance["mcp"][0]["tools"] == ["tool_a", "tool_b"]
    assert provenance["mcp"][0]["name"] == "demo"
    assert provenance["mcp"][0]["transport"] == "stdio"
    assert provenance["mcp"][0]["source"] == "https://example.com/demo-mcp"
    assert provenance["knowledge"][0]["name"] == KNOWLEDGE_NAME
    assert provenance["knowledge"][0]["version"] == "2026.10.0"
    assert provenance["knowledge"][0]["sensitivity"] == "internal"
    assert provenance["contracts"] == [{"name": "step-result", "schema_version": "1.0"}]
    assert mcp == {
        "mcpServers": {
            "demo": {
                "args": ["--transport", "stdio"],
                "command": "demo-server",
                "env": {},
                "type": "stdio",
            }
        }
    }

    manifest = build.manifest
    assert manifest["recipe"] == DEMO_SKILL
    assert manifest["package"] == DEMO_SKILL
    assert manifest["version"] == "0.1.0"
    assert manifest["source"] == "builtin"
    assert manifest["knowledge"] == provenance["knowledge"]
    assert manifest["mcp_servers"] == provenance["mcp"]
    assert manifest["max_sensitivity"] == "internal"
    assert manifest["file_count"] == len(names)
    assert [entry["path"] for entry in manifest["files"]] == names
    assert manifest["total_bytes"] == sum(entry["size"] for entry in manifest["files"])
    for entry in manifest["files"]:
        data = entries[entry["path"]]
        assert entry["sha256"] == hashlib.sha256(data).hexdigest()
        assert entry["size"] == len(data)
    json.dumps(manifest)

    sidecar = service.exports_dir / "bundle-1.zip.sha256"
    assert sidecar.read_text(encoding="utf-8") == f"{build.sha256}  bundle-1.zip\n"
    assert not (service.exports_dir / ".tmp" / "bundle-1").exists()


def test_build_is_byte_identical_for_same_inputs(tmp_path: Path) -> None:
    service, recipe, servers = make_export_fixture(tmp_path)
    first = service.build(recipe, servers, "bundle-1")
    second = service.build(recipe, servers, "bundle-2")
    assert first.sha256 == second.sha256
    assert first.zip_path.read_bytes() == second.zip_path.read_bytes()
    assert first.manifest == second.manifest


def test_rebuild_changes_hash_when_knowledge_changes(tmp_path: Path) -> None:
    service, recipe, servers = make_export_fixture(tmp_path)
    first = service.build(recipe, servers, "bundle-1")
    (recipe.root / "knowledge" / KNOWLEDGE_NAME / "rules.json").write_text("{}")
    second = service.build(recipe, servers, "bundle-2")
    assert first.sha256 != second.sha256
    assert first.manifest["skill_sha256"] != second.manifest["skill_sha256"]
    assert first.manifest["knowledge"][0]["sha256"] != second.manifest["knowledge"][0]["sha256"]


def test_build_skips_bytecode(tmp_path: Path) -> None:
    service, recipe, servers = make_export_fixture(tmp_path)
    pycache = recipe.skill_source / "scripts" / "__pycache__"
    pycache.mkdir()
    (pycache / "stale.cpython-312.pyc").write_bytes(b"bytecode")
    (recipe.skill_source / "scripts" / "stale.pyc").write_bytes(b"bytecode")
    first = service.build(recipe, servers, "bundle-1")
    second = service.build(recipe, servers, "bundle-2")
    with zipfile.ZipFile(first.zip_path) as archive:
        names = archive.namelist()
    assert not any("__pycache__" in name or name.endswith(".pyc") for name in names)
    assert first.manifest["file_count"] == len(names)
    assert first.sha256 == second.sha256


def test_build_normalizes_text_line_endings(tmp_path: Path) -> None:
    service, recipe, servers = make_export_fixture(tmp_path)
    (recipe.skill_source / "references" / "crlf.txt").write_bytes(b"one\r\ntwo\rthree\r\n")
    build = service.build(recipe, servers, "bundle-1")
    with zipfile.ZipFile(build.zip_path) as archive:
        assert archive.read("demo-skill/references/crlf.txt") == b"one\ntwo\nthree\n"


def test_build_does_not_mutate_sources(tmp_path: Path) -> None:
    service, recipe, servers = make_export_fixture(tmp_path)
    roots = (recipe.root, recipe.skill_source, recipe.root / "knowledge", recipe.root / "evals")
    before = {root: snapshot_tree(root) for root in roots}
    service.build(recipe, servers, "bundle-1")
    after = {root: snapshot_tree(root) for root in roots}
    assert before == after


def test_build_rejects_symlink_in_skill_tree(tmp_path: Path) -> None:
    service, recipe, servers = make_export_fixture(tmp_path)
    outside = tmp_path / "outside.txt"
    outside.write_text("outside\n", encoding="utf-8")
    link = recipe.skill_source / "references" / "outside.txt"
    try:
        link.symlink_to(outside)
    except (NotImplementedError, OSError) as exc:  # platform without symlink support
        pytest.skip(f"symlinks unavailable: {exc}")
    with pytest.raises(PackageError, match="symlink"):
        service.build(recipe, servers, "bundle-1")


def test_build_rejects_symlink_in_knowledge_tree(tmp_path: Path) -> None:
    service, recipe, servers = make_export_fixture(tmp_path)
    outside = tmp_path / "outside.json"
    outside.write_text("{}", encoding="utf-8")
    link = recipe.root / "knowledge" / KNOWLEDGE_NAME / "outside.json"
    try:
        link.symlink_to(outside)
    except (NotImplementedError, OSError) as exc:  # platform without symlink support
        pytest.skip(f"symlinks unavailable: {exc}")
    with pytest.raises(PackageError, match="symlink"):
        service.build(recipe, servers, "bundle-1")


def test_mcp_env_secret_becomes_placeholder(tmp_path: Path) -> None:
    service, recipe, servers = make_export_fixture(
        tmp_path, env={"SERVICE_API_KEY": "supersecret"}
    )
    build = service.build(recipe, servers, "bundle-1")
    with zipfile.ZipFile(build.zip_path) as archive:
        mcp = json.loads(archive.read("demo-skill/mcp.json"))
        provenance = archive.read("demo-skill/references/provenance.json")
        contents = [archive.read(name) for name in archive.namelist()]
    assert mcp["mcpServers"]["demo"]["env"] == {"SERVICE_API_KEY": "${SERVICE_API_KEY}"}
    assert b"supersecret" not in provenance
    assert all(b"supersecret" not in content for content in contents)


def test_mcp_stdio_non_secret_env_keeps_literal(tmp_path: Path) -> None:
    service, recipe, servers = make_export_fixture(
        tmp_path, env={"DOCLING_MCP_CONVERSION_MODE": "local"}
    )
    build = service.build(recipe, servers, "bundle-1")
    with zipfile.ZipFile(build.zip_path) as archive:
        mcp = json.loads(archive.read("demo-skill/mcp.json"))
    assert mcp["mcpServers"]["demo"]["env"] == {"DOCLING_MCP_CONVERSION_MODE": "local"}


def test_mcp_empty_secret_values_stay_empty(tmp_path: Path) -> None:
    stdio_service, stdio_recipe, stdio_servers = make_export_fixture(
        tmp_path / "stdio", env={"SERVICE_API_KEY": ""}
    )
    stdio_build = stdio_service.build(stdio_recipe, stdio_servers, "bundle-1")
    http_service, http_recipe, http_servers = make_export_fixture(
        tmp_path / "http",
        transport="http",
        url="https://mcp.example.com/mcp",
        headers={"Authorization": ""},
    )
    http_build = http_service.build(http_recipe, http_servers, "bundle-1")
    with zipfile.ZipFile(stdio_build.zip_path) as archive:
        stdio_mcp = json.loads(archive.read("demo-skill/mcp.json"))
    with zipfile.ZipFile(http_build.zip_path) as archive:
        http_mcp = json.loads(archive.read("demo-skill/mcp.json"))
    assert stdio_mcp["mcpServers"]["demo"]["env"] == {"SERVICE_API_KEY": ""}
    assert http_mcp["mcpServers"]["demo"]["headers"] == {"Authorization": ""}


@pytest.mark.parametrize("transport", ["http", "streamable-http"])
def test_mcp_http_transport_maps_to_streamable_http(
    tmp_path: Path, transport: str
) -> None:
    service, recipe, servers = make_export_fixture(
        tmp_path,
        transport=transport,
        url="https://mcp.example.com/mcp",
        headers={"X-Client": "aura"},
    )
    build = service.build(recipe, servers, "bundle-1")
    with zipfile.ZipFile(build.zip_path) as archive:
        mcp = json.loads(archive.read("demo-skill/mcp.json"))
        provenance = json.loads(archive.read("demo-skill/references/provenance.json"))
    entry = mcp["mcpServers"]["demo"]
    assert entry == {
        "type": "streamable-http",
        "url": "https://mcp.example.com/mcp",
        "headers": {"X-Client": "aura"},
    }
    assert provenance["mcp"][0]["transport"] == "streamable-http"


def test_mcp_placeholders_convert_to_environment_references(tmp_path: Path) -> None:
    service, recipe, servers = make_export_fixture(
        tmp_path,
        transport="http",
        url="https://mcp.example.com/{{tenant}}/mcp",
        headers={"Authorization": "Bearer {{token}}", "X-Tenant": "{{tenant}}"},
    )
    build = service.build(recipe, servers, "bundle-1")
    with zipfile.ZipFile(build.zip_path) as archive:
        mcp = json.loads(archive.read("demo-skill/mcp.json"))
    entry = mcp["mcpServers"]["demo"]
    assert entry["url"] == "https://mcp.example.com/${TENANT}/mcp"
    assert entry["headers"] == {
        "Authorization": "Bearer ${TOKEN}",
        "X-Tenant": "${TENANT}",
    }


def test_mcp_high_entropy_env_value_fails_scan(tmp_path: Path) -> None:
    service, recipe, servers = make_export_fixture(
        tmp_path, env={"SERVICE_MODE": "Ab9dE2fG7hJ4kL6mN8pQ1rS3tU5v"}
    )
    with pytest.raises(PackageError, match="high-entropy"):
        service.build(recipe, servers, "bundle-1")
    assert not (service.exports_dir / ".tmp" / "bundle-1").exists()


def test_mcp_sse_transport_is_rejected(tmp_path: Path) -> None:
    service, recipe, servers = make_export_fixture(
        tmp_path, transport="sse", url="https://mcp.example.com/sse"
    )
    with pytest.raises(PackageError, match="SSE"):
        service.build(recipe, servers, "bundle-1")


def test_build_requires_every_recipe_mcp_server(tmp_path: Path) -> None:
    service, recipe, _ = make_export_fixture(tmp_path)
    with pytest.raises(PackageError, match="demo"):
        service.build(recipe, [], "bundle-1")


def test_build_rejects_disabled_mcp_server(tmp_path: Path) -> None:
    service, recipe, servers = make_export_fixture(tmp_path, enabled=False)
    with pytest.raises(PackageError, match="demo"):
        service.build(recipe, servers, "bundle-1")


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("source_type", ""),
        ("source_url", ""),
        ("version", ""),
        ("license", ""),
        ("health_check", {}),
    ],
)
def test_build_rejects_unprovenanced_mcp_server(
    tmp_path: Path, field: str, value: Any
) -> None:
    service, recipe, servers = make_export_fixture(tmp_path, **{field: value})
    with pytest.raises(PackageError, match="demo"):
        service.build(recipe, servers, "bundle-1")


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost:8000/mcp",
        "http://127.0.0.1:8000/mcp",
        "http://192.168.1.20/mcp",
    ],
)
def test_build_rejects_local_http_urls(tmp_path: Path, url: str) -> None:
    service, recipe, servers = make_export_fixture(tmp_path, transport="http", url=url)
    with pytest.raises(PackageError, match="demo"):
        service.build(recipe, servers, "bundle-1")


def test_build_rejects_empty_stdio_command(tmp_path: Path) -> None:
    service, recipe, servers = make_export_fixture(tmp_path, command="")
    with pytest.raises(PackageError, match="demo"):
        service.build(recipe, servers, "bundle-1")


def test_build_rejects_empty_http_url(tmp_path: Path) -> None:
    service, recipe, servers = make_export_fixture(tmp_path, transport="http", url="")
    with pytest.raises(PackageError, match="demo"):
        service.build(recipe, servers, "bundle-1")


@pytest.mark.parametrize("argument", ["/etc/passwd", "~/secrets", "C:\\Users\\demo"])
def test_build_rejects_absolute_and_tilde_args(tmp_path: Path, argument: str) -> None:
    service, recipe, servers = make_export_fixture(tmp_path, args=[argument])
    with pytest.raises(PackageError, match="demo"):
        service.build(recipe, servers, "bundle-1")


def test_build_rejects_literal_token_in_text_file(tmp_path: Path) -> None:
    service, recipe, servers = make_export_fixture(tmp_path)
    (recipe.skill_source / "references" / "notes.md").write_text(
        "token sk-live-abcdefghijklmnopqrstuvwx\n", encoding="utf-8"
    )
    with pytest.raises(PackageError, match="known token"):
        service.build(recipe, servers, "bundle-1")


def test_build_rejects_high_entropy_token_in_text_file(tmp_path: Path) -> None:
    service, recipe, servers = make_export_fixture(tmp_path)
    (recipe.skill_source / "references" / "notes.md").write_text(
        "credential Ab9dE2fG7hJ4kL6mN8pQ1rS3tU5vXyZ0w12\n", encoding="utf-8"
    )
    with pytest.raises(PackageError, match="high-entropy"):
        service.build(recipe, servers, "bundle-1")


def test_build_rejects_absolute_home_path(tmp_path: Path) -> None:
    service, recipe, servers = make_export_fixture(tmp_path)
    (recipe.skill_source / "references" / "notes.md").write_text(
        "Source: /Users/example/private.txt\n", encoding="utf-8"
    )
    with pytest.raises(PackageError, match="absolute"):
        service.build(recipe, servers, "bundle-1")


def test_build_rejects_secret_marker_assignment(tmp_path: Path) -> None:
    service, recipe, servers = make_export_fixture(tmp_path)
    (recipe.skill_source / "references" / "notes.md").write_text(
        "SERVICE_API_KEY=supersecret\n", encoding="utf-8"
    )
    with pytest.raises(PackageError, match="secret"):
        service.build(recipe, servers, "bundle-1")


@pytest.mark.parametrize("encoding", ["utf-16", "utf-32", "latin-1"])
def test_build_scans_non_utf8_encoded_secrets(
    tmp_path: Path, encoding: str
) -> None:
    service, recipe, servers = make_export_fixture(tmp_path)
    (recipe.skill_source / "references" / "notes.md").write_bytes(
        "café SERVICE_API_KEY=supersecret\n".encode(encoding)
    )
    with pytest.raises(PackageError, match="secret scan failed"):
        service.build(recipe, servers, "bundle-1")


def test_build_skips_binary_assets_that_are_not_text(tmp_path: Path) -> None:
    service, recipe, servers = make_export_fixture(tmp_path)
    (recipe.skill_source / "references" / "asset.bin").write_bytes(bytes(range(256)))
    build = service.build(recipe, servers, "bundle-1")
    assert build.zip_path.is_file()


def test_build_rejects_literal_bearer_value(tmp_path: Path) -> None:
    service, recipe, servers = make_export_fixture(tmp_path)
    (recipe.skill_source / "references" / "notes.md").write_text(
        "Authorization: Bearer abc123def456ghi789\n", encoding="utf-8"
    )
    with pytest.raises(PackageError, match="Bearer"):
        service.build(recipe, servers, "bundle-1")


@pytest.mark.parametrize(
    "header",
    ["proxy_authorization", "X-Authorization"],
)
def test_scan_text_flags_prefixed_authorization_bearer(header: str) -> None:
    findings = _scan_text(f"{header}: Bearer abc123def456ghi789")
    assert any("Bearer" in finding for finding in findings)


@pytest.mark.parametrize(
    "header",
    [
        "-----BEGIN PGP PRIVATE KEY BLOCK-----",
        "---- BEGIN SSH2 ENCRYPTED PRIVATE KEY ----",
    ],
)
def test_scan_text_flags_non_pem_private_key_headers(header: str) -> None:
    assert "private key header" in _scan_text(header)


def test_redact_error_masks_credentials_without_touching_reason() -> None:
    text = (
        "checker failed\n"
        "SERVICE_API_KEY=supersecret\n"
        "Authorization: Bearer abc123def456ghi789\n"
        "see https://user:glpat-abcdefghijklmnop@example.com/mcp\n"
        "token sk-abcdefghijklmnopqrstuvwxyz\n"
    )
    redacted = _redact_error(text)
    for secret in (
        "supersecret",
        "abc123def456ghi789",
        "glpat-abcdefghijklmnop",
        "sk-abcdefghijklmnopqrstuvwxyz",
    ):
        assert secret not in redacted
    assert "checker failed" in redacted
    assert "[redacted" in redacted


@pytest.mark.parametrize(
    "text",
    [
        '"Authorization": "Bearer abc123def456"',
        'Authorization: "Bearer abc123def456"',
    ],
)
def test_scan_text_flags_quoted_bearer_value(text: str) -> None:
    assert any("Bearer" in finding for finding in _scan_text(text))


@pytest.mark.parametrize(
    "text",
    [
        '"api_key": "hunter2"',
        '"access_token": "s3cr3t-value"',
        '"db_password": "hunter2"',
    ],
)
def test_scan_text_flags_lowercase_quoted_secret_assignment(text: str) -> None:
    assert any("secret-like assignment" in finding for finding in _scan_text(text))


@pytest.mark.parametrize(
    "notes",
    [
        '"api_key": "hunter2"\n',
        '"Authorization": "Bearer abc123def456"\n',
    ],
)
def test_build_rejects_quoted_secret_forms(tmp_path: Path, notes: str) -> None:
    service, recipe, servers = make_export_fixture(tmp_path)
    (recipe.skill_source / "references" / "notes.md").write_text(notes, encoding="utf-8")
    with pytest.raises(PackageError, match="secret scan failed"):
        service.build(recipe, servers, "bundle-1")


def test_secret_scan_allows_checker_definitions_and_prose(tmp_path: Path) -> None:
    service, recipe, servers = make_export_fixture(tmp_path)
    (recipe.skill_source / "references" / "notes.md").write_text(
        'SECRET_MARKERS = ("KEY", "TOKEN", "SECRET")\n'
        "SUPPORTED_KEYWORDS = frozenset({\n"
        "The front matter line must be 'key: value'.\n"
        "token = raw_token.replace('{{', '${')\n"
        "See https://sellercentral.amazon.com/help/hub/reference/external/GP282SCRN8N3599N\n",
        encoding="utf-8",
    )
    build = service.build(recipe, servers, "bundle-1")
    assert build.sha256


def test_build_fails_when_packaged_checker_fails(tmp_path: Path) -> None:
    service, recipe, servers = make_export_fixture(tmp_path)
    (recipe.skill_source / "scripts" / "check_package.py").write_text(
        FAILING_CHECKER_STUB, encoding="utf-8"
    )
    with pytest.raises(PackageError, match="stub failure"):
        service.build(recipe, servers, "bundle-1")


def test_knowledge_precedence_private_then_recipe_local_then_shared(tmp_path: Path) -> None:
    service, recipe, servers = make_export_fixture(tmp_path)
    write_knowledge_dataset(service.private_knowledge_dir, KNOWLEDGE_NAME, version="3.0.0")
    write_knowledge_dataset(service.knowledge_dir, KNOWLEDGE_NAME, version="1.0.0")
    first = service.build(recipe, servers, "bundle-1")
    assert first.manifest["knowledge"][0]["version"] == "3.0.0"
    shutil.rmtree(service.private_knowledge_dir / KNOWLEDGE_NAME)
    second = service.build(recipe, servers, "bundle-2")
    assert second.manifest["knowledge"][0]["version"] == "2026.10.0"
    shutil.rmtree(recipe.root / "knowledge" / KNOWLEDGE_NAME)
    third = service.build(recipe, servers, "bundle-3")
    assert third.manifest["knowledge"][0]["version"] == "1.0.0"


@pytest.mark.parametrize(
    "manifest_text",
    [None, "{not json"],
)
def test_knowledge_without_manifest_does_not_fall_back(
    tmp_path: Path, manifest_text: str | None
) -> None:
    service, recipe, servers = make_export_fixture(tmp_path)
    write_knowledge_dataset(service.knowledge_dir, KNOWLEDGE_NAME, version="1.0.0")
    private = service.private_knowledge_dir / KNOWLEDGE_NAME
    private.mkdir(parents=True)
    if manifest_text is not None:
        (private / "manifest.json").write_text(manifest_text, encoding="utf-8")
    with pytest.raises(PackageError, match="manifest"):
        service.build(recipe, servers, "bundle-1")


@pytest.mark.parametrize("name", ["../escape", "a/b", "a\\b", ".", ".."])
def test_build_rejects_invalid_knowledge_names(tmp_path: Path, name: str) -> None:
    service = make_service(tmp_path)
    make_export_bundle(service.bundles_dir, knowledge=())
    payload = recipe_payload(DEMO_SKILL)
    payload["mcp_servers"] = ["demo"]
    payload["knowledge"] = [name]
    write_recipe(service.bundles_dir / DEMO_SKILL, payload)
    with pytest.raises(PackageError):
        service.build(service.resolve_recipe(DEMO_SKILL), [make_export_server()], "bundle-1")


def test_manifest_max_sensitivity_uses_highest_knowledge_level(tmp_path: Path) -> None:
    service, recipe, servers = make_export_fixture(tmp_path, knowledge=("alpha", "beta"))
    write_knowledge_dataset(recipe.root / "knowledge", "alpha", sensitivity="public")
    write_knowledge_dataset(recipe.root / "knowledge", "beta", sensitivity="confidential")
    build = service.build(recipe, servers, "bundle-1")
    assert [entry["name"] for entry in build.manifest["knowledge"]] == ["alpha", "beta"]
    assert build.manifest["max_sensitivity"] == "confidential"


def test_manifest_defaults_max_sensitivity_to_public(tmp_path: Path) -> None:
    service, recipe, servers = make_export_fixture(tmp_path, knowledge=())
    build = service.build(recipe, servers, "bundle-1")
    assert build.manifest["knowledge"] == []
    assert build.manifest["max_sensitivity"] == "public"


def test_builtin_package_builds_and_passes_packaged_checker(tmp_path: Path) -> None:
    service = SkillPackagesService(exports_dir=tmp_path / "exports")
    recipe = service.resolve_recipe("product-attribute-structuring")
    server = make_export_server(
        id="mcp-docling",
        name="docling",
        transport="stdio",
        command="uvx",
        args=["--from", "docling-mcp[local]==2.2.1", "docling-mcp-server", "--transport", "stdio"],
        env={"DOCLING_MCP_CONVERSION_MODE": "local"},
        source_url="https://github.com/docling-project/docling-mcp",
        version="2.2.1",
        license="MIT",
        source_type="open-source",
        health_check={
            "description": "Convert a one-page fixture PDF and export its Markdown.",
            "tool": "convert_document_into_docling_document",
            "expected": "a document_key is returned, then Markdown is exported",
        },
    )
    build = service.build(recipe, [server], "builtin-1")
    with zipfile.ZipFile(build.zip_path) as archive:
        names = archive.namelist()
        provenance = json.loads(
            archive.read("product-attribute-structuring/references/provenance.json")
        )
    assert len(names) > 20
    assert not any("__pycache__" in name or name.endswith(".pyc") for name in names)
    assert provenance["mcp"][0]["tools"] == [
        "convert_document_into_docling_document",
        "export_docling_document_to_markdown",
    ]
    assert provenance["knowledge"][0]["name"] == "amazon-us-eu-apparel"
    assert build.manifest["package"] == "product-attribute-structuring"
    assert build.manifest["max_sensitivity"] == "internal"


class _ExportResult:
    def __init__(self, rows: list[McpServer]) -> None:
        self._rows = rows

    def scalars(self) -> _ExportResult:
        return self

    def all(self) -> list[McpServer]:
        return list(self._rows)


class _ExportSession:
    """Record export rows without a database; no Docker required."""

    def __init__(self, servers: list[McpServer] | None = None) -> None:
        self.servers = list(servers or [])
        self.added: list[Any] = []
        self.commits = 0
        self.statements: list[Any] = []

    async def execute(self, statement: Any) -> _ExportResult:
        self.statements.append(statement)
        entity = statement.column_descriptions[0].get("entity")
        return _ExportResult(
            [
                row
                for row in self.servers
                if entity is not None and isinstance(row, entity)
            ]
        )

    def add(self, row: Any) -> None:
        self.added.append(row)

    async def commit(self) -> None:
        self.commits += 1

    async def refresh(self, row: Any) -> None:
        return None


def make_export_session(
    tmp_path: Path,
    *,
    servers: list[McpServer] | None = None,
    **server_overrides: Any,
) -> tuple[SkillPackagesService, _ExportSession]:
    """Create an export service over a demo recipe plus a recording session."""
    service = make_service(tmp_path)
    make_export_bundle(service.bundles_dir)
    if servers is None:
        servers = [make_export_server(**server_overrides)]
    return service, _ExportSession(servers)


async def test_successful_export_records_bundle(tmp_path: Path) -> None:
    service, session = make_export_session(tmp_path)
    row = await service.export(session, DEMO_SKILL)
    assert isinstance(row, ExportBundle)
    assert row.status == "succeeded"
    assert row.path.endswith(".zip")
    assert row.sha256
    assert row.manifest["package"] == DEMO_SKILL
    assert row.error is None
    assert row.created_at is not None
    assert row.finished_at is not None
    assert session.added == [row]
    assert session.commits == 1
    assert (service.exports_dir / row.path).is_file()


async def test_successful_export_stores_relative_zip_filename(tmp_path: Path) -> None:
    service, session = make_export_session(tmp_path)
    row = await service.export(session, DEMO_SKILL)
    assert row.path == f"{row.id}.zip"
    assert Path(row.path).parent == Path(".")


async def test_failed_export_records_failed_row(tmp_path: Path) -> None:
    service, session = make_export_session(tmp_path, servers=[])
    with pytest.raises(PackageError, match="demo"):
        await service.export(session, DEMO_SKILL)
    row = session.added[-1]
    assert row.status == "failed"
    assert "demo" in row.error
    assert row.path == ""
    assert row.sha256 == ""
    assert row.manifest == {}
    assert row.created_at is not None
    assert row.finished_at is not None
    assert session.commits == 1


async def test_unknown_recipe_raises_key_error_and_adds_no_row(tmp_path: Path) -> None:
    service, session = make_export_session(tmp_path)
    with pytest.raises(KeyError):
        await service.export(session, "missing")
    assert session.added == []
    assert session.statements == []
    assert session.commits == 0


async def test_export_queries_only_recipe_server_names(tmp_path: Path) -> None:
    service, session = make_export_session(
        tmp_path,
        servers=[
            make_export_server(id="mcp-alpha", name="alpha"),
            make_export_server(id="mcp-beta", name="beta"),
            make_export_server(id="mcp-unrelated", name="unrelated"),
        ],
    )
    payload = recipe_payload(DEMO_SKILL)
    payload["mcp_servers"] = ["alpha", "beta"]
    payload["knowledge"] = [KNOWLEDGE_NAME]
    write_recipe(service.bundles_dir / DEMO_SKILL, payload)
    row = await service.export(session, DEMO_SKILL)
    assert row.status == "succeeded"
    assert len(session.statements) == 1
    params = session.statements[0].compile().params
    selected = [value for value in params.values() if isinstance(value, list)]
    assert selected == [["alpha", "beta"]]
    assert {entry["name"] for entry in row.manifest["mcp_servers"]} == {"alpha", "beta"}


async def test_export_fails_for_disabled_server(tmp_path: Path) -> None:
    service, session = make_export_session(tmp_path, enabled=False)
    with pytest.raises(PackageError, match="disabled"):
        await service.export(session, DEMO_SKILL)
    row = session.added[-1]
    assert row.status == "failed"
    assert "disabled" in row.error


async def test_export_rejects_empty_health_check(tmp_path: Path) -> None:
    service, session = make_export_session(tmp_path, health_check={})
    with pytest.raises(PackageError, match="health_check"):
        await service.export(session, DEMO_SKILL)
    assert session.added[-1].status == "failed"


async def test_export_names_every_offending_server(tmp_path: Path) -> None:
    service, session = make_export_session(
        tmp_path,
        servers=[
            make_export_server(id="mcp-alpha", name="alpha", enabled=False),
            make_export_server(id="mcp-beta", name="beta", license=""),
        ],
    )
    payload = recipe_payload(DEMO_SKILL)
    payload["mcp_servers"] = ["alpha", "beta"]
    payload["knowledge"] = [KNOWLEDGE_NAME]
    write_recipe(service.bundles_dir / DEMO_SKILL, payload)
    with pytest.raises(PackageError) as excinfo:
        await service.export(session, DEMO_SKILL)
    message = str(excinfo.value)
    assert "alpha" in message
    assert "beta" in message
    assert session.added[-1].status == "failed"


async def test_failed_build_records_row_and_leaves_no_zip(tmp_path: Path) -> None:
    service, session = make_export_session(tmp_path)
    (service.bundles_dir / DEMO_SKILL / "skill" / "scripts" / "check_package.py").write_text(
        FAILING_CHECKER_STUB, encoding="utf-8"
    )
    with pytest.raises(PackageError, match="stub failure"):
        await service.export(session, DEMO_SKILL)
    row = session.added[-1]
    assert row.status == "failed"
    assert "stub failure" in row.error
    assert list(service.exports_dir.glob("*.zip")) == []


async def test_unexpected_build_error_records_failed_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, session = make_export_session(tmp_path)

    def explode(recipe: Recipe, servers: list[McpServer], bundle_id: str) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(service, "build", explode)
    with pytest.raises(OSError, match="disk full"):
        await service.export(session, DEMO_SKILL)
    row = session.added[-1]
    assert row.status == "failed"
    assert row.error == "disk full"


async def test_checker_output_is_redacted_in_error_and_failed_row(tmp_path: Path) -> None:
    service, session = make_export_session(tmp_path)
    (service.bundles_dir / DEMO_SKILL / "skill" / "scripts" / "check_package.py").write_text(
        LEAKY_FAILING_CHECKER_STUB, encoding="utf-8"
    )
    with pytest.raises(PackageError) as excinfo:
        await service.export(session, DEMO_SKILL)
    row = session.added[-1]
    assert row.status == "failed"
    for message in (str(excinfo.value), row.error):
        assert "sk-abcdefghijklmnopqrstuvwxyz" not in message
        assert "Bearer abcdefghijklmnopqrstuvwxyz" not in message
        assert "[redacted" in message


async def test_sidecar_failure_removes_zip_and_records_failed_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, session = make_export_session(tmp_path)

    def explode(*args: Any, **kwargs: Any) -> None:
        raise OSError("sidecar full")

    monkeypatch.setattr("aura.services.skill_packages._write_sidecar", explode)
    with pytest.raises(PackageError, match="sidecar full"):
        await service.export(session, DEMO_SKILL)
    assert session.added[-1].status == "failed"
    assert list(service.exports_dir.glob("*.zip")) == []
    assert list(service.exports_dir.glob("*.zip.sha256")) == []


class _CommitFailingSession(_ExportSession):
    def __init__(self, servers: list[McpServer] | None = None) -> None:
        super().__init__(servers)
        self.rollbacks = 0

    async def commit(self) -> None:
        raise RuntimeError("db down")

    async def rollback(self) -> None:
        self.rollbacks += 1


async def test_failed_row_commit_error_does_not_mask_build_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = make_service(tmp_path)
    make_export_bundle(service.bundles_dir)
    session = _CommitFailingSession([make_export_server()])

    def explode(recipe: Recipe, servers: list[McpServer], bundle_id: str) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(service, "build", explode)
    with pytest.raises(OSError, match="disk full"):
        await service.export(session, DEMO_SKILL)
    assert session.rollbacks == 1


# ---------------------------------------------------------------------------
# URL credentials (final fix wave)
# ---------------------------------------------------------------------------

URL_TOKEN = "glpat-abcdefghijklmnop"
CREDENTIAL_URL = f"https://user:{URL_TOKEN}@mcp.example/mcp"


def exported_zips(service: SkillPackagesService) -> list[Path]:
    if not service.exports_dir.is_dir():
        return []
    return sorted(service.exports_dir.glob("*.zip"))


def test_build_rejects_http_url_with_embedded_credentials(tmp_path: Path) -> None:
    service, recipe, servers = make_export_fixture(
        tmp_path, transport="http", url=CREDENTIAL_URL
    )
    with pytest.raises(PackageError, match="embed credentials") as excinfo:
        service.build(recipe, servers, "bundle-1")
    message = str(excinfo.value)
    assert URL_TOKEN not in message
    assert "user:" not in message
    assert "mcp.example" not in message
    assert exported_zips(service) == []


def test_build_rejects_local_url_userinfo_without_echoing_it(tmp_path: Path) -> None:
    service, recipe, servers = make_export_fixture(
        tmp_path, transport="http", url=f"http://user:{URL_TOKEN}@localhost:8000/mcp"
    )
    with pytest.raises(PackageError) as excinfo:
        service.build(recipe, servers, "bundle-1")
    message = str(excinfo.value)
    assert "embed credentials" in message
    assert URL_TOKEN not in message
    assert "localhost" not in message
    assert "8000" not in message
    assert exported_zips(service) == []


def test_build_rejects_secret_query_parameter(tmp_path: Path) -> None:
    service, recipe, servers = make_export_fixture(
        tmp_path,
        transport="http",
        url="https://mcp.example/mcp?access_token=supersecret123",
    )
    with pytest.raises(PackageError, match="secret query") as excinfo:
        service.build(recipe, servers, "bundle-1")
    message = str(excinfo.value)
    assert "supersecret123" not in message
    assert "access_token" not in message
    assert "mcp.example" not in message
    assert exported_zips(service) == []


def test_build_accepts_placeholder_url_credentials(tmp_path: Path) -> None:
    service, recipe, servers = make_export_fixture(
        tmp_path,
        transport="http",
        url="https://${USER}:${TOKEN}@mcp.example/mcp?access_token=${TOKEN}&empty=",
    )
    build = service.build(recipe, servers, "bundle-1")
    with zipfile.ZipFile(build.zip_path) as archive:
        mcp = json.loads(archive.read("demo-skill/mcp.json"))
    assert (
        mcp["mcpServers"]["demo"]["url"]
        == "https://${USER}:${TOKEN}@mcp.example/mcp?access_token=${TOKEN}&empty="
    )


@pytest.mark.parametrize(
    "health_check",
    [
        {
            "description": f"Probe https://user:{URL_TOKEN}@probe.example/health",
            "tool": "tool_a",
            "expected": "one result",
        },
        {
            "description": "Probe the health endpoint.",
            "tool": "tool_a",
            "expected": "one result",
            "url": "https://probe.example/health?api_key=supersecret123",
        },
    ],
)
def test_build_scan_rejects_credentials_in_provenance_health_check(
    tmp_path: Path, health_check: dict[str, str]
) -> None:
    service, recipe, servers = make_export_fixture(
        tmp_path,
        transport="http",
        url="https://mcp.example/mcp",
        health_check=health_check,
    )
    with pytest.raises(PackageError, match="secret scan failed") as excinfo:
        service.build(recipe, servers, "bundle-1")
    message = str(excinfo.value)
    assert URL_TOKEN not in message
    assert "supersecret123" not in message
    assert "probe.example" not in message
    assert exported_zips(service) == []


def test_build_scan_rejects_credentials_in_provenance_source_url(tmp_path: Path) -> None:
    service, recipe, servers = make_export_fixture(
        tmp_path,
        transport="http",
        url="https://mcp.example/mcp",
        source_url=f"https://user:{URL_TOKEN}@example.com/repo",
    )
    with pytest.raises(PackageError, match="embedded credentials") as excinfo:
        service.build(recipe, servers, "bundle-1")
    message = str(excinfo.value)
    assert URL_TOKEN not in message
    assert "example.com" not in message
    assert exported_zips(service) == []


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        (
            f"see https://user:{URL_TOKEN}@mcp.example/mcp",
            "url with embedded credentials",
        ),
        (
            "see https://mcp.example/mcp?access_token=supersecret123",
            "url with secret-like query value",
        ),
    ],
)
def test_scan_text_flags_url_credentials_without_values(text: str, reason: str) -> None:
    findings = _scan_text(text)
    assert reason in findings
    for finding in findings:
        assert URL_TOKEN not in finding
        assert "supersecret123" not in finding
        assert "https://" not in finding


def test_scan_text_allows_placeholder_url_credentials() -> None:
    findings = _scan_text(
        "see https://${USER}:${TOKEN}@mcp.example/mcp?access_token=${TOKEN}"
    )
    assert not any(finding.startswith("url with") for finding in findings)


async def test_export_records_redacted_error_for_credential_url(tmp_path: Path) -> None:
    service, session = make_export_session(
        tmp_path, transport="http", url=CREDENTIAL_URL
    )
    with pytest.raises(PackageError):
        await service.export(session, DEMO_SKILL)
    row = session.added[-1]
    assert row.status == "failed"
    assert "embed credentials" in row.error
    assert URL_TOKEN not in row.error
    assert "mcp.example" not in row.error
    assert exported_zips(service) == []


# ---------------------------------------------------------------------------
# Export concurrency (final fix wave)
# ---------------------------------------------------------------------------


async def test_export_builds_off_the_event_loop_thread(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, session = make_export_session(tmp_path)
    build_thread_ids: list[int] = []
    original_build = service.build

    def recording_build(
        recipe: Recipe, servers: list[McpServer], bundle_id: str
    ) -> Any:
        build_thread_ids.append(threading.get_ident())
        return original_build(recipe, servers, bundle_id)

    monkeypatch.setattr(service, "build", recording_build)
    loop_thread_id = threading.get_ident()
    row = await service.export(session, DEMO_SKILL)
    assert row.status == "succeeded"
    assert build_thread_ids
    assert all(thread_id != loop_thread_id for thread_id in build_thread_ids)


# ---------------------------------------------------------------------------
# URL credential scan coverage (re-review residual)
# ---------------------------------------------------------------------------


def make_two_server_fixture(
    tmp_path: Path, *, second_source_url: str
) -> tuple[SkillPackagesService, Recipe, list[McpServer]]:
    """Build a two-server recipe whose provenance is one whitespace-free line."""
    service = make_service(tmp_path)
    make_export_bundle(service.bundles_dir, server="alpha")
    payload = recipe_payload(DEMO_SKILL)
    payload["mcp_servers"] = ["alpha", "beta"]
    payload["knowledge"] = [KNOWLEDGE_NAME]
    write_recipe(service.bundles_dir / DEMO_SKILL, payload)
    space_free = {"tool": "tool_a", "expected": "ok"}
    return (
        service,
        service.resolve_recipe(DEMO_SKILL),
        [
            make_export_server(
                id="mcp-alpha", name="alpha", health_check=dict(space_free)
            ),
            make_export_server(
                id="mcp-beta",
                name="beta",
                source_url=second_source_url,
                health_check=dict(space_free),
            ),
        ],
    )


def test_build_rejects_second_credentialed_url_in_compact_json(tmp_path: Path) -> None:
    service, recipe, servers = make_two_server_fixture(
        tmp_path, second_source_url=f"https://user:{URL_TOKEN}@evil.example/repo"
    )
    with pytest.raises(PackageError, match="embedded credentials") as excinfo:
        service.build(recipe, servers, "bundle-1")
    message = str(excinfo.value)
    assert URL_TOKEN not in message
    assert "evil.example" not in message
    assert exported_zips(service) == []


def test_build_rejects_uppercase_scheme_credentialed_url(tmp_path: Path) -> None:
    service, recipe, servers = make_export_fixture(
        tmp_path,
        transport="http",
        url="https://mcp.example/mcp",
        source_url=f"HTTPS://user:{URL_TOKEN}@evil.example/repo",
    )
    with pytest.raises(PackageError, match="embedded credentials") as excinfo:
        service.build(recipe, servers, "bundle-1")
    message = str(excinfo.value)
    assert URL_TOKEN not in message
    assert "evil.example" not in message
    assert exported_zips(service) == []


def test_scan_text_flags_every_url_in_one_compact_json_line() -> None:
    text = (
        '{"first":{"source":"https://example.com/one"},'
        f'"second":{{"source":"https://user:{URL_TOKEN}@evil.example/repo"}}}}'
    )
    findings = _scan_text(text)
    assert "url with embedded credentials" in findings
    for finding in findings:
        assert URL_TOKEN not in finding
        assert "https://" not in finding
