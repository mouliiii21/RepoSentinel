"""The contract every tool implements, and the typed error every tool raises."""

import asyncio
import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, ClassVar, Generic, TypeVar

from pydantic import BaseModel, ConfigDict

logger = logging.getLogger(__name__)

SUMMARY_CHAR_LIMIT = 3500


class ToolErrorKind(StrEnum):
    """Why a tool failed. The agent reasons over this, so each kind implies a different fix."""

    NOT_FOUND = "not_found"
    RATE_LIMITED = "rate_limited"
    TIMEOUT = "timeout"
    INVALID_INPUT = "invalid_input"
    UPSTREAM_ERROR = "upstream_error"
    TOO_LARGE = "too_large"


class ToolError(Exception):
    """A failure the agent is expected to see and reason about.

    Tools raise this instead of library exceptions so that the executor can turn any failure
    into an observation without knowing which library produced it.
    """

    def __init__(self, kind: ToolErrorKind, message: str, **details: Any) -> None:  # noqa: ANN401
        super().__init__(message)
        self.kind = kind
        self.message = message
        self.details = {key: value for key, value in details.items() if value is not None}

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serialisable form for traces and prompts."""
        return {"kind": self.kind.value, "message": self.message, "details": self.details}


class ToolInput(BaseModel):
    """Base for tool inputs.

    Unknown fields are rejected rather than ignored. If the planner invents an argument, we want
    a validation error it can correct, not a call that quietly does something else.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ToolOutput(BaseModel):
    """Base for tool outputs."""


InputT = TypeVar("InputT", bound=ToolInput)
OutputT = TypeVar("OutputT", bound=ToolOutput)


@dataclass(frozen=True)
class ToolResult(Generic[OutputT]):
    """What one successful call produced.

    `full` is stored as evidence. `summary` is the only part that reaches a prompt, which keeps
    raw linter output from filling the context window.
    """

    full: OutputT
    summary: str


class Tool(ABC, Generic[InputT, OutputT]):
    """One capability the planner can choose.

    Subclasses know nothing about the LLM. They take validated input and return typed output.
    """

    name: ClassVar[str]
    description: ClassVar[str]
    input_model: type[InputT]
    output_model: type[OutputT]
    timeout_s: float

    @abstractmethod
    async def run(self, args: InputT) -> OutputT:
        """Do the work, raising `ToolError` for any expected failure."""

    @abstractmethod
    def summarize(self, output: OutputT) -> str:
        """Compress an output into text small enough to put in a prompt."""

    async def invoke(self, args: InputT) -> ToolResult[OutputT]:
        """Run the tool under its own timeout, allowing only `ToolError` to escape.

        An unexpected exception is a bug in the tool, but it should cost the agent one step and
        not the whole run. It is logged with a traceback and reported as an upstream error.
        """
        try:
            async with asyncio.timeout(self.timeout_s):
                output = await self.run(args)
                summary = truncate(self.summarize(output), SUMMARY_CHAR_LIMIT)
        except ToolError:
            raise
        except TimeoutError as exc:
            raise ToolError(
                ToolErrorKind.TIMEOUT,
                f"{self.name} did not finish within {self.timeout_s:g} seconds",
                timeout_s=self.timeout_s,
            ) from exc
        except Exception as exc:
            logger.exception("Unexpected error inside tool %s", self.name)
            raise ToolError(
                ToolErrorKind.UPSTREAM_ERROR,
                f"{self.name} failed unexpectedly: {type(exc).__name__}: {exc}",
            ) from exc
        return ToolResult(full=output, summary=summary)


def truncate(text: str, limit: int) -> str:
    """Cut text to `limit` characters and say so, so nobody mistakes a cut list for a full one."""
    if len(text) <= limit:
        return text
    marker = "\n[summary truncated]"
    return text[: limit - len(marker)].rstrip() + marker
