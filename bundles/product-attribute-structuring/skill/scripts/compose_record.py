#!/usr/bin/env python3
"""Compose the final product record from the Flow B step outputs.

This script is the ``compose_record`` step of the product-attribute-
structuring skill. It reads the attributes, category, completeness, and
compliance payloads, copies them without inventing data, and decides whether
a human must review the record before it is used.

This script ships inside the skill package and must run inside an enterprise
agent without Aura installed, so it uses the Python 3.10+ standard library
only. It imports its sibling ``package_lib`` module from its own directory,
which works when it is launched by absolute path from any working directory.

Usage::

    python scripts/compose_record.py --attributes attributes.json \\
        --category category.json --completeness complete.json \\
        --compliance compliance.json --output record.json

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

STEP = "compose_record"
RECORD_VERSION = "1.0"
COMPLIANCE_STATUSES = ("pass", "warning", "block")
REVIEW_CONFIDENCE = 0.6


class ScriptError(Exception):
    """A failure that must be reported as a structured failed envelope."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _load_object(name: str, path: Path) -> dict[str, Any]:
    try:
        payload = read_payload(path)
    except (OSError, ValueError) as exc:
        raise ScriptError("invalid_input", f"Cannot read {name} input {path}: {exc}") from exc
    if not isinstance(payload, dict):
        raise ScriptError("invalid_input", f"{name} input {path} must be a JSON object")
    return payload


def _confidence(value: Any, label: str) -> float:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise ScriptError("invalid_input", f"{label} must declare a numeric confidence")
    return float(value)


def build_output(args: argparse.Namespace) -> tuple[dict[str, Any], str]:
    """Compose the product record and its envelope status."""
    attributes_payload = _load_object("attributes", Path(args.attributes))
    category = _load_object("category", Path(args.category))
    completeness = _load_object("completeness", Path(args.completeness))
    compliance = _load_object("compliance", Path(args.compliance))

    product_id = attributes_payload.get("product_id")
    marketplace = attributes_payload.get("marketplace")
    attributes = attributes_payload.get("attributes")
    if not isinstance(product_id, str) or not product_id.strip():
        raise ScriptError("invalid_input", "Attributes input has no product_id")
    if not isinstance(marketplace, str) or not marketplace.strip():
        raise ScriptError("invalid_input", "Attributes input has no marketplace")
    if not isinstance(attributes, dict):
        raise ScriptError("invalid_input", "Attributes input has no attributes object")

    product_type = category.get("product_type")
    browse_path = category.get("path")
    if not isinstance(product_type, str) or not product_type.strip():
        raise ScriptError("invalid_input", "Category input has no product_type")
    if not isinstance(browse_path, list) or not browse_path:
        raise ScriptError("invalid_input", "Category input has no browse path")
    _confidence(category.get("confidence"), "Category input")

    missing_required = completeness.get("missing_required")
    if not isinstance(missing_required, list) or any(
        not isinstance(key, str) for key in missing_required
    ):
        raise ScriptError(
            "invalid_input", "Completeness input has no missing_required array"
        )

    compliance_status = compliance.get("status")
    if compliance_status not in COMPLIANCE_STATUSES:
        raise ScriptError("invalid_input", "Compliance input has no valid status")
    if not isinstance(compliance.get("findings"), list):
        raise ScriptError("invalid_input", "Compliance input has no findings array")

    low_confidence = False
    for name, entry in attributes.items():
        if not isinstance(entry, dict):
            raise ScriptError("invalid_input", f"Attribute {name!r} must be an object")
        confidence = _confidence(entry.get("confidence"), f"Attribute {name!r}")
        low_confidence = low_confidence or confidence < REVIEW_CONFIDENCE

    review_required = (
        bool(missing_required)
        or compliance_status == "block"
        or low_confidence
    )
    record = {
        "schema_version": RECORD_VERSION,
        "product_id": product_id,
        "marketplace": marketplace,
        "category": category,
        "attributes": attributes,
        "missing_required": missing_required,
        "compliance": compliance,
        "review_required": review_required,
    }
    return record, "needs_review" if review_required else "ok"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Compose the final product record from the Flow B step outputs."
    )
    parser.add_argument("--attributes", required=True, help="Product attributes payload")
    parser.add_argument("--category", required=True, help="Category mapping payload")
    parser.add_argument("--completeness", required=True, help="Completeness report payload")
    parser.add_argument("--compliance", required=True, help="Compliance report payload")
    parser.add_argument("--output", required=True, help="Step-result envelope output path")
    args = parser.parse_args(argv)

    try:
        data, status = build_output(args)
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
    write_json(args.output, envelope(STEP, data, status=status))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
