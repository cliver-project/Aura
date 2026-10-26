"""Tests for the Flow B deterministic scripts.

Task 6 adds the five CLIs that run between agent steps in the
product-attribute-structuring skill: ``normalize_source``, ``normalize_units``,
``check_completeness``, ``rules``, and ``compose_record``. Every successful
output is checked against its contract with ``validate.py``.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = REPO_ROOT / "bundles/product-attribute-structuring/skill/scripts"
CONTRACTS = REPO_ROOT / "bundles/product-attribute-structuring/skill/references/contracts"


def run_script(name: str, *args: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    return subprocess.run(
        [sys.executable, str(SCRIPTS / name), *args],
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
    )


def write_json(path: Path, value: object) -> Path:
    path.write_text(json.dumps(value), encoding="utf-8")
    return path


def envelope(
    step: str,
    data: Any,
    *,
    status: str = "ok",
    warnings: list[str] | None = None,
    error: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "skill": "product-attribute-structuring",
        "step": step,
        "status": status,
        "data": data,
        "artifacts": [],
        "evidence": [],
        "warnings": [] if warnings is None else warnings,
        "error": error,
    }


def entry(
    value: Any,
    confidence: float,
    *,
    raw: str | None = None,
    unit: str | None = None,
    evidence: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    raw_text = str(value) if raw is None else raw
    return {
        "value": value,
        "raw": raw_text,
        "unit": unit,
        "confidence": confidence,
        "evidence": (
            [{"source": "supplier.txt", "locator": "line 1", "quote": raw_text}]
            if evidence is None
            else evidence
        ),
    }


def vocabulary() -> dict[str, dict[str, str]]:
    return {
        "units": {"inches": "in"},
        "materials": {"100% cotton": "cotton", "cotton blend": "cotton blend"},
        "colors": {"navy blue": "navy"},
        "sizes": {"medium": "M", "32": "32"},
        "genders": {"men": "Male"},
        "size_classes": {"M": "Alpha", "32": "Numeric"},
        "size_systems": {"ATVPDKIKX0DER": "US"},
    }


def attributes_payload(
    attributes: dict[str, Any],
    *,
    product_id: str = "p1",
    marketplace: str = "ATVPDKIKX0DER",
) -> dict[str, Any]:
    return {"product_id": product_id, "marketplace": marketplace, "attributes": attributes}


def category_payload(product_type: str = "SHIRT") -> dict[str, Any]:
    return {
        "product_type": product_type,
        "path": ["Clothing", product_type],
        "confidence": 0.9,
    }


def taxonomy_payload() -> dict[str, Any]:
    return {
        "marketplace": "ATVPDKIKX0DER",
        "product_types": [
            {
                "id": "SHIRT",
                "path": ["Clothing", "Shirts"],
                "required_attributes": ["material", "color", "size", "target_gender"],
                "optional_attributes": ["fit"],
            },
            {
                "id": "DRESS",
                "path": ["Clothing", "Dresses"],
                "required_attributes": ["material", "color", "size"],
                "optional_attributes": ["fit"],
            },
        ],
    }


def completeness_payload(missing: list[str], product_type: str = "SHIRT") -> dict[str, Any]:
    return {
        "product_type": product_type,
        "complete": not missing,
        "missing_required": missing,
        "warnings": [],
    }


def compliance_payload(status: str = "pass", findings: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {"status": status, "findings": [] if findings is None else findings}


def blocking_finding() -> dict[str, Any]:
    return {
        "rule_id": "size-implies-size-system",
        "severity": "blocking",
        "result": "block",
        "message": "Every size must declare a size system.",
        "evidence_url": "https://sellercentral.amazon.com/help/hub/reference/size-implies-size-system",
    }


def rule(
    rule_id: str,
    check: dict[str, Any],
    *,
    severity: str = "blocking",
    marketplace: str = "ATVPDKIKX0DER",
    category_scope: tuple[str, ...] = ("apparel",),
    requirement: str | None = None,
) -> dict[str, Any]:
    return {
        "id": rule_id,
        "platform": "amazon",
        "marketplace": marketplace,
        "category_scope": list(category_scope),
        "requirement": requirement if requirement is not None else f"Requirement for {rule_id}.",
        "severity": severity,
        "evidence": {
            "source": "Amazon Seller Central",
            "url": f"https://sellercentral.amazon.com/help/hub/reference/{rule_id}",
            "retrieved_at": "2026-10-26",
        },
        "check": check,
    }


def size_system_rule(*, severity: str = "blocking") -> dict[str, Any]:
    return rule(
        "size-implies-size-system",
        {"target": "size", "operator": "implies", "other": "apparel_size_system"},
        severity=severity,
    )


def write_rule_files(directory: Path, files: dict[str, list[dict[str, Any]]]) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    for name, rules in files.items():
        write_json(directory / name, {"schema_version": "1.0", "rules": rules})
    return directory


def run_normalize_units(
    attrs: dict[str, Any],
    tmp_path: Path,
    *,
    vocabulary_data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    input_path = write_json(tmp_path / "normalize-attributes.json", attrs)
    vocabulary_path = write_json(
        tmp_path / "vocabulary.json", vocabulary() if vocabulary_data is None else vocabulary_data
    )
    output = tmp_path / "normalized.json"
    result = run_script(
        "normalize_units.py",
        "--input",
        str(input_path),
        "--vocabulary",
        str(vocabulary_path),
        "--output",
        str(output),
    )
    assert result.returncode == 0, result.stderr
    return json.loads(output.read_text(encoding="utf-8"))


def run_completeness(
    attributes: dict[str, Any],
    category: dict[str, Any],
    taxonomy: dict[str, Any],
    tmp_path: Path,
) -> tuple[subprocess.CompletedProcess[str], Path]:
    input_path = write_json(tmp_path / "completeness-attributes.json", attributes)
    category_path = write_json(tmp_path / "completeness-category.json", category)
    taxonomy_path = write_json(tmp_path / "taxonomy.json", taxonomy)
    output = tmp_path / "completeness.json"
    result = run_script(
        "check_completeness.py",
        "--input",
        str(input_path),
        "--category",
        str(category_path),
        "--taxonomy",
        str(taxonomy_path),
        "--output",
        str(output),
    )
    return result, output


def run_rules(
    attributes: dict[str, Any],
    category: dict[str, Any],
    rules: Path,
    tmp_path: Path,
    *,
    stem: str = "compliance",
) -> tuple[subprocess.CompletedProcess[str], Path]:
    input_path = write_json(tmp_path / f"{stem}-attributes.json", attributes)
    category_path = write_json(tmp_path / f"{stem}-category.json", category)
    output = tmp_path / f"{stem}.json"
    result = run_script(
        "rules.py",
        "--input",
        str(input_path),
        "--category",
        str(category_path),
        "--rules",
        str(rules),
        "--output",
        str(output),
    )
    return result, output


def run_compose(
    tmp_path: Path,
    *,
    attributes: Any,
    category: Any,
    completeness: Any,
    compliance: Any,
    stem: str = "record",
) -> tuple[subprocess.CompletedProcess[str], Path]:
    paths = {}
    for name, value in (
        ("attributes", attributes),
        ("category", category),
        ("completeness", completeness),
        ("compliance", compliance),
    ):
        paths[name] = write_json(tmp_path / f"{stem}-{name}.json", value)
    output = tmp_path / f"{stem}.json"
    result = run_script(
        "compose_record.py",
        "--attributes",
        str(paths["attributes"]),
        "--category",
        str(paths["category"]),
        "--completeness",
        str(paths["completeness"]),
        "--compliance",
        str(paths["compliance"]),
        "--output",
        str(output),
    )
    return result, output


def assert_valid_output(path: Path, contract: str) -> None:
    result = run_script(
        "validate.py", "--schema", str(CONTRACTS / contract), "--input", str(path)
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout)["valid"] is True


def assert_failed_output(path: Path, code: str, *, step: str) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["step"] == step
    assert payload["status"] == "failed"
    assert payload["data"] == {}
    assert payload["error"]["code"] == code
    assert payload["error"]["message"]
    assert "details" not in payload["error"]
    result = run_script(
        "validate.py",
        "--schema",
        str(CONTRACTS / "step-result.schema.json"),
        "--input",
        str(path),
        "--data-only",
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return payload


# ---------------------------------------------------------------------------
# normalize_source
# ---------------------------------------------------------------------------


def test_normalize_source_parses_markdown_table(tmp_path: Path) -> None:
    raw = write_json(
        tmp_path / "raw.json",
        {"markdown": "# Shirt\n\n| Material | 100% cotton |\n|---|---|\n| Color | Navy |"},
    )
    out = tmp_path / "out.json"
    assert run_script("normalize_source.py", "--input", str(raw), "--source-name", "supplier.txt",
                      "--source-kind", "text", "--output", str(out)).returncode == 0
    data = json.loads(out.read_text())["data"]
    assert data["source"] == {"name": "supplier.txt", "kind": "text", "page_count": 1}
    assert data["tables"] == [{"page": 1, "rows": [["Material", "100% cotton"], ["Color", "Navy"]]}]


def test_normalize_source_reads_a_plain_text_file(tmp_path: Path) -> None:
    source = tmp_path / "supplier.txt"
    source.write_text("Size: M\nMaterial: 100% cotton\n", encoding="utf-8")
    out = tmp_path / "out.json"
    result = run_script(
        "normalize_source.py",
        "--input",
        str(source),
        "--source-name",
        "supplier.txt",
        "--source-kind",
        "text",
        "--output",
        str(out),
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["step"] == "extract_text"
    assert payload["data"]["text"] == "Size: M\nMaterial: 100% cotton\n"
    assert payload["data"]["tables"] == []
    assert payload["data"]["source"] == {"name": "supplier.txt", "kind": "text", "page_count": 1}
    assert_valid_output(out, "ocr-text.schema.json")


def test_normalize_source_reads_text_from_a_json_payload(tmp_path: Path) -> None:
    raw = write_json(tmp_path / "raw.json", {"text": "Material: cotton", "markdown": ""})
    out = tmp_path / "out.json"
    result = run_script(
        "normalize_source.py",
        "--input",
        str(raw),
        "--source-name",
        "scan.pdf",
        "--source-kind",
        "pdf",
        "--output",
        str(out),
    )
    assert result.returncode == 0, result.stderr
    data = json.loads(out.read_text(encoding="utf-8"))["data"]
    assert data["text"] == "Material: cotton"
    assert data["source"] == {"name": "scan.pdf", "kind": "pdf", "page_count": 1}
    assert_valid_output(out, "ocr-text.schema.json")


def test_normalize_source_fails_without_a_text_source(tmp_path: Path) -> None:
    raw = write_json(tmp_path / "raw.json", {"tables": []})
    out = tmp_path / "out.json"
    result = run_script(
        "normalize_source.py",
        "--input",
        str(raw),
        "--source-name",
        "supplier.txt",
        "--source-kind",
        "text",
        "--output",
        str(out),
    )
    assert result.returncode == 1
    assert_failed_output(out, "missing_text_source", step="extract_text")


def test_normalize_source_fails_on_an_unknown_source_kind(tmp_path: Path) -> None:
    raw = write_json(tmp_path / "raw.json", {"text": "Material: cotton"})
    out = tmp_path / "out.json"
    result = run_script(
        "normalize_source.py",
        "--input",
        str(raw),
        "--source-name",
        "clip.mp4",
        "--source-kind",
        "video",
        "--output",
        str(out),
    )
    assert result.returncode == 1
    assert_failed_output(out, "invalid_source_kind", step="extract_text")


# ---------------------------------------------------------------------------
# normalize_units
# ---------------------------------------------------------------------------


def test_normalize_units_derives_size_class_and_system(tmp_path: Path) -> None:
    attrs = envelope("extract_attributes", {"product_id": "p1", "marketplace": "ATVPDKIKX0DER",
        "attributes": {"size": entry("Medium", 0.9), "material": entry("100% Cotton", 0.9),
                       "color": entry("Navy Blue", 0.8)}})
    out = run_normalize_units(attrs, tmp_path)
    attributes = out["data"]["attributes"]
    assert attributes["size"]["value"] == "M"
    assert attributes["apparel_size_class"]["value"] == "Alpha"
    assert attributes["apparel_size_system"]["value"] == "US"
    assert attributes["material"]["value"] == "cotton"
    assert attributes["material"]["raw"] == "100% Cotton"
    assert attributes["color"]["value"] == "navy"


def test_normalize_units_numeric_size_is_numeric(tmp_path: Path) -> None:
    attrs = envelope(
        "extract_attributes",
        attributes_payload({"size": entry("32", 0.9)}),
    )
    output = run_normalize_units(attrs, tmp_path)
    assert output["step"] == "normalize_units"
    attributes = output["data"]["attributes"]
    assert attributes["size"]["value"] == "32"
    assert attributes["apparel_size_class"]["value"] == "Numeric"
    assert attributes["apparel_size_system"]["value"] == "US"
    assert output["warnings"] == []
    assert_valid_output(tmp_path / "normalized.json", "product-attributes.schema.json")


def test_normalize_units_warns_for_an_unmapped_material(tmp_path: Path) -> None:
    attrs = envelope(
        "extract_attributes",
        attributes_payload({"material": entry("Wool", 0.9)}),
    )
    output = run_normalize_units(attrs, tmp_path)
    attributes = output["data"]["attributes"]
    assert attributes["material"]["value"] == "Wool"
    assert attributes["material"]["raw"] == "Wool"
    assert output["warnings"] == ["unmapped material: Wool"]
    assert_valid_output(tmp_path / "normalized.json", "product-attributes.schema.json")


def test_normalize_units_maps_units_and_gender(tmp_path: Path) -> None:
    attrs = envelope(
        "extract_attributes",
        attributes_payload(
            {
                "target_gender": entry("Men", 0.9),
                "length": entry(30, 0.9, raw="30 in", unit="inches"),
            }
        ),
    )
    output = run_normalize_units(attrs, tmp_path)
    attributes = output["data"]["attributes"]
    assert attributes["target_gender"]["value"] == "Male"
    assert attributes["length"]["unit"] == "in"
    assert output["warnings"] == []
    assert_valid_output(tmp_path / "normalized.json", "product-attributes.schema.json")


def test_normalize_units_never_overwrites_existing_derived_attributes(tmp_path: Path) -> None:
    attrs = envelope(
        "extract_attributes",
        attributes_payload(
            {
                "size": entry("Medium", 0.9),
                "apparel_size_class": entry("Petite", 0.8),
                "apparel_size_system": entry("UK", 0.8),
            }
        ),
    )
    output = run_normalize_units(attrs, tmp_path)
    attributes = output["data"]["attributes"]
    assert attributes["size"]["value"] == "M"
    assert attributes["apparel_size_class"]["value"] == "Petite"
    assert attributes["apparel_size_system"]["value"] == "UK"
    assert_valid_output(tmp_path / "normalized.json", "product-attributes.schema.json")


def test_normalize_units_fails_on_an_invalid_vocabulary(tmp_path: Path) -> None:
    attrs = envelope(
        "extract_attributes",
        attributes_payload({"material": entry("cotton", 0.9)}),
    )
    input_path = write_json(tmp_path / "attrs.json", attrs)
    vocabulary_path = write_json(tmp_path / "vocab.json", {"materials": ["not-a-map"]})
    out = tmp_path / "out.json"
    result = run_script(
        "normalize_units.py",
        "--input",
        str(input_path),
        "--vocabulary",
        str(vocabulary_path),
        "--output",
        str(out),
    )
    assert result.returncode == 1
    assert_failed_output(out, "invalid_vocabulary", step="normalize_units")


# ---------------------------------------------------------------------------
# check_completeness
# ---------------------------------------------------------------------------


def test_check_completeness_lists_missing_required_in_taxonomy_order(tmp_path: Path) -> None:
    result, out = run_completeness(
        attributes_payload({"color": entry("navy", 0.9)}),
        category_payload("SHIRT"),
        taxonomy_payload(),
        tmp_path,
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["step"] == "check_completeness"
    assert payload["data"] == {
        "product_type": "SHIRT",
        "complete": False,
        "missing_required": ["material", "size", "target_gender"],
        "warnings": [],
    }
    assert_valid_output(out, "completeness-report.schema.json")


def test_check_completeness_accepts_a_complete_record(tmp_path: Path) -> None:
    attributes = {
        "material": entry("cotton", 0.9),
        "color": entry("navy", 0.9),
        "size": entry("M", 0.9),
        "target_gender": entry("Male", 0.9),
    }
    result, out = run_completeness(
        attributes_payload(attributes), category_payload("SHIRT"), taxonomy_payload(), tmp_path
    )
    assert result.returncode == 0, result.stderr
    data = json.loads(out.read_text(encoding="utf-8"))["data"]
    assert data["complete"] is True
    assert data["missing_required"] == []
    assert_valid_output(out, "completeness-report.schema.json")


def test_check_completeness_fails_on_an_unknown_product_type(tmp_path: Path) -> None:
    result, out = run_completeness(
        attributes_payload({"material": entry("cotton", 0.9)}),
        category_payload("HAT"),
        taxonomy_payload(),
        tmp_path,
    )
    assert result.returncode == 1
    assert_failed_output(out, "unknown_product_type", step="check_completeness")


# ---------------------------------------------------------------------------
# rules
# ---------------------------------------------------------------------------


def test_rules_marks_an_absent_trigger_not_applicable(tmp_path: Path) -> None:
    rules_dir = write_rule_files(tmp_path / "rules", {"size.json": [size_system_rule()]})
    result, out = run_rules(
        attributes_payload({"material": entry("cotton", 0.9)}),
        category_payload("SHIRT"),
        rules_dir,
        tmp_path,
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["step"] == "check_compliance"
    assert payload["data"]["status"] == "pass"
    assert payload["data"]["findings"] == [
        {
            "rule_id": "size-implies-size-system",
            "severity": "blocking",
            "result": "not_applicable",
            "message": "Requirement for size-implies-size-system.",
            "evidence_url": (
                "https://sellercentral.amazon.com/help/hub/reference/size-implies-size-system"
            ),
        }
    ]
    assert_valid_output(out, "compliance-report.schema.json")


def test_rules_blocks_a_size_without_a_size_system(tmp_path: Path) -> None:
    rules_dir = write_rule_files(tmp_path / "rules", {"size.json": [size_system_rule()]})
    result, out = run_rules(
        attributes_payload({"size": entry("M", 0.9)}),
        category_payload("SHIRT"),
        rules_dir,
        tmp_path,
    )
    assert result.returncode == 0, result.stderr
    data = json.loads(out.read_text(encoding="utf-8"))["data"]
    assert data["status"] == "block"
    assert [finding["result"] for finding in data["findings"]] == ["block"]
    assert_valid_output(out, "compliance-report.schema.json")


def test_rules_warns_for_blended_material(tmp_path: Path) -> None:
    material_rule = rule(
        "material-no-blend",
        {"target": "material", "operator": "contains", "value": "blend"},
        severity="warning",
    )
    rules_dir = write_rule_files(tmp_path / "rules", {"material.json": [material_rule]})
    result, out = run_rules(
        attributes_payload({"material": entry("cotton blend", 0.9)}),
        category_payload("SHIRT"),
        rules_dir,
        tmp_path,
    )
    assert result.returncode == 0, result.stderr
    data = json.loads(out.read_text(encoding="utf-8"))["data"]
    assert data["status"] == "warning"
    assert [finding["result"] for finding in data["findings"]] == ["warning"]
    assert_valid_output(out, "compliance-report.schema.json")


def test_rules_passes_a_complete_record(tmp_path: Path) -> None:
    rules = [
        rule("size-present", {"target": "size", "operator": "present"}),
        size_system_rule(),
        rule(
            "material-no-blend",
            {"target": "material", "operator": "contains", "value": "blend"},
            severity="warning",
        ),
    ]
    rules_dir = write_rule_files(tmp_path / "rules", {"apparel.json": rules})
    result, out = run_rules(
        attributes_payload(
            {
                "material": entry("cotton", 0.9),
                "size": entry("M", 0.9),
                "apparel_size_system": entry("US", 0.9),
            }
        ),
        category_payload("SHIRT"),
        rules_dir,
        tmp_path,
    )
    assert result.returncode == 0, result.stderr
    data = json.loads(out.read_text(encoding="utf-8"))["data"]
    assert data["status"] == "pass"
    assert [finding["result"] for finding in data["findings"]] == ["pass", "pass", "pass"]
    assert_valid_output(out, "compliance-report.schema.json")


def test_rules_orders_findings_by_file_then_array_and_filters_scope(tmp_path: Path) -> None:
    rules_dir = write_rule_files(
        tmp_path / "rules",
        {
            "02-present.json": [
                rule("size-present", {"target": "size", "operator": "present"}),
            ],
            "01-implies.json": [
                size_system_rule(),
                rule(
                    "home-scope",
                    {"target": "size", "operator": "present"},
                    category_scope=("home",),
                ),
                rule(
                    "other-marketplace",
                    {"target": "size", "operator": "present"},
                    marketplace="A1F83G8C2ARO7P",
                ),
            ],
        },
    )
    result, out = run_rules(
        attributes_payload({"size": entry("M", 0.9), "apparel_size_system": entry("US", 0.9)}),
        category_payload("SHIRT"),
        rules_dir,
        tmp_path,
    )
    assert result.returncode == 0, result.stderr
    findings = json.loads(out.read_text(encoding="utf-8"))["data"]["findings"]
    assert [finding["rule_id"] for finding in findings] == [
        "size-implies-size-system",
        "size-present",
    ]
    assert_valid_output(out, "compliance-report.schema.json")


def test_rules_in_operator_covers_missing_match_and_mismatch(tmp_path: Path) -> None:
    allowed = rule(
        "size-allowed",
        {"target": "size", "operator": "in", "values": ["S", "M", "L"]},
    )
    rules_dir = write_rule_files(tmp_path / "rules", {"size.json": [allowed]})
    category = category_payload("SHIRT")

    _, missing_out = run_rules(
        attributes_payload({"material": entry("cotton", 0.9)}), category, rules_dir, tmp_path,
        stem="in-missing",
    )
    missing = json.loads(missing_out.read_text(encoding="utf-8"))["data"]
    assert missing["findings"][0]["result"] == "not_applicable"

    _, match_out = run_rules(
        attributes_payload({"size": entry("M", 0.9)}), category, rules_dir, tmp_path, stem="in-match"
    )
    match = json.loads(match_out.read_text(encoding="utf-8"))["data"]
    assert match["status"] == "pass"
    assert match["findings"][0]["result"] == "pass"

    _, mismatch_out = run_rules(
        attributes_payload({"size": entry("XL", 0.9)}), category, rules_dir, tmp_path,
        stem="in-mismatch",
    )
    mismatch = json.loads(mismatch_out.read_text(encoding="utf-8"))["data"]
    assert mismatch["status"] == "block"
    assert mismatch["findings"][0]["result"] == "block"


def test_rules_evidence_contains_requires_the_value_in_raw_or_value(tmp_path: Path) -> None:
    evidence_rule = rule(
        "material-evidence",
        {"target": "material", "operator": "evidence_contains", "value": "cotton"},
        severity="warning",
    )
    rules_dir = write_rule_files(tmp_path / "rules", {"material.json": [evidence_rule]})
    category = category_payload("SHIRT")

    documented = entry(
        "cotton blend",
        0.9,
        raw="Cotton blend",
        evidence=[{"source": "catalog", "locator": "p1", "quote": "Made with cotton."}],
    )
    _, documented_out = run_rules(
        attributes_payload({"material": documented}), category, rules_dir, tmp_path,
        stem="evidence-documented",
    )
    assert json.loads(documented_out.read_text(encoding="utf-8"))["data"]["findings"][0]["result"] == "pass"

    undocumented = entry(
        "polyester",
        0.9,
        raw="Polyester",
        evidence=[{"source": "catalog", "locator": "p1", "quote": "Has a cotton lining."}],
    )
    _, undocumented_out = run_rules(
        attributes_payload({"material": undocumented}), category, rules_dir, tmp_path,
        stem="evidence-undocumented",
    )
    data = json.loads(undocumented_out.read_text(encoding="utf-8"))["data"]
    assert data["status"] == "warning"
    assert data["findings"][0]["result"] == "warning"

    unrelated = entry(
        "polyester",
        0.9,
        raw="Polyester",
        evidence=[{"source": "catalog", "locator": "p1", "quote": "Smooth fabric."}],
    )
    _, unrelated_out = run_rules(
        attributes_payload({"material": unrelated}), category, rules_dir, tmp_path,
        stem="evidence-unrelated",
    )
    assert json.loads(unrelated_out.read_text(encoding="utf-8"))["data"]["findings"][0]["result"] == "pass"


def test_rules_fails_on_an_unknown_operator(tmp_path: Path) -> None:
    broken = rule("broken", {"target": "size", "operator": "explode"})
    rules_dir = write_rule_files(tmp_path / "rules", {"broken.json": [broken]})
    result, out = run_rules(
        attributes_payload({"size": entry("M", 0.9)}),
        category_payload("SHIRT"),
        rules_dir,
        tmp_path,
    )
    assert result.returncode == 1
    assert_failed_output(out, "invalid_rule", step="check_compliance")


def test_rules_fails_when_the_rules_directory_is_missing(tmp_path: Path) -> None:
    result, out = run_rules(
        attributes_payload({"material": entry("cotton", 0.9)}),
        category_payload("SHIRT"),
        tmp_path / "missing-rules",
        tmp_path,
    )
    assert result.returncode == 1
    assert_failed_output(out, "invalid_rules", step="check_compliance")


# ---------------------------------------------------------------------------
# compose_record
# ---------------------------------------------------------------------------


def test_compose_record_never_invents_a_missing_attribute(tmp_path: Path) -> None:
    attributes = envelope(
        "normalize_units",
        attributes_payload({"material": entry("cotton", 0.9)}),
    )
    category = envelope("map_category", category_payload("SHIRT"))
    completeness = envelope("check_completeness", completeness_payload(["color"]))
    compliance = compliance_payload()
    result, out = run_compose(
        tmp_path,
        attributes=attributes,
        category=category,
        completeness=completeness,
        compliance=compliance,
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["step"] == "compose_record"
    assert payload["status"] == "needs_review"
    data = payload["data"]
    assert data["schema_version"] == "1.0"
    assert set(data["attributes"]) == {"material"}
    assert data["missing_required"] == ["color"]
    assert data["category"] == category_payload("SHIRT")
    assert data["compliance"] == compliance
    assert data["review_required"] is True
    assert_valid_output(out, "product-record.schema.json")


def test_compose_record_accepts_a_clean_record(tmp_path: Path) -> None:
    attributes = attributes_payload(
        {
            "material": entry("cotton", 0.9),
            "color": entry("navy", 0.6),
            "size": entry("M", 0.8),
            "target_gender": entry("Male", 1.0),
        }
    )
    result, out = run_compose(
        tmp_path,
        attributes=attributes,
        category=category_payload("SHIRT"),
        completeness=completeness_payload([]),
        compliance=compliance_payload(),
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["status"] == "ok"
    assert payload["data"]["review_required"] is False
    assert_valid_output(out, "product-record.schema.json")


def test_compose_record_requires_review_for_a_blocking_compliance_status(tmp_path: Path) -> None:
    attributes = attributes_payload(
        {
            "material": entry("cotton", 0.9),
            "color": entry("navy", 0.9),
            "size": entry("M", 0.9),
            "target_gender": entry("Male", 0.9),
        }
    )
    result, out = run_compose(
        tmp_path,
        attributes=attributes,
        category=category_payload("DRESS"),
        completeness=completeness_payload([], "DRESS"),
        compliance=compliance_payload("block", [blocking_finding()]),
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["status"] == "needs_review"
    assert payload["data"]["review_required"] is True
    assert_valid_output(out, "product-record.schema.json")


def test_compose_record_requires_review_for_low_confidence(tmp_path: Path) -> None:
    attributes = attributes_payload(
        {
            "material": entry("cotton", 0.59),
            "color": entry("navy", 0.9),
            "size": entry("M", 0.9),
            "target_gender": entry("Male", 0.9),
        }
    )
    result, out = run_compose(
        tmp_path,
        attributes=attributes,
        category=category_payload("SHIRT"),
        completeness=completeness_payload([]),
        compliance=compliance_payload(),
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["status"] == "needs_review"
    assert payload["data"]["review_required"] is True
    assert_valid_output(out, "product-record.schema.json")


def test_compose_record_fails_when_an_input_is_unreadable(tmp_path: Path) -> None:
    attributes_path = write_json(
        tmp_path / "attributes.json",
        attributes_payload({"material": entry("cotton", 0.9)}),
    )
    category_path = write_json(tmp_path / "category.json", category_payload("SHIRT"))
    completeness_path = write_json(tmp_path / "completeness.json", completeness_payload([]))
    compliance_path = tmp_path / "compliance.json"
    compliance_path.write_text("{not valid json", encoding="utf-8")
    out = tmp_path / "record.json"
    result = run_script(
        "compose_record.py",
        "--attributes",
        str(attributes_path),
        "--category",
        str(category_path),
        "--completeness",
        str(completeness_path),
        "--compliance",
        str(compliance_path),
        "--output",
        str(out),
    )
    assert result.returncode == 1
    assert_failed_output(out, "invalid_input", step="compose_record")
