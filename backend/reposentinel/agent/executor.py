"""Runs one tool call and turns every outcome into an observation."""

import asyncio
import random
import time
from collections.abc import Awaitable, Callable
from typing import Any

from pydantic import ValidationError

from reposentinel.agent.events import ToolCall, ToolErrorEvent, ToolResultEvent
from reposentinel.agent.recorder import RunRecorder
from reposentinel.agent.state import Observation, Step
from reposentinel.llm.structured import describe_validation_error
from reposentinel.tools.base import ToolError, ToolErrorKind
from reposentinel.tools.registry import ToolRegistry

_TRANSIENT = {ToolErrorKind.TIMEOUT, ToolErrorKind.RATE_LIMITED, ToolErrorKind.UPSTREAM_ERROR}
_MAX_DELAY_S = 15.0


class Executor:
    """Validates arguments, calls the tool, and records what happened.

    Nothing a tool does can raise past this point. Deciding what a failure means is left to the
    verifier. The executor only decides how long to wait before a retry, and only as a courtesy to
    the service being called.
    """

    def __init__(
        self,
        registry: ToolRegistry,
        recorder: RunRecorder,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._registry = registry
        self._recorder = recorder
        self._sleep = sleep

    async def execute(self, step: Step, args: dict[str, Any]) -> Observation:
        """Run one attempt of a step."""
        step.attempts += 1
        self._recorder.emit(
            ToolCall(step_id=step.id, tool=step.tool, args=args, attempt=step.attempts)
        )
        started = time.perf_counter()
        try:
            tool = self._registry.get(step.tool)
            validated = _validate(tool.input_model, args)
            self._recorder.budget.spend_tool_call()
            self._recorder.state.stats.tool_calls += 1
            result = await tool.invoke(validated)
        except ToolError as exc:
            return self._record_error(step, args, exc, _elapsed_ms(started))
        observation = self._recorder.state.store.add(
            step_id=step.id,
            tool=step.tool,
            args=args,
            ok=True,
            summary=result.summary,
            full=result.full.model_dump(mode="json"),
            duration_ms=_elapsed_ms(started),
        )
        self._recorder.emit(
            ToolResultEvent(
                step_id=step.id,
                tool=step.tool,
                observation_id=observation.id,
                summary=result.summary,
                duration_ms=observation.duration_ms,
            )
        )
        return observation

    async def wait_before_retry(self, delay_s: float) -> None:
        """Wait out a backoff."""
        if delay_s > 0:
            await self._sleep(delay_s)

    def _record_error(
        self, step: Step, args: dict[str, Any], error: ToolError, duration_ms: int
    ) -> Observation:
        details = error.to_dict()
        observation = self._recorder.state.store.add(
            step_id=step.id,
            tool=step.tool,
            args=args,
            ok=False,
            summary=_describe_error(error),
            error=details,
            duration_ms=duration_ms,
        )
        self._recorder.emit(
            ToolErrorEvent(
                step_id=step.id,
                tool=step.tool,
                observation_id=observation.id,
                error=details,
                duration_ms=duration_ms,
            )
        )
        return observation


def retry_delay(observation: Observation, attempts: int) -> float:
    """Return how long to wait before another attempt.

    Only transient errors need a wait. It grows exponentially with jitter, honours the delay the
    service asked for, and is capped, because the agent could use a long wait better elsewhere.
    """
    error = observation.error
    if error is None or error["kind"] not in _TRANSIENT:
        return 0.0
    backoff = float(2 ** (attempts - 1)) + random.uniform(0, 0.5)
    asked = float(error["details"].get("retry_after_s") or 0)
    return round(min(max(backoff, asked), _MAX_DELAY_S), 2)


def _validate(model: type[Any], args: dict[str, Any]) -> Any:  # noqa: ANN401
    try:
        return model.model_validate(args)
    except ValidationError as exc:
        raise ToolError(
            ToolErrorKind.INVALID_INPUT, f"Invalid arguments: {describe_validation_error(exc)}"
        ) from exc


def _describe_error(error: ToolError) -> str:
    details = "; ".join(f"{key}: {value}" for key, value in error.details.items())
    return f"Error ({error.kind}): {error.message}" + (f" [{details}]" if details else "")


def _elapsed_ms(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)
