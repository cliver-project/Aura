"""Client integration snippets for bundled harness MCP servers.

A bundled server is a self-contained FastAPI app: it exposes a ``router`` the
host application includes, and a standalone ``app``. Authentication and
authorization are the host application's responsibility, so every snippet
uses a bearer-token placeholder instead of a credential. The harness package
never contains a token.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

DEFAULT_MCP_PORT = 8200
MCP_PATH = "/mcp/"


def token_env(name: str) -> str:
    """Return the environment variable that holds the server's bearer token."""
    cleaned = re.sub(r"[^A-Za-z0-9]+", "_", name).strip("_").upper()
    return f"{cleaned or 'MCP'}_MCP_TOKEN"


def default_endpoint(index: int) -> str:
    return f"http://127.0.0.1:{DEFAULT_MCP_PORT + index}{MCP_PATH}"


def endpoint_for(index: int, base_url: str | None = None) -> str:
    """Return the streamable HTTP endpoint for one server.

    ``base_url`` is the origin (and optional prefix) of the host application;
    the MCP app itself is always mounted at ``/mcp/``.
    """
    if base_url:
        return f"{base_url.rstrip('/')}{MCP_PATH}"
    return default_endpoint(index)


def integration_documents(
    servers: list[dict[str, str]], base_url: str | None = None
) -> list[dict[str, str]]:
    """Build the client integration documents for router-capable servers.

    ``servers`` entries carry ``name``, ``directory``, and ``entrypoint``.
    Returns an empty list when no server exposes a FastAPI router.
    """
    entries: list[dict[str, Any]] = []
    for index, server in enumerate(servers):
        name = server["name"]
        entries.append(
            {
                "name": name,
                "directory": server["directory"].rstrip("/"),
                "entrypoint": server["entrypoint"],
                "url": endpoint_for(index, base_url),
                "port": DEFAULT_MCP_PORT + index,
                "token_env": token_env(name),
            }
        )
    if not entries:
        return []
    return [
        {
            "client": "workbuddy",
            "target": "~/.workbuddy/mcp.json",
            "language": "json",
            "content": _json_document(entries),
        },
        {
            "client": "codex",
            "target": "~/.codex/config.toml",
            "language": "toml",
            "content": _toml_document(entries),
        },
        {
            "client": "generic",
            "target": "mcp.json",
            "language": "json",
            "content": _json_document(entries),
        },
        {
            "client": "readme",
            "target": "integrations/README.md",
            "language": "markdown",
            "content": _readme(entries),
        },
    ]


def _json_document(entries: list[dict[str, Any]]) -> str:
    servers: dict[str, Any] = {}
    for entry in entries:
        servers[entry["name"]] = {
            "type": "streamable-http",
            "url": entry["url"],
            "headers": {"Authorization": f"Bearer ${{{entry['token_env']}}}"},
        }
    return json.dumps({"mcpServers": servers}, indent=2, ensure_ascii=False) + "\n"


def _toml_document(entries: list[dict[str, Any]]) -> str:
    blocks: list[str] = []
    for entry in entries:
        # Server names match [a-z0-9][a-z0-9-]*, so a bare TOML key is safe.
        blocks.append(
            "\n".join(
                [
                    f"[mcp_servers.{entry['name']}]",
                    f"url = {json.dumps(entry['url'])}",
                    f"bearer_token_env_var = {json.dumps(entry['token_env'])}",
                    'enabled = true',
                ]
            )
        )
    return "\n\n".join(blocks) + "\n"


def _readme(entries: list[dict[str, Any]]) -> str:
    lines = [
        "# MCP client integrations",
        "",
        "Each bundled MCP server is a self-contained FastAPI application.",
        "It exposes:",
        "",
        "- `router` - include it in a host application with `app.include_router(router)`.",
        "- `app` - run it alone with `python3 -m uvicorn <module>:app ...`.",
        "",
        "The server has no authentication or authorization of its own. The host",
        "application that mounts the router is responsible for both. The snippets",
        "below send `Authorization: Bearer ${TOKEN}`; export the variable in the",
        "client environment and validate it in the host application. Never put a",
        "real token in this package.",
        "",
        "## Start a server",
        "",
    ]
    for entry in entries:
        module = Path(entry["entrypoint"]).stem
        lines.extend(
            [
                "```sh",
                f"python3 -m pip install -r {entry['directory']}/requirements.txt",
                (
                    f"python3 -m uvicorn {module}:app --app-dir {entry['directory']} "
                    f"--host 127.0.0.1 --port {entry['port']}"
                ),
                "```",
                "",
                (
                    f"The endpoint is `{entry['url']}`. Keep the trailing slash: "
                    "the mounted app serves `/mcp/`."
                ),
                "",
            ]
        )
    lines.extend(
        [
            "## Clients",
            "",
            "- **WorkBuddy**: merge `workbuddy.json` into `~/.workbuddy/mcp.json`",
            "  or `<project>/.workbuddy/mcp.json`, then export the token variable.",
            "- **Codex**: merge `codex.toml` into `~/.codex/config.toml`, then",
            "  export the token variable named by `bearer_token_env_var`.",
            "- **Other streamable HTTP clients**: merge `generic-http.json`; some",
            "  clients call this transport `http` instead of `streamable-http`.",
            "",
            "The stdio entry point remains available for clients that launch a",
            "process: `python3 <server entrypoint>` or the packaged `mcp.json`.",
            "",
        ]
    )
    return "\n".join(lines)
