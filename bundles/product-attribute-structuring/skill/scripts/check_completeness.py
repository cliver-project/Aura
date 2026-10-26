#!/usr/bin/env python3
"""Check extracted attributes against a product type's required attributes.

This script is the ``check_completeness`` step of the product-attribute-
structuring skill. It reads the product type from the category payload, looks
the type up in the taxonomy, and reports every missing required attribute in
taxonomy order.

This script ships inside the skill package and must run inside an enterprise
agent without Aura installed, so it uses the Python 3.10+ standard library
only. It imports its sibling ``package_lib`` module from its own directory,
which works when it is launched by absolute path from any working directory.

Usage::

    python scripts/check_completeness.py --input attributes.json \\
        --category category.json --taxonomy taxonomy.json --output complete.json

Exit codes: 0 success, 1 failed step. Exactly one envelope is written to
``--output``.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from package_lib import envelope, read_payload, write_json  # noqa: E402

STEP = "check_completeness"


class ScriptError(Exception):
    """A failure that must be reported as a structured failed envelope."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _load_object(path: Path, code: str) -> dict[str, Any]:
    try:
        payload = read_payload(path)
    except (OSError, ValueError) as exc:
        raise ScriptError(code, f"Cannot read {path}: {exc}") from exc
    if not isinstance(payload, dict):
        raise ScriptError(code, f"{path} must contain a JSON object")
    return payload


def build_output(args: argparse.Namespace) -> dict[str, Any]:
    """Compare the attribute keys with the taxonomy's required attributes."""
    attributes_payload = _load_object(Path(args.input), "invalid_input")
    category = _load_object(Path(args.category), "invalid_category")
    taxonomy = _load_object(Path(args.taxonomy), "invalid_taxonomy")

    attributes = attributes_payload.get("attributes")
    if not isinstance(attributes, dict):
        raise ScriptError("invalid_input", "Input must include an attributes object")

    product_type = category.get("product_type")
    if not isinstance(product_type, str) or not product_type.strip():
        raise ScriptError("unknown_product_type", "Category input has no product_type")

    product_types = taxonomy.get("product_types")
    if not isinstance(product_types, list):
        raise ScriptError("invalid_taxonomy", "Taxonomy must include a product_types array")
    product_type_entry = next(
        (
            candidate
            for candidate in product_types
            if isinstance(candidate, dict) and candidate.get("id") == product_type
        ),
        None,
    )
    if product_type_entry is None:
        raise ScriptError(
            "unknown_product_type",
            f"Product type {product_type!r} is not present in the taxonomy",
        )

    required = product_type_entry.get("required_attributes")
    if not isinstance(required, list) or any(not isinstance(key, str) for key in required):
        raise ScriptError(
            "invalid_taxonomy",
            f"Product type {product_type!r} must declare required_attributes as strings",
        )

    missing_required = [key for key in required if key not in attributes]
    return {
        "product_type": product_type,
        "complete": not missing_required,
        "missing_required": missing_required,
        "warnings": [],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Check extracted attributes against the taxonomy requirements."
    )
    parser.add_argument("--input", required=True, help="Product attributes payload")
    parser.add_argument("--category", required=True, help="Category mapping payload")
    parser.add_argument("--taxonomy", required=True, help="Taxonomy JSON path")
    parser.add_argument("--output", required=True, help="Step-result envelope output path")
    args = parser.parse_args(argv)

    try:
        data = build_output(args)
    except ScriptError as exc:
        write_json(
            args.output,
            envelope(
                STEP,
                {},
                status="failed",
                error={"code": exc.code, "message": exc.message},
            ),
        )
        return 1
    write_json(args.output, envelope(STEP, data))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
