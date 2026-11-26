"""Typed events, the only way the agent communicates with the CLI, the API and the trace."""

import asyncio
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, TypeAdapter

from reposentinel.agent.state import GoalAnalysis, RunStats, Step, StepStatus


class BaseEvent(BaseModel):
    """Fields every event has. The bus fills them in, so emitters cannot get them wrong."""

    run_id: str = ""
    seq: int = 0
    ts: datetime = Field(default_factory=lambda: datetime.now(UTC))


class RunStarted(BaseEvent):
    type: Literal["run_started"] = "run_started"
    goal: str
    inject_failure: str | None
    models: list[str]
    prompt_version: str


class GoalAnalyzed(BaseEvent):
    type: Literal["goal_analyzed"] = "goal_analyzed"
    analysis: GoalAnalysis


class NeedsClarification(BaseEvent):
    type: Literal["needs_clarification"] = "needs_clarification"
    question: str


class PlanCreated(BaseEvent):
    type: Literal["plan_created"] = "plan_created"
    reasoning: str
    steps: list[Step]


class PlanRevised(BaseEvent):
    type: Literal["plan_revised"] = "plan_revised"
    reason: str
    reasoning: str
    steps: list[Step] = Field(description="The whole plan, finished steps included")
    removed: list[str]
    added: list[str]


class PlanReviewed(BaseEvent):
    type: Literal["plan_reviewed"] = "plan_reviewed"
    sufficient: bool
    reasoning: str


class StepStarted(BaseEvent):
    type: Literal["step_started"] = "step_started"
    step_id: str
    title: str
    tool: str


class StepFinished(BaseEvent):
    type: Literal["step_finished"] = "step_finished"
    step_id: str
    status: StepStatus
    reason: str | None


class ToolCall(BaseEvent):
    type: Literal["tool_call"] = "tool_call"
    step_id: str
    tool: str
    args: dict[str, Any]
    attempt: int


class ToolResultEvent(BaseEvent):
    type: Literal["tool_result"] = "tool_result"
    step_id: str
    tool: str
    observation_id: str
    summary: str
    duration_ms: int


class ToolErrorEvent(BaseEvent):
    type: Literal["tool_error"] = "tool_error"
    step_id: str
    tool: str
    observation_id: str
    error: dict[str, Any]
    duration_ms: int


class Verification(BaseEvent):
    type: Literal["verification"] = "verification"
    step_id: str
    observation_id: str
    verdict: str
    reasoning: str


class Retry(BaseEvent):
    type: Literal["retry"] = "retry"
    step_id: str
    attempt: int
    reason: str
    args_changed: bool
    delay_s: float


class LLMCall(BaseEvent):
    type: Literal["llm_call"] = "llm_call"
    purpose: str
    model: str
    tokens_in: int
    tokens_out: int
    latency_ms: int


class LLMRepair(BaseEvent):
    type: Literal["llm_repair"] = "llm_repair"
    purpose: str
    attempt: int
    error: str


class ModelFallback(BaseEvent):
    type: Literal["model_fallback"] = "model_fallback"
    purpose: str
    from_model: str
    to_model: str
    reason: str


class FaultInjected(BaseEvent):
    type: Literal["fault_injected"] = "fault_injected"
    fault: str
    target: str
    description: str


class BudgetExhausted(BaseEvent):
    type: Literal["budget_exhausted"] = "budget_exhausted"
    budget: str
    limit: float
    message: str


class FindingDropped(BaseEvent):
    type: Literal["finding_dropped"] = "finding_dropped"
    title: str
    evidence_ref: str
    reason: str


class ReportReady(BaseEvent):
    type: Literal["report_ready"] = "report_ready"
    summary: str
    findings_by_severity: dict[str, int]


class RunFinished(BaseEvent):
    type: Literal["run_finished"] = "run_finished"
    status: str
    duration_s: float
    stats: RunStats


class RunFailed(BaseEvent):
    type: Literal["run_failed"] = "run_failed"
    error: str


Event = Annotated[
    RunStarted
    | GoalAnalyzed
    | NeedsClarification
    | PlanCreated
    | PlanRevised
    | PlanReviewed
    | StepStarted
    | StepFinished
    | ToolCall
    | ToolResultEvent
    | ToolErrorEvent
    | Verification
    | Retry
    | LLMCall
    | LLMRepair
    | ModelFallback
    | FaultInjected
    | BudgetExhausted
    | FindingDropped
    | ReportReady
    | RunFinished
    | RunFailed,
    Field(discriminator="type"),
]

EVENT_ADAPTER: TypeAdapter[Event] = TypeAdapter(Event)
TERMINAL_TYPES = {"run_finished", "run_failed"}

EventSink = Callable[[BaseEvent], None]


class EventBus:
    """Numbers events, passes them to sinks, and fans them out to subscribers.

    Sinks run synchronously and in order, so the trace file can never disagree with the order in
    which things happened. Subscribers get the full history first, which is what makes it possible
    to open the UI in the middle of a run.
    """

    def __init__(self, run_id: str, sinks: list[EventSink] | None = None) -> None:
        self.run_id = run_id
        self.history: list[BaseEvent] = []
        self._sinks = list(sinks or [])
        self._queues: set[asyncio.Queue[BaseEvent | None]] = set()
        self._closed = False

    def emit(self, event: BaseEvent) -> None:
        """Stamp and publish an event."""
        event.run_id = self.run_id
        event.seq = len(self.history) + 1
        self.history.append(event)
        for sink in self._sinks:
            sink(event)
        for queue in self._queues:
            queue.put_nowait(event)

    def close(self) -> None:
        """End every subscription. Later subscribers get the history and then end."""
        self._closed = True
        for queue in self._queues:
            queue.put_nowait(None)

    async def subscribe(self, after_seq: int = 0) -> AsyncIterator[BaseEvent]:
        """Yield past events after `after_seq`, then live ones until the bus closes."""
        queue: asyncio.Queue[BaseEvent | None] = asyncio.Queue()
        for event in self.history:
            if event.seq > after_seq:
                queue.put_nowait(event)
        if self._closed:
            queue.put_nowait(None)
        self._queues.add(queue)
        try:
            while (event := await queue.get()) is not None:
                yield event
        finally:
            self._queues.discard(queue)
