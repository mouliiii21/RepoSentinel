"""A thin GitHub client that maps every HTTP outcome onto a typed `ToolError`."""

import asyncio
import json
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import httpx
from pydantic import BaseModel

from reposentinel.tools.base import ToolError, ToolErrorKind
from reposentinel.tools.repo_ref import RepoRef

API_ROOT = "https://api.github.com"
RAW_ROOT = "https://raw.githubusercontent.com"
MAX_JSON_BYTES = 30 * 1024 * 1024


class RateLimit(BaseModel):
    """GitHub's rate-limit state, surfaced so the agent can see it is running low."""

    limit: int | None = None
    remaining: int | None = None
    resets_in_s: int | None = None


class RepoMetadata(BaseModel):
    """The repository facts the agent plans around."""

    full_name: str
    description: str | None
    default_branch: str
    size_kb: int
    primary_language: str | None
    stars: int
    open_issues: int
    last_push: str | None
    archived: bool
    license: str | None


class TreeEntry(BaseModel):
    """One file in the repository."""

    path: str
    size: int


@dataclass(frozen=True)
class RepoTree:
    """A recursive listing. `truncated` means GitHub itself cut the list short."""

    entries: list[TreeEntry]
    truncated: bool


class GitHubClient:
    """Reads public repository data.

    Metadata and trees are cached for the lifetime of the client, which is one run. Several tools
    need them, and without a token there are only 60 API calls per hour. Failures are never
    cached, so a retry always reaches the network.
    """

    def __init__(self, http: httpx.AsyncClient, token: str | None = None) -> None:
        self._http = http
        self._token = token
        self._metadata: dict[RepoRef, RepoMetadata] = {}
        self._trees: dict[RepoRef, RepoTree] = {}
        self._lock = asyncio.Lock()
        self.rate_limit = RateLimit()

    async def get_metadata(self, repo: RepoRef) -> RepoMetadata:
        """Fetch repository metadata."""
        async with self._lock:
            if repo not in self._metadata:
                data = await self._get_json(f"/repos/{repo.slug}", what=f"repository {repo.slug}")
                self._metadata[repo] = RepoMetadata(
                    full_name=data["full_name"],
                    description=data.get("description"),
                    default_branch=data["default_branch"],
                    size_kb=data["size"],
                    primary_language=data.get("language"),
                    stars=data["stargazers_count"],
                    open_issues=data["open_issues_count"],
                    last_push=data.get("pushed_at"),
                    archived=data["archived"],
                    license=(data.get("license") or {}).get("spdx_id"),
                )
            return self._metadata[repo]

    async def get_tree(self, repo: RepoRef) -> RepoTree:
        """Fetch the full recursive file listing of the default branch."""
        async with self._lock:
            if repo not in self._trees:
                data = await self._get_json(
                    f"/repos/{repo.slug}/git/trees/HEAD?recursive=1",
                    what=f"file tree of {repo.slug}",
                )
                self._trees[repo] = RepoTree(
                    entries=[
                        TreeEntry(path=item["path"], size=item.get("size", 0))
                        for item in data["tree"]
                        if item["type"] == "blob"
                    ],
                    truncated=data.get("truncated", False),
                )
            return self._trees[repo]

    def known_paths(self, repo: RepoRef) -> list[str]:
        """Return the paths of a tree that has been fetched already, without fetching one."""
        tree = self._trees.get(repo)
        return [entry.path for entry in tree.entries] if tree else []

    async def read_raw(self, repo: RepoRef, path: str, max_bytes: int) -> bytes:
        """Download one file from the default branch.

        This uses the raw content host, which does not count against the API rate limit. The token
        is deliberately not sent there, because only public repositories are supported.
        """
        what = f"file {path!r} in {repo.slug}"
        url = f"{RAW_ROOT}/{repo.slug}/HEAD/{quote(path)}"
        response, body = await self._fetch(url, {}, max_bytes, what)
        _raise_for_status(response, body, what)
        return body

    async def _get_json(self, path: str, what: str) -> Any:  # noqa: ANN401
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        response, body = await self._fetch(API_ROOT + path, headers, MAX_JSON_BYTES, what)
        self._record_rate_limit(response)
        _raise_for_status(response, body, what)
        try:
            return json.loads(body)
        except ValueError as exc:
            raise ToolError(
                ToolErrorKind.UPSTREAM_ERROR, f"GitHub returned invalid JSON for {what}"
            ) from exc

    async def _fetch(
        self, url: str, headers: dict[str, str], max_bytes: int, what: str
    ) -> tuple[httpx.Response, bytes]:
        body = bytearray()
        try:
            async with self._http.stream(
                "GET", url, headers=headers, follow_redirects=True
            ) as response:
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > max_bytes:
                        raise ToolError(
                            ToolErrorKind.TOO_LARGE,
                            f"{what} is larger than the {max_bytes // 1024} KB download limit",
                        )
        except httpx.TimeoutException as exc:
            raise ToolError(ToolErrorKind.TIMEOUT, f"GitHub timed out fetching {what}") from exc
        except httpx.HTTPError as exc:
            raise ToolError(
                ToolErrorKind.UPSTREAM_ERROR, f"Could not reach GitHub for {what}: {exc}"
            ) from exc
        return response, bytes(body)

    def _record_rate_limit(self, response: httpx.Response) -> None:
        remaining = _int_header(response, "x-ratelimit-remaining")
        if remaining is None:
            return
        self.rate_limit = RateLimit(
            limit=_int_header(response, "x-ratelimit-limit"),
            remaining=remaining,
            resets_in_s=_seconds_until_reset(response),
        )


def _raise_for_status(response: httpx.Response, body: bytes, what: str) -> None:
    status = response.status_code
    if status < 400:
        return
    message = _error_message(body)
    if _is_rate_limited(response, message):
        retry_after = _int_header(response, "retry-after")
        raise ToolError(
            ToolErrorKind.RATE_LIMITED,
            f"GitHub rate limit reached while fetching {what}",
            status=status,
            retry_after_s=retry_after
            if retry_after is not None
            else _seconds_until_reset(response),
            hint="Setting GITHUB_TOKEN raises the limit",
        )
    if status == 404:
        raise ToolError(ToolErrorKind.NOT_FOUND, f"{what} does not exist or is private")
    if status == 409:
        raise ToolError(ToolErrorKind.NOT_FOUND, f"{what} has no content: {message}")
    if status == 401:
        raise ToolError(
            ToolErrorKind.UPSTREAM_ERROR, "GitHub rejected GITHUB_TOKEN as invalid or expired"
        )
    raise ToolError(
        ToolErrorKind.UPSTREAM_ERROR,
        f"GitHub returned HTTP {status} for {what}: {message}",
        status=status,
    )


def _is_rate_limited(response: httpx.Response, message: str) -> bool:
    """GitHub uses 403 for both rate limits and permission errors, so check for the evidence."""
    if response.status_code == 429:
        return True
    return response.status_code == 403 and (
        response.headers.get("x-ratelimit-remaining") == "0"
        or "retry-after" in response.headers
        or "rate limit" in message.lower()
    )


def _error_message(body: bytes) -> str:
    try:
        return str(json.loads(body)["message"])
    except (ValueError, KeyError, TypeError):
        return body[:200].decode("utf-8", errors="replace")


def _int_header(response: httpx.Response, name: str) -> int | None:
    value = response.headers.get(name, "")
    return int(value) if value.isdigit() else None


def _seconds_until_reset(response: httpx.Response) -> int | None:
    reset = _int_header(response, "x-ratelimit-reset")
    return None if reset is None else max(0, reset - int(time.time()))
