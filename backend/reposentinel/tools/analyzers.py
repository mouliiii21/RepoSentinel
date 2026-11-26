"""Runs the static analyzers and normalises their output into one `Issue` model.

ruff, radon and bandit read Python. lizard measures complexity in about thirty other languages, and
detect-secrets looks for credentials in any text file.

The audited repository is untrusted. Analyzers only parse it, but they also read configuration from
the directory they run in or scan, and `python -m` puts the working directory on the import path.
Three rules close those holes:

1. Every analyzer runs with `python -P`, so nothing is imported from the repository. All but
   detect-secrets also run from an empty directory. detect-secrets only scans files below its
   working directory, so it runs in the clone. It reads no configuration of its own there.
2. Repository-owned configuration files are ignored. Otherwise a `.bandit` file could silence
   rules, or crash bandit outright with an `output` key, and a ruff or radon config could exclude
   every file.
3. Inline `noqa` and `nosec` comments are still honoured, because they are a visible decision by the
   author about one line and not a blanket setting.
"""

import csv
import io
import json
import os
import re
import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path, PurePosixPath
from typing import Any

from pydantic import BaseModel

from reposentinel.tools.base import ToolError, ToolErrorKind
from reposentinel.tools.languages import generated_patterns
from reposentinel.tools.process import run_process

# Rules that point at likely bugs or poor error handling. Pure formatting rules are left out, since
# they would drown the report. Security rules (S) are left out because bandit covers them.
RUFF_RULES = "E4,E7,E9,F,W6,B,BLE,PLE,PLW,ASYNC,C4,SIM"
# Newest syntax ruff understands, so that modern code is not reported as a syntax error.
RUFF_TARGET = "py314"
RADON_MIN_RANK = "C"
# Functions with a cyclomatic complexity above this are reported, the same as radon's rank C.
COMPLEXITY_THRESHOLD = 10
# Secret detectors that mostly find hashes, ids and addresses rather than credentials.
NOISY_SECRET_PLUGINS = ("Base64HighEntropyString", "HexHighEntropyString", "IPPublicDetector")

_SKIP_DIRS = (
    "node_modules",
    "vendor",
    "third_party",
    "thirdparty",
    "external",
    "extern",
    "bower_components",
    "Pods",
    "venv",
    ".venv",
    "env",
    "build",
    "dist",
    "target",
    "site-packages",
)
_SECRETS_EXCLUDE = (
    r"(^|[\\/])(\.git|" + "|".join(re.escape(name) for name in _SKIP_DIRS) + r")([\\/]|$)"
    r"|\.(lock|svg|map|min\.js)$|(^|[\\/])(package-lock\.json|go\.sum)$"
)


class Analyzer(StrEnum):
    """Available static analyzers."""

    RUFF = "ruff"
    RADON = "radon"
    BANDIT = "bandit"
    LIZARD = "lizard"
    SECRETS = "secrets"


PYTHON_ANALYZERS = frozenset({Analyzer.RUFF, Analyzer.RADON, Analyzer.BANDIT})


class IssueSeverity(StrEnum):
    """Severity as reported by the analyzer, not a judgement about impact on the project."""

    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class Issue(BaseModel):
    """One problem, in the same shape whichever analyzer found it."""

    analyzer: Analyzer
    rule_id: str
    message: str
    file: str
    line: int
    severity: IssueSeverity
    confidence: str | None = None


class AnalyzerOutput(BaseModel):
    """Issues from one analyzer, plus files it could not process."""

    issues: list[Issue]
    warnings: list[str] = []


@dataclass(frozen=True)
class _Spec:
    module: str
    arguments: Callable[[Path, Path], list[str]]
    parse: Callable[[bytes, Path, Path], AnalyzerOutput]
    ok_codes: frozenset[int] = frozenset({0})
    runs_in_target: bool = False


async def run_analyzer(
    analyzer: Analyzer, target: Path, root: Path, neutral_dir: Path, timeout_s: float
) -> AnalyzerOutput:
    """Run one analyzer on `target` and report paths relative to `root`."""
    spec = _SPECS[analyzer]
    result = await run_process(
        [sys.executable, "-P", "-m", spec.module, *spec.arguments(target, neutral_dir)],
        cwd=target if spec.runs_in_target else neutral_dir,
        timeout_s=timeout_s,
        label=analyzer.value,
        env=_clean_env(),
    )
    if result.returncode not in spec.ok_codes:
        raise ToolError(
            ToolErrorKind.UPSTREAM_ERROR,
            f"{analyzer} exited with code {result.returncode}: {result.stderr[-300:]}",
        )
    try:
        return spec.parse(result.stdout, target, root)
    except (ValueError, KeyError, TypeError, AttributeError, IndexError) as exc:
        raise ToolError(
            ToolErrorKind.UPSTREAM_ERROR, f"{analyzer} produced output that could not be parsed"
        ) from exc


def _clean_env() -> dict[str, str]:
    """Drop variables that would change how the analyzers import or configure themselves."""
    blocked = {"PYTHONPATH", "PYTHONSTARTUP", "PYTHONHOME", "RADONCFG", "RUFF_CONFIG"}
    env = {key: value for key, value in os.environ.items() if key.upper() not in blocked}
    # The analyzers must decode source as UTF-8 on Windows too.
    return env | {"PYTHONUTF8": "1"}


def _ruff_arguments(target: Path, neutral_dir: Path) -> list[str]:
    return [
        "check",
        "--isolated",
        "--no-cache",
        "--no-respect-gitignore",
        "--exit-zero",
        "--output-format=json",
        f"--select={RUFF_RULES}",
        f"--target-version={RUFF_TARGET}",
        "--extend-exclude=*.ipynb",
        str(target),
    ]


def _radon_arguments(target: Path, neutral_dir: Path) -> list[str]:
    ignored = ",".join(_SKIP_DIRS)
    return ["cc", "-j", "-s", "-n", RADON_MIN_RANK, "-i", ignored, str(target)]


def _bandit_arguments(target: Path, neutral_dir: Path) -> list[str]:
    ini = neutral_dir / "bandit.ini"
    ini.write_text("[bandit]\n", encoding="utf-8")
    excluded = ",".join(f"*/{name}/*" for name in _SKIP_DIRS)
    return ["-r", "-f", "json", "-q", "--ini", str(ini), "-x", excluded, str(target)]


def _lizard_arguments(target: Path, neutral_dir: Path) -> list[str]:
    """Measure every language but Python, which radon covers in more detail.

    `--no-gitignore` matters: a repository could otherwise hide all of its code from lizard.
    """
    excluded = [f"*/{name}/*" for name in _SKIP_DIRS] + ["*.py", *generated_patterns()]
    exclusions = [part for pattern in excluded for part in ("-x", pattern)]
    return ["--csv", "--no-gitignore", *exclusions, str(target)]


def _secrets_arguments(target: Path, neutral_dir: Path) -> list[str]:
    disabled = [part for name in NOISY_SECRET_PLUGINS for part in ("--disable-plugin", name)]
    return ["scan", "--all-files", "--exclude-files", _SECRETS_EXCLUDE, *disabled, "."]


def parse_ruff(stdout: bytes, base: Path, root: Path) -> AnalyzerOutput:
    """Normalise `ruff check --output-format json`."""
    issues = [
        Issue(
            analyzer=Analyzer.RUFF,
            rule_id=item["code"] or "invalid-syntax",
            message=item["message"],
            file=_relative(item["filename"], base, root),
            line=item["location"]["row"],
            severity=_ruff_severity(item["code"]),
        )
        for item in _json(stdout) or []
    ]
    return AnalyzerOutput(issues=issues)


def _ruff_severity(code: str | None) -> IssueSeverity:
    """Ruff has no severity levels, so map rule families onto the shared scale."""
    if code is None or code == "invalid-syntax" or code.startswith(("E9", "F82", "PLE")):
        return IssueSeverity.HIGH
    if code.startswith(("F", "B", "PLW", "ASYNC")):
        return IssueSeverity.MEDIUM
    return IssueSeverity.LOW


_RANK_SEVERITY = {
    "C": IssueSeverity.LOW,
    "D": IssueSeverity.MEDIUM,
    "E": IssueSeverity.HIGH,
    "F": IssueSeverity.HIGH,
}


def parse_radon(stdout: bytes, base: Path, root: Path) -> AnalyzerOutput:
    """Normalise `radon cc -j`. Classes are skipped, since radon also lists each method."""
    issues: list[Issue] = []
    warnings: list[str] = []
    for filename, blocks in (_json(stdout) or {}).items():
        path = _relative(filename, base, root)
        if isinstance(blocks, dict):
            warnings.append(f"radon could not parse {path}: {blocks.get('error', 'unknown error')}")
            continue
        issues += [_radon_issue(block, path) for block in blocks if block["type"] != "class"]
    return AnalyzerOutput(issues=issues, warnings=warnings)


def _radon_issue(block: dict[str, Any], path: str) -> Issue:
    name = f"{block['classname']}.{block['name']}" if block.get("classname") else block["name"]
    return Issue(
        analyzer=Analyzer.RADON,
        rule_id=f"CC-{block['rank']}",
        message=f"{block['type']} {name} has cyclomatic complexity {block['complexity']}",
        file=path,
        line=block["lineno"],
        severity=_RANK_SEVERITY[block["rank"]],
    )


def parse_bandit(stdout: bytes, base: Path, root: Path) -> AnalyzerOutput:
    """Normalise `bandit -f json`."""
    data = _json(stdout) or {}
    issues = [
        Issue(
            analyzer=Analyzer.BANDIT,
            rule_id=item["test_id"],
            message=item["issue_text"],
            file=_relative(item["filename"], base, root),
            line=item["line_number"],
            severity=_bandit_severity(item["issue_severity"]),
            confidence=item["issue_confidence"].lower(),
        )
        for item in data.get("results", [])
    ]
    warnings = [
        f"bandit could not parse {_relative(error['filename'], base, root)}: {error['reason']}"
        for error in data.get("errors", [])
    ]
    return AnalyzerOutput(issues=issues, warnings=warnings)


def _bandit_severity(value: str) -> IssueSeverity:
    """Bandit can report UNDEFINED, which is treated as low rather than dropped."""
    lowered = value.lower()
    return IssueSeverity(lowered) if lowered in set(IssueSeverity) else IssueSeverity.LOW


def parse_lizard(stdout: bytes, base: Path, root: Path) -> AnalyzerOutput:
    """Normalise `lizard --csv`, keeping functions above the complexity threshold.

    The columns are: lines, complexity, tokens, parameters, length, location, file, function,
    signature, first line and last line.
    """
    issues = []
    for row in csv.reader(io.StringIO(stdout.decode("utf-8", errors="replace"))):
        if not row:
            continue
        complexity, file, function, first_line = int(row[1]), row[6], row[7], int(row[9])
        if complexity <= COMPLEXITY_THRESHOLD:
            continue
        rank = _complexity_rank(complexity)
        issues.append(
            Issue(
                analyzer=Analyzer.LIZARD,
                rule_id=f"CC-{rank}",
                message=f"function {function} has cyclomatic complexity {complexity}",
                file=_relative(file, base, root),
                line=first_line,
                severity=_RANK_SEVERITY[rank],
            )
        )
    return AnalyzerOutput(issues=issues)


def _complexity_rank(complexity: int) -> str:
    """Use radon's ranks, so complexity reads the same in every language."""
    for rank, limit in (("C", 20), ("D", 30), ("E", 40)):
        if complexity <= limit:
            return rank
    return "F"


_LOOSE_SECRETS = {"Secret Keyword", "Basic Auth Credentials", "JSON Web Token"}


def parse_secrets(stdout: bytes, base: Path, root: Path) -> AnalyzerOutput:
    """Normalise `detect-secrets scan`.

    detect-secrets reports a hash of each secret, never the secret, and the message keeps it that
    way. A detector for a specific credential format is rated high. A match on a word such as
    `password` is rated medium, because it is often a placeholder.
    """
    issues = [
        Issue(
            analyzer=Analyzer.SECRETS,
            rule_id=item["type"].replace(" ", "-").lower(),
            message=f"Possible {item['type']} in the source. The value is not shown.",
            file=_relative(filename, base, root),
            line=item["line_number"],
            severity=IssueSeverity.MEDIUM if item["type"] in _LOOSE_SECRETS else IssueSeverity.HIGH,
        )
        for filename, items in (_json(stdout) or {}).get("results", {}).items()
        for item in items
    ]
    return AnalyzerOutput(issues=issues)


def _json(stdout: bytes) -> Any:  # noqa: ANN401
    return json.loads(stdout or b"null")


def _relative(filename: str, base: Path, root: Path) -> str:
    """Make a path repository-relative with forward slashes, whatever the platform.

    Most analyzers print absolute paths. detect-secrets prints them relative to where it ran.
    """
    path = Path(filename)
    if not path.is_absolute():
        path = base / path
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        # Clones are already resolved, but analyzers may spell the same path differently.
        try:
            return path.resolve().relative_to(root).as_posix()
        except ValueError:
            return path.as_posix()


_TEST_DIRECTORIES = {"test", "tests", "testing", "__tests__", "spec", "specs", "testdata"}


def is_test_path(path: str) -> bool:
    """Whether a repository-relative path looks like test code, in any common convention."""
    parsed = PurePosixPath(path)
    name, stem = parsed.name, parsed.stem
    return (
        any(part in _TEST_DIRECTORIES for part in parsed.parts[:-1])
        or name.startswith("test_")
        or name in {"conftest.py", "tests.py"}
        or stem.endswith(("_test", "Test", "Tests"))
        or ".test." in name
        or ".spec." in name
    )


def is_skipped_path(parts: Iterable[str]) -> bool:
    """Whether a path lies in a directory of vendored or generated code."""
    return any(part in _SKIP_DIRS for part in parts)


_SPECS: dict[Analyzer, _Spec] = {
    Analyzer.RUFF: _Spec("ruff", _ruff_arguments, parse_ruff),
    Analyzer.RADON: _Spec("radon", _radon_arguments, parse_radon),
    # Bandit exits with 1 when it finds something, which is a success here.
    Analyzer.BANDIT: _Spec("bandit", _bandit_arguments, parse_bandit, frozenset({0, 1})),
    Analyzer.LIZARD: _Spec("lizard", _lizard_arguments, parse_lizard, frozenset({0, 1})),
    Analyzer.SECRETS: _Spec(
        "detect_secrets", _secrets_arguments, parse_secrets, runs_in_target=True
    ),
}
