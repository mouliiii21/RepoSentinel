import asyncio
import os
import stat
import sys
from pathlib import Path

import pytest

from reposentinel.tools import workspace as workspace_module
from reposentinel.tools.base import ToolError, ToolErrorKind
from reposentinel.tools.process import ProcessResult, run_process
from reposentinel.tools.repo_ref import RepoRef
from reposentinel.tools.workspace import Workspace, remove_tree

REPO = RepoRef("acme", "widget")


@pytest.fixture
def fake_git(monkeypatch):
    """Record git commands. A clone succeeds by creating its target unless told to fail."""
    commands = []

    def install(stderr=""):
        async def fake_run(command, *, env=None, **kwargs):
            commands.append((command, env))
            if stderr:
                return ProcessResult(128, b"", stderr)
            if "clone" in command:
                target = Path(command[-1])
                target.mkdir()
                (target / "a.py").write_text("", encoding="utf-8")
            return ProcessResult(0, b"", "")

        monkeypatch.setattr(workspace_module, "run_process", fake_run)
        return commands

    return install


async def test_clone_is_shallow_hardened_and_reused(fake_git):
    commands = fake_git()
    async with Workspace(5) as workspace:
        first = await workspace.checkout(REPO)
        second = await workspace.checkout(REPO)
        assert first == second
        assert workspace.cached(REPO) == first
    command, env = commands[0]
    assert len(commands) == 1
    assert command[command.index("--depth") + 1] == "1"
    assert "core.symlinks=false" in command
    assert "credential.helper=" in command
    assert f"core.hooksPath={os.devnull}" in command
    assert env["GIT_TERMINAL_PROMPT"] == "0"
    assert command[-3:-1] == ["--", "https://github.com/acme/widget.git"]


async def test_scoped_checkout_is_sparse_and_not_mistaken_for_a_full_clone(fake_git):
    commands = fake_git()
    async with Workspace(5) as workspace:
        await workspace.checkout(REPO, "pkg")
        assert workspace.cached(REPO) is None
    assert "--filter=blob:none" in commands[0][0]
    assert commands[1][0][-4:] == ["sparse-checkout", "set", "--cone", "pkg"]


async def test_clones_are_deleted_at_the_end(fake_git):
    fake_git()
    async with Workspace(5) as workspace:
        path = await workspace.checkout(REPO)
        assert path.exists()
    assert not path.exists()


@pytest.mark.parametrize(
    ("stderr", "kind"),
    [
        ("remote: Repository not found.\nfatal: repository not found", ToolErrorKind.NOT_FOUND),
        ("fatal: could not read Username: terminal prompts disabled", ToolErrorKind.NOT_FOUND),
        ("fatal: unable to access: Could not resolve host", ToolErrorKind.UPSTREAM_ERROR),
    ],
)
async def test_clone_failures_are_typed_and_not_cached(fake_git, stderr, kind):
    commands = fake_git(stderr)
    async with Workspace(5) as workspace:
        for _ in range(2):
            with pytest.raises(ToolError) as caught:
                await workspace.checkout(REPO)
            assert caught.value.kind is kind
    assert len(commands) == 2


def test_remove_tree_handles_read_only_files(tmp_path):
    target = tmp_path / "clone"
    (target / "objects").mkdir(parents=True)
    locked = target / "objects" / "pack"
    locked.write_text("x", encoding="utf-8")
    locked.chmod(stat.S_IREAD)
    remove_tree(target)
    assert not target.exists()
    remove_tree(target)  # a second call is harmless


async def run_python(code, tmp_path, *, timeout_s=20, **kwargs):
    return await run_process(
        [sys.executable, "-c", code], cwd=tmp_path, timeout_s=timeout_s, label="job", **kwargs
    )


async def test_process_returns_output_and_exit_code(tmp_path):
    code = "import sys; print('out'); print('err', file=sys.stderr); sys.exit(3)"
    result = await run_python(code, tmp_path)
    assert (result.returncode, result.stdout.strip(), result.stderr) == (3, b"out", "err")


async def test_process_timeout(tmp_path):
    with pytest.raises(ToolError) as caught:
        await run_python("import time; time.sleep(60)", tmp_path, timeout_s=0.5)
    assert caught.value.kind is ToolErrorKind.TIMEOUT


async def test_process_output_cap(tmp_path):
    with pytest.raises(ToolError) as caught:
        await run_python("print('x' * 5_000_000)", tmp_path, max_output_bytes=1000)
    assert caught.value.kind is ToolErrorKind.TOO_LARGE


async def test_large_stderr_does_not_deadlock(tmp_path):
    code = "import sys; sys.stderr.write('x' * 1_000_000 + 'END'); print('done')"
    result = await run_python(code, tmp_path)
    assert result.stdout.strip() == b"done"
    assert result.stderr.endswith("END")


async def test_missing_executable_is_typed(tmp_path):
    with pytest.raises(ToolError, match="was not found"):
        await run_process(["no-such-binary-xyz"], cwd=tmp_path, timeout_s=5, label="job")


async def test_cancelling_kills_grandchildren(tmp_path):
    started, survived = tmp_path / "started", tmp_path / "survived"
    child = (
        f"import time, pathlib; pathlib.Path({str(started)!r}).touch(); time.sleep(1.5); "
        f"pathlib.Path({str(survived)!r}).touch()"
    )
    parent = f"import subprocess, sys; subprocess.run([sys.executable, '-c', {child!r}])"
    task = asyncio.create_task(run_python(parent, tmp_path))
    for _ in range(200):
        if started.exists():
            break
        await asyncio.sleep(0.05)
    assert started.exists()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.sleep(2)
    assert not survived.exists()
