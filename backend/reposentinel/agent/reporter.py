"""Writes the final report from observations, then lets the grounding check correct it."""

import logging
from datetime import UTC, datetime

from reposentinel.agent.events import FindingDropped
from reposentinel.agent.grounding import GroundingResult, ground_dismissed, ground_findings
from reposentinel.agent.recorder import RunRecorder
from reposentinel.agent.report import (
    MAX_FINDINGS,
    PlanStepReport,
    Report,
    ReportDraft,
)
from reposentinel.agent.state import Observation, RunState
from reposentinel.llm import prompts
from reposentinel.llm.client import LLMError, LLMErrorKind
from reposentinel.llm.structured import StructuredLLM

logger = logging.getLogger(__name__)

_EVIDENCE_CHARS = 13_000
_MIN_EVIDENCE_CHARS = 2_000
_ERROR_CHARS = 400


class Reporter:
    """Asks the model for a report and assembles the final version."""

    def __init__(self, llm: StructuredLLM, recorder: RunRecorder) -> None:
        self._llm = llm
        self._recorder = recorder

    async def write(self, status: str) -> Report:
        """Write the report, or raise if the model cannot be reached."""
        draft = await self._draft()
        state = self._recorder.state
        grounded = ground_findings(draft.findings, state.store)
        self._record_grounding(grounded)
        return _assemble(
            state,
            status=status,
            summary=draft.summary,
            grounded=grounded,
            draft=draft,
            limitations=[
                *draft.limitations,
                *state.limitations,
                *(
                    f"{finding.id} was rated {proposed} at first. It was lowered to "
                    f"{finding.severity}, because the source does not confirm it."
                    for finding, proposed in grounded.severity_changes
                ),
            ],
        )

    def write_without_model(self, status: str, reason: str) -> Report:
        """Build a report of plain facts when the model is unavailable.

        It makes no findings, because interpreting results is the model's job. It exists so that a
        run never ends without a record of what happened.
        """
        state = self._recorder.state
        done = sum(step.finished for step in state.steps)
        return _assemble(
            state,
            status=status,
            summary=(
                f"The report could not be written: {reason}. The agent finished {done} of "
                f"{len(state.steps)} steps and collected {len(state.store.all())} observations, "
                "which are stored with this run. They have not been interpreted."
            ),
            grounded=GroundingResult(),
            draft=None,
            limitations=["Results were collected but not interpreted.", *state.limitations],
        )

    async def _draft(self) -> ReportDraft:
        """Request the draft, with less evidence if the provider says the prompt is too large."""
        state = self._recorder.state
        budget = _EVIDENCE_CHARS
        while True:
            try:
                return await self._llm.call_json(
                    prompts.reporter_messages(
                        state.goal,
                        state.analysis.intent if state.analysis else "",
                        _describe_steps(state),
                        _render_evidence(state.store.all(), budget),
                        MAX_FINDINGS,
                        ReportDraft.model_json_schema(),
                    ),
                    ReportDraft,
                    purpose="reporter",
                    max_tokens=3500,
                    patience_s=45,
                )
            except LLMError as exc:
                if exc.kind is not LLMErrorKind.TOO_LARGE or budget // 2 < _MIN_EVIDENCE_CHARS:
                    raise
                budget //= 2
                self._recorder.failure(
                    "llm", str(exc), f"Cut the evidence in the prompt to {budget} characters"
                )

    def _record_grounding(self, grounded: GroundingResult) -> None:
        stats = self._recorder.state.stats
        stats.findings_dropped_ungrounded += len(grounded.dropped)
        stats.locations_removed += grounded.locations_removed
        stats.severities_capped += len(grounded.severity_changes)
        for dropped in grounded.dropped:
            logger.info("Dropped finding %r: %s", dropped.title, dropped.reason)
            self._recorder.emit(
                FindingDropped(
                    title=dropped.title, evidence_ref=dropped.evidence_ref, reason=dropped.reason
                )
            )


def _describe_steps(state: RunState) -> str:
    lines = [state.describe_finished()]
    if state.pending():
        lines.append(f"Not run: {state.describe_pending()}")
    return "\n".join(filter(None, lines)) or "none"


def _render_evidence(observations: list[Observation], budget: int) -> str:
    """Fit all observations into a character budget.

    Short ones are kept whole and the rest share what is left, so one long listing cannot push the
    others out. Failed calls need only a line.
    """
    limits = {
        o.id: len(o.summary) if o.ok else min(len(o.summary), _ERROR_CHARS) for o in observations
    }
    remaining = budget
    for index, observation_id in enumerate(sorted(limits, key=lambda key: limits[key])):
        share = remaining // (len(limits) - index)
        limits[observation_id] = min(limits[observation_id], share)
        remaining -= limits[observation_id]
    return "\n".join(o.for_prompt(limits[o.id]) for o in observations) or "none"


def _assemble(
    state: RunState,
    *,
    status: str,
    summary: str,
    grounded: GroundingResult,
    draft: ReportDraft | None,
    limitations: list[str],
) -> Report:
    analysis = state.analysis
    return Report(
        goal=state.goal,
        repo=analysis.repo_url if analysis else None,
        run_id=state.run_id,
        status=status,
        started_at=state.started_at,
        duration_s=round((datetime.now(UTC) - state.started_at).total_seconds(), 1),
        model_used=", ".join(state.models_used) or "none",
        prompt_version=prompts.PROMPT_VERSION,
        summary=summary,
        plan_overview=[
            PlanStepReport(
                id=step.id,
                title=step.title,
                tool=step.tool,
                rationale=step.rationale,
                status=step.status,
                reason=step.status_reason,
            )
            for step in state.steps
        ],
        findings=grounded.findings,
        dismissed_warnings=ground_dismissed(draft.dismissed, state.store) if draft else [],
        top_recommendations=grounded.recommendations(draft.top_recommendations) if draft else [],
        recovery_log=state.recovery,
        limitations=list(dict.fromkeys(limitations)),
        stats=state.stats,
    )
