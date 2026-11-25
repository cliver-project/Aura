#!/usr/bin/env python3
"""Self-contained MCP server for hard-edge subject cutout on pure white.

The server is built on the official MCP Python SDK (``mcp`` 2.x) and exposes
one tool, ``cutout_white_background``, two contract resources, and one prompt
over streamable HTTP or stdio. It uses the alpha channel when the input already
has one, or rembg for opaque photographs, then turns the matte into a binary
mask, erodes it by one pixel to remove fringe, and composites the subject onto
RGB(255, 255, 255).

The output is deliberately not anti-aliased: every output pixel is either an
exact source subject pixel or exact white. There is no alpha channel, so a
consumer cannot reintroduce a soft edge by compositing it again.

Run as a standalone HTTP service from the harness package root:

    python3 -m uvicorn server:app --app-dir mcp_servers/image_cutout \
        --host 127.0.0.1 --port 8200

The streamable HTTP endpoint is ``/mcp/``. Embed the module in another FastAPI
app with ``app.include_router(router)``; authentication, authorization, and
network exposure belong to that host, not to this module. The stdio entrypoint
(``python3 server.py``) remains available for local MCP clients that launch a
process. It never logs to stdout outside the protocol.
"""

from __future__ import annotations

import hashlib
import io
import json
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, FastAPI
from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult, TextContent
from pydantic import Field
from starlette.routing import Mount

SERVER_NAME = "image-cutout"
SERVER_VERSION = "0.1.0"
TOOL_NAME = "cutout_white_background"
WHITE = (255, 255, 255)
DEFAULT_DPI = 300
DEFAULT_ALPHA_THRESHOLD = 128
DEFAULT_EDGE_ERODE = 1
MIN_DIMENSION = 1
MAX_DIMENSION = 8192
MIN_DPI = 72
MAX_DPI = 1200
MIN_ALPHA_THRESHOLD = 1
MAX_ALPHA_THRESHOLD = 255
MAX_EDGE_ERODE = 2
TOOL_DESCRIPTION = (
    "Cut the foreground subject out of an image and render it on a pure "
    "RGB(255,255,255) background at an exact pixel size and DPI. The "
    "output has no alpha channel and no anti-aliased fringe."
)
_REMBG_SESSION: Any = None

# These mirror skill/references/contracts/*.schema.json. A test compares both
# copies; keep the resource text and the packaged contract files in lockstep.
INPUT_CONTRACT: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": "image-input.schema.json",
    "schema_version": "1.0",
    "title": "Image cutout input",
    "type": "object",
    "additionalProperties": False,
    "required": ["image_path", "output_path", "width", "height", "dpi"],
    "properties": {
        "image_path": {
            "type": "string",
            "minLength": 1,
            "description": "Path to the source image (PNG, JPEG, or WebP).",
        },
        "output_path": {
            "type": "string",
            "minLength": 1,
            "description": "Destination path for the finished PNG.",
        },
        "width": {
            "type": "integer",
            "minimum": 1,
            "maximum": 8192,
            "description": "Output width in pixels.",
        },
        "height": {
            "type": "integer",
            "minimum": 1,
            "maximum": 8192,
            "description": "Output height in pixels.",
        },
        "dpi": {
            "type": "integer",
            "minimum": 72,
            "maximum": 1200,
            "description": "PNG resolution metadata in dots per inch.",
        },
        "mask_source": {
            "type": "string",
            "enum": ["auto", "alpha", "rembg"],
            "default": "auto",
            "description": "Use the image alpha channel or run rembg for opaque photos.",
        },
        "alpha_threshold": {
            "type": "integer",
            "minimum": 1,
            "maximum": 255,
            "default": 128,
            "description": "Alpha values at or above this become fully opaque.",
        },
        "edge_erode": {
            "type": "integer",
            "minimum": 0,
            "maximum": 2,
            "default": 1,
            "description": "Pixels to remove from the binary subject mask.",
        },
    },
}

RESULT_CONTRACT: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": "cutout-result.schema.json",
    "schema_version": "1.0",
    "title": "White-background cutout result",
    "type": "object",
    "additionalProperties": False,
    "required": [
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
    ],
    "properties": {
        "output_path": {
            "type": "string",
            "minLength": 1,
            "description": "Absolute path to the generated PNG.",
        },
        "width": {"type": "integer", "minimum": 1, "maximum": 8192},
        "height": {"type": "integer", "minimum": 1, "maximum": 8192},
        "dpi": {"type": "integer", "minimum": 72, "maximum": 1200},
        "background": {
            "const": "#FFFFFF",
            "description": "The only background colour in the output.",
        },
        "has_alpha": {
            "const": False,
            "description": "The output is RGB; it never carries an alpha channel.",
        },
        "mask_source": {
            "type": "string",
            "enum": ["alpha", "rembg"],
            "description": "The source actually used to build the binary mask.",
        },
        "alpha_threshold": {"type": "integer", "minimum": 1, "maximum": 255},
        "edge_erode": {"type": "integer", "minimum": 0, "maximum": 2},
        "subject_pixels": {
            "type": "integer",
            "minimum": 1,
            "description": "Number of opaque subject pixels after scaling.",
        },
        "sha256": {
            "type": "string",
            "pattern": "^[0-9a-f]{64}$",
            "description": "SHA-256 of the output PNG bytes.",
        },
    },
}


class CutoutError(ValueError):
    """A request cannot be completed with the supplied image or arguments."""


def _pillow() -> tuple[Any, Any]:
    try:
        from PIL import Image, ImageFilter
    except ImportError as exc:
        raise CutoutError(
            "Pillow is required. Install the harness dependencies with "
            "'python3 -m pip install -r mcp_servers/image_cutout/requirements.txt'."
        ) from exc
    return Image, ImageFilter


def _required_string(arguments: dict[str, Any], name: str) -> str:
    value = arguments.get(name)
    if not isinstance(value, str) or not value.strip():
        raise CutoutError(f"'{name}' must be a non-empty string")
    if "\x00" in value:
        raise CutoutError(f"'{name}' must not contain NUL bytes")
    return value.strip()


def _optional_string(arguments: dict[str, Any], name: str, default: str) -> str:
    value = arguments.get(name, default)
    if not isinstance(value, str) or not value.strip():
        raise CutoutError(f"'{name}' must be a non-empty string")
    if "\x00" in value:
        raise CutoutError(f"'{name}' must not contain NUL bytes")
    return value.strip()


def _integer(
    arguments: dict[str, Any],
    name: str,
    *,
    default: int | None,
    minimum: int,
    maximum: int,
) -> int:
    value = arguments.get(name, default)
    if value is None:
        raise CutoutError(f"'{name}' is required")
    if isinstance(value, bool) or not isinstance(value, int):
        raise CutoutError(f"'{name}' must be an integer")
    if value < minimum or value > maximum:
        raise CutoutError(f"'{name}' must be between {minimum} and {maximum}")
    return value


def _resolve_input(arguments: dict[str, Any]) -> Path:
    path = Path(_required_string(arguments, "image_path")).expanduser()
    try:
        resolved = path.resolve()
    except (OSError, RuntimeError, ValueError) as exc:
        raise CutoutError("image_path could not be resolved") from exc
    if not resolved.is_file():
        raise CutoutError("image_path does not point to a readable file")
    return resolved


def _resolve_output(arguments: dict[str, Any], input_path: Path, size: tuple[int, int], dpi: int) -> Path:
    raw = arguments.get("output_path")
    if raw is not None:
        if not isinstance(raw, str) or not raw.strip():
            raise CutoutError("'output_path' must be a non-empty string when supplied")
        if "\x00" in raw:
            raise CutoutError("'output_path' must not contain NUL bytes")
        path = Path(raw).expanduser()
    else:
        stem = input_path.stem
        path = input_path.with_name(
            f"{stem}-white-{size[0]}x{size[1]}@{dpi}dpi.png"
        )
    try:
        resolved = path.resolve()
    except (OSError, RuntimeError, ValueError) as exc:
        raise CutoutError("output_path could not be resolved") from exc
    if resolved == input_path:
        raise CutoutError("output_path must differ from image_path")
    if resolved.exists() and resolved.is_dir():
        raise CutoutError("output_path must be a file path, not a directory")
    try:
        resolved.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise CutoutError("output_path parent directory cannot be created") from exc
    return resolved


def _load_rgba(path: Path, Image: Any) -> Any:
    try:
        with Image.open(path) as image:
            image.load()
            return image.convert("RGBA")
    except (OSError, ValueError) as exc:
        raise CutoutError(f"image could not be read: {exc}") from exc


def _alpha_mask(rgba: Any, threshold: int) -> Any | None:
    alpha = rgba.getchannel("A")
    low, high = alpha.getextrema()
    if low == 255 and high == 255:
        return None
    return alpha.point(lambda value: 255 if value >= threshold else 0, mode="L")


def _rembg_mask(path: Path, threshold: int) -> Any:
    global _REMBG_SESSION
    try:
        from rembg import new_session, remove
    except ImportError as exc:
        raise CutoutError(
            "This image has no alpha mask. Install the optional rembg dependency "
            "described in mcp_servers/image_cutout/requirements.txt, or supply a "
            "transparent PNG and set mask_source to 'alpha'."
        ) from exc
    Image, _ = _pillow()
    if _REMBG_SESSION is None:
        try:
            _REMBG_SESSION = new_session("u2net")
        except Exception as exc:  # pragma: no cover - depends on local model cache
            raise CutoutError(f"rembg session could not be created: {exc}") from exc
    try:
        data = path.read_bytes()
        cut = remove(
            data,
            session=_REMBG_SESSION,
            post_process_mask=True,
            alpha_matting=False,
        )
        masked = Image.open(io.BytesIO(cut)).convert("RGBA")
    except Exception as exc:  # pragma: no cover - depends on model and native runtime
        raise CutoutError(f"background removal failed: {exc}") from exc
    mask = _alpha_mask(masked, threshold)
    if mask is None:
        raise CutoutError("background removal did not produce a foreground mask")
    return mask


def _refine_mask(mask: Any, edge_erode: int, ImageFilter: Any) -> Any:
    for _ in range(edge_erode):
        mask = mask.filter(ImageFilter.MinFilter(3))
    if mask.getbbox() is None:
        raise CutoutError("the image has no foreground subject after edge cleanup")
    return mask


def cutout_white_background(arguments: dict[str, Any]) -> dict[str, Any]:
    """Execute the tool and return its JSON-serializable result."""
    if not isinstance(arguments, dict):
        raise CutoutError("tool arguments must be an object")
    Image, ImageFilter = _pillow()

    input_path = _resolve_input(arguments)
    width = _integer(
        arguments, "width", default=None, minimum=MIN_DIMENSION, maximum=MAX_DIMENSION
    )
    height = _integer(
        arguments, "height", default=None, minimum=MIN_DIMENSION, maximum=MAX_DIMENSION
    )
    dpi = _integer(
        arguments, "dpi", default=DEFAULT_DPI, minimum=MIN_DPI, maximum=MAX_DPI
    )
    threshold = _integer(
        arguments,
        "alpha_threshold",
        default=DEFAULT_ALPHA_THRESHOLD,
        minimum=MIN_ALPHA_THRESHOLD,
        maximum=MAX_ALPHA_THRESHOLD,
    )
    edge_erode = _integer(
        arguments,
        "edge_erode",
        default=DEFAULT_EDGE_ERODE,
        minimum=0,
        maximum=MAX_EDGE_ERODE,
    )
    mask_source = _optional_string(arguments, "mask_source", "auto")
    if mask_source not in {"auto", "alpha", "rembg"}:
        raise CutoutError("'mask_source' must be auto, alpha, or rembg")

    rgba = _load_rgba(input_path, Image)

    alpha_mask = _alpha_mask(rgba, threshold)
    if mask_source == "alpha":
        mask = alpha_mask
        used_source = "alpha"
        if mask is None:
            raise CutoutError(
                "mask_source is 'alpha' but the image has no transparent pixels"
            )
    elif mask_source == "rembg":
        mask = _rembg_mask(input_path, threshold)
        used_source = "rembg"
    else:
        if alpha_mask is not None:
            mask = alpha_mask
            used_source = "alpha"
        else:
            mask = _rembg_mask(input_path, threshold)
            used_source = "rembg"

    mask = _refine_mask(mask, edge_erode, ImageFilter)
    subject = rgba.convert("RGB")
    if (width, height) != rgba.size:
        # Nearest-neighbour keeps every kept pixel an exact source colour. A
        # bilinear/Lanczos resize would create blended, off-white edge pixels.
        subject = subject.resize((width, height), Image.Resampling.NEAREST)
        mask = mask.resize((width, height), Image.Resampling.NEAREST)

    output = Image.new("RGB", (width, height), WHITE)
    output.paste(subject, (0, 0), mask)
    output_path = _resolve_output(arguments, input_path, (width, height), dpi)
    try:
        output.save(
            output_path,
            format="PNG",
            dpi=(dpi, dpi),
            optimize=False,
        )
    except OSError as exc:
        raise CutoutError(f"output image could not be written: {exc}") from exc

    subject_pixels = int(mask.histogram()[255])
    return {
        "output_path": str(output_path),
        "width": width,
        "height": height,
        "dpi": dpi,
        "background": "#FFFFFF",
        "has_alpha": False,
        "mask_source": used_source,
        "alpha_threshold": threshold,
        "edge_erode": edge_erode,
        "subject_pixels": subject_pixels,
        "sha256": hashlib.sha256(output_path.read_bytes()).hexdigest(),
    }


def _tool_result(data: dict[str, Any]) -> CallToolResult:
    return CallToolResult(
        content=[TextContent(type="text", text=json.dumps(data, ensure_ascii=False))],
        structuredContent=data,
        isError=False,
    )


def _tool_error(message: str) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=message)], isError=True)


mcp = MCPServer(
    name=SERVER_NAME,
    title="Image cutout on pure white",
    description=TOOL_DESCRIPTION,
    version=SERVER_VERSION,
    instructions=(
        "Cut a subject out of a local image and render it on an exact "
        "RGB(255,255,255) background at a requested size and DPI."
    ),
    log_level="WARNING",
)


@mcp.tool(name=TOOL_NAME, description=TOOL_DESCRIPTION)
def cutout_tool(
    image_path: Annotated[
        str, Field(description="Path to a PNG, JPEG, or WebP source image.")
    ],
    width: Annotated[
        int,
        Field(
            ge=MIN_DIMENSION,
            le=MAX_DIMENSION,
            description="Output width in pixels.",
        ),
    ],
    height: Annotated[
        int,
        Field(
            ge=MIN_DIMENSION,
            le=MAX_DIMENSION,
            description="Output height in pixels.",
        ),
    ],
    dpi: Annotated[
        int,
        Field(
            ge=MIN_DPI,
            le=MAX_DPI,
            description="PNG resolution metadata in dots per inch.",
        ),
    ],
    output_path: Annotated[
        str | None,
        Field(description="Destination PNG path. Defaults to a sibling file."),
    ] = None,
    mask_source: Annotated[
        Literal["auto", "alpha", "rembg"],
        Field(description="Use an existing alpha channel or run rembg."),
    ] = "auto",
    alpha_threshold: Annotated[
        int,
        Field(
            ge=MIN_ALPHA_THRESHOLD,
            le=MAX_ALPHA_THRESHOLD,
            description="Alpha at or above this value becomes opaque.",
        ),
    ] = DEFAULT_ALPHA_THRESHOLD,
    edge_erode: Annotated[
        int,
        Field(
            ge=0,
            le=MAX_EDGE_ERODE,
            description="Pixels to erode from the binary subject mask.",
        ),
    ] = DEFAULT_EDGE_ERODE,
) -> CallToolResult:
    """Run the cutout and report success or a structured tool error."""
    arguments: dict[str, Any] = {
        "image_path": image_path,
        "width": width,
        "height": height,
        "dpi": dpi,
        "mask_source": mask_source,
        "alpha_threshold": alpha_threshold,
        "edge_erode": edge_erode,
    }
    if output_path is not None:
        arguments["output_path"] = output_path
    try:
        data = cutout_white_background(arguments)
    except CutoutError as exc:
        return _tool_error(str(exc))
    except Exception:
        return _tool_error("internal error while processing the image")
    return _tool_result(data)


@mcp.resource(
    "cutout://contracts/image-input",
    name="image-input-contract",
    description="JSON Schema for the cutout_white_background tool input.",
    mime_type="application/schema+json",
)
def image_input_contract() -> str:
    return json.dumps(INPUT_CONTRACT, ensure_ascii=False, indent=2)


@mcp.resource(
    "cutout://contracts/cutout-result",
    name="cutout-result-contract",
    description="JSON Schema for the cutout_white_background tool result.",
    mime_type="application/schema+json",
)
def cutout_result_contract() -> str:
    return json.dumps(RESULT_CONTRACT, ensure_ascii=False, indent=2)


@mcp.prompt(
    name="prepare_cutout",
    description="Collect every input the cutout tool needs before calling it.",
)
def prepare_cutout(product: str = "the subject") -> str:
    return (
        f"Prepare a pure-white cutout for {product}. Ask the user for the "
        "source image path, the output PNG path, the width and height in "
        "pixels (1-8192), and the DPI (72-1200; use 300 by default). Ask "
        "whether the source already has transparency (then use "
        "mask_source=alpha) or needs rembg. Do not invent file paths. Then "
        "call cutout_white_background and verify the result is RGB, has no "
        "alpha channel, uses exact #FFFFFF outside the subject, and matches "
        "the requested size and DPI."
    )


# The streamable HTTP app is mounted at /mcp/ and can be embedded in any
# FastAPI host. Authentication and authorization belong to the host app: this
# router deliberately carries no credentials or auth middleware.
mcp_http_app = mcp.streamable_http_app(streamable_http_path="/")


@asynccontextmanager
async def mcp_lifespan(app: FastAPI):
    async with mcp_http_app.router.lifespan_context(app):
        yield


router = APIRouter(lifespan=mcp_lifespan)
router.routes.append(Mount("/mcp", app=mcp_http_app))

app = FastAPI(
    title="image-cutout MCP server",
    description=TOOL_DESCRIPTION,
    version=SERVER_VERSION,
)
app.include_router(router)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "server": SERVER_NAME, "version": SERVER_VERSION}


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    raise SystemExit(main())
