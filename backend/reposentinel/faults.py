"""Deliberate faults for demonstrating recovery.

Faults are injected only at the boundary: around the HTTP transport, the tools, or the LLM client.
The agent cannot tell an injected fault from a real one, and no recovery code knows about this
module. Each mode fires once per run, so a demonstration is repeatable.
"""

import asyncio
import json
from collections.abc import Callable
from enum import StrEnum
from typing import Any

import httpx

from reposentinel.llm.client import LLMClient, LLMError, LLMErrorKind, LLMRequest, LLMResponse
from reposentinel.tools.base import Tool, ToolInput, ToolOutput, ToolResult
from reposentinel.tools.github_repo import GitHubAction, GitHubRepoInput, GitHubRepoOutput, TreeInfo
from reposentinel.tools.registry import ToolRegistry

_GITHUB_API_HOST = "api.github.com"
_HANG_TIMEOUT_S = 2.0
_RATE_LIMIT_RETRY_S = 3
_LLM_RETRY_S = 40


class FaultMode(StrEnum):
    """Faults that can be injected."""

    TOOL_TIMEOUT = "tool_timeout"
    GITHUB_RATE_LIMIT = "github_rate_limit"
    BAD_TOOL_ARGS = "bad_tool_args"
    MALFORMED_LLM_JSON = "malformed_llm_json"
    LLM_429 = "llm_429"
    EMPTY_RESULT = "empty_result"


DESCRIPTIONS: dict[FaultMode, str] = {
    FaultMode.TOOL_TIMEOUT: "The first static_analysis call hangs until its timeout fires.",
    FaultMode.GITHUB_RATE_LIMIT: "The first GitHub API request returns a 403 rate-limit response.",
    FaultMode.BAD_TOOL_ARGS: "The arguments of the first planned step are corrupted, so validation "
    "fails and the agent must repair them.",
    FaultMode.MALFORMED_LLM_JSON: "The first planner response is cut in half, so it is not valid "
    "JSON.",
    FaultMode.LLM_429: "The first request to the primary model is refused with HTTP 429.",
    FaultMode.EMPTY_RESULT: "The first list_tree call reports an empty repository.",
}

FaultListener = Callable[[str, str, str], None]
"""Called with the fault, what it was applied to, and a description."""


class FaultInjector:
    """Wraps the boundaries of the agent according to the chosen mode."""

    def __init__(self, mode: FaultMode | None, on_inject: FaultListener) -> None:
        self.mode = mode
        self.fired = False
        self._on_inject = on_inject

    def wrap_transport(self, transport: httpx.AsyncBaseTransport) -> httpx.AsyncBaseTransport:
        """Wrap HTTP, so the real response mapping is exercised."""
        if self.mode is FaultMode.GITHUB_RATE_LIMIT:
            return _RateLimitedTransport(transport, self)
        return transport

    def wrap_registry(self, registry: ToolRegistry) -> ToolRegistry:
        """Wrap the one tool the mode applies to."""
        wrappers: dict[FaultMode, tuple[str, type[_ToolProxy]]] = {
            FaultMode.TOOL_TIMEOUT: ("static_analysis", _HangingTool),
            FaultMode.EMPTY_RESULT: ("github_repo", _EmptyTreeTool),
        }
        if self.mode not in wrappers:
            return registry
        target, proxy = wrappers[self.mode]
        return ToolRegistry([proxy(t, self) if t.name == target else t for t in registry])

    def wrap_llm(self, client: LLMClient) -> LLMClient:
        """Wrap the raw provider client, below retries and fallback."""
        wrappers: dict[FaultMode, type[_LLMProxy]] = {
            FaultMode.LLM_429: _RefusingLLM,
            FaultMode.MALFORMED_LLM_JSON: _TruncatingLLM,
            FaultMode.BAD_TOOL_ARGS: _ArgumentCorruptingLLM,
        }
        return wrappers[self.mode](client, self) if self.mode in wrappers else client

    def fire(self, target: str) -> bool:
        """Return True the first time, which is when the fault should be applied."""
        if self.fired or self.mode is None:
            return False
        self.fired = True
        self._on_inject(self.mode.value, target, DESCRIPTIONS[self.mode])
        return True


class _RateLimitedTransport(httpx.AsyncBaseTransport):
    def __init__(self, inner: httpx.AsyncBaseTransport, faults: FaultInjector) -> None:
        self._inner = inner
        self._faults = faults

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == _GITHUB_API_HOST and self._faults.fire("GitHub API"):
            return httpx.Response(
                403,
                headers={"x-ratelimit-remaining": "0", "retry-after": str(_RATE_LIMIT_RETRY_S)},
                json={"message": "API rate limit exceeded"},
                request=request,
            )
        return await self._inner.handle_async_request(request)

    async def aclose(self) -> None:
        await self._inner.aclose()


class _ToolProxy(Tool[Any, Any]):
    """Looks exactly like the wrapped tool."""

    def __init__(self, inner: Tool[Any, Any], faults: FaultInjector) -> None:
        self._inner = inner
        self._faults = faults
        self.name = inner.name  # type: ignore[misc]
        self.description = inner.description  # type: ignore[misc]
        self.input_model = inner.input_model
        self.output_model = inner.output_model
        self.timeout_s = inner.timeout_s

    async def run(self, args: ToolInput) -> ToolOutput:
        return await self._inner.run(args)

    def summarize(self, output: ToolOutput) -> str:
        return self._inner.summarize(output)


class _HangingTool(_ToolProxy):
    """Really hangs, with a short timeout, so the real timeout handling is exercised."""

    _hanging = False

    async def invoke(self, args: ToolInput) -> ToolResult[ToolOutput]:
        self._hanging = self._faults.fire(self.name)
        self.timeout_s = _HANG_TIMEOUT_S if self._hanging else self._inner.timeout_s
        return await super().invoke(args)

    async def run(self, args: ToolInput) -> ToolOutput:
        if self._hanging:
            await asyncio.Event().wait()
        return await super().run(args)


class _EmptyTreeTool(_ToolProxy):
    async def run(self, args: ToolInput) -> ToolOutput:
        output = await super().run(args)
        assert isinstance(args, GitHubRepoInput) and isinstance(output, GitHubRepoOutput)
        if args.action is GitHubAction.LIST_TREE and self._faults.fire("github_repo list_tree"):
            empty = TreeInfo(
                file_count=0,
                source_file_count=0,
                languages=[],
                top_level_source=[],
                notable_files=[],
                has_tests=False,
                has_ci=False,
                truncated=False,
                source_files=[],
            )
            return output.model_copy(update={"tree": empty})
        return output


class _LLMProxy:
    def __init__(self, inner: LLMClient, faults: FaultInjector) -> None:
        self._inner = inner
        self._faults = faults

    async def complete(self, request: LLMRequest, model: str) -> LLMResponse:
        return await self._inner.complete(request, model)


class _RefusingLLM(_LLMProxy):
    async def complete(self, request: LLMRequest, model: str) -> LLMResponse:
        if self._faults.fire(model):
            raise LLMError(
                LLMErrorKind.RATE_LIMITED,
                f"{model} returned HTTP 429: rate limit reached",
                retry_after_s=_LLM_RETRY_S,
            )
        return await super().complete(request, model)


class _TruncatingLLM(_LLMProxy):
    async def complete(self, request: LLMRequest, model: str) -> LLMResponse:
        response = await super().complete(request, model)
        if request.purpose == "planner" and self._faults.fire("planner response"):
            return _with_text(response, response.text[: len(response.text) // 2])
        return response


class _ArgumentCorruptingLLM(_LLMProxy):
    """Renames `repo_url` in the first step, the kind of slip a model makes by itself."""

    async def complete(self, request: LLMRequest, model: str) -> LLMResponse:
        response = await super().complete(request, model)
        if request.purpose != "planner":
            return response
        try:
            plan = json.loads(response.text)
            args = plan["steps"][0]["args"]
            args["repository"] = args.pop("repo_url")
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            return response
        if not self._faults.fire("arguments of the first step"):
            return response
        return _with_text(response, json.dumps(plan))


def _with_text(response: LLMResponse, text: str) -> LLMResponse:
    return LLMResponse(
        text, response.model, response.tokens_in, response.tokens_out, response.latency_ms
    )
