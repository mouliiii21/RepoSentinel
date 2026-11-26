import pytest
import respx
from conftest import LocalWorkspace
from test_github_repo import META_URL, METADATA

from reposentinel.tools import static_analysis
from reposentinel.tools.analyzers import Analyzer, AnalyzerOutput, Issue, IssueSeverity
from reposentinel.tools.base import ToolError, ToolErrorKind
from reposentinel.tools.static_analysis import (
    StaticAnalysisInput,
    StaticAnalysisTool,
    select_representative,
)

REPO = "https://github.com/acme/widget"


def issue(analyzer=Analyzer.RUFF, rule="F401", severity=IssueSeverity.MEDIUM, file="a.py", line=1):
    return Issue(
        analyzer=analyzer, rule_id=rule, message="m", file=file, line=line, severity=severity
    )


@pytest.fixture
def repo_dir(tmp_path):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "a.py").write_text("x = 1\n", encoding="utf-8")
    return tmp_path


@pytest.fixture
def workspace(repo_dir):
    return LocalWorkspace(repo_dir)


@pytest.fixture
def tool(github, workspace):
    return StaticAnalysisTool(
        github, workspace, max_repo_size_mb=10, analyzer_timeout_s=5, clone_timeout_s=5
    )


@pytest.fixture
def script(monkeypatch):
    """Replace the real analyzers with scripted outcomes, recording which ones ran."""

    def install(outcomes):
        calls = []

        async def fake(analyzer, target, root, neutral_dir, timeout_s):
            calls.append(analyzer)
            outcome = outcomes.get(analyzer, AnalyzerOutput(issues=[]))
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

        monkeypatch.setattr(static_analysis, "run_analyzer", fake)
        return calls

    return install


def metadata(**overrides):
    return respx.get(META_URL).respond(json=METADATA | overrides)


@respx.mock
async def test_partial_failure_keeps_the_other_results(tool, script):
    metadata()
    script(
        {
            Analyzer.RUFF: AnalyzerOutput(issues=[issue()]),
            Analyzer.BANDIT: ToolError(ToolErrorKind.TIMEOUT, "bandit did not finish"),
        }
    )
    result = await tool.invoke(StaticAnalysisInput(repo_url=REPO))
    by_name = {run.analyzer: run for run in result.full.runs}
    assert by_name[Analyzer.RUFF].ok
    assert by_name[Analyzer.BANDIT].error_kind is ToolErrorKind.TIMEOUT
    assert len(result.full.issues) == 1
    assert "bandit: FAILED (timeout)" in result.summary


@respx.mock
@pytest.mark.parametrize(
    ("second", "kind"),
    [
        (ToolErrorKind.TIMEOUT, ToolErrorKind.TIMEOUT),
        (ToolErrorKind.UPSTREAM_ERROR, ToolErrorKind.UPSTREAM_ERROR),
    ],
)
async def test_total_failure_is_an_error(tool, script, second, kind):
    metadata()
    script(
        {
            Analyzer.RUFF: ToolError(ToolErrorKind.TIMEOUT, "slow"),
            Analyzer.RADON: ToolError(second, "bad"),
        }
    )
    with pytest.raises(ToolError) as caught:
        await tool.invoke(StaticAnalysisInput(repo_url=REPO, analyzers=["ruff", "radon"]))
    assert caught.value.kind is kind


@respx.mock
async def test_only_requested_analyzers_run_and_duplicates_collapse(tool, script):
    metadata()
    calls = script({})
    await tool.invoke(StaticAnalysisInput(repo_url=REPO, analyzers=["radon", "radon"]))
    assert calls == [Analyzer.RADON]


@respx.mock
async def test_test_code_is_left_out_unless_requested(tool, script):
    metadata()
    issues = [issue(file="pkg/a.py"), issue(file="tests/test_a.py")]
    script({Analyzer.RUFF: AnalyzerOutput(issues=issues)})
    default = (await tool.invoke(StaticAnalysisInput(repo_url=REPO))).full
    assert [i.file for i in default.issues] == ["pkg/a.py"]
    assert default.test_issues_excluded == 1
    everything = await tool.invoke(StaticAnalysisInput(repo_url=REPO, include_tests=True))
    assert len(everything.full.issues) == 2


@respx.mock
async def test_oversized_repository_is_refused_before_cloning(tool, workspace, script):
    metadata(size=50 * 1024)
    script({})
    with pytest.raises(ToolError) as caught:
        await tool.invoke(StaticAnalysisInput(repo_url=REPO))
    assert caught.value.kind is ToolErrorKind.TOO_LARGE
    assert workspace.checkout_calls == []


@respx.mock
async def test_narrowing_the_path_gets_past_the_size_limit(tool, workspace, script):
    route = metadata(size=50 * 1024)
    script({})
    result = await tool.invoke(StaticAnalysisInput(repo_url=REPO, path="pkg"))
    assert result.full.path == "pkg"
    assert workspace.checkout_calls == ["pkg"]
    assert not route.called


@respx.mock
async def test_a_rate_limited_api_does_not_block_analysis(tool, script):
    respx.get(META_URL).respond(429)
    script({})
    result = await tool.invoke(StaticAnalysisInput(repo_url=REPO))
    assert "size was not checked" in result.summary


@respx.mock
async def test_a_missing_repository_is_reported(tool, script):
    respx.get(META_URL).respond(404, json={"message": "Not Found"})
    script({})
    with pytest.raises(ToolError) as caught:
        await tool.invoke(StaticAnalysisInput(repo_url=REPO))
    assert caught.value.kind is ToolErrorKind.NOT_FOUND


@respx.mock
async def test_a_wrong_path_lists_the_real_directories(tool, script):
    script({})
    with pytest.raises(ToolError) as caught:
        await tool.invoke(StaticAnalysisInput(repo_url=REPO, path="src"))
    assert caught.value.kind is ToolErrorKind.NOT_FOUND
    assert caught.value.details["top_level_directories"] == ["pkg"]


@respx.mock
async def test_a_repository_without_code_only_gets_a_secrets_scan(tool, repo_dir, script):
    metadata()
    (repo_dir / "pkg" / "a.py").unlink()
    (repo_dir / "venv").mkdir()
    (repo_dir / "venv" / "vendored.py").write_text("", encoding="utf-8")
    calls = script({})
    result = await tool.invoke(StaticAnalysisInput(repo_url=REPO))
    assert result.full.source_file_count == 0
    assert calls == [Analyzer.SECRETS]
    assert "0 source files, none in a language the analyzers read" in result.summary
    assert "ruff: skipped, no Python files" in result.summary


@respx.mock
async def test_analyzers_follow_the_languages_of_the_code(tool, repo_dir, script):
    metadata()
    (repo_dir / "pkg" / "a.py").unlink()
    (repo_dir / "web").mkdir()
    (repo_dir / "web" / "app.ts").write_text("", encoding="utf-8")
    (repo_dir / "web" / "server.go").write_text("", encoding="utf-8")
    calls = script({Analyzer.LIZARD: AnalyzerOutput(issues=[issue(Analyzer.LIZARD, "CC-D")])})
    result = await tool.invoke(StaticAnalysisInput(repo_url=REPO))
    assert set(calls) == {Analyzer.LIZARD, Analyzer.SECRETS}
    assert result.full.languages == {"TypeScript": 1, "Go": 1}
    assert "2 source files (TypeScript 1, Go 1)" in result.summary
    assert "lizard:CC-D" in result.summary


async def test_a_skipped_analyzer_is_not_a_failure(tool, script):
    script({})
    result = await tool.invoke(StaticAnalysisInput(repo_url=REPO, path="pkg", analyzers=["lizard"]))
    assert result.full.runs[0].skipped == "no source files in a language other than Python"
    assert "No analyzer applied" in result.summary


def test_the_sample_caps_each_rule():
    noisy = [issue(line=n) for n in range(50)]
    assert len(select_representative(noisy)) == 3


def test_the_sample_keeps_low_severity_security_next_to_many_medium_lint_issues():
    lint = [issue(rule=f"F{n}", line=n) for n in range(100)]
    security = [issue(Analyzer.BANDIT, "B101", IssueSeverity.LOW)]
    sample = select_representative(lint + security)
    assert len(sample) == 20
    assert any(i.analyzer is Analyzer.BANDIT for i in sample)


def test_the_sample_lists_the_most_severe_first():
    mixed = [
        issue(severity=IssueSeverity.LOW, rule="A"),
        issue(Analyzer.BANDIT, "B602", IssueSeverity.HIGH),
        issue(rule="B"),
    ]
    assert [i.severity.value for i in select_representative(mixed)] == ["high", "medium", "low"]
