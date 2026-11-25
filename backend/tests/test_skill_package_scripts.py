"""Tests for the exported skill package scripts.

Task 3 covers the shared envelope helpers (``package_lib.py``) and the
standard-library JSON Schema reference validator (``validate.py``). Later
tasks extend this module with the package structure checker tests.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = REPO_ROOT / "bundles/product-attribute-structuring/skill/scripts"
PACKAGE_LIB = SCRIPTS / "package_lib.py"


def run_script(name: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPTS / name), *args],
        capture_output=True, text=True, timeout=60,
    )


def write_json(path: Path, value: object) -> Path:
    path.write_text(json.dumps(value), encoding="utf-8")
    return path


def run_validator(schema: Path, instance: Path, *extra: str) -> subprocess.CompletedProcess[str]:
    return run_script(
        "validate.py", "--schema", str(schema), "--input", str(instance), *extra
    )


def load_package_lib() -> ModuleType:
    spec = importlib.util.spec_from_file_location("package_lib", str(PACKAGE_LIB))
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = previous
    return module


def step_result_schema() -> dict[str, Any]:
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "https://example.test/step-result.schema.json",
        "title": "Step result",
        "schema_version": "1.0",
        "description": "Step result envelope used by the validator tests.",
        "type": "object",
        "properties": {
            "schema_version": {"const": "1.0"},
            "skill": {"type": "string", "minLength": 1},
            "step": {"type": "string", "minLength": 1},
            "status": {"enum": ["ok", "needs_review", "failed"]},
            "data": {"type": "object"},
            "artifacts": {"type": "array"},
            "evidence": {"type": "array"},
            "warnings": {"type": "array"},
            "error": {"type": ["object", "null"]},
        },
        "required": [
            "schema_version",
            "skill",
            "step",
            "status",
            "data",
            "artifacts",
            "evidence",
            "warnings",
            "error",
        ],
        "additionalProperties": False,
    }


def envelope(data: Any, **overrides: Any) -> dict[str, Any]:
    value: dict[str, Any] = {
        "schema_version": "1.0",
        "skill": "product-attribute-structuring",
        "step": "extract_attributes",
        "status": "ok",
        "data": data,
        "artifacts": [],
        "evidence": [],
        "warnings": [],
        "error": None,
    }
    value.update(overrides)
    return value


def test_validator_accepts_valid_data(tmp_path: Path) -> None:
    schema = write_json(tmp_path / "s.json", {
        "type": "object",
        "properties": {"name": {"type": "string", "minLength": 1}},
        "required": ["name"],
        "additionalProperties": False,
    })
    result = run_script(
        "validate.py",
        "--schema",
        str(schema),
        "--input",
        str(write_json(tmp_path / "i.json", {"name": "x"})),
    )
    assert result.returncode == 0
    assert json.loads(result.stdout)["valid"] is True


def test_validator_rejects_unknown_property_with_path(tmp_path: Path) -> None:
    schema = write_json(tmp_path / "s.json", {"type": "object", "properties": {}, "additionalProperties": False})
    result = run_script(
        "validate.py",
        "--schema",
        str(schema),
        "--input",
        str(write_json(tmp_path / "i.json", {"extra": 1})),
    )
    assert result.returncode == 1
    errors = json.loads(result.stdout)["errors"]
    assert errors[0]["path"] == "$.extra"


def test_validator_fails_on_unsupported_keyword(tmp_path: Path) -> None:
    schema = write_json(tmp_path / "s.json", {"type": "object", "unevaluatedProperties": False})
    result = run_script(
        "validate.py",
        "--schema",
        str(schema),
        "--input",
        str(write_json(tmp_path / "i.json", {})),
    )
    assert result.returncode == 2
    assert "Unsupported keyword" in result.stdout


def test_validator_resolves_local_pointer_ref(tmp_path: Path) -> None:
    schema = write_json(tmp_path / "s.json", {
        "$defs": {"name": {"type": "string", "minLength": 2}},
        "type": "object",
        "properties": {"name": {"$ref": "#/$defs/name"}},
        "required": ["name"],
        "additionalProperties": False,
    })
    valid = run_validator(schema, write_json(tmp_path / "valid.json", {"name": "ok"}))
    assert valid.returncode == 0
    assert json.loads(valid.stdout)["valid"] is True
    invalid = run_validator(schema, write_json(tmp_path / "invalid.json", {"name": "x"}))
    assert invalid.returncode == 1
    assert json.loads(invalid.stdout)["errors"][0]["path"] == "$.name"


def test_validator_resolves_relative_file_ref_pointer(tmp_path: Path) -> None:
    write_json(tmp_path / "defs.json", {"$defs": {"count": {"type": "integer", "minimum": 1}}})
    schema = write_json(tmp_path / "s.json", {
        "type": "object",
        "properties": {"count": {"$ref": "defs.json#/$defs/count"}},
        "required": ["count"],
        "additionalProperties": False,
    })
    valid = run_validator(schema, write_json(tmp_path / "valid.json", {"count": 2}))
    assert valid.returncode == 0
    invalid = run_validator(schema, write_json(tmp_path / "invalid.json", {"count": 0}))
    assert invalid.returncode == 1
    assert json.loads(invalid.stdout)["errors"][0]["path"] == "$.count"


def test_validator_resolves_whole_file_ref(tmp_path: Path) -> None:
    write_json(tmp_path / "name.json", {"type": "string", "minLength": 1})
    schema = write_json(tmp_path / "s.json", {
        "type": "object",
        "properties": {"name": {"$ref": "name.json"}},
        "required": ["name"],
        "additionalProperties": False,
    })
    assert run_validator(schema, write_json(tmp_path / "valid.json", {"name": "x"})).returncode == 0
    assert run_validator(schema, write_json(tmp_path / "invalid.json", {"name": ""})).returncode == 1


def test_validator_enforces_enum_and_const(tmp_path: Path) -> None:
    schema = write_json(tmp_path / "s.json", {
        "type": "object",
        "properties": {
            "kind": {"enum": ["shirt", "dress"]},
            "version": {"const": "1.0"},
        },
        "required": ["kind", "version"],
        "additionalProperties": False,
    })
    valid = run_validator(schema, write_json(tmp_path / "valid.json", {"kind": "shirt", "version": "1.0"}))
    assert valid.returncode == 0
    bad_kind = run_validator(schema, write_json(tmp_path / "kind.json", {"kind": "hat", "version": "1.0"}))
    assert bad_kind.returncode == 1
    assert json.loads(bad_kind.stdout)["errors"][0]["path"] == "$.kind"
    bad_version = run_validator(schema, write_json(tmp_path / "version.json", {"kind": "shirt", "version": "2.0"}))
    assert bad_version.returncode == 1
    assert json.loads(bad_version.stdout)["errors"][0]["path"] == "$.version"


def test_validator_enforces_combinators(tmp_path: Path) -> None:
    schema = write_json(tmp_path / "s.json", {
        "type": "object",
        "properties": {
            "one": {"oneOf": [{"type": "number"}, {"type": "integer"}]},
            "any": {"anyOf": [{"type": "string", "minLength": 3}, {"type": "integer", "minimum": 5}]},
            "all": {"allOf": [{"type": "string"}, {"minLength": 2}]},
        },
        "required": ["one", "any", "all"],
        "additionalProperties": False,
    })
    valid = run_validator(schema, write_json(tmp_path / "valid.json", {"one": 2.5, "any": "abc", "all": "ab"}))
    assert valid.returncode == 0
    both = run_validator(schema, write_json(tmp_path / "both.json", {"one": 3, "any": 6, "all": "ab"}))
    assert both.returncode == 1
    assert "oneOf" in both.stdout
    neither = run_validator(schema, write_json(tmp_path / "neither.json", {"one": "x", "any": 6, "all": "ab"}))
    assert neither.returncode == 1
    bad_any = run_validator(schema, write_json(tmp_path / "any.json", {"one": 2.5, "any": "ab", "all": "ab"}))
    assert bad_any.returncode == 1
    bad_all = run_validator(schema, write_json(tmp_path / "all.json", {"one": 2.5, "any": 6, "all": "a"}))
    assert bad_all.returncode == 1


def test_validator_enforces_items_and_array_bounds(tmp_path: Path) -> None:
    schema = write_json(tmp_path / "s.json", {
        "type": "array",
        "items": {
            "type": "object",
            "properties": {"n": {"type": "integer"}},
            "required": ["n"],
            "additionalProperties": False,
        },
        "minItems": 1,
        "maxItems": 2,
        "uniqueItems": True,
    })
    assert run_validator(schema, write_json(tmp_path / "valid.json", [{"n": 1}, {"n": 2}])).returncode == 0
    assert run_validator(schema, write_json(tmp_path / "empty.json", [])).returncode == 1
    assert run_validator(schema, write_json(tmp_path / "many.json", [{"n": 1}, {"n": 2}, {"n": 3}])).returncode == 1
    assert run_validator(schema, write_json(tmp_path / "dup.json", [{"n": 1}, {"n": 1}])).returncode == 1
    bad_item = run_validator(schema, write_json(tmp_path / "item.json", [{"n": "x"}]))
    assert bad_item.returncode == 1
    assert json.loads(bad_item.stdout)["errors"][0]["path"] == "$[0].n"


def test_validator_enforces_numeric_bounds(tmp_path: Path) -> None:
    schema = write_json(tmp_path / "s.json", {
        "type": "number",
        "minimum": 1,
        "exclusiveMinimum": 1,
        "maximum": 10,
        "exclusiveMaximum": 10,
        "multipleOf": 0.5,
    })
    for value in (1.5, 2, 9.5):
        result = run_validator(schema, write_json(tmp_path / f"ok-{value}.json", value))
        assert result.returncode == 0, result.stdout
    for value in (1, 10, 0.5, 2.3):
        result = run_validator(schema, write_json(tmp_path / f"bad-{value}.json", value))
        assert result.returncode == 1, result.stdout


def test_validator_enforces_string_bounds(tmp_path: Path) -> None:
    schema = write_json(tmp_path / "s.json", {
        "type": "string",
        "minLength": 2,
        "maxLength": 4,
        "pattern": "^[a-z]+$",
    })
    assert run_validator(schema, write_json(tmp_path / "valid.json", "abc")).returncode == 0
    assert run_validator(schema, write_json(tmp_path / "short.json", "a")).returncode == 1
    assert run_validator(schema, write_json(tmp_path / "long.json", "abcde")).returncode == 1
    assert run_validator(schema, write_json(tmp_path / "pattern.json", "ABC")).returncode == 1


def test_validator_supports_additional_properties_schema(tmp_path: Path) -> None:
    schema = write_json(tmp_path / "s.json", {
        "type": "object",
        "properties": {"name": {"type": "string"}},
        "additionalProperties": {"type": "integer"},
    })
    valid = run_validator(schema, write_json(tmp_path / "valid.json", {"name": "x", "count": 2}))
    assert valid.returncode == 0
    invalid = run_validator(schema, write_json(tmp_path / "invalid.json", {"name": "x", "count": "two"}))
    assert invalid.returncode == 1
    assert json.loads(invalid.stdout)["errors"][0]["path"] == "$.count"


def test_validator_rejects_boolean_as_number(tmp_path: Path) -> None:
    schema = write_json(tmp_path / "s.json", {"type": "number"})
    result = run_validator(schema, write_json(tmp_path / "i.json", True))
    assert result.returncode == 1
    assert json.loads(result.stdout)["valid"] is False


def test_validator_accepts_integral_float_as_integer(tmp_path: Path) -> None:
    schema = write_json(tmp_path / "s.json", {"type": "integer"})
    integral = run_validator(schema, write_json(tmp_path / "integral.json", 3.0))
    assert integral.returncode == 0, integral.stdout
    fractional = run_validator(schema, write_json(tmp_path / "fractional.json", 3.5))
    assert fractional.returncode == 1
    boolean = run_validator(schema, write_json(tmp_path / "boolean.json", True))
    assert boolean.returncode == 1


def test_validator_accepts_date_time_forms_on_the_python_310_floor(tmp_path: Path) -> None:
    schema = write_json(tmp_path / "s.json", {"type": "string", "format": "date-time"})
    values = (
        "2026-10-26t12:00:00Z",
        "2026-10-26T12:00:00.1Z",
        "2026-10-26T12:00:00.123Z",
        "2026-10-26T12:00:00.12345Z",
        "2026-10-26T12:00:00.123456Z",
        "2026-10-26T12:00:00.1234567Z",
        "2026-10-26T12:00:00z",
    )
    for index, value in enumerate(values):
        result = run_validator(schema, write_json(tmp_path / f"valid-{index}.json", value))
        assert result.returncode == 0, result.stdout
    missing_time = run_validator(schema, write_json(tmp_path / "bad.json", "2026-10-26"))
    assert missing_time.returncode == 1


def test_validator_reports_invalid_utf8_as_json_error(tmp_path: Path) -> None:
    schema = write_json(tmp_path / "s.json", {"type": "object"})
    bad_input = tmp_path / "bad-input.json"
    bad_input.write_bytes(b"\xff\xfe\x00")
    result = run_validator(schema, bad_input)
    assert result.returncode == 2
    payload = json.loads(result.stdout)
    assert payload["valid"] is False
    assert "UTF-8" in payload["error"]

    bad_schema = tmp_path / "bad-schema.json"
    bad_schema.write_bytes(b"\xff")
    result = run_validator(bad_schema, write_json(tmp_path / "i.json", {}))
    assert result.returncode == 2
    assert json.loads(result.stdout)["valid"] is False


def test_validator_rejects_refs_outside_the_schema_directory(tmp_path: Path) -> None:
    outside = write_json(tmp_path / "outside.schema.json", {"type": "string"})
    package = tmp_path / "package"
    package.mkdir()
    cases = (
        ("/etc/x.json", "Absolute"),
        ("../outside.schema.json", "escapes"),
        (str(outside), "Absolute"),
    )
    for index, (reference, expected) in enumerate(cases):
        schema = write_json(package / f"s{index}.json", {
            "type": "object",
            "properties": {"x": {"$ref": reference}},
        })
        result = run_validator(schema, write_json(package / f"i{index}.json", {"x": "y"}))
        assert result.returncode == 2, result.stdout
        payload = json.loads(result.stdout)
        assert payload["valid"] is False
        assert expected in payload["error"]


def test_validator_enforces_date_and_date_time_formats(tmp_path: Path) -> None:
    schema = write_json(tmp_path / "s.json", {
        "type": "object",
        "properties": {
            "day": {"type": "string", "format": "date"},
            "at": {"type": "string", "format": "date-time"},
            "note": {"type": "string", "format": "email"},
        },
        "additionalProperties": False,
    })
    valid = run_validator(
        schema,
        write_json(
            tmp_path / "valid.json",
            {"day": "2026-10-26", "at": "2026-10-26T12:00:00Z", "note": "not-an-email"},
        ),
    )
    assert valid.returncode == 0
    bad_day = run_validator(
        schema,
        write_json(
            tmp_path / "day.json",
            {"day": "2026-13-01", "at": "2026-10-26T12:00:00Z", "note": "x"},
        ),
    )
    assert bad_day.returncode == 1
    assert json.loads(bad_day.stdout)["errors"][0]["path"] == "$.day"
    bad_at = run_validator(
        schema,
        write_json(tmp_path / "at.json", {"day": "2026-10-26", "at": "2026-10-26", "note": "x"}),
    )
    assert bad_at.returncode == 1
    assert json.loads(bad_at.stdout)["errors"][0]["path"] == "$.at"


def test_validator_rejects_unsupported_nested_keyword(tmp_path: Path) -> None:
    schema = write_json(tmp_path / "s.json", {
        "type": "object",
        "properties": {"child": {"type": "object", "unevaluatedProperties": False}},
    })
    result = run_validator(schema, write_json(tmp_path / "i.json", {"child": {}}))
    assert result.returncode == 2
    assert "Unsupported keyword" in result.stdout


def test_validator_caps_ref_cycles(tmp_path: Path) -> None:
    schema = write_json(tmp_path / "s.json", {"$ref": "#"})
    result = run_validator(schema, write_json(tmp_path / "i.json", {}))
    assert result.returncode == 2
    assert "depth" in result.stdout


def test_validator_envelope_mode_validates_data(tmp_path: Path) -> None:
    write_json(tmp_path / "step-result.schema.json", step_result_schema())
    schema = write_json(tmp_path / "item.schema.json", {
        "type": "object",
        "properties": {"name": {"type": "string"}},
        "required": ["name"],
        "additionalProperties": False,
    })
    valid = run_validator(schema, write_json(tmp_path / "valid.json", envelope({"name": "x"})))
    assert valid.returncode == 0
    assert json.loads(valid.stdout)["valid"] is True
    invalid = run_validator(schema, write_json(tmp_path / "invalid.json", envelope({"unexpected": True})))
    assert invalid.returncode == 1
    errors = json.loads(invalid.stdout)["errors"]
    assert any(error["path"] == "$.unexpected" for error in errors)
    assert all(error["message"] for error in errors)


def test_validator_envelope_mode_validates_the_envelope_itself(tmp_path: Path) -> None:
    write_json(tmp_path / "step-result.schema.json", step_result_schema())
    schema = write_json(tmp_path / "item.schema.json", {
        "type": "object",
        "properties": {"name": {"type": "string"}},
        "required": ["name"],
        "additionalProperties": False,
    })
    result = run_validator(
        schema,
        write_json(tmp_path / "i.json", envelope({"name": "x"}, status="done")),
    )
    assert result.returncode == 1
    errors = json.loads(result.stdout)["errors"]
    assert any(error["path"] == "$.status" for error in errors)


def test_validator_data_only_skips_envelope_detection(tmp_path: Path) -> None:
    write_json(tmp_path / "step-result.schema.json", step_result_schema())
    schema = write_json(tmp_path / "item.schema.json", {
        "type": "object",
        "properties": {"name": {"type": "string"}},
        "required": ["name"],
        "additionalProperties": False,
    })
    result = run_validator(
        schema,
        write_json(tmp_path / "i.json", envelope({"name": "x"})),
        "--data-only",
    )
    assert result.returncode == 1
    message = json.loads(result.stdout)
    assert message["valid"] is False
    assert message["errors"]


def test_validator_accepts_explicit_envelope_schema(tmp_path: Path) -> None:
    schemas = tmp_path / "schemas"
    schemas.mkdir()
    schema = write_json(schemas / "item.schema.json", {
        "type": "object",
        "properties": {"name": {"type": "string"}},
        "required": ["name"],
        "additionalProperties": False,
    })
    envelope_schema = write_json(tmp_path / "custom-envelope.schema.json", step_result_schema())
    result = run_validator(
        schema,
        write_json(tmp_path / "i.json", envelope({"name": "x"})),
        "--envelope-schema",
        str(envelope_schema),
    )
    assert result.returncode == 0
    assert json.loads(result.stdout)["valid"] is True


def test_validator_reports_missing_envelope_schema(tmp_path: Path) -> None:
    schema = write_json(tmp_path / "item.schema.json", {"type": "object"})
    result = run_validator(schema, write_json(tmp_path / "i.json", envelope({})))
    assert result.returncode == 2
    assert "step-result.schema.json" in result.stdout


def test_package_lib_envelope_uses_spec_key_order_and_defaults() -> None:
    package_lib = load_package_lib()
    result = package_lib.envelope(
        "extract_attributes",
        {"product_id": "p1"},
        artifacts=[{"uri": "file://a"}],
        warnings=["w"],
    )
    assert package_lib.SKILL == "product-attribute-structuring"
    assert package_lib.ENVELOPE_VERSION == "1.0"
    assert list(result) == [
        "schema_version",
        "skill",
        "step",
        "status",
        "data",
        "artifacts",
        "evidence",
        "warnings",
        "error",
    ]
    assert result["schema_version"] == "1.0"
    assert result["skill"] == "product-attribute-structuring"
    assert result["step"] == "extract_attributes"
    assert result["status"] == "ok"
    assert result["data"] == {"product_id": "p1"}
    assert result["artifacts"] == [{"uri": "file://a"}]
    assert result["evidence"] == []
    assert result["warnings"] == ["w"]
    assert result["error"] is None


def test_package_lib_envelope_sets_status_and_error() -> None:
    package_lib = load_package_lib()
    result = package_lib.envelope(
        "compose_record",
        {},
        status="failed",
        error={"code": "bad_input", "message": "nope"},
    )
    assert result["status"] == "failed"
    assert result["error"] == {"code": "bad_input", "message": "nope"}


def test_package_lib_write_json_is_stable_utf8_and_round_trips(tmp_path: Path) -> None:
    package_lib = load_package_lib()
    path = tmp_path / "value.json"
    value = {"name": "café", "items": [1, None, True]}
    package_lib.write_json(path, value)
    assert path.read_text(encoding="utf-8") == json.dumps(value, ensure_ascii=False, indent=2) + "\n"
    assert package_lib.load_json(path) == value


def test_package_lib_read_envelope_rejects_non_envelope(tmp_path: Path) -> None:
    package_lib = load_package_lib()
    path = write_json(tmp_path / "value.json", {"name": "x"})
    with pytest.raises(ValueError):
        package_lib.read_envelope(path)


def test_package_lib_read_payload_accepts_raw_and_envelope(tmp_path: Path) -> None:
    package_lib = load_package_lib()
    raw = write_json(tmp_path / "raw.json", {"name": "raw"})
    wrapped = write_json(tmp_path / "wrapped.json", envelope({"name": "wrapped"}))
    assert package_lib.read_payload(raw) == {"name": "raw"}
    assert package_lib.read_payload(wrapped) == {"name": "wrapped"}
    assert package_lib.read_envelope(wrapped)["step"] == "extract_attributes"


DEMO_SKILL = "demo-skill"
DEMO_FRONT_MATTER = "name: demo-skill\ndescription: Demo skill used by the package checker tests."
DEMO_BODY = "# Demo skill\n\nSteps: extract_text, compose_record.\n"
DEFAULT_RECORD = {"schema_version": "1.0", "product_id": "p1", "review_required": False}
SCRIPT_PLACEHOLDER = "#!/usr/bin/env python3\n"


def run_check(package: Path, *, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPTS / "check_package.py"), "--root", str(package)],
        capture_output=True,
        text=True,
        timeout=60,
        cwd=cwd,
    )


def package_json(package: Path, relative: str) -> dict[str, Any]:
    return json.loads((package / relative).read_text(encoding="utf-8"))


def skill_markdown(*, front_matter: str = DEMO_FRONT_MATTER, body: str = DEMO_BODY) -> str:
    return f"---\n{front_matter}\n---\n\n{body}"


def expected_envelope(data: Any, *, step: str = "compose_record") -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "skill": DEMO_SKILL,
        "step": step,
        "status": "ok",
        "data": data,
        "artifacts": [],
        "evidence": [],
        "warnings": [],
        "error": None,
    }


def product_input_schema() -> dict[str, Any]:
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "https://aura.local/skill-packages/demo-skill/references/contracts/product-input.schema.json",
        "title": "Product input",
        "schema_version": "1.0",
        "description": "One product input for the demo package.",
        "type": "object",
        "properties": {
            "product_id": {"type": "string", "minLength": 1},
            "source_uri": {"type": "string", "minLength": 1},
            "marketplace": {"const": "ATVPDKIKX0DER"},
            "locale": {"const": "en_US"},
            "currency": {"const": "USD"},
        },
        "required": ["product_id", "source_uri", "marketplace", "locale", "currency"],
        "additionalProperties": False,
    }


def ocr_text_schema() -> dict[str, Any]:
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "https://aura.local/skill-packages/demo-skill/references/contracts/ocr-text.schema.json",
        "title": "OCR text",
        "schema_version": "1.0",
        "description": "Normalized OCR text for the demo package.",
        "type": "object",
        "properties": {"text": {"type": "string", "minLength": 1}},
        "required": ["text"],
        "additionalProperties": False,
    }


def compose_record_schema() -> dict[str, Any]:
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "https://aura.local/skill-packages/demo-skill/references/contracts/compose-record.schema.json",
        "title": "Compose record",
        "schema_version": "1.0",
        "description": "Final product record for the demo package.",
        "type": "object",
        "properties": {
            "schema_version": {"const": "1.0"},
            "product_id": {"type": "string", "minLength": 1},
            "review_required": {"type": "boolean"},
        },
        "required": ["schema_version", "product_id", "review_required"],
        "additionalProperties": False,
    }


def demo_pipeline() -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "name": DEMO_SKILL,
        "target": {"platform": "amazon", "marketplaces": ["ATVPDKIKX0DER"]},
        "inputs": {"product": {"schema": "references/contracts/product-input.schema.json"}},
        "capabilities": {
            "document.extract_text": {
                "server": "docling",
                "tool": "convert_document_into_docling_document",
                "then": "export_docling_document_to_markdown",
            }
        },
        "steps": [
            {
                "id": "extract_text",
                "executor": "tool",
                "capability": "document.extract_text",
                "input": {
                    "uri": "${inputs.product.source_uri}",
                    "knowledge": "references/knowledge/demo-knowledge",
                },
                "output": {
                    "schema": "references/contracts/ocr-text.schema.json",
                    "on_invalid": "stop",
                },
            },
            {
                "id": "compose_record",
                "executor": "script",
                "script": "scripts/compose_record.py",
                "input": {
                    "attributes": "${steps.extract_text.output.data.text}",
                    "category": {"product_type": "SHIRT"},
                    "completeness": {"missing_required": []},
                    "compliance": {"status": "pass", "findings": []},
                },
                "output": {
                    "schema": "references/contracts/compose-record.schema.json",
                    "on_invalid": "stop",
                },
            },
        ],
    }


def demo_mcp() -> dict[str, Any]:
    return {
        "mcpServers": {
            "docling": {
                "type": "stdio",
                "command": "uvx",
                "args": [
                    "--from",
                    "docling-mcp[local]==2.2.1",
                    "docling-mcp-server",
                    "--transport",
                    "stdio",
                ],
                "env": {"DOCLING_MCP_CONVERSION_MODE": "local"},
            }
        }
    }


def demo_provenance() -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "package": {"name": DEMO_SKILL, "version": "0.1.0"},
        "skills": [
            {"name": DEMO_SKILL, "version": "0.1.0", "source": "owner", "license": "proprietary"}
        ],
        "mcp": [
            {
                "name": "docling",
                "version": "2.2.1",
                "source": "https://github.com/docling-project/docling-mcp",
                "license": "MIT",
                "source_type": "open-source",
                "transport": "stdio",
                "tools": [
                    "convert_document_into_docling_document",
                    "export_docling_document_to_markdown",
                ],
                "health_check": {
                    "description": "Convert one page.",
                    "tool": "convert_document_into_docling_document",
                    "expected": "Markdown is exported",
                },
            }
        ],
        "knowledge": [
            {
                "name": "demo-knowledge",
                "version": "2026.10.0",
                "sensitivity": "internal",
                "license": "demo",
            }
        ],
        "contracts": [
            {"name": "compose-record", "schema_version": "1.0"},
            {"name": "ocr-text", "schema_version": "1.0"},
            {"name": "product-input", "schema_version": "1.0"},
            {"name": "step-result", "schema_version": "1.0"},
        ],
    }


def demo_knowledge_manifest() -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "name": "demo-knowledge",
        "version": "2026.10.0",
        "sensitivity": "internal",
        "license": "demo",
    }


def make_package(
    tmp_path: Path,
    *,
    step_schema: str = "references/contracts/compose-record.schema.json",
    expected_data: dict[str, Any] | None = None,
) -> Path:
    root = tmp_path / DEMO_SKILL
    for relative in (
        "references/contracts",
        "references/examples/case",
        "references/knowledge/demo-knowledge",
        "scripts",
    ):
        (root / relative).mkdir(parents=True, exist_ok=True)
    (root / "SKILL.md").write_text(skill_markdown(), encoding="utf-8")
    write_json(root / "mcp.json", demo_mcp())
    pipeline = demo_pipeline()
    pipeline["steps"][1]["output"]["schema"] = step_schema
    write_json(root / "references/pipeline.json", pipeline)
    write_json(root / "references/provenance.json", demo_provenance())
    write_json(root / "references/contracts/step-result.schema.json", step_result_schema())
    write_json(root / "references/contracts/product-input.schema.json", product_input_schema())
    write_json(root / "references/contracts/ocr-text.schema.json", ocr_text_schema())
    write_json(root / "references/contracts/compose-record.schema.json", compose_record_schema())
    (root / "references/integration.md").write_text(
        "# Integration\n\nRead mcp.json and pipeline.json.\n", encoding="utf-8"
    )
    for name in (
        "validate.py",
        "check_package.py",
        "package_lib.py",
        "normalize_source.py",
        "compose_record.py",
        "run_evals.py",
    ):
        (root / "scripts" / name).write_text(SCRIPT_PLACEHOLDER, encoding="utf-8")
    write_json(root / "references/knowledge/demo-knowledge/manifest.json", demo_knowledge_manifest())
    write_json(
        root / "references/examples/case/input.json",
        {
            "product_id": "case",
            "source_uri": "references/examples/case/source.txt",
            "marketplace": "ATVPDKIKX0DER",
            "locale": "en_US",
            "currency": "USD",
        },
    )
    (root / "references/examples/case/source.txt").write_text("100% cotton shirt.\n", encoding="utf-8")
    write_json(
        root / "references/examples/case/expected.compose_record.json",
        expected_envelope(DEFAULT_RECORD if expected_data is None else expected_data),
    )
    return root


def test_check_package_accepts_minimal_package(tmp_path: Path) -> None:
    package = make_package(tmp_path)
    result = run_check(package)
    assert result.returncode == 0
    report = json.loads(result.stdout)
    assert report["valid"] is True
    assert report["skill"] == "demo-skill"


def test_check_package_rejects_missing_output_schema(tmp_path: Path) -> None:
    package = make_package(tmp_path, step_schema="references/contracts/missing.json")
    result = run_check(package)
    assert result.returncode == 1
    assert "missing.json" in result.stdout


def test_check_package_rejects_invalid_expected_example(tmp_path: Path) -> None:
    package = make_package(tmp_path, expected_data={"unexpected": True})
    result = run_check(package)
    assert result.returncode == 1
    assert "expected.compose_record.json" in result.stdout


def test_check_package_rejects_null_expected_example(tmp_path: Path) -> None:
    package = make_package(tmp_path)
    (package / "references/examples/case/expected.compose_record.json").write_text(
        "null", encoding="utf-8"
    )
    result = run_check(package)
    assert result.returncode == 1
    report = json.loads(result.stdout)
    assert report["valid"] is False
    assert any(
        "expected.compose_record.json" in error and "JSON object" in error
        for error in report["errors"]
    )


def test_check_package_reports_counts_and_no_warnings(tmp_path: Path) -> None:
    package = make_package(tmp_path)
    result = run_check(package)
    report = json.loads(result.stdout)
    assert report["steps"] == 2
    assert report["examples"] == 1
    assert report["warnings"] == []


def test_check_package_runs_by_absolute_path_from_another_cwd(tmp_path: Path) -> None:
    package = make_package(tmp_path)
    result = run_check(package, cwd=tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout)["valid"] is True


def test_check_package_rejects_extra_frontmatter_key(tmp_path: Path) -> None:
    package = make_package(tmp_path)
    (package / "SKILL.md").write_text(
        skill_markdown(front_matter=DEMO_FRONT_MATTER + "\nversion: 1.0"),
        encoding="utf-8",
    )
    result = run_check(package)
    assert result.returncode == 1
    assert "version" in result.stdout


def test_check_package_rejects_skill_name_directory_mismatch(tmp_path: Path) -> None:
    package = make_package(tmp_path)
    (package / "SKILL.md").write_text(
        skill_markdown(front_matter="name: other-skill\ndescription: Demo skill."),
        encoding="utf-8",
    )
    result = run_check(package)
    assert result.returncode == 1
    assert "other-skill" in result.stdout


def test_check_package_rejects_capability_server_absent_from_mcp(tmp_path: Path) -> None:
    package = make_package(tmp_path)
    mcp = package_json(package, "mcp.json")
    mcp["mcpServers"] = {}
    write_json(package / "mcp.json", mcp)
    result = run_check(package)
    assert result.returncode == 1
    assert "docling" in result.stdout


def test_check_package_rejects_sse_server(tmp_path: Path) -> None:
    package = make_package(tmp_path)
    mcp = package_json(package, "mcp.json")
    mcp["mcpServers"]["docling"] = {"type": "sse", "url": "https://example.test/mcp"}
    write_json(package / "mcp.json", mcp)
    result = run_check(package)
    assert result.returncode == 1
    assert "SSE" in result.stdout


def test_check_package_rejects_null_mcp_json(tmp_path: Path) -> None:
    package = make_package(tmp_path)
    (package / "mcp.json").write_text("null", encoding="utf-8")
    result = run_check(package)
    assert result.returncode == 1
    report = json.loads(result.stdout)
    assert report["valid"] is False
    assert any(
        "mcp.json" in error and "JSON object" in error for error in report["errors"]
    )


def test_check_package_rejects_unknown_mcp_entry_key(tmp_path: Path) -> None:
    package = make_package(tmp_path)
    mcp = package_json(package, "mcp.json")
    mcp["mcpServers"]["docling"]["transport"] = "stdio"
    write_json(package / "mcp.json", mcp)
    result = run_check(package)
    assert result.returncode == 1
    assert "transport" in result.stdout


def test_check_package_rejects_literal_secret_in_mcp_env(tmp_path: Path) -> None:
    package = make_package(tmp_path)
    mcp = package_json(package, "mcp.json")
    mcp["mcpServers"]["docling"]["env"] = {"SERVICE_API_KEY": "supersecret"}
    write_json(package / "mcp.json", mcp)
    result = run_check(package)
    assert result.returncode == 1
    assert "SERVICE_API_KEY" in result.stdout


def test_check_package_rejects_unknown_on_invalid_policy(tmp_path: Path) -> None:
    package = make_package(tmp_path)
    pipeline = package_json(package, "references/pipeline.json")
    pipeline["steps"][1]["output"]["on_invalid"] = "ignore"
    write_json(package / "references/pipeline.json", pipeline)
    result = run_check(package)
    assert result.returncode == 1
    assert "ignore" in result.stdout


def test_check_package_rejects_unknown_step_reference(tmp_path: Path) -> None:
    package = make_package(tmp_path)
    pipeline = package_json(package, "references/pipeline.json")
    pipeline["steps"][1]["input"]["attributes"] = "${steps.nope.output.data.text}"
    write_json(package / "references/pipeline.json", pipeline)
    result = run_check(package)
    assert result.returncode == 1
    assert "nope" in result.stdout


def test_check_package_rejects_later_step_reference(tmp_path: Path) -> None:
    package = make_package(tmp_path)
    pipeline = package_json(package, "references/pipeline.json")
    pipeline["steps"][0]["input"]["uri"] = "${steps.compose_record.output.data.uri}"
    write_json(package / "references/pipeline.json", pipeline)
    result = run_check(package)
    assert result.returncode == 1
    assert "later" in result.stdout
    assert "compose_record" in result.stdout


def test_check_package_rejects_missing_script_path(tmp_path: Path) -> None:
    package = make_package(tmp_path)
    pipeline = package_json(package, "references/pipeline.json")
    pipeline["steps"][1]["script"] = "scripts/missing.py"
    write_json(package / "references/pipeline.json", pipeline)
    result = run_check(package)
    assert result.returncode == 1
    assert "missing.py" in result.stdout


def test_check_package_rejects_resource_path_outside_package(tmp_path: Path) -> None:
    package = make_package(tmp_path)
    pipeline = package_json(package, "references/pipeline.json")
    pipeline["steps"][0]["input"]["knowledge"] = "references/../../outside"
    write_json(package / "references/pipeline.json", pipeline)
    result = run_check(package)
    assert result.returncode == 1
    assert "escapes" in result.stdout


def test_check_package_rejects_contract_missing_id_and_version(tmp_path: Path) -> None:
    package = make_package(tmp_path)
    schema = package_json(package, "references/contracts/compose-record.schema.json")
    del schema["$id"]
    del schema["schema_version"]
    write_json(package / "references/contracts/compose-record.schema.json", schema)
    result = run_check(package)
    assert result.returncode == 1
    assert "$id" in result.stdout
    assert "schema_version" in result.stdout


def test_check_package_rejects_contract_url_ref(tmp_path: Path) -> None:
    package = make_package(tmp_path)
    schema = package_json(package, "references/contracts/compose-record.schema.json")
    schema["properties"]["child"] = {"$ref": "https://example.test/other.schema.json"}
    write_json(package / "references/contracts/compose-record.schema.json", schema)
    result = run_check(package)
    assert result.returncode == 1
    assert "package-relative" in result.stdout


def test_check_package_reports_unresolvable_ref_in_expected_data_schema(
    tmp_path: Path,
) -> None:
    package = make_package(tmp_path)
    schema = package_json(package, "references/contracts/compose-record.schema.json")
    schema["properties"]["product_id"]["$ref"] = "https://example.test/other.schema.json"
    write_json(package / "references/contracts/compose-record.schema.json", schema)
    result = run_check(package)
    assert result.returncode == 1, result.stdout + result.stderr
    report = json.loads(result.stdout)
    assert report["valid"] is False
    assert "errors" in report
    assert any("External $ref" in error for error in report["errors"])


def test_check_package_reports_unresolvable_ref_in_input_product_schema(
    tmp_path: Path,
) -> None:
    package = make_package(tmp_path)
    schema = package_json(package, "references/contracts/product-input.schema.json")
    schema["properties"]["product_id"]["$ref"] = "https://example.test/other.schema.json"
    write_json(package / "references/contracts/product-input.schema.json", schema)
    result = run_check(package)
    assert result.returncode == 1, result.stdout + result.stderr
    report = json.loads(result.stdout)
    assert report["valid"] is False
    assert "errors" in report
    assert any("External $ref" in error for error in report["errors"])


def test_check_package_rejects_step_id_absent_from_skill_md(tmp_path: Path) -> None:
    package = make_package(tmp_path)
    (package / "SKILL.md").write_text(
        skill_markdown(body="# Demo skill\n\nOnly extract_text is documented.\n"),
        encoding="utf-8",
    )
    result = run_check(package)
    assert result.returncode == 1
    assert "compose_record" in result.stdout


def test_check_package_rejects_missing_required_file(tmp_path: Path) -> None:
    package = make_package(tmp_path)
    (package / "references/integration.md").unlink()
    result = run_check(package)
    assert result.returncode == 1
    assert "integration.md" in result.stdout


def test_check_package_rejects_missing_package_lib_script(tmp_path: Path) -> None:
    package = make_package(tmp_path)
    (package / "scripts/package_lib.py").unlink()
    result = run_check(package)
    assert result.returncode == 1
    report = json.loads(result.stdout)
    assert report["valid"] is False
    assert any("scripts/package_lib.py" in error for error in report["errors"])


def test_check_package_rejects_knowledge_manifest_name_mismatch(tmp_path: Path) -> None:
    package = make_package(tmp_path)
    manifest = package_json(package, "references/knowledge/demo-knowledge/manifest.json")
    manifest["name"] = "other-knowledge"
    write_json(package / "references/knowledge/demo-knowledge/manifest.json", manifest)
    result = run_check(package)
    assert result.returncode == 1
    assert "manifest.json" in result.stdout
    assert "other-knowledge" in result.stdout


def test_check_package_rejects_created_at_in_provenance(tmp_path: Path) -> None:
    package = make_package(tmp_path)
    provenance = package_json(package, "references/provenance.json")
    provenance["package"]["created_at"] = "2026-10-26T00:00:00Z"
    write_json(package / "references/provenance.json", provenance)
    result = run_check(package)
    assert result.returncode == 1
    assert "created_at" in result.stdout


def test_check_package_rejects_invalid_example_input(tmp_path: Path) -> None:
    package = make_package(tmp_path)
    input_data = package_json(package, "references/examples/case/input.json")
    input_data["marketplace"] = "INVALID"
    write_json(package / "references/examples/case/input.json", input_data)
    result = run_check(package)
    assert result.returncode == 1
    assert "input.json" in result.stdout


def test_check_package_rejects_source_uri_outside_package(tmp_path: Path) -> None:
    package = make_package(tmp_path)
    outside = tmp_path / "outside.txt"
    outside.write_text("outside\n", encoding="utf-8")
    input_data = package_json(package, "references/examples/case/input.json")
    input_data["source_uri"] = str(outside)
    write_json(package / "references/examples/case/input.json", input_data)
    result = run_check(package)
    assert result.returncode == 1
    assert "source_uri" in result.stdout
