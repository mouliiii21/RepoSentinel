import json
from urllib.parse import quote

import httpx
import pytest
import respx
from conftest import LocalWorkspace

from reposentinel.tools.base import ToolError, ToolErrorKind
from reposentinel.tools.dependency_check import (
    DependencyCheckInput,
    DependencyCheckTool,
    DependencyFlag,
    DepsDevClient,
    PyPIClient,
)

REPO = "https://github.com/acme/widget"
TREE_URL = "https://api.github.com/repos/acme/widget/git/trees/HEAD?recursive=1"
RAW_URL = "https://raw.githubusercontent.com/acme/widget/HEAD/"
DEPS_DEV = "https://api.deps.dev/v3/systems"


def no_advisories():
    """Answer every advisory lookup with none. respx keeps one route per pattern."""
    return respx.get(url__startswith=DEPS_DEV, url__regex=r"/versions/").respond(
        json={"advisoryKeys": []}
    )


def advisories(system, name, version, ids):
    """Mock the advisories of one version. Call before any catch-all route."""
    url = f"{DEPS_DEV}/{system}/packages/{quote(name, safe='')}/versions/{quote(version, safe='')}"
    return respx.get(url).respond(json={"advisoryKeys": [{"id": item} for item in ids]})


def deps_dev(system, name, versions, latest, deprecated=()):
    """Mock one package on deps.dev."""
    body = {
        "versions": [
            {
                "versionKey": {"version": version},
                "isDefault": version == latest,
                "isDeprecated": version in deprecated,
                "deprecatedReason": "use the new name" if version in deprecated else "",
            }
            for version in versions
        ]
    }
    return respx.get(f"{DEPS_DEV}/{system}/packages/{quote(name, safe='')}").respond(json=body)


def pypi(name, versions, yanked=(), reason=None):
    """Mock one PyPI package. Versions in `yanked` have all of their files yanked."""
    no_advisories()
    releases = {
        v: [{"yanked": v in yanked, "yanked_reason": reason if v in yanked else None}]
        for v in versions
    }
    body = {"info": {"version": versions[-1]}, "releases": releases}
    return respx.get(f"https://pypi.org/pypi/{name}/json").respond(json=body)


def make_tool(github, http, workspace, max_packages=50):
    return DependencyCheckTool(
        github,
        workspace,
        PyPIClient(http, 4),
        DepsDevClient(http, 4),
        max_packages=max_packages,
        timeout_s=5,
    )


@pytest.fixture
def project(tmp_path):
    return tmp_path


@pytest.fixture
def tool(github, http, project):
    return make_tool(github, http, LocalWorkspace(project, already_cloned=True))


async def check(tool, project, requirements, **kwargs):
    (project / "requirements.txt").write_text(requirements, encoding="utf-8")
    result = await tool.invoke(DependencyCheckInput(repo_url=REPO, **kwargs))
    return {dep.name: dep for dep in result.full.dependencies}, result


@respx.mock
async def test_version_comparison(tool, project):
    pypi("old", ["1.9", "1.10"])
    pypi("current", ["2.0"])
    pypi("ranged", ["1.0", "2.0"])
    pypi("capped", ["1.0", "2.0"])
    pypi("loose", ["1.0"])
    deps, _ = await check(tool, project, "old==1.9\ncurrent==2.0.0\nranged>=1\ncapped<2\nloose\n")
    assert deps["old"].flags == [DependencyFlag.OUTDATED]
    assert deps["old"].latest_version == "1.10"  # numeric, not alphabetical
    assert deps["current"].flags == []  # 2.0.0 and 2.0 are the same version
    assert deps["ranged"].flags == []
    assert deps["capped"].flags == [DependencyFlag.LATEST_EXCLUDED]
    assert deps["loose"].flags == [DependencyFlag.UNPINNED]


@respx.mock
async def test_yanked_pin_is_flagged_with_the_reason(tool, project):
    pypi("bad", ["1.0", "1.1", "1.2"], yanked=["1.1"], reason="CVE in parser")
    deps, result = await check(tool, project, "bad==1.1")
    assert deps["bad"].flags == [DependencyFlag.YANKED, DependencyFlag.OUTDATED]
    assert deps["bad"].note == "CVE in parser"
    assert "CVE in parser" in result.summary


@respx.mock
async def test_latest_ignores_yanked_and_prereleases(tool, project):
    pypi("pkg", ["1.0", "2.0", "3.0rc1"], yanked=["2.0"])
    deps, _ = await check(tool, project, "pkg==1.0")
    assert deps["pkg"].latest_version == "1.0"
    assert deps["pkg"].flags == []


@respx.mock
async def test_missing_package_and_missing_version(tool, project):
    respx.get("https://pypi.org/pypi/ghost/json").respond(404)
    pypi("real", ["1.0"])
    deps, _ = await check(tool, project, "ghost==1.0\nreal==9.9")
    assert deps["ghost"].flags == [DependencyFlag.NOT_FOUND]
    assert deps["real"].flags == [DependencyFlag.VERSION_NOT_FOUND]


@respx.mock
async def test_one_failed_lookup_does_not_hide_the_others(tool, project):
    pypi("good", ["1.0"])
    respx.get("https://pypi.org/pypi/slow/json").mock(side_effect=httpx.ReadTimeout("slow"))
    respx.get("https://pypi.org/pypi/odd/json").respond(json=["unexpected"])
    deps, _ = await check(tool, project, "good==1.0\nslow==1.0\nodd==1.0")
    assert deps["good"].flags == []
    assert deps["slow"].flags == [DependencyFlag.LOOKUP_FAILED]
    assert deps["odd"].flags == [DependencyFlag.LOOKUP_FAILED]


@respx.mock
async def test_total_lookup_failure_is_an_error(tool, project):
    respx.get(url__startswith="https://pypi.org/").respond(503)
    with pytest.raises(ToolError) as caught:
        await check(tool, project, "a==1\nb==2")
    assert caught.value.kind is ToolErrorKind.UPSTREAM_ERROR


@respx.mock
async def test_external_sources_are_not_looked_up(tool, project):
    deps, _ = await check(tool, project, "private @ https://example.com/private.whl")
    assert deps["private"].flags == [DependencyFlag.EXTERNAL_SOURCE]


@respx.mock
async def test_package_limit_is_reported(github, http, project):
    tool = make_tool(github, http, LocalWorkspace(project, already_cloned=True), max_packages=1)
    pypi("a", ["1.0"])
    deps, result = await check(tool, project, "a==1.0\nb==1.0\nc==1.0")
    assert list(deps) == ["a"]
    assert result.full.packages_skipped == 2
    assert "2 packages were not checked" in result.summary


@respx.mock
async def test_each_package_is_looked_up_once(tool, project):
    route = pypi("a", ["1.0"])
    (project / "requirements-dev.txt").write_text("A==1.0", encoding="utf-8")
    _, result = await check(tool, project, "a==1.0")
    assert len(result.full.dependencies) == 2
    assert route.call_count == 1


async def test_no_manifest_is_a_result_and_not_an_error(tool, project):
    (project / "setup.py").write_text("", encoding="utf-8")
    result = await tool.invoke(DependencyCheckInput(repo_url=REPO))
    assert result.full.manifests == []
    assert "no supported dependency manifest found" in result.summary
    assert "setup.py" in result.summary


@respx.mock
async def test_fixture_and_vendored_manifests_are_left_out(tool, project):
    for directory in ("tests/data", "node_modules/x"):
        (project / directory).mkdir(parents=True)
        (project / directory / "requirements.txt").write_text("junk", encoding="utf-8")
    pypi("a", ["1.0"])
    deps, _ = await check(tool, project, "a==1.0")
    assert list(deps) == ["a"]


async def test_requested_manifest_must_exist_and_be_supported(tool, project):
    (project / "requirements.txt").write_text("", encoding="utf-8")
    for path, kind in [
        ("requirements-x.txt", ToolErrorKind.NOT_FOUND),
        ("setup.py", ToolErrorKind.INVALID_INPUT),
        ("pom.xml", ToolErrorKind.INVALID_INPUT),
    ]:
        with pytest.raises(ToolError) as caught:
            await tool.invoke(DependencyCheckInput(repo_url=REPO, manifest_paths=[path]))
        assert caught.value.kind is kind


@respx.mock
async def test_known_vulnerabilities_of_an_exact_version(tool, project):
    advisories("pypi", "old", "1.0", ["GHSA-1", "GHSA-2", "GHSA-3", "GHSA-4", "PYSEC-5"])
    pypi("old", ["1.0", "2.0"])
    pypi("ranged", ["1.0"])
    deps, result = await check(tool, project, "old==1.0\nranged>=1.0")
    assert deps["old"].flags == [DependencyFlag.KNOWN_VULNERABILITIES, DependencyFlag.OUTDATED]
    assert deps["old"].advisories == ["GHSA-1", "GHSA-2", "GHSA-3", "GHSA-4", "PYSEC-5"]
    assert "advisories GHSA-1, GHSA-2, GHSA-3, GHSA-4 and 1 more" in deps["old"].note
    assert deps["ranged"].advisories == [], "the installed version of a range is not known"
    assert "known_vulnerabilities 1" in result.summary


@respx.mock
async def test_an_unanswered_advisory_lookup_is_not_a_finding(tool, project):
    respx.get(url__startswith=DEPS_DEV).respond(503)
    pypi("a", ["1.0"])
    deps, _ = await check(tool, project, "a==1.0")
    assert deps["a"].flags == []


@respx.mock
async def test_npm_packages(tool, project):
    advisories("npm", "lodash", "4.17.20", ["GHSA-35jh-r3h4-6jhm"])
    no_advisories()
    deps_dev("npm", "lodash", ["4.17.20", "4.17.21"], latest="4.17.21")
    deps_dev("npm", "@types/node", ["20.1.0", "22.0.0"], latest="22.0.0")
    deps_dev("npm", "request", ["2.88.2"], latest="2.88.2", deprecated=["2.88.2"])
    manifest = {
        "dependencies": {
            "lodash": "4.17.20",
            "@types/node": "^20.1.0",
            "request": "2.88.2",
            "mine": "workspace:*",
            "fork": "github:someone/fork",
        }
    }
    (project / "package.json").write_text(json.dumps(manifest), encoding="utf-8")
    result = await tool.invoke(DependencyCheckInput(repo_url=REPO))
    deps = {dep.name: dep for dep in result.full.dependencies}
    assert deps["lodash"].flags == [
        DependencyFlag.KNOWN_VULNERABILITIES,
        DependencyFlag.OUTDATED,
    ]
    assert deps["@types/node"].flags == [DependencyFlag.LATEST_EXCLUDED]
    assert deps["request"].flags == [DependencyFlag.DEPRECATED]
    assert deps["request"].note == "use the new name"
    assert deps["mine"].flags == [], "a package of this repository is not a concern"
    assert deps["fork"].flags == [DependencyFlag.EXTERNAL_SOURCE]
    assert "npm lodash 4.17.20 [known_vulnerabilities, outdated]" in result.summary


@respx.mock
async def test_go_and_cargo_packages(tool, project):
    no_advisories()
    deps_dev("go", "github.com/spf13/cobra", ["v1.8.0", "v1.10.2"], latest="v1.10.2")
    deps_dev("cargo", "serde", ["1.0.0", "1.0.229"], latest="1.0.229")
    respx.get(f"{DEPS_DEV}/cargo/packages/ghost-crate").respond(404)
    (project / "go.mod").write_text(
        "module x\n\nrequire github.com/spf13/cobra v1.8.0\n", encoding="utf-8"
    )
    (project / "Cargo.toml").write_text(
        '[dependencies]\nserde = "1.0"\nghost-crate = "=0.1.0"\n', encoding="utf-8"
    )
    result = await tool.invoke(DependencyCheckInput(repo_url=REPO))
    deps = {dep.name: dep for dep in result.full.dependencies}
    assert deps["github.com/spf13/cobra"].flags == [DependencyFlag.OUTDATED]
    assert deps["github.com/spf13/cobra"].latest_version == "v1.10.2"
    assert deps["serde"].flags == [], "1.0 allows 1.0.229 in Cargo"
    assert deps["ghost-crate"].flags == [DependencyFlag.NOT_FOUND]


@respx.mock
async def test_without_a_clone_manifests_come_from_github(github, http, project):
    tool = make_tool(github, http, LocalWorkspace(project))
    tree = [{"path": "pyproject.toml", "type": "blob", "size": 1}]
    respx.get(TREE_URL).respond(json={"tree": tree})
    respx.get(RAW_URL + "pyproject.toml").respond(text='[project]\ndependencies = ["a==1.0"]')
    pypi("a", ["1.0", "1.1"])
    result = await tool.invoke(DependencyCheckInput(repo_url=REPO))
    assert result.full.dependencies[0].flags == [DependencyFlag.OUTDATED]
