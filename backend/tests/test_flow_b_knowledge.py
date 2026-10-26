"""Tests for the Amazon US apparel reference knowledge dataset.

Task 8 adds the built-in dataset that the product-attribute-structuring skill
reads as ``references/knowledge/amazon-us-eu-apparel/`` after export. The
deterministic scripts in ``bundles/product-attribute-structuring/skill/scripts``
consume the exact manifest, taxonomy, vocabulary, and rule shapes asserted
here.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
KNOWLEDGE = REPO_ROOT / "knowledge/amazon-us-eu-apparel"
MANIFEST = KNOWLEDGE / "manifest.json"
TAXONOMY = KNOWLEDGE / "taxonomy.json"
VOCABULARY = KNOWLEDGE / "vocabulary.json"
RULES = KNOWLEDGE / "rules"
DOCUMENTS = KNOWLEDGE / "documents"
SIZE_MATRIX = (
    REPO_ROOT
    / "bundles/product-attribute-structuring/skill/assets/size-matrices/amazon-apparel.json"
)

ATTRIBUTE_KEYS = {
    "material", "color", "size", "department", "target_gender",
    "age_range_description", "apparel_size_system", "apparel_size_class",
    "style", "pattern", "neck_style", "sleeve_length", "fit", "length",
    "care_instructions", "country_of_origin",
}

SHIRT_PATH = ["Clothing, Shoes & Jewelry", "Men", "Clothing", "Shirts"]
DRESS_PATH = ["Clothing, Shoes & Jewelry", "Women", "Clothing", "Dresses"]
SHIRT_REQUIRED = [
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
    "length",
]
SHIRT_OPTIONAL = ["fit", "care_instructions", "country_of_origin"]
DRESS_REQUIRED = [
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
    "length",
]
DRESS_OPTIONAL = ["fit", "care_instructions", "country_of_origin", "sleeve_length"]

SELLER_CENTRAL = "https://sellercentral.amazon.com/"
IMAGE_SOURCE = SELLER_CENTRAL + "help/hub/reference/external/G16881"
ATTRIBUTE_SOURCE = SELLER_CENTRAL + "help/hub/reference/external/GP282SCRN8N3599N"
SIZE_GUIDE_SOURCE = SELLER_CENTRAL + "help/hub/reference/external"

VOCABULARY_MAPS = (
    "units",
    "materials",
    "colors",
    "sizes",
    "genders",
    "size_classes",
    "size_systems",
)

ALLOWED_OPERATORS = {"implies", "in", "contains", "evidence_contains"}

EXPECTED_RULES: dict[str, dict[str, Any]] = {
    "size-implies-size-system": {
        "severity": "blocking",
        "check": {"target": "size", "operator": "implies", "other": "apparel_size_system"},
        "url": SIZE_GUIDE_SOURCE,
    },
    "size-implies-size-class": {
        "severity": "blocking",
        "check": {"target": "size", "operator": "implies", "other": "apparel_size_class"},
        "url": SIZE_GUIDE_SOURCE,
    },
    "size-system-allowed": {
        "severity": "blocking",
        "check": {
            "target": "apparel_size_system",
            "operator": "in",
            "values": ["US", "UK", "EU"],
        },
        "url": SIZE_GUIDE_SOURCE,
    },
    "material-blend-composition": {
        "severity": "warning",
        "check": {"target": "material", "operator": "contains", "value": "blend"},
        "url": ATTRIBUTE_SOURCE,
    },
    "organic-claim-evidence": {
        "severity": "warning",
        "check": {"target": "material", "operator": "evidence_contains", "value": "organic"},
        "url": ATTRIBUTE_SOURCE,
    },
}


def load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def load_rules() -> dict[str, dict[str, Any]]:
    rules: dict[str, dict[str, Any]] = {}
    for path in sorted(RULES.glob("*.json")):
        payload = load_json(path)
        assert payload["schema_version"] == "1.0"
        assert isinstance(payload["rules"], list) and payload["rules"]
        for rule in payload["rules"]:
            assert rule["id"] not in rules
            rules[rule["id"]] = rule
    return rules


def test_taxonomy_matches_contract_attribute_keys() -> None:
    taxonomy = json.loads(TAXONOMY.read_text())
    assert taxonomy["marketplace"] == "ATVPDKIKX0DER"
    product_types = {item["id"]: item for item in taxonomy["product_types"]}
    assert set(product_types) == {"SHIRT", "DRESS"}
    for item in product_types.values():
        keys = set(item["required_attributes"]) | set(item["optional_attributes"])
        assert keys <= ATTRIBUTE_KEYS
        assert {"apparel_size_system", "apparel_size_class"} <= set(item["required_attributes"])


def test_every_blocking_rule_has_public_evidence() -> None:
    for path in sorted(RULES.glob("*.json")):
        for rule in json.loads(path.read_text())["rules"]:
            assert rule["id"] and rule["severity"] in {"blocking", "warning"}
            assert rule["evidence"]["url"].startswith("https://sellercentral.amazon.com/")


def test_manifest_describes_the_public_dataset() -> None:
    manifest = load_json(MANIFEST)
    assert manifest["schema_version"] == "1.0"
    assert manifest["name"] == "amazon-us-eu-apparel" == KNOWLEDGE.name
    assert manifest["version"] == "2026.10.0"
    assert manifest["platform"] == "amazon"
    assert manifest["marketplaces"] == ["ATVPDKIKX0DER"]
    assert manifest["retrieved_at"] == "2026-10-26"
    assert manifest["sensitivity"] == "internal"
    assert manifest["license"].strip()
    sources = manifest["sources"]
    assert sources
    assert {source["url"] for source in sources} == {
        IMAGE_SOURCE,
        ATTRIBUTE_SOURCE,
        SIZE_GUIDE_SOURCE,
    }
    for source in sources:
        assert source["title"].strip()
        assert source["url"].startswith("https://sellercentral.amazon.com/")
        assert source["retrieved_at"] == "2026-10-26"
    assert any(
        "size" in source["title"].lower() and "standard" in source["title"].lower()
        for source in sources
    )


def test_taxonomy_declares_exact_attribute_lists_and_paths() -> None:
    taxonomy = load_json(TAXONOMY)
    assert taxonomy["schema_version"] == "1.0"
    product_types = {item["id"]: item for item in taxonomy["product_types"]}
    shirt = product_types["SHIRT"]
    dress = product_types["DRESS"]
    assert shirt["path"] == SHIRT_PATH
    assert dress["path"] == DRESS_PATH
    assert shirt["required_attributes"] == SHIRT_REQUIRED
    assert shirt["optional_attributes"] == SHIRT_OPTIONAL
    assert dress["required_attributes"] == DRESS_REQUIRED
    assert dress["optional_attributes"] == DRESS_OPTIONAL
    for item in (shirt, dress):
        assert not set(item["required_attributes"]) & set(item["optional_attributes"])


def test_vocabulary_provides_all_seven_case_insensitive_maps() -> None:
    vocabulary = load_json(VOCABULARY)
    assert set(vocabulary) == set(VOCABULARY_MAPS)
    for name in VOCABULARY_MAPS:
        mapping = vocabulary[name]
        assert isinstance(mapping, dict) and mapping
        assert all(isinstance(key, str) and key.strip() for key in mapping)
        assert all(isinstance(value, str) and value.strip() for value in mapping.values())
        normalized_keys = [key.strip().lower() for key in mapping]
        assert len(normalized_keys) == len(set(normalized_keys))


def test_vocabulary_maps_canonical_and_synonym_values() -> None:
    vocabulary = load_json(VOCABULARY)
    materials = vocabulary["materials"]
    assert materials["100% cotton"] == "cotton"
    assert materials["cotton"] == "cotton"
    assert materials["cotton blend"] == "cotton blend"
    assert materials["cotton/poly"] == "cotton-polyester"
    assert materials["cotton/polyester"] == "cotton-polyester"
    assert materials["cotton-polyester"] == "cotton-polyester"

    colors = vocabulary["colors"]
    assert colors["navy blue"] == "navy"
    assert colors["navy"] == "navy"
    assert colors["blk"] == "black"
    assert colors["black"] == "black"

    sizes = vocabulary["sizes"]
    assert sizes["medium"] == "M"
    assert sizes["m"] == "M"
    assert sizes["small"] == "S"
    assert sizes["large"] == "L"
    assert sizes["x-large"] == "XL"
    assert sizes["8"] == "8"

    units = vocabulary["units"]
    assert units["inches"] == "in"
    assert units["in"] == "in"
    assert units["cm"] == "cm"

    genders = vocabulary["genders"]
    assert genders["men"] == "Male"
    assert genders["women"] == "Female"

    size_classes = vocabulary["size_classes"]
    for size in ("S", "M", "L", "XL", "XXL"):
        assert size_classes[size] == "Alpha"
    for size in ("8", "32"):
        assert size_classes[size] == "Numeric"

    assert vocabulary["size_systems"]["ATVPDKIKX0DER"] == "US"


def test_vocabulary_covers_the_size_matrix() -> None:
    vocabulary = load_json(VOCABULARY)
    matrix = load_json(SIZE_MATRIX)
    size_keys = {key.strip().lower() for key in vocabulary["sizes"]}
    class_keys = {key.strip().lower() for key in vocabulary["size_classes"]}
    class_values = set(vocabulary["size_classes"].values())
    for product_type in matrix["product_types"].values():
        for size in product_type["sizes"]:
            assert size.strip().lower() in size_keys
            assert size.strip().lower() in class_keys
        assert set(product_type["size_classes"]) <= class_values


def test_rule_files_cover_the_documented_checks() -> None:
    assert {path.name for path in RULES.glob("*.json")} == {
        "apparel-claims.json",
        "required-attributes.json",
        "unit-requirements.json",
    }
    rules = load_rules()
    assert set(rules) == set(EXPECTED_RULES)
    for rule_id, expected in EXPECTED_RULES.items():
        rule = rules[rule_id]
        assert rule["platform"] == "amazon"
        assert rule["marketplace"] == "ATVPDKIKX0DER"
        assert rule["category_scope"] == ["apparel"]
        assert rule["severity"] == expected["severity"]
        assert rule["check"] == expected["check"]
        assert rule["check"]["operator"] in ALLOWED_OPERATORS
        assert rule["requirement"].strip()
        assert rule["requirement"].endswith(".")
        assert rule["evidence"]["url"] == expected["url"]
        assert rule["evidence"]["source"].strip()
        assert rule["evidence"]["retrieved_at"] == "2026-10-26"

    assert {rule["id"] for rule in load_json(RULES / "required-attributes.json")["rules"]} == {
        "size-implies-size-system",
        "size-implies-size-class",
    }
    assert {rule["id"] for rule in load_json(RULES / "unit-requirements.json")["rules"]} == {
        "size-system-allowed",
    }
    assert {rule["id"] for rule in load_json(RULES / "apparel-claims.json")["rules"]} == {
        "material-blend-composition",
        "organic-claim-evidence",
    }


def test_documents_summarize_public_guidance_with_citations() -> None:
    image_notes = (DOCUMENTS / "seller-image-requirements.md").read_text(encoding="utf-8")
    attribute_notes = (DOCUMENTS / "apparel-attribute-notes.md").read_text(encoding="utf-8")
    for text in (image_notes, attribute_notes):
        assert text.strip()
        assert "https://sellercentral.amazon.com/" in text
        assert "2026-10-26" in text
    assert IMAGE_SOURCE in image_notes
    assert ATTRIBUTE_SOURCE in attribute_notes
    assert SIZE_GUIDE_SOURCE in attribute_notes
