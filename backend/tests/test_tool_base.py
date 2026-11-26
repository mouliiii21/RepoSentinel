import asyncio
from typing import ClassVar

import pytest

from reposentinel.config import Settings
from reposentinel.tools.base import Tool, ToolError, ToolErrorKind, ToolInput, ToolOutput, truncate
from reposentinel.tools.registry import ToolRegistry
from reposentinel.tools.session import tool_session


class EchoInput(ToolInput):
    text: str


class EchoOutput(ToolOutput):
    text: str


class EchoTool(Tool[EchoInput, EchoOutput]):
    name: ClassVar[str] = "echo"
    description: ClassVar[str] = "Echo text."
    input_model = EchoInput
    output_model = EchoOutput
    timeout_s = 0.05

    async def run(self, args):
        if args.text == "hang":
            await asyncio.sleep(5)
        if args.text == "bug":
            raise KeyError("oops")
        if args.text == "known":
            raise ToolError(ToolErrorKind.NOT_FOUND, "nope", hint="try again", empty=None)
        return EchoOutput(text=args.text)

    def summarize(self, output):
        return output.text


async def test_success_returns_full_output_and_summary():
    result = await EchoTool().invoke(EchoInput(text="hi"))
    assert result.full == EchoOutput(text="hi")
    assert result.summary == "hi"


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("hang", ToolErrorKind.TIMEOUT),
        ("bug", ToolErrorKind.UPSTREAM_ERROR),
        ("known", ToolErrorKind.NOT_FOUND),
    ],
)
async def test_only_tool_errors_escape(text, kind):
    with pytest.raises(ToolError) as caught:
        await EchoTool().invoke(EchoInput(text=text))
    assert caught.value.kind is kind


async def test_cancellation_is_not_swallowed():
    tool = EchoTool()
    tool.timeout_s = 10
    task = asyncio.create_task(tool.invoke(EchoInput(text="hang")))
    await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


def test_error_serialises_without_empty_details():
    error = ToolError(ToolErrorKind.NOT_FOUND, "nope", hint="try again", empty=None)
    assert error.to_dict() == {
        "kind": "not_found",
        "message": "nope",
        "details": {"hint": "try again"},
    }


def test_truncate_marks_the_cut_and_respects_the_limit():
    assert truncate("short", 50) == "short"
    cut = truncate("x" * 100, 50)
    assert len(cut) <= 50
    assert cut.endswith("[summary truncated]")


def test_registry_rejects_duplicates_and_lists_tools_on_unknown_name():
    registry = ToolRegistry([EchoTool()])
    with pytest.raises(ValueError, match="already registered"):
        registry.register(EchoTool())
    with pytest.raises(ToolError) as caught:
        registry.get("web_search")
    assert caught.value.details["available_tools"] == ["echo"]


async def test_session_registers_all_tools_with_prompt_ready_schemas():
    async with tool_session(Settings(_env_file=None)) as registry:
        described = {item["name"]: item for item in registry.describe()}
    assert list(described) == ["github_repo", "static_analysis", "dependency_check"]
    for item in described.values():
        assert item["description"]
        assert "repo_url" in item["input_schema"]["required"]
        assert item["input_schema"]["additionalProperties"] is False


def test_blank_token_counts_as_unset():
    assert Settings(_env_file=None, github_token="  ").github_token is None
