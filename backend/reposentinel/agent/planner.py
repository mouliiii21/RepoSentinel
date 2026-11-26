"""Writes the plan, and rewrites the rest of it when results call for that."""

from collections.abc import Callable
from typing import TypeVar

from pydantic import BaseModel, Field

from reposentinel.agent.state import GoalAnalysis, PlannedStep, RunState
from reposentinel.llm import prompts
from reposentinel.llm.structured import StructuredLLM
from reposentinel.tools.registry import ToolRegistry

_OBSERVATION_CHARS = 1400


class PlanDraft(BaseModel):
    """A plan as the model returns it."""

    reasoning: str = Field(description="How the steps together meet the goal, 1 to 3 sentences")
    steps: list[PlannedStep]


class ReviewDraft(BaseModel):
    """The outcome of a review.

    The unconfirmed issues come first in the schema on purpose. Having to list them makes the model
    look for them before it decides whether the evidence is enough.
    """

    unconfirmed: list[str] = Field(
        description="Each serious issue known only from an analyzer message, with file and line"
    )
    reasoning: str = Field(description="Why the evidence is or is not enough, 1 to 3 sentences")
    steps: list[PlannedStep]


Revision = TypeVar("Revision", PlanDraft, ReviewDraft)


class Planner:
    """Turns a goal into ordered tool calls.

    Tool names are checked here. Arguments are not, because checking them is the executor's job,
    and a wrong argument is something the agent should be seen to recover from.
    """

    def __init__(self, llm: StructuredLLM, registry: ToolRegistry, max_steps: int) -> None:
        self._llm = llm
        self._registry = registry
        self._max_steps = max_steps

    async def create(self, goal: str, analysis: GoalAnalysis) -> PlanDraft:
        """Return the initial plan, which must have at least one step."""
        return await self._llm.call_json(
            prompts.planner_messages(
                goal,
                analysis.model_dump(exclude={"needs_clarification", "question"}),
                self._registry.describe(),
                self._max_steps,
                PlanDraft.model_json_schema(),
            ),
            PlanDraft,
            purpose="planner",
            max_tokens=2500,
            patience_s=25,
            check=self._checker(minimum=1, maximum=self._max_steps),
        )

    async def revise(self, state: RunState, reason: str) -> PlanDraft:
        """Return steps to replace the pending ones. An empty list means stop."""
        return await self._revise(state, reason, PlanDraft, purpose="replanner")

    async def review(self, state: RunState) -> ReviewDraft:
        """Return extra steps if the evidence falls short of the goal, and none if it does not."""
        return await self._revise(state, prompts.REVIEW_REQUEST, ReviewDraft, purpose="reviewer")

    async def _revise(
        self, state: RunState, reason: str, schema: type[Revision], purpose: str
    ) -> Revision:
        assert state.analysis is not None
        used = len(state.steps) - len(state.pending())
        room = max(0, self._max_steps - used)
        observations = "\n".join(o.for_prompt(_OBSERVATION_CHARS) for o in state.store.all())
        return await self._llm.call_json(
            prompts.replanner_messages(
                state.goal,
                state.analysis.model_dump(exclude={"needs_clarification", "question"}),
                self._registry.describe(),
                room,
                schema.model_json_schema(),
                finished=state.describe_finished(),
                remaining=state.describe_pending(),
                reason=reason,
                observations=observations,
            ),
            schema,
            purpose=purpose,
            max_tokens=2500,
            patience_s=30,
            check=self._checker(minimum=0, maximum=room),
        )

    def _checker(
        self, minimum: int, maximum: int
    ) -> Callable[[PlanDraft | ReviewDraft], str | None]:
        def check(draft: PlanDraft | ReviewDraft) -> str | None:
            if not minimum <= len(draft.steps) <= maximum:
                return f"steps must hold {minimum} to {maximum} items, not {len(draft.steps)}"
            known = self._registry.names()
            unknown = sorted({step.tool for step in draft.steps} - set(known))
            if unknown:
                return f"unknown tools {', '.join(unknown)}. Available: {', '.join(known)}"
            return None

        return check
