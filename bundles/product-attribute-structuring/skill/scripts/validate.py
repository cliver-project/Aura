#!/usr/bin/env python3
"""Reference JSON Schema (Draft 2020-12 subset) validator for skill packages.

This script ships inside the skill package and must run inside an enterprise
agent without Aura installed, so it uses the Python 3.10+ standard library
only. It supports exactly the keyword set the package contracts use and fails
clearly, with exit code 2, on any other keyword instead of silently ignoring
it.

Usage::

    python scripts/validate.py --schema references/contracts/product-input.schema.json \\
        --input input.json
    python scripts/validate.py --schema references/contracts/product-input.schema.json \\
        --input output.json --data-only
    python scripts/validate.py --schema references/contracts/product-input.schema.json \\
        --input output.json --envelope-schema step-result.schema.json

Exit codes: 0 valid, 1 invalid, 2 schema or usage error. Exactly one JSON
object is written to stdout.
"""

from __future__ import annotations

import argparse
import datetime
import json
import math
import re
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

SUPPORTED_KEYWORDS = frozenset({
    "$schema",
    "$id",
    "$anchor",
    "$comment",
    "$defs",
    "$ref",
    "title",
    "description",
    "schema_version",
    "default",
    "examples",
    "deprecated",
    "readOnly",
    "type",
    "enum",
    "const",
    "properties",
    "required",
    "additionalProperties",
    "items",
    "minItems",
    "maxItems",
    "uniqueItems",
    "minLength",
    "maxLength",
    "pattern",
    "minimum",
    "maximum",
    "exclusiveMinimum",
    "exclusiveMaximum",
    "multipleOf",
    "oneOf",
    "anyOf",
    "allOf",
    "format",
})

MAX_REF_DEPTH = 32
ENVELOPE_KEYS = frozenset({"schema_version", "skill", "step", "status", "data"})
DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")
DATE_TIME_PATTERN = re.compile(
    r"^\d{4}-\d{2}-\d{2}[Tt]\d{2}:\d{2}:\d{2}"
    r"(?:\.(?P<fraction>\d+))?(?P<offset>[Zz]|[+-]\d{2}:\d{2})$"
)


class SchemaError(Exception):
    """The schema (or a referenced schema) cannot be used by this validator."""


def _error(path: str, message: str) -> dict[str, str]:
    return {"path": path, "message": message}


def _read_json(path: Path) -> Any:
    try:
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except OSError as exc:
        raise SchemaError(f"Cannot read JSON file {path}: {exc}") from exc
    except UnicodeDecodeError as exc:
        raise SchemaError(f"Invalid UTF-8 in {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise SchemaError(f"Invalid JSON in {path}: {exc}") from exc


def _scan_supported_keywords(schema: Any, path: str) -> None:
    """Reject any keyword outside the supported profile, recursively."""
    if isinstance(schema, bool):
        return
    if not isinstance(schema, dict):
        raise SchemaError(f"Schema at {path} must be an object or a boolean")
    for keyword in schema:
        if keyword not in SUPPORTED_KEYWORDS:
            raise SchemaError(f"Unsupported keyword {keyword!r} at {path}")
    for keyword in ("properties", "$defs"):
        mapping = schema.get(keyword)
        if mapping is None:
            continue
        if not isinstance(mapping, dict):
            raise SchemaError(f"{keyword!r} at {path} must be an object of schemas")
        for name, subschema in mapping.items():
            _scan_supported_keywords(subschema, f"{path}/{keyword}/{name}")
    for keyword in ("items", "additionalProperties"):
        if keyword not in schema:
            continue
        subschema = schema[keyword]
        if not isinstance(subschema, (dict, bool)):
            raise SchemaError(f"{keyword!r} at {path} must be an object or a boolean")
        if isinstance(subschema, dict):
            _scan_supported_keywords(subschema, f"{path}/{keyword}")
    for keyword in ("oneOf", "anyOf", "allOf"):
        branches = schema.get(keyword)
        if branches is None:
            continue
        if not isinstance(branches, list):
            raise SchemaError(f"{keyword!r} at {path} must be an array of schemas")
        for index, subschema in enumerate(branches):
            _scan_supported_keywords(subschema, f"{path}/{keyword}/{index}")


def load_schema(path: str | Path) -> Any:
    """Load one schema document and reject unsupported keywords."""
    document = _read_json(Path(path))
    _scan_supported_keywords(document, "$")
    return document


def _resolve_pointer(document: Any, pointer: str) -> Any:
    node = document
    for raw_token in pointer.split("/")[1:]:
        token = raw_token.replace("~1", "/").replace("~0", "~")
        if isinstance(node, dict):
            if token not in node:
                raise SchemaError(f"Cannot resolve JSON Pointer token {token!r}")
            node = node[token]
        elif isinstance(node, list):
            try:
                index = int(token)
            except ValueError as exc:
                raise SchemaError(f"Invalid JSON Pointer array index {token!r}") from exc
            if index < 0 or index >= len(node):
                raise SchemaError(f"JSON Pointer array index {index} is out of range")
            node = node[index]
        else:
            raise SchemaError(f"Cannot resolve JSON Pointer token {token!r}")
    return node


def _find_anchor(node: Any, name: str) -> Any:
    if isinstance(node, dict):
        if node.get("$anchor") == name:
            return node
        for value in node.values():
            found = _find_anchor(value, name)
            if found is not None:
                return found
    elif isinstance(node, list):
        for value in node:
            found = _find_anchor(value, name)
            if found is not None:
                return found
    return None


def _resolve_fragment(document: Any, fragment: str) -> Any:
    if fragment == "":
        return document
    if fragment.startswith("/"):
        return _resolve_pointer(document, fragment)
    anchor = _find_anchor(document, fragment)
    if anchor is None:
        raise SchemaError(f"Cannot resolve $ref fragment #{fragment}")
    return anchor


class _RefResolver:
    """Resolve local pointers and relative file references with a depth cap."""

    def __init__(self, allowed_root: Path) -> None:
        self._allowed_root = allowed_root.resolve()
        self._documents: dict[Path, Any] = {}

    def resolve(
        self, reference: Any, document: Any, base_dir: Path, depth: int
    ) -> tuple[Any, Any, Path]:
        if not isinstance(reference, str):
            raise SchemaError("'$ref' must be a string")
        if depth >= MAX_REF_DEPTH:
            raise SchemaError(
                f"$ref depth exceeds {MAX_REF_DEPTH} while resolving {reference!r}; "
                "the schema likely contains a reference cycle"
            )
        file_part, separator, fragment = reference.partition("#")
        target_document = document
        target_base_dir = base_dir
        if file_part:
            if "://" in file_part:
                raise SchemaError(
                    f"External $ref {reference!r} is not supported; use a package-relative path"
                )
            file_path = Path(file_part)
            if file_path.is_absolute():
                raise SchemaError(
                    f"Absolute $ref path {file_part!r} is not allowed; use a package-relative path"
                )
            target_path = (base_dir / file_path).resolve()
            if not target_path.is_relative_to(self._allowed_root):
                raise SchemaError(
                    f"$ref path {file_part!r} escapes the schema directory {self._allowed_root}"
                )
            if target_path in self._documents:
                target_document = self._documents[target_path]
            else:
                target_document = load_schema(target_path)
                self._documents[target_path] = target_document
            target_base_dir = target_path.parent
        target_schema = (
            _resolve_fragment(target_document, fragment) if separator else target_document
        )
        return target_schema, target_document, target_base_dir


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_integer(value: Any) -> bool:
    """JSON Schema integers include floats with no fractional part."""
    if isinstance(value, bool):
        return False
    return isinstance(value, int) or (isinstance(value, float) and value.is_integer())


def _matches_type(value: Any, type_name: str) -> bool:
    if type_name == "object":
        return isinstance(value, dict)
    if type_name == "array":
        return isinstance(value, list)
    if type_name == "string":
        return isinstance(value, str)
    if type_name == "integer":
        return _is_integer(value)
    if type_name == "number":
        return _is_number(value)
    if type_name == "boolean":
        return isinstance(value, bool)
    if type_name == "null":
        return value is None
    raise SchemaError(f"Unsupported type {type_name!r}")


def _type_name(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__


def _json_equal(left: Any, right: Any) -> bool:
    """Compare JSON values with JSON equality (true and 1 are different)."""
    if isinstance(left, bool) or isinstance(right, bool):
        return isinstance(left, bool) and isinstance(right, bool) and left == right
    if _is_number(left) and _is_number(right):
        return left == right
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(
            _json_equal(first, second) for first, second in zip(left, right, strict=True)
        )
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(
            _json_equal(left[key], right[key]) for key in left
        )
    return type(left) is type(right) and left == right


def _check_type(instance: Any, declared: Any, path: str) -> dict[str, str] | None:
    if declared is None:
        return None
    if isinstance(declared, str):
        names = [declared]
    elif isinstance(declared, list) and declared and all(isinstance(name, str) for name in declared):
        names = declared
    else:
        raise SchemaError("'type' must be a string or a non-empty array of strings")
    if any(_matches_type(instance, name) for name in names):
        return None
    return _error(path, f"Expected type {' or '.join(names)}, got {_type_name(instance)}")


def _check_enum(instance: Any, options: Any, path: str) -> dict[str, str] | None:
    if not isinstance(options, list):
        raise SchemaError("'enum' must be an array")
    if not any(_json_equal(instance, option) for option in options):
        rendered = json.dumps(options, ensure_ascii=False)
        return _error(path, f"Value must be one of {rendered}")
    return None


def _check_const(instance: Any, expected: Any, path: str) -> dict[str, str] | None:
    if not _json_equal(instance, expected):
        rendered = json.dumps(expected, ensure_ascii=False)
        return _error(path, f"Value must equal {rendered}")
    return None


def _schema_int(schema: dict[str, Any], keyword: str) -> int | None:
    value = schema.get(keyword)
    if value is None:
        return None
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise SchemaError(f"{keyword!r} must be a non-negative integer")
    return value


def _schema_number(schema: dict[str, Any], keyword: str) -> int | float | None:
    value = schema.get(keyword)
    if value is None:
        return None
    if not _is_number(value):
        raise SchemaError(f"{keyword!r} must be a number")
    return value


def _check_format(value: str, fmt: str, path: str) -> dict[str, str] | None:
    if fmt == "date":
        valid = DATE_PATTERN.fullmatch(value) is not None
        if valid:
            try:
                datetime.date.fromisoformat(value)
            except ValueError:
                valid = False
        if not valid:
            return _error(path, f"String is not a valid date: {value!r}")
    elif fmt == "date-time":
        match = DATE_TIME_PATTERN.fullmatch(value)
        valid = match is not None
        if match is not None:
            # Normalize to the strictest form accepted by Python 3.10:
            # uppercase T, exactly six fractional digits, numeric offset.
            # Python 3.10's fromisoformat accepts only 3 or 6 digit
            # fractions, so pad short fractions and truncate long ones.
            normalized = f"{value[:10]}T{value[11:19]}"
            fraction = match.group("fraction")
            if fraction:
                normalized += f".{fraction.ljust(6, '0')[:6]}"
            offset = match.group("offset")
            normalized += "+00:00" if offset in ("Z", "z") else offset
            try:
                datetime.datetime.fromisoformat(normalized)
            except ValueError:
                valid = False
        if not valid:
            return _error(path, f"String is not a valid date-time: {value!r}")
    return None


def _validate_object(
    instance: dict[str, Any],
    schema: dict[str, Any],
    document: Any,
    base_dir: Path,
    path: str,
    depth: int,
    resolver: _RefResolver,
) -> list[dict[str, str]]:
    errors: list[dict[str, str]] = []
    properties = schema.get("properties", {})
    if not isinstance(properties, dict):
        raise SchemaError("'properties' must be an object of schemas")
    required = schema.get("required")
    if required is not None:
        if not isinstance(required, list) or not all(isinstance(name, str) for name in required):
            raise SchemaError("'required' must be an array of strings")
        for name in required:
            if name not in instance:
                errors.append(_error(path, f"Missing required property {name!r}"))
    for name, subschema in properties.items():
        if name in instance:
            errors.extend(
                _validate(
                    instance[name], subschema, document, base_dir, f"{path}.{name}", depth, resolver
                )
            )
    additional = schema.get("additionalProperties", True)
    extras = [name for name in instance if name not in properties]
    if additional is False:
        for name in extras:
            errors.append(_error(f"{path}.{name}", f"Additional property {name!r} is not allowed"))
    elif isinstance(additional, dict):
        for name in extras:
            errors.extend(
                _validate(
                    instance[name], additional, document, base_dir, f"{path}.{name}", depth, resolver
                )
            )
    elif additional is not True:
        raise SchemaError("'additionalProperties' must be a boolean or a schema object")
    return errors


def _validate_array(
    instance: list[Any],
    schema: dict[str, Any],
    document: Any,
    base_dir: Path,
    path: str,
    depth: int,
    resolver: _RefResolver,
) -> list[dict[str, str]]:
    errors: list[dict[str, str]] = []
    items = schema.get("items")
    if items is not None:
        if not isinstance(items, (dict, bool)):
            raise SchemaError("'items' must be a schema object or a boolean")
        for index, item in enumerate(instance):
            errors.extend(
                _validate(item, items, document, base_dir, f"{path}[{index}]", depth, resolver)
            )
    min_items = _schema_int(schema, "minItems")
    if min_items is not None and len(instance) < min_items:
        errors.append(_error(path, f"Array must have at least {min_items} item(s)"))
    max_items = _schema_int(schema, "maxItems")
    if max_items is not None and len(instance) > max_items:
        errors.append(_error(path, f"Array must have at most {max_items} item(s)"))
    unique = schema.get("uniqueItems", False)
    if not isinstance(unique, bool):
        raise SchemaError("'uniqueItems' must be a boolean")
    if unique:
        for index in range(len(instance)):
            for other in range(index + 1, len(instance)):
                if _json_equal(instance[index], instance[other]):
                    errors.append(_error(path, "Array items must be unique"))
                    return errors
    return errors


def _validate_string(instance: str, schema: dict[str, Any], path: str) -> list[dict[str, str]]:
    errors: list[dict[str, str]] = []
    min_length = _schema_int(schema, "minLength")
    if min_length is not None and len(instance) < min_length:
        errors.append(_error(path, f"String must be at least {min_length} character(s) long"))
    max_length = _schema_int(schema, "maxLength")
    if max_length is not None and len(instance) > max_length:
        errors.append(_error(path, f"String must be at most {max_length} character(s) long"))
    pattern = schema.get("pattern")
    if pattern is not None:
        if not isinstance(pattern, str):
            raise SchemaError("'pattern' must be a string")
        try:
            compiled = re.compile(pattern)
        except re.error as exc:
            raise SchemaError(f"Invalid 'pattern' {pattern!r}: {exc}") from exc
        if compiled.search(instance) is None:
            errors.append(_error(path, f"String does not match pattern {pattern!r}"))
    fmt = schema.get("format")
    if fmt is not None:
        if not isinstance(fmt, str):
            raise SchemaError("'format' must be a string")
        format_error = _check_format(instance, fmt, path)
        if format_error is not None:
            errors.append(format_error)
    return errors


def _validate_number(instance: int | float, schema: dict[str, Any], path: str) -> list[dict[str, str]]:
    errors: list[dict[str, str]] = []
    minimum = _schema_number(schema, "minimum")
    if minimum is not None and instance < minimum:
        errors.append(_error(path, f"Number must be >= {minimum}"))
    maximum = _schema_number(schema, "maximum")
    if maximum is not None and instance > maximum:
        errors.append(_error(path, f"Number must be <= {maximum}"))
    exclusive_minimum = _schema_number(schema, "exclusiveMinimum")
    if exclusive_minimum is not None and not instance > exclusive_minimum:
        errors.append(_error(path, f"Number must be > {exclusive_minimum}"))
    exclusive_maximum = _schema_number(schema, "exclusiveMaximum")
    if exclusive_maximum is not None and not instance < exclusive_maximum:
        errors.append(_error(path, f"Number must be < {exclusive_maximum}"))
    multiple = _schema_number(schema, "multipleOf")
    if multiple is not None:
        if multiple <= 0:
            raise SchemaError("'multipleOf' must be greater than zero")
        quotient = instance / multiple
        if not math.isclose(quotient, round(quotient), rel_tol=1e-9, abs_tol=1e-9):
            errors.append(_error(path, f"Number must be a multiple of {multiple}"))
    return errors


def _schema_branches(schema: dict[str, Any], keyword: str) -> list[Any]:
    branches = schema[keyword]
    if not isinstance(branches, list):
        raise SchemaError(f"{keyword!r} must be an array of schemas")
    return branches


def _validate_combinators(
    instance: Any,
    schema: dict[str, Any],
    document: Any,
    base_dir: Path,
    path: str,
    depth: int,
    resolver: _RefResolver,
) -> list[dict[str, str]]:
    errors: list[dict[str, str]] = []
    if "allOf" in schema:
        for branch in _schema_branches(schema, "allOf"):
            errors.extend(_validate(instance, branch, document, base_dir, path, depth, resolver))
    if "anyOf" in schema:
        results = [
            _validate(instance, branch, document, base_dir, path, depth, resolver)
            for branch in _schema_branches(schema, "anyOf")
        ]
        if all(result for result in results):
            errors.append(_error(path, "Value does not match any schema in anyOf"))
    if "oneOf" in schema:
        results = [
            _validate(instance, branch, document, base_dir, path, depth, resolver)
            for branch in _schema_branches(schema, "oneOf")
        ]
        matches = sum(1 for result in results if not result)
        if matches == 0:
            errors.append(_error(path, "Value does not match any schema in oneOf"))
        elif matches > 1:
            errors.append(_error(path, f"Value matches {matches} schemas in oneOf; expected exactly one"))
    return errors


def _validate(
    instance: Any,
    schema: Any,
    document: Any,
    base_dir: Path,
    path: str,
    depth: int,
    resolver: _RefResolver,
) -> list[dict[str, str]]:
    if schema is True:
        return []
    if schema is False:
        return [_error(path, "Value is rejected by a false schema")]
    if not isinstance(schema, dict):
        raise SchemaError(f"Schema at {path} must be an object or a boolean")

    errors: list[dict[str, str]] = []
    if "$ref" in schema:
        target_schema, target_document, target_base_dir = resolver.resolve(
            schema["$ref"], document, base_dir, depth
        )
        errors.extend(
            _validate(
                instance,
                target_schema,
                target_document,
                target_base_dir,
                path,
                depth + 1,
                resolver,
            )
        )

    type_error = _check_type(instance, schema.get("type"), path)
    if type_error is not None:
        errors.append(type_error)
        return errors
    if "enum" in schema:
        enum_error = _check_enum(instance, schema["enum"], path)
        if enum_error is not None:
            errors.append(enum_error)
    if "const" in schema:
        const_error = _check_const(instance, schema["const"], path)
        if const_error is not None:
            errors.append(const_error)
    if isinstance(instance, dict):
        errors.extend(_validate_object(instance, schema, document, base_dir, path, depth, resolver))
    elif isinstance(instance, list):
        errors.extend(_validate_array(instance, schema, document, base_dir, path, depth, resolver))
    elif isinstance(instance, str):
        errors.extend(_validate_string(instance, schema, path))
    elif _is_number(instance):
        errors.extend(_validate_number(instance, schema, path))
    errors.extend(_validate_combinators(instance, schema, document, base_dir, path, depth, resolver))
    return errors


def _root_context(schema: Any, root: Any) -> tuple[Any, Path]:
    """Return the root document and base directory for relative ``$ref``."""
    if isinstance(root, Mapping):
        return dict(root), Path.cwd()
    root_path = Path(root)
    if root_path.is_dir():
        return schema, root_path
    if root_path.is_file():
        return _read_json(root_path), root_path.parent
    return schema, root_path.parent


def validate_instance(instance: Any, schema: Any, root: Any) -> list[dict[str, str]]:
    """Validate *instance* against *schema* and return a list of errors.

    ``root`` anchors relative ``$ref`` resolution: pass the schema file path,
    the schema directory, or a mapping with the root schema document. Local
    JSON Pointers resolve against the document that contains the reference.
    """
    _scan_supported_keywords(schema, "$")
    document, base_dir = _root_context(schema, root)
    return _validate(instance, schema, document, base_dir, "$", 0, _RefResolver(base_dir))


def _is_envelope(value: Any) -> bool:
    return isinstance(value, dict) and value.keys() >= ENVELOPE_KEYS


def _emit(payload: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate JSON against the reference schema profile used by skill packages."
    )
    parser.add_argument("--schema", required=True, help="Output contract schema path")
    parser.add_argument("--input", required=True, help="JSON instance path")
    parser.add_argument(
        "--data-only",
        action="store_true",
        help="Always validate the whole input as step data, never unwrap an envelope",
    )
    parser.add_argument("--envelope-schema", help="Override the step-result envelope schema path")
    args = parser.parse_args(argv)

    try:
        instance = _read_json(Path(args.input))
    except SchemaError as exc:
        _emit({"valid": False, "error": str(exc)})
        return 2

    schema_path = Path(args.schema)
    try:
        schema = load_schema(schema_path)
    except SchemaError as exc:
        _emit({"valid": False, "error": str(exc)})
        return 2

    errors: list[dict[str, str]] = []
    try:
        if not args.data_only and _is_envelope(instance):
            if args.envelope_schema:
                envelope_path = Path(args.envelope_schema)
            else:
                envelope_path = schema_path.parent / "step-result.schema.json"
            envelope_schema = load_schema(envelope_path)
            envelope_errors = validate_instance(instance, envelope_schema, envelope_path)
            for error in envelope_errors:
                error["message"] = f"Envelope: {error['message']}"
            errors.extend(envelope_errors)
            errors.extend(validate_instance(instance["data"], schema, schema_path))
        else:
            errors.extend(validate_instance(instance, schema, schema_path))
    except SchemaError as exc:
        _emit({"valid": False, "error": str(exc)})
        return 2

    _emit({"valid": not errors, "errors": errors})
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
