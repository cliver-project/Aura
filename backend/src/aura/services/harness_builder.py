"""Filesystem-backed harness builder.

A built harness is an owner-private recipe under ``var/bundles/<name>``. The
recipe remains the single source of truth: the builder only edits its recipe,
skill, contracts, bundled MCP server, and eval cases. A small ``builder.json``
records creation metadata and the last validation, which is why the builder
needs no database migration.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from aura.services.skill_packages import (
    FRONTMATTER,
    NAME_RE,
    SEMVER_RE,
    SKILL_FRONTMATTER_KEYS,
    SOURCE_BUILTIN,
    SOURCE_PRIVATE,
    RecipeError,
    SkillPackagesService,
)

BUILDER_FILE = "builder.json"
BUILDER_SCHEMA_VERSION = "1.0"
CHECKER_TIMEOUT_SECONDS = 120
EVAL_TIMEOUT_SECONDS = 300
MAX_TEXT_BYTES = 2_000_000
SKIPPED_DIRECTORIES = frozenset({"__pycache__", ".git", ".mypy_cache", ".ruff_cache"})
TEXT_SUFFIXES = frozenset({".json", ".md", ".py", ".txt", ".yaml", ".yml"})
STEP_IDS = (
    "basics",
    "input",
    "output",
    "skill",
    "pipeline",
    "server",
    "evals",
)


class HarnessError(ValueError):
    """A harness builder request failed."""

    status_code = 400


class HarnessNotFound(HarnessError):
    status_code = 404


class HarnessReadOnly(HarnessError):
    status_code = 403


class HarnessConflict(HarnessError):
    status_code = 409


class HarnessValidationError(HarnessError):
    status_code = 400


def _utcnow() -> str:
    return datetime.now(UTC).isoformat()


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None


def _read_text(path: Path) -> str:
    try:
        if path.is_symlink() or not path.is_file():
            return ""
        if path.stat().st_size > MAX_TEXT_BYTES:
            return ""
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""


def _json_text(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def _atomic_write(path: Path, text: str) -> None:
    if path.is_symlink():
        raise HarnessValidationError(f"refusing to write through a symlink: {path.name}")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temporary.write_text(text, encoding="utf-8")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _skill_metadata(text: str) -> dict[str, Any] | None:
    match = FRONTMATTER.match(text)
    if match is None:
        return None
    try:
        metadata = yaml.safe_load(match.group(1))
    except yaml.YAMLError:
        return None
    if not isinstance(metadata, dict) or set(metadata) != SKILL_FRONTMATTER_KEYS:
        return None
    return metadata


def _skill_with_description(text: str, name: str, description: str) -> str:
    """Replace the two front matter fields and keep the whole body intact."""
    match = FRONTMATTER.match(text)
    if match is None:
        raise HarnessValidationError("SKILL.md must start with YAML front matter")
    body = text[match.end() :]
    # JSON string literals are valid YAML scalars and always stay on one line,
    # which the packaged checker's key: value parser requires.
    front = (
        f"name: {name}\n"
        f"description: {json.dumps(description, ensure_ascii=False)}\n"
    )
    return f"---\n{front}---\n{body}"


def _tree_fingerprint(root: Path) -> str:
    digest = hashlib.sha256()
    for path, relative in _walk_files(root):
        if relative == BUILDER_FILE:
            continue
        try:
            data = path.read_bytes()
        except OSError:
            continue
        digest.update(relative.encode("utf-8"))
        digest.update(b"\x00")
        digest.update(hashlib.sha256(data).digest())
        digest.update(b"\n")
    return digest.hexdigest()


def _walk_files(root: Path) -> list[tuple[Path, str]]:
    found: list[tuple[Path, str]] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        base = Path(dirpath)
        for dirname in list(dirnames):
            candidate = base / dirname
            if candidate.is_symlink():
                raise HarnessValidationError(
                    f"harness contains a symlink: {candidate.relative_to(root).as_posix()}"
                )
        dirnames[:] = sorted(
            dirname for dirname in dirnames if dirname not in SKIPPED_DIRECTORIES
        )
        for filename in sorted(filenames):
            candidate = base / filename
            if candidate.is_symlink():
                raise HarnessValidationError(
                    f"harness contains a symlink: {candidate.relative_to(root).as_posix()}"
                )
            if candidate.is_file():
                found.append((candidate, candidate.relative_to(root).as_posix()))
    found.sort(key=lambda item: item[1])
    return found


def _safe_path(root: Path, relative: str, label: str, *, must_exist: bool = True) -> Path:
    if not isinstance(relative, str) or not relative.strip():
        raise HarnessValidationError(f"{label} must be a non-empty relative path")
    if relative != relative.strip() or "\x00" in relative or "\\" in relative:
        raise HarnessValidationError(f"{label} must be a clean relative POSIX path")
    candidate = Path(relative)
    if candidate.is_absolute() or ".." in candidate.parts:
        raise HarnessValidationError(f"{label} must stay inside the harness")
    current = root
    for part in candidate.parts:
        current = current / part
        if current.is_symlink():
            raise HarnessValidationError(f"{label} must not contain symlinks")
    try:
        resolved = candidate if candidate.is_absolute() else (root / candidate)
        resolved = resolved.resolve()
        if not resolved.is_relative_to(root.resolve()):
            raise HarnessValidationError(f"{label} must stay inside the harness")
    except (OSError, ValueError, RuntimeError) as exc:
        raise HarnessValidationError(f"{label} could not be resolved: {exc}") from exc
    if must_exist and not resolved.exists():
        raise HarnessValidationError(f"{label} does not exist")
    return resolved


def _copy_tree(source: Path, destination: Path) -> None:
    for path, relative in _walk_files(source):
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(path.read_bytes())


def _int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _eval_cases(raw_cases: Any) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    if not isinstance(raw_cases, list):
        return cases
    for item in raw_cases:
        if not isinstance(item, dict):
            continue
        failures = item.get("failures")
        if not isinstance(failures, list):
            failures = item.get("errors")
        if not isinstance(failures, list):
            failures = []
        status = item.get("status")
        if not isinstance(status, str) or not status:
            status = "passed" if not failures else "failed"
        cases.append(
            {
                "name": str(item.get("name") or item.get("id") or ""),
                "status": status,
                "failures": [str(failure) for failure in failures],
            }
        )
    return cases


def _normalize_eval_report(
    raw: Any,
    stdout: str,
    stderr: str,
    exit_code: int,
    checked_at: str,
) -> dict[str, Any]:
    output = f"{stdout}{stderr}".strip()[-8000:]
    if not isinstance(raw, dict):
        return {
            "status": "error",
            "passed": 0,
            "failed": 0,
            "cases": [],
            "summary": None,
            "error": "the eval runner did not print a JSON report",
            "checked_at": checked_at,
            "exit_code": exit_code,
            "output": output,
        }

    cases = _eval_cases(raw.get("cases"))
    errors = raw.get("errors")
    error_list = [str(error) for error in errors] if isinstance(errors, list) else []
    summary = raw.get("summary") if isinstance(raw.get("summary"), dict) else None

    if summary is not None:
        passed = _int(summary.get("passed"))
        failed = _int(summary.get("failed")) + _int(summary.get("needs_review"))
        error = "; ".join(error_list) or None
        if error_list and not cases:
            status = "error"
        elif failed or error_list:
            status = "failed"
        else:
            status = "passed"
    else:
        passed = _int(raw.get("passed"))
        failed = _int(raw.get("failed"))
        error = raw.get("error") if isinstance(raw.get("error"), str) else None
        runner_status = str(raw.get("status") or "")
        if runner_status == "error" or error:
            status = "error"
        elif runner_status == "failed" or failed:
            status = "failed"
        elif runner_status in {"ok", "passed", "pass"}:
            status = "passed"
        else:
            status = "passed" if failed == 0 else "failed"
        if not passed and not failed and cases:
            passed = sum(1 for case in cases if case["status"] == "passed")
            failed = sum(1 for case in cases if case["status"] != "passed")

    return {
        "status": status,
        "passed": passed,
        "failed": failed,
        "cases": cases,
        "summary": summary,
        "error": error,
        "checked_at": checked_at,
        "exit_code": exit_code,
        "output": output,
    }


def _contract_paths(pipeline: dict[str, Any] | None) -> tuple[str | None, str | None]:
    if not isinstance(pipeline, dict):
        return None, None
    input_relative: str | None = None
    inputs = pipeline.get("inputs")
    if isinstance(inputs, dict):
        for value in inputs.values():
            if isinstance(value, dict) and isinstance(value.get("schema"), str):
                input_relative = value["schema"]
                break
    output_relative: str | None = None
    steps = pipeline.get("steps")
    if isinstance(steps, list):
        for step in steps:
            if not isinstance(step, dict):
                continue
            output = step.get("output")
            if isinstance(output, dict) and isinstance(output.get("schema"), str):
                output_relative = output["schema"]
                break
    return input_relative, output_relative


class HarnessBuilderService:
    """Create, inspect, and edit owner-private harness recipes."""

    def __init__(self, packages: SkillPackagesService | None = None) -> None:
        self.packages = packages or SkillPackagesService()
        self.bundles_dir = self.packages.bundles_dir.resolve()
        self.private_bundles_dir = self.packages.private_bundles_dir.resolve()

    # -- reads ---------------------------------------------------------------

    def list_harnesses(self) -> list[dict[str, Any]]:
        return [
            {**view, "editable": view.get("source") == SOURCE_PRIVATE}
            for view in self.packages.list_recipes()
        ]

    def locate(self, name: str) -> tuple[Path, str]:
        """Return a harness root and its source (``private`` or ``builtin``)."""
        return self._locate(name)

    def detail(self, name: str) -> dict[str, Any]:
        root, source = self._locate(name)
        view = self._view(name, source, root)
        recipe = _read_json(root / "recipe.json")
        if not isinstance(recipe, dict):
            recipe = {}
        skill_dir = self._skill_dir(root, recipe)
        skill_md = _read_text(skill_dir / "SKILL.md")
        pipeline = _read_json(skill_dir / "references" / "pipeline.json")
        input_relative, result_relative = _contract_paths(
            pipeline if isinstance(pipeline, dict) else None
        )
        input_schema = self._read_contract(skill_dir, input_relative)
        result_schema = self._read_contract(skill_dir, result_relative)
        local_servers = self._local_servers(root, recipe)
        evals = self._evals(root, recipe)
        files = [
            {"path": relative, "size": path.stat().st_size}
            for path, relative in _walk_files(root)
            if path.is_file()
        ]
        builder = self._builder_state(root)
        steps = self._steps(
            recipe=recipe,
            skill_md=skill_md,
            input_schema=input_schema,
            result_schema=result_schema,
            pipeline=pipeline if isinstance(pipeline, dict) else None,
            local_servers=local_servers,
            evals=evals,
            builder=builder,
        )
        return {
            **view,
            "editable": source == SOURCE_PRIVATE,
            "builder": builder,
            "skill_md": skill_md,
            "pipeline": pipeline if isinstance(pipeline, dict) else None,
            "input_schema": input_schema,
            "result_schema": result_schema,
            "local_servers": local_servers,
            "evals": evals,
            "files": files,
            "steps": steps,
        }

    # -- writes --------------------------------------------------------------

    def create(
        self,
        *,
        name: str,
        template: str,
        description: str | None = None,
        version: str = "0.1.0",
        target: dict[str, Any] | None = None,
        allow_builtin_shadow: bool = False,
    ) -> dict[str, Any]:
        self._validate_name(name)
        self._validate_version(version)
        if os.path.lexists(self.private_bundles_dir / name):
            raise HarnessConflict(f"harness '{name}' already exists")
        if os.path.lexists(self.bundles_dir / name) and not (
            allow_builtin_shadow and name == template
        ):
            raise HarnessConflict(
                f"harness '{name}' would override a built-in recipe; choose another name"
            )
        try:
            source_recipe = self.packages.resolve_recipe(template)
        except (KeyError, RecipeError) as exc:
            raise HarnessValidationError(
                f"template '{template}' is not a valid harness: {exc}"
            ) from exc
        resolved_target = target if target is not None else source_recipe.target
        self._validate_target(resolved_target)
        resolved_description = (
            description.strip() if description and description.strip() else source_recipe.description
        )
        if not resolved_description.strip():
            raise HarnessValidationError("description must be a non-empty string")

        self.private_bundles_dir.mkdir(parents=True, exist_ok=True)
        staging_root = Path(
            tempfile.mkdtemp(prefix=f".{name}.", dir=self.private_bundles_dir)
        )
        staging = staging_root / "harness"
        try:
            _copy_tree(source_recipe.root, staging)
            self._rewrite_clone(
                staging,
                old_name=source_recipe.name,
                name=name,
                version=version,
                description=resolved_description,
                target=resolved_target,
                template=template,
            )
            checker = self._run_checker(staging)
            if checker is not None and not checker["valid"]:
                raise HarnessValidationError(
                    f"the new harness failed its package check: {checker['error']}"
                )
            final = self.private_bundles_dir / name
            if os.path.lexists(final):
                raise HarnessConflict(f"harness '{name}' already exists")
            staging.rename(final)
        except (OSError, shutil.Error) as exc:
            raise HarnessValidationError(f"harness could not be created: {exc}") from exc
        finally:
            shutil.rmtree(staging_root, ignore_errors=True)
        return self.detail(name)

    def update(self, name: str, changes: dict[str, Any]) -> dict[str, Any]:
        allowed = {
            "version",
            "description",
            "target",
            "skill_md",
            "pipeline",
            "input_schema",
            "result_schema",
            "local_servers",
            "evals",
        }
        unknown = set(changes) - allowed
        if unknown:
            raise HarnessValidationError(
                f"unsupported update field(s): {', '.join(sorted(unknown))}"
            )
        if not changes:
            raise HarnessValidationError("no changes were provided")
        root, source = self._locate(name)
        if source != SOURCE_PRIVATE:
            raise HarnessReadOnly("built-in harnesses are read-only; create a private copy")
        recipe = _read_json(root / "recipe.json")
        if not isinstance(recipe, dict):
            raise HarnessValidationError("recipe.json is missing or invalid")
        skill_dir = self._skill_dir(root, recipe)
        if not skill_dir.is_dir():
            raise HarnessValidationError("the harness skill directory is missing")
        current_pipeline = _read_json(skill_dir / "references" / "pipeline.json")
        final_pipeline = (
            changes["pipeline"]
            if changes.get("pipeline") is not None
            else current_pipeline
            if isinstance(current_pipeline, dict)
            else None
        )
        input_relative, result_relative = _contract_paths(final_pipeline)
        writes: dict[Path, str] = {}
        recipe_changed = False

        if "version" in changes:
            version = changes["version"]
            self._validate_version(version)
            recipe["version"] = version
            metadata = recipe.get("skill_metadata")
            if not isinstance(metadata, dict):
                metadata = {}
                recipe["skill_metadata"] = metadata
            metadata["version"] = version
            recipe_changed = True
        if "description" in changes:
            description = changes["description"]
            if not isinstance(description, str):
                raise HarnessValidationError("description must be a string")
            recipe["description"] = description
            recipe_changed = True
            if changes.get("skill_md") is None:
                skill_md_path = skill_dir / "SKILL.md"
                skill_md = _read_text(skill_md_path)
                if not skill_md:
                    raise HarnessValidationError("SKILL.md is missing")
                writes[skill_md_path] = _skill_with_description(skill_md, name, description)
        if "target" in changes:
            target = changes["target"]
            self._validate_target(target)
            recipe["target"] = target
            recipe_changed = True
        if "skill_md" in changes:
            skill_md = changes["skill_md"]
            if not isinstance(skill_md, str) or not skill_md.strip():
                raise HarnessValidationError("skill_md must be a non-empty string")
            if len(skill_md.encode("utf-8")) > MAX_TEXT_BYTES:
                raise HarnessValidationError("skill_md is too large")
            metadata = _skill_metadata(skill_md)
            if metadata is None:
                raise HarnessValidationError(
                    "SKILL.md must start with front matter containing exactly name and description"
                )
            if metadata["name"] != name:
                raise HarnessValidationError("SKILL.md name must equal the harness name")
            if not str(metadata["description"]).strip():
                raise HarnessValidationError("SKILL.md description must be non-empty")
            writes[skill_dir / "SKILL.md"] = skill_md
        if "pipeline" in changes:
            pipeline = changes["pipeline"]
            if not isinstance(pipeline, dict):
                raise HarnessValidationError("pipeline must be a JSON object")
            if pipeline.get("name") != name:
                raise HarnessValidationError("pipeline name must equal the harness name")
            pipeline_path = skill_dir / "references" / "pipeline.json"
            if not pipeline_path.is_file():
                raise HarnessValidationError("references/pipeline.json is missing")
            writes[pipeline_path] = _json_text(pipeline)
        if (
            "input_schema" in changes or "result_schema" in changes
        ) and (input_relative is None or result_relative is None):
            raise HarnessValidationError(
                "the pipeline must declare an input schema and a step output schema"
            )
        if "input_schema" in changes:
            schema = changes["input_schema"]
            if not isinstance(schema, dict):
                raise HarnessValidationError("input_schema must be a JSON object")
            writes[_safe_path(skill_dir, input_relative, "input schema")] = _json_text(schema)
        if "result_schema" in changes:
            schema = changes["result_schema"]
            if not isinstance(schema, dict):
                raise HarnessValidationError("result_schema must be a JSON object")
            writes[_safe_path(skill_dir, result_relative, "result schema")] = _json_text(schema)
        if "local_servers" in changes:
            writes.update(self._server_writes(root, recipe, changes["local_servers"]))
        if "evals" in changes:
            writes.update(self._eval_writes(root, recipe, changes["evals"]))
        if recipe_changed:
            writes[root / "recipe.json"] = _json_text(recipe)

        for path, text in writes.items():
            _atomic_write(path, text)
        self._touch_builder(root)
        return self.detail(name)

    def validate(self, name: str) -> dict[str, Any]:
        root, source = self._locate(name)
        checks: list[str] = []
        errors: list[str] = []
        try:
            self.packages.resolve_recipe(name)
            checks.append("recipe")
        except (KeyError, RecipeError) as exc:
            errors.append(str(exc))
        checker = self._run_checker(root)
        if checker is not None:
            checks.append("package")
            if not checker["valid"]:
                errors.append(checker["error"])
        checked_at = _utcnow()
        valid = not errors
        result = {
            "valid": valid,
            "error": "\n".join(error for error in errors if error) or None,
            "checks": checks,
            "checked_at": checked_at,
            "output": checker["output"] if checker is not None else "",
        }
        if source == SOURCE_PRIVATE:
            # Preserve the recorded eval run: validation is not an edit, so the
            # last eval record keeps its fingerprint and stays visible.
            payload = _read_json(root / BUILDER_FILE)
            builder = payload if isinstance(payload, dict) else {
                "schema_version": BUILDER_SCHEMA_VERSION,
                "template": "",
                "created_at": checked_at,
                "updated_at": checked_at,
                "last_validation": None,
                "last_eval_run": None,
            }
            builder["last_validation"] = {
                "valid": valid,
                "error": result["error"],
                "checks": checks,
                "checked_at": checked_at,
                "fingerprint": _tree_fingerprint(root),
            }
            builder["updated_at"] = checked_at
            _atomic_write(root / BUILDER_FILE, _json_text(builder))
        return result

    def run_evals(self, name: str) -> dict[str, Any]:
        """Run the harness's packaged eval runner and record the report."""
        root, source = self._locate(name)
        runner = self._eval_runner(root)
        if runner is None:
            raise HarnessValidationError(
                "the harness does not ship an eval runner (skill/scripts/run_evals.py)"
            )
        checked_at = _utcnow()
        try:
            completed = subprocess.run(
                [sys.executable, "-B", str(runner), "--root", str(root)],
                cwd=root,
                capture_output=True,
                text=True,
                timeout=EVAL_TIMEOUT_SECONDS,
                check=False,
            )
        except subprocess.TimeoutExpired:
            result = _normalize_eval_report(
                None,
                "",
                f"eval runner timed out after {EVAL_TIMEOUT_SECONDS} seconds",
                -1,
                checked_at,
            )
            result["error"] = (
                f"eval runner timed out after {EVAL_TIMEOUT_SECONDS} seconds"
            )
        except OSError as exc:
            result = _normalize_eval_report(
                None, "", f"eval runner could not run: {exc}", -1, checked_at
            )
            result["error"] = f"eval runner could not run: {exc}"
        else:
            result = _normalize_eval_report(
                self._parse_eval_report(completed.stdout or ""),
                completed.stdout or "",
                completed.stderr or "",
                completed.returncode,
                checked_at,
            )
        if source == SOURCE_PRIVATE:
            self._record_eval_run(root, result)
        return result

    # -- detail helpers ------------------------------------------------------

    def _locate(self, name: str) -> tuple[Path, str]:
        self._validate_name(name)
        for base, source in (
            (self.private_bundles_dir, SOURCE_PRIVATE),
            (self.bundles_dir, SOURCE_BUILTIN),
        ):
            candidate = base / name
            if not os.path.lexists(candidate / "recipe.json"):
                continue
            if candidate.is_symlink() or (candidate / "recipe.json").is_symlink():
                raise HarnessValidationError("harness directories and recipe.json may not be symlinks")
            return candidate, source
        raise HarnessNotFound(f"harness '{name}' was not found")

    def _view(self, name: str, source: str, root: Path) -> dict[str, Any]:
        for view in self.packages.list_recipes():
            if view.get("name") == name:
                return view
        return {
            "name": name,
            "version": "",
            "description": "",
            "source": source,
            "skill_name": name,
            "target": {},
            "mcp_servers": [],
            "local_mcp_servers": [],
            "knowledge": [],
            "valid": False,
            "error": "recipe.json is invalid",
        }

    def _skill_dir(self, root: Path, recipe: dict[str, Any]) -> Path:
        relative = recipe.get("skill_source")
        if not isinstance(relative, str):
            return root / "skill"
        try:
            return _safe_path(root, relative, "skill source", must_exist=False)
        except HarnessValidationError:
            return root / "skill"

    def _read_contract(self, skill_dir: Path, relative: str | None) -> dict[str, Any] | None:
        if relative is None:
            return None
        try:
            path = _safe_path(skill_dir, relative, "contract")
        except HarnessValidationError:
            return None
        payload = _read_json(path)
        return payload if isinstance(payload, dict) else None

    def _local_servers(self, root: Path, recipe: dict[str, Any]) -> list[dict[str, Any]]:
        raw = recipe.get("local_mcp_servers")
        if not isinstance(raw, list):
            return []
        servers: list[dict[str, Any]] = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            name = item.get("name")
            directory = item.get("directory")
            entrypoint = item.get("entrypoint")
            if not all(isinstance(value, str) and value for value in (name, directory, entrypoint)):
                continue
            try:
                server_dir = _safe_path(root, directory, "local MCP server")
                source_path = _safe_path(server_dir, entrypoint, "local MCP server entrypoint")
            except HarnessValidationError:
                server_dir = None
                source_path = None
            requirements = ""
            readme = ""
            if server_dir is not None:
                requirements = _read_text(server_dir / "requirements.txt")
                readme = _read_text(server_dir / "README.md")
            servers.append(
                {
                    "name": name,
                    "directory": directory,
                    "entrypoint": entrypoint,
                    "source": _read_text(source_path) if source_path is not None else "",
                    "requirements": requirements,
                    "readme": readme,
                }
            )
        return servers

    def _evals(self, root: Path, recipe: dict[str, Any]) -> list[dict[str, Any]]:
        relative = recipe.get("evals")
        if not isinstance(relative, str) or not relative.strip():
            return []
        try:
            evals_dir = _safe_path(root, relative, "evals directory")
        except HarnessValidationError:
            return []
        if not evals_dir.is_dir():
            return []
        cases: list[dict[str, Any]] = []
        for case in sorted(path for path in evals_dir.iterdir() if path.is_dir()):
            if case.is_symlink():
                continue
            input_payload = _read_json(case / "input.json")
            expected_payload = _read_json(case / "expected.json")
            error = None
            if not isinstance(input_payload, dict) or not isinstance(expected_payload, dict):
                error = "input.json or expected.json is missing or invalid"
            cases.append(
                {
                    "name": case.name,
                    "input": input_payload if isinstance(input_payload, dict) else {},
                    "expected": expected_payload if isinstance(expected_payload, dict) else {},
                    "error": error,
                }
            )
        return cases

    def _builder_state(
        self, root: Path, *, with_validation: bool = True
    ) -> dict[str, Any] | None:
        payload = _read_json(root / BUILDER_FILE)
        if not isinstance(payload, dict):
            return None
        state: dict[str, Any] = {
            "schema_version": payload.get("schema_version", BUILDER_SCHEMA_VERSION),
            "template": payload.get("template", ""),
            "created_at": payload.get("created_at", ""),
            "updated_at": payload.get("updated_at", ""),
            "last_validation": None,
            "last_eval_run": None,
        }
        validation = payload.get("last_validation")
        if with_validation and isinstance(validation, dict):
            fingerprint = validation.get("fingerprint")
            state["last_validation"] = {
                "valid": validation.get("valid") is True,
                "error": validation.get("error"),
                "checks": validation.get("checks", []),
                "checked_at": validation.get("checked_at", ""),
                "stale": not isinstance(fingerprint, str)
                or fingerprint != _tree_fingerprint(root),
            }
        eval_run = payload.get("last_eval_run")
        if with_validation and isinstance(eval_run, dict):
            fingerprint = eval_run.get("fingerprint")
            state["last_eval_run"] = {
                "status": str(eval_run.get("status") or "error"),
                "passed": _int(eval_run.get("passed")),
                "failed": _int(eval_run.get("failed")),
                "cases": _eval_cases(eval_run.get("cases")),
                "summary": eval_run.get("summary")
                if isinstance(eval_run.get("summary"), dict)
                else None,
                "error": eval_run.get("error")
                if isinstance(eval_run.get("error"), str)
                else None,
                "checked_at": str(eval_run.get("checked_at") or ""),
                "exit_code": eval_run.get("exit_code")
                if isinstance(eval_run.get("exit_code"), int)
                else None,
                "output": str(eval_run.get("output") or ""),
                "stale": not isinstance(fingerprint, str)
                or fingerprint != _tree_fingerprint(root),
            }
        return state

    def _steps(
        self,
        *,
        recipe: dict[str, Any],
        skill_md: str,
        input_schema: dict[str, Any] | None,
        result_schema: dict[str, Any] | None,
        pipeline: dict[str, Any] | None,
        local_servers: list[dict[str, Any]],
        evals: list[dict[str, Any]],
        builder: dict[str, Any] | None,
    ) -> list[dict[str, Any]]:
        metadata = _skill_metadata(skill_md) if skill_md else None
        validation = builder.get("last_validation") if builder else None
        completed = {
            "basics": bool(
                recipe.get("name")
                and recipe.get("version")
                and str(recipe.get("description", "")).strip()
            ),
            "input": input_schema is not None,
            "output": result_schema is not None,
            "skill": metadata is not None and metadata.get("name") == recipe.get("name"),
            "pipeline": pipeline is not None,
            "server": bool(local_servers)
            and all(str(server.get("source", "")).strip() for server in local_servers),
            "evals": bool(evals) and all(case["error"] is None for case in evals),
            "validated": bool(
                validation
                and validation.get("valid")
                and not validation.get("stale")
            ),
        }
        return [
            {"id": step, "complete": completed[step]}
            for step in (*STEP_IDS, "validated")
        ]

    # -- update helpers ------------------------------------------------------

    def _server_writes(
        self, root: Path, recipe: dict[str, Any], updates: Any
    ) -> dict[Path, str]:
        if not isinstance(updates, list):
            raise HarnessValidationError("local_servers must be a list")
        raw = recipe.get("local_mcp_servers")
        specs = {
            item["name"]: item
            for item in raw
            if isinstance(item, dict) and isinstance(item.get("name"), str)
        } if isinstance(raw, list) else {}
        writes: dict[Path, str] = {}
        seen: set[str] = set()
        for update in updates:
            if not isinstance(update, dict):
                raise HarnessValidationError("local_servers entries must be objects")
            name = update.get("name")
            if not isinstance(name, str) or name in seen:
                raise HarnessValidationError("local MCP server updates need unique names")
            seen.add(name)
            spec = specs.get(name)
            if spec is None:
                raise HarnessValidationError(f"local MCP server '{name}' is not declared")
            directory = spec.get("directory")
            entrypoint = spec.get("entrypoint")
            if not isinstance(directory, str) or not isinstance(entrypoint, str):
                raise HarnessValidationError(f"local MCP server '{name}' has an invalid declaration")
            server_dir = _safe_path(root, directory, "local MCP server")
            if "source" in update:
                source = update["source"]
                if not isinstance(source, str) or not source.strip():
                    raise HarnessValidationError("server source must be a non-empty string")
                if len(source.encode("utf-8")) > MAX_TEXT_BYTES:
                    raise HarnessValidationError("server source is too large")
                writes[_safe_path(server_dir, entrypoint, "server entrypoint")] = source
            if "requirements" in update:
                requirements = update["requirements"]
                if not isinstance(requirements, str) or not requirements.strip():
                    raise HarnessValidationError("server requirements must be non-empty")
                if len(requirements.encode("utf-8")) > MAX_TEXT_BYTES:
                    raise HarnessValidationError("server requirements are too large")
                writes[_safe_path(server_dir, "requirements.txt", "requirements file")] = requirements
        return writes

    def _eval_writes(
        self, root: Path, recipe: dict[str, Any], updates: Any
    ) -> dict[Path, str]:
        if not isinstance(updates, list):
            raise HarnessValidationError("evals must be a list")
        relative = recipe.get("evals")
        if not isinstance(relative, str) or not relative.strip():
            raise HarnessValidationError("the harness does not declare an evals directory")
        evals_dir = _safe_path(root, relative, "evals directory")
        writes: dict[Path, str] = {}
        seen: set[str] = set()
        for update in updates:
            if not isinstance(update, dict):
                raise HarnessValidationError("eval entries must be objects")
            case_name = update.get("name")
            if not isinstance(case_name, str) or not NAME_RE.fullmatch(case_name):
                raise HarnessValidationError("eval case names must match the harness name pattern")
            if case_name in seen:
                raise HarnessValidationError("eval case names must be unique")
            seen.add(case_name)
            case_dir = _safe_path(evals_dir, case_name, "eval case")
            if not case_dir.is_dir():
                raise HarnessValidationError(f"eval case '{case_name}' does not exist")
            input_payload = update.get("input")
            expected_payload = update.get("expected")
            if not isinstance(input_payload, dict) or not isinstance(expected_payload, dict):
                raise HarnessValidationError("eval input and expected values must be objects")
            image_relative = input_payload.get("image_path")
            if not isinstance(image_relative, str):
                raise HarnessValidationError("eval input.image_path must be a string")
            image_path = _safe_path(case_dir, image_relative, "eval source image")
            if not image_path.is_file():
                raise HarnessValidationError("eval input.image_path does not exist")
            writes[case_dir / "input.json"] = _json_text(input_payload)
            writes[case_dir / "expected.json"] = _json_text(expected_payload)
        return writes

    def _rewrite_clone(
        self,
        root: Path,
        *,
        old_name: str,
        name: str,
        version: str,
        description: str,
        target: dict[str, Any],
        template: str,
    ) -> None:
        for path, relative in _walk_files(root):
            if relative == BUILDER_FILE or path.suffix.lower() not in TEXT_SUFFIXES:
                continue
            text = _read_text(path)
            if old_name in text:
                _atomic_write(path, text.replace(old_name, name))
        recipe_path = root / "recipe.json"
        recipe = _read_json(recipe_path)
        if not isinstance(recipe, dict):
            raise HarnessValidationError("the template recipe.json is invalid")
        recipe.update(
            {
                "schema_version": "1.0",
                "name": name,
                "version": version,
                "description": description,
                "skill_source": "skill",
                "target": target,
            }
        )
        metadata = recipe.get("skill_metadata")
        if not isinstance(metadata, dict):
            metadata = {}
            recipe["skill_metadata"] = metadata
        metadata.update(
            {"version": version, "license": metadata.get("license") or "proprietary"}
        )
        metadata.setdefault("source", "owner")
        _atomic_write(recipe_path, _json_text(recipe))

        skill_md_path = root / "skill" / "SKILL.md"
        skill_md = _read_text(skill_md_path)
        if not skill_md:
            raise HarnessValidationError("the template SKILL.md is missing")
        _atomic_write(skill_md_path, _skill_with_description(skill_md, name, description))

        pipeline_path = root / "skill" / "references" / "pipeline.json"
        pipeline = _read_json(pipeline_path)
        if isinstance(pipeline, dict):
            pipeline["name"] = name
            _atomic_write(pipeline_path, _json_text(pipeline))

        builder_path = root / BUILDER_FILE
        if builder_path.exists() or builder_path.is_symlink():
            builder_path.unlink()
        now = _utcnow()
        _atomic_write(
            builder_path,
            _json_text(
                {
                    "schema_version": BUILDER_SCHEMA_VERSION,
                    "template": template,
                    "created_at": now,
                    "updated_at": now,
                    "last_validation": None,
                }
            ),
        )

    def _touch_builder(self, root: Path) -> None:
        now = _utcnow()
        builder = self._builder_state(root, with_validation=False)
        if builder is None:
            builder = {
                "schema_version": BUILDER_SCHEMA_VERSION,
                "template": "",
                "created_at": now,
                "updated_at": now,
                "last_validation": None,
            }
        builder["updated_at"] = now
        builder["last_validation"] = None
        _atomic_write(root / BUILDER_FILE, _json_text(builder))

    # -- validation helpers --------------------------------------------------

    @staticmethod
    def _eval_runner(root: Path) -> Path | None:
        for relative in ("skill/scripts/run_evals.py", "scripts/run_evals.py"):
            try:
                runner = _safe_path(root, relative, "eval runner")
            except HarnessValidationError:
                continue
            if runner.is_file():
                return runner
        return None

    @staticmethod
    def _parse_eval_report(stdout: str) -> Any:
        text = stdout.strip()
        if not text:
            return None
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            pass
        decoder = json.JSONDecoder()
        found: Any = None
        for index, character in enumerate(text):
            if character != "{":
                continue
            try:
                payload, _ = decoder.raw_decode(text[index:])
            except json.JSONDecodeError:
                continue
            if isinstance(payload, dict) and {
                "cases",
                "status",
                "summary",
                "errors",
            } & set(payload):
                found = payload
        return found

    def _record_eval_run(self, root: Path, result: dict[str, Any]) -> None:
        checked_at = str(result.get("checked_at") or _utcnow())
        payload = _read_json(root / BUILDER_FILE)
        if not isinstance(payload, dict):
            payload = {
                "schema_version": BUILDER_SCHEMA_VERSION,
                "template": "",
                "created_at": checked_at,
                "last_validation": None,
            }
        payload["last_eval_run"] = {
            **result,
            "fingerprint": _tree_fingerprint(root),
        }
        payload["updated_at"] = checked_at
        _atomic_write(root / BUILDER_FILE, _json_text(payload))

    def _run_checker(self, root: Path) -> dict[str, Any] | None:
        checker: Path | None = None
        for relative in ("skill/scripts/check_package.py", "scripts/check_package.py"):
            try:
                checker = _safe_path(root, relative, "package checker")
            except HarnessValidationError:
                continue
            if checker.is_file():
                break
            checker = None
        if checker is None:
            return None
        try:
            completed = subprocess.run(
                [sys.executable, "-B", str(checker), "--root", str(root)],
                cwd=root,
                capture_output=True,
                text=True,
                timeout=CHECKER_TIMEOUT_SECONDS,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return {
                "valid": False,
                "error": f"package checker timed out after {CHECKER_TIMEOUT_SECONDS} seconds",
                "output": "",
            }
        except OSError as exc:
            return {"valid": False, "error": f"package checker could not run: {exc}", "output": ""}
        output = f"{completed.stdout or ''}{completed.stderr or ''}".strip()
        if completed.returncode != 0:
            return {
                "valid": False,
                "error": output[-4000:] or f"package checker exited {completed.returncode}",
                "output": output[-8000:],
            }
        return {"valid": True, "error": None, "output": output[-8000:]}

    @staticmethod
    def _validate_name(name: str) -> None:
        if not isinstance(name, str) or not NAME_RE.fullmatch(name):
            raise HarnessValidationError(
                "name must use lowercase letters, digits, and single hyphens"
            )
        if len(name) > 64:
            raise HarnessValidationError("name must be at most 64 characters")

    @staticmethod
    def _validate_version(version: str) -> None:
        if not isinstance(version, str) or not SEMVER_RE.fullmatch(version):
            raise HarnessValidationError("version must be a semver string such as 0.1.0")

    @staticmethod
    def _validate_target(target: Any) -> None:
        if not isinstance(target, dict):
            raise HarnessValidationError("target must be a JSON object")
        platform = target.get("platform")
        if not isinstance(platform, str) or not platform.strip():
            raise HarnessValidationError("target.platform must be a non-empty string")
        marketplaces = target.get("marketplaces")
        if not isinstance(marketplaces, list) or not marketplaces:
            raise HarnessValidationError("target.marketplaces must be a non-empty list")
        if any(
            not isinstance(marketplace, str) or not marketplace.strip()
            for marketplace in marketplaces
        ):
            raise HarnessValidationError(
                "target.marketplaces entries must be non-empty strings"
            )


__all__ = [
    "HarnessBuilderService",
    "HarnessConflict",
    "HarnessError",
    "HarnessNotFound",
    "HarnessReadOnly",
    "HarnessValidationError",
]
