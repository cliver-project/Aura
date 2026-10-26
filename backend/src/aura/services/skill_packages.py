"""Export recipe resolution and package assembly.

A recipe declares what a harness export contains. Built-in recipes live under
``bundles/<name>``; owner-private recipes live under ``var/bundles/<name>``.
A directory counts as a recipe only when it contains ``recipe.json``; an
existing private recipe overrides a built-in recipe with the same directory name
even if the private copy is malformed. Assembly, export orchestration, and
recording arrive in later tasks; this module currently owns resolution and
listing.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, ValidationError, field_validator

from aura.config import get_settings

NAME_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$")
SEMVER_RE = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-(?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*)"
    r"(?:\.(?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*))*)?"
    r"(?:\+[0-9a-zA-Z-]+(?:\.[0-9a-zA-Z-]+)*)?$"
)
FRONTMATTER = re.compile(r"^---[ \t]*\n(.*?)\n---[ \t]*(?:\n|\Z)", re.DOTALL)
SKILL_FRONTMATTER_KEYS = frozenset({"name", "description"})
SKILL_METADATA_KEYS = ("version", "license", "source")
SOURCE_BUILTIN = "builtin"
SOURCE_PRIVATE = "private"


class RecipeError(ValueError):
    """A recipe is malformed or does not match its directory."""


class PackageError(ValueError):
    """A skill package cannot be assembled or exported."""


@dataclass(frozen=True)
class Recipe:
    name: str
    version: str
    description: str
    source: str
    root: Path
    skill_source: Path
    mcp_servers: tuple[str, ...]
    knowledge: tuple[str, ...]
    evals: str | None
    target: dict[str, Any]
    skill_metadata: dict[str, str]


@dataclass(frozen=True)
class ExportBuild:
    zip_path: Path
    sha256: str
    manifest: dict[str, Any]


class _RecipeFile(BaseModel):
    """The ``recipe.json`` payload, rejecting unknown top-level keys."""

    model_config = ConfigDict(extra="forbid")

    schema_version: str
    name: str
    version: str
    description: str = ""
    skill_source: str
    skill_metadata: dict[str, str]
    mcp_servers: list[str]
    knowledge: list[str]
    evals: str | None = None
    target: dict[str, Any]

    @field_validator("schema_version")
    @classmethod
    def _check_schema_version(cls, value: str) -> str:
        if value != "1.0":
            raise ValueError("schema_version must be '1.0'")
        return value

    @field_validator("name")
    @classmethod
    def _check_name(cls, value: str) -> str:
        if not NAME_RE.fullmatch(value):
            raise ValueError("name must match the recipe name pattern")
        return value

    @field_validator("version")
    @classmethod
    def _check_version(cls, value: str) -> str:
        if not SEMVER_RE.fullmatch(value):
            raise ValueError("version must be a semver string")
        return value

    @field_validator("skill_source")
    @classmethod
    def _check_skill_source(cls, value: str) -> str:
        if value != "skill":
            raise ValueError("skill_source must be 'skill'")
        return value

    @field_validator("skill_metadata")
    @classmethod
    def _check_skill_metadata(cls, value: dict[str, str]) -> dict[str, str]:
        for key in SKILL_METADATA_KEYS:
            if not value.get(key, "").strip():
                raise ValueError(f"skill_metadata.{key} must be a non-empty string")
        return value

    @field_validator("mcp_servers", "knowledge")
    @classmethod
    def _check_names(cls, value: list[str]) -> list[str]:
        if any(not item.strip() for item in value):
            raise ValueError("names must be non-empty strings")
        if len(set(value)) != len(value):
            raise ValueError("names must be unique")
        return value

    @field_validator("evals")
    @classmethod
    def _check_evals(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("evals must be a non-empty relative path when set")
        return value


def _contained(path: Path, root: Path, label: str) -> Path:
    """Resolve ``path`` and require it to stay inside the resolved ``root``."""
    try:
        resolved = path.resolve()
    except (OSError, ValueError, RuntimeError) as exc:
        # ValueError also covers UnicodeEncodeError (NUL bytes, lone surrogates);
        # RuntimeError covers symlink loops reported by pathlib.
        raise RecipeError(f"{label} could not be resolved: {exc}") from exc
    if not resolved.is_relative_to(root):
        raise RecipeError(f"{label} must stay inside {root}")
    return resolved


def _validate_target(target: dict[str, Any]) -> None:
    platform = target.get("platform")
    if not isinstance(platform, str) or not platform.strip():
        raise RecipeError("target.platform must be a non-empty string")
    marketplaces = target.get("marketplaces")
    if not isinstance(marketplaces, list) or not marketplaces:
        raise RecipeError("target.marketplaces must be a non-empty list")
    for marketplace in marketplaces:
        if not isinstance(marketplace, str) or not marketplace.strip():
            raise RecipeError("target.marketplaces entries must be non-empty strings")


def _check_skill_file(skill_dir: Path, recipe_root: Path, recipe_name: str) -> None:
    """Validate ``SKILL.md``: front matter is exactly ``name`` and ``description``."""
    skill_md = skill_dir / "SKILL.md"
    if not skill_md.is_file():
        raise RecipeError(f"SKILL.md is missing in {skill_dir}")
    skill_md = _contained(skill_md, recipe_root, "SKILL.md")
    try:
        text = skill_md.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise RecipeError(f"SKILL.md is unreadable: {exc}") from exc
    match = FRONTMATTER.match(text)
    if match is None:
        raise RecipeError("SKILL.md must start with YAML front matter delimited by '---'")
    try:
        metadata = yaml.safe_load(match.group(1))
    except yaml.YAMLError as exc:
        raise RecipeError(f"SKILL.md front matter is not valid YAML: {exc}") from exc
    if not isinstance(metadata, dict):
        raise RecipeError("SKILL.md front matter must be a YAML mapping")
    if set(metadata) != SKILL_FRONTMATTER_KEYS:
        raise RecipeError("SKILL.md front matter must contain exactly name and description")
    name = metadata["name"]
    description = metadata["description"]
    if not isinstance(name, str) or not name.strip():
        raise RecipeError("SKILL.md front matter name must be a non-empty string")
    if not isinstance(description, str) or not description.strip():
        raise RecipeError("SKILL.md front matter description must be a non-empty string")
    if name != recipe_name:
        raise RecipeError(f"SKILL.md front matter name must equal the recipe name {recipe_name!r}")


class SkillPackagesService:
    def __init__(
        self,
        *,
        bundles_dir: Path | None = None,
        private_bundles_dir: Path | None = None,
        knowledge_dir: Path | None = None,
        private_knowledge_dir: Path | None = None,
        exports_dir: Path | None = None,
    ) -> None:
        settings = get_settings()
        self.bundles_dir = bundles_dir if bundles_dir is not None else settings.bundles_dir
        self.private_bundles_dir = (
            private_bundles_dir if private_bundles_dir is not None else settings.private_bundles_dir
        )
        self.knowledge_dir = knowledge_dir if knowledge_dir is not None else settings.knowledge_dir
        self.private_knowledge_dir = (
            private_knowledge_dir if private_knowledge_dir is not None else settings.private_knowledge_dir
        )
        self.exports_dir = exports_dir if exports_dir is not None else settings.exports_dir

    def list_recipes(self) -> list[dict[str, Any]]:
        """Return one view per recipe directory, private overriding built-in.

        Malformed recipes are reported with ``valid: false`` and never raise.
        """
        views: dict[str, dict[str, Any]] = {}
        for root, source in ((self.bundles_dir, SOURCE_BUILTIN), (self.private_bundles_dir, SOURCE_PRIVATE)):
            try:
                if not root.is_dir():
                    continue
                recipe_files = sorted(root.glob("*/recipe.json"))
            except OSError:
                continue
            for recipe_file in recipe_files:
                name = recipe_file.parent.name
                views[name] = self._recipe_view(name, root, source)
        return [views[name] for name in sorted(views)]

    def resolve_recipe(self, name: str) -> Recipe:
        """Resolve a recipe by directory name, preferring the private root."""
        if not NAME_RE.fullmatch(name):
            raise KeyError(f"Invalid recipe name: {name}")
        # Match list_recipes: a directory is a recipe only when it has recipe.json.
        if os.path.lexists(self.private_bundles_dir / name / "recipe.json"):
            return self._load_recipe(name, self.private_bundles_dir, SOURCE_PRIVATE)
        if os.path.lexists(self.bundles_dir / name / "recipe.json"):
            return self._load_recipe(name, self.bundles_dir, SOURCE_BUILTIN)
        raise KeyError("Recipe not found")

    def _recipe_view(self, name: str, root: Path, source: str) -> dict[str, Any]:
        try:
            recipe = self._load_recipe(name, root, source)
        except (RecipeError, OSError, ValueError, RuntimeError) as exc:
            return {
                "name": name,
                "version": "",
                "description": "",
                "source": source,
                "skill_name": name,
                "target": {},
                "mcp_servers": [],
                "knowledge": [],
                "valid": False,
                "error": str(exc) or f"invalid recipe {name!r}",
            }
        return {
            "name": recipe.name,
            "version": recipe.version,
            "description": recipe.description,
            "source": recipe.source,
            "skill_name": recipe.name,
            "target": recipe.target,
            "mcp_servers": list(recipe.mcp_servers),
            "knowledge": list(recipe.knowledge),
            "valid": True,
            "error": None,
        }

    def _load_recipe(self, name: str, root: Path, source: str) -> Recipe:
        if not NAME_RE.fullmatch(name):
            raise RecipeError(f"invalid recipe name {name!r}")
        try:
            root = root.resolve()
        except OSError as exc:
            raise RecipeError(f"recipe root could not be resolved: {exc}") from exc
        recipe_root = _contained(root / name, root, "recipe directory")
        if not recipe_root.is_dir():
            raise RecipeError(f"recipe directory {name!r} does not exist")

        recipe_file = recipe_root / "recipe.json"
        try:
            raw = json.loads(recipe_file.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise RecipeError(f"recipe.json is unreadable or invalid: {exc}") from exc
        try:
            payload = _RecipeFile.model_validate(raw)
        except ValidationError as exc:
            raise RecipeError(f"recipe.json is invalid: {exc}") from exc

        if payload.name != name:
            raise RecipeError(
                f"recipe.json name {payload.name!r} must equal its directory name {name!r}"
            )
        _validate_target(payload.target)

        skill_dir = _contained(recipe_root / "skill", recipe_root, "skill directory")
        _check_skill_file(skill_dir, recipe_root, payload.name)

        if payload.evals is not None:
            if Path(payload.evals).is_absolute():
                raise RecipeError("evals must be a relative path inside the recipe directory")
            evals_dir = _contained(recipe_root / payload.evals, recipe_root, "evals path")
            if not evals_dir.is_dir():
                raise RecipeError(f"evals directory does not exist: {payload.evals}")

        return Recipe(
            name=payload.name,
            version=payload.version,
            description=payload.description,
            source=source,
            root=recipe_root,
            skill_source=skill_dir,
            mcp_servers=tuple(payload.mcp_servers),
            knowledge=tuple(payload.knowledge),
            evals=payload.evals,
            target=payload.target,
            skill_metadata=dict(payload.skill_metadata),
        )
