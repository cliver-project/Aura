#!/usr/bin/env python3
"""Static structure and consistency checker for exported skill packages.

The checker validates a package root that already has the skill-directory
layout: ``SKILL.md``, ``mcp.json``, ``scripts/``, ``references/`` and
``assets/``. It proves the package is structurally complete and internally
consistent without executing any workflow step.

This script ships inside the skill package and must run inside an enterprise
agent without Aura installed, so it uses the Python 3.10+ standard library
only. It imports its sibling ``validate`` and ``package_lib`` modules from its
own directory, which works when it is invoked by absolute path from any
working directory.

Usage::

    python scripts/check_package.py --root .

Exit codes: 0 valid, 1 invalid package, 2 internal error. Exactly one JSON
object is written to stdout.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from package_lib import (  # noqa: E402
    EXTRACTION_CAPABILITY,
    EXTRACTION_SCHEMA,
    SCRIPT_ARGUMENTS,
    load_json,
)
from validate import SchemaError, load_schema, validate_instance  # noqa: E402

DRAFT_2020_12 = "https://json-schema.org/draft/2020-12/schema"
EXECUTORS = frozenset({"agent", "tool", "script", "validator"})
ON_INVALID_POLICIES = frozenset({"stop", "retry_once", "retry_once_then_review", "review"})
MCP_TRANSPORTS = frozenset({"stdio", "streamable-http"})
MCP_ENTRY_KEYS = frozenset({"type", "command", "args", "env", "url", "headers"})
SENSITIVITY_LEVELS = frozenset({"public", "internal", "confidential"})
CONTRACT_KEYS = ("$schema", "$id", "title", "schema_version", "description")
SOURCE_SUFFIXES = frozenset(
    {
        ".txt",
        ".md",
        ".text",
        ".pdf",
        ".png",
        ".jpg",
        ".jpeg",
        ".webp",
        ".tif",
        ".tiff",
        ".bmp",
        ".gif",
    }
)
SECRET_MARKERS = ("KEY", "TOKEN", "SECRET", "PASSWORD", "AUTH")
PLACEHOLDER = re.compile(r"\$\{[^}]+\}")
REFERENCE = re.compile(r"\$\{([^}]+)\}")
STEP_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
PACKAGE_PATH_PREFIXES = ("references/", "scripts/", "assets/")
# A parsed JSON ``null`` is a valid document, so parse failures need their own
# marker that callers cannot confuse with a successfully read value.
_UNREADABLE = object()
REQUIRED_FILES = (
    "SKILL.md",
    "mcp.json",
    "references/pipeline.json",
    "references/provenance.json",
    "references/integration.md",
    "references/contracts/step-result.schema.json",
    "scripts/validate.py",
    "scripts/check_package.py",
    "scripts/package_lib.py",
    "scripts/normalize_source.py",
    "scripts/run_evals.py",
)


def _is_non_empty_string(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _iter_strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _iter_strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _iter_strings(item)


def _iter_refs(value: Any) -> Iterator[str]:
    if isinstance(value, dict):
        for key, item in value.items():
            if key == "$ref" and isinstance(item, str):
                yield item
            else:
                yield from _iter_refs(item)
    elif isinstance(value, list):
        for item in value:
            yield from _iter_refs(item)


def _parse_front_matter(text: str) -> tuple[dict[str, str], str | None]:
    """Parse the minimal ``key: value`` front matter defined by the skill spec."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, "the file must start with a '---' front matter block"
    fields: dict[str, str] = {}
    for number, line in enumerate(lines[1:], start=2):
        stripped = line.strip()
        if stripped == "---":
            return fields, None
        if not stripped:
            continue
        key, separator, value = line.partition(":")
        key = key.strip()
        value = value.strip()
        if not separator or not key:
            return {}, f"front matter line {number} must be 'key: value'"
        if key in fields:
            return {}, f"front matter key '{key}' is duplicated"
        fields[key] = value
    return {}, "the front matter block is not closed with '---'"


class PackageChecker:
    """Collect every structural problem in one package root."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.errors: list[str] = []
        self.warnings: list[str] = []
        self.skill_name = root.name
        self.skill_text: str | None = None
        self.mcp_servers: dict[str, Any] | None = None
        self.pipeline: dict[str, Any] | None = None
        self.input_names: list[str] = []
        self.step_ids: list[str] = []
        self.step_schemas: dict[str, Path] = {}
        self.example_count = 0

    # -- shared helpers -------------------------------------------------

    def error(self, message: str) -> None:
        self.errors.append(message)

    def relative(self, path: Path) -> str:
        return path.relative_to(self.root).as_posix()

    def read_json(self, path: Path) -> Any:
        try:
            return load_json(path)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            self.error(f"{self.relative(path)}: cannot read JSON: {exc}")
            return _UNREADABLE

    def read_object(self, path: Path) -> dict[str, Any] | None:
        """Read a required JSON document that must parse to an object."""
        data = self.read_json(path)
        if data is _UNREADABLE:
            return None
        if not isinstance(data, dict):
            self.error(f"{self.relative(path)} must be a JSON object")
            return None
        return data

    def resolve_resource(self, value: str, context: str) -> Path | None:
        """Resolve a package-relative path, rejecting absolute and escaping paths."""
        if PLACEHOLDER.search(value):
            return None
        relative_to_package = Path(value)
        if relative_to_package.is_absolute() or "://" in value or value.startswith("~"):
            self.error(f"{context}: '{value}' must be a package-relative path")
            return None
        resolved = (self.root / relative_to_package).resolve()
        if not resolved.is_relative_to(self.root):
            self.error(f"{context}: '{value}' escapes the package root")
            return None
        return resolved

    # -- top-level checks ----------------------------------------------

    def run(self) -> dict[str, Any]:
        if not self.check_root():
            return self.report()
        self.check_required_files()
        self.check_skill()
        self.check_mcp()
        self.check_pipeline()
        self.check_knowledge()
        self.check_provenance()
        self.check_contracts()
        self.check_examples()
        return self.report()

    def check_root(self) -> bool:
        if not self.root.exists():
            self.error(f"package root does not exist: {self.root}")
            return False
        if not self.root.is_dir():
            self.error(f"package root is not a directory: {self.root}")
            return False
        return True

    def check_required_files(self) -> None:
        for relative in REQUIRED_FILES:
            if not (self.root / relative).is_file():
                self.error(f"missing required file: {relative}")
        expected = sorted((self.root / "references/examples").glob("*/expected.*.json"))
        if not expected:
            self.error("missing required file: references/examples/*/expected.*.json")

    def check_skill(self) -> None:
        path = self.root / "SKILL.md"
        if not path.is_file():
            return
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            self.error(f"SKILL.md: cannot read file: {exc}")
            return
        self.skill_text = text
        fields, problem = _parse_front_matter(text)
        if problem is not None:
            self.error(f"SKILL.md: {problem}")
            return
        for key in sorted({"name", "description"} - set(fields)):
            self.error(f"SKILL.md front matter is missing '{key}'")
        for key in sorted(set(fields) - {"name", "description"}):
            self.error(f"SKILL.md front matter has unsupported key '{key}'")
        name = fields.get("name", "")
        if not name:
            self.error("SKILL.md front matter 'name' must not be empty")
        elif name != self.skill_name:
            self.error(
                "SKILL.md front matter 'name' must equal the package directory name "
                f"'{self.skill_name}' (got '{name}')"
            )
        if not fields.get("description", ""):
            self.error("SKILL.md front matter 'description' must not be empty")

    # -- mcp.json -------------------------------------------------------

    def check_mcp(self) -> None:
        path = self.root / "mcp.json"
        if not path.is_file():
            return
        data = self.read_object(path)
        if data is None:
            return
        for key in sorted(set(data) - {"mcpServers"}):
            self.error(f"mcp.json has unsupported top-level key '{key}'")
        servers = data.get("mcpServers")
        if not isinstance(servers, dict):
            self.error("mcp.json must contain an 'mcpServers' object")
            return
        self.mcp_servers = servers
        for name, entry in servers.items():
            self.check_mcp_entry(name, entry)

    def check_mcp_entry(self, name: str, entry: Any) -> None:
        if not isinstance(entry, dict):
            self.error(f"mcp.json server '{name}' must be a JSON object")
            return
        for key in sorted(set(entry) - MCP_ENTRY_KEYS):
            self.error(f"mcp.json server '{name}' has unsupported key '{key}'")
        transport = entry.get("type")
        if transport == "sse":
            self.error(f"mcp.json server '{name}' uses SSE, which is not supported")
        elif transport not in MCP_TRANSPORTS:
            self.error(f"mcp.json server '{name}' type must be 'stdio' or 'streamable-http'")
        elif transport == "stdio":
            if not _is_non_empty_string(entry.get("command")):
                self.error(f"mcp.json server '{name}' is stdio but has no command")
        elif not _is_non_empty_string(entry.get("url")):
            self.error(f"mcp.json server '{name}' is streamable-http but has no url")
        args = entry.get("args")
        if args is not None and (
            not isinstance(args, list) or not all(isinstance(arg, str) for arg in args)
        ):
            self.error(f"mcp.json server '{name}' args must be an array of strings")
        for section in ("env", "headers"):
            values = entry.get(section)
            if values is None:
                continue
            if not isinstance(values, dict) or not all(
                isinstance(key, str) and isinstance(value, str) for key, value in values.items()
            ):
                self.error(f"mcp.json server '{name}' {section} must map strings to strings")
                continue
            self.check_mcp_secrets(name, section, values)

    def check_mcp_secrets(self, name: str, section: str, values: dict[str, str]) -> None:
        for key, value in values.items():
            marked = any(marker in key.upper() for marker in SECRET_MARKERS)
            if marked and value and not PLACEHOLDER.search(value):
                self.error(
                    f"mcp.json server '{name}' {section} value for '{key}' "
                    "must use a ${...} placeholder instead of a literal secret"
                )

    # -- references/pipeline.json --------------------------------------

    def check_pipeline(self) -> None:
        path = self.root / "references/pipeline.json"
        if not path.is_file():
            return
        data = self.read_object(path)
        if data is None:
            return
        self.pipeline = data
        if not _is_non_empty_string(data.get("schema_version")):
            self.error("references/pipeline.json is missing 'schema_version'")
        if data.get("name") != self.skill_name:
            self.error(
                f"references/pipeline.json 'name' must equal the skill name '{self.skill_name}'"
            )
        inputs = data.get("inputs")
        if not isinstance(inputs, dict) or not inputs:
            self.error("references/pipeline.json must declare non-empty 'inputs'")
            inputs = {}
        else:
            self.input_names = list(inputs)
            for name, spec in inputs.items():
                if not isinstance(spec, dict) or not _is_non_empty_string(spec.get("schema")):
                    self.error(
                        f"references/pipeline.json input '{name}' must declare a 'schema'"
                    )
            if "product" not in inputs:
                self.error(
                    "references/pipeline.json must declare the packaged eval "
                    "runner's 'product' input"
                )
        capabilities = data.get("capabilities")
        if not isinstance(capabilities, dict) or not capabilities:
            self.error("references/pipeline.json must declare non-empty 'capabilities'")
            capabilities = {}
        else:
            self.check_capabilities(capabilities)
        steps = data.get("steps")
        if not isinstance(steps, list) or not steps:
            self.error("references/pipeline.json must declare non-empty 'steps'")
            steps = []
        self.check_steps(steps, capabilities)
        self.check_runner_interface(steps)
        self.check_placeholders(
            "references/pipeline.json", data.get("inputs"), None, self.step_ids
        )
        self.check_placeholders(
            "references/pipeline.json", data.get("capabilities"), None, self.step_ids
        )
        self.check_pipeline_paths(data)

    def check_capabilities(self, capabilities: dict[str, Any]) -> None:
        for name, capability in capabilities.items():
            if not isinstance(capability, dict):
                self.error(f"capability '{name}' must be a JSON object")
                continue
            if not _is_non_empty_string(capability.get("server")):
                self.error(f"capability '{name}' must name a 'server'")
            if not _is_non_empty_string(capability.get("tool")):
                self.error(f"capability '{name}' must name a 'tool'")
            if "then" in capability and not _is_non_empty_string(capability.get("then")):
                self.error(f"capability '{name}' 'then' must be a non-empty string")

    def check_steps(self, steps: list[Any], capabilities: dict[str, Any]) -> None:
        all_ids: list[str] = []
        for step in steps:
            if (
                isinstance(step, dict)
                and _is_non_empty_string(step.get("id"))
                and step["id"] not in all_ids
            ):
                all_ids.append(step["id"])
        seen: list[str] = []
        for index, step in enumerate(steps):
            if not isinstance(step, dict):
                self.error(f"pipeline step at index {index} must be a JSON object")
                continue
            step_id = step.get("id")
            if not _is_non_empty_string(step_id):
                self.error(f"pipeline step at index {index} must have a non-empty 'id'")
                continue
            if STEP_ID.fullmatch(step_id) is None:
                self.error(
                    f"pipeline step '{step_id}' has an invalid step id; "
                    "use letters, digits, '_' or '-'"
                )
                continue
            if step_id in seen:
                self.error(f"pipeline step id '{step_id}' is duplicated")
                continue
            self.check_step(step_id, step, seen, all_ids, capabilities)
            seen.append(step_id)
            self.step_ids.append(step_id)
        if self.skill_text is not None:
            for step_id in self.step_ids:
                if step_id not in self.skill_text:
                    self.error(f"pipeline step id '{step_id}' is not mentioned in SKILL.md")

    def check_runner_interface(self, steps: list[Any]) -> None:
        """Enforce the fixed interface of the packaged golden-case runner."""
        tool_steps = [
            step
            for step in steps
            if isinstance(step, dict) and step.get("executor") == "tool"
        ]
        if len(tool_steps) != 1:
            self.error(
                "references/pipeline.json must declare exactly one 'tool' step "
                "for the packaged eval runner"
            )
        extraction_steps = [
            step
            for step in tool_steps
            if isinstance(step.get("output"), dict)
            and step["output"].get("schema") == EXTRACTION_SCHEMA
        ]
        if len(extraction_steps) != 1:
            self.error(
                "references/pipeline.json must declare exactly one tool step "
                f"with output schema '{EXTRACTION_SCHEMA}'"
            )

    def check_step(
        self,
        step_id: str,
        step: dict[str, Any],
        earlier: list[str],
        all_ids: list[str],
        capabilities: dict[str, Any],
    ) -> None:
        executor = step.get("executor")
        if executor not in EXECUTORS:
            self.error(f"pipeline step '{step_id}' has unsupported executor '{executor}'")
        if not isinstance(step.get("input"), dict):
            self.error(f"pipeline step '{step_id}' must declare an 'input' object")
        output = step.get("output")
        if not isinstance(output, dict):
            self.error(f"pipeline step '{step_id}' must declare an 'output' object")
        else:
            self.check_step_output(step_id, output)
        if "review_gate" in step and not isinstance(step["review_gate"], bool):
            self.error(f"pipeline step '{step_id}' 'review_gate' must be a boolean")
        if executor == "tool":
            self.check_tool_step(step_id, step, capabilities)
        elif executor == "script":
            self.check_script_step(step_id, step)
        self.check_placeholders(f"pipeline step '{step_id}'", step, earlier, all_ids)

    def check_step_output(self, step_id: str, output: dict[str, Any]) -> None:
        schema = output.get("schema")
        if not _is_non_empty_string(schema):
            self.error(f"pipeline step '{step_id}' output must declare a 'schema'")
        else:
            schema_path = self.resolve_resource(
                schema, f"pipeline step '{step_id}' output schema"
            )
            if schema_path is not None:
                if not schema_path.is_file():
                    self.error(
                        f"pipeline step '{step_id}' output schema '{schema}' does not exist"
                    )
                else:
                    self.step_schemas[step_id] = schema_path
                    try:
                        load_schema(schema_path)
                    except SchemaError as exc:
                        self.error(
                            f"pipeline step '{step_id}' output schema '{schema}': {exc}"
                        )
        on_invalid = output.get("on_invalid")
        if on_invalid not in ON_INVALID_POLICIES:
            self.error(
                f"pipeline step '{step_id}' has invalid 'on_invalid' policy '{on_invalid}'"
            )

    def check_tool_step(
        self, step_id: str, step: dict[str, Any], capabilities: dict[str, Any]
    ) -> None:
        capability_name = step.get("capability")
        if not _is_non_empty_string(capability_name):
            self.error(f"pipeline tool step '{step_id}' must name a 'capability'")
            return
        if capability_name != EXTRACTION_CAPABILITY:
            self.error(
                f"pipeline tool step '{step_id}' capability '{capability_name}' "
                "is not supported by the packaged eval runner"
            )
        input_value = step.get("input")
        if isinstance(input_value, dict) and not isinstance(
            input_value.get("uri"), str
        ):
            self.error(
                f"pipeline tool step '{step_id}' input must declare 'uri' "
                "for the packaged eval runner"
            )
        capability = capabilities.get(capability_name)
        if not isinstance(capability, dict):
            self.error(
                f"pipeline tool step '{step_id}' uses unknown capability '{capability_name}'"
            )
            return
        server = capability.get("server")
        if (
            self.mcp_servers is not None
            and _is_non_empty_string(server)
            and server not in self.mcp_servers
        ):
            self.error(
                f"pipeline tool step '{step_id}' capability '{capability_name}' "
                f"uses server '{server}' which is not defined in mcp.json"
            )

    def check_script_step(self, step_id: str, step: dict[str, Any]) -> None:
        script = step.get("script")
        if not _is_non_empty_string(script):
            self.error(f"pipeline script step '{step_id}' must name a 'script'")
            return
        script_path = self.resolve_resource(script, f"pipeline script step '{step_id}'")
        if script_path is not None and not script_path.is_file():
            self.error(f"pipeline script step '{step_id}' script '{script}' does not exist")
        mapping = SCRIPT_ARGUMENTS.get(script)
        if mapping is None:
            self.error(
                f"pipeline script step '{step_id}' script '{script}' has no "
                "packaged eval runner mapping"
            )
            return
        input_value = step.get("input")
        if isinstance(input_value, dict):
            expected_keys = set(mapping)
            declared_keys = set(input_value)
            if declared_keys != expected_keys:
                missing = ", ".join(sorted(expected_keys - declared_keys)) or "none"
                unexpected = ", ".join(sorted(declared_keys - expected_keys)) or "none"
                self.error(
                    f"pipeline script step '{step_id}' input keys must be exactly "
                    f"{', '.join(sorted(expected_keys))} for the packaged eval "
                    f"runner (missing: {missing}; unexpected: {unexpected})"
                )

    def check_placeholders(
        self, location: str, value: Any, earlier: list[str] | None, all_ids: list[str]
    ) -> None:
        for text in _iter_strings(value):
            for match in REFERENCE.finditer(text):
                expression = match.group(1)
                parts = expression.split(".")
                if parts[0] == "inputs":
                    name = parts[1] if len(parts) > 1 else ""
                    if name not in self.input_names:
                        self.error(
                            f"{location} references unknown input '${{{expression}}}'"
                        )
                elif parts[0] == "steps":
                    if len(parts) < 3 or parts[2] != "output":
                        self.error(
                            f"{location} reference '${{{expression}}}' must use "
                            "'<step>.output'"
                        )
                    name = parts[1] if len(parts) > 1 else ""
                    if name not in all_ids:
                        self.error(
                            f"{location} references unknown step '{name}'"
                        )
                    elif earlier is not None and name not in earlier:
                        self.error(
                            f"{location} references later step '{name}'"
                        )

    def check_pipeline_paths(self, data: dict[str, Any]) -> None:
        sources = [data.get("inputs"), data.get("target")]
        steps = data.get("steps")
        if isinstance(steps, list):
            sources.extend(step.get("input") for step in steps if isinstance(step, dict))
        for source in sources:
            for value in _iter_strings(source):
                if not value.startswith(PACKAGE_PATH_PREFIXES) or PLACEHOLDER.search(value):
                    continue
                resolved = self.resolve_resource(value, "references/pipeline.json")
                if resolved is not None and not resolved.exists():
                    self.error(f"references/pipeline.json path '{value}' does not exist")

    # -- knowledge, provenance, contracts ------------------------------

    def check_knowledge(self) -> None:
        knowledge_dir = self.root / "references/knowledge"
        if not knowledge_dir.is_dir():
            return
        for dataset in sorted(path for path in knowledge_dir.iterdir() if path.is_dir()):
            manifest = dataset / "manifest.json"
            if not manifest.is_file():
                self.error(
                    f"{self.relative(dataset)}: knowledge dataset is missing manifest.json"
                )
                continue
            relative = self.relative(manifest)
            data = self.read_object(manifest)
            if data is None:
                continue
            if not _is_non_empty_string(data.get("schema_version")):
                self.error(f"{relative}: missing 'schema_version'")
            if data.get("name") != dataset.name:
                self.error(
                    f"{relative}: 'name' must equal the dataset directory name "
                    f"'{dataset.name}' (got '{data.get('name')}')"
                )
            if data.get("version") in (None, ""):
                self.error(f"{relative}: missing 'version'")
            if data.get("sensitivity") not in SENSITIVITY_LEVELS:
                self.error(
                    f"{relative}: 'sensitivity' must be one of public, internal, confidential"
                )
            if not _is_non_empty_string(data.get("license")):
                self.error(f"{relative}: missing 'license'")

    def check_provenance(self) -> None:
        path = self.root / "references/provenance.json"
        if not path.is_file():
            return
        data = self.read_object(path)
        if data is None:
            return
        if not _is_non_empty_string(data.get("schema_version")):
            self.error("references/provenance.json is missing 'schema_version'")
        package = data.get("package")
        if not isinstance(package, dict):
            self.error("references/provenance.json must declare a 'package' object")
        else:
            for key in ("name", "version"):
                if not _is_non_empty_string(package.get(key)):
                    self.error(f"references/provenance.json is missing 'package.{key}'")
            if "created_at" in package:
                self.error(
                    "references/provenance.json must not contain 'package.created_at'"
                )
        for section in ("skills", "mcp", "knowledge", "contracts"):
            entries = data.get(section)
            if not isinstance(entries, list) or not entries:
                self.error(
                    f"references/provenance.json must declare a non-empty '{section}' array"
                )
                continue
            if not all(isinstance(entry, dict) for entry in entries):
                self.error(
                    f"references/provenance.json '{section}' entries must be JSON objects"
                )
        skills = data.get("skills")
        if isinstance(skills, list) and skills and isinstance(skills[0], dict):
            name = skills[0].get("name")
            if name != self.skill_name:
                self.error(
                    "references/provenance.json 'skills[0].name' must equal the skill "
                    f"name '{self.skill_name}' (got '{name}')"
                )

    def check_contracts(self) -> None:
        contracts_dir = self.root / "references/contracts"
        if not contracts_dir.is_dir():
            return
        for path in sorted(contracts_dir.glob("*.schema.json")):
            relative = self.relative(path)
            data = self.read_object(path)
            if data is None:
                continue
            for key in CONTRACT_KEYS:
                if not _is_non_empty_string(data.get(key)):
                    self.error(f"{relative}: missing or empty '{key}'")
            if data.get("$schema") != DRAFT_2020_12:
                self.error(f"{relative}: '$schema' must be '{DRAFT_2020_12}'")
            try:
                load_schema(path)
            except SchemaError as exc:
                self.error(f"{relative}: {exc}")
            for reference in _iter_refs(data):
                self.check_contract_ref(relative, path, reference)

    def check_contract_ref(self, relative: str, path: Path, reference: str) -> None:
        if reference.startswith("#"):
            return
        file_part = reference.partition("#")[0]
        if not file_part:
            return
        if (
            "://" in file_part
            or Path(file_part).is_absolute()
            or file_part.startswith("~")
            or "\\" in file_part
        ):
            self.error(f"{relative}: $ref '{reference}' must be package-relative")
            return
        target = (path.parent / file_part).resolve()
        if not target.is_relative_to(self.root):
            self.error(f"{relative}: $ref '{reference}' escapes the package root")
        elif not target.is_file():
            self.error(f"{relative}: $ref '{reference}' does not exist")

    # -- examples -------------------------------------------------------

    def check_examples(self) -> None:
        examples_dir = self.root / "references/examples"
        if not examples_dir.is_dir():
            return
        cases = sorted(path for path in examples_dir.iterdir() if path.is_dir())
        self.example_count = len(cases)
        product_schema = self.product_schema()
        required_expected = self.required_expected_steps()
        for case in cases:
            self.check_example_case(case, product_schema, required_expected)

    def required_expected_steps(self) -> list[str]:
        """Replay-delegated steps and the final step need a golden output."""
        steps = self.pipeline.get("steps") if isinstance(self.pipeline, dict) else None
        if not isinstance(steps, list) or not steps:
            return []
        required: list[str] = []
        for step in steps:
            if (
                isinstance(step, dict)
                and step.get("executor") in {"agent", "validator"}
                and _is_non_empty_string(step.get("id"))
            ):
                required.append(step["id"])
        last = steps[-1]
        if (
            isinstance(last, dict)
            and _is_non_empty_string(last.get("id"))
            and last["id"] not in required
        ):
            required.append(last["id"])
        return required

    def product_schema(self) -> Path | None:
        inputs = self.pipeline.get("inputs") if isinstance(self.pipeline, dict) else None
        if not isinstance(inputs, dict):
            return None
        spec = inputs.get("product")
        if not isinstance(spec, dict):
            return None
        schema = spec.get("schema")
        if not _is_non_empty_string(schema):
            return None
        path = (self.root / schema).resolve()
        if not path.is_relative_to(self.root) or not path.is_file():
            return None
        return path

    def check_example_case(
        self,
        case: Path,
        product_schema: Path | None,
        required_expected: list[str],
    ) -> None:
        relative_case = self.relative(case)
        input_path = case / "input.json"
        if not input_path.is_file():
            self.error(f"{relative_case}/input.json is missing")
        else:
            data = self.read_object(input_path)
            if data is not None:
                if product_schema is not None:
                    self.validate_json(input_path, data, product_schema, "input")
                self.check_source_uri(input_path, data)
        for step_id in required_expected:
            if not (case / f"expected.{step_id}.json").is_file():
                self.error(
                    f"{relative_case}: missing expected.{step_id}.json for "
                    f"step '{step_id}'"
                )
        for expected in sorted(case.glob("expected.*.json")):
            self.check_expected_file(expected)

    def check_source_uri(self, path: Path, data: dict[str, Any]) -> None:
        relative = self.relative(path)
        source_uri = data.get("source_uri")
        if source_uri is None:
            return
        if not _is_non_empty_string(source_uri):
            self.error(f"{relative}: 'source_uri' must be a non-empty string")
            return
        if (
            "://" in source_uri
            or Path(source_uri).is_absolute()
            or source_uri.startswith("~")
        ):
            self.error(f"{relative}: 'source_uri' must be a package-relative file path")
            return
        target = (self.root / source_uri).resolve()
        if not target.is_relative_to(self.root):
            self.error(f"{relative}: 'source_uri' escapes the package root")
        elif not target.is_file():
            self.error(f"{relative}: 'source_uri' does not resolve to a file")
        elif target.suffix.lower() not in SOURCE_SUFFIXES:
            self.error(
                f"{relative}: 'source_uri' has unsupported suffix "
                f"'{target.suffix.lower() or '(none)'}'"
            )

    def check_expected_file(self, path: Path) -> None:
        relative = self.relative(path)
        step_id = path.name[len("expected.") : -len(".json")]
        if step_id not in self.step_ids:
            self.error(
                f"{relative}: step '{step_id}' is not defined in references/pipeline.json"
            )
        data = self.read_object(path)
        if data is None:
            return
        envelope_path = self.root / "references/contracts/step-result.schema.json"
        if envelope_path.is_file():
            try:
                envelope_schema = load_schema(envelope_path)
            except SchemaError:
                envelope_schema = None
            if envelope_schema is not None:
                try:
                    envelope_errors = validate_instance(
                        data, envelope_schema, envelope_path
                    )
                except SchemaError as exc:
                    self.error(f"{relative}: envelope schema: {exc}")
                else:
                    for error in envelope_errors:
                        self.error(
                            f"{relative}: envelope {error['path']}: {error['message']}"
                        )
        status = data.get("status")
        error_value = data.get("error")
        if status == "failed" and not isinstance(error_value, dict):
            self.error(f"{relative}: a failed envelope must carry a structured error")
        elif status != "failed" and error_value is not None:
            self.error(f"{relative}: error must be null unless status is 'failed'")
        if data.get("skill") != self.skill_name:
            self.error(
                f"{relative}: skill must be '{self.skill_name}' "
                f"(got '{data.get('skill')}')"
            )
        steps = self.pipeline.get("steps") if isinstance(self.pipeline, dict) else None
        final_id = None
        if isinstance(steps, list) and steps and isinstance(steps[-1], dict):
            final_id = steps[-1].get("id")
        if status == "failed":
            self.error(
                f"{relative}: expected golden outputs must not record a failed step"
            )
        elif status == "needs_review" and step_id != final_id:
            self.error(
                f"{relative}: only the final step may record needs_review"
            )
        if data.get("step") != step_id:
            self.error(f"{relative}: step must be '{step_id}' (got '{data.get('step')}')")
        step_schema = self.step_schemas.get(step_id)
        if step_schema is not None and "data" in data:
            try:
                schema = load_schema(step_schema)
            except SchemaError:
                return
            try:
                data_errors = validate_instance(data["data"], schema, step_schema)
            except SchemaError as exc:
                self.error(f"{relative}: data schema: {exc}")
            else:
                for error in data_errors:
                    self.error(f"{relative}: data {error['path']}: {error['message']}")

    def validate_json(
        self, path: Path, instance: Any, schema_path: Path, label: str
    ) -> None:
        try:
            schema = load_schema(schema_path)
        except SchemaError:
            return
        try:
            errors = validate_instance(instance, schema, schema_path)
        except SchemaError as exc:
            self.error(f"{self.relative(path)} ({label}) schema error: {exc}")
            return
        for error in errors:
            self.error(
                f"{self.relative(path)} ({label}): {error['path']}: {error['message']}"
            )

    # -- report ---------------------------------------------------------

    def report(self) -> dict[str, Any]:
        errors = list(dict.fromkeys(self.errors))
        if errors:
            return {"valid": False, "errors": errors}
        return {
            "valid": True,
            "skill": self.skill_name,
            "steps": len(self.step_ids),
            "examples": self.example_count,
            "warnings": self.warnings,
        }


def _emit(payload: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate the structure and internal consistency of one skill package."
    )
    parser.add_argument("--root", required=True, help="Skill package root directory")
    args = parser.parse_args(argv)
    try:
        report = PackageChecker(Path(args.root).resolve()).run()
    except Exception as exc:  # noqa: BLE001 - any unexpected failure is an internal error
        _emit({"valid": False, "error": f"{type(exc).__name__}: {exc}"})
        return 2
    _emit(report)
    return 0 if report["valid"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
