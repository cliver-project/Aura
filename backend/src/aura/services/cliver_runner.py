"""Run one cliver CLI process per agent run and surface its tool activity.

The cliver CLI (PyPI ``cliver``, built on cliver-core) is Aura's agent
executor for coding-pipeline stages. One process runs one task:

- ``stdout`` carries the final answer text only.
- ``stderr`` carries one ``[tool] <name> ...`` line per tool start, end, or
  failure (the CLI's event logger), plus ``[llm] error: ...`` lines.
- ``-y`` approves ASK tools so a non-interactive run never hangs on a prompt.

The CLI has no structured-event stream, session id, usage report, or budget
flag; those columns stay empty for cliver runs. Accepted gaps, recorded in the
project manifest for the upstream loop.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from aura.config import get_settings

EventCallback = Callable[[dict[str, Any]], Awaitable[None]]

ACTIVE_PROCESSES: dict[str, asyncio.subprocess.Process] = {}

# The default iteration cap the CLI itself applies; exposed so tests and the
# command recording agree on the shape.
DEFAULT_MAX_ITERATIONS = 50


@dataclass
class RunResult:
    exit_code: int
    result_text: str = ""
    session_id: str | None = None
    cost_usd: float | None = None
    model_usage: dict[str, Any] = field(default_factory=dict)
    is_error: bool = False
    stderr: str = ""


def sanitized_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("CLIVER_", "AURA_"))
    }
    if extra:
        env.update(extra)
    return env


def _redact(text: str, env: dict[str, str]) -> str:
    for key, value in env.items():
        if value and any(marker in key.upper() for marker in ("TOKEN", "SECRET", "PASSWORD", "KEY")):
            text = text.replace(value, "***")
    return text


def merge_prompt(prompt: str, system_prompt: str = "") -> str:
    """The CLI has no system-prompt flag; prepend it to the prompt body."""
    if not system_prompt:
        return prompt
    return f"{system_prompt.strip()}\n\n---\n\n{prompt}"


def build_command(
    cliver_bin: str,
    prompt: str,
    system_prompt: str = "",
    model: str = "",
    max_iterations: int = DEFAULT_MAX_ITERATIONS,
) -> list[str]:
    command = [cliver_bin, "-y", "--max-iterations", str(max_iterations)]
    if model:
        command.extend(["--model", model])
    command.append(merge_prompt(prompt, system_prompt))
    return command


class CliverRunner:
    """Spawn cliver, surface stderr activity as events, support cancellation."""

    def __init__(self, cliver_bin: str | None = None) -> None:
        settings = get_settings()
        self.cliver_bin = cliver_bin or settings.cliver_bin

    def build_command(
        self,
        prompt: str,
        system_prompt: str = "",
        model: str = "",
        max_iterations: int = DEFAULT_MAX_ITERATIONS,
    ) -> list[str]:
        return build_command(
            self.cliver_bin,
            prompt,
            system_prompt=system_prompt,
            model=model,
            max_iterations=max_iterations,
        )

    async def run(
        self,
        run_id: str,
        cwd: Path,
        prompt: str,
        system_prompt: str = "",
        model: str = "",
        env: dict[str, str] | None = None,
        on_event: EventCallback | None = None,
        timeout: float | None = None,
    ) -> RunResult:
        command = self.build_command(prompt, system_prompt=system_prompt, model=model)
        child_env = sanitized_env(env)
        process = await asyncio.create_subprocess_exec(
            *command,
            cwd=str(cwd),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=child_env,
            limit=4 * 1024 * 1024,
        )
        ACTIVE_PROCESSES[run_id] = process

        result_text = ""
        stderr_text = ""
        is_error = False

        async def consume_stderr() -> str:
            assert process.stderr is not None
            chunks: list[bytes] = []
            while True:
                chunk = await process.stderr.readline()
                if not chunk:
                    break
                line = chunk.decode("utf-8", errors="replace").strip()
                if line and on_event is not None:
                    await on_event({"type": "log", "text": _redact(line, child_env)})
                chunks.append(chunk)
            return _redact(b"".join(chunks).decode("utf-8", errors="replace"), child_env)

        async def consume_stdout() -> str:
            assert process.stdout is not None
            chunks: list[bytes] = []
            while True:
                chunk = await process.stdout.readline()
                if not chunk:
                    break
                chunks.append(chunk)
            return b"".join(chunks).decode("utf-8", errors="replace").strip()

        stderr_task = asyncio.create_task(consume_stderr())
        try:
            if timeout:
                result_text = await asyncio.wait_for(consume_stdout(), timeout=timeout)
                await asyncio.wait_for(process.wait(), timeout=5)
            else:
                result_text = await consume_stdout()
                await process.wait()
        except TimeoutError:
            process.terminate()
            try:
                await asyncio.wait_for(process.wait(), timeout=5)
            except TimeoutError:
                process.kill()
                await process.wait()
            is_error = True
            result_text = result_text or "cliver timed out."
        finally:
            ACTIVE_PROCESSES.pop(run_id, None)

        stderr_text = await stderr_task
        exit_code = process.returncode if process.returncode is not None else -1
        if exit_code != 0:
            is_error = True
        if on_event is not None:
            await on_event(
                {"type": "result", "result": result_text[:20000], "is_error": is_error}
            )
        return RunResult(
            exit_code=exit_code,
            result_text=result_text,
            session_id=None,
            cost_usd=None,
            model_usage={},
            is_error=is_error,
            stderr=stderr_text,
        )

    @staticmethod
    def cancel(run_id: str) -> bool:
        process = ACTIVE_PROCESSES.get(run_id)
        if process is None or process.returncode is not None:
            return False
        process.terminate()
        return True

    @staticmethod
    def is_running(run_id: str) -> bool:
        process = ACTIVE_PROCESSES.get(run_id)
        return process is not None and process.returncode is None
