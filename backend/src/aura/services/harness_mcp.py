"""Inspect the MCP surface a harness server exposes.

The introspection runs in a subprocess so a broken or slow server can never
block or crash the API. It is best effort: a harness whose dependencies are not
installed still reports the transport inferred from its source, with an error
that explains why the capability list is missing.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from aura.services.harness_builder import HarnessBuilderService, HarnessValidationError
from aura.services.mcp_integrations import DEFAULT_MCP_PORT, endpoint_for, integration_documents

INTROSPECT_TIMEOUT_SECONDS = 30

_INTROSPECT_SCRIPT = r"""
import asyncio
import importlib.util
import json
import sys

path = sys.argv[1]
spec = importlib.util.spec_from_file_location("harness_mcp_server", path)
if spec is None or spec.loader is None:
    raise SystemExit("cannot load the server module")
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)

server = getattr(module, "mcp", None)
if server is None:
    raise SystemExit("the server module does not expose 'mcp'")


async def collect():
    tools = await server.list_tools()
    resources = await server.list_resources()
    prompts = await server.list_prompts()
    return {
        "server": {
            "name": str(getattr(server, "name", "") or ""),
            "title": str(getattr(server, "title", "") or ""),
            "version": str(getattr(server, "version", "") or ""),
            "description": str(getattr(server, "description", "") or ""),
            "instructions": str(getattr(server, "instructions", "") or ""),
        },
        "router": getattr(module, "router", None) is not None,
        "standalone_app": getattr(module, "app", None) is not None,
        "tools": [
            {
                "name": str(tool.name),
                "title": str(tool.title or ""),
                "description": str(tool.description or ""),
                "input_schema": tool.input_schema
                if isinstance(tool.input_schema, dict)
                else {},
            }
            for tool in tools
        ],
        "resources": [
            {
                "uri": str(resource.uri),
                "name": str(resource.name or ""),
                "description": str(resource.description or ""),
                "mime_type": str(resource.mime_type or ""),
            }
            for resource in resources
        ],
        "prompts": [
            {
                "name": str(prompt.name),
                "description": str(prompt.description or ""),
                "arguments": [
                    str(argument.name)
                    for argument in (prompt.arguments or [])
                    if getattr(argument, "name", None)
                ],
            }
            for prompt in prompts
        ],
    }


print(json.dumps(asyncio.run(collect()), ensure_ascii=False))
"""


def _empty_result(error: str) -> dict[str, Any]:
    return {
        "server": {},
        "router": False,
        "standalone_app": False,
        "tools": [],
        "resources": [],
        "prompts": [],
        "error": error,
    }


def _text_list(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, dict)]


def introspect_server(source: Path, *, timeout: int = INTROSPECT_TIMEOUT_SECONDS) -> dict[str, Any]:
    """Import one harness server and report its tools, resources, and prompts."""
    if not source.is_file():
        return _empty_result(f"server entrypoint is missing: {source.name}")
    try:
        completed = subprocess.run(
            [sys.executable, "-B", "-c", _INTROSPECT_SCRIPT, str(source)],
            cwd=str(source.parent),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return _empty_result(f"introspection timed out after {timeout}s")
    except OSError as exc:
        return _empty_result(f"introspection could not start: {exc}")
    if completed.returncode != 0:
        lines = (completed.stderr or completed.stdout).strip().splitlines()
        message = lines[-1] if lines else f"introspection exited {completed.returncode}"
        return _empty_result(message[:500])
    try:
        payload = json.loads(completed.stdout)
    except json.JSONDecodeError:
        return _empty_result("introspection did not return a JSON payload")
    if not isinstance(payload, dict):
        return _empty_result("introspection did not return a JSON object")
    server = payload.get("server")
    return {
        "server": server if isinstance(server, dict) else {},
        "router": payload.get("router") is True,
        "standalone_app": payload.get("standalone_app") is True,
        "tools": _text_list(payload.get("tools")),
        "resources": _text_list(payload.get("resources")),
        "prompts": _text_list(payload.get("prompts")),
        "error": None,
    }


def _has_router(source: str) -> bool:
    return "router = APIRouter(" in source


def _has_standalone_app(source: str) -> bool:
    return "app.include_router(router)" in source


def _standalone_command(directory: str, entrypoint: str, port: int) -> str:
    module = Path(entrypoint).stem
    return (
        f"python3 -m uvicorn {module}:app --app-dir {directory.rstrip('/')} "
        f"--host 127.0.0.1 --port {port}"
    )


class HarnessMcpService:
    """Describe how an agent client registers a harness's bundled servers."""

    def __init__(
        self,
        builder: HarnessBuilderService | None = None,
        *,
        timeout: int = INTROSPECT_TIMEOUT_SECONDS,
    ) -> None:
        self.builder = builder or HarnessBuilderService()
        self.timeout = timeout

    def view(self, name: str, base_url: str | None = None) -> dict[str, Any]:
        detail = self.builder.detail(name)
        root, _source = self.builder.locate(name)
        base_url = self._normalized_base_url(base_url)
        servers: list[dict[str, Any]] = []
        http_entries: list[dict[str, Any]] = []
        for index, server in enumerate(detail["local_servers"]):
            port = DEFAULT_MCP_PORT + index
            source_path = root / server["directory"] / server["entrypoint"]
            result = introspect_server(source_path, timeout=self.timeout)
            router = result["router"] or _has_router(server["source"])
            standalone_app = result["standalone_app"] or _has_standalone_app(server["source"])
            endpoint = endpoint_for(index, base_url) if router else ""
            server_view = {
                "name": server["name"],
                "directory": server["directory"],
                "entrypoint": server["entrypoint"],
                "transport": "streamable-http" if router else "stdio",
                "port": port,
                "endpoint": endpoint,
                "standalone": (
                    _standalone_command(server["directory"], server["entrypoint"], port)
                    if standalone_app
                    else ""
                ),
                "router": router,
                "standalone_app": standalone_app,
                "server_info": result["server"],
                "tools": result["tools"],
                "resources": result["resources"],
                "prompts": result["prompts"],
                "error": result["error"],
            }
            servers.append(server_view)
            if router:
                http_entries.append(
                    {
                        "name": server["name"],
                        "directory": server["directory"],
                        "entrypoint": server["entrypoint"],
                        "port": port,
                        "url": endpoint,
                    }
                )
        return {
            "servers": servers,
            "external_servers": [str(item) for item in detail["mcp_servers"]],
            "integrations": integration_documents(http_entries),
        }

    @staticmethod
    def _normalized_base_url(base_url: str | None) -> str | None:
        if base_url is None:
            return None
        value = base_url.strip()
        if not value:
            return None
        if not value.startswith(("http://", "https://")):
            raise HarnessValidationError("base_url must start with http:// or https://")
        return value.rstrip("/")
