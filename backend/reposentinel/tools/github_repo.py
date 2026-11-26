"""Tool: look at a repository through GitHub without cloning it."""

from collections import Counter
from difflib import get_close_matches
from enum import StrEnum
from pathlib import PurePosixPath
from typing import ClassVar, Self

from pydantic import BaseModel, Field, model_validator

from reposentinel.tools.analyzers import is_skipped_path, is_test_path
from reposentinel.tools.base import Tool, ToolError, ToolErrorKind, ToolInput, ToolOutput
from reposentinel.tools.github_client import GitHubClient, RateLimit, RepoMetadata, RepoTree
from reposentinel.tools.languages import language_of
from reposentinel.tools.manifests import is_dependency_manifest
from reposentinel.tools.repo_ref import RelativePath, RepoRef, RepoUrl

_PACKAGING_FILES = {"setup.py", "setup.cfg", "pipfile", "poetry.lock", "uv.lock"}
_CONFIG_FILES = {".pre-commit-config.yaml", "ruff.toml", "mypy.ini", ".flake8", ".bandit"}
_BUILD_FILES = {
    "package.json",
    "go.mod",
    "cargo.toml",
    "pom.xml",
    "build.gradle",
    "build.gradle.kts",
    "gemfile",
    "composer.json",
    "dockerfile",
    "makefile",
    "cmakelists.txt",
}
_CI_FILES = {".travis.yml", "tox.ini", "noxfile.py", ".gitlab-ci.yml", "azure-pipelines.yml"}
_CI_DIRECTORIES = (".github/workflows/", ".circleci/")
_MAX_DOWNLOAD_BYTES = 2 * 1024 * 1024
_MAX_NOTABLE = 40
_MAX_DIRECTORIES = 12
_MAX_SIMILAR = 5


class GitHubAction(StrEnum):
    """What to do with the repository."""

    GET_METADATA = "get_metadata"
    LIST_TREE = "list_tree"
    READ_FILE = "read_file"


class GitHubRepoInput(ToolInput):
    """Arguments for `github_repo`."""

    action: GitHubAction
    repo_url: RepoUrl
    path: RelativePath | None = Field(
        default=None, description="File to read. Required for read_file, not allowed otherwise."
    )
    start_line: int | None = Field(
        default=None, ge=1, description="First line to return, 1-based. read_file only."
    )
    end_line: int | None = Field(
        default=None, ge=1, description="Last line to return, inclusive. read_file only."
    )

    @model_validator(mode="after")
    def _check_combination(self) -> Self:
        if self.action is GitHubAction.READ_FILE:
            if not self.path:
                raise ValueError("action 'read_file' requires 'path'")
            if self.start_line and self.end_line and self.start_line > self.end_line:
                raise ValueError("'start_line' must not be greater than 'end_line'")
        elif self.path or self.start_line or self.end_line:
            raise ValueError(
                f"'path', 'start_line' and 'end_line' only apply to 'read_file', not {self.action}"
            )
        return self


class DirectoryStat(BaseModel):
    """Source files in one top-level directory, so the agent can choose a scope."""

    path: str
    source_files: int


class LanguageStat(BaseModel):
    """How much of the source is in one language."""

    language: str
    files: int
    kb: int


class TreeInfo(BaseModel):
    """Digest of a repository listing. Vendored and generated code is not counted as source."""

    file_count: int
    source_file_count: int
    languages: list[LanguageStat]
    top_level_source: list[DirectoryStat]
    notable_files: list[str]
    has_tests: bool
    has_ci: bool
    truncated: bool = Field(description="GitHub cut the listing short, so counts are lower bounds")
    source_files: list[str]


class FileContent(BaseModel):
    """Text of one file or of a line range within it."""

    path: str
    content: str
    start_line: int
    end_line: int
    total_lines: int
    truncated: bool


class GitHubRepoOutput(ToolOutput):
    """Exactly one of `metadata`, `tree` and `file` is set, matching the action."""

    action: GitHubAction
    repo: str
    metadata: RepoMetadata | None = None
    tree: TreeInfo | None = None
    file: FileContent | None = None
    rate_limit: RateLimit


class GitHubRepoTool(Tool[GitHubRepoInput, GitHubRepoOutput]):
    """Reads metadata, listings and files over HTTP."""

    name: ClassVar[str] = "github_repo"
    description: ClassVar[str] = (
        "Inspect a public GitHub repository without cloning it. Actions: 'get_metadata' returns "
        "size, primary language, default branch, stars, last push and archived flag. 'list_tree' "
        "returns file counts, source files per language and per top-level directory, and notable "
        "files such as dependency manifests, CI configuration and tests. 'read_file' returns the "
        "text of one "
        "file, optionally limited to a line range, which is useful for looking at the code behind "
        "an issue another tool reported."
    )
    input_model = GitHubRepoInput
    output_model = GitHubRepoOutput

    def __init__(self, github: GitHubClient, max_file_kb: int, timeout_s: float) -> None:
        self._github = github
        self._max_chars = max_file_kb * 1024
        self.timeout_s = timeout_s

    async def run(self, args: GitHubRepoInput) -> GitHubRepoOutput:
        """Dispatch to the requested action."""
        repo = RepoRef.parse(args.repo_url)
        metadata = tree = file = None
        match args.action:
            case GitHubAction.GET_METADATA:
                metadata = await self._github.get_metadata(repo)
            case GitHubAction.LIST_TREE:
                tree = digest_tree(await self._github.get_tree(repo))
            case GitHubAction.READ_FILE:
                file = await self._read_file(repo, args)
        return GitHubRepoOutput(
            action=args.action,
            repo=repo.slug,
            metadata=metadata,
            tree=tree,
            file=file,
            rate_limit=self._github.rate_limit,
        )

    async def _read_file(self, repo: RepoRef, args: GitHubRepoInput) -> FileContent:
        assert args.path is not None
        try:
            raw = await self._github.read_raw(repo, args.path, _MAX_DOWNLOAD_BYTES)
        except ToolError as exc:
            if exc.kind is not ToolErrorKind.NOT_FOUND:
                raise
            similar = similar_paths(args.path, self._github.known_paths(repo))
            raise ToolError(exc.kind, exc.message, similar_paths=similar or None) from exc
        if b"\0" in raw:
            raise ToolError(
                ToolErrorKind.INVALID_INPUT, f"{args.path!r} is a binary file and cannot be read"
            )
        lines = raw.decode("utf-8", errors="replace").splitlines()
        start = args.start_line or 1
        if start > max(len(lines), 1):
            raise ToolError(
                ToolErrorKind.INVALID_INPUT,
                f"start_line {start} is past the end of {args.path!r}",
                total_lines=len(lines),
            )
        wanted = lines[start - 1 : args.end_line]
        kept = _take_whole_lines(wanted, self._max_chars)
        return FileContent(
            path=args.path,
            content="\n".join(kept),
            start_line=start,
            end_line=start + max(len(kept), 1) - 1,
            total_lines=len(lines),
            truncated=len(kept) < len(wanted),
        )

    def summarize(self, output: GitHubRepoOutput) -> str:
        """Render the part of the output that matches the action."""
        if output.metadata:
            return _summarize_metadata(output.metadata, output.rate_limit)
        if output.tree:
            return _summarize_tree(output.repo, output.tree)
        assert output.file is not None
        return _summarize_file(output.file)


def similar_paths(path: str, known: list[str]) -> list[str]:
    """Return existing paths that a wrong one may have meant, such as the same file elsewhere."""
    name = PurePosixPath(path).name
    same_name = [other for other in known if PurePosixPath(other).name == name]
    close = get_close_matches(path, known, n=_MAX_SIMILAR, cutoff=0.5)
    return list(dict.fromkeys([*same_name, *close]))[:_MAX_SIMILAR]


def digest_tree(tree: RepoTree) -> TreeInfo:
    """Reduce a raw listing to the facts that matter for planning an audit."""
    source = [entry for entry in tree.entries if _is_source(entry.path)]
    files: Counter[str] = Counter()
    sizes: Counter[str] = Counter()
    per_directory: Counter[str] = Counter()
    for entry in source:
        language = language_of(entry.path) or ""
        files[language] += 1
        sizes[language] += entry.size
        head, separator, _ = entry.path.partition("/")
        per_directory[head if separator else "."] += 1
    paths = [entry.path for entry in tree.entries]
    return TreeInfo(
        file_count=len(paths),
        source_file_count=len(source),
        languages=[
            LanguageStat(language=language, files=count, kb=sizes[language] // 1024)
            for language, count in files.most_common()
        ],
        top_level_source=[
            DirectoryStat(path=path, source_files=count)
            for path, count in per_directory.most_common()
        ],
        notable_files=sorted(filter(_is_notable, paths), key=lambda p: (p.count("/"), p)),
        has_tests=any(is_test_path(entry.path) for entry in source),
        has_ci=any(_is_ci(path) for path in paths),
        truncated=tree.truncated,
        source_files=[entry.path for entry in source],
    )


def _is_source(path: str) -> bool:
    return language_of(path) is not None and not is_skipped_path(path.split("/")[:-1])


def _is_notable(path: str) -> bool:
    name = PurePosixPath(path).name.lower()
    return (
        is_dependency_manifest(path)
        or name in _PACKAGING_FILES | _CONFIG_FILES | _BUILD_FILES
        or name.endswith(".csproj")
        or name.startswith(("readme", "security", "license"))
        or _is_ci(path)
    )


def _is_ci(path: str) -> bool:
    return path.startswith(_CI_DIRECTORIES) or path.lower() in _CI_FILES


def _take_whole_lines(lines: list[str], max_chars: int) -> list[str]:
    """Keep as many complete lines as fit, so a line number in the output is never misleading."""
    kept: list[str] = []
    used = 0
    for line in lines:
        used += len(line) + 1
        if used > max_chars:
            break
        kept.append(line)
    return kept


def _summarize_metadata(meta: RepoMetadata, rate: RateLimit) -> str:
    lines = [
        f"Repository {meta.full_name}: {meta.description or 'no description'}",
        f"Primary language: {meta.primary_language or 'none detected'}",
        f"Size: {meta.size_kb / 1024:.1f} MB, default branch: {meta.default_branch}",
        f"Stars: {meta.stars}, open issues: {meta.open_issues}, license: {meta.license or 'none'}",
        f"Last push: {meta.last_push}, archived: {'yes' if meta.archived else 'no'}",
    ]
    if rate.remaining is not None:
        lines.append(f"GitHub API calls remaining: {rate.remaining} of {rate.limit}")
    return "\n".join(lines)


def _summarize_tree(repo: str, tree: TreeInfo) -> str:
    directories = ", ".join(
        f"{stat.path} ({stat.source_files})" for stat in tree.top_level_source[:_MAX_DIRECTORIES]
    )
    languages = ", ".join(
        f"{stat.language} {stat.files} files ({stat.kb} KB)" for stat in tree.languages
    )
    lines = [
        f"{repo}: {tree.file_count} files, {tree.source_file_count} source files",
        f"Languages: {languages or 'no source code in a known language'}",
        f"Source files by top-level location: {directories or 'none'}",
        f"Tests present: {'yes' if tree.has_tests else 'no'}, "
        f"CI configuration present: {'yes' if tree.has_ci else 'no'}",
        "Notable files: " + (", ".join(tree.notable_files[:_MAX_NOTABLE]) or "none"),
    ]
    if tree.truncated:
        lines.append("GitHub truncated this listing, so the counts are lower bounds.")
    return "\n".join(lines)


def _summarize_file(file: FileContent) -> str:
    header = f"{file.path} lines {file.start_line}-{file.end_line} of {file.total_lines}"
    if file.truncated:
        header += " (cut at the size limit, request a line range to see more)"
    # Numbered, because a model that has to count lines gets them wrong.
    numbered = [
        f"{number}: {line}"
        for number, line in enumerate(file.content.split("\n"), start=file.start_line)
    ]
    return "\n".join([header, *numbered])
