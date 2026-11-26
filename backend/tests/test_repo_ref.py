import pytest

from reposentinel.tools.repo_ref import RepoRef, clean_relative_path


@pytest.mark.parametrize(
    "url",
    [
        "https://github.com/psf/requests",
        "https://github.com/psf/requests/",
        "https://github.com/psf/requests.git",
        "http://www.github.com/psf/requests",
        "github.com/psf/requests",
        "https://GitHub.com/psf/requests/tree/main/src?tab=readme#top",
        "  https://github.com/psf/requests  ",
    ],
)
def test_accepted_spellings_normalise_to_one_url(url):
    assert RepoRef.parse(url).url == "https://github.com/psf/requests"


@pytest.mark.parametrize(
    "url",
    [
        "",
        "my project",
        "https://github.com",
        "https://github.com/psf",
        "https://gitlab.com/psf/requests",
        "https://github.com.evil.com/psf/requests",
        "https://evil.com/github.com/psf/requests",
        "https://user:pass@github.com/psf/requests",
        "https://github.com:8443/psf/requests",
        "ssh://git@github.com/psf/requests",
        "file:///etc/passwd",
        "https://github.com/psf/..",
        "https://github.com/--upload-pack=x/requests",
        "https://github.com/psf/--upload-pack=x",
        "https://github.com/psf/re quests",
        "https://github.com/psf/a;rm",
    ],
)
def test_anything_else_is_rejected(url):
    with pytest.raises(ValueError):
        RepoRef.parse(url)


@pytest.mark.parametrize(
    ("value", "expected"),
    [("src/pkg", "src/pkg"), ("src\\pkg", "src/pkg"), ("./src/", "src"), (".", ""), ("", "")],
)
def test_relative_paths_are_normalised(value, expected):
    assert clean_relative_path(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "../x",
        "a/../../x",
        "/etc/passwd",
        "C:/x",
        "C:x",
        "\\\\host\\share",
        ".git/config",
        "-rf",
        "a\0b",
    ],
)
def test_paths_that_could_escape_are_rejected(value):
    with pytest.raises(ValueError):
        clean_relative_path(value)
