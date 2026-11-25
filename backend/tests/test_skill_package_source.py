"""Source-level tests for the built-in Flow B harness package.

Tasks 5 and 6 produced the contracts and the deterministic scripts. This
module tests the layers that tie them together: the built-in recipe, the skill
entry point, the machine-readable pipeline, the enterprise integration guide,
and the two reference assets. Everything is static; no test executes the flow.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
BUNDLE = REPO_ROOT / "bundles/product-attribute-structuring"
SKILL = BUNDLE / "skill"
SKILL_MD = SKILL / "SKILL.md"
PIPELINE = SKILL / "references/pipeline.json"
INTEGRATION = SKILL / "references/integration.md"
TEMPLATE = SKILL / "assets/templates/product-record.template.json"
SIZE_MATRIX = SKILL / "assets/size-matrices/amazon-apparel.json"

STEP_IDS = [
    "extract_text",
    "extract_attributes",
    "normalize_units",
    "map_category",
    "check_completeness",
    "check_compliance",
    "compose_record",
]
HEADINGS = [
    "When to use",
    "Inputs",
    "Workflow",
    "Output format",
    "Validation",
    "Knowledge",
    "Failure and review",
    "File map",
]
ON_INVALID = {
    "extract_text": "stop",
    "extract_attributes": "retry_once_then_review",
    "normalize_units": "stop",
    "map_category": "retry_once_then_review",
    "check_completeness": "stop",
    "check_compliance": "stop",
    "compose_record": "stop",
}
TARGET = {
    "platform": "amazon",
    "marketplaces": ["ATVPDKIKX0DER"],
    "category_scope": ["apparel"],
}
REFERENCE = re.compile(r"\$\{([^}]+)\}")
STEP_REFERENCE = re.compile(r"\$\{steps\.([A-Za-z0-9_]+)\.")


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def skill_text() -> str:
    return SKILL_MD.read_text(encoding="utf-8")


def integration_text() -> str:
    return INTEGRATION.read_text(encoding="utf-8")


def pipeline() -> dict[str, Any]:
    data = load_json(PIPELINE)
    assert isinstance(data, dict)
    return data


def steps_by_id() -> dict[str, dict[str, Any]]:
    return {step["id"]: step for step in pipeline()["steps"]}


def iter_strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from iter_strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from iter_strings(item)


def test_recipe_points_at_the_builtin_assets() -> None:
    recipe = load_json(BUNDLE / "recipe.json")
    assert recipe["name"] == "product-attribute-structuring"
    assert recipe["skill_source"] == "skill"
    assert recipe["mcp_servers"] == ["docling"]
    assert recipe["knowledge"] == ["amazon-us-eu-apparel"]
    assert recipe["evals"] == "evals"
    assert recipe["target"]["marketplaces"] == ["ATVPDKIKX0DER"]


def test_recipe_is_the_documented_builtin() -> None:
    assert load_json(BUNDLE / "recipe.json") == {
        "schema_version": "1.0",
        "name": "product-attribute-structuring",
        "version": "0.1.0",
        "description": (
            "Structure messy supplier copy or OCR text into an evidence-backed "
            "Amazon US apparel product record."
        ),
        "skill_source": "skill",
        "skill_metadata": {
            "version": "0.1.0",
            "license": "proprietary",
            "source": "owner",
        },
        "mcp_servers": ["docling"],
        "knowledge": ["amazon-us-eu-apparel"],
        "evals": "evals",
        "target": TARGET,
    }


def test_skill_frontmatter_is_strict() -> None:
    parts = skill_text().split("---", 2)
    assert len(parts) == 3
    frontmatter = yaml.safe_load(parts[1])
    assert set(frontmatter) == {"name", "description"}
    assert frontmatter["name"] == "product-attribute-structuring"
    assert frontmatter["description"] == (
        "Structure messy supplier copy or OCR text into an evidence-backed "
        "Amazon US apparel product record, including category mapping and "
        "compliance findings."
    )


def test_skill_headings_match_the_required_structure() -> None:
    headings = [
        line[3:].strip()
        for line in skill_text().splitlines()
        if line.startswith("## ")
    ]
    assert headings == HEADINGS


def test_skill_workflow_table_has_one_row_per_step() -> None:
    rows = [
        [cell.strip() for cell in line.strip().strip("|").split("|")]
        for line in skill_text().splitlines()
        if line.startswith("|") and "`" in line
    ]
    step_rows = [row for row in rows if row[0].strip("`") in STEP_IDS]
    assert [row[0].strip("`") for row in step_rows] == STEP_IDS
    expected_rows = {
        "extract_text": ("tool", "document.extract_text", "ocr-text.schema.json"),
        "extract_attributes": (
            "agent",
            "extract_attributes",
            "product-attributes.schema.json",
        ),
        "normalize_units": ("script", "normalize_units.py", "product-attributes.schema.json"),
        "map_category": ("agent", "map_category", "category-mapping.schema.json"),
        "check_completeness": (
            "script",
            "check_completeness.py",
            "completeness-report.schema.json",
        ),
        "check_compliance": ("script", "rules.py", "compliance-report.schema.json"),
        "compose_record": ("script", "compose_record.py", "product-record.schema.json"),
    }
    for row, step_id in zip(step_rows, STEP_IDS, strict=True):
        assert len(row) == 4
        executor, surface, contract = row[1:]
        expected_executor, expected_surface, expected_contract = expected_rows[step_id]
        assert executor == expected_executor
        assert expected_surface in surface
        assert expected_contract in contract


def test_skill_documents_the_workflow_and_output_rules() -> None:
    text = skill_text()
    for step_id in STEP_IDS:
        assert step_id in text
    for required in (
        "step-result.schema.json",
        "scripts/validate.py",
        "on_invalid",
        "needs_review",
        "confidence",
        "evidence",
        "convert_document_into_docling_document",
        "export_docling_document_to_markdown",
        "scripts/normalize_source.py",
        "scripts/run_evals.py",
        "--agent-command",
        "taxonomy.json",
        "vocabulary.json",
        "rules/",
    ):
        assert required in text
    lowered = text.lower()
    assert "no prose" in lowered
    assert "unknown fields are rejected" in lowered
    assert "never invent" in lowered


def test_pipeline_steps_are_complete_and_ordered() -> None:
    data = pipeline()
    assert [step["id"] for step in data["steps"]] == STEP_IDS
    for step in data["steps"]:
        assert (SKILL / step["output"]["schema"]).is_file()
        assert step["output"]["on_invalid"] in {
            "stop",
            "retry_once",
            "retry_once_then_review",
            "review",
        }
        assert step["id"] in skill_text()


def test_pipeline_target_inputs_and_name() -> None:
    data = pipeline()
    assert data["schema_version"] == "1.0"
    assert data["name"] == "product-attribute-structuring"
    assert data["target"] == TARGET
    assert data["inputs"] == {
        "product": {"schema": "references/contracts/product-input.schema.json"}
    }


def test_capability_map_matches_pinned_docling_tools() -> None:
    capability = pipeline()["capabilities"]["document.extract_text"]
    assert capability == {
        "server": "docling",
        "tool": "convert_document_into_docling_document",
        "then": "export_docling_document_to_markdown",
    }


def test_pipeline_passes_complete_payloads_to_the_contracts() -> None:
    steps = steps_by_id()
    assert (
        steps["extract_attributes"]["input"]["product_id"]
        == "${inputs.product.product_id}"
    )
    assert (
        steps["normalize_units"]["input"]["attributes"]
        == "${steps.extract_attributes.output.data}"
    )
    assert steps["normalize_units"]["input"]["vocabulary"] == (
        "references/knowledge/amazon-us-eu-apparel/vocabulary.json"
    )


def test_pipeline_declares_the_required_invalid_output_policies() -> None:
    policies = {step["id"]: step["output"]["on_invalid"] for step in pipeline()["steps"]}
    assert policies == ON_INVALID


def test_step_references_resolve_to_earlier_steps() -> None:
    seen: list[str] = []
    for step in pipeline()["steps"]:
        for text in iter_strings(step.get("input", {})):
            for expression in REFERENCE.findall(text):
                parts = expression.split(".")
                assert parts[0] in {"inputs", "steps"}
                if parts[0] == "steps":
                    assert parts[1] in seen, (
                        f"step {step['id']} references later step {parts[1]}"
                    )
                elif parts[0] == "inputs":
                    assert parts[1] == "product"
        seen.append(step["id"])


def test_pipeline_script_steps_name_existing_scripts() -> None:
    scripts = [
        step["script"]
        for step in pipeline()["steps"]
        if step["executor"] == "script"
    ]
    assert scripts == [
        "scripts/normalize_units.py",
        "scripts/check_completeness.py",
        "scripts/rules.py",
        "scripts/compose_record.py",
    ]
    for script in scripts:
        assert (SKILL / script).is_file()
    assert (SKILL / "scripts/normalize_source.py").is_file()
    assert (SKILL / "scripts/run_evals.py").is_file()


def test_normalize_source_is_a_helper_not_a_pipeline_step() -> None:
    assert "normalize_source" not in [step["id"] for step in pipeline()["steps"]]
    assert "scripts/normalize_source.py" in skill_text()


def test_integration_documents_consumption_and_script_commands() -> None:
    text = integration_text()
    for required in (
        "mcp.json",
        "pipeline.json",
        "provenance.json",
        "${",
        "ENV_VAR",
        "on_invalid",
        "review_gate",
        "golden cases",
    ):
        assert required in text
    for command in (
        "scripts/normalize_source.py --input",
        "scripts/normalize_units.py --input",
        "scripts/check_completeness.py --input",
        "scripts/rules.py --input",
        "scripts/compose_record.py --attributes",
        "scripts/validate.py --schema",
        "scripts/check_package.py --root",
        "scripts/run_evals.py --root",
    ):
        assert command in text
    for phrase in (
        "Load the skill directory",
        "Read `mcp.json`",
        "Read `references/pipeline.json`",
        "enforce `on_invalid` and `review_gate`",
        "Run the packaged scripts",
        "Load taxonomy, vocabulary, and rules only when a step needs them",
        "Persist every validated output",
        "Run the golden cases",
    ):
        assert phrase in text


def test_integration_defines_the_harness_contract() -> None:
    text = integration_text()
    for heading in ("## Tool subset", "## Concurrent runs", "## Self-check and evals"):
        assert heading in text
    lowered = text.lower()
    for phrase in (
        "intersection",
        "narrow",
        "immutable",
        "run id",
        "namespaced",
        "per harness version",
    ):
        assert phrase in lowered
    assert "another OCR endpoint" in text
    assert "capability map" in lowered


def test_product_record_template_has_contract_keys_and_empty_values() -> None:
    template = load_json(TEMPLATE)
    schema = load_json(SKILL / "references/contracts/product-record.schema.json")
    assert set(template) == set(schema["required"])
    assert template["schema_version"] == "1.0"
    assert template["product_id"] == ""
    assert template["category"] == {"product_type": None, "path": [], "confidence": None}
    assert template["attributes"] == {}
    assert template["missing_required"] == []
    assert template["compliance"] == {"status": None, "findings": []}
    assert template["review_required"] is True


def test_size_matrix_covers_supported_us_product_types() -> None:
    matrix = load_json(SIZE_MATRIX)
    assert matrix["marketplace"] == "ATVPDKIKX0DER"
    assert set(matrix["product_types"]) == {"SHIRT", "DRESS"}
    for entry in matrix["product_types"].values():
        assert entry["system"] == "US"
        assert entry["sizes"]
        assert entry["size_classes"]
    assert "Alpha" in matrix["product_types"]["SHIRT"]["size_classes"]
    assert "Numeric" in matrix["product_types"]["DRESS"]["size_classes"]
