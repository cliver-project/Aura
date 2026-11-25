"""End-to-end tests for the bundled image-cutout harness.

The harness is intentionally self-contained: a standalone stdio MCP server does
the pixel work, golden evals prove the hard-edge contract, and the exporter must
carry both into the downloadable package.
"""

from __future__ import annotations

import asyncio
import json
import socket
import subprocess
import sys
import threading
import time
import types
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from fastapi import APIRouter, FastAPI
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client
from PIL import Image

from aura.services.harness_builder import HarnessBuilderService, HarnessValidationError
from aura.services.harness_mcp import HarnessMcpService
from aura.services.skill_packages import SkillPackagesService

REPO_ROOT = Path(__file__).resolve().parents[2]
BUNDLE = REPO_ROOT / "bundles" / "image-cutout-white-background"


def _load_server() -> Any:
    server_file = BUNDLE / "mcp_servers" / "image_cutout" / "server.py"
    module = types.ModuleType("aura_test_image_cutout")
    module.__dict__["__file__"] = str(server_file)
    exec(compile(server_file.read_text(encoding="utf-8"), str(server_file), "exec"), module.__dict__)
    return module


def _write_source(path: Path) -> None:
    image = Image.new("RGBA", (6, 6), (0, 0, 0, 0))
    for x in range(1, 5):
        for y in range(1, 5):
            image.putpixel((x, y), (220, 30, 30, 255))
    # A semi-transparent ring is the fringe a thresholded mask must remove.
    for x in range(0, 6):
        image.putpixel((x, 0), (0, 200, 0, 80))
        image.putpixel((x, 5), (0, 200, 0, 80))
    for y in range(0, 6):
        image.putpixel((0, y), (0, 200, 0, 80))
        image.putpixel((5, y), (0, 200, 0, 80))
    image.save(path, format="PNG")


def test_cutout_is_rgb_with_only_exact_white_and_subject_colours(tmp_path: Path) -> None:
    module = _load_server()
    source = tmp_path / "source.png"
    output = tmp_path / "result.png"
    _write_source(source)

    result = module.cutout_white_background(
        {
            "image_path": str(source),
            "output_path": str(output),
            "width": 12,
            "height": 12,
            "dpi": 300,
            "edge_erode": 1,
        }
    )

    assert result["background"] == "#FFFFFF"
    assert result["has_alpha"] is False
    assert result["mask_source"] == "alpha"
    assert result["width"] == 12
    assert result["height"] == 12
    assert result["dpi"] == 300
    assert result["subject_pixels"] > 0
    with Image.open(output) as image:
        image.load()
        assert image.mode == "RGB"
        assert image.size == (12, 12)
        assert round(image.info["dpi"][0]) == 300
        colours = {colour for _count, colour in image.getcolors(maxcolors=144)}
    assert (255, 255, 255) in colours
    assert (220, 30, 30) in colours
    assert colours <= {(255, 255, 255), (220, 30, 30)}


def test_missing_dimensions_are_rejected(tmp_path: Path) -> None:
    module = _load_server()
    source = tmp_path / "source.png"
    _write_source(source)

    with pytest.raises(module.CutoutError, match="width"):
        module.cutout_white_background(
            {
                "image_path": str(source),
                "output_path": str(tmp_path / "result.png"),
                "dpi": 300,
            }
        )


def test_bundled_server_uses_the_official_mcp_sdk() -> None:
    server_root = BUNDLE / "mcp_servers" / "image_cutout"
    server_text = (server_root / "server.py").read_text(encoding="utf-8")
    requirements = (server_root / "requirements.txt").read_text(encoding="utf-8")

    assert "from mcp.server.mcpserver import MCPServer" in server_text
    assert 'mcp.run(transport="stdio")' in server_text
    assert '"jsonrpc"' not in server_text
    assert "mcp==" in requirements.lower()


@contextmanager
def _served(app: FastAPI) -> Iterator[str]:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(200):
        if server.started:
            break
        time.sleep(0.025)
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=10)


def test_bundled_server_exposes_a_fastapi_router_and_mcp_capabilities() -> None:
    module = _load_server()

    assert isinstance(module.router, APIRouter)
    assert isinstance(module.app, FastAPI)
    assert [tool.name for tool in asyncio.run(module.mcp.list_tools())] == [
        "cutout_white_background"
    ]
    assert {resource.uri for resource in asyncio.run(module.mcp.list_resources())} == {
        "cutout://contracts/image-input",
        "cutout://contracts/cutout-result",
    }
    assert [prompt.name for prompt in asyncio.run(module.mcp.list_prompts())] == [
        "prepare_cutout"
    ]


def test_server_resources_match_the_skill_contracts() -> None:
    module = _load_server()
    contracts = BUNDLE / "skill" / "references" / "contracts"

    assert json.loads(module.image_input_contract()) == json.loads(
        (contracts / "image-input.schema.json").read_text(encoding="utf-8")
    )
    assert json.loads(module.cutout_result_contract()) == json.loads(
        (contracts / "cutout-result.schema.json").read_text(encoding="utf-8")
    )


def test_http_router_can_be_included_in_a_host_app(tmp_path: Path) -> None:
    module = _load_server()
    source = tmp_path / "source.png"
    output = tmp_path / "result.png"
    _write_source(source)
    host = FastAPI()
    host.include_router(module.router)

    async def exercise(base_url: str) -> Any:
        async with (
            streamable_http_client(f"{base_url}/mcp/") as (read, write),
            ClientSession(read, write) as session,
        ):
            initialized = await session.initialize()
            assert initialized.server_info.name == "image-cutout"
            listed = await session.list_tools()
            assert [tool.name for tool in listed.tools] == ["cutout_white_background"]
            resources = await session.list_resources()
            assert {resource.uri for resource in resources.resources} == {
                "cutout://contracts/image-input",
                "cutout://contracts/cutout-result",
            }
            prompts = await session.list_prompts()
            assert [prompt.name for prompt in prompts.prompts] == ["prepare_cutout"]
            return await session.call_tool(
                "cutout_white_background",
                {
                    "image_path": str(source),
                    "output_path": str(output),
                    "width": 9,
                    "height": 9,
                    "dpi": 144,
                },
            )

    with _served(host) as base_url:
        result = asyncio.run(exercise(base_url))

    assert result.is_error is False
    payload = json.loads(result.content[0].text)
    assert payload["width"] == 9
    assert payload["dpi"] == 144
    assert output.is_file()


def _stdio_params() -> StdioServerParameters:
    return StdioServerParameters(
        command=sys.executable,
        args=["-B", str(BUNDLE / "mcp_servers" / "image_cutout" / "server.py")],
    )


async def test_stdio_server_handshakes_lists_and_calls_the_tool(tmp_path: Path) -> None:
    source = tmp_path / "source.png"
    output = tmp_path / "result.png"
    _write_source(source)

    async with stdio_client(_stdio_params()) as (read, write), ClientSession(read, write) as session:
        initialized = await session.initialize()
        assert initialized.server_info.name == "image-cutout"
        listed = await session.list_tools()
        assert listed.tools[0].name == "cutout_white_background"
        result = await session.call_tool(
            "cutout_white_background",
            {
                "image_path": str(source),
                "output_path": str(output),
                "width": 9,
                "height": 9,
                "dpi": 144,
            },
        )

    assert result.is_error is False
    payload = json.loads(result.content[0].text)
    assert payload["width"] == 9
    assert payload["dpi"] == 144
    assert output.is_file()


async def test_stdio_tool_reports_cutout_errors_as_is_error(tmp_path: Path) -> None:
    source = tmp_path / "opaque.png"
    Image.new("RGBA", (4, 4), (220, 30, 30, 255)).save(source, format="PNG")

    async with stdio_client(_stdio_params()) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        result = await session.call_tool(
            "cutout_white_background",
            {
                "image_path": str(source),
                "output_path": str(tmp_path / "result.png"),
                "width": 4,
                "height": 4,
                "dpi": 144,
                "mask_source": "alpha",
            },
        )

    assert result.is_error is True
    assert "no transparent pixels" in result.content[0].text


def test_mcp_view_reports_router_capabilities_and_client_integrations(
    tmp_path: Path,
) -> None:
    packages = _service(tmp_path)
    view = HarnessMcpService(HarnessBuilderService(packages)).view(
        "image-cutout-white-background"
    )

    assert view["external_servers"] == []
    server = view["servers"][0]
    assert server["transport"] == "streamable-http"
    assert server["router"] is True
    assert server["standalone_app"] is True
    assert server["endpoint"] == "http://127.0.0.1:8200/mcp/"
    assert server["standalone"].startswith("python3 -m uvicorn server:app")
    assert server["error"] is None
    assert [tool["name"] for tool in server["tools"]] == ["cutout_white_background"]
    assert {resource["uri"] for resource in server["resources"]} == {
        "cutout://contracts/image-input",
        "cutout://contracts/cutout-result",
    }
    assert [prompt["name"] for prompt in server["prompts"]] == ["prepare_cutout"]

    clients = {document["client"]: document for document in view["integrations"]}
    assert set(clients) == {"workbuddy", "codex", "generic", "readme"}
    workbuddy = json.loads(clients["workbuddy"]["content"])
    entry = workbuddy["mcpServers"]["image-cutout"]
    assert entry["type"] == "streamable-http"
    assert entry["url"] == "http://127.0.0.1:8200/mcp/"
    assert entry["headers"]["Authorization"] == "Bearer ${IMAGE_CUTOUT_MCP_TOKEN}"
    assert 'bearer_token_env_var = "IMAGE_CUTOUT_MCP_TOKEN"' in clients["codex"][
        "content"
    ]
    assert "include_router(router)" in clients["readme"]["content"]


def test_mcp_view_accepts_a_host_base_url_and_rejects_a_relative_one(
    tmp_path: Path,
) -> None:
    service = HarnessMcpService(HarnessBuilderService(_service(tmp_path)))

    view = service.view(
        "image-cutout-white-background", "https://agents.example.com/aura/"
    )

    assert view["servers"][0]["endpoint"] == "https://agents.example.com/aura/mcp/"
    with pytest.raises(HarnessValidationError, match="base_url"):
        service.view("image-cutout-white-background", "/mcp")


def _service(tmp_path: Path) -> SkillPackagesService:
    return SkillPackagesService(
        bundles_dir=REPO_ROOT / "bundles",
        private_bundles_dir=tmp_path / "private-bundles",
        knowledge_dir=REPO_ROOT / "knowledge",
        private_knowledge_dir=tmp_path / "private-knowledge",
        exports_dir=tmp_path / "exports",
    )


def test_exporter_ships_server_and_packaged_evals_pass(tmp_path: Path) -> None:
    service = _service(tmp_path)
    recipe = service.resolve_recipe("image-cutout-white-background")

    build = service.build(recipe, [], "image-demo")

    with zipfile.ZipFile(build.zip_path) as archive:
        names = set(archive.namelist())
        archive.extractall(tmp_path / "package")
    prefix = "image-cutout-white-background/"
    assert prefix + "mcp_servers/image_cutout/server.py" in names
    assert prefix + "mcp_servers/image_cutout/requirements.txt" in names
    assert prefix + "mcp.json" in names
    assert prefix + "integrations/workbuddy.json" in names
    assert prefix + "integrations/codex.toml" in names
    assert prefix + "integrations/generic-http.json" in names
    assert prefix + "integrations/README.md" in names
    assert prefix + "references/examples/hard-edge-300dpi/input.png" in names
    assert prefix + "references/provenance.json" in names
    integrations = tmp_path / "package" / prefix / "integrations"
    workbuddy = json.loads((integrations / "workbuddy.json").read_text(encoding="utf-8"))
    assert workbuddy["mcpServers"]["image-cutout"]["url"] == (
        "http://127.0.0.1:8200/mcp/"
    )
    assert "IMAGE_CUTOUT_MCP_TOKEN" in (integrations / "codex.toml").read_text(
        encoding="utf-8"
    )

    mcp = json.loads(
        (tmp_path / "package" / prefix / "mcp.json").read_text(encoding="utf-8")
    )
    assert mcp["mcpServers"]["image-cutout"] == {
        "type": "stdio",
        "command": "python3",
        "args": ["mcp_servers/image_cutout/server.py"],
        "env": {"PYTHONUNBUFFERED": "1"},
    }
    provenance = json.loads(
        (tmp_path / "package" / prefix / "references" / "provenance.json").read_text(
            encoding="utf-8"
        )
    )
    server = provenance["mcp"][0]
    assert server["source_type"] == "generated"
    assert server["source"] == "harness:image-cutout-white-background/mcp_servers/image_cutout"

    runner = subprocess.run(
        [
            sys.executable,
            str(tmp_path / "package" / prefix / "scripts" / "run_evals.py"),
            "--root",
            str(tmp_path / "package" / prefix),
        ],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert runner.returncode == 0, runner.stderr or runner.stdout
    report = json.loads(runner.stdout)
    assert report["status"] == "ok"
    assert report["passed"] == 5
    assert report["failed"] == 0


def test_builder_created_harness_exports_its_server_and_passes_evals(
    tmp_path: Path,
) -> None:
    packages = _service(tmp_path)
    builder = HarnessBuilderService(packages)
    builder.create(
        name="storefront-cutout",
        template="image-cutout-white-background",
        description="Storefront cutouts on pure white.",
        version="0.2.0",
    )
    validation = builder.validate("storefront-cutout")
    assert validation["valid"] is True, validation
    recipe = packages.resolve_recipe("storefront-cutout")

    build = packages.build(recipe, [], "builder-demo")

    with zipfile.ZipFile(build.zip_path) as archive:
        names = set(archive.namelist())
        archive.extractall(tmp_path / "builder-package")
    prefix = "storefront-cutout/"
    assert prefix + "mcp_servers/image_cutout/server.py" in names
    assert prefix + "mcp.json" in names
    assert prefix + "builder.json" not in names
    mcp = json.loads(
        (tmp_path / "builder-package" / prefix / "mcp.json").read_text(encoding="utf-8")
    )
    assert mcp["mcpServers"]["image-cutout"]["args"] == [
        "mcp_servers/image_cutout/server.py"
    ]
    provenance = json.loads(
        (
            tmp_path / "builder-package" / prefix / "references" / "provenance.json"
        ).read_text(encoding="utf-8")
    )
    assert provenance["mcp"][0]["source"] == (
        "harness:storefront-cutout/mcp_servers/image_cutout"
    )

    runner = subprocess.run(
        [
            sys.executable,
            str(tmp_path / "builder-package" / prefix / "scripts" / "run_evals.py"),
            "--root",
            str(tmp_path / "builder-package" / prefix),
        ],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert runner.returncode == 0, runner.stderr or runner.stdout
    report = json.loads(runner.stdout)
    assert report["passed"] == 5
    assert report["failed"] == 0


def test_builder_validation_rejects_a_server_without_the_mcp_sdk(
    tmp_path: Path,
) -> None:
    packages = _service(tmp_path)
    builder = HarnessBuilderService(packages)
    builder.create(
        name="legacy-cutout",
        template="image-cutout-white-background",
        version="0.1.0",
    )
    server = (
        tmp_path
        / "private-bundles"
        / "legacy-cutout"
        / "mcp_servers"
        / "image_cutout"
        / "server.py"
    )
    server.write_text(
        server.read_text(encoding="utf-8").replace(
            "from mcp.server.mcpserver import MCPServer", "MCPServer = object"
        ),
        encoding="utf-8",
    )

    validation = builder.validate("legacy-cutout")

    assert validation["valid"] is False
    assert "MCP" in (validation["error"] or "")


def test_exporter_requires_a_safe_recipe_name(tmp_path: Path) -> None:
    service = _service(tmp_path)
    recipe = service.resolve_recipe("image-cutout-white-background")
    with pytest.raises(ValueError):
        service.build(recipe, [], "../escape")
