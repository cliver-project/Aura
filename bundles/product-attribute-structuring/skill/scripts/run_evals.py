#!/usr/bin/env python3
"""Golden-case eval runner for the product-attribute-structuring harness.

The runner is exported with the harness and runs without Aura installed. It
uses the Python 3.10+ standard library only.

Default mode (``replay``) is deterministic and offline:

1. Run ``scripts/check_package.py`` over the package.
2. For every case under ``references/examples/`` validate the input and every
   expected step output against the packaged contracts.
3. Run the text extraction helper and every deterministic script step.
4. Replay the agent steps and any recorded non-text extraction from
   ``expected.<step>.json``.
5. Validate every step output, enforce ``on_invalid`` and ``review_gate``,
   compare the final record's status, data, and error exactly with its expected
   output, and check that every evidence quote is an exact substring of the
   extracted text or a table row, contains the attribute's raw text, and cites
   the extraction's source name.

Live mode (``--agent-command`` and/or ``--tool-command``) delegates the
matching agent, validator, and non-text tool steps to an owner-supplied
runtime command; any step without a matching command is replayed from its
golden output. The runner never calls a model or an MCP server itself; each
command receives one JSON request on stdin and must write one step-result
object to stdout. A non-text case without a tool command uses its recorded
``expected.extract_text.json`` when the case has one, and is skipped
otherwise. Live comparison uses the expected final constraints (normalized
attribute values and units, category, missing-required list, compliance
result and findings, review flag, and evidence quotes) instead of byte
equality, because confidence and raw evidence spans vary.

Usage::

    python scripts/run_evals.py --root .
    python scripts/run_evals.py --root . --agent-command "my-runtime --step"

Exit codes: 0 no case failed or needs review (skipped cases are reported in
the summary), 1 a case failed, needs review, or the package failed, 2 usage or
internal error. Exactly one JSON report is written to stdout.
"""

from __future__ import annotations

import argparse
import json
import re
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from package_lib import (  # noqa: E402
    EXTRACTION_SCHEMA,
    SCRIPT_ARGUMENTS,
    is_envelope,
    load_json,
    write_json,
)
from validate import SchemaError, load_schema, validate_instance  # noqa: E402

REPORT_VERSION = "1.0"
STEP_RESULT_SCHEMA = "references/contracts/step-result.schema.json"
WHOLE_REFERENCE = re.compile(r"^\$\{([^}]+)\}$")
EMBEDDED_REFERENCE = re.compile(r"\$\{([^}]+)\}")
STEP_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
TEXT_SUFFIXES = frozenset({".txt", ".md", ".text"})
PDF_SUFFIXES = frozenset({".pdf"})
IMAGE_SUFFIXES = frozenset(
    {".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp", ".gif"}
)
STATIC_TIMEOUT_SECONDS = 120
SCRIPT_TIMEOUT_SECONDS = 60
COMMAND_TIMEOUT_SECONDS = 300
RETRY_POLICIES = frozenset({"retry_once", "retry_once_then_review"})
REVIEW_POLICIES = frozenset({"retry_once_then_review", "review"})


class EvalError(Exception):
    """The runner cannot continue a case."""


class SkipCase(Exception):
    """The case needs a runtime capability the runner does not have."""


class StepFailed(EvalError):
    """A step produced an invalid result or failed."""


class NeedsReview(EvalError):
    """A step routed the case to human review."""


def _failed_envelope_error(value: Any) -> tuple[str, str] | None:
    """Return the structured error of a failed envelope, if it is one."""
    if not isinstance(value, dict) or value.get("status") != "failed":
        return None
    error = value.get("error")
    if not isinstance(error, dict):
        return "unknown", "no message"
    code = error.get("code")
    message = error.get("message")
    return (
        code if isinstance(code, str) and code else "unknown",
        message if isinstance(message, str) and message else "no message",
    )


def _json_path(value: Any, parts: list[str], expression: str) -> Any:
    current = value
    for part in parts:
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, list) and part.isdigit() and int(part) < len(current):
            current = current[int(part)]
        else:
            raise EvalError(f"unknown reference '${{{expression}}}' at '{part}'")
    return current


def _lookup(expression: str, inputs: dict[str, Any], outputs: dict[str, dict[str, Any]]) -> Any:
    parts = expression.split(".")
    if parts[0] == "inputs" and len(parts) >= 2:
        return _json_path(inputs, parts[1:], expression)
    if parts[0] == "steps" and len(parts) >= 3:
        step_id = parts[1]
        if step_id not in outputs:
            raise EvalError(f"reference '${{{expression}}}' names an unexecuted step")
        if parts[2] != "output":
            raise EvalError(f"reference '${{{expression}}}' must use '<step>.output'")
        return _json_path(outputs[step_id], parts[3:], expression)
    raise EvalError(f"unsupported reference '${{{expression}}}'")


def resolve_value(value: Any, inputs: dict[str, Any], outputs: dict[str, dict[str, Any]]) -> Any:
    """Resolve every ``${...}`` reference in a pipeline input value."""
    if isinstance(value, dict):
        return {key: resolve_value(item, inputs, outputs) for key, item in value.items()}
    if isinstance(value, list):
        return [resolve_value(item, inputs, outputs) for item in value]
    if not isinstance(value, str):
        return value
    whole = WHOLE_REFERENCE.fullmatch(value)
    if whole:
        return _lookup(whole.group(1), inputs, outputs)
    if not EMBEDDED_REFERENCE.search(value):
        return value
    def replace(match: re.Match[str]) -> str:
        resolved = _lookup(match.group(1), inputs, outputs)
        if isinstance(resolved, (dict, list)):
            raise EvalError(
                f"reference '${{{match.group(1)}}}' is embedded but resolves to an object"
            )
        if isinstance(resolved, str):
            return resolved
        return json.dumps(resolved, ensure_ascii=False)

    return EMBEDDED_REFERENCE.sub(replace, value)


class EvalRunner:
    def __init__(
        self,
        root: Path,
        *,
        mode: str,
        agent_command: str | None,
        tool_command: str | None,
        approve_review: bool,
        output_dir: Path | None,
    ) -> None:
        self.root = root.resolve()
        self.mode = mode
        self.agent_command = agent_command
        self.tool_command = tool_command
        self.approve_review = approve_review
        self.output_dir = output_dir
        self.pipeline: dict[str, Any] = {}
        self.extraction_step_id: str | None = None
        self.contract_cache: dict[str, Any] = {}

    # -- package and contracts -----------------------------------------

    def _run_static_check(self) -> dict[str, Any]:
        checker = self.root / "scripts/check_package.py"
        if not checker.is_file():
            return {
                "valid": False,
                "errors": ["scripts/check_package.py is missing"],
                "warnings": [],
                "report": None,
            }
        try:
            result = subprocess.run(
                [sys.executable, str(checker), "--root", str(self.root)],
                cwd=self.root,
                capture_output=True,
                text=True,
                timeout=STATIC_TIMEOUT_SECONDS,
                env=self._child_env(),
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return {
                "valid": False,
                "errors": [f"static checker could not run: {exc}"],
                "warnings": [],
                "report": None,
            }
        try:
            report = json.loads(result.stdout)
        except json.JSONDecodeError:
            report = None
        if not isinstance(report, dict):
            # Checker output is untrusted and may echo package content. Keep
            # the failure diagnosable without copying it into the report.
            return {
                "valid": False,
                "errors": [
                    "static checker did not emit a JSON report",
                    f"static checker exited with status {result.returncode}; "
                    "checker output is not repeated",
                ],
                "warnings": [],
                "report": None,
            }
        raw_errors = report.get("errors")
        errors = [str(error) for error in raw_errors] if isinstance(raw_errors, list) else []
        internal_error = report.get("error")
        if isinstance(internal_error, str) and internal_error.strip():
            errors.append(f"static checker internal error: {internal_error}")
        raw_warnings = report.get("warnings")
        warnings = (
            [str(warning) for warning in raw_warnings]
            if isinstance(raw_warnings, list)
            else []
        )
        valid = bool(report.get("valid")) and result.returncode == 0
        if not valid and not errors:
            errors.append(
                "static checker reported the package invalid and exited with "
                f"status {result.returncode}; no error detail was emitted"
            )
        return {
            "valid": valid,
            "errors": errors,
            "warnings": warnings,
            "report": report,
        }

    def _load_pipeline(self) -> dict[str, Any]:
        path = self.root / "references/pipeline.json"
        try:
            pipeline = load_json(path)
        except (OSError, ValueError) as exc:
            raise EvalError(f"references/pipeline.json is unreadable: {exc}") from exc
        if not isinstance(pipeline, dict):
            raise EvalError("references/pipeline.json must contain a JSON object")
        steps = pipeline.get("steps")
        if not isinstance(steps, list) or not steps:
            raise EvalError("references/pipeline.json must declare at least one step")
        for step in steps:
            if not isinstance(step, dict):
                raise EvalError(
                    "references/pipeline.json steps must be JSON objects"
                )
            step_id = step.get("id")
            if not isinstance(step_id, str) or STEP_ID.fullmatch(step_id) is None:
                raise EvalError(
                    f"references/pipeline.json has invalid step id {step_id!r}; "
                    "use letters, digits, '_' or '-'"
                )
        inputs = pipeline.get("inputs")
        product = inputs.get("product") if isinstance(inputs, dict) else None
        if not isinstance(product, dict) or not isinstance(product.get("schema"), str):
            raise EvalError(
                "references/pipeline.json must declare the packaged runner's "
                "'product' input with a schema"
            )
        extraction_ids = [
            step["id"]
            for step in steps
            if step.get("executor") == "tool"
            and isinstance(step.get("output"), dict)
            and step["output"].get("schema") == EXTRACTION_SCHEMA
        ]
        if len(extraction_ids) != 1:
            raise EvalError(
                "references/pipeline.json must declare exactly one tool step "
                f"with output schema '{EXTRACTION_SCHEMA}'"
            )
        self.extraction_step_id = extraction_ids[0]
        return pipeline

    def _contract(self, relative: str) -> Any:
        if relative not in self.contract_cache:
            path = (self.root / relative).resolve()
            if not path.is_relative_to(self.root):
                raise EvalError(f"contract '{relative}' escapes the package root")
            try:
                self.contract_cache[relative] = load_schema(path)
            except (OSError, SchemaError, ValueError) as exc:
                raise EvalError(f"contract '{relative}' is unusable: {exc}") from exc
        return self.contract_cache[relative]

    def _validate(self, value: Any, relative: str) -> list[str]:
        schema = self._contract(relative)
        path = (self.root / relative).resolve()
        try:
            errors = validate_instance(value, schema, path)
        except SchemaError as exc:
            return [f"{relative}: {exc}"]
        return [
            f"{relative}{error.get('path', '$')}: {error.get('message', 'invalid')}"
            for error in errors
        ]

    # -- process helpers ------------------------------------------------

    def _child_env(self) -> dict[str, str]:
        import os

        env = dict(os.environ)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        return env

    def _run_python(self, args: list[str], *, timeout: int) -> subprocess.CompletedProcess[str]:
        try:
            return subprocess.run(
                [sys.executable, *args],
                cwd=self.root,
                capture_output=True,
                text=True,
                timeout=timeout,
                env=self._child_env(),
            )
        except subprocess.TimeoutExpired as exc:
            raise EvalError(f"command timed out after {timeout}s: {args[1] if args else ''}") from exc
        except OSError as exc:
            raise EvalError(f"command could not run: {exc}") from exc

    # -- step execution -------------------------------------------------

    def _execute(
        self,
        case: str,
        step: dict[str, Any],
        resolved_input: dict[str, Any],
        outputs: dict[str, dict[str, Any]],
    ) -> tuple[dict[str, Any], str]:
        executor = step.get("executor")
        if executor == "script":
            return self._run_script(step, resolved_input), "script"
        if executor == "agent":
            if self.agent_command:
                return self._run_command(
                    self.agent_command, case, step, resolved_input
                ), "command"
            return self._replay(case, step), "replay"
        if executor == "tool":
            return self._run_tool(case, step, resolved_input)
        if executor == "validator":
            if self.agent_command:
                return self._run_command(
                    self.agent_command, case, step, resolved_input
                ), "command"
            return self._replay(case, step), "replay"
        raise EvalError(f"step '{step.get('id')}' has unsupported executor '{executor}'")

    def _replay(self, case: str, step: dict[str, Any]) -> dict[str, Any]:
        step_id = str(step.get("id"))
        path = self._package_file(
            self.root / "references/examples" / case / f"expected.{step_id}.json",
            f"case '{case}' expected.{step_id}.json",
        )
        if not path.is_file():
            raise EvalError(f"case '{case}' is missing expected.{step_id}.json")
        try:
            value = load_json(path)
        except (OSError, ValueError) as exc:
            raise EvalError(f"expected.{step_id}.json is unreadable: {exc}") from exc
        if not isinstance(value, dict):
            raise EvalError(f"expected.{step_id}.json must contain a JSON object")
        return value

    def _run_tool(
        self,
        case: str,
        step: dict[str, Any],
        resolved_input: dict[str, Any],
    ) -> tuple[dict[str, Any], str]:
        capability = step.get("capability")
        if capability != "document.extract_text":
            raise EvalError(f"tool step '{step.get('id')}' has no packaged runner")
        if not isinstance(resolved_input, dict):
            raise EvalError(
                f"tool step '{step.get('id')}' input must be an object"
            )
        uri = resolved_input.get("uri")
        if not isinstance(uri, str) or not uri.strip():
            raise EvalError(f"tool step '{step.get('id')}' input has no 'uri'")
        source = (self.root / uri).resolve()
        if not source.is_relative_to(self.root):
            raise EvalError("tool step source escapes the package root")
        if not source.is_file():
            raise EvalError(f"tool step source does not exist: {uri}")
        suffix = source.suffix.lower()
        kind = (
            "text"
            if suffix in TEXT_SUFFIXES
            else "pdf"
            if suffix in PDF_SUFFIXES
            else "image"
            if suffix in IMAGE_SUFFIXES
            else ""
        )
        if kind == "text":
            return self._run_text_extract(step, source), "builtin"
        if kind and self.tool_command:
            return self._run_command(
                self.tool_command, case, step, resolved_input
            ), "command"
        if not kind:
            raise EvalError(f"unsupported source suffix '{suffix}'")
        step_id = str(step.get("id"))
        recorded = self._package_file(
            self.root / "references/examples" / case / f"expected.{step_id}.json",
            f"case '{case}' expected.{step_id}.json",
        )
        if recorded.is_file():
            return self._replay(case, step), "replay"
        raise SkipCase(
            f"{kind} source requires --tool-command or a recorded "
            f"expected.{step_id}.json; the runner has no built-in OCR"
        )

    def _run_text_extract(
        self, step: dict[str, Any], source: Path
    ) -> dict[str, Any]:
        with tempfile.TemporaryDirectory(prefix="harness-eval-") as temp:
            output = Path(temp) / "extract_text.json"
            result = self._run_python(
                [
                    str(self.root / "scripts/normalize_source.py"),
                    "--input",
                    str(source),
                    "--source-name",
                    source.name,
                    "--source-kind",
                    "text",
                    "--step",
                    str(step.get("id")),
                    "--output",
                    str(output),
                ],
                timeout=SCRIPT_TIMEOUT_SECONDS,
            )
            if result.returncode != 0:
                raise self._script_failure(
                    str(step.get("id")), output, result.returncode
                )
            if not output.is_file():
                raise EvalError(
                    f"step '{step.get('id')}' did not write its output"
                )
            return self._read_envelope(output, step)

    def _script_failure(
        self, step_id: str, output: Path, returncode: int
    ) -> StepFailed:
        if output.is_file():
            try:
                value = load_json(output)
            except (OSError, ValueError):
                value = None
            failure = _failed_envelope_error(value)
            if failure is not None:
                code, message = failure
                return StepFailed(
                    f"step '{step_id}' failed: {code}: {message}"
                )
        return StepFailed(
            f"step '{step_id}' exited with status {returncode}; "
            "script stderr is not repeated"
        )

    def _run_script(
        self,
        step: dict[str, Any],
        resolved_input: dict[str, Any],
    ) -> dict[str, Any]:
        step_id = str(step.get("id"))
        script_relative = step.get("script")
        if not isinstance(script_relative, str):
            raise EvalError(f"script step '{step_id}' has no script path")
        script = (self.root / script_relative).resolve()
        if not script.is_relative_to(self.root):
            raise EvalError(f"script step '{step_id}' escapes the package root")
        if not script.is_file():
            raise EvalError(f"script step '{step_id}' does not exist: {script_relative}")
        mapping = SCRIPT_ARGUMENTS.get(script_relative)
        if mapping is None:
            raise EvalError(
                f"script step '{step_id}' has no argument mapping in the runner"
            )
        if not isinstance(resolved_input, dict):
            raise EvalError(f"script step '{step_id}' input must be an object")
        expected_keys = set(mapping)
        declared_keys = set(resolved_input)
        if declared_keys != expected_keys:
            missing = ", ".join(sorted(expected_keys - declared_keys)) or "none"
            unexpected = ", ".join(sorted(declared_keys - expected_keys)) or "none"
            raise EvalError(
                f"script step '{step_id}' input keys do not match the runner "
                f"(missing: {missing}; unexpected: {unexpected})"
            )
        with tempfile.TemporaryDirectory(prefix="harness-eval-") as temp:
            temp_dir = Path(temp)
            args = [str(script)]
            for key, flag in mapping.items():
                args.extend(
                    [flag, self._argument(resolved_input[key], temp_dir, step_id, key)]
                )
            output = temp_dir / f"{step_id}.json"
            args.extend(["--output", str(output)])
            result = self._run_python(args, timeout=SCRIPT_TIMEOUT_SECONDS)
            if result.returncode != 0:
                raise self._script_failure(step_id, output, result.returncode)
            if not output.is_file():
                raise EvalError(
                    f"script step '{step_id}' did not write its output"
                )
            return self._read_envelope(output, step)

    def _argument(self, value: Any, temp_dir: Path, step_id: str, key: str) -> str:
        if isinstance(value, str) and value and "://" not in value:
            candidate = (self.root / value).resolve()
            if candidate.is_relative_to(self.root) and candidate.exists():
                return value
        path = temp_dir / f"{step_id}-{key}.json"
        write_json(path, value)
        return str(path)

    def _read_envelope(self, path: Path, step: dict[str, Any]) -> dict[str, Any]:
        try:
            value = load_json(path)
        except (OSError, ValueError) as exc:
            raise EvalError(
                f"step '{step.get('id')}' output is unreadable: {exc}"
            ) from exc
        if not isinstance(value, dict):
            raise EvalError(f"step '{step.get('id')}' output must be a JSON object")
        return value

    def _run_command(
        self,
        command: str | None,
        case: str,
        step: dict[str, Any],
        resolved_input: dict[str, Any],
    ) -> dict[str, Any]:
        step_id = str(step.get("id"))
        if not command:
            raise SkipCase(f"step '{step_id}' requires a runtime command")
        try:
            argv = shlex.split(command)
        except ValueError as exc:
            raise EvalError(f"runtime command is malformed: {exc}") from exc
        if not argv:
            raise EvalError(
                f"runtime command for step '{step_id}' is empty"
            )
        request = {
            "schema_version": REPORT_VERSION,
            "case": case,
            "root": str(self.root),
            "skill": self.pipeline.get("name"),
            "step": step_id,
            "executor": step.get("executor"),
            "input": resolved_input,
            "output_schema": (step.get("output") or {}).get("schema"),
            "skill_md": "SKILL.md",
        }
        try:
            result = subprocess.run(
                argv,
                cwd=self.root,
                input=json.dumps(request, ensure_ascii=False),
                capture_output=True,
                text=True,
                timeout=COMMAND_TIMEOUT_SECONDS,
                env=self._child_env(),
            )
        except subprocess.TimeoutExpired as exc:
            raise EvalError(
                f"runtime command timed out after {COMMAND_TIMEOUT_SECONDS}s for step '{step_id}'"
            ) from exc
        except OSError as exc:
            raise EvalError(f"runtime command could not run: {exc}") from exc
        if result.returncode != 0:
            # Runtime stderr is untrusted and may echo credentials. Keep the
            # failure diagnosable without copying it into the report.
            raise EvalError(
                f"runtime command failed for step '{step_id}' with exit "
                f"{result.returncode}; runtime stderr is not repeated"
            )
        try:
            value = json.loads(result.stdout)
        except json.JSONDecodeError as exc:
            raise EvalError(
                f"runtime command for step '{step_id}' did not write one JSON object: {exc}"
            ) from exc
        if not isinstance(value, dict):
            raise EvalError(
                f"runtime command for step '{step_id}' must output a JSON object"
            )
        return value

    # -- validation and policy ------------------------------------------

    def _validate_step(
        self, step: dict[str, Any], envelope: dict[str, Any]
    ) -> list[str]:
        step_id = str(step.get("id"))
        errors: list[str] = []
        if not is_envelope(envelope):
            missing = sorted(set(("schema_version", "skill", "step", "status", "data",
                                   "artifacts", "evidence", "warnings", "error"))
                             - set(envelope))
            return [f"step '{step_id}' is missing envelope keys: {', '.join(missing)}"]
        status = envelope.get("status")
        error = envelope.get("error")
        if status == "failed" and not isinstance(error, dict):
            errors.append(
                f"step '{step_id}' status is 'failed' without a structured error"
            )
        elif status != "failed" and error is not None:
            errors.append(
                f"step '{step_id}' error must be null unless status is 'failed'"
            )
        if envelope.get("skill") != self.pipeline.get("name"):
            errors.append(
                f"step '{step_id}' skill is '{envelope.get('skill')}', expected "
                f"'{self.pipeline.get('name')}'"
            )
        if envelope.get("step") != step_id:
            errors.append(
                f"step '{step_id}' envelope names step '{envelope.get('step')}'"
            )
        if (self.root / STEP_RESULT_SCHEMA).is_file():
            errors.extend(self._validate(envelope, STEP_RESULT_SCHEMA))
        output = step.get("output")
        if not isinstance(output, dict) or not isinstance(output.get("schema"), str):
            errors.append(f"step '{step_id}' declares no output schema")
        else:
            errors.extend(self._validate(envelope.get("data"), output["schema"]))
        return errors

    def _execute_with_policy(
        self,
        case: str,
        step: dict[str, Any],
        resolved_input: dict[str, Any],
        outputs: dict[str, dict[str, Any]],
        *,
        allow_review: bool = False,
    ) -> tuple[dict[str, Any], str, int]:
        step_id = str(step.get("id"))
        policy = str((step.get("output") or {}).get("on_invalid", "stop"))
        attempts = 0
        while True:
            attempts += 1
            envelope, source = self._execute(case, step, resolved_input, outputs)
            failure = _failed_envelope_error(envelope)
            if failure is not None:
                code, message = failure
                raise StepFailed(
                    f"step '{step_id}' failed: {code}: {message}"
                )
            errors = self._validate_step(step, envelope)
            if not errors:
                break
            status = envelope.get("status") if isinstance(envelope, dict) else None
            if status == "needs_review":
                raise NeedsReview(
                    f"step '{step_id}' returned needs_review with invalid output: "
                    + "; ".join(errors)
                )
            if (
                source == "command"
                and attempts == 1
                and policy in RETRY_POLICIES
            ):
                continue
            if policy in REVIEW_POLICIES:
                raise NeedsReview(
                    f"step '{step_id}' output is invalid and policy is '{policy}': "
                    + "; ".join(errors)
                )
            raise StepFailed(
                f"step '{step_id}' output is invalid and policy is '{policy}': "
                + "; ".join(errors)
            )
        status = envelope.get("status")
        if status == "needs_review" and not allow_review:
            raise NeedsReview(f"step '{step_id}' returned needs_review")
        if step.get("review_gate") is True and not self.approve_review:
            raise NeedsReview(
                f"step '{step_id}' has review_gate and no approval was supplied"
            )
        return envelope, source, attempts

    # -- cases and comparison -------------------------------------------

    def _package_file(self, path: Path, description: str) -> Path:
        resolved = path.resolve()
        if not resolved.is_relative_to(self.root):
            raise EvalError(f"{description} escapes the package root")
        return resolved

    def _case_input(self, case_dir: Path) -> dict[str, Any]:
        path = self._package_file(
            case_dir / "input.json", f"case '{case_dir.name}' input.json"
        )
        try:
            value = load_json(path)
        except (OSError, ValueError) as exc:
            raise EvalError(f"input.json is unreadable: {exc}") from exc
        if not isinstance(value, dict):
            raise EvalError("input.json must contain a JSON object")
        inputs = self.pipeline.get("inputs")
        product = inputs.get("product") if isinstance(inputs, dict) else None
        schema = product.get("schema") if isinstance(product, dict) else None
        if not isinstance(schema, str):
            raise EvalError("pipeline input 'product' declares no schema")
        errors = self._validate(value, schema)
        if errors:
            raise EvalError("input.json is invalid: " + "; ".join(errors))
        return value

    def _compare_final(
        self,
        case: str,
        outputs: dict[str, dict[str, Any]],
        case_input: dict[str, Any],
    ) -> dict[str, Any]:
        steps = self.pipeline["steps"]
        last_id = str(steps[-1].get("id"))
        actual = outputs.get(last_id)
        if actual is None:
            raise EvalError(f"case '{case}' did not produce final step '{last_id}'")
        path = self._package_file(
            self.root / "references/examples" / case / f"expected.{last_id}.json",
            f"case '{case}' expected.{last_id}.json",
        )
        if not path.is_file():
            raise EvalError(f"case '{case}' is missing expected.{last_id}.json")
        try:
            expected = load_json(path)
        except (OSError, ValueError) as exc:
            raise EvalError(f"expected.{last_id}.json is unreadable: {exc}") from exc
        if not isinstance(expected, dict):
            raise EvalError(f"expected.{last_id}.json must contain a JSON object")
        actual_data = actual.get("data") if isinstance(actual.get("data"), dict) else {}
        checks = [
            self._check(
                "input.product_id",
                actual_data.get("product_id") == case_input.get("product_id"),
                f"{actual_data.get('product_id')!r} != "
                f"{case_input.get('product_id')!r}",
            )
        ]
        checks.extend(self._evidence_checks(actual_data, outputs))
        if self.mode == "replay":
            checks.extend(
                [
                    self._check(
                        "status", actual.get("status") == expected.get("status"),
                        f"{actual.get('status')} != {expected.get('status')}",
                    ),
                    self._check(
                        "data", actual.get("data") == expected.get("data"),
                        "final record data differs from expected",
                    ),
                    self._check(
                        "error", actual.get("error") == expected.get("error"),
                        "final record error differs from expected",
                    ),
                ]
            )
        else:
            checks.extend(self._constraint_checks(actual, expected))
        failed = [check for check in checks if not check["ok"]]
        if failed:
            return {
                "status": "failed",
                "checks": checks,
                "errors": [
                    "final record mismatch: "
                    + "; ".join(
                        f"{check['name']}: {check['detail']}" for check in failed
                    )
                ],
            }
        return {"status": "passed", "checks": checks}

    def _check(self, name: str, ok: bool, detail: str = "ok") -> dict[str, Any]:
        return {"name": name, "ok": bool(ok), "detail": "ok" if ok else detail}

    def _evidence_checks(
        self,
        actual_data: dict[str, Any],
        outputs: dict[str, dict[str, Any]],
    ) -> list[dict[str, Any]]:
        extraction = (
            outputs.get(self.extraction_step_id)
            if self.extraction_step_id is not None
            else None
        )
        extract_data = (
            extraction.get("data")
            if isinstance(extraction, dict) and isinstance(extraction.get("data"), dict)
            else {}
        )
        text = extract_data.get("text")
        corpus_parts = [text] if isinstance(text, str) else []
        tables = extract_data.get("tables")
        if isinstance(tables, list):
            for table in tables:
                rows = table.get("rows") if isinstance(table, dict) else None
                if not isinstance(rows, list):
                    continue
                for row in rows:
                    if not isinstance(row, list):
                        continue
                    cells = [cell for cell in row if isinstance(cell, str)]
                    corpus_parts.extend(cells)
                    if cells:
                        corpus_parts.append(" ".join(cells))
        source = extract_data.get("source")
        source_name = source.get("name") if isinstance(source, dict) else None
        quotes_ok = isinstance(text, str)
        sources_ok = isinstance(source_name, str) and bool(source_name)
        raw_ok = True

        def check_span(span: Any, raw: str | None = None) -> None:
            nonlocal quotes_ok, sources_ok, raw_ok
            if not isinstance(span, dict):
                return
            quote = span.get("quote")
            if not isinstance(quote, str) or not any(
                quote in part for part in corpus_parts
            ):
                quotes_ok = False
            if (
                isinstance(raw, str)
                and raw.strip()
                and (not isinstance(quote, str) or raw not in quote)
            ):
                raw_ok = False
            if span.get("source") != source_name:
                sources_ok = False

        attributes = actual_data.get("attributes")
        if isinstance(attributes, dict):
            for attribute in attributes.values():
                if not isinstance(attribute, dict):
                    continue
                raw = attribute.get("raw")
                spans = attribute.get("evidence")
                if isinstance(spans, list):
                    for span in spans:
                        check_span(span, raw if isinstance(raw, str) else None)
        envelope_spans = [
            span
            for envelope in outputs.values()
            if isinstance(envelope, dict)
            for span in (envelope.get("evidence") or [])
            if isinstance(span, dict)
        ]
        for span in envelope_spans:
            check_span(span)
        checks = [
            self._check(
                "evidence.quotes",
                quotes_ok,
                "every evidence quote must be an exact substring of the "
                "extracted text or a table row",
            ),
            self._check(
                "evidence.raw",
                raw_ok,
                "every attribute evidence quote must contain the attribute's "
                "raw text",
            ),
            self._check(
                "evidence.sources",
                sources_ok,
                f"every evidence source must be '{source_name}'",
            ),
        ]
        if envelope_spans:
            checks.append(
                self._check(
                    "envelope.evidence.quotes",
                    all(
                        isinstance(span.get("quote"), str)
                        and any(span["quote"] in part for part in corpus_parts)
                        for span in envelope_spans
                    ),
                    "every envelope evidence quote must be an exact substring "
                    "of the extracted text or a table row",
                )
            )
            checks.append(
                self._check(
                    "envelope.evidence.sources",
                    all(span.get("source") == source_name for span in envelope_spans),
                    f"every envelope evidence source must be '{source_name}'",
                )
            )
        return checks

    def _attribute_values(self, data: dict[str, Any]) -> dict[str, Any]:
        attributes = data.get("attributes")
        if not isinstance(attributes, dict):
            return {}
        return {
            name: entry.get("value")
            for name, entry in attributes.items()
            if isinstance(entry, dict)
        }

    def _attribute_units(self, data: dict[str, Any]) -> dict[str, Any]:
        attributes = data.get("attributes")
        if not isinstance(attributes, dict):
            return {}
        return {
            name: entry.get("unit")
            for name, entry in attributes.items()
            if isinstance(entry, dict)
        }

    def _constraint_checks(
        self, actual: dict[str, Any], expected: dict[str, Any]
    ) -> list[dict[str, Any]]:
        actual_data = actual.get("data") if isinstance(actual.get("data"), dict) else {}
        expected_data = (
            expected.get("data") if isinstance(expected.get("data"), dict) else {}
        )
        checks: list[dict[str, Any]] = []
        checks.append(
            self._check(
                "status",
                actual.get("status") == expected.get("status"),
                f"{actual.get('status')} != {expected.get('status')}",
            )
        )
        checks.append(
            self._check(
                "product_id",
                actual_data.get("product_id") == expected_data.get("product_id"),
                f"{actual_data.get('product_id')} != {expected_data.get('product_id')}",
            )
        )
        actual_values = self._attribute_values(actual_data)
        expected_values = self._attribute_values(expected_data)
        checks.append(
            self._check(
                "attributes.values",
                actual_values == expected_values,
                f"{actual_values!r} != {expected_values!r}",
            )
        )
        actual_units = self._attribute_units(actual_data)
        expected_units = self._attribute_units(expected_data)
        checks.append(
            self._check(
                "attributes.units",
                actual_units == expected_units,
                f"{actual_units!r} != {expected_units!r}",
            )
        )
        actual_category = actual_data.get("category") or {}
        expected_category = expected_data.get("category") or {}
        for key in ("product_type", "path"):
            checks.append(
                self._check(
                    f"category.{key}",
                    actual_category.get(key) == expected_category.get(key),
                    f"{actual_category.get(key)!r} != {expected_category.get(key)!r}",
                )
            )
        checks.append(
            self._check(
                "missing_required",
                actual_data.get("missing_required") == expected_data.get("missing_required"),
                f"{actual_data.get('missing_required')!r} != "
                f"{expected_data.get('missing_required')!r}",
            )
        )
        actual_compliance = actual_data.get("compliance") or {}
        expected_compliance = expected_data.get("compliance") or {}
        checks.append(
            self._check(
                "compliance.status",
                actual_compliance.get("status") == expected_compliance.get("status"),
                f"{actual_compliance.get('status')!r} != "
                f"{expected_compliance.get('status')!r}",
            )
        )
        actual_findings = sorted(
            (finding.get("rule_id"), finding.get("result"))
            for finding in actual_compliance.get("findings", [])
            if isinstance(finding, dict)
        )
        expected_findings = sorted(
            (finding.get("rule_id"), finding.get("result"))
            for finding in expected_compliance.get("findings", [])
            if isinstance(finding, dict)
        )
        checks.append(
            self._check(
                "compliance.findings",
                actual_findings == expected_findings,
                f"{actual_findings!r} != {expected_findings!r}",
            )
        )
        checks.append(
            self._check(
                "review_required",
                actual_data.get("review_required") == expected_data.get("review_required"),
                f"{actual_data.get('review_required')!r} != "
                f"{expected_data.get('review_required')!r}",
            )
        )
        return checks

    def _run_case(self, case_dir: Path) -> dict[str, Any]:
        name = case_dir.name
        result: dict[str, Any] = {
            "name": name,
            "status": "failed",
            "steps": [],
            "final": None,
            "errors": [],
        }
        outputs: dict[str, dict[str, Any]] = {}
        try:
            examples = (self.root / "references/examples").resolve()
            resolved_case = case_dir.resolve()
            if not resolved_case.is_relative_to(examples):
                raise EvalError(
                    f"case '{name}' escapes references/examples"
                )
            case_dir = resolved_case
            case_input = self._case_input(case_dir)
            inputs = {"product": case_input}
            steps = self.pipeline["steps"]
            for index, step in enumerate(steps):
                step_id = str(step.get("id"))
                entry: dict[str, Any] = {
                    "id": step_id,
                    "executor": step.get("executor"),
                }
                result["steps"].append(entry)
                try:
                    resolved = resolve_value(
                        step.get("input") or {}, inputs, outputs
                    )
                    envelope, source, attempts = self._execute_with_policy(
                        name,
                        step,
                        resolved,
                        outputs,
                        allow_review=index == len(steps) - 1,
                    )
                except NeedsReview:
                    entry["status"] = "needs_review"
                    raise
                except SkipCase:
                    entry["status"] = "skipped"
                    raise
                except (EvalError, OSError, ValueError):
                    entry["status"] = "failed"
                    raise
                entry.update(
                    {
                        "source": source,
                        "status": envelope.get("status"),
                        "attempts": attempts,
                    }
                )
                outputs[step_id] = envelope
                if self.output_dir is not None:
                    destination = self.output_dir / name / f"{step_id}.json"
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    write_json(destination, envelope)
            final = self._compare_final(name, outputs, case_input)
            result["final"] = final
            if final["status"] == "failed":
                result["errors"].extend(final.get("errors") or [])
            else:
                result["status"] = "passed"
        except SkipCase as exc:
            result["status"] = "skipped"
            result["errors"].append(str(exc))
        except NeedsReview as exc:
            result["status"] = "needs_review"
            result["errors"].append(str(exc))
        except (EvalError, OSError, ValueError) as exc:
            result["status"] = "failed"
            result["errors"].append(str(exc))
        return result

    def run(self, selected: list[str] | None = None) -> dict[str, Any]:
        report: dict[str, Any] = {
            "schema_version": REPORT_VERSION,
            "harness": self.root.name,
            "root": str(self.root),
            "mode": self.mode,
            "static": None,
            "cases": [],
            "summary": {
                "cases": 0,
                "passed": 0,
                "failed": 0,
                "needs_review": 0,
                "skipped": 0,
            },
            "errors": [],
        }
        static = self._run_static_check()
        report["static"] = static
        if not static["valid"]:
            report["errors"].append("package static check failed")
            return report
        try:
            self.pipeline = self._load_pipeline()
        except EvalError as exc:
            report["errors"].append(str(exc))
            return report
        examples = self.root / "references/examples"
        if not examples.is_dir():
            report["errors"].append("references/examples is missing")
            return report
        case_dirs = sorted(path for path in examples.iterdir() if path.is_dir())
        if selected:
            wanted = set(selected)
            case_dirs = [path for path in case_dirs if path.name in wanted]
            missing = sorted(wanted - {path.name for path in case_dirs})
            if missing:
                report["errors"].append(
                    "unknown case(s): " + ", ".join(missing)
                )
        if not case_dirs and not report["errors"]:
            report["errors"].append("no golden cases found")
        for case_dir in case_dirs:
            report["cases"].append(self._run_case(case_dir))
        summary = report["summary"]
        summary["cases"] = len(report["cases"])
        summary["passed"] = sum(
            1 for case in report["cases"] if case["status"] == "passed"
        )
        summary["failed"] = sum(
            1 for case in report["cases"] if case["status"] == "failed"
        )
        summary["needs_review"] = sum(
            1 for case in report["cases"] if case["status"] == "needs_review"
        )
        summary["skipped"] = sum(
            1 for case in report["cases"] if case["status"] == "skipped"
        )
        return report


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Run the harness golden cases. Replay mode is offline and "
            "deterministic; live mode delegates agent steps to a runtime command."
        )
    )
    parser.add_argument("--root", default=".", help="Package root (default: .)")
    parser.add_argument(
        "--case",
        action="append",
        default=None,
        help="Run only this case (repeatable)",
    )
    parser.add_argument(
        "--agent-command",
        default=None,
        help="Runtime command for agent steps; receives JSON on stdin",
    )
    parser.add_argument(
        "--tool-command",
        default=None,
        help="Runtime command for non-text tool steps; receives JSON on stdin",
    )
    parser.add_argument(
        "--approve-review",
        action="store_true",
        help="Continue past review_gate steps",
    )
    parser.add_argument(
        "--output-dir",
        default=None,
        help="Write every produced step envelope under this directory",
    )
    return parser.parse_args(argv)


def _command_problem(flag: str, command: str | None) -> str | None:
    if command is None:
        return None
    try:
        argv = shlex.split(command)
    except ValueError as exc:
        return f"{flag} is malformed: {exc}"
    if not argv:
        return f"{flag} must not be empty"
    return None


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    root = Path(args.root)
    if not root.is_dir():
        print(json.dumps({"error": f"package root does not exist: {root}"}, indent=2))
        return 2
    for flag, command in (
        ("--agent-command", args.agent_command),
        ("--tool-command", args.tool_command),
    ):
        problem = _command_problem(flag, command)
        if problem is not None:
            print(json.dumps({"error": problem}, indent=2))
            return 2
    output_dir = Path(args.output_dir) if args.output_dir else None
    if output_dir is not None:
        if output_dir.resolve().is_relative_to(root.resolve()):
            print(
                json.dumps(
                    {"error": "--output-dir must be outside the package root"},
                    indent=2,
                )
            )
            return 2
        try:
            output_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            print(
                json.dumps(
                    {"error": f"--output-dir is unusable: {exc}"},
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 2
        if not output_dir.is_dir():
            print(
                json.dumps(
                    {"error": "--output-dir is unusable: not a directory"},
                    indent=2,
                )
            )
            return 2
    mode = "live" if (args.agent_command or args.tool_command) else "replay"
    runner = EvalRunner(
        root,
        mode=mode,
        agent_command=args.agent_command,
        tool_command=args.tool_command,
        approve_review=args.approve_review,
        output_dir=output_dir,
    )
    try:
        report = runner.run(selected=args.case)
    except Exception as exc:
        print(
            json.dumps(
                {"error": f"internal error: {type(exc).__name__}: {exc}"},
                ensure_ascii=False,
                indent=2,
            )
        )
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report["errors"]:
        return 1
    summary = report["summary"]
    return 1 if (summary["failed"] or summary["needs_review"]) else 0


if __name__ == "__main__":
    raise SystemExit(main())
