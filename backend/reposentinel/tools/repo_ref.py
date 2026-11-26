"""Parsing and validation of GitHub repository URLs and repository-relative paths."""

import re
from dataclasses import dataclass
from pathlib import PurePosixPath, PureWindowsPath
from typing import Annotated
from urllib.parse import urlsplit

from pydantic import AfterValidator, Field

_OWNER = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})")
_REPO = re.compile(r"[A-Za-z0-9_.][A-Za-z0-9_.-]{0,99}")


@dataclass(frozen=True)
class RepoRef:
    """A validated owner and repository name."""

    owner: str
    name: str

    @property
    def slug(self) -> str:
        return f"{self.owner}/{self.name}"

    @property
    def url(self) -> str:
        return f"https://github.com/{self.slug}"

    @classmethod
    def parse(cls, url: str) -> "RepoRef":
        """Parse a GitHub URL, raising `ValueError` with a message the LLM can act on.

        The result ends up in a git command line and in API paths, so owner and name must match
        in full. A leading dash is rejected because git would read it as an option.
        """
        text = url.strip()
        if "://" not in text:
            text = f"https://{text}"
        parts = urlsplit(text)
        host = parts.netloc.lower().removeprefix("www.")
        if parts.scheme not in {"http", "https"} or host != "github.com":
            raise ValueError(
                f"Not a GitHub repository URL: {url!r}. Expected https://github.com/<owner>/<repo>"
            )
        segments = [segment for segment in parts.path.split("/") if segment]
        if len(segments) < 2:
            raise ValueError(
                f"URL is missing the owner or repository name: {url!r}. "
                "Expected https://github.com/<owner>/<repo>"
            )
        owner, name = segments[0], segments[1].removesuffix(".git")
        if not _OWNER.fullmatch(owner):
            raise ValueError(f"Invalid GitHub owner {owner!r} in {url!r}")
        if not _REPO.fullmatch(name) or name in {".", ".."}:
            raise ValueError(f"Invalid GitHub repository name {name!r} in {url!r}")
        return cls(owner=owner, name=name)


def _canonical_repo_url(value: str) -> str:
    return RepoRef.parse(value).url


RepoUrl = Annotated[
    str,
    AfterValidator(_canonical_repo_url),
    Field(description="GitHub repository URL, for example https://github.com/psf/requests"),
]


def clean_relative_path(value: str) -> str:
    """Normalise a repository-relative path and reject anything that could leave the repository.

    Both path flavours are checked on every platform. `C:/x` is an absolute path on Windows but
    looks relative to a POSIX parser.
    """
    text = value.strip().replace("\\", "/")
    if any(ord(char) < 32 for char in text):
        raise ValueError("Path contains control characters")
    path = PurePosixPath(text)
    windows = PureWindowsPath(text)
    if path.is_absolute() or windows.drive or windows.root:
        raise ValueError(f"Path must be relative to the repository root: {value!r}")
    if ".." in path.parts:
        raise ValueError(f"Path must not contain '..': {value!r}")
    if any(part.lower() == ".git" for part in path.parts):
        raise ValueError("Path must not point inside .git")
    if path.parts and path.parts[0].startswith("-"):
        raise ValueError(f"Path must not start with '-': {value!r}")
    return "" if str(path) == "." else str(path)


RelativePath = Annotated[str, AfterValidator(clean_relative_path)]
