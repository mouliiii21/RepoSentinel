"""Builds the tools for one run and releases their resources afterwards."""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

import httpx

from reposentinel import __version__
from reposentinel.config import Settings
from reposentinel.tools.dependency_check import DependencyCheckTool, DepsDevClient, PyPIClient
from reposentinel.tools.github_client import GitHubClient
from reposentinel.tools.github_repo import GitHubRepoTool
from reposentinel.tools.registry import ToolRegistry
from reposentinel.tools.static_analysis import StaticAnalysisTool
from reposentinel.tools.workspace import Workspace

_DEPENDENCY_TIMEOUT_FACTOR = 4

TransportWrapper = Callable[[httpx.AsyncBaseTransport], httpx.AsyncBaseTransport]


@asynccontextmanager
async def tool_session(
    settings: Settings, wrap_transport: TransportWrapper = lambda transport: transport
) -> AsyncIterator[ToolRegistry]:
    """Yield a registry whose HTTP connections, caches and clones belong to one run.

    Nothing is shared between runs. A stale cache or a leftover clone from one audit can therefore
    never appear as evidence in another.
    """
    token = settings.github_token.get_secret_value() if settings.github_token else None
    headers = {"User-Agent": f"reposentinel/{__version__}"}
    transport = wrap_transport(httpx.AsyncHTTPTransport())
    async with (
        httpx.AsyncClient(
            timeout=settings.http_timeout_s, headers=headers, transport=transport
        ) as http,
        Workspace(settings.clone_timeout_s) as workspace,
    ):
        github = GitHubClient(http, token)
        yield ToolRegistry(
            [
                GitHubRepoTool(
                    github,
                    max_file_kb=settings.max_file_kb,
                    timeout_s=settings.http_timeout_s * 2,
                ),
                StaticAnalysisTool(
                    github,
                    workspace,
                    max_repo_size_mb=settings.max_repo_size_mb,
                    analyzer_timeout_s=settings.analyzer_timeout_s,
                    clone_timeout_s=settings.clone_timeout_s,
                ),
                DependencyCheckTool(
                    github,
                    workspace,
                    PyPIClient(http, settings.pypi_concurrency),
                    DepsDevClient(http, settings.pypi_concurrency),
                    max_packages=settings.max_packages,
                    timeout_s=settings.http_timeout_s * _DEPENDENCY_TIMEOUT_FACTOR,
                ),
            ]
        )
