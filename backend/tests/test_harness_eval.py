"""End-to-end tests for the packaged harness golden-case runner.

The runner is exported with the harness and must work without Aura installed.
These tests assemble the real built-in package, extract it, and run the
packaged ``scripts/run_evals.py`` as an enterprise runtime would.
"""

from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any

import pytest

from aura.models import McpServer
from aura.services.skill_packages import SkillPackagesService

BUNDLE_NAME = "product-attribute-structuring"
CASE_COUNT = 8


def make_docling_server() -> McpServer:
    return McpServer(
        id="mcp-docling",
        name="docling",
        description="Local document conversion.",
        transport="stdio",
        command="uvx",
        args=[
            "--from",
            "docling-mcp[local]==2.2.1",
            "docling-mcp-server",
            "--transport",
            "stdio",
        ],
        env={"DOCLING_MCP_CONVERSION_MODE": "local"},
        url="",
        headers={},
        enabled=True,
        source_type="open-source",
        source_url="https://github.com/docling-project/docling-mcp",
        version="2.2.1",
        license="MIT",
        health_check={
            "description": "Convert a one-page fixture PDF and export its Markdown.",
            "tool": "convert_document_into_docling_document",
            "expected": "a document_key is returned, then Markdown is exported",
        },
    )


def build_builtin_package(tmp_path: Path) -> Path:
    service = SkillPackagesService(exports_dir=tmp_path / "exports")
    recipe = service.resolve_recipe(BUNDLE_NAME)
    build = service.build(recipe, [make_docling_server()], "harness-eval")
    destination = tmp_path / "package"
    with zipfile.ZipFile(build.zip_path) as archive:
        archive.extractall(destination)
    return destination / BUNDLE_NAME


def add_pdf_case(package: Path, *, record_extraction: bool = True) -> Path:
    """Copy a text case and turn it into a PDF case, optionally recording OCR."""
    examples = package / "references/examples"
    source_case = examples / "clean-shirt"
    case = examples / "scan-shirt"
    shutil.copytree(source_case, case)
    source_text = (case / "source.txt").read_text(encoding="utf-8")
    (case / "source.txt").unlink()
    (case / "source.pdf").write_bytes(b"%PDF-1.4\n% eval fixture\n")
    case_input = json.loads((case / "input.json").read_text(encoding="utf-8"))
    case_input["product_id"] = "scan-shirt"
    case_input["source_uri"] = "references/examples/scan-shirt/source.pdf"
    (case / "input.json").write_text(json.dumps(case_input), encoding="utf-8")
    for name in ("expected.extract_attributes.json", "expected.compose_record.json"):
        path = case / name
        envelope = json.loads(path.read_text(encoding="utf-8"))
        envelope["data"]["product_id"] = "scan-shirt"
        for attribute in envelope["data"]["attributes"].values():
            for span in attribute["evidence"]:
                if span["source"] == "source.txt":
                    span["source"] = "source.pdf"
        path.write_text(json.dumps(envelope), encoding="utf-8")
    if record_extraction:
        envelope = {
            "schema_version": "1.0",
            "skill": BUNDLE_NAME,
            "step": "extract_text",
            "status": "ok",
            "data": {
                "text": source_text,
                "tables": [],
                "source": {"name": "source.pdf", "kind": "pdf", "page_count": 1},
            },
            "artifacts": [],
            "evidence": [],
            "warnings": [],
            "error": None,
        }
        (case / "expected.extract_text.json").write_text(
            json.dumps(envelope), encoding="utf-8"
        )
    return case


def add_text_suffix_case(package: Path) -> Path:
    """Copy a text case and rename its source to the .text extension."""
    examples = package / "references/examples"
    case = examples / "text-shirt"
    shutil.copytree(examples / "clean-shirt", case)
    source_text = (case / "source.txt").read_text(encoding="utf-8")
    (case / "source.txt").unlink()
    (case / "source.text").write_text(source_text, encoding="utf-8")
    case_input = json.loads((case / "input.json").read_text(encoding="utf-8"))
    case_input["product_id"] = "text-shirt"
    case_input["source_uri"] = "references/examples/text-shirt/source.text"
    (case / "input.json").write_text(json.dumps(case_input), encoding="utf-8")
    for name in ("expected.extract_attributes.json", "expected.compose_record.json"):
        path = case / name
        envelope = json.loads(path.read_text(encoding="utf-8"))
        envelope["data"]["product_id"] = "text-shirt"
        for attribute in envelope["data"]["attributes"].values():
            for span in attribute["evidence"]:
                if span["source"] == "source.txt":
                    span["source"] = "source.text"
        path.write_text(json.dumps(envelope), encoding="utf-8")
    return case


def write_stub(path: Path, source: str) -> str:
    path.write_text(source, encoding="utf-8")
    return f"{sys.executable} {path}"


def run_evals(
    package: Path,
    *args: str,
    timeout: int = 180,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(package / "scripts/run_evals.py"), "--root", str(package), *args],
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def report_of(result: subprocess.CompletedProcess[str]) -> dict[str, Any]:
    assert result.stdout.strip(), result.stderr
    return json.loads(result.stdout)


def run_checker(package: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(package / "scripts/check_package.py"), "--root", str(package)],
        capture_output=True,
        text=True,
        timeout=60,
    )


def load_runner(package: Path) -> Any:
    """Import the packaged runner to exercise one helper in isolation."""
    spec = importlib.util.spec_from_file_location(
        "harness_run_evals", package / "scripts/run_evals.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


AGENT_STUB = """
import json
import sys
from pathlib import Path

request = json.load(sys.stdin)
root = Path(request["root"])
case = request["case"]
step = request["step"]
expected = json.loads(
    (root / "references/examples" / case / f"expected.{step}.json").read_text(encoding="utf-8")
)


def nudge(value):
    if isinstance(value, dict):
        return {
            key: (max(0.0, round(item - 0.01, 2)) if key == "confidence" else nudge(item))
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [nudge(item) for item in value]
    return value


print(json.dumps(nudge(expected)))
"""


TOOL_STUB = """
import json
import sys
from pathlib import Path

request = json.load(sys.stdin)
marker = Path(sys.argv[1])
marker.write_text(json.dumps(request), encoding="utf-8")
recorded = json.loads(
    (
        Path(request["root"])
        / "references/examples"
        / request["case"]
        / "expected.extract_text.json"
    ).read_text(encoding="utf-8")
)
print(json.dumps(recorded))
"""


HALLUCINATED_QUOTE_STUB = """
import json
import sys
from pathlib import Path

request = json.load(sys.stdin)
root = Path(request["root"])
case = request["case"]
step = request["step"]
expected = json.loads(
    (root / "references/examples" / case / f"expected.{step}.json").read_text(encoding="utf-8")
)
if step == "extract_attributes":
    attribute = next(iter(expected["data"]["attributes"].values()))
    attribute["evidence"][0]["quote"] = "fabric invented by the model"
print(json.dumps(expected))
"""


WRONG_ATTRIBUTE_STUB = """
import json
import sys
from pathlib import Path

request = json.load(sys.stdin)
root = Path(request["root"])
case = request["case"]
step = request["step"]
expected = json.loads(
    (root / "references/examples" / case / f"expected.{step}.json").read_text(encoding="utf-8")
)
if step == "extract_attributes":
    expected["data"]["attributes"]["color"]["value"] = "Burgundy"
    expected["data"]["attributes"]["color"]["raw"] = "Burgundy"
print(json.dumps(expected))
"""


WRONG_UNIT_STUB = """
import json
import sys
from pathlib import Path

request = json.load(sys.stdin)
root = Path(request["root"])
case = request["case"]
step = request["step"]
expected = json.loads(
    (root / "references/examples" / case / f"expected.{step}.json").read_text(encoding="utf-8")
)
if step == "extract_attributes" and case == "messy-copy":
    expected["data"]["attributes"]["length"]["unit"] = "cm"
    expected["data"]["attributes"]["length"]["raw"] = "30 cm"
print(json.dumps(expected))
"""


WRONG_CATEGORY_STUB = """
import json
import sys
from pathlib import Path

request = json.load(sys.stdin)
root = Path(request["root"])
case = request["case"]
step = request["step"]
expected = json.loads(
    (root / "references/examples" / case / f"expected.{step}.json").read_text(encoding="utf-8")
)
if step == "map_category":
    expected["data"]["product_type"] = "DRESS" if expected["data"]["product_type"] == "SHIRT" else "SHIRT"
print(json.dumps(expected))
"""


def test_builtin_harness_passes_its_own_replay_evals(tmp_path: Path) -> None:
    package = build_builtin_package(tmp_path)

    result = run_evals(package)

    report = report_of(result)
    assert result.returncode == 0, json.dumps(report, indent=2)
    assert report["mode"] == "replay"
    assert report["static"]["valid"] is True
    assert report["summary"] == {
        "cases": CASE_COUNT,
        "passed": CASE_COUNT,
        "failed": 0,
        "needs_review": 0,
        "skipped": 0,
    }
    assert all(case["status"] == "passed" for case in report["cases"])


def test_runner_replays_a_recorded_non_text_extraction(tmp_path: Path) -> None:
    package = build_builtin_package(tmp_path)
    add_pdf_case(package)

    result = run_evals(package, "--case", "scan-shirt")

    report = report_of(result)
    assert result.returncode == 0, json.dumps(report, indent=2)
    case = next(case for case in report["cases"] if case["name"] == "scan-shirt")
    assert case["status"] == "passed"
    extract = next(step for step in case["steps"] if step["id"] == "extract_text")
    assert extract["source"] == "replay"


def test_runner_accepts_evidence_quoted_from_a_table(tmp_path: Path) -> None:
    package = build_builtin_package(tmp_path)
    case = add_pdf_case(package)
    extraction_path = case / "expected.extract_text.json"
    extraction = json.loads(extraction_path.read_text(encoding="utf-8"))
    extraction["data"]["text"] = extraction["data"]["text"].replace("Navy Blue", "")
    extraction["data"]["tables"] = [{"page": 1, "rows": [["Navy Blue"]]}]
    extraction_path.write_text(json.dumps(extraction), encoding="utf-8")

    result = run_evals(package, "--case", "scan-shirt")

    report = report_of(result)
    assert result.returncode == 0, json.dumps(report, indent=2)
    assert report["cases"][0]["status"] == "passed"


def test_runner_rejects_fabricated_envelope_evidence(
    tmp_path: Path,
) -> None:
    package = build_builtin_package(tmp_path)
    path = (
        package
        / "references/examples/clean-shirt/expected.map_category.json"
    )
    envelope = json.loads(path.read_text(encoding="utf-8"))
    envelope["evidence"] = [
        {
            "source": "source.txt",
            "locator": "line:1",
            "quote": "fabric invented by the model",
        }
    ]
    path.write_text(json.dumps(envelope), encoding="utf-8")

    result = run_evals(package, "--case", "clean-shirt")

    report = report_of(result)
    assert result.returncode == 1, json.dumps(report, indent=2)
    checks = report["cases"][0]["final"]["checks"]
    quotes = next(
        check for check in checks if check["name"] == "envelope.evidence.quotes"
    )
    assert quotes["ok"] is False


def test_runner_rejects_evidence_stitched_across_text_and_table_boundaries(
    tmp_path: Path,
) -> None:
    package = build_builtin_package(tmp_path)
    case = add_pdf_case(package)
    extraction_path = case / "expected.extract_text.json"
    extraction = json.loads(extraction_path.read_text(encoding="utf-8"))
    extraction["data"]["text"] = extraction["data"]["text"].replace(
        "Navy Blue", ""
    ).rstrip("\n")
    extraction["data"]["tables"] = [{"page": 1, "rows": [["Navy Blue"]]}]
    extraction_path.write_text(json.dumps(extraction), encoding="utf-8")
    fabricated = "Regular\nNavy Blue"
    for name in ("expected.extract_attributes.json", "expected.compose_record.json"):
        path = case / name
        envelope = json.loads(path.read_text(encoding="utf-8"))
        envelope["data"]["attributes"]["color"]["evidence"][0]["quote"] = fabricated
        path.write_text(json.dumps(envelope), encoding="utf-8")

    result = run_evals(package, "--case", "scan-shirt")

    report = report_of(result)
    assert result.returncode == 1, json.dumps(report, indent=2)
    checks = report["cases"][0]["final"]["checks"]
    quotes = next(check for check in checks if check["name"] == "evidence.quotes")
    assert quotes["ok"] is False


def test_runner_delegates_a_non_text_extraction_to_the_tool_command(
    tmp_path: Path,
) -> None:
    package = build_builtin_package(tmp_path)
    add_pdf_case(package)
    marker = tmp_path / "tool-request.json"
    tool = write_stub(tmp_path / "tool_stub.py", TOOL_STUB) + f" {marker}"
    agent = write_stub(tmp_path / "agent_stub.py", AGENT_STUB)

    result = run_evals(
        package,
        "--case",
        "scan-shirt",
        "--agent-command",
        agent,
        "--tool-command",
        tool,
    )

    report = report_of(result)
    assert result.returncode == 0, json.dumps(report, indent=2)
    case = next(case for case in report["cases"] if case["name"] == "scan-shirt")
    extract = next(step for step in case["steps"] if step["id"] == "extract_text")
    assert extract["source"] == "command"
    request = json.loads(marker.read_text(encoding="utf-8"))
    assert request["step"] == "extract_text"
    assert request["executor"] == "tool"
    assert request["input"] == {
        "uri": "references/examples/scan-shirt/source.pdf"
    }
    assert request["output_schema"] == "references/contracts/ocr-text.schema.json"


def test_runner_accepts_a_text_source_with_the_text_suffix(tmp_path: Path) -> None:
    package = build_builtin_package(tmp_path)
    add_text_suffix_case(package)

    result = run_evals(package, "--case", "text-shirt")

    report = report_of(result)
    assert result.returncode == 0, json.dumps(report, indent=2)
    case = report["cases"][0]
    assert case["status"] == "passed"
    assert case["steps"][0]["source"] == "builtin"


def test_runner_rejects_an_unknown_source_suffix(tmp_path: Path) -> None:
    package = build_builtin_package(tmp_path)
    (package / "scripts/check_package.py").write_text(
        "import json\nprint(json.dumps({'valid': True, 'errors': [], 'warnings': []}))\n",
        encoding="utf-8",
    )
    case = package / "references/examples/clean-shirt"
    (case / "source.docx").write_text("A document", encoding="utf-8")
    input_path = case / "input.json"
    case_input = json.loads(input_path.read_text(encoding="utf-8"))
    case_input["source_uri"] = "references/examples/clean-shirt/source.docx"
    input_path.write_text(json.dumps(case_input), encoding="utf-8")

    result = run_evals(package, "--case", "clean-shirt")

    report = report_of(result)
    assert result.returncode == 1, json.dumps(report, indent=2)
    case_report = report["cases"][0]
    assert case_report["status"] == "failed"
    assert any("unsupported" in error for error in case_report["errors"])


def test_runner_skips_a_non_text_case_without_a_recorded_extraction(
    tmp_path: Path,
) -> None:
    package = build_builtin_package(tmp_path)
    add_pdf_case(package, record_extraction=False)

    result = run_evals(package, "--case", "scan-shirt")

    report = report_of(result)
    assert result.returncode == 0, json.dumps(report, indent=2)
    case = next(case for case in report["cases"] if case["name"] == "scan-shirt")
    assert case["status"] == "skipped"
    assert any("--tool-command" in error for error in case["errors"])


def test_runner_writes_every_envelope_to_the_output_dir(tmp_path: Path) -> None:
    package = build_builtin_package(tmp_path)
    output_dir = tmp_path / "envelopes"

    result = run_evals(
        package,
        "--case",
        "clean-shirt",
        "--output-dir",
        str(output_dir),
    )

    report = report_of(result)
    assert result.returncode == 0, json.dumps(report, indent=2)
    written = sorted(path.name for path in (output_dir / "clean-shirt").iterdir())
    assert written == [
        "check_completeness.json",
        "check_compliance.json",
        "compose_record.json",
        "extract_attributes.json",
        "extract_text.json",
        "map_category.json",
        "normalize_units.json",
    ]


def test_runner_rejects_an_unknown_case(tmp_path: Path) -> None:
    package = build_builtin_package(tmp_path)

    result = run_evals(package, "--case", "no-such-case")

    report = report_of(result)
    assert result.returncode == 1, json.dumps(report, indent=2)
    assert any("unknown case" in error for error in report["errors"])
    assert report["summary"]["cases"] == 0


def test_runner_rejects_a_recorded_output_that_drops_the_input_product_id(
    tmp_path: Path,
) -> None:
    package = build_builtin_package(tmp_path)
    for name in ("expected.extract_attributes.json", "expected.compose_record.json"):
        path = package / "references/examples/clean-shirt" / name
        envelope = json.loads(path.read_text(encoding="utf-8"))
        envelope["data"]["product_id"] = "other-shirt"
        path.write_text(json.dumps(envelope), encoding="utf-8")

    result = run_evals(package, "--case", "clean-shirt")

    report = report_of(result)
    assert result.returncode == 1, json.dumps(report, indent=2)
    case = report["cases"][0]
    assert case["status"] == "failed"
    assert any(
        check["name"] == "input.product_id" and check["ok"] is False
        for check in case["final"]["checks"]
    )


def test_runner_reports_a_mismatched_final_record(tmp_path: Path) -> None:
    package = build_builtin_package(tmp_path)
    expected_path = package / "references/examples/clean-shirt/expected.compose_record.json"
    expected = json.loads(expected_path.read_text(encoding="utf-8"))
    expected["data"]["missing_required"] = ["color"]
    expected_path.write_text(json.dumps(expected), encoding="utf-8")

    result = run_evals(package)

    report = report_of(result)
    assert result.returncode == 1
    failed = [case for case in report["cases"] if case["status"] == "failed"]
    assert [case["name"] for case in failed] == ["clean-shirt"]
    assert any("final" in error.lower() for error in failed[0]["errors"])


def test_runner_live_mode_delegates_agent_steps_and_tolerates_confidence_variation(
    tmp_path: Path,
) -> None:
    package = build_builtin_package(tmp_path)
    command = write_stub(tmp_path / "agent_stub.py", AGENT_STUB)

    result = run_evals(package, "--agent-command", command)

    report = report_of(result)
    assert result.returncode == 0, json.dumps(report, indent=2)
    assert report["mode"] == "live"
    assert report["summary"]["passed"] == CASE_COUNT
    assert any(
        step["source"] == "command"
        for case in report["cases"]
        for step in case["steps"]
        if step["id"] == "extract_attributes"
    )


LEAKY_FAILURE_STUB = """
import sys

print("RUNTIME_TOKEN=sk-test-not-a-real-token-1234567890", file=sys.stderr)
raise SystemExit(1)
"""


def test_runner_does_not_repeat_runtime_command_stderr(tmp_path: Path) -> None:
    package = build_builtin_package(tmp_path)
    command = write_stub(tmp_path / "leaky_stub.py", LEAKY_FAILURE_STUB)

    result = run_evals(
        package, "--case", "clean-shirt", "--agent-command", command
    )

    report = report_of(result)
    assert result.returncode == 1
    rendered = json.dumps(report)
    assert "runtime command failed" in rendered
    assert "sk-test-not-a-real-token" not in rendered


def test_runner_rejects_evidence_that_does_not_quote_the_source(
    tmp_path: Path,
) -> None:
    package = build_builtin_package(tmp_path)
    command = write_stub(
        tmp_path / "hallucinated_quote_stub.py", HALLUCINATED_QUOTE_STUB
    )

    result = run_evals(
        package, "--case", "clean-shirt", "--agent-command", command
    )

    report = report_of(result)
    assert result.returncode == 1, json.dumps(report, indent=2)
    case = report["cases"][0]
    assert case["status"] == "failed"
    assert any(
        check["name"] == "evidence.quotes" and check["ok"] is False
        for check in case["final"]["checks"]
    )


def test_runner_live_mode_rejects_a_wrong_attribute_value(tmp_path: Path) -> None:
    package = build_builtin_package(tmp_path)
    command = write_stub(tmp_path / "wrong_attribute_stub.py", WRONG_ATTRIBUTE_STUB)

    result = run_evals(
        package, "--case", "clean-shirt", "--agent-command", command
    )

    report = report_of(result)
    assert result.returncode == 1, json.dumps(report, indent=2)
    case = report["cases"][0]
    assert case["status"] == "failed"
    assert any(
        check["name"] == "attributes.values" and check["ok"] is False
        for check in case["final"]["checks"]
    )


def test_runner_live_mode_rejects_a_wrong_attribute_unit(tmp_path: Path) -> None:
    package = build_builtin_package(tmp_path)
    command = write_stub(tmp_path / "wrong_unit_stub.py", WRONG_UNIT_STUB)

    result = run_evals(
        package, "--case", "messy-copy", "--agent-command", command
    )

    report = report_of(result)
    assert result.returncode == 1, json.dumps(report, indent=2)
    case = report["cases"][0]
    assert case["status"] == "failed"
    assert any(
        check["name"] == "attributes.units" and check["ok"] is False
        for check in case["final"]["checks"]
    )


def test_runner_live_mode_rejects_a_wrong_category(tmp_path: Path) -> None:
    package = build_builtin_package(tmp_path)
    command = write_stub(tmp_path / "wrong_category_stub.py", WRONG_CATEGORY_STUB)

    result = run_evals(package, "--agent-command", command)

    report = report_of(result)
    assert result.returncode == 1
    failed = [case for case in report["cases"] if case["status"] == "failed"]
    assert failed
    assert any(
        check["name"] == "category.product_type" and check["ok"] is False
        for case in failed
        for check in case["final"]["checks"]
    )


FAILED_AGENT_STUB = """
import json
import sys
from pathlib import Path

request = json.load(sys.stdin)
root = Path(request["root"])
counter = Path(sys.argv[1])
calls = int(counter.read_text(encoding="utf-8")) if counter.exists() else 0
counter.write_text(str(calls + 1), encoding="utf-8")
expected = json.loads(
    (
        root / "references/examples" / request["case"] / f"expected.{request['step']}.json"
    ).read_text(encoding="utf-8")
)
if request["step"] == "extract_attributes":
    expected["status"] = "failed"
    expected["data"] = {}
    expected["error"] = {"code": "model_error", "message": "model unavailable"}
print(json.dumps(expected))
"""


RETRY_STUB = """
import json
import sys
from pathlib import Path

request = json.load(sys.stdin)
root = Path(request["root"])
counter = Path(sys.argv[1])
calls = int(counter.read_text(encoding="utf-8")) if counter.exists() else 0
calls += 1
counter.write_text(str(calls), encoding="utf-8")
if request["step"] == "extract_attributes" and calls == 1:
    print(json.dumps({}))
else:
    expected = json.loads(
        (
            root / "references/examples" / request["case"] / f"expected.{request['step']}.json"
        ).read_text(encoding="utf-8")
    )
    print(json.dumps(expected))
"""


def test_runner_reports_a_failed_agent_envelope_without_retrying(
    tmp_path: Path,
) -> None:
    package = build_builtin_package(tmp_path)
    counter = tmp_path / "fail_counter.txt"
    command = write_stub(
        tmp_path / "failed_agent_stub.py", FAILED_AGENT_STUB
    ) + f" {counter}"

    result = run_evals(package, "--case", "clean-shirt", "--agent-command", command)

    report = report_of(result)
    assert result.returncode == 1, json.dumps(report, indent=2)
    case = report["cases"][0]
    assert case["status"] == "failed"
    assert any(
        "model_error" in error and "model unavailable" in error
        for error in case["errors"]
    )
    assert counter.read_text(encoding="utf-8") == "1"


def test_runner_retries_an_invalid_agent_output_once(tmp_path: Path) -> None:
    package = build_builtin_package(tmp_path)
    counter = tmp_path / "counter.txt"
    command = write_stub(tmp_path / "retry_stub.py", RETRY_STUB) + f" {counter}"

    result = run_evals(package, "--agent-command", command)

    report = report_of(result)
    assert result.returncode == 0, json.dumps(report, indent=2)
    assert report["summary"]["passed"] == CASE_COUNT
    assert counter.read_text(encoding="utf-8") == str(1 + CASE_COUNT * 2)


def test_runner_does_not_retry_a_script_step_in_live_mode(
    tmp_path: Path,
) -> None:
    package = build_builtin_package(tmp_path)
    counter = tmp_path / "script_counter.txt"
    (package / "scripts/normalize_units.py").write_text(
        "import json\n"
        "import sys\n"
        "from pathlib import Path\n"
        f"counter = Path({str(counter)!r})\n"
        "calls = int(counter.read_text(encoding='utf-8')) if counter.exists() else 0\n"
        "counter.write_text(str(calls + 1), encoding='utf-8')\n"
        "output = Path(sys.argv[sys.argv.index('--output') + 1])\n"
        "output.write_text(json.dumps({}), encoding='utf-8')\n",
        encoding="utf-8",
    )
    pipeline_path = package / "references/pipeline.json"
    pipeline = json.loads(pipeline_path.read_text(encoding="utf-8"))
    step = next(
        step for step in pipeline["steps"] if step["id"] == "normalize_units"
    )
    step["output"]["on_invalid"] = "retry_once"
    pipeline_path.write_text(json.dumps(pipeline), encoding="utf-8")
    agent = write_stub(tmp_path / "agent_stub.py", AGENT_STUB)

    result = run_evals(
        package, "--case", "clean-shirt", "--agent-command", agent
    )

    report = report_of(result)
    assert result.returncode == 1, json.dumps(report, indent=2)
    assert report["cases"][0]["status"] == "failed"
    assert counter.read_text(encoding="utf-8") == "1"


def test_runner_rejects_a_script_that_writes_success_then_exits_nonzero(
    tmp_path: Path,
) -> None:
    package = build_builtin_package(tmp_path)
    script_path = package / "scripts/compose_record.py"
    script = script_path.read_text(encoding="utf-8").replace(
        'if __name__ == "__main__":\n    raise SystemExit(main())',
        'if __name__ == "__main__":\n    main()\n    raise SystemExit(1)',
    )
    script_path.write_text(script, encoding="utf-8")

    result = run_evals(package, "--case", "clean-shirt")

    report = report_of(result)
    assert result.returncode == 1, json.dumps(report, indent=2)
    case = report["cases"][0]
    assert case["status"] == "failed"
    assert any("compose_record" in error for error in case["errors"])


def test_runner_rejects_a_text_helper_that_writes_success_then_exits_nonzero(
    tmp_path: Path,
) -> None:
    package = build_builtin_package(tmp_path)
    script_path = package / "scripts/normalize_source.py"
    script = script_path.read_text(encoding="utf-8").replace(
        'if __name__ == "__main__":\n    raise SystemExit(main())',
        'if __name__ == "__main__":\n    main()\n    raise SystemExit(1)',
    )
    script_path.write_text(script, encoding="utf-8")

    result = run_evals(package, "--case", "clean-shirt")

    report = report_of(result)
    assert result.returncode == 1, json.dumps(report, indent=2)
    case = report["cases"][0]
    assert case["status"] == "failed"
    assert any("extract_text" in error for error in case["errors"])


def test_runner_surfaces_a_script_failed_envelope(tmp_path: Path) -> None:
    package = build_builtin_package(tmp_path)
    script_path = package / "scripts/compose_record.py"
    script_path.write_text(
        """
import argparse
import json
import sys
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("--output", required=True)
args, _ = parser.parse_known_args()
root = Path(__file__).resolve().parents[1]
base = json.loads(
    (root / "references/examples/clean-shirt/expected.compose_record.json").read_text(
        encoding="utf-8"
    )
)
base["status"] = "failed"
base["data"] = {}
base["error"] = {"code": "boom", "message": "script exploded"}
Path(args.output).write_text(json.dumps(base), encoding="utf-8")
sys.exit(1)
""".lstrip(),
        encoding="utf-8",
    )

    result = run_evals(package, "--case", "clean-shirt")

    report = report_of(result)
    assert result.returncode == 1, json.dumps(report, indent=2)
    case = report["cases"][0]
    assert case["status"] == "failed"
    assert any("boom" in error for error in case["errors"])


def test_runner_refuses_a_package_that_fails_the_static_check(tmp_path: Path) -> None:
    package = build_builtin_package(tmp_path)
    (package / "references/integration.md").unlink()

    result = run_evals(package)

    report = report_of(result)
    assert result.returncode == 1
    assert report["static"]["valid"] is False
    assert "package static check failed" in report["errors"]
    assert report["summary"]["cases"] == 0


def test_runner_enforces_review_gate_until_approved(tmp_path: Path) -> None:
    package = build_builtin_package(tmp_path)
    pipeline_path = package / "references/pipeline.json"
    pipeline = json.loads(pipeline_path.read_text(encoding="utf-8"))
    pipeline["steps"][1]["review_gate"] = True
    pipeline_path.write_text(json.dumps(pipeline), encoding="utf-8")

    blocked = run_evals(package, "--case", "clean-shirt")

    blocked_report = report_of(blocked)
    assert blocked.returncode == 1, json.dumps(blocked_report, indent=2)
    case = blocked_report["cases"][0]
    assert case["status"] == "needs_review"
    assert any("review_gate" in error for error in case["errors"])
    assert blocked_report["summary"]["failed"] == 0
    assert blocked_report["summary"]["needs_review"] == 1
    assert blocked_report["summary"]["passed"] == 0

    approved = run_evals(
        package, "--case", "clean-shirt", "--approve-review"
    )

    approved_report = report_of(approved)
    assert approved.returncode == 0, json.dumps(approved_report, indent=2)
    assert approved_report["cases"][0]["status"] == "passed"


def test_runner_does_not_bypass_a_review_gate_on_the_final_step(
    tmp_path: Path,
) -> None:
    package = build_builtin_package(tmp_path)
    pipeline_path = package / "references/pipeline.json"
    pipeline = json.loads(pipeline_path.read_text(encoding="utf-8"))
    pipeline["steps"][-1]["review_gate"] = True
    pipeline_path.write_text(json.dumps(pipeline), encoding="utf-8")

    blocked = run_evals(package, "--case", "clean-shirt")

    blocked_report = report_of(blocked)
    assert blocked.returncode == 1, json.dumps(blocked_report, indent=2)
    assert blocked_report["cases"][0]["status"] == "needs_review"

    approved = run_evals(
        package, "--case", "clean-shirt", "--approve-review"
    )

    approved_report = report_of(approved)
    assert approved.returncode == 0, json.dumps(approved_report, indent=2)
    assert approved_report["cases"][0]["status"] == "passed"


def test_checker_requires_an_expected_output_for_every_agent_step(tmp_path: Path) -> None:
    package = build_builtin_package(tmp_path)
    (package / "references/examples/clean-shirt/expected.map_category.json").unlink()

    result = subprocess.run(
        [sys.executable, str(package / "scripts/check_package.py"), "--root", str(package)],
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert result.returncode == 1
    assert "expected.map_category.json" in result.stdout


def test_checker_rejects_a_non_object_step_input(tmp_path: Path) -> None:
    package = build_builtin_package(tmp_path)
    pipeline_path = package / "references/pipeline.json"
    pipeline = json.loads(pipeline_path.read_text(encoding="utf-8"))
    pipeline["steps"][0]["input"] = "${inputs.product.source_uri}"
    pipeline_path.write_text(json.dumps(pipeline), encoding="utf-8")

    result = subprocess.run(
        [sys.executable, str(package / "scripts/check_package.py"), "--root", str(package)],
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert result.returncode == 1
    assert "must declare an 'input' object" in result.stdout


def test_checker_rejects_an_unknown_source_suffix(tmp_path: Path) -> None:
    package = build_builtin_package(tmp_path)
    case = package / "references/examples/clean-shirt"
    (case / "source.docx").write_text("A document", encoding="utf-8")
    input_path = case / "input.json"
    case_input = json.loads(input_path.read_text(encoding="utf-8"))
    case_input["source_uri"] = "references/examples/clean-shirt/source.docx"
    input_path.write_text(json.dumps(case_input), encoding="utf-8")

    result = subprocess.run(
        [sys.executable, str(package / "scripts/check_package.py"), "--root", str(package)],
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert result.returncode == 1
    assert "unsupported suffix" in result.stdout


def test_runner_rejects_a_non_object_tool_input_without_crashing(
    tmp_path: Path,
) -> None:
    package = build_builtin_package(tmp_path)
    (package / "scripts/check_package.py").write_text(
        "import json\nprint(json.dumps({'valid': True, 'errors': [], 'warnings': []}))\n",
        encoding="utf-8",
    )
    pipeline_path = package / "references/pipeline.json"
    pipeline = json.loads(pipeline_path.read_text(encoding="utf-8"))
    pipeline["steps"][0]["input"] = "${inputs.product.source_uri}"
    pipeline_path.write_text(json.dumps(pipeline), encoding="utf-8")

    result = run_evals(package, "--case", "clean-shirt")

    report = report_of(result)
    assert result.returncode == 1, json.dumps(report, indent=2)
    case = report["cases"][0]
    assert case["status"] == "failed"
    assert any("input must be an object" in error for error in case["errors"])


def test_runner_emits_json_for_an_internal_error(
    tmp_path: Path, capsys: Any
) -> None:
    package = build_builtin_package(tmp_path)
    runner = load_runner(package)

    def explode(self: Any, selected: list[str] | None = None) -> dict[str, Any]:
        raise RuntimeError("boom")

    runner.EvalRunner.run = explode

    code = runner.main(["--root", str(package)])

    output = capsys.readouterr().out
    assert code == 2
    report = json.loads(output)
    assert "internal error" in report["error"]
    assert "RuntimeError: boom" in report["error"]


def test_checker_requires_an_expected_output_for_every_validator_step(
    tmp_path: Path,
) -> None:
    package = build_builtin_package(tmp_path)
    pipeline_path = package / "references/pipeline.json"
    pipeline = json.loads(pipeline_path.read_text(encoding="utf-8"))
    pipeline["steps"].insert(
        -1,
        {
            "id": "validate_compliance",
            "executor": "validator",
            "input": {"data": "${steps.check_compliance.output.data}"},
            "output": {
                "schema": "references/contracts/compliance-report.schema.json",
                "on_invalid": "stop",
            },
        },
    )
    pipeline_path.write_text(json.dumps(pipeline), encoding="utf-8")
    skill_path = package / "SKILL.md"
    skill_path.write_text(
        skill_path.read_text(encoding="utf-8") + "\nvalidate_compliance\n",
        encoding="utf-8",
    )

    result = subprocess.run(
        [sys.executable, str(package / "scripts/check_package.py"), "--root", str(package)],
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert result.returncode == 1
    assert "expected.validate_compliance.json" in result.stdout


def test_checker_requires_an_expected_output_for_the_final_step(tmp_path: Path) -> None:
    package = build_builtin_package(tmp_path)
    (package / "references/examples/clean-shirt/expected.compose_record.json").unlink()

    result = subprocess.run(
        [sys.executable, str(package / "scripts/check_package.py"), "--root", str(package)],
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert result.returncode == 1
    assert "expected.compose_record.json" in result.stdout


def test_checker_requires_the_text_extraction_helper(tmp_path: Path) -> None:
    package = build_builtin_package(tmp_path)
    (package / "scripts/normalize_source.py").unlink()

    result = run_checker(package)

    assert result.returncode == 1
    assert "scripts/normalize_source.py" in result.stdout


def test_checker_does_not_write_bytecode_into_the_package(tmp_path: Path) -> None:
    package = build_builtin_package(tmp_path)

    result = run_checker(package)

    assert result.returncode == 0, result.stdout + result.stderr
    assert not (package / "scripts/__pycache__").exists()


def test_checker_rejects_an_unsafe_step_id(tmp_path: Path) -> None:
    package = build_builtin_package(tmp_path)
    pipeline_path = package / "references/pipeline.json"
    pipeline = json.loads(pipeline_path.read_text(encoding="utf-8"))
    pipeline["steps"][-1]["id"] = "../compose_record"
    pipeline_path.write_text(json.dumps(pipeline), encoding="utf-8")

    result = run_checker(package)

    assert result.returncode == 1
    assert "invalid step id" in result.stdout


def test_checker_rejects_an_envelope_error_without_failed_status(
    tmp_path: Path,
) -> None:
    package = build_builtin_package(tmp_path)
    path = (
        package
        / "references/examples/clean-shirt/expected.map_category.json"
    )
    envelope = json.loads(path.read_text(encoding="utf-8"))
    envelope["error"] = {"code": "unexpected", "message": "must be null"}
    path.write_text(json.dumps(envelope), encoding="utf-8")

    result = run_checker(package)

    assert result.returncode == 1
    assert "error must be null" in result.stdout


def test_runner_rejects_an_unsafe_step_id_before_replaying(
    tmp_path: Path,
) -> None:
    package = build_builtin_package(tmp_path)
    (package / "scripts/check_package.py").write_text(
        "import json\nprint(json.dumps({'valid': True, 'errors': [], 'warnings': []}))\n",
        encoding="utf-8",
    )
    pipeline_path = package / "references/pipeline.json"
    pipeline = json.loads(pipeline_path.read_text(encoding="utf-8"))
    pipeline["steps"][-1]["id"] = "../compose_record"
    pipeline_path.write_text(json.dumps(pipeline), encoding="utf-8")

    result = run_evals(package)

    report = report_of(result)
    assert result.returncode == 1, json.dumps(report, indent=2)
    assert any("invalid step id" in error for error in report["errors"])


def test_runner_rejects_a_non_object_step_without_crashing(
    tmp_path: Path,
) -> None:
    package = build_builtin_package(tmp_path)
    (package / "scripts/check_package.py").write_text(
        "import json\nprint(json.dumps({'valid': True, 'errors': [], 'warnings': []}))\n",
        encoding="utf-8",
    )
    pipeline_path = package / "references/pipeline.json"
    pipeline = json.loads(pipeline_path.read_text(encoding="utf-8"))
    pipeline["steps"] = ["not-a-step"]
    pipeline_path.write_text(json.dumps(pipeline), encoding="utf-8")

    result = run_evals(package)

    report = report_of(result)
    assert result.returncode == 1, json.dumps(report, indent=2)
    assert any(
        "steps must be JSON objects" in error for error in report["errors"]
    )


def test_runner_rejects_a_success_envelope_with_an_error(
    tmp_path: Path,
) -> None:
    package = build_builtin_package(tmp_path)
    (package / "scripts/check_package.py").write_text(
        "import json\nprint(json.dumps({'valid': True, 'errors': [], 'warnings': []}))\n",
        encoding="utf-8",
    )
    path = (
        package
        / "references/examples/clean-shirt/expected.map_category.json"
    )
    envelope = json.loads(path.read_text(encoding="utf-8"))
    envelope["error"] = {"code": "unexpected", "message": "must be null"}
    path.write_text(json.dumps(envelope), encoding="utf-8")

    result = run_evals(package, "--case", "clean-shirt")

    report = report_of(result)
    assert result.returncode == 1, json.dumps(report, indent=2)
    case = report["cases"][0]
    assert any("error must be null" in error for error in case["errors"])


def test_runner_does_not_repeat_static_checker_stderr(tmp_path: Path) -> None:
    package = build_builtin_package(tmp_path)
    (package / "scripts/check_package.py").write_text(
        "import sys\nprint('secret=abc123', file=sys.stderr)\nsys.exit(1)\n",
        encoding="utf-8",
    )

    result = run_evals(package)

    report = report_of(result)
    assert result.returncode == 1, json.dumps(report, indent=2)
    assert "secret=abc123" not in result.stdout
    assert any(
        "did not emit a JSON report" in error
        for error in report["static"]["errors"]
    )


def test_runner_surfaces_a_static_checker_internal_error(tmp_path: Path) -> None:
    package = build_builtin_package(tmp_path)
    (package / "scripts/check_package.py").write_text(
        "import json, sys\n"
        "print(json.dumps({'valid': False, 'error': 'RuntimeError: classifier failed'}))\n"
        "sys.exit(2)\n",
        encoding="utf-8",
    )

    result = run_evals(package)

    report = report_of(result)
    assert result.returncode == 1, json.dumps(report, indent=2)
    assert any(
        "classifier failed" in error for error in report["static"]["errors"]
    )


def test_runner_explains_a_static_checker_failure_without_details(
    tmp_path: Path,
) -> None:
    package = build_builtin_package(tmp_path)
    (package / "scripts/check_package.py").write_text(
        "import json, sys\n"
        "print(json.dumps({'valid': True, 'errors': [], 'warnings': []}))\n"
        "sys.exit(1)\n",
        encoding="utf-8",
    )

    result = run_evals(package)

    report = report_of(result)
    assert result.returncode == 1, json.dumps(report, indent=2)
    assert any(
        "no error detail was emitted" in error
        for error in report["static"]["errors"]
    )


def test_runner_reports_a_tool_command_only_run_as_live(
    tmp_path: Path,
) -> None:
    package = build_builtin_package(tmp_path)
    add_pdf_case(package)
    marker = tmp_path / "tool-request.json"
    tool = write_stub(tmp_path / "tool_stub.py", TOOL_STUB) + f" {marker}"

    result = run_evals(
        package, "--case", "scan-shirt", "--tool-command", tool
    )

    report = report_of(result)
    assert result.returncode == 0, json.dumps(report, indent=2)
    assert report["mode"] == "live"
    case = report["cases"][0]
    extract = next(step for step in case["steps"] if step["id"] == "extract_text")
    assert extract["source"] == "command"


def test_runner_json_encodes_embedded_scalar_references(
    tmp_path: Path,
) -> None:
    package = build_builtin_package(tmp_path)
    runner = load_runner(package)
    inputs = {"flag": True, "missing": None, "price": 3.5, "label": "US"}

    assert runner.resolve_value(
        [
            "flag=${inputs.flag}",
            "missing=${inputs.missing}",
            "price=${inputs.price}",
            "label=${inputs.label}",
            "${inputs.flag}",
        ],
        inputs,
        {},
    ) == ["flag=true", "missing=null", "price=3.5", "label=US", True]


ALWAYS_INVALID_AGENT_STUB = """
import json
import sys
from pathlib import Path

request = json.load(sys.stdin)
root = Path(request["root"])
counter = Path(sys.argv[1])
calls = int(counter.read_text(encoding="utf-8")) if counter.exists() else 0
counter.write_text(str(calls + 1), encoding="utf-8")
if request["step"] == "extract_attributes":
    print(json.dumps({}))
else:
    expected = json.loads(
        (
            root
            / "references/examples"
            / request["case"]
            / f"expected.{request['step']}.json"
        ).read_text(encoding="utf-8")
    )
    print(json.dumps(expected))
"""


NEEDS_REVIEW_AGENT_STUB = """
import json
import sys
from pathlib import Path

request = json.load(sys.stdin)
root = Path(request["root"])
counter = Path(sys.argv[1])
calls = int(counter.read_text(encoding="utf-8")) if counter.exists() else 0
counter.write_text(str(calls + 1), encoding="utf-8")
expected = json.loads(
    (
        root
        / "references/examples"
        / request["case"]
        / f"expected.{request['step']}.json"
    ).read_text(encoding="utf-8")
)
if request["step"] == "extract_attributes":
    expected["status"] = "needs_review"
print(json.dumps(expected))
"""


SHORT_QUOTE_STUB = """
import json
import sys
from pathlib import Path

request = json.load(sys.stdin)
root = Path(request["root"])
expected = json.loads(
    (
        root
        / "references/examples"
        / request["case"]
        / f"expected.{request['step']}.json"
    ).read_text(encoding="utf-8")
)
if request["step"] == "extract_attributes":
    expected["data"]["attributes"]["material"]["evidence"][0]["quote"] = "Cotton"
print(json.dumps(expected))
"""


WRONG_SOURCE_STUB = """
import json
import sys
from pathlib import Path

request = json.load(sys.stdin)
root = Path(request["root"])
expected = json.loads(
    (
        root
        / "references/examples"
        / request["case"]
        / f"expected.{request['step']}.json"
    ).read_text(encoding="utf-8")
)
if request["step"] == "extract_attributes":
    for attribute in expected["data"]["attributes"].values():
        for span in attribute["evidence"]:
            span["source"] = "other.txt"
print(json.dumps(expected))
"""


def set_step_policy(package: Path, step_id: str, policy: str) -> None:
    path = package / "references/pipeline.json"
    pipeline = json.loads(path.read_text(encoding="utf-8"))
    step = next(step for step in pipeline["steps"] if step["id"] == step_id)
    step["output"]["on_invalid"] = policy
    path.write_text(json.dumps(pipeline), encoding="utf-8")


@pytest.mark.parametrize(
    ("policy", "expected_status", "expected_calls"),
    [
        ("stop", "failed", 1),
        ("retry_once", "failed", 2),
        ("retry_once_then_review", "needs_review", 2),
        ("review", "needs_review", 1),
    ],
)
def test_runner_applies_the_on_invalid_policy_matrix(
    tmp_path: Path,
    policy: str,
    expected_status: str,
    expected_calls: int,
) -> None:
    package = build_builtin_package(tmp_path)
    set_step_policy(package, "extract_attributes", policy)
    counter = tmp_path / "policy_counter.txt"
    command = write_stub(
        tmp_path / "always_invalid_stub.py", ALWAYS_INVALID_AGENT_STUB
    ) + f" {counter}"

    result = run_evals(
        package, "--case", "clean-shirt", "--agent-command", command
    )

    report = report_of(result)
    assert result.returncode == 1, json.dumps(report, indent=2)
    case = report["cases"][0]
    assert case["status"] == expected_status
    assert counter.read_text(encoding="utf-8") == str(expected_calls)
    assert case["steps"][-1]["id"] == "extract_attributes"
    assert case["steps"][-1]["status"] == expected_status
    assert report["summary"]["failed"] == (
        1 if expected_status == "failed" else 0
    )
    assert report["summary"]["needs_review"] == (
        1 if expected_status == "needs_review" else 0
    )


def test_runner_stops_at_a_non_final_needs_review_envelope(
    tmp_path: Path,
) -> None:
    package = build_builtin_package(tmp_path)
    counter = tmp_path / "review_counter.txt"
    command = write_stub(
        tmp_path / "needs_review_stub.py", NEEDS_REVIEW_AGENT_STUB
    ) + f" {counter}"

    result = run_evals(
        package, "--case", "clean-shirt", "--agent-command", command
    )

    report = report_of(result)
    assert result.returncode == 1, json.dumps(report, indent=2)
    case = report["cases"][0]
    assert case["status"] == "needs_review"
    assert counter.read_text(encoding="utf-8") == "1"
    assert [step["id"] for step in case["steps"]] == [
        "extract_text",
        "extract_attributes",
    ]
    assert case["steps"][-1]["status"] == "needs_review"


def test_runner_live_comparison_checks_every_expected_constraint(
    tmp_path: Path,
) -> None:
    package = build_builtin_package(tmp_path)
    (package / "scripts/check_package.py").write_text(
        "import json\nprint(json.dumps({'valid': True, 'errors': [], 'warnings': []}))\n",
        encoding="utf-8",
    )
    command = write_stub(tmp_path / "agent_stub.py", AGENT_STUB)
    expected_path = (
        package / "references/examples/clean-shirt/expected.compose_record.json"
    )
    original = expected_path.read_text(encoding="utf-8")
    mutations = {
        "missing_required": lambda data: data["data"].__setitem__(
            "missing_required", ["color"]
        ),
        "compliance.status": lambda data: data["data"]["compliance"].__setitem__(
            "status", "blocked"
        ),
        "compliance.findings": lambda data: data["data"]["compliance"][
            "findings"
        ].pop(),
        "review_required": lambda data: data["data"].__setitem__(
            "review_required", True
        ),
    }

    try:
        for check_name, mutate in mutations.items():
            expected = json.loads(original)
            mutate(expected)
            expected_path.write_text(json.dumps(expected), encoding="utf-8")

            result = run_evals(
                package,
                "--case",
                "clean-shirt",
                "--agent-command",
                command,
            )

            report = report_of(result)
            assert result.returncode == 1, (check_name, json.dumps(report, indent=2))
            checks = report["cases"][0]["final"]["checks"]
            assert any(
                check["name"] == check_name and check["ok"] is False
                for check in checks
            ), (check_name, checks)
    finally:
        expected_path.write_text(original, encoding="utf-8")


def test_runner_live_mode_rejects_evidence_with_the_wrong_source(
    tmp_path: Path,
) -> None:
    package = build_builtin_package(tmp_path)
    command = write_stub(tmp_path / "wrong_source_stub.py", WRONG_SOURCE_STUB)

    result = run_evals(
        package, "--case", "clean-shirt", "--agent-command", command
    )

    report = report_of(result)
    assert result.returncode == 1, json.dumps(report, indent=2)
    checks = report["cases"][0]["final"]["checks"]
    assert any(
        check["name"] == "evidence.sources" and check["ok"] is False
        for check in checks
    )


def test_runner_rejects_a_quote_that_omits_the_attribute_raw_text(
    tmp_path: Path,
) -> None:
    package = build_builtin_package(tmp_path)
    command = write_stub(tmp_path / "short_quote_stub.py", SHORT_QUOTE_STUB)

    result = run_evals(
        package, "--case", "clean-shirt", "--agent-command", command
    )

    report = report_of(result)
    assert result.returncode == 1, json.dumps(report, indent=2)
    checks = report["cases"][0]["final"]["checks"]
    assert any(
        check["name"] == "evidence.raw" and check["ok"] is False
        for check in checks
    )


def test_runner_uses_the_extraction_step_named_by_the_pipeline(
    tmp_path: Path,
) -> None:
    package = build_builtin_package(tmp_path)
    pipeline_path = package / "references/pipeline.json"
    pipeline = json.loads(pipeline_path.read_text(encoding="utf-8"))
    for step in pipeline["steps"]:
        if step["id"] == "extract_text":
            step["id"] = "extract_source"
    pipeline_path.write_text(
        json.dumps(pipeline)
        .replace("${steps.extract_text", "${steps.extract_source"),
        encoding="utf-8",
    )
    skill_path = package / "SKILL.md"
    skill_path.write_text(
        skill_path.read_text(encoding="utf-8") + "\n`extract_source`\n",
        encoding="utf-8",
    )

    result = run_evals(package, "--case", "clean-shirt")

    report = report_of(result)
    assert result.returncode == 0, json.dumps(report, indent=2)
    case = report["cases"][0]
    assert case["steps"][0]["id"] == "extract_source"
    assert any(
        check["name"] == "evidence.quotes" and check["ok"] is True
        for check in case["final"]["checks"]
    )


def test_runner_rejects_a_blank_runtime_command(tmp_path: Path) -> None:
    package = build_builtin_package(tmp_path)

    for flag in ("--agent-command", "--tool-command"):
        result = run_evals(package, "--case", "clean-shirt", flag, "   ")

        report = report_of(result)
        assert result.returncode == 2, (flag, json.dumps(report, indent=2))
        assert "must not be empty" in report["error"]


def test_runner_rejects_a_malformed_runtime_command(tmp_path: Path) -> None:
    package = build_builtin_package(tmp_path)

    result = run_evals(
        package, "--case", "clean-shirt", "--agent-command", "'unterminated"
    )

    report = report_of(result)
    assert result.returncode == 2, json.dumps(report, indent=2)
    assert "malformed" in report["error"]


def test_runner_rejects_an_output_dir_inside_the_package(
    tmp_path: Path,
) -> None:
    package = build_builtin_package(tmp_path)

    result = run_evals(
        package,
        "--case",
        "clean-shirt",
        "--output-dir",
        str(package / "envelopes"),
    )

    report = report_of(result)
    assert result.returncode == 2, json.dumps(report, indent=2)
    assert "outside the package root" in report["error"]


def test_runner_reports_an_unusable_output_dir_as_a_usage_error(
    tmp_path: Path,
) -> None:
    package = build_builtin_package(tmp_path)
    blocker = tmp_path / "not-a-directory"
    blocker.write_text("file", encoding="utf-8")

    result = run_evals(
        package,
        "--case",
        "clean-shirt",
        "--output-dir",
        str(blocker / "nested"),
    )

    report = report_of(result)
    assert result.returncode == 2, json.dumps(report, indent=2)
    assert "unusable" in report["error"]


def test_runner_rejects_a_case_directory_symlink_that_escapes_examples(
    tmp_path: Path,
) -> None:
    package = build_builtin_package(tmp_path)
    (package / "scripts/check_package.py").write_text(
        "import json\nprint(json.dumps({'valid': True, 'errors': [], 'warnings': []}))\n",
        encoding="utf-8",
    )
    outside = tmp_path / "outside-case"
    shutil.copytree(package / "references/examples/clean-shirt", outside)
    link = package / "references/examples/leak"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"symlinks are unavailable: {exc}")

    result = run_evals(package, "--case", "leak")

    report = report_of(result)
    assert result.returncode == 1, json.dumps(report, indent=2)
    case = report["cases"][0]
    assert case["status"] == "failed"
    assert any("escapes references/examples" in error for error in case["errors"])


def test_runner_rejects_an_expected_file_symlink_that_escapes_the_package(
    tmp_path: Path,
) -> None:
    package = build_builtin_package(tmp_path)
    (package / "scripts/check_package.py").write_text(
        "import json\nprint(json.dumps({'valid': True, 'errors': [], 'warnings': []}))\n",
        encoding="utf-8",
    )
    expected_path = (
        package / "references/examples/clean-shirt/expected.compose_record.json"
    )
    outside = tmp_path / "outside-expected.json"
    outside.write_bytes(expected_path.read_bytes())
    expected_path.unlink()
    try:
        expected_path.symlink_to(outside)
    except OSError as exc:
        pytest.skip(f"symlinks are unavailable: {exc}")

    result = run_evals(package, "--case", "clean-shirt")

    report = report_of(result)
    assert result.returncode == 1, json.dumps(report, indent=2)
    case = report["cases"][0]
    assert case["status"] == "failed"
    assert any("escapes the package root" in error for error in case["errors"])


def test_checker_requires_the_runner_product_input(tmp_path: Path) -> None:
    package = build_builtin_package(tmp_path)
    pipeline_path = package / "references/pipeline.json"
    pipeline = json.loads(pipeline_path.read_text(encoding="utf-8"))
    pipeline["inputs"] = {"item": pipeline["inputs"]["product"]}
    pipeline_path.write_text(
        json.dumps(pipeline).replace("${inputs.product", "${inputs.item"),
        encoding="utf-8",
    )

    result = run_checker(package)

    assert result.returncode == 1
    assert "packaged eval runner's 'product' input" in result.stdout


def test_checker_rejects_a_script_the_runner_cannot_execute(
    tmp_path: Path,
) -> None:
    package = build_builtin_package(tmp_path)
    path = package / "references/pipeline.json"
    pipeline = json.loads(path.read_text(encoding="utf-8"))
    step = next(step for step in pipeline["steps"] if step["id"] == "normalize_units")
    step["script"] = "scripts/validate.py"
    path.write_text(json.dumps(pipeline), encoding="utf-8")

    result = run_checker(package)

    assert result.returncode == 1
    assert "no packaged eval runner mapping" in result.stdout


def test_checker_rejects_an_extra_script_input_key(tmp_path: Path) -> None:
    package = build_builtin_package(tmp_path)
    path = package / "references/pipeline.json"
    pipeline = json.loads(path.read_text(encoding="utf-8"))
    step = next(step for step in pipeline["steps"] if step["id"] == "normalize_units")
    step["input"]["extra"] = "unused"
    path.write_text(json.dumps(pipeline), encoding="utf-8")

    result = run_checker(package)

    assert result.returncode == 1
    assert "input keys must be exactly" in result.stdout


def test_runner_rejects_an_extra_script_input_key(tmp_path: Path) -> None:
    package = build_builtin_package(tmp_path)
    (package / "scripts/check_package.py").write_text(
        "import json\nprint(json.dumps({'valid': True, 'errors': [], 'warnings': []}))\n",
        encoding="utf-8",
    )
    path = package / "references/pipeline.json"
    pipeline = json.loads(path.read_text(encoding="utf-8"))
    step = next(step for step in pipeline["steps"] if step["id"] == "normalize_units")
    step["input"]["extra"] = "${inputs.product.product_id}"
    path.write_text(json.dumps(pipeline), encoding="utf-8")

    result = run_evals(package, "--case", "clean-shirt")

    report = report_of(result)
    assert result.returncode == 1, json.dumps(report, indent=2)
    case = report["cases"][0]
    assert case["status"] == "failed"
    assert case["steps"][-1]["id"] == "normalize_units"
    assert case["steps"][-1]["status"] == "failed"
    assert any(
        "input keys do not match the runner" in error for error in case["errors"]
    )


def test_runner_requires_the_product_input(tmp_path: Path) -> None:
    package = build_builtin_package(tmp_path)
    (package / "scripts/check_package.py").write_text(
        "import json\nprint(json.dumps({'valid': True, 'errors': [], 'warnings': []}))\n",
        encoding="utf-8",
    )
    path = package / "references/pipeline.json"
    pipeline = json.loads(path.read_text(encoding="utf-8"))
    pipeline["inputs"]["item"] = pipeline["inputs"].pop("product")
    path.write_text(json.dumps(pipeline), encoding="utf-8")

    result = run_evals(package, "--case", "clean-shirt")

    report = report_of(result)
    assert result.returncode == 1, json.dumps(report, indent=2)
    assert report["cases"] == []
    assert report["summary"]["cases"] == 0
    assert any(
        "'product' input with a schema" in error for error in report["errors"]
    )


def test_checker_rejects_a_tool_capability_the_runner_cannot_execute(
    tmp_path: Path,
) -> None:
    package = build_builtin_package(tmp_path)
    path = package / "references/pipeline.json"
    pipeline = json.loads(path.read_text(encoding="utf-8"))
    pipeline["capabilities"]["document.extract_tables"] = pipeline["capabilities"].pop(
        "document.extract_text"
    )
    pipeline["steps"][0]["capability"] = "document.extract_tables"
    path.write_text(json.dumps(pipeline), encoding="utf-8")

    result = run_checker(package)

    assert result.returncode == 1
    assert "not supported by the packaged eval runner" in result.stdout


def test_checker_rejects_a_tool_step_without_uri(tmp_path: Path) -> None:
    package = build_builtin_package(tmp_path)
    path = package / "references/pipeline.json"
    pipeline = json.loads(path.read_text(encoding="utf-8"))
    pipeline["steps"][0]["input"] = {
        "knowledge": "references/knowledge/amazon-us-eu-apparel"
    }
    path.write_text(json.dumps(pipeline), encoding="utf-8")

    result = run_checker(package)

    assert result.returncode == 1
    assert "must declare 'uri'" in result.stdout


def test_checker_rejects_a_golden_with_the_wrong_skill(tmp_path: Path) -> None:
    package = build_builtin_package(tmp_path)
    path = (
        package / "references/examples/clean-shirt/expected.map_category.json"
    )
    envelope = json.loads(path.read_text(encoding="utf-8"))
    envelope["skill"] = "other-skill"
    path.write_text(json.dumps(envelope), encoding="utf-8")

    result = run_checker(package)

    assert result.returncode == 1
    assert "skill must be" in result.stdout


def test_checker_rejects_a_failed_expected_golden(tmp_path: Path) -> None:
    package = build_builtin_package(tmp_path)
    path = (
        package / "references/examples/clean-shirt/expected.map_category.json"
    )
    envelope = json.loads(path.read_text(encoding="utf-8"))
    envelope["status"] = "failed"
    envelope["data"] = {}
    envelope["error"] = {"code": "boom", "message": "failed"}
    path.write_text(json.dumps(envelope), encoding="utf-8")

    result = run_checker(package)

    assert result.returncode == 1
    assert "must not record a failed step" in result.stdout


def test_checker_rejects_a_non_final_needs_review_golden(
    tmp_path: Path,
) -> None:
    package = build_builtin_package(tmp_path)
    path = (
        package / "references/examples/clean-shirt/expected.map_category.json"
    )
    envelope = json.loads(path.read_text(encoding="utf-8"))
    envelope["status"] = "needs_review"
    path.write_text(json.dumps(envelope), encoding="utf-8")

    result = run_checker(package)

    assert result.returncode == 1
    assert "only the final step may record needs_review" in result.stdout


def test_checker_rejects_a_step_reference_without_output(
    tmp_path: Path,
) -> None:
    package = build_builtin_package(tmp_path)
    path = package / "references/pipeline.json"
    pipeline = json.loads(path.read_text(encoding="utf-8"))
    step = next(
        step for step in pipeline["steps"] if step["id"] == "extract_attributes"
    )
    step["input"]["text"] = "${steps.extract_text.data.text}"
    path.write_text(json.dumps(pipeline), encoding="utf-8")

    result = run_checker(package)

    assert result.returncode == 1
    assert "must use '<step>.output'" in result.stdout
