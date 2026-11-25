#!/usr/bin/env python3
"""Extract text and Markdown pipe tables from a product source document.

This script is the ``extract_text`` step of the product-attribute-structuring
skill. It accepts text already extracted by an upstream document tool (a JSON
payload with ``markdown`` or ``text``) or a plain ``.txt``/``.md``/``.text``
file, and it emits the ``ocr-text`` contract payload inside a step-result
envelope.

This script ships inside the skill package and must run inside an enterprise
agent without Aura installed, so it uses the Python 3.10+ standard library
only. It imports its sibling ``package_lib`` module from its own directory,
which works when it is launched by absolute path from any working directory.

Usage::

    python scripts/normalize_source.py --input source.json \\
        --source-name supplier.txt --source-kind text --output ocr.json

Exit codes: 0 success, 1 failed step. Exactly one envelope is written to
``--output``.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from package_lib import envelope, read_payload, write_json  # noqa: E402

STEP = "extract_text"
SOURCE_KINDS = ("text", "image", "pdf")
TEXT_SUFFIXES = frozenset({".txt", ".md", ".text"})
SEPARATOR_CELL = re.compile(r"^:?-{3,}:?$")


class ScriptError(Exception):
    """A failure that must be reported as a structured failed envelope."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _is_table_line(line: str) -> bool:
    """Return True when *line* looks like a Markdown table row or separator."""
    stripped = line.strip()
    return "|" in stripped and stripped.count("|") >= 1


def _split_row(line: str) -> list[str]:
    """Split one pipe row into stripped cells, ignoring the outer pipes."""
    stripped = line.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|"):
        stripped = stripped[:-1]
    return [cell.strip() for cell in stripped.split("|")]


def _is_separator(line: str) -> bool:
    """Return True when *line* is a Markdown header separator row."""
    if not _is_table_line(line):
        return False
    cells = _split_row(line)
    return bool(cells) and all(SEPARATOR_CELL.fullmatch(cell) is not None for cell in cells)


def parse_tables(text: str) -> list[dict[str, Any]]:
    """Return every contiguous Markdown pipe table in *text*."""
    lines = text.splitlines()
    tables: list[dict[str, Any]] = []
    index = 0
    while index < len(lines) - 1:
        if _is_table_line(lines[index]) and _is_separator(lines[index + 1]):
            rows = [_split_row(lines[index])]
            index += 2
            while index < len(lines) and _is_table_line(lines[index]):
                rows.append(_split_row(lines[index]))
                index += 1
            tables.append({"page": 1, "rows": rows})
        else:
            index += 1
    return tables


def _read_plain_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ScriptError(
            "unreadable_source", f"Cannot read text source {path}: {exc}"
        ) from exc


def extract_text(path: Path) -> str:
    """Return the source text, from a raw text file or a JSON payload."""
    if path.suffix.lower() in TEXT_SUFFIXES:
        return _read_plain_text(path)
    try:
        payload = read_payload(path)
    except (OSError, ValueError) as exc:
        raise ScriptError("unreadable_input", f"Cannot read input {path}: {exc}") from exc
    if not isinstance(payload, dict):
        raise ScriptError("missing_text_source", f"Input {path} has no markdown or text field")
    for key in ("markdown", "text"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value
    raise ScriptError("missing_text_source", f"Input {path} has no markdown or text field")


def build_output(args: argparse.Namespace) -> dict[str, Any]:
    """Validate arguments and produce the ``ocr-text`` step payload."""
    if args.source_kind not in SOURCE_KINDS:
        raise ScriptError(
            "invalid_source_kind",
            f"source kind must be one of: {', '.join(SOURCE_KINDS)}",
        )
    if not args.source_name.strip():
        raise ScriptError("invalid_source_name", "--source-name must not be empty")
    text = extract_text(Path(args.input))
    return {
        "text": text,
        "tables": parse_tables(text),
        "source": {"name": args.source_name, "kind": args.source_kind, "page_count": 1},
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Extract normalized text and pipe tables from a product source."
    )
    parser.add_argument("--input", required=True, help="Source file or JSON extraction payload")
    parser.add_argument("--source-name", required=True, help="Source file name for evidence")
    parser.add_argument("--source-kind", required=True, help="One of: text, image, pdf")
    parser.add_argument(
        "--step",
        default=STEP,
        help="Pipeline step id for the envelope (default: extract_text)",
    )
    parser.add_argument("--output", required=True, help="Step-result envelope output path")
    args = parser.parse_args(argv)
    step = args.step.strip() or STEP

    try:
        data = build_output(args)
    except ScriptError as exc:
        write_json(
            args.output,
            envelope(
                step,
                {},
                status="failed",
                error={"code": exc.code, "message": exc.message},
            ),
        )
        return 1
    write_json(args.output, envelope(step, data))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
