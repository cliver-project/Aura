"""Export recipe resolution and package assembly.

A recipe declares what a harness export contains. Built-in recipes live under
``bundles/<name>``; owner-private recipes live under ``var/bundles/<name>``.
A directory counts as a recipe only when it contains ``recipe.json``; an
existing private recipe overrides a built-in recipe with the same directory name
even if the private copy is malformed. This module owns resolution, listing,
deterministic package assembly, and export orchestration and recording.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import ipaddress
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlsplit

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from aura.config import LOCAL_HOSTNAMES, REPO_ROOT, get_settings
from aura.models import ExportBundle, McpServer, new_id, utcnow
from aura.services.mcp_integrations import integration_documents
from aura.services.mcp_service import SECRET_MARKERS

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

# Packaging
SENSITIVITY_RANK = {"public": 0, "internal": 1, "confidential": 2}
SENSITIVITY_BY_RANK = {rank: level for level, rank in SENSITIVITY_RANK.items()}
TRANSPORT_ALIASES = {
    "stdio": "stdio",
    "http": "streamable-http",
    "streamable-http": "streamable-http",
}
SKIPPED_DIRECTORY = "__pycache__"
SKIPPED_SUFFIX = ".pyc"
ZIP_TIMESTAMP = (1980, 1, 1, 0, 0, 0)
ZIP_EXTERNAL_ATTR = 0o644 << 16
CHECKER_TIMEOUT_SECONDS = 120
PROVENANCE_VERSION = "1.0"
PROVENANCE_RELATIVE = "references/provenance.json"

# Secret scanning
TOKEN_PLACEHOLDER = re.compile(r"\$\{[^}]+\}")
BRACE_PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z0-9_]+)\s*\}\}")
AUTHORIZATION_BEARER = re.compile(
    r"(?i)(?<![A-Za-z0-9])authorization\b[\"']?\s*[:=]\s*[\"']?\s*bearer\s+([^\s\"']+)"
)
PRIVATE_KEY_HEADER = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----"
    r"|---- BEGIN SSH2 ENCRYPTED PRIVATE KEY ----"
)
PRIVATE_KEY_BLOCK = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----"
    r".*?-----END [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----",
    re.DOTALL,
)
URL_PATTERN = re.compile(r"https?://\S+")
# Credential scanning needs one match per URL: compact JSON puts successive URLs
# in a single whitespace-free run, and the scheme may be written in any case.
SCAN_URL_PATTERN = re.compile(r"https?://[^\s\"'<>]+", re.IGNORECASE)
ENTROPY_TOKEN = re.compile(r"[A-Za-z0-9_+.~=$-]{16,}")
HEX_TOKEN = re.compile(r"[0-9a-fA-F]+")
WINDOWS_ABSOLUTE_PATH = re.compile(r"^[A-Za-z]:[\\/]")
CODE_PUNCTUATION = frozenset("{}()[]<>;,")
SCALAR_VALUE = re.compile(r"[A-Za-z0-9_+.~:@/=$-]+")
KNOWN_TOKEN_PATTERNS = (
    (re.compile(r"(?<![A-Za-z0-9])sk-[A-Za-z0-9_-]{8,}"), "known token prefix 'sk-'"),
    (re.compile(r"(?<![A-Za-z0-9])ghp_[A-Za-z0-9]{12,}"), "known token prefix 'ghp_'"),
    (
        re.compile(r"(?<![A-Za-z0-9])github_pat_[A-Za-z0-9_]{12,}"),
        "known token prefix 'github_pat_'",
    ),
    (
        re.compile(r"(?<![A-Za-z0-9])xox[baprs]-[A-Za-z0-9-]{8,}"),
        "known token prefix 'xox-'",
    ),
    (
        re.compile(r"(?<![A-Za-z0-9])AKIA[0-9A-Z]{8,}(?![A-Za-z0-9])"),
        "known token prefix 'AKIA'",
    ),
)
SECRET_ASSIGNMENT_PATTERNS = (
    re.compile(
        r"(?<![A-Za-z0-9_])([A-Z][A-Z0-9_]*(?:KEY|TOKEN|SECRET|PASSWORD|AUTH)[A-Z0-9_]*)"
        r"[ \t]*=[ \t]*(\"[^\"]*\"|'[^']*'|[^\s]+)"
    ),
    re.compile(
        r"[\"']([^\"'\n]*(?:KEY|TOKEN|SECRET|PASSWORD|AUTH)[^\"'\n]*)[\"']"
        r"[ \t]*:[ \t]*[\"']([^\"'\n]*)[\"']",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?<![A-Za-z0-9_])([A-Z][A-Z0-9_]*(?:KEY|TOKEN|SECRET|PASSWORD|AUTH)[A-Z0-9_]*)"
        r"[ \t]*:[ \t]*([^\s]+)"
    ),
)


class RecipeError(ValueError):
    """A recipe is malformed or does not match its directory."""


class PackageError(ValueError):
    """A skill package cannot be assembled or exported."""


@dataclass(frozen=True)
class LocalMcpServer:
    """A stdio MCP server implemented inside the harness directory."""

    name: str
    directory: str
    entrypoint: str
    version: str
    license: str
    description: str
    env: dict[str, str]
    health_check: dict[str, Any]


@dataclass(frozen=True)
class Recipe:
    name: str
    version: str
    description: str
    source: str
    root: Path
    skill_source: Path
    mcp_servers: tuple[str, ...]
    local_mcp_servers: tuple[LocalMcpServer, ...]
    knowledge: tuple[str, ...]
    evals: str | None
    target: dict[str, Any]
    skill_metadata: dict[str, str]


@dataclass(frozen=True)
class ExportBuild:
    zip_path: Path
    sha256: str
    manifest: dict[str, Any]


class _LocalMcpServerFile(BaseModel):
    """One bundled stdio MCP server declared by ``recipe.json``."""

    model_config = ConfigDict(extra="forbid")

    name: str
    directory: str
    entrypoint: str
    version: str = ""
    license: str = ""
    description: str = ""
    env: dict[str, str] = Field(default_factory=dict)
    health_check: dict[str, Any] = Field(default_factory=dict)

    @field_validator("name")
    @classmethod
    def _check_name(cls, value: str) -> str:
        if not NAME_RE.fullmatch(value):
            raise ValueError("local MCP server name must match the recipe name pattern")
        return value

    @field_validator("directory", "entrypoint")
    @classmethod
    def _check_relative_path(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("local MCP server path must be non-empty")
        if value != value.strip() or "\x00" in value or "\\" in value:
            raise ValueError("local MCP server path must be a clean relative POSIX path")
        path = Path(value)
        if path.is_absolute() or ".." in path.parts:
            raise ValueError("local MCP server path must stay inside the recipe directory")
        return value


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
    local_mcp_servers: list[_LocalMcpServerFile] = Field(default_factory=list)
    knowledge: list[str]
    evals: str | None = None
    target: dict[str, Any]

    @field_validator("local_mcp_servers")
    @classmethod
    def _check_local_servers(
        cls, value: list[_LocalMcpServerFile]
    ) -> list[_LocalMcpServerFile]:
        names = [server.name for server in value]
        if len(set(names)) != len(names):
            raise ValueError("local MCP server names must be unique")
        directories = [server.directory for server in value]
        if len(set(directories)) != len(directories):
            raise ValueError("local MCP server directories must be unique")
        return value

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


def _validate_local_server(
    server: _LocalMcpServerFile, recipe_root: Path
) -> LocalMcpServer:
    """Resolve one bundled MCP server and require a contained regular entrypoint."""
    directory = recipe_root / server.directory
    if directory.is_symlink():
        raise RecipeError(
            f"local MCP server directory must not be a symlink: {server.directory}"
        )
    try:
        resolved_directory = _contained(
            directory, recipe_root, "local MCP server directory"
        )
    except RecipeError as exc:
        raise RecipeError(f"local MCP server directory is invalid: {exc}") from exc
    if not resolved_directory.is_dir():
        raise RecipeError(
            f"local MCP server directory does not exist: {server.directory}"
        )

    entrypoint = resolved_directory / server.entrypoint
    if entrypoint.is_symlink():
        raise RecipeError(
            f"local MCP server entrypoint must not be a symlink: {server.directory}/{server.entrypoint}"
        )
    try:
        resolved_entrypoint = _contained(
            entrypoint, resolved_directory, "local MCP server entrypoint"
        )
    except RecipeError as exc:
        raise RecipeError(f"local MCP server entrypoint is invalid: {exc}") from exc
    if not resolved_entrypoint.is_file():
        raise RecipeError(
            f"local MCP server entrypoint does not exist: {server.directory}/{server.entrypoint}"
        )

    for key in server.env:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            raise RecipeError(
                f"local MCP server '{server.name}' env keys must be shell identifiers"
            )

    return LocalMcpServer(
        name=server.name,
        directory=server.directory.rstrip("/"),
        entrypoint=server.entrypoint,
        version=server.version,
        license=server.license,
        description=server.description,
        env=dict(server.env),
        health_check=dict(server.health_check),
    )


def _validate_bundle_id(bundle_id: str) -> str:
    if (
        not bundle_id
        or bundle_id in {".", ".."}
        or "\x00" in bundle_id
        or "/" in bundle_id
        or "\\" in bundle_id
    ):
        raise PackageError("bundle_id must be a single file-name-safe identifier")
    return bundle_id


def _validate_knowledge_name(name: str) -> None:
    if (
        not name
        or name in {".", ".."}
        or "\x00" in name
        or "/" in name
        or "\\" in name
        or Path(name).is_absolute()
    ):
        raise PackageError(f"invalid knowledge dataset name: {name!r}")


def _normalized_bytes(data: bytes) -> bytes:
    """Normalize UTF-8 text line endings; leave binary content unchanged."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return data
    return text.replace("\r\n", "\n").replace("\r", "\n").encode("utf-8")


def _iter_source_files(root: Path, label: str):
    """Yield regular files under ``root`` sorted by relative path, rejecting symlinks."""
    if not root.is_dir():
        raise PackageError(f"{label} is not a directory: {root}")
    collected: list[tuple[Path, str]] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        base = Path(dirpath)
        dirnames.sort()
        for dirname in dirnames:
            candidate = base / dirname
            if candidate.is_symlink():
                relative = candidate.relative_to(root).as_posix()
                raise PackageError(f"{label} contains a symlink: {relative}")
        dirnames[:] = [dirname for dirname in dirnames if dirname != SKIPPED_DIRECTORY]
        for filename in sorted(filenames):
            candidate = base / filename
            relative = candidate.relative_to(root).as_posix()
            if candidate.is_symlink():
                raise PackageError(f"{label} contains a symlink: {relative}")
            if filename.endswith(SKIPPED_SUFFIX):
                continue
            if not candidate.is_file():
                raise PackageError(f"{label} contains a non-regular file: {relative}")
            collected.append((candidate, relative))
    collected.sort(key=lambda item: item[1])
    yield from collected


def _copy_tree(source: Path, destination: Path, label: str) -> None:
    for path, relative in _iter_source_files(source, label):
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            data = path.read_bytes()
        except OSError as exc:
            raise PackageError(f"{label} file {relative} is unreadable: {exc}") from exc
        target.write_bytes(_normalized_bytes(data))


def _tree_hash(root: Path, *, exclude: frozenset[str] = frozenset()) -> str:
    """Hash normalized file contents and relative paths under ``root``."""
    digest = hashlib.sha256()
    for path, relative in _iter_source_files(root, "package tree"):
        if relative in exclude:
            continue
        try:
            data = path.read_bytes()
        except OSError as exc:
            raise PackageError(f"package file {relative} is unreadable: {exc}") from exc
        digest.update(relative.encode("utf-8"))
        digest.update(b"\x00")
        digest.update(hashlib.sha256(_normalized_bytes(data)).hexdigest().encode("ascii"))
        digest.update(b"\n")
    return digest.hexdigest()


def _write_json(path: Path, payload: Any) -> None:
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))


def _resolve_inside(path: Path, root: Path, label: str) -> Path:
    try:
        resolved = path.resolve()
        resolved_root = root.resolve()
    except (OSError, ValueError, RuntimeError) as exc:
        raise PackageError(f"{label} could not be resolved: {exc}") from exc
    if not resolved.is_relative_to(resolved_root):
        raise PackageError(f"{label} must stay inside {resolved_root}")
    return resolved


def _read_knowledge_manifest(dataset: Path, name: str) -> dict[str, Any]:
    path = dataset / "manifest.json"
    if not path.is_file():
        raise PackageError(f"knowledge dataset '{name}' is missing manifest.json")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PackageError(
            f"knowledge dataset '{name}' manifest.json is unreadable or invalid: {exc}"
        ) from exc
    if not isinstance(data, dict):
        raise PackageError(f"knowledge dataset '{name}' manifest.json must be a JSON object")
    if data.get("name") != name:
        raise PackageError(
            f"knowledge dataset '{name}' manifest.json 'name' must equal '{name}'"
        )
    if not isinstance(data.get("schema_version"), str) or not data["schema_version"].strip():
        raise PackageError(
            f"knowledge dataset '{name}' manifest.json 'schema_version' must be non-empty"
        )
    version = data.get("version")
    if not isinstance(version, str) or not version.strip():
        raise PackageError(
            f"knowledge dataset '{name}' manifest.json 'version' must be a non-empty string"
        )
    sensitivity = data.get("sensitivity")
    if sensitivity not in SENSITIVITY_RANK:
        raise PackageError(
            f"knowledge dataset '{name}' manifest.json 'sensitivity' must be "
            "public, internal, or confidential"
        )
    license_value = data.get("license")
    if not isinstance(license_value, str) or not license_value.strip():
        raise PackageError(
            f"knowledge dataset '{name}' manifest.json 'license' must be a non-empty string"
        )
    return data


def _is_blank(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, (dict, list, tuple, set, frozenset)):
        return not value
    return False


def _require_provenance(server: McpServer) -> None:
    for field in ("source_type", "source_url", "version", "license", "health_check"):
        if _is_blank(getattr(server, field, None)):
            raise PackageError(
                f"MCP server '{server.name}' is missing provenance field '{field}'"
            )


def _normalized_transport(server: McpServer) -> str:
    transport = str(server.transport or "").strip().lower()
    if transport == "sse":
        raise PackageError(f"MCP server '{server.name}' uses SSE, which is not supported")
    normalized = TRANSPORT_ALIASES.get(transport)
    if normalized is None:
        raise PackageError(
            f"MCP server '{server.name}' has unsupported transport {transport!r}"
        )
    return normalized


def _check_servers(recipe: Recipe, servers: list[McpServer]) -> list[McpServer]:
    """Validate every recipe server, naming all offenders in one error.

    Servers are returned in recipe order. Missing, disabled, unprovenanced, and
    SSE servers are reported together so one export attempt reveals every
    problem instead of stopping at the first one.
    """
    available = {server.name: server for server in servers}
    selected: list[McpServer] = []
    problems: list[str] = []
    for name in recipe.mcp_servers:
        server = available.get(name)
        if server is None:
            problems.append(f"MCP server '{name}' is missing")
            continue
        issues: list[str] = []
        if server.enabled is not None and not server.enabled:
            issues.append("is disabled")
        for field in ("source_type", "source_url", "version", "license", "health_check"):
            if _is_blank(getattr(server, field, None)):
                issues.append(f"is missing provenance field '{field}'")
        if str(server.transport or "").strip().lower() == "sse":
            issues.append("uses SSE, which is not supported")
        if issues:
            problems.append(f"MCP server '{name}' " + "; ".join(issues))
        else:
            selected.append(server)
    if problems:
        raise PackageError("; ".join(problems))
    return selected


def _validated_args(server: McpServer) -> list[str]:
    raw = server.args if server.args is not None else []
    if not isinstance(raw, (list, tuple)):
        raise PackageError(f"MCP server '{server.name}' args must be a list of strings")
    args: list[str] = []
    for argument in raw:
        if not isinstance(argument, str):
            raise PackageError(f"MCP server '{server.name}' args must be a list of strings")
        if (
            argument.startswith("~")
            or Path(argument).is_absolute()
            or WINDOWS_ABSOLUTE_PATH.match(argument)
        ):
            raise PackageError(
                f"MCP server '{server.name}' arg must be a relative path: {argument!r}"
            )
        args.append(argument)
    return args


def _convert_mapping_value(key: str, value: str) -> str:
    converted = BRACE_PLACEHOLDER.sub(
        lambda match: "${" + match.group(1).upper() + "}", value
    )
    if not converted:
        return ""
    if any(marker in key.upper() for marker in SECRET_MARKERS) and not TOKEN_PLACEHOLDER.search(
        converted
    ):
        return "${" + key + "}"
    return converted


def _converted_mapping(server: McpServer, values: Any, section: str) -> dict[str, str]:
    if values is None:
        return {}
    if not isinstance(values, dict):
        raise PackageError(
            f"MCP server '{server.name}' {section} must map strings to strings"
        )
    converted: dict[str, str] = {}
    for key, value in values.items():
        if not isinstance(key, str) or not isinstance(value, str):
            raise PackageError(
                f"MCP server '{server.name}' {section} must map strings to strings"
            )
        converted[key] = _convert_mapping_value(key, value)
    return converted


def _validate_http_url(server: McpServer, url: str) -> None:
    if not url.strip():
        raise PackageError(f"MCP server '{server.name}' is streamable-http but has no url")
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        username = parts.username
        password = parts.password
        query = parts.query
    except ValueError:
        # The parse error can quote the raw value, which may embed a credential.
        raise PackageError(f"MCP server '{server.name}' url is invalid") from None
    if parts.scheme not in {"http", "https"} or not host:
        raise PackageError(
            f"MCP server '{server.name}' url must be an absolute http(s) URL"
        )
    # Error messages name the server only: the url itself may carry a secret.
    if _has_literal_userinfo(username, password):
        raise PackageError(f"MCP server '{server.name}' url must not embed credentials")
    if _has_secret_query_value(query):
        raise PackageError(
            f"MCP server '{server.name}' url must not carry secret query parameters"
        )
    lowered = host.lower()
    local = (
        lowered in LOCAL_HOSTNAMES
        or lowered == "0.0.0.0"
        or lowered.endswith(".localhost")
    )
    if not local:
        try:
            address = ipaddress.ip_address(lowered)
        except ValueError:
            address = None
        if address is not None and (
            address.is_loopback
            or address.is_private
            or address.is_link_local
            or address.is_unspecified
        ):
            local = True
    if local:
        raise PackageError(f"MCP server '{server.name}' must not use a local url")


def _server_entry(server: McpServer, transport: str) -> dict[str, Any]:
    if transport == "stdio":
        command = str(server.command or "").strip()
        if not command:
            raise PackageError(f"MCP server '{server.name}' is stdio but has no command")
        return {
            "type": "stdio",
            "command": command,
            "args": _validated_args(server),
            "env": _converted_mapping(server, server.env, "env"),
        }
    url = BRACE_PLACEHOLDER.sub(
        lambda match: "${" + match.group(1).upper() + "}", str(server.url or "")
    )
    _validate_http_url(server, url)
    return {
        "type": "streamable-http",
        "url": url,
        "headers": _converted_mapping(server, server.headers, "headers"),
    }


def _pipeline_tools(package_dir: Path, server_name: str) -> list[str]:
    path = package_dir / "references" / "pipeline.json"
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PackageError(
            f"references/pipeline.json is unreadable or invalid: {exc}"
        ) from exc
    if not isinstance(raw, dict):
        raise PackageError("references/pipeline.json must be a JSON object")
    capabilities = raw.get("capabilities")
    if not isinstance(capabilities, dict):
        raise PackageError("references/pipeline.json must declare a 'capabilities' object")
    tools: set[str] = set()
    for capability in capabilities.values():
        if not isinstance(capability, dict) or capability.get("server") != server_name:
            continue
        for key in ("tool", "then"):
            value = capability.get(key)
            if isinstance(value, str) and value.strip():
                tools.add(value)
    return sorted(tools)


def _read_contracts(package_dir: Path) -> list[dict[str, Any]]:
    contracts_dir = package_dir / "references" / "contracts"
    entries: list[dict[str, Any]] = []
    if not contracts_dir.is_dir():
        return entries
    for path in sorted(contracts_dir.glob("*.schema.json")):
        if path.is_symlink():
            raise PackageError(f"contracts contain a symlink: {path.name}")
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise PackageError(f"contract {path.name} is unreadable or invalid: {exc}") from exc
        if not isinstance(data, dict):
            raise PackageError(f"contract {path.name} must be a JSON object")
        version = data.get("schema_version")
        if not isinstance(version, str) or not version.strip():
            raise PackageError(f"contract {path.name} is missing a non-empty schema_version")
        entries.append(
            {"name": path.name.removesuffix(".schema.json"), "schema_version": version}
        )
    entries.sort(key=lambda entry: entry["name"])
    return entries


def _run_package_checker(package_dir: Path) -> None:
    checker = package_dir / "scripts" / "check_package.py"
    try:
        result = subprocess.run(
            [sys.executable, "-B", str(checker), "--root", str(package_dir)],
            cwd=package_dir,
            capture_output=True,
            text=True,
            timeout=CHECKER_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise PackageError(
            f"package checker timed out after {CHECKER_TIMEOUT_SECONDS} seconds"
        ) from exc
    except OSError as exc:
        raise PackageError(f"package checker could not run: {exc}") from exc
    if result.returncode != 0:
        output = _redact_error(f"{result.stdout or ''}{result.stderr or ''}".strip())
        raise PackageError(
            f"package checker failed with exit code {result.returncode}: {output[-4000:]}"
        )


def _is_placeholder(value: str) -> bool:
    return bool(TOKEN_PLACEHOLDER.search(value) or BRACE_PLACEHOLDER.search(value))


def _has_literal_userinfo(username: str | None, password: str | None) -> bool:
    """Return True when URL userinfo holds a value that is not a placeholder."""
    return any(value and not _is_placeholder(value) for value in (username, password))


def _has_secret_query_value(query: str) -> bool:
    """Return True when a query string holds a non-placeholder secret-like value."""
    for key, value in parse_qsl(query, keep_blank_values=True):
        if (
            value
            and not _is_placeholder(value)
            and any(marker in key.upper() for marker in SECRET_MARKERS)
        ):
            return True
    return False


def _assignment_value_is_secret(raw_value: str) -> bool:
    """Recognize one scalar token that looks like an assigned secret value."""
    value = raw_value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        value = value[1:-1].strip()
    if not value or _is_placeholder(value):
        return False
    if any(character in CODE_PUNCTUATION or character.isspace() for character in value):
        return False
    return bool(SCALAR_VALUE.fullmatch(value))


def _high_entropy_tokens(text: str, minimum: int):
    """Yield credential-shaped tokens after masking URLs and placeholders."""
    masked = URL_PATTERN.sub(" ", text)
    for match in ENTROPY_TOKEN.finditer(masked):
        token = match.group(0).strip("\"'`.,;:()[]{}<>|")
        if len(token) < minimum or _is_placeholder(token):
            continue
        if not (
            any(character.isupper() for character in token)
            and any(character.islower() for character in token)
            and any(character.isdigit() for character in token)
        ):
            continue
        if HEX_TOKEN.fullmatch(token) or "://" in token:
            continue
        yield token


def _url_credential_findings(text: str) -> list[str]:
    """Flag URLs whose own userinfo or query string carries a credential.

    The high-entropy pass masks URLs, so this pre-mask check covers packaged
    ``url``, provenance ``source_url``, and ``health_check`` values. Findings
    name the shape only; they never repeat the URL or the secret.
    """
    findings: list[str] = []
    for match in SCAN_URL_PATTERN.finditer(text):
        try:
            parts = urlsplit(match.group(0))
            username = parts.username
            password = parts.password
            query = parts.query
        except ValueError:
            continue
        if _has_literal_userinfo(username, password):
            findings.append("url with embedded credentials")
        if _has_secret_query_value(query):
            findings.append("url with secret-like query value")
    return findings


def _redact_url_match(match: re.Match[str]) -> str:
    """Redact one URL only when it carries userinfo or a secret-like query."""
    value = match.group(0)
    try:
        parts = urlsplit(value)
    except ValueError:
        return value
    if _has_literal_userinfo(parts.username, parts.password) or _has_secret_query_value(
        parts.query
    ):
        return "[redacted url]"
    return value


def _redact_assignment_match(match: re.Match[str]) -> str:
    """Replace the value group of one secret-like assignment."""
    start = match.start(2) - match.start(0)
    end = match.end(2) - match.start(0)
    return f"{match.group(0)[:start]}[redacted]{match.group(0)[end:]}"


def _redact_error(text: str) -> str:
    """Mask credential shapes before an error is stored, logged, or returned.

    Checker stdout/stderr is untrusted: a checker that prints a credential must
    not put it in the database or the API response. The wording around the
    credential is kept so the failure stays diagnosable.
    """
    redacted = PRIVATE_KEY_BLOCK.sub("[redacted private key]", text)
    redacted = PRIVATE_KEY_HEADER.sub("[redacted private key header]", redacted)
    for pattern, _ in KNOWN_TOKEN_PATTERNS:
        redacted = pattern.sub("[redacted]", redacted)
    redacted = AUTHORIZATION_BEARER.sub("[redacted authorization]", redacted)
    redacted = SCAN_URL_PATTERN.sub(_redact_url_match, redacted)
    for pattern in SECRET_ASSIGNMENT_PATTERNS:
        redacted = pattern.sub(_redact_assignment_match, redacted)
    for token in sorted(set(_high_entropy_tokens(redacted, 20)), key=len, reverse=True):
        redacted = redacted.replace(token, "[redacted]")
    return redacted


def _scan_text(text: str) -> list[str]:
    findings: list[str] = _url_credential_findings(text)
    for pattern, description in KNOWN_TOKEN_PATTERNS:
        if pattern.search(text):
            findings.append(description)
    if PRIVATE_KEY_HEADER.search(text):
        findings.append("private key header")
    for match in AUTHORIZATION_BEARER.finditer(text):
        if not _is_placeholder(match.group(1)):
            findings.append("literal Authorization Bearer value")
            break
    for pattern in SECRET_ASSIGNMENT_PATTERNS:
        for match in pattern.finditer(text):
            if _assignment_value_is_secret(match.group(2)):
                findings.append(f"secret-like assignment for '{match.group(1)}'")
                break
    if any(_high_entropy_tokens(text, 32)):
        findings.append("high-entropy value")
    home_markers = (str(Path.home()), str(REPO_ROOT), "/Users/", "/home/", "C:\\Users\\")
    if any(marker and marker in text for marker in home_markers):
        findings.append("absolute home path")
    return findings


def _scan_mcp_mappings(package_dir: Path) -> list[str]:
    path = package_dir / "mcp.json"
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PackageError(f"mcp.json is unreadable or invalid: {exc}") from exc
    if not isinstance(data, dict):
        raise PackageError("mcp.json must be a JSON object")
    servers = data.get("mcpServers")
    if not isinstance(servers, dict):
        raise PackageError("mcp.json must contain an 'mcpServers' object")
    findings: list[str] = []
    for server_name in sorted(servers):
        entry = servers[server_name]
        if not isinstance(entry, dict):
            continue
        for section in ("env", "headers"):
            values = entry.get(section)
            if not isinstance(values, dict):
                continue
            for key in sorted(values):
                value = values[key]
                if isinstance(value, str) and value and any(_high_entropy_tokens(value, 20)):
                    findings.append(
                        f"mcp.json: high-entropy {section} value for '{key}'"
                    )
    return findings


def _looks_like_text(data: bytes) -> bool:
    """Heuristic for single-byte text encodings, without scanning real binaries."""
    sample = data[:8192]
    if not sample:
        return True
    printable = sum(
        1
        for byte in sample
        if byte in (9, 10, 13) or 32 <= byte < 127 or byte >= 160
    )
    return printable / len(sample) >= 0.9


def _read_scan_text(path: Path) -> str | None:
    """Decode UTF-8, BOM-marked UTF-16/32, or single-byte text; skip binaries."""
    data = path.read_bytes()
    for encoding in ("utf-8-sig", "utf-32", "utf-16"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    if _looks_like_text(data):
        return data.decode("latin-1")
    return None


def _scan_package(package_dir: Path) -> None:
    findings: set[str] = set()
    for path, relative in _iter_source_files(package_dir, "package tree"):
        try:
            text = _read_scan_text(path)
        except OSError as exc:
            raise PackageError(f"package file {relative} is unreadable: {exc}") from exc
        if text is None:
            continue
        findings.update(f"{relative}: {reason}" for reason in _scan_text(text))
    findings.update(_scan_mcp_mappings(package_dir))
    if findings:
        lines = "\n".join(f"- {finding}" for finding in sorted(findings))
        raise PackageError(f"secret scan failed:\n{lines}")


def _package_files(package_dir: Path, recipe_name: str) -> list[dict[str, Any]]:
    files: list[dict[str, Any]] = []
    for path, relative in _iter_source_files(package_dir, "package tree"):
        try:
            data = path.read_bytes()
        except OSError as exc:
            raise PackageError(f"package file {relative} is unreadable: {exc}") from exc
        files.append(
            {
                "path": f"{recipe_name}/{relative}",
                "sha256": hashlib.sha256(data).hexdigest(),
                "size": len(data),
            }
        )
    files.sort(key=lambda entry: entry["path"])
    return files


def _write_zip(package_dir: Path, recipe_name: str, zip_path: Path) -> str:
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = zip_path.with_name(f"{zip_path.name}.tmp")
    try:
        with zipfile.ZipFile(
            temporary,
            "w",
            compression=zipfile.ZIP_DEFLATED,
            compresslevel=9,
        ) as archive:
            for path, relative in _iter_source_files(package_dir, "package tree"):
                info = zipfile.ZipInfo(
                    f"{recipe_name}/{relative}", date_time=ZIP_TIMESTAMP
                )
                info.compress_type = zipfile.ZIP_DEFLATED
                info.create_system = 3
                info.external_attr = ZIP_EXTERNAL_ATTR
                try:
                    data = path.read_bytes()
                except OSError as exc:
                    raise PackageError(
                        f"package file {relative} is unreadable: {exc}"
                    ) from exc
                archive.writestr(info, data)
        data = temporary.read_bytes()
        sha256 = hashlib.sha256(data).hexdigest()
        os.replace(temporary, zip_path)
        return sha256
    finally:
        with contextlib.suppress(OSError):
            temporary.unlink(missing_ok=True)


def _write_sidecar(exports_dir: Path, bundle_id: str, sha256: str) -> None:
    path = exports_dir / f"{bundle_id}.zip.sha256"
    temporary = path.with_name(f"{path.name}.tmp")
    try:
        temporary.write_text(
            f"{sha256}  {bundle_id}.zip\n", encoding="utf-8", newline="\n"
        )
        os.replace(temporary, path)
    finally:
        with contextlib.suppress(OSError):
            temporary.unlink(missing_ok=True)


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
        self.bundles_dir = (
            bundles_dir if bundles_dir is not None else settings.bundles_dir
        ).resolve()
        self.private_bundles_dir = (
            private_bundles_dir if private_bundles_dir is not None else settings.private_bundles_dir
        ).resolve()
        self.knowledge_dir = (
            knowledge_dir if knowledge_dir is not None else settings.knowledge_dir
        ).resolve()
        self.private_knowledge_dir = (
            private_knowledge_dir
            if private_knowledge_dir is not None
            else settings.private_knowledge_dir
        ).resolve()
        self.exports_dir = (
            exports_dir if exports_dir is not None else settings.exports_dir
        ).resolve()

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
                "local_mcp_servers": [],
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
            "local_mcp_servers": [server.name for server in recipe.local_mcp_servers],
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

        external_names = set(payload.mcp_servers)
        local_servers: list[LocalMcpServer] = []
        for local in payload.local_mcp_servers:
            if local.name in external_names:
                raise RecipeError(
                    f"local MCP server '{local.name}' collides with an external MCP server"
                )
            local_servers.append(_validate_local_server(local, recipe_root))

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
            local_mcp_servers=tuple(local_servers),
            knowledge=tuple(payload.knowledge),
            evals=payload.evals,
            target=payload.target,
            skill_metadata=dict(payload.skill_metadata),
        )

    def build(
        self, recipe: Recipe, servers: list[McpServer], bundle_id: str
    ) -> ExportBuild:
        """Assemble one deterministic skill package zip from a resolved recipe."""
        bundle_id = _validate_bundle_id(bundle_id)
        if not NAME_RE.fullmatch(recipe.name):
            raise PackageError(f"invalid recipe name {recipe.name!r}")
        tmp_root = self.exports_dir / ".tmp" / bundle_id
        package_dir = tmp_root / recipe.name
        try:
            self.exports_dir.mkdir(parents=True, exist_ok=True)
            if tmp_root.exists():
                shutil.rmtree(tmp_root)
            package_dir.mkdir(parents=True)
            self._copy_skill(recipe, package_dir)
            self._copy_local_mcp_servers(recipe, package_dir)
            knowledge_entries, max_sensitivity = self._copy_knowledge(recipe, package_dir)
            self._copy_evals(recipe, package_dir)
            mcp_entries = self._write_mcp_json(recipe, servers, package_dir)
            self._write_integrations(recipe, package_dir)
            contracts = _read_contracts(package_dir)
            skill_sha256 = _tree_hash(
                package_dir, exclude=frozenset({PROVENANCE_RELATIVE})
            )
            metadata = recipe.skill_metadata or {}
            provenance = {
                "schema_version": PROVENANCE_VERSION,
                "package": {"name": recipe.name, "version": recipe.version},
                "skills": [
                    {
                        "name": recipe.name,
                        "version": metadata.get("version") or recipe.version,
                        "sha256": skill_sha256,
                        "source": metadata.get("source") or recipe.source,
                        "license": metadata.get("license") or "unknown",
                    }
                ],
                "mcp": mcp_entries,
                "knowledge": knowledge_entries,
                "contracts": contracts,
            }
            _write_json(package_dir / PROVENANCE_RELATIVE, provenance)
            _run_package_checker(package_dir)
            _scan_package(package_dir)
            files = _package_files(package_dir, recipe.name)
            local_names = {server.name for server in recipe.local_mcp_servers}
            manifest = {
                "recipe": recipe.name,
                "package": recipe.name,
                "version": recipe.version,
                "source": recipe.source,
                "skill_sha256": skill_sha256,
                "knowledge": knowledge_entries,
                "mcp_servers": mcp_entries,
                "local_mcp_servers": [
                    entry for entry in mcp_entries if entry["name"] in local_names
                ],
                "files": files,
                "file_count": len(files),
                "total_bytes": sum(entry["size"] for entry in files),
                "max_sensitivity": max_sensitivity,
            }
            zip_path = self.exports_dir / f"{bundle_id}.zip"
            sha256 = _write_zip(package_dir, recipe.name, zip_path)
            try:
                _write_sidecar(self.exports_dir, bundle_id, sha256)
            except Exception:
                # The zip is not a recorded bundle without its sidecar.
                with contextlib.suppress(OSError):
                    zip_path.unlink(missing_ok=True)
                raise
            return ExportBuild(zip_path=zip_path, sha256=sha256, manifest=manifest)
        except PackageError:
            raise
        except OSError as exc:
            raise PackageError(f"package assembly failed: {exc}") from exc
        finally:
            shutil.rmtree(tmp_root, ignore_errors=True)

    async def export(self, session: AsyncSession, recipe_name: str) -> ExportBundle:
        """Build and record one export bundle for a recipe.

        An unknown recipe raises ``KeyError`` before any row is recorded. Any
        check or build failure records a ``failed`` row and re-raises so the
        caller sees the original error. The synchronous check and build run in
        a worker thread, so the event loop never blocks on them; every session
        call stays on the event loop.
        """
        recipe = self.resolve_recipe(recipe_name)
        result = await session.execute(
            select(McpServer).where(McpServer.name.in_(recipe.mcp_servers))
        )
        available = {server.name: server for server in result.scalars().all()}
        servers = [available[name] for name in recipe.mcp_servers if name in available]
        bundle_id = new_id()
        started_at = utcnow()
        try:
            build = await asyncio.to_thread(
                self._check_and_build, recipe, servers, bundle_id
            )
        except Exception as exc:
            session.add(
                ExportBundle(
                    id=bundle_id,
                    name=recipe.name,
                    version=recipe.version,
                    status="failed",
                    path="",
                    sha256="",
                    manifest={},
                    error=_redact_error(str(exc)),
                    created_at=started_at,
                    finished_at=utcnow(),
                )
            )
            try:
                await session.commit()
            except Exception:
                # Recording the failure is best effort; the build error is the
                # one the caller must see. A write failure also leaves the
                # session unusable, so roll back before re-raising.
                with contextlib.suppress(Exception):
                    await session.rollback()
            raise
        row = ExportBundle(
            id=bundle_id,
            name=recipe.name,
            version=recipe.version,
            status="succeeded",
            path=str(build.zip_path.relative_to(self.exports_dir)),
            sha256=build.sha256,
            manifest=build.manifest,
            error=None,
            created_at=started_at,
            finished_at=utcnow(),
        )
        session.add(row)
        await session.commit()
        await session.refresh(row)
        return row

    def _check_and_build(
        self, recipe: Recipe, servers: list[McpServer], bundle_id: str
    ) -> ExportBuild:
        """Run the synchronous server check and package build in a worker thread."""
        checked = _check_servers(recipe, servers)
        return self.build(recipe, checked, bundle_id)

    def _copy_skill(self, recipe: Recipe, package_dir: Path) -> None:
        skill_source = _resolve_inside(recipe.skill_source, recipe.root, "skill source")
        if not skill_source.is_dir():
            raise PackageError(f"skill source is not a directory: {skill_source}")
        _copy_tree(skill_source, package_dir, "skill source")
        if not (package_dir / "SKILL.md").is_file():
            raise PackageError("skill source is missing SKILL.md")

    def _copy_local_mcp_servers(self, recipe: Recipe, package_dir: Path) -> None:
        for server in sorted(recipe.local_mcp_servers, key=lambda item: item.name):
            source = _resolve_inside(
                recipe.root / server.directory,
                recipe.root,
                f"local MCP server '{server.name}'",
            )
            destination = package_dir / server.directory
            if destination.exists():
                raise PackageError(
                    f"local MCP server '{server.name}' collides with packaged skill files"
                )
            _copy_tree(source, destination, f"local MCP server '{server.name}'")

    def _resolve_knowledge(self, name: str, recipe: Recipe) -> Path:
        _validate_knowledge_name(name)
        candidates = (
            (self.private_knowledge_dir, "owner knowledge directory"),
            (recipe.root / "knowledge", "recipe knowledge directory"),
            (self.knowledge_dir, "shared knowledge directory"),
        )
        for root, label in candidates:
            try:
                resolved_root = root.resolve()
                candidate = (root / name).resolve()
            except (OSError, ValueError, RuntimeError) as exc:
                raise PackageError(
                    f"knowledge dataset '{name}' could not be resolved: {exc}"
                ) from exc
            if not candidate.is_relative_to(resolved_root):
                raise PackageError(f"knowledge dataset '{name}' escapes the {label}")
            if not candidate.is_dir():
                continue
            if not (candidate / "manifest.json").is_file():
                raise PackageError(f"knowledge dataset '{name}' is missing manifest.json")
            return candidate
        raise PackageError(f"knowledge dataset '{name}' was not found")

    def _copy_knowledge(
        self, recipe: Recipe, package_dir: Path
    ) -> tuple[list[dict[str, Any]], str]:
        entries: list[dict[str, Any]] = []
        highest = SENSITIVITY_RANK["public"]
        for name in sorted(recipe.knowledge):
            dataset = self._resolve_knowledge(name, recipe)
            manifest = _read_knowledge_manifest(dataset, name)
            destination = package_dir / "references" / "knowledge" / name
            _copy_tree(dataset, destination, f"knowledge dataset '{name}'")
            entries.append(
                {
                    "name": name,
                    "version": manifest["version"],
                    "sha256": _tree_hash(destination),
                    "sensitivity": manifest["sensitivity"],
                    "license": manifest["license"],
                }
            )
            highest = max(highest, SENSITIVITY_RANK[manifest["sensitivity"]])
        return entries, SENSITIVITY_BY_RANK[highest]

    def _copy_evals(self, recipe: Recipe, package_dir: Path) -> None:
        if recipe.evals is None:
            return
        if Path(recipe.evals).is_absolute() or "\x00" in recipe.evals:
            raise PackageError("evals must be a relative path inside the recipe directory")
        source = _resolve_inside(
            recipe.root / recipe.evals, recipe.root, "evals directory"
        )
        if not source.is_dir():
            raise PackageError(f"evals directory does not exist: {recipe.evals}")
        cases = sorted(path for path in source.iterdir() if path.is_dir())
        if not cases:
            raise PackageError("evals must contain at least one case")
        _copy_tree(source, package_dir / "references" / "examples", "evals directory")

    def _write_integrations(self, recipe: Recipe, package_dir: Path) -> None:
        """Write HTTP client snippets for bundled servers that expose a router."""
        servers: list[dict[str, Any]] = []
        for local in sorted(recipe.local_mcp_servers, key=lambda item: item.name):
            source = package_dir / local.directory / local.entrypoint
            try:
                text = source.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            if "router = APIRouter(" not in text:
                continue
            servers.append(
                {
                    "name": local.name,
                    "directory": local.directory,
                    "entrypoint": local.entrypoint,
                }
            )
        documents = integration_documents(servers)
        if not documents:
            return
        targets = {
            "workbuddy": "workbuddy.json",
            "codex": "codex.toml",
            "generic": "generic-http.json",
            "readme": "README.md",
        }
        for document in documents:
            filename = targets.get(document["client"])
            if filename is None:
                continue
            path = package_dir / "integrations" / filename
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(document["content"], encoding="utf-8")

    def _write_mcp_json(
        self, recipe: Recipe, servers: list[McpServer], package_dir: Path
    ) -> list[dict[str, Any]]:
        available = {server.name: server for server in servers}
        selected: list[McpServer] = []
        for name in sorted(recipe.mcp_servers):
            server = available.get(name)
            if server is None:
                raise PackageError(f"MCP server '{name}' is not available")
            if server.enabled is not None and not server.enabled:
                raise PackageError(f"MCP server '{name}' is disabled")
            _require_provenance(server)
            selected.append(server)
        entries: list[dict[str, Any]] = []
        mcp_servers: dict[str, Any] = {}
        for server in sorted(selected, key=lambda item: item.name):
            transport = _normalized_transport(server)
            mcp_servers[server.name] = _server_entry(server, transport)
            health_check = server.health_check
            entries.append(
                {
                    "name": server.name,
                    "version": server.version,
                    "source": server.source_url,
                    "license": server.license,
                    "source_type": server.source_type,
                    "transport": transport,
                    "tools": _pipeline_tools(package_dir, server.name),
                    "health_check": (
                        dict(health_check)
                        if isinstance(health_check, dict)
                        else health_check
                    ),
                }
            )

        license_name = recipe.skill_metadata.get("license") or "unknown"
        for local in sorted(recipe.local_mcp_servers, key=lambda item: item.name):
            if local.name in mcp_servers:
                raise PackageError(
                    f"local MCP server '{local.name}' collides with an external MCP server"
                )
            mcp_servers[local.name] = {
                "type": "stdio",
                "command": "python3",
                "args": [f"{local.directory}/{local.entrypoint}"],
                "env": dict(local.env),
            }
            entries.append(
                {
                    "name": local.name,
                    "version": local.version or recipe.version,
                    "source": f"harness:{recipe.name}/{local.directory}",
                    "license": local.license or license_name,
                    "source_type": "generated",
                    "transport": "stdio",
                    "path": local.directory,
                    "description": local.description,
                    "tools": _pipeline_tools(package_dir, local.name),
                    "health_check": (
                        dict(local.health_check)
                        if local.health_check
                        else {"type": "stdio"}
                    ),
                }
            )
        _write_json(package_dir / "mcp.json", {"mcpServers": mcp_servers})
        return entries
