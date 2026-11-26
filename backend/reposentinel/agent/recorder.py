"""Keeps statistics, the recovery log and the event stream in agreement with each other."""

from reposentinel.agent.budget import Budget
from reposentinel.agent.events import (
    BaseEvent,
    EventBus,
    LLMCall,
    LLMRepair,
    ModelFallback,
)
from reposentinel.agent.state import RecoveryEntry, RunState
from reposentinel.llm.client import LLMResponse


class RunRecorder:
    """The one place that updates counters, so a number in the report always has an event behind it.

    It also implements the LLM hooks, which keeps the `llm` package unaware of the agent.
    """

    def __init__(self, state: RunState, bus: EventBus, budget: Budget) -> None:
        self.state = state
        self.budget = budget
        self._bus = bus

    def emit(self, event: BaseEvent) -> None:
        """Publish an event."""
        self._bus.emit(event)

    def failure(self, stage: str, failure: str, action: str, step_id: str | None = None) -> None:
        """Log something that went wrong together with the decision taken about it.

        A repeat of the previous entry raises its count, so a busy provider cannot flood the log.
        """
        log = self.state.recovery
        last = log[-1] if log else None
        if (
            last
            and (last.stage, last.step_id, last.action) == (stage, step_id, action)
            and stage == "llm"
        ):
            last.count += 1
            return
        log.append(
            RecoveryEntry(stage=stage, step_id=step_id, failure=failure[:500], action=action[:500])
        )

    def resolve(self, outcome: str, *, stage: str, step_id: str | None = None) -> None:
        """Set the outcome of every open entry of this stage and step."""
        for entry in self.state.recovery:
            if entry.outcome == "unresolved" and (entry.stage, entry.step_id) == (stage, step_id):
                entry.outcome = outcome

    def before_llm_call(self, purpose: str) -> None:
        """Enforce the LLM budget."""
        self.budget.spend_llm_call()

    def after_llm_call(self, purpose: str, response: LLMResponse) -> None:
        """Count tokens and record which model answered."""
        stats = self.state.stats
        stats.llm_calls += 1
        stats.tokens_in += response.tokens_in
        stats.tokens_out += response.tokens_out
        if response.model not in self.state.models_used:
            self.state.models_used.append(response.model)
        self.resolve(f"{response.model} answered", stage="llm")
        self.emit(
            LLMCall(
                purpose=purpose,
                model=response.model,
                tokens_in=response.tokens_in,
                tokens_out=response.tokens_out,
                latency_ms=response.latency_ms,
            )
        )

    def on_llm_repair(self, purpose: str, attempt: int, error: str) -> None:
        """Record that the model was asked to fix its output."""
        self.state.stats.llm_repairs += 1
        self.failure(
            "llm",
            f"The {purpose} output was invalid: {error}",
            f"Sent the error back to the model for correction ({purpose})",
        )
        self.emit(LLMRepair(purpose=purpose, attempt=attempt, error=error[:500]))

    def on_fallback(self, purpose: str, from_model: str, to_model: str, reason: str) -> None:
        """Record that another model was used."""
        self.state.stats.model_fallbacks += 1
        self.failure("llm", reason, f"Used {to_model} instead of {from_model}")
        self.emit(
            ModelFallback(
                purpose=purpose, from_model=from_model, to_model=to_model, reason=reason[:300]
            )
        )
