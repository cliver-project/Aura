#!/usr/bin/env python3
"""Deterministic golden-case runner for the image cutout harness.

Replays each case through the bundled server module, writes the generated PNG
outside the package, and verifies dimensions, DPI, RGB mode, exact white
background, and the absence of blended fringe colours.

The runner does not speak MCP and does not call a model. It imports the bundled
server implementation directly so the image post-processing is what is tested.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True

CASE_INPUT_KEYS = {
    "image_path",
    "output_path",
    "width",
    "height",
    "dpi",
    "mask_source",
    "alpha_threshold",
    "edge_erode",
}


class RunnerError(ValueError):
    pass


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RunnerError(f"{path.name} is unreadable or invalid: {exc}") from exc


def _layout(root: Path) -> tuple[Path, Path]:
    if (root / "SKILL.md").is_file():
        return root / "references" / "examples", root / "mcp_servers" / "image_cutout"
    return root / "evals", root / "mcp_servers" / "image_cutout"


def _load_server(server_root: Path) -> Any:
    server_file = server_root / "server.py"
    if not server_file.is_file():
        raise RunnerError(f"bundled server is missing: {server_file}")
    spec = importlib.util.spec_from_file_location("aura_image_cutout_server", server_file)
    if spec is None or spec.loader is None:
        raise RunnerError("bundled server could not be loaded")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _inside(path: Path, root: Path) -> bool:
    try:
        return path.resolve().is_relative_to(root.resolve())
    except (OSError, ValueError, RuntimeError):
        return False


def _pillow() -> tuple[Any, Any]:
    try:
        from PIL import Image, ImageFilter
    except ImportError as exc:
        raise RunnerError(
            "Pillow is required: python3 -m pip install -r "
            "mcp_servers/image_cutout/requirements.txt"
        ) from exc
    return Image, ImageFilter


def _verify_output(
    output_path: Path,
    result: dict[str, Any],
    expected: dict[str, Any],
    Image: Any,
) -> list[str]:
    failures: list[str] = []
    if not output_path.is_file():
        return ["output file was not written"]
    if result.get("width") != expected["width"]:
        failures.append(f"width {result.get('width')!r} != {expected['width']}")
    if result.get("height") != expected["height"]:
        failures.append(f"height {result.get('height')!r} != {expected['height']}")
    if result.get("dpi") != expected["dpi"]:
        failures.append(f"result dpi {result.get('dpi')!r} != {expected['dpi']}")
    if result.get("background") != "#FFFFFF":
        failures.append("background is not #FFFFFF")
    if result.get("has_alpha") is not False:
        failures.append("has_alpha is not false")
    if result.get("mask_source") not in {"alpha", "rembg"}:
        failures.append("mask_source is not resolved")
    if not isinstance(result.get("subject_pixels"), int) or result["subject_pixels"] < 1:
        failures.append("subject_pixels is not positive")

    try:
        with Image.open(output_path) as image:
            image.load()
            mode = image.mode
            size = image.size
            dpi = image.info.get("dpi")
            colors = image.convert("RGB").getcolors(maxcolors=image.width * image.height)
    except OSError as exc:
        return failures + [f"output is not a readable image: {exc}"]

    if mode != "RGB":
        failures.append(f"output mode is {mode}, expected RGB")
    if size != (expected["width"], expected["height"]):
        failures.append(f"pixel size is {size}")
    if not isinstance(dpi, tuple) or len(dpi) != 2:
        failures.append("output has no DPI metadata")
    elif abs(float(dpi[0]) - expected["dpi"]) > 1.0 or abs(float(dpi[1]) - expected["dpi"]) > 1.0:
        failures.append(f"DPI metadata is {dpi}, expected {expected['dpi']}")
    if colors is None:
        failures.append("output has too many colours to verify")
    else:
        allowed = {tuple(color) for color in expected["allowed_colors"]}
        actual = {tuple(color) for _count, color in colors}
        extras = sorted(actual - allowed)
        if extras:
            failures.append(f"unexpected output colours (possible fringe): {extras[:5]}")
        non_white = sum(count for count, color in colors if tuple(color) != (255, 255, 255))
        if non_white < expected["min_subject_pixels"]:
            failures.append(
                f"only {non_white} subject pixels, expected at least "
                f"{expected['min_subject_pixels']}"
            )
        if non_white != result.get("subject_pixels"):
            failures.append(
                f"subject_pixels {result.get('subject_pixels')} != observed {non_white}"
            )
    return failures


def run_case(
    case: Path,
    output_root: Path,
    module: Any,
    Image: Any,
) -> tuple[str, list[str], dict[str, Any] | None]:
    input_file = case / "input.json"
    expected_file = case / "expected.json"
    if not input_file.is_file() or not expected_file.is_file():
        return "failed", ["case is missing input.json or expected.json"], None
    payload = _read_json(input_file)
    expected = _read_json(expected_file)
    if not isinstance(payload, dict) or not isinstance(expected, dict):
        return "failed", ["case files must contain JSON objects"], None
    if set(payload) != CASE_INPUT_KEYS:
        return "failed", ["case input has an unexpected shape"], None
    image_path = case / payload["image_path"]
    if not _inside(image_path, case) or not image_path.is_file():
        return "failed", ["case source image is missing or escapes the case directory"], None
    output_dir = output_root / case.name
    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = output_dir / "output.png"
    arguments = dict(payload)
    arguments["image_path"] = str(image_path)
    arguments["output_path"] = str(output_path)
    try:
        result = module.cutout_white_background(arguments)
    except module.CutoutError as exc:
        if expected.get("status") == "error" and str(expected.get("error_contains", "")) in str(exc):
            return "passed", [], None
        return "failed", [f"tool error: {exc}"], None
    except Exception as exc:  # pragma: no cover - defensive for native deps
        return "failed", [f"unexpected tool failure: {exc}"], None

    if expected.get("status") == "error":
        return "failed", ["expected an error but the tool succeeded"], result
    if not isinstance(result, dict):
        return "failed", ["tool result is not an object"], None
    failures = _verify_output(output_path, result, expected, Image)
    return ("passed" if not failures else "failed"), failures, result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--case", action="append", default=[])
    parser.add_argument("--output-dir", type=Path)
    args = parser.parse_args()

    try:
        root = args.root.resolve()
        examples, server_root = _layout(root)
        if not examples.is_dir() or not _inside(examples, root):
            raise RunnerError("eval examples directory is missing or escapes the harness")
        if args.output_dir is not None:
            output_root = args.output_dir.resolve()
            if _inside(output_root, root):
                raise RunnerError("--output-dir must be outside the harness package")
        else:
            output_root = Path(tempfile.mkdtemp(prefix="aura-image-cutout-evals-"))
        module = _load_server(server_root)
        Image, _ = _pillow()
        cases = sorted(path for path in examples.iterdir() if path.is_dir())
        selected = set(args.case)
        if selected:
            cases = [case for case in cases if case.name in selected]
            missing = selected - {case.name for case in cases}
            if missing:
                raise RunnerError(f"unknown case(s): {', '.join(sorted(missing))}")
        if not cases:
            raise RunnerError("no eval cases selected")
        report: list[dict[str, Any]] = []
        failed = 0
        for case in cases:
            status, failures, result = run_case(case, output_root, module, Image)
            if status != "passed":
                failed += 1
            report.append(
                {
                    "name": case.name,
                    "status": status,
                    "failures": failures,
                    "result": result,
                }
            )
        print(
            json.dumps(
                {
                    "status": "ok" if failed == 0 else "failed",
                    "cases": report,
                    "passed": len(report) - failed,
                    "failed": failed,
                },
                ensure_ascii=False,
                sort_keys=True,
            )
        )
        return 0 if failed == 0 else 1
    except RunnerError as exc:
        print(json.dumps({"status": "error", "error": str(exc)}))
        return 2
    except Exception as exc:
        print(json.dumps({"status": "error", "error": f"runner failed: {exc}"}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
