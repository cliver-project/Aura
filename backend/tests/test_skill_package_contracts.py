"""Contract tests for the Flow B output schemas exported with the skill package.

The eight Draft 2020-12 contracts under ``references/contracts`` constrain the
``data`` object of every Flow B step plus the shared ``step-result`` envelope.
The tests load the package's own standard-library validator in process, so the
contracts are exercised exactly as an enterprise runtime uses them.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
BUNDLE = REPO_ROOT / "bundles/product-attribute-structuring/skill"
CONTRACTS = BUNDLE / "references/contracts"
VALIDATE_SCRIPT = BUNDLE / "scripts/validate.py"

DRAFT_2020_12 = "https://json-schema.org/draft/2020-12/schema"
ID_PREFIX = (
    "https://aura.local/skill-packages/product-attribute-structuring/references/contracts"
)
MARKETPLACE = "ATVPDKIKX0DER"

CONTRACT_NAMES = (
    "step-result",
    "product-input",
    "ocr-text",
    "product-attributes",
    "category-mapping",
    "completeness-report",
    "compliance-report",
    "product-record",
)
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
ATTRIBUTE_KEYS = {
    "material",
    "color",
    "size",
    "department",
    "target_gender",
    "age_range_description",
    "apparel_size_system",
    "apparel_size_class",
    "style",
    "pattern",
    "neck_style",
    "sleeve_length",
    "fit",
    "length",
    "care_instructions",
    "country_of_origin",
}
EVIDENCE = {"source": "source.txt", "locator": "chars:0-11", "quote": "100% cotton"}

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


def validate_with(name: str, instance: Any) -> list[dict[str, str]]:
    return _validator().validate_instance(instance, load_contract(name), contract_path(name))


def object_schemas(node: Any, path: str = "$") -> list[tuple[str, dict[str, Any]]]:
    """Collect every schema that describes an object, with its document path.

    ``$defs`` and ``properties`` maps are containers, not payload objects, so
    they are traversed but never yielded themselves.
    """
    found: list[tuple[str, dict[str, Any]]] = []
    if isinstance(node, dict):
        if node.get("type") == "object" or "properties" in node:
            found.append((path, node))
        for key, value in node.items():
            found.extend(object_schemas(value, f"{path}.{key}"))
    elif isinstance(node, list):
        for index, value in enumerate(node):
            found.extend(object_schemas(value, f"{path}[{index}]"))
    return found


def iter_refs(node: Any) -> list[str]:
    refs: list[str] = []
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "$ref" and isinstance(value, str):
                refs.append(value)
            else:
                refs.extend(iter_refs(value))
    elif isinstance(node, list):
        for value in node:
            refs.extend(iter_refs(value))
    return refs


def step_envelope(data: Any | None = None, **overrides: Any) -> dict[str, Any]:
    value: dict[str, Any] = {
        "schema_version": "1.0",
        "skill": "product-attribute-structuring",
        "step": "extract_attributes",
        "status": "ok",
        "data": {} if data is None else data,
        "artifacts": [],
        "evidence": [],
        "warnings": [],
        "error": None,
    }
    value.update(overrides)
    return value


def product_input(**overrides: Any) -> dict[str, Any]:
    value: dict[str, Any] = {
        "product_id": "case-001",
        "source_uri": "references/examples/clean-shirt/source.txt",
        "marketplace": MARKETPLACE,
        "locale": "en_US",
        "currency": "USD",
    }
    value.update(overrides)
    return value


def ocr_text(**overrides: Any) -> dict[str, Any]:
    value: dict[str, Any] = {
        "text": "Material: 100% cotton",
        "tables": [{"page": 1, "rows": [["Material", "100% cotton"]]}],
        "source": {"name": "source.txt", "kind": "text"},
    }
    value.update(overrides)
    return value


def attribute_entry(**overrides: Any) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "value": "cotton",
        "raw": "100% cotton",
        "unit": None,
        "confidence": 0.97,
        "evidence": [dict(EVIDENCE)],
    }
    entry.update(overrides)
    return entry


def product_attributes(attributes: dict[str, Any], **overrides: Any) -> dict[str, Any]:
    value: dict[str, Any] = {
        "product_id": "p1",
        "marketplace": MARKETPLACE,
        "attributes": attributes,
    }
    value.update(overrides)
    return value


def category_mapping(**overrides: Any) -> dict[str, Any]:
    value: dict[str, Any] = {
        "product_type": "SHIRT",
        "path": ["Clothing, Shoes & Jewelry", "Men", "Clothing", "Shirts"],
        "confidence": 0.91,
    }
    value.update(overrides)
    return value


def completeness_report(**overrides: Any) -> dict[str, Any]:
    value: dict[str, Any] = {
        "product_type": "SHIRT",
        "complete": True,
        "missing_required": [],
        "warnings": [],
    }
    value.update(overrides)
    return value


def finding(**overrides: Any) -> dict[str, Any]:
    value: dict[str, Any] = {
        "rule_id": "amazon-us-apparel-size-system",
        "severity": "warning",
        "result": "pass",
        "message": "Size system is consistent with the size value.",
        "evidence_url": "https://sellercentral.amazon.com/help/hub/reference/external",
    }
    value.update(overrides)
    return value


def compliance_report(**overrides: Any) -> dict[str, Any]:
    value: dict[str, Any] = {"status": "pass", "findings": []}
    value.update(overrides)
    return value


def product_record(**overrides: Any) -> dict[str, Any]:
    value: dict[str, Any] = {
        "schema_version": "1.0",
        "product_id": "case-001",
        "marketplace": MARKETPLACE,
        "category": category_mapping(),
        "attributes": {
            "material": attribute_entry(),
            "color": attribute_entry(value="navy", raw="navy blue"),
        },
        "missing_required": [],
        "compliance": compliance_report(),
        "review_required": False,
    }
    value.update(overrides)
    return value


# -- contract shape ---------------------------------------------------------


@pytest.mark.parametrize("name", CONTRACT_NAMES)
def test_contract_file_exists(name: str) -> None:
    assert contract_path(name).is_file()


@pytest.mark.parametrize("name", CONTRACT_NAMES)
def test_contract_metadata_is_canonical(name: str) -> None:
    schema = load_contract(name)
    assert schema["$schema"] == DRAFT_2020_12
    assert schema["$id"] == f"{ID_PREFIX}/{name}.schema.json"
    assert isinstance(schema["title"], str) and schema["title"].strip()
    assert schema["schema_version"] == "1.0"
    assert isinstance(schema["description"], str) and schema["description"].strip()
    assert schema["type"] == "object"


@pytest.mark.parametrize("name", CONTRACT_NAMES)
def test_every_object_schema_is_closed(name: str) -> None:
    schema = load_contract(name)
    # The envelope payload is the one intentionally open object: every step
    # defines its own data shape through a separate contract.
    open_paths = {"$.properties.data"} if name == "step-result" else set()
    offenders = [
        path
        for path, node in object_schemas(schema)
        if path not in open_paths and node.get("additionalProperties") is not False
    ]
    assert offenders == []


@pytest.mark.parametrize("name", CONTRACT_NAMES)
def test_cross_file_refs_are_package_relative(name: str) -> None:
    for reference in iter_refs(load_contract(name)):
        if reference.startswith("#"):
            continue
        file_part = reference.partition("#")[0]
        assert "://" not in file_part
        assert not Path(file_part).is_absolute()
        assert ".." not in Path(file_part).parts
        assert (CONTRACTS / file_part).is_file()


# -- step-result ------------------------------------------------------------


@pytest.mark.parametrize("status", ["ok", "needs_review", "failed"])
def test_step_result_accepts_each_status(status: str) -> None:
    assert validate_with("step-result", step_envelope(status=status)) == []


def test_step_result_rejects_unknown_status() -> None:
    assert validate_with("step-result", step_envelope(status="done"))


@pytest.mark.parametrize("key", ENVELOPE_KEYS)
def test_step_result_requires_every_envelope_key(key: str) -> None:
    value = step_envelope()
    del value[key]
    assert validate_with("step-result", value)


def test_step_result_rejects_extra_envelope_keys() -> None:
    assert validate_with("step-result", step_envelope(extra=1))


def test_step_result_data_is_an_open_object() -> None:
    schema = load_contract("step-result")
    assert schema["properties"]["data"]["type"] == "object"
    assert "additionalProperties" not in schema["properties"]["data"]
    assert validate_with(
        "step-result", step_envelope(data={"arbitrary": [1, {"nested": True}]})
    ) == []
    assert validate_with("step-result", step_envelope(data=[1, 2]))


def test_step_result_step_and_skill_must_be_non_empty() -> None:
    assert validate_with("step-result", step_envelope(skill=""))
    assert validate_with("step-result", step_envelope(step=""))


def test_step_result_accepts_artifacts_evidence_and_error() -> None:
    value = step_envelope(
        artifacts=[
            {"uri": "references/output.json", "sha256": "a" * 64},
            {"uri": "file:///tmp/report.txt", "sha256": "b" * 64, "media_type": "text/plain"},
        ],
        evidence=[dict(EVIDENCE)],
        error={"code": "invalid_source", "message": "source_uri does not resolve"},
    )
    assert validate_with("step-result", value) == []

    with_details = step_envelope(error={"code": "c", "message": "m", "details": {}})
    assert validate_with("step-result", with_details) == []


def test_step_result_rejects_invalid_artifact() -> None:
    missing_hash = step_envelope(artifacts=[{"uri": "references/output.json"}])
    assert validate_with("step-result", missing_hash)
    short_hash = step_envelope(artifacts=[{"uri": "references/output.json", "sha256": "abc"}])
    assert validate_with("step-result", short_hash)
    extra_key = step_envelope(
        artifacts=[{"uri": "x", "sha256": "a" * 64, "size": 1}]
    )
    assert validate_with("step-result", extra_key)


def test_step_result_rejects_invalid_evidence() -> None:
    assert validate_with("step-result", step_envelope(evidence=[{"source": "s", "locator": "l"}]))
    assert validate_with("step-result", step_envelope(evidence=[{"source": "s", "quote": "q"}]))
    assert validate_with(
        "step-result",
        step_envelope(evidence=[{"source": "s", "locator": "l", "quote": "q", "page": 1}]),
    )


def test_step_result_rejects_invalid_error() -> None:
    assert validate_with("step-result", step_envelope(error={"code": "x"}))
    assert validate_with("step-result", step_envelope(error="oops"))
    assert validate_with("step-result", step_envelope(error={"code": "x", "message": "m", "x": 1}))


def test_step_result_warnings_must_be_strings() -> None:
    assert validate_with("step-result", step_envelope(warnings=[1]))


# -- product-input ----------------------------------------------------------


def test_product_input_accepts_required_fields() -> None:
    assert validate_with("product-input", product_input()) == []


@pytest.mark.parametrize("hint", ["SHIRT", "DRESS"])
def test_product_input_accepts_optional_category_hint(hint: str) -> None:
    assert validate_with("product-input", product_input(category_hint=hint)) == []


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("marketplace", "A1F83G8C2ARO7P"),
        ("locale", "en-US"),
        ("currency", "EUR"),
        ("category_hint", "HAT"),
    ],
)
def test_product_input_rejects_invalid_enums(field: str, value: str) -> None:
    assert validate_with("product-input", product_input(**{field: value}))


@pytest.mark.parametrize(
    "key", ["product_id", "source_uri", "marketplace", "locale", "currency"]
)
def test_product_input_requires_each_field(key: str) -> None:
    value = product_input()
    del value[key]
    assert validate_with("product-input", value)


def test_product_input_rejects_extra_keys() -> None:
    assert validate_with("product-input", product_input(brand="Acme"))


# -- ocr-text ---------------------------------------------------------------


def test_ocr_text_accepts_text_tables_and_source() -> None:
    assert validate_with("ocr-text", ocr_text()) == []


def test_ocr_text_page_count_is_optional() -> None:
    assert validate_with(
        "ocr-text", ocr_text(source={"name": "scan.pdf", "kind": "pdf", "page_count": 2})
    ) == []


@pytest.mark.parametrize("kind", ["image", "pdf"])
def test_ocr_text_accepts_source_kinds(kind: str) -> None:
    assert validate_with("ocr-text", ocr_text(source={"name": "source", "kind": kind})) == []


def test_ocr_text_rejects_unknown_source_kind() -> None:
    assert validate_with("ocr-text", ocr_text(source={"name": "source", "kind": "docx"}))


def test_ocr_text_rejects_non_string_table_cells() -> None:
    tables = [{"page": 1, "rows": [["Material", 100]]}]
    assert validate_with("ocr-text", ocr_text(tables=tables))


def test_ocr_text_requires_tables_and_source() -> None:
    value = ocr_text()
    del value["tables"]
    assert validate_with("ocr-text", value)
    value = ocr_text()
    del value["source"]
    assert validate_with("ocr-text", value)
    assert validate_with("ocr-text", ocr_text(source={"kind": "text"}))


def test_ocr_text_rejects_extra_keys() -> None:
    assert validate_with("ocr-text", ocr_text(language="en"))


def test_ocr_text_rejects_non_positive_pages() -> None:
    assert validate_with("ocr-text", ocr_text(tables=[{"page": 0, "rows": []}]))
    assert validate_with(
        "ocr-text", ocr_text(source={"name": "scan.pdf", "kind": "pdf", "page_count": 0})
    )


# -- product-attributes -----------------------------------------------------


def test_product_attributes_reject_unknown_and_require_evidence() -> None:
    good = {
        "product_id": "p1",
        "marketplace": "ATVPDKIKX0DER",
        "attributes": {
            "material": {
                "value": "cotton",
                "raw": "100% cotton",
                "unit": None,
                "confidence": 0.97,
                "evidence": [
                    {"source": "source.txt", "locator": "chars:0-11", "quote": "100% cotton"}
                ],
            }
        },
    }
    assert validate_with("product-attributes", good) == []
    bad = {
        "product_id": "p1",
        "marketplace": "ATVPDKIKX0DER",
        "attributes": {
            "material": {
                "value": "cotton",
                "raw": "cotton",
                "confidence": 0.9,
                "evidence": [],
            }
        },
    }
    assert validate_with("product-attributes", bad)


def test_product_attributes_accept_every_attribute_key() -> None:
    attributes = {key: attribute_entry() for key in sorted(ATTRIBUTE_KEYS)}
    assert validate_with("product-attributes", product_attributes(attributes)) == []


def test_product_attributes_reject_unknown_attribute_key() -> None:
    assert validate_with("product-attributes", product_attributes({"fabric": attribute_entry()}))


@pytest.mark.parametrize("key", ["value", "raw", "unit", "confidence", "evidence"])
def test_attribute_entry_requires_every_field(key: str) -> None:
    entry = attribute_entry()
    del entry[key]
    assert validate_with("product-attributes", product_attributes({"material": entry}))


def test_attribute_entry_rejects_extra_fields() -> None:
    entry = attribute_entry(source="source.txt")
    assert validate_with("product-attributes", product_attributes({"material": entry}))


def test_attribute_entry_value_accepts_string_or_number() -> None:
    assert validate_with(
        "product-attributes", product_attributes({"size": attribute_entry(value=32)})
    ) == []
    assert validate_with(
        "product-attributes", product_attributes({"size": attribute_entry(value=True)})
    )


@pytest.mark.parametrize(("confidence", "valid"), [(0, True), (1, True), (-0.01, False), (1.01, False)])
def test_attribute_entry_confidence_bounds(confidence: float, valid: bool) -> None:
    errors = validate_with(
        "product-attributes", product_attributes({"material": attribute_entry(confidence=confidence)})
    )
    assert (errors == []) is valid


def test_attribute_entry_evidence_items_require_all_fields() -> None:
    for key in ("source", "locator", "quote"):
        evidence = dict(EVIDENCE)
        del evidence[key]
        entry = attribute_entry(evidence=[evidence])
        assert validate_with("product-attributes", product_attributes({"material": entry}))


def test_product_attributes_marketplace_is_pinned() -> None:
    assert validate_with("product-attributes", product_attributes({"material": attribute_entry()}, marketplace="X"))


# -- category-mapping -------------------------------------------------------


@pytest.mark.parametrize("product_type", ["SHIRT", "DRESS"])
def test_category_mapping_accepts_product_types(product_type: str) -> None:
    assert validate_with("category-mapping", category_mapping(product_type=product_type)) == []


def test_category_mapping_requires_non_empty_string_path() -> None:
    assert validate_with("category-mapping", category_mapping(path=[]))
    assert validate_with("category-mapping", category_mapping(path=[1, 2]))
    assert validate_with("category-mapping", category_mapping(path=[""]))


def test_category_mapping_rejects_unknown_product_type() -> None:
    assert validate_with("category-mapping", category_mapping(product_type="HAT"))


@pytest.mark.parametrize("confidence", [-0.01, 1.01])
def test_category_mapping_confidence_bounds(confidence: float) -> None:
    assert validate_with("category-mapping", category_mapping(confidence=confidence))


def test_category_mapping_rejects_extra_keys() -> None:
    assert validate_with("category-mapping", category_mapping(source="taxonomy.json"))


# -- completeness-report ----------------------------------------------------


def test_completeness_report_accepts_complete_and_incomplete() -> None:
    assert validate_with("completeness-report", completeness_report()) == []
    incomplete = completeness_report(
        complete=False,
        missing_required=["material", "size"],
        warnings=["Size system missing"],
    )
    assert validate_with("completeness-report", incomplete) == []


def test_completeness_report_rejects_non_boolean_complete() -> None:
    assert validate_with("completeness-report", completeness_report(complete="yes"))


def test_completeness_report_requires_string_lists() -> None:
    assert validate_with("completeness-report", completeness_report(missing_required=[1]))
    assert validate_with("completeness-report", completeness_report(warnings=[None]))
    value = completeness_report()
    del value["warnings"]
    assert validate_with("completeness-report", value)


def test_completeness_report_rejects_unknown_product_type() -> None:
    assert validate_with("completeness-report", completeness_report(product_type="HAT"))


def test_completeness_report_rejects_extra_keys() -> None:
    assert validate_with("completeness-report", completeness_report(score=1))


# -- compliance-report ------------------------------------------------------


def test_compliance_report_accepts_every_result() -> None:
    assert validate_with("compliance-report", compliance_report()) == []
    findings = [
        finding(rule_id="r1", severity="blocking", result="block"),
        finding(rule_id="r2", severity="warning", result="warning"),
        finding(rule_id="r3", severity="warning", result="not_applicable"),
        finding(rule_id="r4", severity="blocking", result="pass"),
    ]
    assert validate_with("compliance-report", compliance_report(status="block", findings=findings)) == []


def test_compliance_report_rejects_unknown_status() -> None:
    assert validate_with("compliance-report", compliance_report(status="fail"))


@pytest.mark.parametrize("severity", ["block", "info", "BLOCKING"])
def test_compliance_report_rejects_unknown_severity(severity: str) -> None:
    assert validate_with("compliance-report", compliance_report(findings=[finding(severity=severity)]))


@pytest.mark.parametrize("result", ["fail", "passed", "APPLICABLE"])
def test_compliance_report_rejects_unknown_result(result: str) -> None:
    assert validate_with("compliance-report", compliance_report(findings=[finding(result=result)]))


@pytest.mark.parametrize("key", ["rule_id", "severity", "result", "message", "evidence_url"])
def test_compliance_finding_requires_every_field(key: str) -> None:
    value = finding()
    del value[key]
    assert validate_with("compliance-report", compliance_report(findings=[value]))


def test_compliance_finding_rejects_extra_fields() -> None:
    value = finding(target="material")
    assert validate_with("compliance-report", compliance_report(findings=[value]))


def test_compliance_report_rejects_extra_keys() -> None:
    assert validate_with("compliance-report", compliance_report(checked_at="2026-10-26"))


# -- product-record ---------------------------------------------------------


def test_product_record_reuses_the_shared_attribute_map() -> None:
    record = load_contract("product-record")
    source = load_contract("product-attributes")
    attributes = source["$defs"]["attributeMap"]
    assert source["properties"]["attributes"] == {"$ref": "#/$defs/attributeMap"}
    assert record["properties"]["attributes"] == {
        "$ref": "product-attributes.schema.json#/$defs/attributeMap"
    }
    assert "$defs" not in record
    assert set(attributes["properties"]) == ATTRIBUTE_KEYS
    assert attributes["additionalProperties"] is False
    for entry in attributes["properties"].values():
        assert entry == {"$ref": "#/$defs/attributeEntry"}
    listed = {
        name for _, node in object_schemas(record) for name in node.get("properties", {})
    }
    assert listed.isdisjoint(ATTRIBUTE_KEYS)


def test_product_record_references_category_and_compliance_contracts() -> None:
    record = load_contract("product-record")
    assert record["properties"]["category"] == {"$ref": "category-mapping.schema.json"}
    assert record["properties"]["compliance"] == {"$ref": "compliance-report.schema.json"}


def test_product_record_accepts_a_complete_record() -> None:
    assert validate_with("product-record", product_record()) == []
    reviewed = product_record(
        missing_required=["size"],
        compliance=compliance_report(status="block", findings=[finding(result="block")]),
        review_required=True,
    )
    assert validate_with("product-record", reviewed) == []


def test_product_record_accepts_every_attribute_key() -> None:
    attributes = {key: attribute_entry() for key in sorted(ATTRIBUTE_KEYS)}
    assert validate_with("product-record", product_record(attributes=attributes)) == []


def test_product_record_rejects_unknown_attribute() -> None:
    assert validate_with("product-record", product_record(attributes={"fabric": attribute_entry()}))


def test_product_record_rejects_invalid_nested_category() -> None:
    assert validate_with("product-record", product_record(category=category_mapping(confidence=1.5)))
    assert validate_with("product-record", product_record(category=category_mapping(product_type="HAT")))


def test_product_record_rejects_invalid_nested_compliance() -> None:
    assert validate_with("product-record", product_record(compliance=compliance_report(status="fail")))
    assert validate_with(
        "product-record",
        product_record(compliance=compliance_report(findings=[finding(result="fail")])),
    )


@pytest.mark.parametrize(
    "key",
    [
        "schema_version",
        "product_id",
        "marketplace",
        "category",
        "attributes",
        "missing_required",
        "compliance",
        "review_required",
    ],
)
def test_product_record_requires_every_field(key: str) -> None:
    value = product_record()
    del value[key]
    assert validate_with("product-record", value)


def test_product_record_rejects_extra_keys() -> None:
    assert validate_with("product-record", product_record(source_uri="source.txt"))


def test_product_record_schema_version_is_pinned() -> None:
    assert validate_with("product-record", product_record(schema_version="2.0"))


def test_product_record_review_required_is_boolean() -> None:
    assert validate_with("product-record", product_record(review_required="yes"))


def test_product_record_marketplace_is_pinned() -> None:
    assert validate_with("product-record", product_record(marketplace="A1F83G8C2ARO7P"))
