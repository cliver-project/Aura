"""Tests for the cliver CLI subprocess runner."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from aura.services.cliver_runner import (
    CliverRunner,
    RunResult,
    build_command,
    merge_prompt,
    sanitized_env,
)


def test_build_command_is_one_non_interactive_task() -> None:
    command = build_command("cliver", "do the work")
    assert command[:2] == ["cliver", "-y"]
    assert "--max-iterations" in command
    assert command[-1] == "do the work"


def test_build_command_appends_model_when_set() -> None:
    command = build_command("cliver", "prompt", model="test-model")
    assert command[command.index("--model") + 1] == "test-model"


def test_merge_prompt_prepends_system_prompt() -> None:
    merged = merge_prompt("task", "be careful")
    assert merged.startswith("be careful")
    assert "task" in merged
    assert merge_prompt("task", "") == "task"


def test_sanitized_env_strips_cliver_and_aura_variables(monkeypatch) -> None:
    monkeypatch.setenv("CLIVER_PROVIDER", "deepseek")
    monkeypatch.setenv("AURA_GITEA_USER", "aura")
    env = sanitized_env({"CLIVER_MODEL": "m", "PATH": "/bin"})
    assert env["CLIVER_MODEL"] == "m"
    assert env["PATH"] == "/bin"
    assert "CLIVER_PROVIDER" not in env
    assert "AURA_GITEA_USER" not in env


@pytest.mark.asyncio
async def test_run_captures_stdout_result_and_stderr_events(tmp_path: Path) -> None:
    script = tmp_path / "fake-cliver"
    script.write_text(
        "#!/bin/sh\n"
        "echo '[tool] Read ...' >&2\n"
        "echo '[tool] Read done (12 ms)' >&2\n"
        "echo 'final answer'\n",
        encoding="utf-8",
    )
    script.chmod(0o755)

    runner = CliverRunner(cliver_bin=str(script))
    events: list[dict] = []

    async def on_event(event: dict) -> None:
        events.append(event)

    result = await runner.run("run-1", tmp_path, "prompt", on_event=on_event)
    assert isinstance(result, RunResult)
    assert result.exit_code == 0
    assert result.result_text == "final answer"
    assert result.is_error is False
    # No session, cost, or usage exists on the cliver CLI surface.
    assert result.session_id is None
    assert result.cost_usd is None
    assert result.model_usage == {}
    # stderr lines surface as log events; the final answer as a result event.
    assert {"type": "log", "text": "[tool] Read ..."} in events
    assert events[-1]["type"] == "result"
    assert events[-1]["result"] == "final answer"
    assert CliverRunner.is_running("run-1") is False


@pytest.mark.asyncio
async def test_run_marks_nonzero_exit_as_error(tmp_path: Path) -> None:
    script = tmp_path / "fake-cliver"
    script.write_text(
        "#!/bin/sh\necho '[llm] error: no endpoint' >&2\nexit 1\n",
        encoding="utf-8",
    )
    script.chmod(0o755)

    runner = CliverRunner(cliver_bin=str(script))
    result = await runner.run("run-2", tmp_path, "prompt")
    assert result.exit_code == 1
    assert result.is_error is True
    assert "[llm] error: no endpoint" in result.stderr


@pytest.mark.asyncio
async def test_cancel_terminates_a_running_process(tmp_path: Path) -> None:
    script = tmp_path / "fake-cliver"
    script.write_text("#!/bin/sh\nsleep 30\necho done\n", encoding="utf-8")
    script.chmod(0o755)

    runner = CliverRunner(cliver_bin=str(script))
    task = asyncio.create_task(runner.run("run-3", tmp_path, "prompt"))
    await asyncio.sleep(0.3)
    assert CliverRunner.is_running("run-3") is True
    assert CliverRunner.cancel("run-3") is True
    result = await task
    assert result.is_error is True
    assert CliverRunner.cancel("run-3") is False


@pytest.mark.asyncio
async def test_run_redacts_secret_env_values_in_stderr(tmp_path: Path) -> None:
    secret = "sk-super-secret"
    script = tmp_path / "fake-cliver"
    script.write_text(
        f"#!/bin/sh\necho 'boom {secret}' >&2\nexit 1\n",
        encoding="utf-8",
    )
    script.chmod(0o755)

    runner = CliverRunner(cliver_bin=str(script))
    result = await runner.run("run-4", tmp_path, "prompt", env={"CLIVER_API_KEY": secret})
    assert secret not in result.stderr
    assert "***" in result.stderr
