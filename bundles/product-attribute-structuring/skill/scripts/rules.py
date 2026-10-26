#!/usr/bin/env python3
"""Evaluate the Amazon US apparel compliance rules for one product record.

This script is the ``check_compliance`` step of the product-attribute-
structuring skill. It loads every ``*.json`` rule file from the knowledge
directory, keeps the rules that apply to the payload marketplace and the
``apparel`` category scope, and reports one finding per applicable rule.

This script ships inside the skill package and must run inside an enterprise
agent without Aura installed, so it uses the Python 3.10+ standard library
only. It imports its sibling ``package_lib`` module from its own directory,
which works when it is launched by absolute path from any working directory.

Usage::

    python scripts/rules.py --input attributes.json --category category.json \\
        --rules rules/ --output compliance.json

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

STEP = "check_compliance"
SEVERITIES = ("blocking", "warning")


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


def load_rules(directory: Path) -> list[dict[str, Any]]:
    """Load every rule in sorted file order, preserving array order per file."""
    if not directory.is_dir():
        raise ScriptError("invalid_rules", f"Rules directory {directory} does not exist")
    rules: list[dict[str, Any]] = []
    for path in sorted(directory.glob("*.json"), key=lambda item: item.name):
        try:
            payload = read_payload(path)
        except (OSError, ValueError) as exc:
            raise ScriptError("invalid_rules", f"Cannot read rule file {path}: {exc}") from exc
        if not isinstance(payload, dict) or not isinstance(payload.get("rules"), list):
            raise ScriptError(
                "invalid_rules", f"Rule file {path.name} must contain a rules array"
            )
        for candidate in payload["rules"]:
            if not isinstance(candidate, dict):
                raise ScriptError(
                    "invalid_rules", f"Rule file {path.name} contains a non-object rule"
                )
            rules.append(candidate)
    return rules


def rule_applies(rule: dict[str, Any], marketplace: str) -> bool:
    """Return True when the rule targets this marketplace and the apparel scope."""
    scope = rule.get("category_scope")
    if not isinstance(scope, list) or any(not isinstance(item, str) for item in scope):
        raise ScriptError(
            "invalid_rules", f"Rule {rule.get('id')!r} has an invalid category_scope"
        )
    rule_marketplace = rule.get("marketplace")
    if not isinstance(rule_marketplace, str):
        raise ScriptError(
            "invalid_rules", f"Rule {rule.get('id')!r} has an invalid marketplace"
        )
    return rule_marketplace == marketplace and "apparel" in scope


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


def _needle(check: dict[str, Any], operator: str) -> str:
    value = check.get("value")
    if (
        not isinstance(value, (str, int, float))
        or isinstance(value, bool)
        or not str(value).strip()
    ):
        raise ScriptError(
            "invalid_rule", f"{operator} check must declare a non-empty 'value'"
        )
    return str(value)


def _severity_result(severity: str) -> str:
    return "block" if severity == "blocking" else "warning"


def evaluate_check(
    check: dict[str, Any], attributes: dict[str, Any], severity_result: str
) -> str:
    """Return ``pass``, ``warning``, ``block``, or ``not_applicable``."""
    target_name = check.get("target")
    operator = check.get("operator")
    if not isinstance(target_name, str) or not target_name:
        raise ScriptError("invalid_rule", "Rule check must declare a target attribute")
    target = attributes.get(target_name)
    present = _has_value(target)

    if operator == "present":
        return "pass" if present else severity_result
    if operator == "implies":
        other = check.get("other")
        if not isinstance(other, str) or not other:
            raise ScriptError("invalid_rule", "implies check must declare an 'other' attribute")
        if not present:
            return "not_applicable"
        return "pass" if _has_value(attributes.get(other)) else severity_result
    if operator == "in":
        values = check.get("values")
        if not isinstance(values, list):
            raise ScriptError("invalid_rule", "in check must declare a 'values' array")
        if not present:
            return "not_applicable"
        return "pass" if target.get("value") in values else severity_result
    if operator == "contains":
        needle = _needle(check, operator).lower()
        if not present:
            return "not_applicable"
        haystack = str(target.get("value")).lower()
        return severity_result if needle in haystack else "pass"
    if operator == "evidence_contains":
        needle = _needle(check, operator).lower()
        if not present:
            return "not_applicable"
        evidence = target.get("evidence")
        quotes = [
            item["quote"]
            for item in (evidence if isinstance(evidence, list) else [])
            if isinstance(item, dict) and isinstance(item.get("quote"), str)
        ]
        in_evidence = any(needle in quote.lower() for quote in quotes)
        raw = target.get("raw")
        in_raw = isinstance(raw, str) and needle in raw.lower()
        in_value = needle in str(target.get("value")).lower()
        if in_evidence and not in_raw and not in_value:
            return severity_result
        return "pass"
    raise ScriptError("invalid_rule", f"Unknown check operator {operator!r}")


def evaluate_rule(rule: dict[str, Any], attributes: dict[str, Any]) -> dict[str, Any]:
    """Validate one rule and return its compliance finding."""
    rule_id = rule.get("id")
    severity = rule.get("severity")
    requirement = rule.get("requirement")
    evidence = rule.get("evidence")
    check = rule.get("check")
    if not isinstance(rule_id, str) or not rule_id.strip():
        raise ScriptError("invalid_rule", "Rule must declare a non-empty id")
    if severity not in SEVERITIES:
        raise ScriptError("invalid_rule", f"Rule {rule_id!r} has an invalid severity")
    if not isinstance(requirement, str) or not requirement.strip():
        raise ScriptError("invalid_rule", f"Rule {rule_id!r} has no requirement message")
    if (
        not isinstance(evidence, dict)
        or not isinstance(evidence.get("url"), str)
        or not evidence["url"].strip()
    ):
        raise ScriptError("invalid_rule", f"Rule {rule_id!r} has no evidence url")
    if not isinstance(check, dict):
        raise ScriptError("invalid_rule", f"Rule {rule_id!r} has no check object")
    result = evaluate_check(check, attributes, _severity_result(severity))
    return {
        "rule_id": rule_id,
        "severity": severity,
        "result": result,
        "message": requirement,
        "evidence_url": evidence["url"],
    }


def overall_status(findings: list[dict[str, Any]]) -> str:
    """Return ``block`` when any finding blocks, else ``warning``, else ``pass``."""
    results = {finding["result"] for finding in findings}
    if "block" in results:
        return "block"
    if "warning" in results:
        return "warning"
    return "pass"


def build_output(args: argparse.Namespace) -> dict[str, Any]:
    """Read the step inputs and evaluate every applicable rule."""
    attributes_payload = _load_object(Path(args.input), "invalid_input")
    category = _load_object(Path(args.category), "invalid_category")
    product_type = category.get("product_type")
    if not isinstance(product_type, str) or not product_type.strip():
        raise ScriptError("invalid_category", "Category input has no product_type")
    marketplace = attributes_payload.get("marketplace")
    if not isinstance(marketplace, str) or not marketplace.strip():
        raise ScriptError("invalid_input", "Input must include a non-empty marketplace")
    attributes = attributes_payload.get("attributes")
    if not isinstance(attributes, dict):
        raise ScriptError("invalid_input", "Input must include an attributes object")

    findings = [
        evaluate_rule(rule, attributes)
        for rule in load_rules(Path(args.rules))
        if rule_applies(rule, marketplace)
    ]
    return {"status": overall_status(findings), "findings": findings}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Evaluate Amazon US apparel compliance rules for one product."
    )
    parser.add_argument("--input", required=True, help="Product attributes payload")
    parser.add_argument("--category", required=True, help="Category mapping payload")
    parser.add_argument("--rules", required=True, help="Directory of rule JSON files")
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
