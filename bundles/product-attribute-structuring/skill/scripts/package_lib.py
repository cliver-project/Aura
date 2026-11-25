#!/usr/bin/env python3
"""Shared helpers for the product-attribute-structuring skill package.

This module is exported with the skill and must run inside an enterprise agent
without Aura installed. It therefore uses the Python 3.10+ standard library
only. Every package script imports it from its own directory, which works when
a script is launched by path with ``sys.executable``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

SKILL = "product-attribute-structuring"
ENVELOPE_VERSION = "1.0"
EXTRACTION_CAPABILITY = "document.extract_text"
EXTRACTION_SCHEMA = "references/contracts/ocr-text.schema.json"
# The packaged eval runner executes only these deterministic scripts. Each
# maps the pipeline input key to the script's command-line flag.
SCRIPT_ARGUMENTS = {
    "scripts/normalize_units.py": {
        "attributes": "--input",
        "vocabulary": "--vocabulary",
    },
    "scripts/check_completeness.py": {
        "attributes": "--input",
        "category": "--category",
        "taxonomy": "--taxonomy",
    },
    "scripts/rules.py": {
        "attributes": "--input",
        "category": "--category",
        "rules": "--rules",
    },
    "scripts/compose_record.py": {
        "attributes": "--attributes",
        "category": "--category",
        "completeness": "--completeness",
        "compliance": "--compliance",
    },
}
ENVELOPE_KEYS = (
    "schema_version",
    "skill",
    "step",
    "status",
    "data",
    "artifacts",
    "evidence",
    "warnings",
    "error",
)


def envelope(
    step: str,
    data: Any,
    *,
    status: str = "ok",
    artifacts: list[dict[str, Any]] | None = None,
    evidence: list[dict[str, Any]] | None = None,
    warnings: list[str] | None = None,
    error: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return a step-result envelope with the spec's key order and defaults."""
    return {
        "schema_version": ENVELOPE_VERSION,
        "skill": SKILL,
        "step": step,
        "status": status,
        "data": data,
        "artifacts": [] if artifacts is None else artifacts,
        "evidence": [] if evidence is None else evidence,
        "warnings": [] if warnings is None else warnings,
        "error": error,
    }


def is_envelope(value: Any) -> bool:
    """Return True when *value* has every member of a step-result envelope."""
    return isinstance(value, dict) and all(key in value for key in ENVELOPE_KEYS)


def load_json(path: str | Path) -> Any:
    """Read and parse one UTF-8 JSON file."""
    with Path(path).open("r", encoding="utf-8") as handle:
        return json.load(handle)


def write_json(path: str | Path, value: Any) -> None:
    """Write one JSON document, indented, UTF-8, and newline terminated."""
    text = json.dumps(value, ensure_ascii=False, indent=2) + "\n"
    Path(path).write_text(text, encoding="utf-8")


def read_envelope(path: str | Path) -> dict[str, Any]:
    """Read a step-result envelope, rejecting any object that is not one."""
    value = load_json(path)
    if not is_envelope(value):
        raise ValueError(f"{path} is not a step-result envelope")
    return value


def read_payload(path: str | Path) -> dict[str, Any]:
    """Return a workflow payload from either an envelope or already-unwrapped data."""
    value = load_json(path)
    if is_envelope(value):
        return value["data"]
    return value
