#!/usr/bin/env python3
"""Static checks for the image cutout harness.

Works in both layouts:

- source recipe: ``skill/SKILL.md``, ``evals/``, and ``mcp_servers/``;
- exported package: ``SKILL.md``, ``references/examples/``, and
  ``mcp_servers/``.

The checker never imports Pillow and never starts the MCP server.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

FRONTMATTER = re.compile(r"^---[ \t]*\n(.*?)\n---[ \t]*(?:\n|\Z)", re.DOTALL)
SERVER_NAME = "image-cutout"
TOOL_NAME = "cutout_white_background"
REQUIRED_INPUTS = {"image_path", "output_path", "width", "height", "dpi"}
REQUIRED_RESULT = {
    "output_path",
    "width",
    "height",
    "dpi",
    "background",
    "has_alpha",
    "mask_source",
    "alpha_threshold",
    "edge_erode",
    "subject_pixels",
    "sha256",
}


class CheckError(ValueError):
    pass


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CheckError(f"{path.name} is unreadable or invalid: {exc}") from exc


def _frontmatter(path: Path) -> dict[str, Any]:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise CheckError(f"SKILL.md is unreadable: {exc}") from exc
    match = FRONTMATTER.match(text)
    if match is None:
        raise CheckError("SKILL.md must start with YAML front matter")
    metadata: dict[str, Any] = {}
    for line in match.group(1).splitlines():
        if not line.strip():
            continue
        if ":" not in line:
            raise CheckError("SKILL.md front matter must contain key: value lines")
        key, value = line.split(":", 1)
        metadata[key.strip()] = value.strip().strip("\"'")
    if set(metadata) != {"name", "description"}:
        raise CheckError("SKILL.md front matter must contain exactly name and description")
    if not metadata["name"] or not metadata["description"]:
        raise CheckError("SKILL.md front matter fields must be non-empty")
    return metadata


def _inside(path: Path, root: Path) -> bool:
    try:
        return path.resolve().is_relative_to(root.resolve())
    except (OSError, ValueError, RuntimeError):
        return False


def _walk_files(root: Path) -> list[Path]:
    if not root.is_dir():
        return []
    found: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        base = Path(dirpath)
        for dirname in dirnames:
            candidate = base / dirname
            if candidate.is_symlink():
                raise CheckError(f"symlink is not allowed: {candidate.relative_to(root)}")
        dirnames.sort()
        for filename in sorted(filenames):
            candidate = base / filename
            if candidate.is_symlink():
                raise CheckError(f"symlink is not allowed: {candidate.relative_to(root)}")
            if candidate.is_file() and "__pycache__" not in candidate.parts:
                found.append(candidate)
    return found


def _layout(root: Path) -> tuple[Path, Path, Path]:
    if (root / "SKILL.md").is_file():
        skill_root = root
        examples = root / "references" / "examples"
    else:
        skill_root = root / "skill"
        examples = root / "evals"
    return skill_root, root / "mcp_servers" / "image_cutout", examples


def _check_recipe(root: Path, skill_root: Path) -> str:
    recipe_path = root / "recipe.json"
    if recipe_path.is_file():
        recipe = _read_json(recipe_path)
        if not isinstance(recipe, dict):
            raise CheckError("recipe.json must be a JSON object")
        name = recipe.get("name")
        if not isinstance(name, str) or not name:
            raise CheckError("recipe.json name must be non-empty")
        local = recipe.get("local_mcp_servers")
        if not isinstance(local, list) or not any(
            isinstance(item, dict) and item.get("name") == SERVER_NAME for item in local
        ):
            raise CheckError("recipe.json must declare the bundled image-cutout server")
        return name
    pipeline = _read_json(skill_root / "references" / "pipeline.json")
    if not isinstance(pipeline, dict) or not isinstance(pipeline.get("name"), str):
        raise CheckError("pipeline.json must declare a name")
    return pipeline["name"]


def _check_pipeline(skill_root: Path) -> dict[str, Any]:
    pipeline = _read_json(skill_root / "references" / "pipeline.json")
    if not isinstance(pipeline, dict):
        raise CheckError("pipeline.json must be a JSON object")
    if pipeline.get("schema_version") != "1.0":
        raise CheckError("pipeline.json schema_version must be 1.0")
    capabilities = pipeline.get("capabilities")
    if not isinstance(capabilities, dict):
        raise CheckError("pipeline.json must declare capabilities")
    capability = capabilities.get("image.cutout_white_background")
    if not isinstance(capability, dict):
        raise CheckError("pipeline.json is missing image.cutout_white_background")
    if capability.get("server") != SERVER_NAME or capability.get("tool") != TOOL_NAME:
        raise CheckError("image.cutout_white_background must bind the bundled server and tool")
    steps = pipeline.get("steps")
    if not isinstance(steps, list) or len(steps) != 1:
        raise CheckError("pipeline.json must contain exactly one tool step")
    step = steps[0]
    if not isinstance(step, dict):
        raise CheckError("pipeline step must be an object")
    if step.get("executor") != "tool" or step.get("capability") != "image.cutout_white_background":
        raise CheckError("the pipeline step must execute the declared tool capability")
    if set(step.get("input", {})) != {
        "image_path",
        "output_path",
        "width",
        "height",
        "dpi",
        "mask_source",
        "alpha_threshold",
        "edge_erode",
    }:
        raise CheckError("the pipeline step input mapping is incomplete")
    output = step.get("output")
    if not isinstance(output, dict) or output.get("on_invalid") not in {"stop", "retry_once"}:
        raise CheckError("the pipeline step must declare a supported on_invalid policy")
    schema_path = output.get("schema")
    if not isinstance(schema_path, str):
        raise CheckError("the pipeline step must declare an output schema")
    output_schema = skill_root / schema_path
    if not _inside(output_schema, skill_root) or not output_schema.is_file():
        raise CheckError("the pipeline output schema does not exist")
    inputs = pipeline.get("inputs")
    if not isinstance(inputs, dict) or "image" not in inputs:
        raise CheckError("pipeline.json must declare the image input")
    input_schema = inputs["image"].get("schema") if isinstance(inputs["image"], dict) else None
    if not isinstance(input_schema, str):
        raise CheckError("pipeline.json must declare the image input schema")
    if not (skill_root / input_schema).is_file():
        raise CheckError("the pipeline input schema does not exist")
    return pipeline


def _check_contracts(skill_root: Path) -> None:
    contracts = skill_root / "references" / "contracts"
    input_schema = _read_json(contracts / "image-input.schema.json")
    result_schema = _read_json(contracts / "cutout-result.schema.json")
    if not isinstance(input_schema, dict) or not isinstance(result_schema, dict):
        raise CheckError("contracts must be JSON objects")
    if input_schema.get("schema_version") != "1.0":
        raise CheckError("image-input schema_version must be 1.0")
    if result_schema.get("schema_version") != "1.0":
        raise CheckError("cutout-result schema_version must be 1.0")
    if not REQUIRED_INPUTS.issubset(set(input_schema.get("required", []))):
        raise CheckError("image-input schema is missing required inputs")
    if not REQUIRED_RESULT.issubset(set(result_schema.get("required", []))):
        raise CheckError("cutout-result schema is missing required results")
    properties = result_schema.get("properties", {})
    if properties.get("background", {}).get("const") != "#FFFFFF":
        raise CheckError("cutout-result must pin the background to #FFFFFF")
    if properties.get("has_alpha", {}).get("const") is not False:
        raise CheckError("cutout-result must pin has_alpha to false")


def _check_server(server_root: Path, root: Path) -> None:
    server_file = server_root / "server.py"
    requirements = server_root / "requirements.txt"
    if not _inside(server_root, root) or not server_root.is_dir():
        raise CheckError("bundled MCP server directory is missing")
    if not server_file.is_file() or not requirements.is_file():
        raise CheckError("bundled MCP server must contain server.py and requirements.txt")
    text = server_file.read_text(encoding="utf-8")
    if "from mcp.server.mcpserver import MCPServer" not in text:
        raise CheckError("bundled MCP server must use the official MCP Python SDK")
    if "from fastapi import APIRouter, FastAPI" not in text or "router = APIRouter(" not in text:
        raise CheckError("bundled MCP server must expose a FastAPI router")
    if f'TOOL_NAME = "{TOOL_NAME}"' not in text:
        raise CheckError("bundled MCP server does not expose the declared tool")
    if "Image.Resampling.NEAREST" not in text:
        raise CheckError("bundled MCP server must use nearest-neighbour resizing")
    if "Image.new(\"RGB\"" not in text:
        raise CheckError("bundled MCP server must write an RGB canvas")
    requirements_text = requirements.read_text(encoding="utf-8").lower()
    if "mcp==" not in requirements_text:
        raise CheckError("requirements.txt must pin the MCP Python SDK")
    if "fastapi==" not in requirements_text:
        raise CheckError("requirements.txt must pin FastAPI")
    if "uvicorn==" not in requirements_text:
        raise CheckError("requirements.txt must pin Uvicorn")
    if "pillow" not in requirements_text:
        raise CheckError("requirements.txt must pin Pillow")
    if "rembg" not in requirements_text:
        raise CheckError("requirements.txt must declare rembg for opaque photos")


def _check_mcp_json(root: Path) -> None:
    path = root / "mcp.json"
    if not path.is_file():
        return
    data = _read_json(path)
    servers = data.get("mcpServers") if isinstance(data, dict) else None
    if not isinstance(servers, dict):
        raise CheckError("mcp.json must contain mcpServers")
    entry = servers.get(SERVER_NAME)
    if not isinstance(entry, dict):
        raise CheckError("mcp.json must launch the bundled image-cutout server")
    if entry.get("type") != "stdio" or not str(entry.get("command", "")).startswith("python"):
        raise CheckError("mcp.json must launch the bundled server over stdio with python")
    args = entry.get("args")
    if not isinstance(args, list) or len(args) != 1 or not isinstance(args[0], str):
        raise CheckError("mcp.json must pass exactly one relative server entrypoint")
    entrypoint = root / args[0]
    if not _inside(entrypoint, root) or not entrypoint.is_file():
        raise CheckError("mcp.json entrypoint does not exist inside the package")
    if entry.get("env") is not None and not isinstance(entry.get("env"), dict):
        raise CheckError("mcp.json env must be an object")


def _check_examples(examples: Path) -> None:
    cases = sorted(path for path in examples.iterdir() if path.is_dir()) if examples.is_dir() else []
    if not cases:
        raise CheckError("the harness must carry at least one eval case")
    for case in cases:
        input_file = case / "input.json"
        expected_file = case / "expected.json"
        if not input_file.is_file() or not expected_file.is_file():
            raise CheckError(f"eval case {case.name} is missing input.json or expected.json")
        payload = _read_json(input_file)
        expected = _read_json(expected_file)
        if not isinstance(payload, dict) or not isinstance(expected, dict):
            raise CheckError(f"eval case {case.name} must use JSON objects")
        if set(payload) != {
            "image_path",
            "output_path",
            "width",
            "height",
            "dpi",
            "mask_source",
            "alpha_threshold",
            "edge_erode",
        }:
            raise CheckError(f"eval case {case.name} has an unexpected input shape")
        image_path = payload.get("image_path")
        if not isinstance(image_path, str) or not (case / image_path).is_file():
            raise CheckError(f"eval case {case.name} source image is missing")
        if expected.get("status") not in {"ok", "error"}:
            raise CheckError(f"eval case {case.name} expected status is invalid")
        if expected["status"] == "ok" and not {
            "width",
            "height",
            "dpi",
            "allowed_colors",
            "min_subject_pixels",
        }.issubset(expected):
            raise CheckError(f"eval case {case.name} expected result is incomplete")
        if expected["status"] == "error" and not expected.get("error_contains"):
            raise CheckError(f"eval case {case.name} error expectation is incomplete")


def check(root: Path) -> str:
    root = root.resolve()
    if not root.is_dir():
        raise CheckError("root is not a directory")
    skill_root, server_root, examples = _layout(root)
    name = _check_recipe(root, skill_root)
    metadata = _frontmatter(skill_root / "SKILL.md")
    if metadata["name"] != name:
        raise CheckError("SKILL.md name must equal the recipe or pipeline name")
    pipeline = _check_pipeline(skill_root)
    if pipeline.get("name") != name:
        raise CheckError("pipeline name must equal the recipe name")
    _check_contracts(skill_root)
    _check_server(server_root, root)
    _check_mcp_json(root)
    _check_examples(examples)
    for directory in (skill_root, server_root, examples):
        _walk_files(directory)
    return name


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    args = parser.parse_args()
    try:
        name = check(args.root)
    except CheckError as exc:
        print(f"check failed: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"check failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps({"status": "ok", "harness": name}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
