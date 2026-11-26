"""Shared fixtures. No test in this suite touches the network."""

import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from reposentinel.tools.github_client import GitHubClient
from reposentinel.tools.repo_ref import RepoRef
from reposentinel.tools.workspace import Workspace

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
async def http() -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(timeout=5) as client:
        yield client


@pytest.fixture
def github(http: httpx.AsyncClient) -> GitHubClient:
    return GitHubClient(http)


@pytest.fixture
def load_fixture():
    def load(name: str) -> Any:
        return json.loads((FIXTURES / name).read_text(encoding="utf-8"))

    return load


class LocalWorkspace(Workspace):
    """A workspace whose clone is a directory the test prepared, so no git is involved."""

    def __init__(self, checkout_dir: Path, already_cloned: bool = False) -> None:
        super().__init__(clone_timeout_s=5)
        self.checkout_dir = checkout_dir.resolve()
        self.checkout_calls: list[str] = []
        self._already_cloned = already_cloned

    @property
    def neutral_dir(self) -> Path:
        """Avoid creating a real temporary directory that no test would clean up."""
        return self.checkout_dir

    def cached(self, repo: RepoRef) -> Path | None:
        return self.checkout_dir if self._already_cloned else None

    async def checkout(self, repo: RepoRef, scope: str = "") -> Path:
        self.checkout_calls.append(scope)
        return self.checkout_dir

    async def list_directories(self, root: Path) -> list[str]:
        return sorted(path.name for path in root.iterdir() if path.is_dir())
