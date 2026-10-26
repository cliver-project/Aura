"""Tests for scripts/ports.sh, the single source of Aura host ports."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PORTS_SCRIPT = ROOT / "scripts" / "ports.sh"

BASH = shutil.which("bash")

pytestmark = pytest.mark.skipif(BASH is None, reason="bash is required")


def _run(
    tmp_path: Path,
    *args: str,
    offset: str | None = None,
    env_offset: str | None = None,
) -> subprocess.CompletedProcess[str]:
    env_file = tmp_path / ".env"
    if offset is None:
        env_file.touch()
    else:
        env_file.write_text(f"AURA_PORT_OFFSET={offset}\n")
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": os.environ.get("HOME", ""),
        "AURA_PORTS_ENV_FILE": str(env_file),
    }
    if env_offset is not None:
        env["AURA_PORT_OFFSET"] = env_offset
    return subprocess.run(
        [BASH, str(PORTS_SCRIPT), *args],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def _get(tmp_path: Path, key: str, offset: str | None = None) -> str:
    result = _run(tmp_path, "--get", key, offset=offset)
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def test_default_offset_is_100(tmp_path: Path) -> None:
    assert _get(tmp_path, "AURA_PORT_OFFSET") == "100"
    expected = {
        "AURA_BACKEND_PORT": "8100",
        "AURA_FRONTEND_PORT": "5273",
        "AURA_POSTGRES_PORT": "5533",
        "AURA_DB_ADMIN_PORT": "8181",
        "AURA_GITEA_HTTP_PORT": "3100",
        "AURA_GITEA_SSH_PORT": "2322",
        "AURA_RAGFLOW_WEB_PORT": "8180",
        "AURA_RAGFLOW_API_PORT": "9480",
        "AURA_RAGFLOW_ADMIN_PORT": "9481",
        "AURA_RAGFLOW_MCP_PORT": "9482",
    }
    for key, value in expected.items():
        assert _get(tmp_path, key) == value, key


def test_offset_zero_keeps_classic_ports(tmp_path: Path) -> None:
    assert _get(tmp_path, "AURA_BACKEND_PORT", offset="0") == "8000"
    assert _get(tmp_path, "AURA_FRONTEND_PORT", offset="0") == "5173"
    assert _get(tmp_path, "AURA_POSTGRES_PORT", offset="0") == "5433"
    assert _get(tmp_path, "AURA_GITEA_HTTP_PORT", offset="0") == "3000"
    assert _get(tmp_path, "AURA_GITEA_SSH_PORT", offset="0") == "2222"


def test_custom_offset_from_env_file(tmp_path: Path) -> None:
    assert _get(tmp_path, "AURA_BACKEND_PORT", offset="25") == "8025"
    assert _get(tmp_path, "AURA_FRONTEND_PORT", offset="25") == "5198"
    assert _get(tmp_path, "AURA_GITEA_HTTP_PORT", offset="25") == "3025"


def test_shell_environment_wins_over_env_file(tmp_path: Path) -> None:
    result = _run(tmp_path, "--get", "AURA_BACKEND_PORT", offset="10", env_offset="20")
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "8020"


def test_ragflow_compose_host_ports_are_offset(tmp_path: Path) -> None:
    expected = {
        "ES_PORT": "1300",
        "SVR_WEB_HTTP_PORT": "8180",
        "SVR_WEB_HTTPS_PORT": "8543",
        "SVR_HTTP_PORT": "9480",
        "ADMIN_SVR_HTTP_PORT": "9481",
        "SVR_MCP_PORT": "9482",
        "MINIO_PORT": "9100",
        "MINIO_CONSOLE_PORT": "9101",
        "KIBANA_PORT": "6701",
        "CLICKHOUSE_HTTP_PORT": "8223",
    }
    for key, value in expected.items():
        assert _get(tmp_path, key) == value, key


def test_print_lists_effective_ports(tmp_path: Path) -> None:
    result = _run(tmp_path, "--print")
    assert result.returncode == 0, result.stderr
    lines = set(result.stdout.splitlines())
    assert "AURA_PORT_OFFSET=100" in lines
    assert "AURA_BACKEND_PORT=8100" in lines
    assert "ES_PORT=1300" in lines
    assert "PASSWORD" not in result.stdout
    assert "TOKEN" not in result.stdout


def test_invalid_offset_is_rejected(tmp_path: Path) -> None:
    result = _run(tmp_path, "--print", offset="abc")
    assert result.returncode != 0
    assert "AURA_PORT_OFFSET" in result.stderr


def test_offset_above_limit_is_rejected(tmp_path: Path) -> None:
    result = _run(tmp_path, "--print", offset="40001")
    assert result.returncode != 0
    assert "AURA_PORT_OFFSET" in result.stderr


def test_unknown_get_key_is_rejected(tmp_path: Path) -> None:
    result = _run(tmp_path, "--get", "AURA_NOT_A_PORT")
    assert result.returncode != 0
    assert "unknown" in result.stderr.lower()
