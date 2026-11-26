"""Tool: compare declared dependencies with their package registries and known advisories."""

import asyncio
import os
from collections import Counter
from collections.abc import Awaitable
from enum import StrEnum
from pathlib import Path, PurePosixPath
from typing import Any, ClassVar
from urllib.parse import quote

import httpx
from packaging.specifiers import SpecifierSet
from packaging.version import InvalidVersion, Version
from pydantic import BaseModel, Field

from reposentinel.tools.analyzers import is_skipped_path, is_test_path
from reposentinel.tools.base import Tool, ToolError, ToolErrorKind, ToolInput, ToolOutput
from reposentinel.tools.github_client import GitHubClient
from reposentinel.tools.manifests import (
    DeclaredDependency,
    Ecosystem,
    is_dependency_manifest,
    parse_manifest,
)
from reposentinel.tools.repo_ref import RelativePath, RepoRef, RepoUrl
from reposentinel.tools.workspace import Workspace

PYPI_ROOT = "https://pypi.org/pypi"
DEPS_DEV_ROOT = "https://api.deps.dev/v3/systems"
_DEPS_DEV_SYSTEMS = {
    Ecosystem.PYPI: "pypi",
    Ecosystem.NPM: "npm",
    Ecosystem.GO: "go",
    Ecosystem.CARGO: "cargo",
}
_MAX_MANIFESTS = 10
_MAX_MANIFEST_BYTES = 512 * 1024
_MAX_LISTED = 40
_MAX_ADVISORIES_SHOWN = 4
# Sources inside the repository itself, such as the members of a workspace. Not a concern.
_LOCAL_SOURCES = {"path", "workspace"}
# Manifests that are reported as present, so the agent knows what was not checked.
_UNSUPPORTED = {
    "setup.py",
    "setup.cfg",
    "pipfile",
    "environment.yml",
    "pom.xml",
    "build.gradle",
    "build.gradle.kts",
    "gemfile",
    "composer.json",
}

Key = tuple[Ecosystem, str]


class DependencyFlag(StrEnum):
    """A fact about a dependency. Whether it is a problem is for the agent to judge."""

    KNOWN_VULNERABILITIES = "known_vulnerabilities"
    YANKED = "yanked"
    DEPRECATED = "deprecated"
    UNPINNED = "unpinned"
    OUTDATED = "outdated"
    LATEST_EXCLUDED = "latest_excluded"
    VERSION_NOT_FOUND = "version_not_found"
    NOT_FOUND = "not_found_in_registry"
    EXTERNAL_SOURCE = "external_source"
    LOOKUP_FAILED = "lookup_failed"


class DependencyCheckInput(ToolInput):
    """Arguments for `dependency_check`."""

    repo_url: RepoUrl
    manifest_paths: list[RelativePath] | None = Field(
        default=None,
        description="Specific manifests to check: requirements*.txt, pyproject.toml, package.json, "
        "go.mod or Cargo.toml. By default all manifests in the repository are discovered.",
    )


class DependencyStatus(BaseModel):
    """A declared dependency next to the state of its registry."""

    name: str
    ecosystem: Ecosystem
    specifier: str
    manifest: str
    group: str
    pinned_version: str | None
    latest_version: str | None
    flags: list[DependencyFlag]
    advisories: list[str] = []
    note: str | None = None


class DependencyCheckOutput(ToolOutput):
    """Result of checking every declared dependency."""

    repo: str
    manifests: list[str]
    unsupported_manifests: list[str]
    dependencies: list[DependencyStatus]
    packages_checked: int
    packages_skipped: int
    warnings: list[str]


class PackageInfo(BaseModel):
    """What a registry says about a package. Versions map to whether they were withdrawn."""

    latest: str | None
    yanked_by_version: dict[str, bool]
    yanked_reasons: dict[str, str] = {}
    deprecated: dict[str, str] = {}


class LookupFailure(BaseModel):
    """A package a registry could not answer for, and why."""

    flag: DependencyFlag
    reason: str


class PyPIClient:
    """Looks up packages on PyPI, which alone reports yanked releases."""

    def __init__(self, http: httpx.AsyncClient, concurrency: int) -> None:
        self._http = http
        self._semaphore = asyncio.Semaphore(concurrency)

    async def lookup(self, name: str) -> PackageInfo | LookupFailure:
        """Fetch one package. Failures are values, so one bad package cannot sink the others."""
        return await _fetch(
            self._http, self._semaphore, f"{PYPI_ROOT}/{name}/json", "PyPI", _parse_pypi
        )


class DepsDevClient:
    """Looks up npm, Go and Cargo packages, and advisories for any ecosystem, on deps.dev.

    deps.dev is a free service by Google that mirrors the public registries and links each version
    to the security advisories that affect it. One API covers every ecosystem here.
    """

    def __init__(self, http: httpx.AsyncClient, concurrency: int) -> None:
        self._http = http
        self._semaphore = asyncio.Semaphore(concurrency)

    async def lookup(self, ecosystem: Ecosystem, name: str) -> PackageInfo | LookupFailure:
        """Fetch the versions of one package."""
        return await _fetch(
            self._http, self._semaphore, _package_url(ecosystem, name), "deps.dev", _parse_deps_dev
        )

    async def advisories(self, ecosystem: Ecosystem, name: str, version: str) -> list[str] | None:
        """Return the advisory ids of one version, or None if they could not be looked up."""
        url = f"{_package_url(ecosystem, name)}/versions/{quote(version, safe='')}"
        result = await _fetch(self._http, self._semaphore, url, "deps.dev", _parse_advisories)
        return None if isinstance(result, LookupFailure) else result


async def _fetch(
    http: httpx.AsyncClient,
    semaphore: asyncio.Semaphore,
    url: str,
    service: str,
    parse: Any,  # noqa: ANN401
) -> Any:  # noqa: ANN401
    try:
        async with semaphore:
            response = await http.get(url, follow_redirects=True)
        if response.status_code == 404:
            return LookupFailure(flag=DependencyFlag.NOT_FOUND, reason="no such package")
        response.raise_for_status()
        return parse(response.json())
    except httpx.TimeoutException:
        return LookupFailure(flag=DependencyFlag.LOOKUP_FAILED, reason=f"{service} timed out")
    except httpx.HTTPError as exc:
        return LookupFailure(flag=DependencyFlag.LOOKUP_FAILED, reason=str(exc)[:200])
    except (ValueError, KeyError, TypeError, AttributeError):
        return LookupFailure(flag=DependencyFlag.LOOKUP_FAILED, reason="unexpected response")


def _package_url(ecosystem: Ecosystem, name: str) -> str:
    return f"{DEPS_DEV_ROOT}/{_DEPS_DEV_SYSTEMS[ecosystem]}/packages/{quote(name, safe='')}"


class DependencyCheckTool(Tool[DependencyCheckInput, DependencyCheckOutput]):
    """Finds manifests, parses them, and compares each dependency with its registry."""

    name: ClassVar[str] = "dependency_check"
    description: ClassVar[str] = (
        "Find dependency manifests in a public repository (requirements*.txt and pyproject.toml "
        "for Python, package.json for npm, go.mod for Go, Cargo.toml for Rust) and compare every "
        "declared dependency with its registry. Reports pinned versions with known security "
        "advisories, versions that are outdated, yanked or deprecated, dependencies without any "
        "version constraint, constraints that exclude the latest release, and packages that do "
        "not exist. Does not need a clone, but reuses one if static_analysis already made it."
    )
    input_model = DependencyCheckInput
    output_model = DependencyCheckOutput

    def __init__(
        self,
        github: GitHubClient,
        workspace: Workspace,
        pypi: PyPIClient,
        deps_dev: DepsDevClient,
        *,
        max_packages: int,
        timeout_s: float,
    ) -> None:
        self._github = github
        self._workspace = workspace
        self._pypi = pypi
        self._deps_dev = deps_dev
        self._max_packages = max_packages
        self.timeout_s = timeout_s

    async def run(self, args: DependencyCheckInput) -> DependencyCheckOutput:
        """Load manifests, then look up each distinct package and pinned version once."""
        repo = RepoRef.parse(args.repo_url)
        source = self._source(repo)
        available = await source.list_paths()
        wanted, warnings = _choose_manifests(available, args.manifest_paths)
        manifests = [parse_manifest(path, await source.read(path)) for path in wanted]
        declared = [dep for manifest in manifests for dep in manifest.dependencies]
        warnings += [text for manifest in manifests for text in manifest.warnings]

        keys = list(dict.fromkeys(_key(d) for d in declared if d.external_source is None))
        checked, skipped = keys[: self._max_packages], set(keys[self._max_packages :])
        lookups = await self._lookup_all(checked)
        advisories = await self._advisories([d for d in declared if _key(d) in lookups], lookups)
        if skipped:
            warnings.append(f"{len(skipped)} packages were not checked because of the lookup limit")

        return DependencyCheckOutput(
            repo=repo.slug,
            manifests=[manifest.path for manifest in manifests],
            unsupported_manifests=sorted(
                path for path in available if PurePosixPath(path).name.lower() in _UNSUPPORTED
            )[:10],
            dependencies=[
                assess(dep, lookups.get(_key(dep)), advisories.get((*_key(dep), dep.pinned or "")))
                for dep in declared
                if _key(dep) not in skipped
            ],
            packages_checked=len(checked),
            packages_skipped=len(skipped),
            warnings=warnings,
        )

    def _source(self, repo: RepoRef) -> "_ManifestSource":
        clone = self._workspace.cached(repo)
        return _CloneSource(clone) if clone else _GitHubSource(self._github, repo)

    async def _lookup_all(self, keys: list[Key]) -> dict[Key, PackageInfo | LookupFailure]:
        calls: list[Awaitable[PackageInfo | LookupFailure]] = [
            self._pypi.lookup(name)
            if ecosystem is Ecosystem.PYPI
            else self._deps_dev.lookup(ecosystem, name)
            for ecosystem, name in keys
        ]
        results = await asyncio.gather(*calls)
        failures = [r for r in results if _is_failed_lookup(r)]
        if keys and len(failures) == len(keys):
            assert isinstance(failures[0], LookupFailure)
            raise ToolError(
                ToolErrorKind.UPSTREAM_ERROR,
                f"No registry lookup succeeded ({len(keys)} tried). "
                f"First error: {failures[0].reason}",
            )
        return dict(zip(keys, results, strict=True))

    async def _advisories(
        self, declared: list[DeclaredDependency], lookups: dict[Key, PackageInfo | LookupFailure]
    ) -> dict[tuple[Ecosystem, str, str], list[str] | None]:
        """Look up advisories for every exact version, which is the only kind that can be judged.

        For a range, the version that would be installed is not known from the manifest alone.
        """
        targets = list(
            dict.fromkeys(
                (*_key(dep), dep.pinned)
                for dep in declared
                if dep.pinned and isinstance(lookups.get(_key(dep)), PackageInfo)
            )
        )
        results = await asyncio.gather(
            *(self._deps_dev.advisories(ecosystem, name, pin) for ecosystem, name, pin in targets)
        )
        return dict(zip(targets, results, strict=True))

    def summarize(self, output: DependencyCheckOutput) -> str:
        """Counts by flag, then the flagged dependencies."""
        if not output.manifests:
            lines = [f"{output.repo}: no supported dependency manifest found"]
        else:
            ecosystems = Counter(dep.ecosystem.value for dep in output.dependencies)
            lines = [
                f"{output.repo}: {len(output.dependencies)} declared dependencies "
                f"({', '.join(f'{name} {count}' for name, count in ecosystems.items())}) in "
                + ", ".join(output.manifests),
                f"Packages looked up: {output.packages_checked}, "
                f"skipped: {output.packages_skipped}. Advisories are checked for exact versions.",
            ]
        if output.unsupported_manifests:
            lines.append(
                "Present but not parsed by this tool: " + ", ".join(output.unsupported_manifests)
            )
        counts = Counter(flag for dep in output.dependencies for flag in dep.flags)
        if output.dependencies:
            # Zeroes are listed too. Left out, "nothing is yanked" reads like "not checked".
            lines.append(
                "Counts: " + ", ".join(f"{flag} {counts[flag]}" for flag in DependencyFlag)
            )
        flagged = sorted((d for d in output.dependencies if d.flags), key=_attention_order)
        lines += [_describe(dep) for dep in flagged[:_MAX_LISTED]]
        if output.dependencies and not flagged:
            lines.append("No dependency was flagged.")
        lines += [f"Warning: {text}" for text in output.warnings[:5]]
        return "\n".join(lines)


def assess(
    dep: DeclaredDependency,
    info: PackageInfo | LookupFailure | None,
    advisories: list[str] | None = None,
) -> DependencyStatus:
    """Compare one declaration with its registry and record every flag that applies."""
    flags: list[DependencyFlag] = []
    notes: list[str] = []
    latest = None
    if dep.external_source in _LOCAL_SOURCES:
        notes.append("a package from this repository")
    elif dep.external_source:
        flags.append(DependencyFlag.EXTERNAL_SOURCE)
        notes.append(f"installed from {dep.external_source}, not checked against a registry")
    elif dep.constraint == "":
        flags.append(DependencyFlag.UNPINNED)

    if isinstance(info, LookupFailure):
        flags.append(info.flag)
        notes.append(info.reason)
    elif isinstance(info, PackageInfo):
        latest = info.latest
        if dep.pinned is not None:
            pin_flags, note = _check_pin(dep.pinned, info)
            flags += pin_flags
            notes += [note] if note else []
        elif latest and dep.constraint and not _allows(dep.constraint, latest):
            flags.append(DependencyFlag.LATEST_EXCLUDED)
    if advisories:
        flags.insert(0, DependencyFlag.KNOWN_VULNERABILITIES)
        shown = ", ".join(advisories[:_MAX_ADVISORIES_SHOWN])
        more = len(advisories) - _MAX_ADVISORIES_SHOWN
        notes.insert(0, f"advisories {shown}" + (f" and {more} more" if more > 0 else ""))
    return DependencyStatus(
        name=dep.name,
        ecosystem=dep.ecosystem,
        specifier=dep.specifier,
        manifest=dep.manifest,
        group=dep.group,
        pinned_version=dep.pinned,
        latest_version=latest,
        flags=flags,
        advisories=advisories or [],
        note="; ".join(notes) or None,
    )


def _allows(specifier: str, version: str) -> bool:
    parsed = _version(version)
    return parsed is None or SpecifierSet(specifier).contains(parsed, prereleases=True)


def _check_pin(pinned: str, info: PackageInfo) -> tuple[list[DependencyFlag], str | None]:
    flags: list[DependencyFlag] = []
    note = None
    match = _find_version(pinned, info.yanked_by_version)
    if match is None:
        flags.append(DependencyFlag.VERSION_NOT_FOUND)
    elif info.yanked_by_version[match]:
        flags.append(DependencyFlag.YANKED)
        note = info.yanked_reasons.get(match)
    elif match in info.deprecated:
        flags.append(DependencyFlag.DEPRECATED)
        note = info.deprecated[match]
    version, latest = _version(pinned), _version(info.latest or "")
    if version and latest and version < latest:
        flags.append(DependencyFlag.OUTDATED)
    return flags, note


def _find_version(pinned: str, published: dict[str, bool]) -> str | None:
    """Find a version as the registry spells it. `2.0` and `2.0.0` are the same release."""
    if pinned in published:
        return pinned
    wanted = _version(pinned)
    if wanted is None:
        return None
    return next((text for text in published if _version(text) == wanted), None)


def _parse_pypi(data: dict[str, Any]) -> PackageInfo:
    """Read the release list.

    A version counts as yanked when all of its files are, which is how pip treats it. Latest means
    the newest version that is not yanked and not a pre-release, if there is one.
    """
    yanked: dict[str, bool] = {}
    reasons: dict[str, str] = {}
    for version, files in data["releases"].items():
        if not files:
            continue
        yanked[version] = all(file.get("yanked", False) for file in files)
        reason = next((file["yanked_reason"] for file in files if file.get("yanked_reason")), None)
        if yanked[version] and reason:
            reasons[version] = reason[:200]
    usable = [v for text, is_yanked in yanked.items() if not is_yanked and (v := _version(text))]
    stable = [version for version in usable if not version.is_prerelease]
    candidates = stable or usable
    latest = str(max(candidates)) if candidates else data["info"].get("version")
    return PackageInfo(latest=latest, yanked_by_version=yanked, yanked_reasons=reasons)


def _parse_deps_dev(data: dict[str, Any]) -> PackageInfo:
    """Read a deps.dev version list. The registry's own default version counts as latest."""
    versions = data["versions"]
    published = {item["versionKey"]["version"]: False for item in versions}
    deprecated = {
        item["versionKey"]["version"]: (item.get("deprecatedReason") or "deprecated")[:200]
        for item in versions
        if item.get("isDeprecated")
    }
    latest = next(
        (item["versionKey"]["version"] for item in versions if item.get("isDefault")), None
    )
    return PackageInfo(latest=latest, yanked_by_version=published, deprecated=deprecated)


def _parse_advisories(data: dict[str, Any]) -> list[str]:
    return [item["id"] for item in data.get("advisoryKeys", [])]


def _version(text: str) -> Version | None:
    """Parse a version from any of the ecosystems, ignoring a leading `v` and build metadata."""
    try:
        return Version(text.removeprefix("v").split("+")[0])
    except InvalidVersion:
        return None


def _key(dep: DeclaredDependency) -> Key:
    return (dep.ecosystem, dep.name)


def _is_failed_lookup(result: PackageInfo | LookupFailure) -> bool:
    """A missing package is a real answer. Only a lookup that could not complete is a failure."""
    return isinstance(result, LookupFailure) and result.flag is DependencyFlag.LOOKUP_FAILED


def _choose_manifests(
    available: list[str], requested: list[str] | None
) -> tuple[list[str], list[str]]:
    if requested:
        unsupported = [path for path in requested if not is_dependency_manifest(path)]
        if unsupported:
            raise ToolError(
                ToolErrorKind.INVALID_INPUT,
                f"Not a supported manifest: {', '.join(unsupported)}. Supported files are "
                "requirements*.txt, pyproject.toml, package.json, go.mod and Cargo.toml",
            )
        missing = [path for path in requested if path not in available]
        if missing:
            raise ToolError(
                ToolErrorKind.NOT_FOUND,
                f"Manifest not found in the repository: {', '.join(missing)}",
                available=[path for path in available if is_dependency_manifest(path)][:20],
            )
        return requested, []
    found = [path for path in available if is_dependency_manifest(path) and _is_project_file(path)]
    found.sort(key=lambda path: (path.count("/"), path))
    extra = len(found) - _MAX_MANIFESTS
    warnings = [f"{extra} more manifests were not checked"] if extra > 0 else []
    return found[:_MAX_MANIFESTS], warnings


def _is_project_file(path: str) -> bool:
    """Leave out vendored manifests and those under a test directory, which are often fixtures."""
    return not is_skipped_path(path.split("/")[:-1]) and not is_test_path(path)


class _ManifestSource:
    """Where manifests are read from."""

    async def list_paths(self) -> list[str]:
        raise NotImplementedError

    async def read(self, path: str) -> str:
        raise NotImplementedError


class _GitHubSource(_ManifestSource):
    """Reads over HTTP, so that a dependency check alone does not need a clone."""

    def __init__(self, github: GitHubClient, repo: RepoRef) -> None:
        self._github = github
        self._repo = repo

    async def list_paths(self) -> list[str]:
        tree = await self._github.get_tree(self._repo)
        return [entry.path for entry in tree.entries]

    async def read(self, path: str) -> str:
        raw = await self._github.read_raw(self._repo, path, _MAX_MANIFEST_BYTES)
        return raw.decode("utf-8", errors="replace")


class _CloneSource(_ManifestSource):
    """Reads from a clone, which costs no GitHub API calls."""

    def __init__(self, root: Path) -> None:
        self._root = root

    async def list_paths(self) -> list[str]:
        return await asyncio.to_thread(self._walk)

    async def read(self, path: str) -> str:
        return await asyncio.to_thread(self._read, path)

    def _walk(self) -> list[str]:
        paths: list[str] = []
        for directory, names, files in os.walk(self._root):
            names[:] = [name for name in names if name != ".git"]
            base = Path(directory).relative_to(self._root)
            paths += [(base / name).as_posix() for name in files]
        return paths

    def _read(self, path: str) -> str:
        raw = (self._root / path).read_bytes()
        if len(raw) > _MAX_MANIFEST_BYTES:
            raise ToolError(ToolErrorKind.TOO_LARGE, f"Manifest {path!r} is too large to parse")
        return raw.decode("utf-8", errors="replace")


_ATTENTION = list(DependencyFlag)


def _attention_order(dep: DependencyStatus) -> int:
    return min(_ATTENTION.index(flag) for flag in dep.flags)


def _describe(dep: DependencyStatus) -> str:
    note = f" ({dep.note})" if dep.note else ""
    return (
        f"{dep.ecosystem} {dep.name} {dep.specifier or '(no constraint)'} [{', '.join(dep.flags)}] "
        f"latest {dep.latest_version or 'unknown'}, {dep.manifest} {dep.group}{note}"
    )
