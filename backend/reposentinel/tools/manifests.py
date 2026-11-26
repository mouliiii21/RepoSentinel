"""Parsing of dependency manifests. Pure functions with no I/O, so they are easy to test.

Each ecosystem writes version ranges its own way. They are translated into PEP 440 specifiers, the
one syntax `packaging` can evaluate. A range that cannot be translated is kept as written, without
a `constraint`, and is simply not compared.
"""

import json
import re
import tomllib
from enum import StrEnum
from pathlib import PurePosixPath
from typing import Any

from packaging.requirements import InvalidRequirement, Requirement
from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion, Version
from pydantic import BaseModel

_REQUIREMENTS_NAME = re.compile(r"(?:.*[-_.])?requirements(?:[-_.].*)?\.txt")
_COMMENT = re.compile(r"(^|\s)#.*$")
_INLINE_OPTION = re.compile(r"\s--?[a-zA-Z][\w-]*(?:[= ]\S+)?")
_EXACT_SEMVER = re.compile(r"=?v?(\d+\.\d+\.\d+(?:[-+][\w.-]+)?)")
_GO_REQUIRE = re.compile(r"^\s*(?:require\s+)?([^\s()]+)\s+(v[^\s]+)\s*(//\s*indirect)?")
_NPM_SOURCES = {
    "git": ("git:", "git+", "github:", "gitlab:", "bitbucket:"),
    "url": ("http:", "https:"),
    "path": ("file:", "link:", "portal:", "./", "../", "/"),
    "workspace": ("workspace:",),
    "alias": ("npm:",),
}


class Ecosystem(StrEnum):
    """Package registries the dependency check knows."""

    PYPI = "PyPI"
    NPM = "npm"
    GO = "Go"
    CARGO = "Cargo"


class DeclaredDependency(BaseModel):
    """One dependency as written in a manifest.

    `specifier` is what the manifest says. `constraint` is the same range as a PEP 440 specifier,
    empty for any version and None if it could not be translated. `pinned` is the one exact version
    that is allowed, if there is one.
    """

    name: str
    specifier: str
    manifest: str
    group: str
    ecosystem: Ecosystem = Ecosystem.PYPI
    constraint: str | None = None
    pinned: str | None = None
    external_source: str | None = None


class ParsedManifest(BaseModel):
    """Dependencies found in one file, plus anything that could not be understood."""

    path: str
    dependencies: list[DeclaredDependency]
    warnings: list[str] = []


def is_dependency_manifest(path: str) -> bool:
    """Whether a repository path is a manifest this module can parse."""
    parsed = PurePosixPath(path)
    name = parsed.name.lower()
    if name in {"pyproject.toml", "package.json", "go.mod", "cargo.toml"}:
        return True
    if _REQUIREMENTS_NAME.fullmatch(name):
        return True
    return name.endswith(".txt") and parsed.parent.name.lower() == "requirements"


def parse_manifest(path: str, text: str) -> ParsedManifest:
    """Parse a manifest, choosing the format from the file name."""
    parsers = {
        "pyproject.toml": _parse_pyproject,
        "package.json": _parse_package_json,
        "go.mod": _parse_go_mod,
        "cargo.toml": _parse_cargo,
    }
    parser = parsers.get(PurePosixPath(path).name.lower(), _parse_requirements)
    return parser(path, text)


def pinned_version(specifier: str) -> str | None:
    """Return the exact version a PEP 440 specifier pins to, or None if it allows a range."""
    for spec in SpecifierSet(specifier):
        if spec.operator in {"==", "==="} and not spec.version.endswith(".*"):
            return spec.version
    return None


def _parse_requirements(path: str, text: str) -> ParsedManifest:
    result = ParsedManifest(path=path, dependencies=[])
    for line in re.sub(r"\\\r?\n", " ", text).splitlines():
        stripped = _COMMENT.sub("", line).strip()
        if not stripped:
            continue
        if stripped.startswith("-") or "://" in stripped.split("@")[0]:
            # Includes such as `-r base.txt` need no handling, because those files match the
            # manifest name pattern and are parsed on their own. Everything else is not on PyPI.
            if not stripped.startswith(("-r", "--requirement", "-c", "--constraint")):
                result.warnings.append(f"{path}: skipped {stripped[:100]!r}")
            continue
        _add_requirement(result, _INLINE_OPTION.sub("", stripped).strip(), group="main")
    return result


def _parse_pyproject(path: str, text: str) -> ParsedManifest:
    result = ParsedManifest(path=path, dependencies=[])
    data = _load_toml(result, text)
    project = _table(data.get("project"))
    for group, requirements in _standard_groups(project, data):
        for requirement in requirements:
            # PEP 735 groups may hold {include-group = ...} tables, whose targets are parsed anyway.
            if isinstance(requirement, str):
                _add_requirement(result, requirement, group)
    _parse_poetry(result, _table(_table(data.get("tool")).get("poetry")))
    return result


def _standard_groups(project: dict[str, Any], data: dict[str, Any]) -> list[tuple[str, list[Any]]]:
    groups: list[tuple[str, list[Any]]] = [("main", _array(project.get("dependencies")))]
    for name, values in _table(project.get("optional-dependencies")).items():
        groups.append((f"extra:{name}", _array(values)))
    for name, values in _table(data.get("dependency-groups")).items():
        groups.append((f"group:{name}", _array(values)))
    return groups


def _parse_poetry(result: ParsedManifest, poetry: dict[str, Any]) -> None:
    tables = [("main", poetry.get("dependencies")), ("group:dev", poetry.get("dev-dependencies"))]
    for name, group in _table(poetry.get("group")).items():
        tables.append((f"group:{name}", _table(group).get("dependencies")))
    for group_name, table in tables:
        for name, constraint in _table(table).items():
            if name.lower() != "python":
                _add_poetry(result, name, constraint, group_name)


def _add_poetry(result: ParsedManifest, name: str, constraint: object, group: str) -> None:
    source = None
    if isinstance(constraint, dict):
        source = next((key for key in ("git", "path", "url") if key in constraint), None)
        constraint = constraint.get("version", "*")
    if not isinstance(constraint, str):
        result.warnings.append(f"{result.path}: skipped {name!r}, unsupported constraint form")
        return
    try:
        specifier = poetry_to_pep440(constraint)
    except (InvalidSpecifier, InvalidVersion):
        result.warnings.append(f"{result.path}: skipped {name!r}, constraint {constraint!r}")
        return
    _add_python(result, name, specifier, group, source)


def _add_requirement(result: ParsedManifest, text: str, group: str) -> None:
    try:
        requirement = Requirement(text)
    except InvalidRequirement:
        result.warnings.append(f"{result.path}: could not parse {text[:100]!r}")
        return
    source = "url" if requirement.url else None
    _add_python(result, requirement.name, str(requirement.specifier), group, source)


def _add_python(
    result: ParsedManifest, name: str, specifier: str, group: str, source: str | None
) -> None:
    result.dependencies.append(
        DeclaredDependency(
            name=canonicalize_name(name),
            specifier=specifier,
            manifest=result.path,
            group=group,
            constraint=specifier,
            pinned=pinned_version(specifier),
            external_source=source,
        )
    )


def _parse_package_json(path: str, text: str) -> ParsedManifest:
    """Read the dependency sections of an npm manifest. Lock files are not read."""
    result = ParsedManifest(path=path, dependencies=[])
    try:
        data = json.loads(text)
    except ValueError as exc:
        result.warnings.append(f"{path}: invalid JSON: {exc}")
        return result
    sections = (
        ("dependencies", "main"),
        ("devDependencies", "dev"),
        ("peerDependencies", "peer"),
        ("optionalDependencies", "optional"),
    )
    for section, group in sections:
        for name, spec in _table(_table(data).get(section)).items():
            if not isinstance(spec, str):
                result.warnings.append(f"{path}: skipped {name!r}, unsupported constraint form")
                continue
            source = next(
                (kind for kind, prefixes in _NPM_SOURCES.items() if spec.startswith(prefixes)),
                None,
            )
            if source is None and "/" in spec:
                source = "git"  # the user/repo shorthand for GitHub
            constraint = None if source else _semver_to_pep440(spec, bare_is_exact=True)
            result.dependencies.append(
                DeclaredDependency(
                    name=name,
                    specifier=spec,
                    manifest=path,
                    group=group,
                    ecosystem=Ecosystem.NPM,
                    constraint=constraint,
                    pinned=_exact(spec) if source is None else None,
                    external_source=source,
                )
            )
    return result


def _parse_cargo(path: str, text: str) -> ParsedManifest:
    """Read every dependency table of a Cargo manifest, including target-specific ones."""
    result = ParsedManifest(path=path, dependencies=[])
    data = _load_toml(result, text)
    tables: list[tuple[str, Any]] = [
        (group, data.get(key))
        for key, group in (
            ("dependencies", "main"),
            ("dev-dependencies", "dev"),
            ("build-dependencies", "build"),
        )
    ]
    tables.append(("workspace", _table(data.get("workspace")).get("dependencies")))
    for target in _table(data.get("target")).values():
        tables.append(("target", _table(target).get("dependencies")))
    for group, table in tables:
        for key, value in _table(table).items():
            _add_crate(result, key, value, group)
    return result


def _add_crate(result: ParsedManifest, key: str, value: object, group: str) -> None:
    source, name, spec = None, key, value
    if isinstance(value, dict):
        if value.get("workspace") is True:
            return  # declared once in the workspace manifest, which is read separately
        source = next((kind for kind in ("git", "path") if kind in value), None)
        name = str(value.get("package", key))
        spec = value.get("version", "*")
    if not isinstance(spec, str):
        result.warnings.append(f"{result.path}: skipped {key!r}, unsupported constraint form")
        return
    result.dependencies.append(
        DeclaredDependency(
            name=name,
            specifier=spec,
            manifest=result.path,
            group=group,
            ecosystem=Ecosystem.CARGO,
            constraint=None if source else _semver_to_pep440(spec, bare_is_exact=False),
            pinned=_exact(spec) if spec.startswith("=") else None,
            external_source=source,
        )
    )


def _parse_go_mod(path: str, text: str) -> ParsedManifest:
    """Read `require` lines. Go records exact versions, so every one of them is pinned."""
    result = ParsedManifest(path=path, dependencies=[])
    in_block = False
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("require ("):
            in_block = True
            continue
        if in_block and line.startswith(")"):
            in_block = False
            continue
        if not (in_block or line.startswith("require ")):
            continue
        match = _GO_REQUIRE.match(line)
        if not match:
            continue
        module, version, indirect = match.groups()
        result.dependencies.append(
            DeclaredDependency(
                name=module,
                specifier=version,
                manifest=path,
                group="indirect" if indirect else "main",
                ecosystem=Ecosystem.GO,
                constraint=None,
                pinned=version,
            )
        )
    return result


def _exact(spec: str) -> str | None:
    """Return the version of an exact npm or Cargo requirement, as the registry spells it."""
    match = _EXACT_SEMVER.fullmatch(spec.strip())
    return match.group(1) if match else None


def _semver_to_pep440(spec: str, *, bare_is_exact: bool) -> str | None:
    """Translate an npm or Cargo range. A bare version is exact in npm and a caret in Cargo."""
    text = spec.strip()
    if text in {"", "*", "x", "X", "latest"}:
        return ""
    if "||" in text or " - " in text:
        return None
    parts = [part for chunk in text.split(",") for part in chunk.split()]
    try:
        converted = [_semver_part(part, bare_is_exact) for part in parts]
        return str(SpecifierSet(",".join(filter(None, converted))))
    except (InvalidSpecifier, InvalidVersion, ValueError, IndexError):
        return None


def _semver_part(part: str, bare_is_exact: bool) -> str:
    if part in {"*", "x", "X"}:
        return ""
    wildcard = re.fullmatch(r"v?(\d+)(?:\.(\d+))?\.[xX*]", part)
    if wildcard:
        return "==" + ".".join(filter(None, wildcard.groups())) + ".*"
    if part.startswith(("^", "~")) and not part.startswith("~="):
        return _poetry_part(part.lstrip("v"))
    if part.startswith("="):
        return f"=={Version(part.lstrip('=v'))}"
    if part.startswith((">", "<")):
        operator = part.rstrip("0123456789.-+abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ")
        return f"{operator}{Version(part[len(operator) :].lstrip('v'))}"
    version = Version(part.lstrip("v"))
    return f"=={version}" if bare_is_exact else f">={version},<{_caret_upper(version)}"


def poetry_to_pep440(constraint: str) -> str:
    """Translate Poetry's caret and tilde operators into standard specifiers."""
    parts = [part.strip() for part in constraint.split(",") if part.strip()]
    return str(SpecifierSet(",".join(filter(None, map(_poetry_part, parts)))))


def _poetry_part(part: str) -> str:
    if part == "*":
        return ""
    if part.startswith("^"):
        base = Version(part[1:].strip())
        return f">={base},<{_caret_upper(base)}"
    if part.startswith("~") and not part.startswith("~="):
        base = Version(part[1:].strip())
        release = base.release
        upper = f"{release[0]}.{release[1] + 1}" if len(release) > 1 else f"{release[0] + 1}"
        return f">={base},<{upper}"
    if part[0].isdigit():
        # A bare version is an exact pin in Poetry, and `1.2.*` is a wildcard.
        return f"=={part}"
    return part


def _caret_upper(base: Version) -> str:
    """Caret allows changes that keep the leftmost non-zero number."""
    release = base.release
    for index, number in enumerate(release):
        if number != 0:
            return ".".join(map(str, (*release[:index], number + 1)))
    return ".".join(map(str, (*release[:-1], release[-1] + 1)))


def _load_toml(result: ParsedManifest, text: str) -> dict[str, Any]:
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        result.warnings.append(f"{result.path}: invalid TOML: {exc}")
        return {}


def _table(value: object) -> dict[str, Any]:
    """Return a table, or an empty one if a hand-edited file has the wrong type here."""
    return value if isinstance(value, dict) else {}


def _array(value: object) -> list[Any]:
    return value if isinstance(value, list) else []
