# image-cutout MCP server

A self-contained FastAPI MCP server shipped inside the
`image-cutout-white-background` harness. It is built on the official MCP Python
SDK (`mcp` 2.x) and exposes one tool, `cutout_white_background`, two contract
resources, and one `prepare_cutout` prompt.

## Surfaces

The module provides three entry points:

- `router` - a FastAPI `APIRouter`. Load it with
  `app.include_router(router)`; the streamable HTTP MCP app is mounted at
  `/mcp/`.
- `app` - a standalone FastAPI application for `uvicorn`.
- `mcp` - the `MCPServer` instance, also used by the stdio entry point.

Authentication and authorization belong to the host application, not to this
module. The server never reads a token, a role, or a header.

## Install and run

From the harness package root:

```sh
python3 -m pip install -r mcp_servers/image_cutout/requirements.txt
python3 -m uvicorn server:app --app-dir mcp_servers/image_cutout \
  --host 127.0.0.1 --port 8200
```

The MCP endpoint is `http://127.0.0.1:8200/mcp/` (keep the trailing slash). The
`/health` route reports the server name and version.

For a client that launches a process, run over stdio from the harness root:

```sh
python3 mcp_servers/image_cutout/server.py
```

`mcp.json` configures that launch command.

## Embed in a host application

```python
from fastapi import FastAPI

import server

app = FastAPI()
app.include_router(server.router)
```

The host app applies its own authentication middleware or dependencies to the
mounted `/mcp/` app. Keep the harness package free of credentials.

## Behaviour

- Uses an existing alpha channel when present; otherwise runs `rembg` with
  `post_process_mask=True`.
- Thresholds the mask, erodes it by `edge_erode` pixels (default 1), and resizes
  with nearest-neighbour sampling.
- Composites onto a new RGB canvas filled with exact `#FFFFFF`.
- Writes an RGB PNG with the requested pixel dimensions and DPI metadata.
- Never returns or requires a token; source and output paths are supplied by the
  caller.
