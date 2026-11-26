"""Report models and the Markdown rendering of a report."""

from collections import Counter
from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, Field

from reposentinel.agent.state import RecoveryEntry, RunStats, StepStatus

MAX_FINDINGS = 10


class Category(StrEnum):
    """What kind of problem a finding is about."""

    SECURITY = "security"
    CORRECTNESS = "correctness"
    COMPLEXITY = "complexity"
    STYLE = "style"
    DEPENDENCIES = "dependencies"
    MAINTAINABILITY = "maintainability"


class Severity(StrEnum):
    """How much a finding matters to the audited project, worst first."""

    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    INFO = "info"


class FindingDraft(BaseModel):
    """A finding as the model writes it, before it has been checked against the evidence."""

    title: str
    category: Category
    file: str | None = None
    line: int | None = None
    evidence_ref: str = Field(description="Observation id such as obs_2")
    evidence_excerpt: str
    confirmed: bool = Field(
        default=False,
        description="True only if an observation shows the source here and it has this problem",
    )
    severity: Severity
    why_it_matters: str
    suggested_fix: str


class RecommendationDraft(BaseModel):
    """A recommendation that points at findings by position."""

    action: str
    finding_numbers: list[int] = []


class DismissedWarning(BaseModel):
    """An analyzer warning that turned out to be harmless once the source was read."""

    warning: str = Field(description="Rule, file and line")
    evidence_ref: str = Field(description="Observation that shows the source")
    reason: str


class ReportDraft(BaseModel):
    """The part of the report the model writes.

    The order is deliberate. Deciding first what to dismiss keeps false alarms out of the findings,
    and writing the summary last makes it agree with them.
    """

    dismissed: list[DismissedWarning]
    findings: list[FindingDraft] = Field(max_length=MAX_FINDINGS)
    top_recommendations: list[RecommendationDraft] = Field(max_length=5)
    limitations: list[str]
    summary: str


class Basis(StrEnum):
    """What a finding rests on."""

    CONFIRMED = "confirmed in code"
    READ = "code read, not confirmed"
    ANALYZER = "analyzer message only"


class Finding(BaseModel):
    """A finding whose evidence has been checked.

    `basis` is worked out by code from what the agent really read. It is None for findings that have
    no location, such as most of those about dependencies.
    """

    id: str
    title: str
    category: Category
    severity: Severity
    file: str | None
    line: int | None
    evidence_ref: str
    evidence_excerpt: str
    basis: Basis | None
    why_it_matters: str
    suggested_fix: str


class Recommendation(BaseModel):
    """An action and the findings it addresses."""

    action: str
    finding_ids: list[str]


class PlanStepReport(BaseModel):
    """What became of a planned step, and why."""

    id: str
    title: str
    tool: str
    rationale: str
    status: StepStatus
    reason: str | None


class Report(BaseModel):
    """The final result of a run."""

    goal: str
    repo: str | None
    run_id: str
    status: str
    started_at: datetime
    duration_s: float
    model_used: str
    prompt_version: str
    summary: str
    plan_overview: list[PlanStepReport]
    findings: list[Finding]
    dismissed_warnings: list[DismissedWarning]
    top_recommendations: list[Recommendation]
    recovery_log: list[RecoveryEntry]
    limitations: list[str]
    stats: RunStats

    def findings_by_severity(self) -> dict[str, int]:
        """Count findings per severity, worst first, with zeroes included."""
        counts = Counter(finding.severity for finding in self.findings)
        return {severity.value: counts[severity] for severity in Severity}


_BADGES = {
    Severity.CRITICAL: "🟥 CRITICAL",
    Severity.HIGH: "🟧 HIGH",
    Severity.MEDIUM: "🟨 MEDIUM",
    Severity.LOW: "🟦 LOW",
    Severity.INFO: "⬜ INFO",
}


def to_markdown(report: Report) -> str:
    """Render a report as Markdown."""
    sections = [
        _header(report),
        f"## Summary\n\n{report.summary}",
        _recommendations(report),
        _findings(report),
        _dismissed(report),
        _plan(report),
        _recovery(report),
        "## Limitations\n\n" + ("\n".join(f"- {item}" for item in report.limitations) or "None."),
        _stats(report),
    ]
    return "\n\n".join(sections) + "\n"


def _header(report: Report) -> str:
    return (
        f"# Audit report: {report.repo or 'no repository'}\n\n"
        f"- **Goal:** {report.goal}\n"
        f"- **Status:** {report.status}\n"
        f"- **Run:** `{report.run_id}`, started {report.started_at:%Y-%m-%d %H:%M} UTC, "
        f"took {report.duration_s:.0f}s\n"
        f"- **Model:** {report.model_used}, prompt version {report.prompt_version}"
    )


def _recommendations(report: Report) -> str:
    if not report.top_recommendations:
        return "## Top recommendations\n\nNone."
    lines = []
    for number, item in enumerate(report.top_recommendations, start=1):
        refs = f" ({', '.join(item.finding_ids)})" if item.finding_ids else ""
        lines.append(f"{number}. {item.action}{refs}")
    return "## Top recommendations\n\n" + "\n".join(lines)


def _findings(report: Report) -> str:
    if not report.findings:
        return "## Findings\n\nNone."
    parts = [f"## Findings ({len(report.findings)})"]
    for finding in report.findings:
        location = ""
        if finding.file:
            line = f":{finding.line}" if finding.line else ""
            location = f" | `{finding.file}{line}`"
        basis = f" | {finding.basis}" if finding.basis else ""
        parts.append(
            f"### {finding.id}. {finding.title}\n\n"
            f"**{_BADGES[finding.severity]}** | {finding.category}{location} "
            f"| evidence: `{finding.evidence_ref}`{basis}\n\n"
            f"{_quote(finding.evidence_excerpt)}\n\n"
            f"**Why it matters:** {finding.why_it_matters}\n\n"
            f"**Suggested fix:** {finding.suggested_fix}"
        )
    return "\n\n".join(parts)


def _dismissed(report: Report) -> str:
    if not report.dismissed_warnings:
        return "## Dismissed warnings\n\nNone."
    lines = [
        f"- **{item.warning}:** {item.reason} (`{item.evidence_ref}`)"
        for item in report.dismissed_warnings
    ]
    return "## Dismissed warnings\n\n" + "\n".join(lines)


def _plan(report: Report) -> str:
    rows = ["| Step | Tool | Status | Why |", "| --- | --- | --- | --- |"]
    for step in report.plan_overview:
        why = step.rationale + (f" Outcome: {step.reason}" if step.reason else "")
        rows.append(
            f"| {step.id}. {_cell(step.title)} | {step.tool} | {step.status} | {_cell(why)} |"
        )
    return "## What the agent did\n\n" + "\n".join(rows)


def _recovery(report: Report) -> str:
    if not report.recovery_log:
        return "## Recovery log\n\nNothing went wrong in this run."
    rows = ["| Where | What went wrong | Decision | Outcome |", "| --- | --- | --- | --- |"]
    for entry in report.recovery_log:
        times = f" (x{entry.count})" if entry.count > 1 else ""
        where = entry.step_id or entry.stage
        rows.append(
            f"| {where}{times} | {_cell(entry.failure)} | {_cell(entry.action)} "
            f"| {_cell(entry.outcome)} |"
        )
    return "## Recovery log\n\n" + "\n".join(rows)


def _stats(report: Report) -> str:
    stats = report.stats
    return (
        "## Run statistics\n\n"
        f"Tool calls {stats.tool_calls}, LLM calls {stats.llm_calls}, retries {stats.retries}, "
        f"replans {stats.replans}, output repairs {stats.llm_repairs}, "
        f"model fallbacks {stats.model_fallbacks}, "
        f"tokens {stats.tokens_in} in and {stats.tokens_out} out, "
        f"ungrounded findings dropped {stats.findings_dropped_ungrounded}, "
        f"unsupported line numbers removed {stats.locations_removed}, "
        f"severities lowered to match the evidence {stats.severities_capped}."
    )


def _quote(text: str) -> str:
    return "\n".join(f"> {line}" for line in text.splitlines()) or "> "


def _cell(text: str) -> str:
    return " ".join(text.split()).replace("|", "\\|")
