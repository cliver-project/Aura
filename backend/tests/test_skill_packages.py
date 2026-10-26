"""Tests for export recipe resolution and listing.

Recipes live in ``bundles/<name>`` (built-in) and ``var/bundles/<name>``
(owner-private). Every test that reads or writes recipe content uses a tmp
fixture so the committed built-in recipe, skill, knowledge, and evals are never
touched.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from aura.config import get_settings
from aura.services.skill_packages import RecipeError, SkillPackagesService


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
