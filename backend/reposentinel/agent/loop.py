"""The agent's control loop.

    goal -> analyze -> plan -> for each step: execute, verify, then
                                 continue / retry / replan / skip
                            -> review: is the evidence enough?
                            -> report -> grounding check

The model makes every decision in this file. The code around it enforces limits, keeps the record
straight, and makes sure that a run always ends with an explanation.
"""

import asyncio
import logging
from dataclasses import dataclass
from enum import StrEnum

from reposentinel.agent.analyzer import GoalAnalyzer
from reposentinel.agent.budget import Budget, BudgetExceeded
from reposentinel.agent.events import (
    BudgetExhausted,
    GoalAnalyzed,
    NeedsClarification,
    PlanCreated,
    PlanReviewed,
    PlanRevised,
    Retry,
    RunFailed,
    RunFinished,
    StepFinished,
    StepStarted,
    Verification,
)
from reposentinel.agent.executor import Executor, retry_delay
from reposentinel.agent.planner import PlanDraft, Planner, ReviewDraft
from reposentinel.agent.recorder import RunRecorder
from reposentinel.agent.report import Report
from reposentinel.agent.reporter import Reporter
from reposentinel.agent.state import Observation, RunState, Step, StepStatus
from reposentinel.agent.verifier import Verdict, VerdictKind, Verifier
from reposentinel.llm.client import LLMError
from reposentinel.llm.structured import StructuredOutputError

logger = logging.getLogger(__name__)

_LLM_FAILURES = (LLMError, StructuredOutputError)


class RunStatus(StrEnum):
    """How a run ended."""

    COMPLETED = "completed"
    PARTIAL = "partial"
    UNABLE = "unable"
    NEEDS_CLARIFICATION = "needs_clarification"
    FAILED = "failed"


@dataclass(frozen=True)
class RunOutcome:
    """The result of a run."""

    run_id: str
    status: RunStatus
    report: Report | None = None
    question: str | None = None
    error: str | None = None


@dataclass
class AuditAgent:
    """Runs one audit from goal to report."""

    state: RunState
    recorder: RunRecorder
    analyzer: GoalAnalyzer
    planner: Planner
    executor: Executor
    verifier: Verifier
    reporter: Reporter
    _stopped_by: str | None = None

    @property
    def _budget(self) -> Budget:
        return self.recorder.budget

    async def run(self) -> RunOutcome:
        """Investigate within the limits, then report whatever was learned."""
        try:
            async with asyncio.timeout(self._budget.limits.wall_s) as deadline:
                await self._investigate()
        except BudgetExceeded as exc:
            self._stop(exc.budget, exc.limit, str(exc))
        except TimeoutError:
            if not deadline.expired():
                raise
            limit = self._budget.limits.wall_s
            self._stop("wall time", limit, f"The time budget of {limit:g}s is used up")
        except _LLM_FAILURES as exc:
            # Failures while verifying or replanning are handled where they happen. This one means
            # there is no plan, and without a plan there is nothing to report.
            return self._fail(str(exc))

        analysis = self.state.analysis
        if analysis and analysis.needs_clarification:
            return self._ask(analysis.question or "Which repository should be audited?")
        return await self._report()

    async def _investigate(self) -> None:
        state = self.state
        state.analysis = await self.analyzer.analyze(state.goal)
        self.recorder.emit(GoalAnalyzed(analysis=state.analysis))
        if state.analysis.needs_clarification:
            return
        draft = await self.planner.create(state.goal, state.analysis)
        state.add_steps(draft.steps)
        self.recorder.emit(PlanCreated(reasoning=draft.reasoning, steps=_snapshot(state.steps)))
        await self._run_pending_steps()
        if await self._review():
            await self._run_pending_steps()

    async def _run_pending_steps(self) -> None:
        while pending := self.state.pending():
            await self._run_step(pending[0])

    async def _review(self) -> bool:
        """Ask once whether the evidence is enough. Returns whether steps were added.

        Each step can look fine by itself while the whole still falls short, for example when a
        serious issue is known only from a one-line message. Nobody but the model can judge that.
        """
        if not self.state.store.any_ok or self._budget.replans_left == 0:
            return False
        if len(self.state.steps) >= self._budget.limits.plan_steps:
            return False
        try:
            draft = await self.planner.review(self.state)
        except _LLM_FAILURES as exc:
            self.recorder.failure("review", str(exc), "Reported on the evidence at hand")
            self.recorder.resolve("The evidence was not reviewed", stage="review")
            return False
        self.recorder.emit(PlanReviewed(sufficient=not draft.steps, reasoning=draft.reasoning))
        if draft.steps:
            self._apply_revision(draft, "The review found that more evidence was needed")
        return bool(draft.steps)

    async def _run_step(self, step: Step) -> None:
        """Run one step until the verifier is satisfied or gives up on it."""
        step.status = StepStatus.RUNNING
        self.recorder.emit(StepStarted(step_id=step.id, title=step.title, tool=step.tool))
        args = step.args
        while True:
            observation = await self.executor.execute(step, args)
            verdict = await self._verify(step, observation)
            self._log_problem(step, observation, verdict)

            if verdict.verdict is VerdictKind.RETRY:
                if self._budget.retries_left(step.attempts) == 0:
                    verdict.reasoning = f"No retries left. {verdict.reasoning}"
                    return self._finish_by_result(step, observation, verdict)
                new_args = verdict.new_args or args
                await self._prepare_retry(step, observation, verdict, changed=new_args != args)
                args = new_args
                continue
            if verdict.verdict is VerdictKind.REPLAN:
                return await self._replan_after(step, observation, verdict)
            if verdict.verdict is VerdictKind.SKIP:
                return self._finish(step, StepStatus.SKIPPED, verdict.reasoning)
            return self._finish_by_result(step, observation, verdict)

    async def _verify(self, step: Step, observation: Observation) -> Verdict:
        """Get a verdict. If none can be had, accept what the tool itself reported."""
        try:
            verdict = await self.verifier.verify(self.state, step, observation)
        except _LLM_FAILURES as exc:
            self.recorder.failure(
                "verification", str(exc), "Accepted the status reported by the tool", step.id
            )
            self.state.limitations.append(f"The result of step {step.id} was not verified.")
            verdict = Verdict(
                result_is_sound=observation.ok,
                verdict=VerdictKind.CONTINUE,
                reasoning=f"No verdict was available: {exc}",
            )
        self.recorder.emit(
            Verification(
                step_id=step.id,
                observation_id=observation.id,
                verdict=verdict.verdict.value,
                reasoning=verdict.reasoning,
            )
        )
        return verdict

    def _log_problem(self, step: Step, observation: Observation, verdict: Verdict) -> None:
        if observation.ok and verdict.verdict is VerdictKind.CONTINUE:
            return
        failure = observation.summary if not observation.ok else "The result was not as expected"
        action = f"{verdict.verdict.value}: {verdict.reasoning}"
        self.recorder.failure("step", failure, action, step.id)

    async def _prepare_retry(
        self, step: Step, observation: Observation, verdict: Verdict, changed: bool
    ) -> None:
        delay = retry_delay(observation, step.attempts)
        self.state.stats.retries += 1
        self.recorder.emit(
            Retry(
                step_id=step.id,
                attempt=step.attempts + 1,
                reason=verdict.reasoning,
                args_changed=changed,
                delay_s=delay,
            )
        )
        await self.executor.wait_before_retry(delay)

    async def _replan_after(self, step: Step, observation: Observation, verdict: Verdict) -> None:
        """Finish the step on its own merits, then let the planner rewrite what follows."""
        self._finish_by_result(step, observation, verdict, resolve=False)
        if self._budget.replans_left == 0:
            self.recorder.resolve("No plan revisions left", stage="step", step_id=step.id)
            return
        try:
            draft = await self.planner.revise(self.state, verdict.reasoning)
        except _LLM_FAILURES as exc:
            self.recorder.resolve(
                f"The plan could not be revised ({exc}), so it was kept",
                stage="step",
                step_id=step.id,
            )
            return
        outcome = self._apply_revision(draft, verdict.reasoning)
        self.recorder.resolve(outcome, stage="step", step_id=step.id)

    def _apply_revision(self, draft: PlanDraft | ReviewDraft, reason: str) -> str:
        """Replace the pending steps and describe what changed."""
        self._budget.spend_replan()
        self.state.stats.replans += 1
        removed, added = self.state.replace_remaining(draft.steps)
        self.recorder.emit(
            PlanRevised(
                reason=reason,
                reasoning=draft.reasoning,
                steps=_snapshot(self.state.steps),
                removed=[item.id for item in removed],
                added=[item.id for item in added],
            )
        )
        return f"Plan revised: {len(removed)} steps removed, {len(added)} added"

    def _finish_by_result(
        self, step: Step, observation: Observation, verdict: Verdict, *, resolve: bool = True
    ) -> None:
        """Set the status from what happened.

        A step whose every call failed is never recorded as done. If an earlier attempt succeeded,
        its result is still stored and usable, so a failed later attempt does not undo it.
        """
        earlier_ok = any(o.ok for o in self.state.store.all() if o.step_id == step.id)
        if observation.ok:
            status = StepStatus.RETRIED if step.attempts > 1 else StepStatus.DONE
        else:
            status = StepStatus.DONE if earlier_ok else StepStatus.FAILED
        self._finish(step, status, verdict.reasoning, resolve=resolve)

    def _finish(
        self, step: Step, status: StepStatus, reason: str | None, *, resolve: bool = True
    ) -> None:
        step.status = status
        step.status_reason = reason
        if resolve:
            outcomes = {
                StepStatus.RETRIED: f"The call succeeded on attempt {step.attempts}",
                StepStatus.DONE: "The earlier result was kept",
                StepStatus.SKIPPED: "Step skipped, the run went on",
                StepStatus.FAILED: f"Step failed, the run went on ({reason})",
            }
            self.recorder.resolve(outcomes[status], stage="step", step_id=step.id)
        self.recorder.emit(StepFinished(step_id=step.id, status=status, reason=reason))

    def _stop(self, budget: str, limit: float, message: str) -> None:
        """Close unfinished steps after a limit was hit, and say which limit it was."""
        self._stopped_by = message
        self.recorder.failure("budget", message, "Stopped and reported what was learned so far")
        self.recorder.resolve("Partial report written", stage="budget")
        self.state.limitations.append(f"The run stopped early. {message}.")
        self.recorder.emit(BudgetExhausted(budget=budget, limit=limit, message=message))
        for step in self.state.steps:
            if step.status is StepStatus.RUNNING:
                self._finish(step, StepStatus.FAILED, message)
            elif step.status is StepStatus.PENDING:
                self._finish(step, StepStatus.SKIPPED, f"Not run. {message}")

    async def _report(self) -> RunOutcome:
        status = self._status()
        self._budget.open_report_reserve()
        try:
            async with asyncio.timeout(self._budget.limits.report_wall_s):
                report = await self.reporter.write(status.value)
        except (*_LLM_FAILURES, BudgetExceeded, TimeoutError) as exc:
            reason = str(exc) or "the model did not answer in time"
            self.recorder.failure("report", reason, "Wrote a report of plain facts instead")
            self.recorder.resolve("Report written without interpretation", stage="report")
            status = RunStatus.PARTIAL
            report = self.reporter.write_without_model(status.value, reason)
        return RunOutcome(self.state.run_id, status, report=report)

    def _status(self) -> RunStatus:
        if self._stopped_by:
            return RunStatus.PARTIAL
        return RunStatus.COMPLETED if self.state.store.any_ok else RunStatus.UNABLE

    def _ask(self, question: str) -> RunOutcome:
        self.recorder.emit(NeedsClarification(question=question))
        return RunOutcome(self.state.run_id, RunStatus.NEEDS_CLARIFICATION, question=question)

    def _fail(self, error: str) -> RunOutcome:
        logger.error("Run %s failed: %s", self.state.run_id, error)
        return RunOutcome(self.state.run_id, RunStatus.FAILED, error=error)


def finish_event(
    outcome: RunOutcome, state: RunState, duration_s: float
) -> RunFinished | RunFailed:
    """Build the last event of a run."""
    if outcome.status is RunStatus.FAILED:
        return RunFailed(error=outcome.error or "unknown error")
    return RunFinished(
        status=outcome.status.value, duration_s=round(duration_s, 1), stats=state.stats
    )


def _snapshot(steps: list[Step]) -> list[Step]:
    """Copy steps into an event, so that later changes do not rewrite history."""
    return [step.model_copy(deep=True) for step in steps]
