import pytest

from reposentinel.tools.manifests import (
    Ecosystem,
    is_dependency_manifest,
    parse_manifest,
    pinned_version,
    poetry_to_pep440,
)


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("requirements.txt", True),
        ("requirements-dev.txt", True),
        ("dev-requirements.txt", True),
        ("docs/requirements.txt", True),
        ("requirements/base.txt", True),
        ("backend/pyproject.toml", True),
        ("web/package.json", True),
        ("go.mod", True),
        ("crates/core/Cargo.toml", True),
        ("pom.xml", False),
        ("package-lock.json", False),
        ("notes.txt", False),
        ("setup.py", False),
        ("requirements.md", False),
    ],
)
def test_manifest_detection(path, expected):
    assert is_dependency_manifest(path) is expected


def test_requirements_file():
    text = """
# a comment
Django==4.2.1  # pinned
requests[socks]>=2.0,<3 ; python_version >= "3.8"
flask
attrs==23.1.0 \\
    --hash=sha256:abc \\
    --hash=sha256:def
-r base.txt
-e .
git+https://github.com/a/b.git#egg=b
private @ https://example.com/private.whl
???
"""
    parsed = parse_manifest("requirements.txt", text)
    assert {d.name: d.specifier for d in parsed.dependencies} == {
        "django": "==4.2.1",
        "requests": "<3,>=2.0",
        "flask": "",
        "attrs": "==23.1.0",
        "private": "",
    }
    sources = {d.name: d.external_source for d in parsed.dependencies}
    assert sources["private"] == "url"
    assert len(parsed.warnings) == 3  # -e, git+https and ???


def test_pyproject_with_standard_tables():
    text = """
[project]
dependencies = ["httpx>=0.27", "Typing_Extensions"]
[project.optional-dependencies]
cli = ["rich==13.0.0"]
[dependency-groups]
dev = ["pytest", {include-group = "lint"}]
lint = ["ruff==0.5.0"]
"""
    parsed = parse_manifest("pyproject.toml", text)
    assert [(d.name, d.group) for d in parsed.dependencies] == [
        ("httpx", "main"),
        ("typing-extensions", "main"),
        ("rich", "extra:cli"),
        ("pytest", "group:dev"),
        ("ruff", "group:lint"),
    ]


def test_pyproject_with_poetry_tables():
    text = """
[tool.poetry.dependencies]
python = "^3.11"
httpx = "^0.27"
rich = {version = "13.0.0", optional = true}
local = {path = "../local"}
odd = [{version = "1.0", python = "<3.12"}]
[tool.poetry.group.dev.dependencies]
pytest = "*"
"""
    parsed = parse_manifest("pyproject.toml", text)
    by_name = {d.name: d for d in parsed.dependencies}
    assert by_name["httpx"].specifier == "<0.28,>=0.27"
    assert by_name["rich"].specifier == "==13.0.0"
    assert by_name["local"].external_source == "path"
    assert by_name["pytest"].group == "group:dev"
    assert "python" not in by_name
    assert len(parsed.warnings) == 1


@pytest.mark.parametrize(
    "text", ["not [valid toml", "project = 3", "[project]\ndependencies = 'x'"]
)
def test_malformed_pyproject_does_not_raise(text):
    assert parse_manifest("pyproject.toml", text).dependencies == []


@pytest.mark.parametrize(
    ("constraint", "expected"),
    [
        ("^1.2.3", "<2,>=1.2.3"),
        ("^0.2.3", "<0.3,>=0.2.3"),
        ("^0.0.3", "<0.0.4,>=0.0.3"),
        ("^0.0", "<0.1,>=0.0"),
        ("~1.2.3", "<1.3,>=1.2.3"),
        ("~1", "<2,>=1"),
        ("1.2.3", "==1.2.3"),
        (">=1,<2", "<2,>=1"),
        ("*", ""),
    ],
)
def test_poetry_constraints(constraint, expected):
    assert poetry_to_pep440(constraint) == expected


@pytest.mark.parametrize(
    ("specifier", "expected"),
    [("==1.2", "1.2"), ("===1.2", "1.2"), ("==1.*", None), (">=1.2", None), ("", None)],
)
def test_pinned_version(specifier, expected):
    assert pinned_version(specifier) == expected


def test_npm_manifest():
    text = """{
      "dependencies": {"express": "^4.17.1", "lodash": "4.17.20", "b": "1.x", "c": "*",
                       "d": "github:user/repo", "e": "user/repo", "f": "file:../x",
                       "g": "1 || 2", "h": "workspace:*", "@types/node": "~20.1.0"},
      "devDependencies": {"vite": "=5.0.0"},
      "peerDependencies": {"react": ">=18 <20"}
    }"""
    deps = {d.name: d for d in parse_manifest("web/package.json", text).dependencies}
    assert {d.ecosystem for d in deps.values()} == {Ecosystem.NPM}
    assert (deps["express"].constraint, deps["express"].pinned) == ("<5,>=4.17.1", None)
    assert (deps["lodash"].constraint, deps["lodash"].pinned) == ("==4.17.20", "4.17.20")
    assert deps["b"].constraint == "==1.*"
    assert deps["c"].constraint == ""
    assert deps["@types/node"].constraint == "<20.2,>=20.1.0"
    assert deps["vite"].pinned == "5.0.0"
    assert deps["vite"].group == "dev"
    assert deps["react"].constraint == "<20,>=18"
    assert {name: deps[name].external_source for name in "defh"} == {
        "d": "git",
        "e": "git",
        "f": "path",
        "h": "workspace",
    }
    assert deps["g"].constraint is None, "an OR range is kept but not compared"


def test_cargo_manifest():
    text = """
[dependencies]
serde = "1.0"
zero = "0.3.9"
exact = "=0.4.2"
renamed = { package = "real-name", version = "~2.1" }
local = { path = "../x" }
shared = { workspace = true }
[dev-dependencies]
criterion = "0.5"
[target.'cfg(windows)'.dependencies]
winapi = "0.3"
[workspace.dependencies]
anyhow = "1"
"""
    deps = {d.name: d for d in parse_manifest("Cargo.toml", text).dependencies}
    assert {d.ecosystem for d in deps.values()} == {Ecosystem.CARGO}
    assert deps["serde"].constraint == "<2,>=1.0", "a bare version is a caret range"
    assert deps["zero"].constraint == "<0.4,>=0.3.9", "caret keeps the leftmost non-zero number"
    assert (deps["exact"].constraint, deps["exact"].pinned) == ("==0.4.2", "0.4.2")
    assert deps["real-name"].constraint == "<2.2,>=2.1"
    assert deps["local"].external_source == "path"
    assert "shared" not in deps, "declared once, in the workspace manifest"
    assert (deps["criterion"].group, deps["winapi"].group, deps["anyhow"].group) == (
        "dev",
        "target",
        "workspace",
    )


def test_go_module():
    text = """module example.com/x

go 1.21

require github.com/spf13/cobra v1.8.0

require (
\tgolang.org/x/text v0.14.0 // indirect
\tgithub.com/a/b v0.0.0-20210101000000-abcdef123456
)

replace github.com/a/b => ../b
"""
    deps = parse_manifest("go.mod", text).dependencies
    assert [(d.name, d.pinned, d.group) for d in deps] == [
        ("github.com/spf13/cobra", "v1.8.0", "main"),
        ("golang.org/x/text", "v0.14.0", "indirect"),
        ("github.com/a/b", "v0.0.0-20210101000000-abcdef123456", "main"),
    ]
    assert {d.ecosystem for d in deps} == {Ecosystem.GO}


@pytest.mark.parametrize(
    ("path", "text"),
    [("package.json", "{not json"), ("package.json", "[1, 2]"), ("Cargo.toml", "[[broken")],
)
def test_malformed_manifests_do_not_raise(path, text):
    assert parse_manifest(path, text).dependencies == []
