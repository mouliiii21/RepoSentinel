"""Async subprocess execution with a timeout, an output cap and whole-tree cleanup."""

import asyncio
import contextlib
import os
import signal
import sys
from dataclasses import dataclass
from pathlib import Path

from reposentinel.tools.base import ToolError, ToolErrorKind

MAX_OUTPUT_BYTES = 50 * 1024 * 1024
_STDERR_LIMIT = 64 * 1024
_CHUNK = 64 * 1024
_DRAIN_TIMEOUT_S = 2


@dataclass(frozen=True)
class ProcessResult:
    """Outcome of a finished process. A non-zero code is data here, not an exception."""

    returncode: int
    stdout: bytes
    stderr: str


async def run_process(
    command: list[str],
    *,
    cwd: Path,
    timeout_s: float,
    label: str,
    env: dict[str, str] | None = None,
    max_output_bytes: int = MAX_OUTPUT_BYTES,
) -> ProcessResult:
    """Run a command without a shell and return its output.

    Output is read in bounded chunks because a linter on a large repository can print enough JSON
    to exhaust a small machine. If we stop early for any reason, including cancellation, the whole
    process tree is killed, since `git clone` does its network work in a child process.
    """
    process = await _spawn(command, cwd=cwd, env=env, label=label)
    assert process.stdout is not None and process.stderr is not None
    stderr_task = asyncio.create_task(_read_tail(process.stderr, _STDERR_LIMIT))
    try:
        async with asyncio.timeout(timeout_s):
            stdout = await _read_capped(process.stdout, max_output_bytes)
            if stdout is None:
                raise ToolError(
                    ToolErrorKind.TOO_LARGE,
                    f"{label} produced more than {max_output_bytes} bytes of output",
                )
            stderr = await stderr_task
            returncode = await process.wait()
    except TimeoutError as exc:
        raise ToolError(
            ToolErrorKind.TIMEOUT,
            f"{label} did not finish within {timeout_s:g} seconds",
            timeout_s=timeout_s,
        ) from exc
    finally:
        stderr_task.cancel()
        await asyncio.gather(stderr_task, return_exceptions=True)
        if process.returncode is None:
            await _kill_tree(process)
            await _drain(process)
    return ProcessResult(
        returncode=returncode,
        stdout=stdout,
        stderr=stderr.decode("utf-8", errors="replace").strip(),
    )


async def _spawn(
    command: list[str], *, cwd: Path, env: dict[str, str] | None, label: str
) -> asyncio.subprocess.Process:
    try:
        return await asyncio.create_subprocess_exec(
            *command,
            cwd=cwd,
            env=env,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=sys.platform != "win32",
        )
    except FileNotFoundError as exc:
        raise ToolError(
            ToolErrorKind.UPSTREAM_ERROR, f"{label}: executable {command[0]!r} was not found"
        ) from exc


async def _read_capped(stream: asyncio.StreamReader, limit: int) -> bytes | None:
    """Read to the end, or return None once the output passes `limit`."""
    buffer = bytearray()
    while chunk := await stream.read(_CHUNK):
        buffer.extend(chunk)
        if len(buffer) > limit:
            return None
    return bytes(buffer)


async def _read_tail(stream: asyncio.StreamReader, limit: int) -> bytes:
    """Keep only the end of stderr, where the actual error message is."""
    buffer = bytearray()
    while chunk := await stream.read(_CHUNK):
        buffer.extend(chunk)
        if len(buffer) > limit:
            del buffer[:-limit]
    return bytes(buffer)


async def _drain(process: asyncio.subprocess.Process) -> None:
    """Read what is left in the pipes of a dead process.

    asyncio closes a pipe when it sees the end of it, and it stops looking while nobody reads. If
    the rest is not consumed the pipe stays open until garbage collection.
    """
    with contextlib.suppress(TimeoutError):
        async with asyncio.timeout(_DRAIN_TIMEOUT_S):
            await process.communicate()


async def _kill_tree(process: asyncio.subprocess.Process) -> None:
    if sys.platform == "win32":
        with contextlib.suppress(OSError):
            killer = await asyncio.create_subprocess_exec(
                "taskkill",
                "/T",
                "/F",
                "/PID",
                str(process.pid),
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await killer.wait()
    else:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
    with contextlib.suppress(ProcessLookupError):
        process.kill()
    await process.wait()
