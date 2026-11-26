import time

import httpx
import pytest
import respx
from pydantic import ValidationError

from reposentinel.tools.base import ToolError, ToolErrorKind
from reposentinel.tools.github_client import GitHubClient, RepoTree, TreeEntry
from reposentinel.tools.github_repo import (
    GitHubRepoInput,
    GitHubRepoTool,
    _summarize_tree,
    digest_tree,
)

REPO = "https://github.com/acme/widget"
META_URL = "https://api.github.com/repos/acme/widget"
TREE_URL = "https://api.github.com/repos/acme/widget/git/trees/HEAD?recursive=1"
RAW_URL = "https://raw.githubusercontent.com/acme/widget/HEAD/"

METADATA = {
    "full_name": "acme/widget",
    "description": None,
    "default_branch": "trunk",
    "size": 2048,
    "language": "Python",
    "stargazers_count": 7,
    "open_issues_count": 1,
    "pushed_at": "2026-01-01T00:00:00Z",
    "archived": True,
    "license": None,
}


@pytest.fixture
def tool(github):
    return GitHubRepoTool(github, max_file_kb=1, timeout_s=5)


def call(action, **extra):
    return GitHubRepoInput(action=action, repo_url=REPO, **extra)


@respx.mock
async def test_metadata_is_parsed_and_rate_limit_surfaced(tool):
    headers = {"x-ratelimit-limit": "60", "x-ratelimit-remaining": "41"}
    respx.get(META_URL).respond(json=METADATA, headers=headers)
    result = await tool.invoke(call("get_metadata"))
    assert result.full.metadata.default_branch == "trunk"
    assert result.full.metadata.archived is True
    assert result.full.rate_limit.remaining == 41
    assert "41 of 60" in result.summary


@respx.mock
async def test_successes_are_cached_but_failures_are_not(tool):
    route = respx.get(META_URL)
    route.side_effect = [
        httpx.Response(500, json={"message": "boom"}),
        httpx.Response(200, json=METADATA),
    ]
    with pytest.raises(ToolError):
        await tool.invoke(call("get_metadata"))
    await tool.invoke(call("get_metadata"))
    await tool.invoke(call("get_metadata"))
    assert route.call_count == 2


@respx.mock
@pytest.mark.parametrize(
    ("response", "kind"),
    [
        (httpx.Response(404, json={"message": "Not Found"}), ToolErrorKind.NOT_FOUND),
        (httpx.Response(409, json={"message": "Repository is empty"}), ToolErrorKind.NOT_FOUND),
        (httpx.Response(429), ToolErrorKind.RATE_LIMITED),
        (
            httpx.Response(403, headers={"x-ratelimit-remaining": "0"}, json={"message": "no"}),
            ToolErrorKind.RATE_LIMITED,
        ),
        (
            httpx.Response(403, json={"message": "You have exceeded a secondary rate limit"}),
            ToolErrorKind.RATE_LIMITED,
        ),
        (httpx.Response(403, json={"message": "access blocked"}), ToolErrorKind.UPSTREAM_ERROR),
        (httpx.Response(401, json={"message": "Bad credentials"}), ToolErrorKind.UPSTREAM_ERROR),
        (httpx.Response(502, text="<html>"), ToolErrorKind.UPSTREAM_ERROR),
        (httpx.Response(200, text="not json"), ToolErrorKind.UPSTREAM_ERROR),
    ],
)
async def test_http_statuses_map_to_typed_errors(tool, response, kind):
    respx.get(META_URL).mock(return_value=response)
    with pytest.raises(ToolError) as caught:
        await tool.invoke(call("get_metadata"))
    assert caught.value.kind is kind


@respx.mock
@pytest.mark.parametrize(
    ("exception", "kind"),
    [
        (httpx.ReadTimeout("slow"), ToolErrorKind.TIMEOUT),
        (httpx.ConnectError("dns"), ToolErrorKind.UPSTREAM_ERROR),
    ],
)
async def test_network_failures_map_to_typed_errors(tool, exception, kind):
    respx.get(META_URL).mock(side_effect=exception)
    with pytest.raises(ToolError) as caught:
        await tool.invoke(call("get_metadata"))
    assert caught.value.kind is kind


@respx.mock
async def test_rate_limit_error_says_how_long_to_wait(tool):
    headers = {"x-ratelimit-remaining": "0", "x-ratelimit-reset": str(int(time.time()) + 120)}
    respx.get(META_URL).respond(403, headers=headers, json={"message": "API rate limit exceeded"})
    with pytest.raises(ToolError) as caught:
        await tool.invoke(call("get_metadata"))
    assert 115 <= caught.value.details["retry_after_s"] <= 120


@respx.mock
async def test_token_goes_to_the_api_but_never_to_the_raw_host(http):
    tool = GitHubRepoTool(GitHubClient(http, "secret-token"), max_file_kb=1, timeout_s=5)
    api = respx.get(META_URL).respond(json=METADATA)
    raw = respx.get(RAW_URL + "a.py").respond(text="x = 1")
    await tool.invoke(call("get_metadata"))
    await tool.invoke(call("read_file", path="a.py"))
    assert api.calls.last.request.headers["authorization"] == "Bearer secret-token"
    assert "authorization" not in raw.calls.last.request.headers


@respx.mock
async def test_list_tree_counts_files(tool):
    tree = [
        {"path": "src", "type": "tree"},
        {"path": "src/a.py", "type": "blob", "size": 10},
        {"path": "README.md", "type": "blob", "size": 5},
    ]
    respx.get(TREE_URL).respond(json={"tree": tree, "truncated": False})
    result = await tool.invoke(call("list_tree"))
    assert (result.full.tree.file_count, result.full.tree.source_file_count) == (2, 1)


def test_digest_reports_planning_facts():
    paths = [
        "pkg/a.py",
        "pkg/sub/b.py",
        "tests/test_a.py",
        "setup.py",
        "requirements-dev.txt",
        ".github/workflows/ci.yml",
        "docs/notes.txt",
    ]
    info = digest_tree(RepoTree([TreeEntry(path=p, size=1) for p in paths], truncated=False))
    assert {d.path: d.source_files for d in info.top_level_source} == {"pkg": 2, "tests": 1, ".": 1}
    assert info.has_tests and info.has_ci
    assert "requirements-dev.txt" in info.notable_files
    assert "docs/notes.txt" not in info.notable_files


def test_digest_counts_every_language_and_leaves_out_vendored_and_generated_code():
    entries = [
        ("src/app.ts", 4096),
        ("src/app.test.ts", 1024),
        ("src/legacy.js", 2048),
        ("dist/bundle.min.js", 9999),
        ("node_modules/lib/index.js", 9999),
        ("cmd/main.go", 1024),
        ("package.json", 10),
        ("go.mod", 10),
        ("Dockerfile", 10),
        ("README.md", 10),
    ]
    tree = RepoTree([TreeEntry(path=path, size=size) for path, size in entries], truncated=False)
    info = digest_tree(tree)
    assert [(s.language, s.files, s.kb) for s in info.languages] == [
        ("TypeScript", 2, 5),
        ("JavaScript", 1, 2),
        ("Go", 1, 1),
    ]
    assert info.source_file_count == 4
    assert info.has_tests
    assert {"package.json", "go.mod", "Dockerfile"} <= set(info.notable_files)


def test_digest_of_a_repository_without_code():
    tree = RepoTree([TreeEntry(path="README.md", size=9)], truncated=False)
    info = digest_tree(tree)
    assert info.source_file_count == 0
    assert info.languages == []
    assert "no source code in a known language" in _summarize_tree("a/b", info)


@respx.mock
async def test_read_file_returns_the_requested_lines(tool):
    respx.get(RAW_URL + "a.py").respond(text="one\ntwo\nthree\nfour\n")
    file = (await tool.invoke(call("read_file", path="a.py", start_line=2, end_line=3))).full.file
    assert file.content == "two\nthree"
    assert (file.start_line, file.end_line, file.total_lines) == (2, 3, 4)
    assert not file.truncated


@respx.mock
async def test_source_is_shown_with_line_numbers(tool):
    respx.get(RAW_URL + "a.py").respond(text="one\ntwo\nthree\n")
    result = await tool.invoke(call("read_file", path="a.py", start_line=2))
    assert result.summary.splitlines() == ["a.py lines 2-3 of 3", "2: two", "3: three"]


@respx.mock
async def test_read_file_cuts_at_a_line_boundary_and_says_so(tool):
    respx.get(RAW_URL + "a.py").respond(text="\n".join(["x" * 99] * 50))
    file = (await tool.invoke(call("read_file", path="a.py"))).full.file
    assert file.truncated
    assert file.end_line == 10
    assert len(file.content) <= 1024


@respx.mock
async def test_read_file_rejects_binary_and_out_of_range(tool):
    respx.get(RAW_URL + "a.bin").respond(content=b"\x89PNG\0\0")
    respx.get(RAW_URL + "a.py").respond(text="one\n")
    for args in ({"path": "a.bin"}, {"path": "a.py", "start_line": 9}):
        with pytest.raises(ToolError) as caught:
            await tool.invoke(call("read_file", **args))
        assert caught.value.kind is ToolErrorKind.INVALID_INPUT


@respx.mock
async def test_a_wrong_path_suggests_real_ones(tool):
    tree = [
        {"path": path, "type": "blob", "size": 1}
        for path in ("records.py", "src/pkg/core.py", "LICENSE")
    ]
    respx.get(TREE_URL).respond(json={"tree": tree})
    respx.get(url__startswith=RAW_URL).respond(404, text="404: Not Found")

    with pytest.raises(ToolError) as before:
        await tool.invoke(call("read_file", path="pkg/core.py"))
    assert before.value.details == {}, "nothing is fetched just to make a suggestion"

    await tool.invoke(call("list_tree"))
    for wrong, right in (("pkg/core.py", "src/pkg/core.py"), ("records/__init__.py", "records.py")):
        with pytest.raises(ToolError) as caught:
            await tool.invoke(call("read_file", path=wrong))
        assert caught.value.kind is ToolErrorKind.NOT_FOUND
        assert right in caught.value.details["similar_paths"]


@respx.mock
async def test_huge_download_is_stopped(tool):
    respx.get(RAW_URL + "big.py").respond(content=b"x" * (2 * 1024 * 1024 + 1))
    with pytest.raises(ToolError) as caught:
        await tool.invoke(call("read_file", path="big.py"))
    assert caught.value.kind is ToolErrorKind.TOO_LARGE


@pytest.mark.parametrize(
    "args",
    [
        {"action": "read_file"},
        {"action": "get_metadata", "path": "a.py"},
        {"action": "read_file", "path": "a.py", "start_line": 5, "end_line": 2},
        {"action": "read_file", "path": "../secrets"},
        {"action": "delete_repo"},
        {"action": "get_metadata", "branch": "main"},
        {"action": "get_metadata", "repo_url": "https://gitlab.com/a/b"},
    ],
)
def test_invalid_arguments_are_rejected(args):
    with pytest.raises(ValidationError):
        GitHubRepoInput.model_validate({"repo_url": REPO} | args)
