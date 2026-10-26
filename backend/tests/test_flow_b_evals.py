"""Golden-case tests for the Flow B product-attribute-structuring harness.

The seven cases under ``bundles/product-attribute-structuring/evals`` are the
harness's own eval set. They are copied into every exported package as
``references/examples/<case>/``, so ``source_uri`` uses that package-relative
path even though the cases are authored under ``evals``. These tests validate
the case structure and every expected output against the packaged contracts;
they do not execute the deterministic scripts (a later Phase 2 runner does).
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
BUNDLE = REPO_ROOT / "bundles/product-attribute-structuring"
EVALS = BUNDLE / "evals"
CONTRACTS = BUNDLE / "skill/references/contracts"
VALIDATE_SCRIPT = BUNDLE / "skill/scripts/validate.py"

CASES = {
    "clean-shirt": ("SHIRT", [], "pass", False),
    "messy-copy": ("SHIRT", [], "pass", False),
    "ocr-dress": ("DRESS", [], "pass", False),
    "missing-fields": ("SHIRT", ["material", "size", "department", "target_gender",
                                 "age_range_description", "apparel_size_system",
                                 "apparel_size_class", "style", "pattern", "neck_style",
                                 "sleeve_length", "length"], "pass", True),
    "ambiguous-material": ("SHIRT", [], "warning", True),
    "category-mismatch": ("DRESS", [], "pass", False),
    "numeric-size": ("DRESS", [], "pass", False),
}

CASE_FILES = {
    "input.json",
    "source.txt",
    "expected.extract_attributes.json",
    "expected.compose_record.json",
}

EXPECTED_OUTPUTS = {
    "expected.extract_attributes.json": ("extract_attributes", "product-attributes"),
    "expected.compose_record.json": ("compose_record", "product-record"),
}

ENVELOPE_KEYS = {
    "schema_version",
    "skill",
    "step",
    "status",
    "data",
    "artifacts",
    "evidence",
    "warnings",
    "error",
}

_VALIDATOR: ModuleType | None = None


def _validator() -> ModuleType:
    """Load ``validate.py`` in process without writing bytecode into the bundle."""
    global _VALIDATOR
    if _VALIDATOR is None:
        spec = importlib.util.spec_from_file_location("package_validate", str(VALIDATE_SCRIPT))
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        previous = sys.dont_write_bytecode
        sys.dont_write_bytecode = True
        try:
            spec.loader.exec_module(module)
        finally:
            sys.dont_write_bytecode = previous
        _VALIDATOR = module
    return _VALIDATOR


def contract_path(name: str) -> Path:
    return CONTRACTS / f"{name}.schema.json"


def load_contract(name: str) -> dict[str, Any]:
    return _validator().load_schema(contract_path(name))


def assert_valid(name: str, instance: Any) -> None:
    errors = _validator().validate_instance(
        instance, load_contract(name), contract_path(name)
    )
    assert errors == [], f"{name}: {errors}"


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def test_every_case_has_contract_valid_expected_outputs() -> None:
    for case, (product_type, missing, status, review) in CASES.items():
        case_dir = EVALS / case
        input_data = read_json(case_dir / "input.json")
        assert input_data["marketplace"] == "ATVPDKIKX0DER"
        record = read_json(case_dir / "expected.compose_record.json")
        assert record["step"] == "compose_record"
        assert record["status"] == ("needs_review" if review else "ok")
        assert record["data"]["schema_version"] == "1.0"
        assert record["data"]["category"]["product_type"] == product_type
        assert record["data"]["missing_required"] == missing
        assert record["data"]["compliance"]["status"] == status
        assert record["data"]["review_required"] is review
        for attribute in record["data"]["attributes"].values():
            assert attribute["evidence"]


def test_every_case_contains_exactly_the_four_golden_files() -> None:
    for case in CASES:
        case_dir = EVALS / case
        assert {path.name for path in case_dir.iterdir()} == CASE_FILES


def test_inputs_match_the_product_input_contract_and_reference_the_exported_source() -> None:
    for case in CASES:
        case_dir = EVALS / case
        input_data = read_json(case_dir / "input.json")
        assert input_data["product_id"] == case
        assert input_data["source_uri"] == f"references/examples/{case}/source.txt"
        assert (case_dir / "source.txt").read_text(encoding="utf-8").strip()
        assert_valid("product-input", input_data)


def test_expected_envelopes_match_step_result_and_step_data_contracts() -> None:
    for case in CASES:
        case_dir = EVALS / case
        for file_name, (step, data_contract) in EXPECTED_OUTPUTS.items():
            expected = read_json(case_dir / file_name)
            assert set(expected) == ENVELOPE_KEYS
            assert expected["schema_version"] == "1.0"
            assert expected["skill"] == "product-attribute-structuring"
            assert expected["step"] == step
            assert expected["error"] is None
            assert_valid("step-result", expected)
            assert_valid(data_contract, expected["data"])


def test_extract_attributes_envelopes_use_the_extract_step_and_succeed() -> None:
    for case in CASES:
        expected = read_json(EVALS / case / "expected.extract_attributes.json")
        assert expected["step"] == "extract_attributes"
        assert expected["status"] == "ok"


def test_evidence_spans_quote_the_case_source() -> None:
    for case in CASES:
        source = (EVALS / case / "source.txt").read_text(encoding="utf-8")
        for file_name in EXPECTED_OUTPUTS:
            data = read_json(EVALS / case / file_name)["data"]
            for name, attribute in data["attributes"].items():
                assert attribute["evidence"], f"{case}/{file_name}: {name} has no evidence"
                for span in attribute["evidence"]:
                    assert span["source"] == "source.txt"
                    assert span["locator"]
                    assert span["quote"] in source, (
                        f"{case}/{file_name}: {name} quote {span['quote']!r} "
                        "is not an exact substring of source.txt"
                    )
