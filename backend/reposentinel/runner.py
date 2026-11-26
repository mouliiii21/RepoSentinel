"""Builds an agent with real dependencies and runs it. Shared by the CLI, the API and the eval."""

import asyncio
import logging
import secrets
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path

from reposentinel.agent.analyzer import GoalAnalyzer
from reposentinel.agent.budget import Budget, BudgetLimits
from reposentinel.agent.events import (
    EventBus,
    FaultInjected,
    ReportReady,
    RunFailed,
    RunStarted,
)
from reposentinel.agent.executor import Executor
from reposentinel.agent.loop import AuditAgent, RunOutcome, RunStatus, finish_event
from reposentinel.agent.planner import Planner
from reposentinel.agent.recorder import RunRecorder
from reposentinel.agent.reporter import Reporter
from reposentinel.agent.state import RunState
from reposentinel.agent.verifier import Verifier
from reposentinel.config import Settings
from reposentinel.faults import FaultInjector, FaultMode
from reposentinel.llm.client import FallbackLLM, GroqClient, LLMClient, LLMError
from reposentinel.llm.prompts import PROMPT_VERSION
from reposentinel.llm.structured import StructuredLLM
from reposentinel.tools.registry import ToolRegistry
from reposentinel.tools.session import tool_session
from reposentinel.trace import TraceWriter, save_observations, save_report

logger = logging.getLogger(__name__)


def create_bus(settings: Settings) -> EventBus:
    """Create the event bus for a new run, with its trace file attached."""
    run_id = f"{datetime.now(UTC):%Y%m%d-%H%M%S}-{secrets.token_hex(2)}"
    return EventBus(run_id, sinks=[TraceWriter(settings.runs_dir / run_id)])


async def run_audit(
    goal: str, settings: Settings, bus: EventBus, fault: FaultMode | None = None
) -> RunOutcome:
    """Run an audit to the end. Never raises for a failed audit, only for cancellation."""
    run_dir = settings.runs_dir / bus.run_id
    bus.emit(
        RunStarted(
            goal=goal,
            inject_failure=fault.value if fault else None,
            models=settings.llm_models,
            prompt_version=PROMPT_VERSION,
        )
    )
    try:
        return await _run(goal, settings, bus, fault, run_dir)
    except LLMError as exc:
        bus.emit(RunFailed(error=str(exc)))
        return RunOutcome(bus.run_id, RunStatus.FAILED, error=str(exc))
    except asyncio.CancelledError:
        bus.emit(RunFailed(error="The run was cancelled"))
        raise
    except Exception as exc:
        logger.exception("Run %s crashed", bus.run_id)
        error = f"Unexpected error: {type(exc).__name__}: {exc}"
        bus.emit(RunFailed(error=error))
        return RunOutcome(bus.run_id, RunStatus.FAILED, error=error)
    finally:
        bus.close()


async def _run(
    goal: str, settings: Settings, bus: EventBus, fault: FaultMode | None, run_dir: Path
) -> RunOutcome:
    faults = FaultInjector(
        fault, lambda f, t, d: bus.emit(FaultInjected(fault=f, target=t, description=d))
    )
    started = time.monotonic()
    async with (
        _groq(settings) as client,
        tool_session(settings, faults.wrap_transport) as registry,
    ):
        agent = build_agent(
            goal,
            settings,
            bus,
            client=faults.wrap_llm(client),
            registry=faults.wrap_registry(registry),
        )
        outcome = await agent.run()
    if fault and not faults.fired and outcome.report:
        outcome.report.limitations.append(
            f"The fault {fault.value} was requested but never triggered, because the plan did not "
            "use the part it applies to."
        )
    await asyncio.to_thread(save_observations, run_dir, agent.state.store.all())
    if outcome.report:
        # Saved first, so that whoever hears about the report can also fetch it.
        await asyncio.to_thread(save_report, run_dir, outcome.report)
        bus.emit(
            ReportReady(
                summary=outcome.report.summary,
                findings_by_severity=outcome.report.findings_by_severity(),
            )
        )
    bus.emit(finish_event(outcome, agent.state, time.monotonic() - started))
    return outcome


def build_agent(
    goal: str,
    settings: Settings,
    bus: EventBus,
    *,
    client: LLMClient,
    registry: ToolRegistry,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> AuditAgent:
    """Wire the agent together. Tests call this with a scripted client and their own tools."""
    limits = BudgetLimits.from_settings(settings)
    state = RunState(run_id=bus.run_id, goal=goal)
    budget = Budget(limits)
    recorder = RunRecorder(state, bus, budget)
    fallback_llm = FallbackLLM(client, settings.llm_models, recorder.on_fallback, sleep)
    llm = StructuredLLM(fallback_llm, recorder)
    return AuditAgent(
        state=state,
        recorder=recorder,
        analyzer=GoalAnalyzer(llm),
        planner=Planner(llm, registry, limits.plan_steps),
        executor=Executor(registry, recorder, sleep),
        verifier=Verifier(llm, registry, budget),
        reporter=Reporter(llm, recorder),
    )


@asynccontextmanager
async def _groq(settings: Settings) -> AsyncIterator[GroqClient]:
    client = GroqClient(settings)
    try:
        yield client
    finally:
        await client.aclose()
