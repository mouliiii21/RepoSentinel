"""Measures a finished run from its events. Nothing here calls a model."""

from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel, ValidationError

from reposentinel.agent.events import (
    BaseEvent,
    FaultInjected,
    FindingDropped,
    LLMRepair,
    PlanCreated,
    RunFinished,
    StepFinished,
    ToolErrorEvent,
    ToolResultEvent,
)
from reposentinel.agent.report import Report
from reposentinel.tools.base import ToolInput


class CaseMetrics(BaseModel):
    """What happened in one run, in numbers."""

    run_id: str
    status: str
    plan_valid_first_try: bool | None
    steps: int
    steps_failed: int
    retries: int
    replans: int
    llm_repairs: int
    model_fallbacks: int
    tool_success_rate: float | None
    findings: int
    grounded_ratio: float | None
    fault_fired: bool
    duration_s: float
    tokens: int


def measure(
    events: list[BaseEvent], report: Report | None, input_models: Mapping[str, type[ToolInput]]
) -> CaseMetrics:
    """Compute the metrics of a run."""
    end = events[-1]
    stats = end.stats if isinstance(end, RunFinished) else None
    successes = _count(events, ToolResultEvent)
    errors = _count(events, ToolErrorEvent)
    findings = len(report.findings) if report else 0
    dropped = _count(events, FindingDropped)
    return CaseMetrics(
        run_id=end.run_id,
        status=end.status if isinstance(end, RunFinished) else "failed",
        plan_valid_first_try=_plan_was_valid(events, input_models),
        steps=len({event.step_id for event in events if isinstance(event, StepFinished)}),
        steps_failed=sum(
            isinstance(event, StepFinished) and event.status.value == "failed" for event in events
        ),
        retries=stats.retries if stats else 0,
        replans=stats.replans if stats else 0,
        llm_repairs=stats.llm_repairs if stats else 0,
        model_fallbacks=stats.model_fallbacks if stats else 0,
        tool_success_rate=_ratio(successes, successes + errors),
        findings=findings,
        grounded_ratio=_ratio(findings, findings + dropped),
        fault_fired=any(isinstance(event, FaultInjected) for event in events),
        duration_s=round((end.ts - events[0].ts).total_seconds(), 1),
        tokens=stats.tokens_in + stats.tokens_out if stats else 0,
    )


def _plan_was_valid(
    events: list[BaseEvent], input_models: Mapping[str, type[ToolInput]]
) -> bool | None:
    """Whether the first plan needed no repair and all of its arguments would pass validation."""
    for event in events:
        if isinstance(event, LLMRepair) and event.purpose == "planner":
            return False
        if isinstance(event, PlanCreated):
            return all(_args_are_valid(step.tool, step.args, input_models) for step in event.steps)
    return None


def _args_are_valid(
    tool: str, args: dict[str, Any], input_models: Mapping[str, type[ToolInput]]
) -> bool:
    try:
        input_models[tool].model_validate(args)
    except (KeyError, ValidationError):
        return False
    return True


def _count(events: list[BaseEvent], kind: type[BaseEvent]) -> int:
    return sum(isinstance(event, kind) for event in events)


def _ratio(part: int, whole: int) -> float | None:
    return round(part / whole, 2) if whole else None
