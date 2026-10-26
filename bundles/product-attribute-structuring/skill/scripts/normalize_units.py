#!/usr/bin/env python3
"""Normalize apparel attribute values with the package vocabulary.

This script is the ``normalize_units`` step of the product-attribute-
structuring skill. It applies the exact material, color, size, gender, and
unit maps from the vocabulary, then derives ``apparel_size_class`` and
``apparel_size_system`` for a present size when those attributes are absent.

This script ships inside the skill package and must run inside an enterprise
agent without Aura installed, so it uses the Python 3.10+ standard library
only. It imports its sibling ``package_lib`` module from its own directory,
which works when it is launched by absolute path from any working directory.

Usage::

    python scripts/normalize_units.py --input attributes.json \\
        --vocabulary vocabulary.json --output normalized.json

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

STEP = "normalize_units"
ATTRIBUTE_MAPPINGS = {
    "material": "materials",
    "color": "colors",
    "size": "sizes",
    "target_gender": "genders",
}
VOCABULARY_MAPS = (
    "units",
    "materials",
    "colors",
    "sizes",
    "genders",
    "size_classes",
    "size_systems",
)
DERIVED_FIELDS = ("raw", "confidence", "evidence")


class ScriptError(Exception):
    """A failure that must be reported as a structured failed envelope."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _normalize_key(value: Any) -> str:
    return str(value).strip().lower()


def _has_value(entry: Any) -> bool:
    """Return True when *entry* is an attribute entry with a non-empty value."""
    if not isinstance(entry, dict):
        return False
    value = entry.get("value")
    if value is None or isinstance(value, bool):
        return False
    if not isinstance(value, (str, int, float)):
        return False
    return bool(str(value).strip())


def _display_value(entry: dict[str, Any]) -> str:
    raw = entry.get("raw")
    if isinstance(raw, str) and raw.strip():
        return raw
    return str(entry.get("value"))


def load_vocabulary(path: Path) -> dict[str, dict[str, str]]:
    """Load and validate the vocabulary maps, keying every map case-insensitively."""
    try:
        payload = read_payload(path)
    except (OSError, ValueError) as exc:
        raise ScriptError(
            "invalid_vocabulary", f"Cannot read vocabulary {path}: {exc}"
        ) from exc
    if not isinstance(payload, dict):
        raise ScriptError("invalid_vocabulary", f"Vocabulary {path} must be a JSON object")
    vocabulary: dict[str, dict[str, str]] = {}
    for name in VOCABULARY_MAPS:
        mapping = payload.get(name, {})
        if not isinstance(mapping, dict) or any(
            not isinstance(key, str) or not isinstance(value, str)
            for key, value in mapping.items()
        ):
            raise ScriptError(
                "invalid_vocabulary",
                f"Vocabulary field {name!r} must be an object of string values",
            )
        vocabulary[name] = {_normalize_key(key): value for key, value in mapping.items()}
    return vocabulary


def _derived_entry(size_entry: dict[str, Any], value: str) -> dict[str, Any]:
    """Build a derived size attribute from the size entry without inventing data."""
    missing = [field for field in DERIVED_FIELDS if field not in size_entry]
    if missing:
        raise ScriptError(
            "invalid_input",
            f"size attribute is missing: {', '.join(missing)}",
        )
    return {
        "value": value,
        "raw": size_entry["raw"],
        "unit": None,
        "confidence": size_entry["confidence"],
        "evidence": size_entry["evidence"],
    }


def normalize_attributes(
    payload: dict[str, Any], vocabulary: dict[str, dict[str, str]]
) -> tuple[dict[str, Any], list[str]]:
    """Return the normalized attributes map and the non-fatal warnings."""
    attributes = payload["attributes"]
    warnings: list[str] = []
    result: dict[str, Any] = {}
    for name, raw_entry in attributes.items():
        if not isinstance(raw_entry, dict):
            raise ScriptError("invalid_input", f"Attribute {name!r} must be an object")
        entry = dict(raw_entry)
        map_name = ATTRIBUTE_MAPPINGS.get(name)
        if map_name is not None and _has_value(entry):
            mapped = vocabulary[map_name].get(_normalize_key(entry["value"]))
            if mapped is None:
                warnings.append(f"unmapped {name}: {_display_value(entry)}")
            else:
                entry["value"] = mapped
        unit = entry.get("unit")
        if isinstance(unit, str) and unit.strip():
            mapped_unit = vocabulary["units"].get(_normalize_key(unit))
            if mapped_unit is None:
                warnings.append(f"unmapped unit: {unit}")
            else:
                entry["unit"] = mapped_unit
        result[name] = entry

    size_entry = result.get("size")
    if _has_value(size_entry):
        normalized_size = _normalize_key(size_entry["value"])
        if "apparel_size_class" not in result:
            size_class = vocabulary["size_classes"].get(normalized_size)
            if size_class is None:
                if normalized_size.isalpha():
                    size_class = "Alpha"
                elif normalized_size.isdigit():
                    size_class = "Numeric"
            if size_class is not None:
                result["apparel_size_class"] = _derived_entry(size_entry, size_class)
        if "apparel_size_system" not in result:
            size_system = vocabulary["size_systems"].get(
                _normalize_key(payload["marketplace"]), "US"
            )
            result["apparel_size_system"] = _derived_entry(size_entry, size_system)
    return result, warnings


def build_output(
    args: argparse.Namespace,
) -> tuple[dict[str, Any], list[str]]:
    """Read and validate the step inputs, then normalize the attributes."""
    try:
        payload = read_payload(args.input)
    except (OSError, ValueError) as exc:
        raise ScriptError("invalid_input", f"Cannot read input {args.input}: {exc}") from exc
    if not isinstance(payload, dict):
        raise ScriptError("invalid_input", f"Input {args.input} must be a JSON object")
    product_id = payload.get("product_id")
    marketplace = payload.get("marketplace")
    if not isinstance(product_id, str) or not product_id.strip():
        raise ScriptError("invalid_input", "Input must include a non-empty product_id")
    if not isinstance(marketplace, str) or not marketplace.strip():
        raise ScriptError("invalid_input", "Input must include a non-empty marketplace")
    if not isinstance(payload.get("attributes"), dict):
        raise ScriptError("invalid_input", "Input must include an attributes object")
    vocabulary = load_vocabulary(Path(args.vocabulary))
    attributes, warnings = normalize_attributes(payload, vocabulary)
    data = {
        "product_id": product_id,
        "marketplace": marketplace,
        "attributes": attributes,
    }
    return data, warnings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Normalize apparel attribute values with the package vocabulary."
    )
    parser.add_argument("--input", required=True, help="Product attributes payload")
    parser.add_argument("--vocabulary", required=True, help="Vocabulary JSON path")
    parser.add_argument("--output", required=True, help="Step-result envelope output path")
    args = parser.parse_args(argv)

    try:
        data, warnings = build_output(args)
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
    write_json(args.output, envelope(STEP, data, warnings=warnings))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
