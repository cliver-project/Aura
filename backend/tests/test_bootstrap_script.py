"""Tests for the Gitea token handling in scripts/bootstrap.sh.

The bootstrap script talks to Docker and Gitea, so these tests run it inside a
temporary repository with fake ``docker`` and ``curl`` executables on PATH.
They verify that a token stored in ``.env`` is reused only while Gitea accepts
it, and that a stale token is regenerated automatically.
"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
BASH = shutil.which("bash")

pytestmark = pytest.mark.skipif(BASH is None, reason="bash is required")

STALE_TOKEN = "stale-token-0123456789abcdef0123456789ab"
VALID_TOKEN = "valid-token-0123456789abcdef0123456789ab"
NEW_TOKEN = "new-token-0123456789abcdef0123456789abcd"
RUNNER_TOKEN = "runner-token-0123456789abcdef0123456789"

DOCKER_SHIM = """#!/usr/bin/env bash
set -eu
printf '%s\\n' "$*" >> "$FAKE_DOCKER_LOG"
for arg in "$@"; do
  case "$arg" in
    generate-access-token)
      printf 'Access token was successfully created: %s\\n' "$FAKE_NEW_TOKEN"
      ;;
    generate-runner-token)
      printf 'Runner token created: %s\\n' "$FAKE_RUNNER_TOKEN"
      ;;
  esac
done
exit 0
"""

CURL_SHIM = """#!/usr/bin/env bash
set -eu
url="${!#}"
case "$url" in
  */api/v1/version)
    exit 0
    ;;
  */api/v1/user)
    token=""
    for arg in "$@"; do
      if [[ "$arg" == "Authorization: token "* ]]; then
        token="$arg"
      fi
    done
    token="${token#Authorization: token }"
    if [[ -n "${FAKE_VALID_TOKEN:-}" && "$token" == "$FAKE_VALID_TOKEN" ]]; then
      printf '{"login":"lgao"}\\n'
      exit 0
    fi
    exit 22
    ;;
  *)
    exit 0
    ;;
esac
"""


def _write_executable(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def _prepare_repo(
    tmp_path: Path, token: str, runner_token: str = ""
) -> tuple[Path, Path]:
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    for name in ("bootstrap.sh", "ports.sh", "compose.sh"):
        shutil.copy2(ROOT / "scripts" / name, repo / "scripts" / name)
    env_lines = [
        "AURA_PORT_OFFSET=100",
        "AURA_GITEA_USER=lgao",
        "AURA_GITEA_PASSWORD=test-password",
    ]
    if token:
        env_lines.append(f"AURA_GITEA_TOKEN={token}")
    if runner_token:
        env_lines.append(f"AURA_RUNNER_TOKEN={runner_token}")
    (repo / ".env").write_text("\n".join(env_lines) + "\n", encoding="utf-8")

    shim = tmp_path / "bin"
    shim.mkdir()
    _write_executable(shim / "docker", DOCKER_SHIM)
    _write_executable(shim / "curl", CURL_SHIM)
    return repo, shim


def _run_bootstrap(
    repo: Path,
    shim: Path,
    docker_log: Path,
    valid_token: str,
) -> subprocess.CompletedProcess[str]:
    env = {
        "PATH": f"{shim}{os.pathsep}{os.environ.get('PATH', '')}",
        "HOME": str(repo.parent),
        "FAKE_DOCKER_LOG": str(docker_log),
        "FAKE_NEW_TOKEN": NEW_TOKEN,
        "FAKE_RUNNER_TOKEN": RUNNER_TOKEN,
        "FAKE_VALID_TOKEN": valid_token,
    }
    return subprocess.run(
        [BASH, str(repo / "scripts" / "bootstrap.sh")],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def _env_value(repo: Path, key: str) -> str:
    for line in (repo / ".env").read_text(encoding="utf-8").splitlines():
        if line.startswith(f"{key}="):
            return line.split("=", 1)[1]
    return ""


def _token_from_env(repo: Path) -> str:
    return _env_value(repo, "AURA_GITEA_TOKEN")


def test_stale_token_is_regenerated(tmp_path: Path) -> None:
    repo, shim = _prepare_repo(tmp_path, STALE_TOKEN)
    docker_log = tmp_path / "docker.log"

    result = _run_bootstrap(repo, shim, docker_log, valid_token=NEW_TOKEN)

    assert result.returncode == 0, result.stderr
    assert _token_from_env(repo) == NEW_TOKEN
    assert "generate-access-token" in docker_log.read_text(encoding="utf-8")
    assert STALE_TOKEN not in (repo / ".env").read_text(encoding="utf-8")
    assert "no longer valid" in result.stdout.lower()


def test_stale_token_also_refreshes_runner_token(tmp_path: Path) -> None:
    repo, shim = _prepare_repo(tmp_path, STALE_TOKEN, runner_token=STALE_TOKEN)
    docker_log = tmp_path / "docker.log"

    result = _run_bootstrap(repo, shim, docker_log, valid_token=NEW_TOKEN)

    assert result.returncode == 0, result.stderr
    assert _env_value(repo, "AURA_RUNNER_TOKEN") == RUNNER_TOKEN
    assert "generate-runner-token" in docker_log.read_text(encoding="utf-8")


def test_valid_token_is_reused(tmp_path: Path) -> None:
    existing_runner = "existing-runner-0123456789abcdef012345"
    repo, shim = _prepare_repo(
        tmp_path, VALID_TOKEN, runner_token=existing_runner
    )
    docker_log = tmp_path / "docker.log"

    result = _run_bootstrap(repo, shim, docker_log, valid_token=VALID_TOKEN)

    assert result.returncode == 0, result.stderr
    assert _token_from_env(repo) == VALID_TOKEN
    assert _env_value(repo, "AURA_RUNNER_TOKEN") == existing_runner
    log = docker_log.read_text(encoding="utf-8")
    assert "generate-access-token" not in log
    assert "generate-runner-token" not in log


def test_missing_token_is_generated(tmp_path: Path) -> None:
    repo, shim = _prepare_repo(tmp_path, "")
    docker_log = tmp_path / "docker.log"

    result = _run_bootstrap(repo, shim, docker_log, valid_token=NEW_TOKEN)

    assert result.returncode == 0, result.stderr
    assert _token_from_env(repo) == NEW_TOKEN
    assert "generate-access-token" in docker_log.read_text(encoding="utf-8")


def test_fresh_env_gets_one_shared_identity(tmp_path: Path) -> None:
    """A fresh .env is generated with AURA_USERNAME/AURA_PASSWORD only.

    The per-service credential keys must not appear: the identity is the
    single source and the services derive from it.
    """
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    for name in ("bootstrap.sh", "ports.sh", "compose.sh"):
        shutil.copy2(ROOT / "scripts" / name, repo / "scripts" / name)
    # No .env: bootstrap creates it from .env.example.
    shutil.copy2(ROOT / ".env.example", repo / ".env.example")

    shim = tmp_path / "bin"
    shim.mkdir()
    _write_executable(shim / "docker", DOCKER_SHIM)
    _write_executable(shim / "curl", CURL_SHIM)
    docker_log = tmp_path / "docker.log"

    result = _run_bootstrap(repo, shim, docker_log, valid_token=NEW_TOKEN)

    assert result.returncode == 0, result.stderr
    assert _env_value(repo, "AURA_USERNAME") == "lgao"  # HOME-derived OS user
    assert len(_env_value(repo, "AURA_PASSWORD")) == 48  # openssl rand -hex 24
    assert _env_value(repo, "AURA_POSTGRES_PASSWORD") == ""
    assert _env_value(repo, "AURA_GITEA_PASSWORD") == ""
    log = docker_log.read_text(encoding="utf-8").replace("\n", " ")
    # The Gitea admin and the PostgreSQL sync run under the identity.
    assert "--username lgao --password" in log
    assert "psql -U lgao" in log


def test_legacy_env_credentials_are_adopted_as_the_identity(tmp_path: Path) -> None:
    """A pre-identity .env adopts its existing Gitea credentials, so a
    running stack keeps working without any manual edit."""
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    for name in ("bootstrap.sh", "ports.sh", "compose.sh"):
        shutil.copy2(ROOT / "scripts" / name, repo / "scripts" / name)
    (repo / ".env").write_text(
        "\n".join(
            [
                "AURA_PORT_OFFSET=100",
                "AURA_GITEA_USER=lgao",
                "AURA_GITEA_PASSWORD=legacy-secret",
                "AURA_POSTGRES_PASSWORD=legacy-secret",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    shim = tmp_path / "bin"
    shim.mkdir()
    _write_executable(shim / "docker", DOCKER_SHIM)
    _write_executable(shim / "curl", CURL_SHIM)
    docker_log = tmp_path / "docker.log"

    result = _run_bootstrap(repo, shim, docker_log, valid_token=NEW_TOKEN)

    assert result.returncode == 0, result.stderr
    assert _env_value(repo, "AURA_USERNAME") == "lgao"
    assert _env_value(repo, "AURA_PASSWORD") == "legacy-secret"
    assert "adopting existing credentials" in result.stdout.lower()
