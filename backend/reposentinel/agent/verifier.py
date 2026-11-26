"""Judges each result and decides what happens next."""

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from reposentinel.agent.budget import Budget
from reposentinel.agent.state import Observation, RunState, Step
from reposentinel.llm import prompts
from reposentinel.llm.structured import StructuredLLM, describe_validation_error
from reposentinel.tools.base import ToolError, ToolErrorKind, ToolInput
from reposentinel.tools.registry import ToolRegistry

_OBSERVATION_CHARS = 1800
_RELATED_CHARS = 160
_MAX_RELATED = 10
# Errors that the same arguments will always produce.
_PERMANENT = {ToolErrorKind.NOT_FOUND, ToolErrorKind.INVALID_INPUT, ToolErrorKind.TOO_LARGE}


class VerdictKind(StrEnum):
    """What the agent should do after a step."""

    CONTINUE = "continue"
    RETRY = "retry_with_changes"
    REPLAN = "replan"
    SKIP = "skip"


class Verdict(BaseModel):
    """The verifier's decision.

    Soundness comes first in the schema, because a retry is for a call that went wrong. A call that
    worked but answered differently than hoped is a reason to continue or to replan. Without this
    distinction the model kept retrying calls that had simply cleared a suspicion.
    """

    result_is_sound: bool = Field(
        description="Whether the call returned what its arguments asked for, whatever it shows"
    )
    reasoning: str = Field(description="What you saw and why you chose the verdict")
    verdict: VerdictKind
    new_args: dict[str, Any] | None = Field(
        default=None, description="Complete arguments for retry_with_changes"
    )


class Verifier:
    """Asks the model whether a result is good enough, and how to recover if it is not."""

    def __init__(self, llm: StructuredLLM, registry: ToolRegistry, budget: Budget) -> None:
        self._llm = llm
        self._registry = registry
        self._budget = budget

    async def verify(self, state: RunState, step: Step, observation: Observation) -> Verdict:
        """Return the verdict for one attempt.

        The full input schema is included only after a failure, which is when the model may need to
        write new arguments. A retry that is bound to fail is sent back to the model, because its
        arguments are invalid or because they have just failed for a reason that will not change.
        """
        earlier = [o for o in state.store.all() if o.id != observation.id]
        input_model = self._input_model(step.tool)
        tool_input = input_model.model_json_schema()
        if observation.ok:
            tool_input = {"fields": list(tool_input.get("properties", {}))}

        def check(verdict: Verdict) -> str | None:
            if verdict.verdict is not VerdictKind.RETRY:
                return None
            if verdict.result_is_sound:
                return (
                    "a sound result must not be retried. Choose continue, or replan if it means "
                    "that other steps are needed"
                )
            unchanged = verdict.new_args is None or verdict.new_args == observation.args
            if unchanged and observation.error and observation.error["kind"] in _PERMANENT:
                return (
                    f"the same arguments will fail with {observation.error['kind']} again. Give "
                    "different new_args, or choose skip or replan"
                )
            if verdict.new_args is None:
                return None
            try:
                input_model.model_validate(verdict.new_args)
            except ValidationError as exc:
                return f"new_args are invalid: {describe_validation_error(exc)}"
            return None

        return await self._llm.call_json(
            prompts.verifier_messages(
                state.goal,
                # The arguments of this attempt, which a retry may have changed from the plan's.
                step.model_dump(include={"title", "rationale", "tool", "expected_outcome"})
                | {"args": observation.args, "attempt": step.attempts},
                observation.for_prompt(_OBSERVATION_CHARS),
                "\n".join([*(o.headline for o in earlier), *_related_lines(earlier, observation)]),
                state.describe_pending(),
                retries_left=self._budget.retries_left(step.attempts),
                replans_left=self._budget.replans_left,
                tool_input=tool_input,
                note=_note_if_unchanged(state, observation),
                schema=Verdict.model_json_schema(),
            ),
            Verdict,
            purpose="verifier",
            max_tokens=900,
            patience_s=15,
            check=check,
        )

    def _input_model(self, tool: str) -> type[ToolInput]:
        try:
            return self._registry.get(tool).input_model
        except ToolError:
            return ToolInput


def _related_lines(earlier: list[Observation], observation: Observation) -> list[str]:
    """Return lines of earlier results that mention an argument of this call, such as its path.

    Headlines are not enough to judge a follow-up. Without the line that raised a suspicion, the
    model cannot tell that the code it is looking at is the code that was suspected.
    """
    values = [value for value in observation.args.values() if isinstance(value, str) and value]
    lines = [
        f"{other.id}: {line.strip()[:_RELATED_CHARS]}"
        for other in earlier
        if other.ok and other.tool != observation.tool
        for line in other.summary.splitlines()
        if any(value in line for value in values)
    ]
    return lines[:_MAX_RELATED]


def _note_if_unchanged(state: RunState, observation: Observation) -> str:
    """Point out a result that has been seen before. The model decides what to make of it."""
    for other in state.store.all():
        if other.id != observation.id and other.ok and other.summary == observation.summary:
            return f"This result is identical to {other.id}, so another retry is unlikely to help."
    return ""
