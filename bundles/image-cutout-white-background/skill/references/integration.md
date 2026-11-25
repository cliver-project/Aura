# Integrating the image cutout harness

This harness is a self-contained unit for turning one source image into a
marketplace-ready cutout:

- an Agent Skills directory with `SKILL.md`;
- one declared capability, `image.cutout_white_background`;
- a bundled FastAPI MCP server under `mcp_servers/image_cutout/`;
- JSON Schema contracts for the input and the result;
- golden cases under `references/examples/`;
- a deterministic checker and eval runner under `scripts/`.

The package is immutable at run time. Every run gets its own output path and
workspace; do not edit packaged files and do not share one output directory
between concurrent runs.

## Start the bundled server

Install the server dependencies once, from the package root:

```sh
python3 -m pip install -r mcp_servers/image_cutout/requirements.txt
```

The server is a self-contained FastAPI module built on the official MCP Python
SDK (`mcp` 2.x). It exposes:

- `router` - a FastAPI `APIRouter` the host application loads with
  `app.include_router(router)`. The MCP app is mounted at `/mcp/`.
- `app` - a standalone FastAPI application for `uvicorn`.
- `mcp` - the `MCPServer` instance with one tool, two contract resources, and
  one prompt.

Run the standalone app:

```sh
python3 -m uvicorn server:app --app-dir mcp_servers/image_cutout \
  --host 127.0.0.1 --port 8200
```

The streamable HTTP endpoint is `http://127.0.0.1:8200/mcp/`; keep the trailing
slash. Authentication and authorization are not part of the harness. The host
application that mounts the router enforces them, so the harness code never
reads a token. `integrations/` in the exported package contains ready-to-paste
WorkBuddy, Codex, and generic client configurations that reference a bearer
token environment variable.

The stdio entry point remains available for clients that launch a process.
`mcp.json` configures it:

```json
{
  "type": "stdio",
  "command": "python3",
  "args": ["mcp_servers/image_cutout/server.py"],
  "env": {"PYTHONUNBUFFERED": "1"}
}
```

Start the runtime with the package root as its working directory, because the
launch arguments are relative. The stdio transport writes diagnostics only to
stderr.

For an opaque photo, `rembg` downloads and caches the `u2net` model on first
use. For a transparent PNG, `mask_source=alpha` avoids that download entirely.
The server never fetches the source image from a URL and never reads credentials.

## Execute the pipeline

Read `references/pipeline.json`, resolve the single `image` input against
`references/contracts/image-input.schema.json`, and call the capability through
the `mcpServers` entry. The step has `on_invalid: stop`; a failed tool call or a
result that does not match `references/contracts/cutout-result.schema.json`
stops the run. Do not substitute a different background or resampling method.

The output is RGB with no alpha channel. The subject mask is binary and eroded
by the requested number of pixels, so no pixel outside the subject is anything
other than exact `(255, 255, 255)`, and no subject edge is a blend with white.
The requested width, height, and DPI are applied before the file is written;
DPI is PNG metadata and does not change the pixel dimensions.

## Self-check and evals

```sh
python3 scripts/check_package.py --root .
python3 scripts/run_evals.py --root .
```

The checker validates the recipe, skill front matter, pipeline, contracts,
bundled server entrypoint, `mcp.json` launch path, and eval case layout without
importing Pillow or starting the server. The runner imports the server module,
runs every golden case into a temporary directory, and verifies:

- the reported dimensions and DPI;
- RGB mode with no alpha channel;
- the set of unique output colours is limited to exact white and the expected
  subject colours, which proves there is no one-pixel blended fringe;
- at least the expected number of subject pixels remains.

Add `--case <name>` to run selected cases and `--output-dir <dir>` to keep the
generated PNGs outside the package for inspection.

## Dependencies and provenance

The server dependencies are pinned in
`mcp_servers/image_cutout/requirements.txt`: FastAPI and Uvicorn for the
embeddable router and standalone app, the official `mcp` SDK for the MCP
protocol, Pillow for image I/O, and `rembg` for opaque-photo matting.
`references/provenance.json` records the harness, skill, contracts, and bundled
server versions, the server path, its exposed tools, and a streamable HTTP
health check. Keep those records with every exported bundle.
