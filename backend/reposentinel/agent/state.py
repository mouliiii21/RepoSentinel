"""The data an audit accumulates: steps, observations, recoveries and statistics."""

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field

from reposentinel.llm.prompts import wrap_observation

_CUT_MARK = "\n[The rest of this result is stored and will be used, but is not shown here.]"


class StepStatus(StrEnum):
    """Where a step stands. `retried` means it succeeded, but not on the first attempt."""

    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    RETRIED = "retried"
    SKIPPED = "skipped"
    FAILED = "failed"


class PlannedStep(BaseModel):
    """A step as the planner writes it."""

    title: str = Field(min_length=1, max_length=120)
    tool: str
    args: dict[str, Any]
    rationale: str
    expected_outcome: str


class Step(PlannedStep):
    """A planned step plus what happened to it."""

    id: str
    status: StepStatus = StepStatus.PENDING
    status_reason: str | None = None
    attempts: int = 0

    @property
    def finished(self) -> bool:
        return self.status not in {StepStatus.PENDING, StepStatus.RUNNING}


class GoalAnalysis(BaseModel):
    """What the user asked for."""

    needs_clarification: bool
    question: str | None = Field(default=None, description="Required if needs_clarification")
    repo_url: str | None = None
    intent: str
    focus_areas: list[str] = []


class Observation(BaseModel):
    """The outcome of one tool call, whether it succeeded or failed.

    `full` is the complete output and serves as evidence. `summary` is what models are shown.
    """

    id: str
    step_id: str
    tool: str
    args: dict[str, Any]
    ok: bool
    summary: str
    full: dict[str, Any] | None = None
    error: dict[str, Any] | None = None
    duration_ms: int = 0

    def for_prompt(self, limit: int) -> str:
        """Render for a prompt, cut to a size and delimited as untrusted data."""
        text = self.summary if len(self.summary) <= limit else self.summary[:limit] + _CUT_MARK
        status = "ok" if self.ok else "error"
        args = json.dumps(self.args, separators=(",", ":"))[:200]
        return wrap_observation(
            self.id,
            f'step="{self.step_id}" tool="{self.tool}" status="{status}"',
            f"arguments: {args}\nresult:\n{text}",
        )

    @property
    def headline(self) -> str:
        """One line, enough to spot a contradiction with a later result."""
        first_lines = " | ".join(self.summary.splitlines()[:3])
        return f"{self.id} ({self.tool}, {'ok' if self.ok else 'error'}): {first_lines[:300]}"


class ObservationStore:
    """Holds every observation of a run. Findings may only cite what is in here."""

    def __init__(self) -> None:
        self._items: dict[str, Observation] = {}

    def add(
        self,
        *,
        step_id: str,
        tool: str,
        args: dict[str, Any],
        ok: bool,
        summary: str,
        full: dict[str, Any] | None = None,
        error: dict[str, Any] | None = None,
        duration_ms: int = 0,
    ) -> Observation:
        """Store an outcome under the next id."""
        observation = Observation(
            id=f"obs_{len(self._items) + 1}",
            step_id=step_id,
            tool=tool,
            args=args,
            ok=ok,
            summary=summary,
            full=full,
            error=error,
            duration_ms=duration_ms,
        )
        self._items[observation.id] = observation
        return observation

    def get(self, observation_id: str) -> Observation | None:
        """Return an observation, or None if the id was made up."""
        return self._items.get(observation_id)

    def all(self) -> list[Observation]:
        """Return observations in the order they happened."""
        return list(self._items.values())

    @property
    def any_ok(self) -> bool:
        return any(observation.ok for observation in self._items.values())

    def headlines(self) -> str:
        """Return one line per observation."""
        return "\n".join(observation.headline for observation in self._items.values())


class RecoveryEntry(BaseModel):
    """One thing that went wrong and what the agent did about it."""

    stage: str
    step_id: str | None = None
    failure: str
    action: str
    outcome: str = "unresolved"
    count: int = 1


class RunStats(BaseModel):
    """Counters shown in the report and the UI."""

    tool_calls: int = 0
    llm_calls: int = 0
    retries: int = 0
    replans: int = 0
    llm_repairs: int = 0
    model_fallbacks: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    findings_dropped_ungrounded: int = 0
    locations_removed: int = 0
    severities_capped: int = 0


@dataclass
class RunState:
    """Everything known about a run in progress."""

    run_id: str
    goal: str
    started_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    analysis: GoalAnalysis | None = None
    steps: list[Step] = field(default_factory=list)
    store: ObservationStore = field(default_factory=ObservationStore)
    recovery: list[RecoveryEntry] = field(default_factory=list)
    stats: RunStats = field(default_factory=RunStats)
    limitations: list[str] = field(default_factory=list)
    models_used: list[str] = field(default_factory=list)
    _step_counter: int = 0

    def add_steps(self, planned: list[PlannedStep]) -> list[Step]:
        """Append planned steps, giving each a unique id that is never reused."""
        added = []
        for draft in planned:
            self._step_counter += 1
            added.append(Step(id=f"s{self._step_counter}", **draft.model_dump()))
        self.steps += added
        return added

    def replace_remaining(self, planned: list[PlannedStep]) -> tuple[list[Step], list[Step]]:
        """Swap all pending steps for new ones, returning removed and added steps."""
        removed = self.pending()
        self.steps = [step for step in self.steps if step not in removed]
        return removed, self.add_steps(planned)

    def pending(self) -> list[Step]:
        """Return steps that have not started."""
        return [step for step in self.steps if step.status is StepStatus.PENDING]

    def describe_finished(self) -> str:
        """Return one line per step that has run."""
        return "\n".join(
            f"{step.id} [{step.status}] {step.title}"
            + (f" ({step.status_reason})" if step.status_reason else "")
            for step in self.steps
            if step.status is not StepStatus.PENDING
        )

    def describe_pending(self) -> str:
        """Return one line per step that has not run."""
        return "; ".join(f"{step.id} {step.title} ({step.tool})" for step in self.pending())
