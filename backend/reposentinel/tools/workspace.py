"""Temporary shallow clones shared by the tools within one run."""

import asyncio
import logging
import os
import shutil
import stat
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from types import TracebackType
from typing import Any, Self

from reposentinel.tools.base import ToolError, ToolErrorKind
from reposentinel.tools.process import ProcessResult, run_process
from reposentinel.tools.repo_ref import RepoRef

logger = logging.getLogger(__name__)

# The repository is untrusted input, so git is configured to do nothing except copy files.
_SAFE_GIT_CONFIG = {
    "core.symlinks": "false",  # check symlinks out as text, so none can point outside
    "core.longpaths": "true",  # Windows path limit
    "core.autocrlf": "false",  # keep line endings, so analyzers see the real file
    "core.hooksPath": os.devnull,
    "credential.helper": "",  # never use or ask for the user's credentials
    "filter.lfs.smudge": "",
    "filter.lfs.required": "false",
    "protocol.allow": "never",
    "protocol.https.allow": "always",
}


class Workspace:
    """Owns the clones for a run and deletes them when the run ends.

    Analyzer calls and the dependency tool reuse the same clone, so a second call costs nothing.
    """

    def __init__(self, clone_timeout_s: float) -> None:
        self._clone_timeout_s = clone_timeout_s
        self._root: Path | None = None
        self._checkouts: dict[tuple[RepoRef, str], Path] = {}
        self._lock = asyncio.Lock()
        self._counter = 0

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.cleanup()

    @property
    def neutral_dir(self) -> Path:
        """An empty directory to run subprocesses from.

        Python tools read configuration, and sometimes import modules, from their working
        directory. That must never be the repository being audited.
        """
        path = self._ensure_root() / "neutral"
        path.mkdir(exist_ok=True)
        return path

    def cached(self, repo: RepoRef) -> Path | None:
        """Return an existing full clone, without creating one."""
        return self._checkouts.get((repo, ""))

    async def checkout(self, repo: RepoRef, scope: str = "") -> Path:
        """Return a clone, limited to the `scope` subdirectory if one is given.

        A scoped checkout downloads only the files under that directory, which is what allows the
        agent to audit part of a repository that is too large to clone in full.
        """
        async with self._lock:
            existing = self.cached(repo) or self._checkouts.get((repo, scope))
            if existing:
                return existing
            self._counter += 1
            target = self._ensure_root() / f"clone{self._counter}"
            try:
                await self._clone(repo, target, scope)
            except BaseException:
                await asyncio.to_thread(remove_tree, target)
                raise
            self._checkouts[(repo, scope)] = target
            return target

    async def list_directories(self, root: Path) -> list[str]:
        """Return the top-level directories of the repository.

        This asks git and not the filesystem, because a scoped checkout contains only the scope.
        """
        result = await self._git(["-C", str(root), "ls-tree", "-d", "--name-only", "HEAD"])
        return result.stdout.decode("utf-8", errors="replace").splitlines()

    async def cleanup(self) -> None:
        """Delete every clone. Failure is logged and not raised, since the audit is finished."""
        self._checkouts.clear()
        if self._root is None:
            return
        root, self._root = self._root, None
        try:
            await asyncio.to_thread(remove_tree, root)
        except OSError as exc:
            logger.warning("Could not remove temporary directory %s: %s", root, exc)

    def _ensure_root(self) -> Path:
        if self._root is None:
            # resolve() expands Windows 8.3 short names and macOS /var links. Analyzers report
            # resolved paths, so a raw temp path would not match when made repository-relative.
            self._root = Path(tempfile.mkdtemp(prefix="reposentinel-")).resolve()
        return self._root

    async def _clone(self, repo: RepoRef, target: Path, scope: str) -> None:
        options = ["--depth", "1", "--single-branch", "--no-tags", "--quiet"]
        if scope:
            options += ["--filter=blob:none", "--no-checkout"]
        result = await self._git(["clone", *options, "--", f"{repo.url}.git", str(target)])
        if result.returncode != 0 and not _has_files(target):
            raise _clone_error(repo, result.stderr)
        if result.returncode != 0:
            # Some repositories contain names that are illegal on Windows. The rest is usable.
            logger.warning("Partial checkout of %s: %s", repo.slug, result.stderr)
        if scope:
            await self._sparse_checkout(repo, target, scope)

    async def _sparse_checkout(self, repo: RepoRef, target: Path, scope: str) -> None:
        for command in (["sparse-checkout", "set", "--cone", scope], ["checkout", "--quiet"]):
            result = await self._git(["-C", str(target), *command])
            if result.returncode != 0 and not _has_files(target):
                raise _clone_error(repo, result.stderr)

    async def _git(self, arguments: list[str]) -> ProcessResult:
        config: list[str] = []
        for key, value in _SAFE_GIT_CONFIG.items():
            config += ["-c", f"{key}={value}"]
        env = os.environ | {
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_ASKPASS": "",
            "SSH_ASKPASS": "",
            "GCM_INTERACTIVE": "never",
            "GIT_LFS_SKIP_SMUDGE": "1",
            "LC_ALL": "C",  # error messages are matched below, so keep them in English
        }
        return await run_process(
            ["git", *config, *arguments],
            cwd=self.neutral_dir,
            timeout_s=self._clone_timeout_s,
            label="git clone",
            env=env,
        )


def _has_files(target: Path) -> bool:
    return target.is_dir() and any(child.name != ".git" for child in target.iterdir())


def _clone_error(repo: RepoRef, stderr: str) -> ToolError:
    lowered = stderr.lower()
    missing = ("not found", "could not read username", "authentication failed", "terminal prompts")
    if any(marker in lowered for marker in missing):
        return ToolError(
            ToolErrorKind.NOT_FOUND,
            f"Could not clone {repo.slug}: it does not exist or is private",
        )
    lines = stderr.splitlines()
    cause = next((line for line in lines if line.startswith(("fatal:", "error:"))), stderr[:300])
    return ToolError(ToolErrorKind.UPSTREAM_ERROR, f"git clone of {repo.slug} failed: {cause}")


def remove_tree(path: Path) -> None:
    """Delete a directory tree, including the read-only files git creates on Windows."""
    if not path.exists():
        return

    def make_writable_and_retry(
        function: Callable[[str], Any], failed_path: str, _error: object
    ) -> None:
        os.chmod(failed_path, stat.S_IWRITE)
        function(failed_path)

    # `onerror` is deprecated from Python 3.12 in favour of `onexc`. The handler ignores the
    # argument that differs between them, so it works for both.
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=make_writable_and_retry)
    else:
        shutil.rmtree(path, onerror=make_writable_and_retry)
