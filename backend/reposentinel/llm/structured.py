"""Turns free-form completions into validated Pydantic models, repairing bad output."""

import json
from collections.abc import Callable
from typing import Any, Protocol, TypeVar

from pydantic import BaseModel, ValidationError

from reposentinel.llm.client import LLMRequest, LLMResponse, Message

T = TypeVar("T", bound=BaseModel)

_MAX_QUOTED_OUTPUT = 3000
_REPAIR_TOKEN_FACTOR = 1.5
# Models like typographic hyphens, dashes and spaces that terminals show as boxes, and that keep a
# quoted excerpt from matching its source.
_PLAIN = str.maketrans({0x2010: "-", 0x2011: "-", 0x2013: "-", 0x2014: "-", 0x202F: " ", 0xA0: " "})


class StructuredOutputError(Exception):
    """The model could not produce valid output within the repair limit."""


class Completer(Protocol):
    """Anything that can complete a request, normally `FallbackLLM`."""

    async def complete(self, request: LLMRequest) -> LLMResponse:
        """Return the completion."""
        ...


class LLMHooks(Protocol):
    """Lets the agent observe and limit LLM use without this package knowing about the agent."""

    def before_llm_call(self, purpose: str) -> None:
        """Called before each request. May raise to enforce a budget."""
        ...

    def after_llm_call(self, purpose: str, response: LLMResponse) -> None:
        """Called after each completed request."""
        ...

    def on_llm_repair(self, purpose: str, attempt: int, error: str) -> None:
        """Called when output was invalid and the model is asked to fix it."""
        ...


class StructuredLLM:
    """Asks an LLM for JSON that matches a schema."""

    def __init__(self, llm: Completer, hooks: LLMHooks, max_repairs: int = 2) -> None:
        self._llm = llm
        self._hooks = hooks
        self._max_repairs = max_repairs

    async def call_json(
        self,
        messages: list[Message],
        schema: type[T],
        *,
        purpose: str,
        max_tokens: int,
        patience_s: float = 10,
        check: Callable[[T], str | None] | None = None,
    ) -> T:
        """Return a validated instance of `schema`.

        `check` expresses rules a schema cannot, such as "this URL must appear in the goal". It
        returns a message for the model, or None if the value is acceptable.
        """
        conversation = messages
        error = ""
        for attempt in range(self._max_repairs + 1):
            self._hooks.before_llm_call(purpose)
            response = await self._llm.complete(
                LLMRequest(conversation, purpose, max_tokens, patience_s)
            )
            self._hooks.after_llm_call(purpose, response)
            value, error = _parse(response.text, schema, check)
            if value is not None:
                return value
            if attempt < self._max_repairs:
                self._hooks.on_llm_repair(purpose, attempt + 1, error)
                # Only the latest bad output is quoted, so repairs do not grow the prompt. More
                # room is allowed in case the output was cut off.
                conversation = [*messages, *_repair_messages(response.text, error, schema)]
                max_tokens = int(max_tokens * _REPAIR_TOKEN_FACTOR)
        raise StructuredOutputError(
            f"The {purpose} output was still invalid after {self._max_repairs} repairs: {error}"
        )


def _parse(
    text: str, schema: type[T], check: Callable[[T], str | None] | None
) -> tuple[T | None, str]:
    try:
        value = schema.model_validate(json.loads(_strip_fence(text.translate(_PLAIN))))
    except json.JSONDecodeError as exc:
        return None, f"not valid JSON ({exc})"
    except ValidationError as exc:
        return None, describe_validation_error(exc)
    problem = check(value) if check else None
    return (None, problem) if problem else (value, "")


def _strip_fence(text: str) -> str:
    """Some models wrap JSON in a Markdown code fence even in JSON mode."""
    stripped = text.strip()
    if stripped.startswith("```"):
        stripped = stripped.split("\n", 1)[-1].rsplit("```", 1)[0]
    return stripped


def _repair_messages(bad_output: str, error: str, schema: type[BaseModel]) -> list[Message]:
    quoted = bad_output.strip()[:_MAX_QUOTED_OUTPUT]
    required = schema.model_json_schema().get("required", [])
    request: Message = {
        "role": "user",
        "content": f"Your reply was rejected: {error}\n"
        "Send the complete corrected JSON object and nothing else. "
        # Small models repeat an omission unless they are told what a complete object looks like.
        f"It must have all of these fields: {', '.join(required)}.",
    }
    return [{"role": "assistant", "content": quoted}, request] if quoted else [request]


def describe_validation_error(exc: ValidationError) -> str:
    """Render a validation error briefly enough to send back to a model."""
    parts = []
    for error in exc.errors(include_url=False, include_input=False)[:8]:
        location = ".".join(str(part) for part in error["loc"]) or "value"
        parts.append(f"{location}: {error['msg']}")
    return "; ".join(parts)


def compact_schema(schema: dict[str, Any]) -> str:
    """Render a JSON schema with the parts a model does not need removed.

    Schemas are a large share of every prompt, and the free tier allows few tokens per minute.
    """
    definitions = schema.get("$defs", {})

    def clean(node: Any) -> Any:  # noqa: ANN401
        if isinstance(node, list):
            return [clean(item) for item in node]
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            target = definitions[node["$ref"].rsplit("/", 1)[-1]]
            return clean({**target, **{k: v for k, v in node.items() if k != "$ref"}})
        options = node.get("anyOf")
        if options and {"type": "null"} in options:
            kept = [option for option in options if option != {"type": "null"}]
            rest = {k: v for k, v in node.items() if k not in {"anyOf", "default"}}
            merged = {**(kept[0] if len(kept) == 1 else {"anyOf": kept}), **rest}
            return {**clean(merged), "nullable": True}
        # The description of an object or enum is its Python docstring, meant for developers.
        dropped = {"title", "$defs", "additionalProperties"}
        if "properties" in node or "enum" in node:
            dropped.add("description")
        return {
            key: {name: clean(value) for name, value in value.items()}
            if key == "properties"
            else clean(value)
            for key, value in node.items()
            if key not in dropped
        }

    return json.dumps(clean(schema), separators=(",", ":"))
