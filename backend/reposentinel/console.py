"""Renders events in the terminal as they happen."""

import json
from collections.abc import Callable
from typing import Any

from rich.console import Console, Group
from rich.markup import escape
from rich.panel import Panel
from rich.status import Status
from rich.table import Table
from rich.text import Text

from reposentinel.agent.events import (
    BaseEvent,
    BudgetExhausted,
    FaultInjected,
    FindingDropped,
    GoalAnalyzed,
    LLMCall,
    LLMRepair,
    ModelFallback,
    NeedsClarification,
    PlanCreated,
    PlanReviewed,
    PlanRevised,
    ReportReady,
    Retry,
    RunFailed,
    RunFinished,
    RunStarted,
    StepFinished,
    StepStarted,
    ToolCall,
    ToolErrorEvent,
    ToolResultEvent,
    Verification,
)
from reposentinel.agent.report import Report
from reposentinel.agent.state import Step

_VERDICT_COLORS = {
    "continue": "green",
    "retry_with_changes": "yellow",
    "replan": "magenta",
    "skip": "bright_black",
}
_STATUS_COLORS = {
    "done": "green",
    "retried": "yellow",
    "skipped": "bright_black",
    "failed": "red",
    "pending": "bright_black",
    "running": "cyan",
}
_SEVERITY_COLORS = {
    "critical": "bold red",
    "high": "red",
    "medium": "yellow",
    "low": "cyan",
    "info": "bright_black",
}
_SUMMARY_LINES = 12


class ConsoleRenderer:
    """Prints one block per event, with a spinner while the agent is busy."""

    def __init__(self, console: Console) -> None:
        self._console = console
        self._status: Status = console.status("Reading the goal")
        self._handlers: dict[type[BaseEvent], Callable[[Any], None]] = {
            RunStarted: self._run_started,
            GoalAnalyzed: self._goal_analyzed,
            NeedsClarification: self._needs_clarification,
            PlanCreated: self._plan_created,
            PlanRevised: self._plan_revised,
            PlanReviewed: self._plan_reviewed,
            StepStarted: self._step_started,
            StepFinished: self._step_finished,
            ToolCall: self._tool_call,
            ToolResultEvent: self._tool_result,
            ToolErrorEvent: self._tool_error,
            Verification: self._verification,
            Retry: self._retry,
            LLMCall: self._llm_call,
            LLMRepair: self._llm_repair,
            ModelFallback: self._model_fallback,
            FaultInjected: self._fault_injected,
            BudgetExhausted: self._budget_exhausted,
            FindingDropped: self._finding_dropped,
            ReportReady: self._report_ready,
            RunFinished: self._run_finished,
            RunFailed: self._run_failed,
        }

    def start(self) -> None:
        """Show the spinner."""
        self._status.start()

    def stop(self) -> None:
        """Remove the spinner."""
        self._status.stop()

    def render(self, event: BaseEvent) -> None:
        """Print an event."""
        self._handlers[type(event)](event)

    def report(self, report: Report) -> None:
        """Print the final report in short form."""
        self._console.print()
        self._console.print(Panel(escape(report.summary), title="Summary", border_style="green"))
        if report.findings:
            table = Table(title="Findings", show_lines=False, expand=True)
            for name, width in (("Id", 4), ("Severity", 9), ("Category", 15)):
                table.add_column(name, min_width=width, no_wrap=True)
            table.add_column("Finding", ratio=3)
            table.add_column("Where", ratio=2)
            table.add_column("Evidence", no_wrap=True)
            for item in report.findings:
                where = f"{item.file or ''}{f':{item.line}' if item.line else ''}"
                severity = f"[{_SEVERITY_COLORS[item.severity]}]{item.severity}[/]"
                table.add_row(
                    item.id,
                    severity,
                    item.category,
                    escape(item.title),
                    escape(where),
                    item.evidence_ref,
                )
            self._console.print(table)
        for item in report.dismissed_warnings:
            self._line(
                f"  [dim]dismissed[/] {escape(item.warning)} [dim]{escape(item.reason)} "
                f"({item.evidence_ref})[/]"
            )
        for number, item in enumerate(report.top_recommendations, start=1):
            refs = f" ({', '.join(item.finding_ids)})" if item.finding_ids else ""
            self._console.print(f"  {number}. {escape(item.action)}[dim]{refs}[/]")
        if report.recovery_log:
            lines = [
                f"{entry.step_id or entry.stage}: {entry.failure}\n"
                f"   decision: {entry.action}\n   outcome: {entry.outcome}"
                for entry in report.recovery_log
            ]
            self._console.print(
                Panel(escape("\n".join(lines)), title="Recovery log", border_style="yellow")
            )

    def _line(self, text: str) -> None:
        self._console.print(text, highlight=False)

    def _run_started(self, event: RunStarted) -> None:
        body = f"{escape(event.goal)}\n[dim]run {event.run_id}, models {', '.join(event.models)}[/]"
        if event.inject_failure:
            body += f"\n[yellow]fault injection: {event.inject_failure}[/]"
        self._console.print(Panel(body, title="RepoSentinel", border_style="cyan"))

    def _goal_analyzed(self, event: GoalAnalyzed) -> None:
        analysis = event.analysis
        self._line(f"[bold]Intent[/]  {escape(analysis.intent)}")
        if analysis.repo_url:
            self._line(f"[bold]Repo[/]    {escape(analysis.repo_url)}")
        if analysis.focus_areas:
            self._line(f"[bold]Focus[/]   {escape(', '.join(analysis.focus_areas))}")
        self._status.update("Planning")

    def _needs_clarification(self, event: NeedsClarification) -> None:
        self._console.print(
            Panel(escape(event.question), title="I need one more detail", border_style="yellow")
        )

    def _plan_created(self, event: PlanCreated) -> None:
        self._console.print(_plan_table("Plan", event.reasoning, event.steps))

    def _plan_revised(self, event: PlanRevised) -> None:
        self._line(f"[magenta]↻ Plan revised[/]  {escape(event.reason)}")
        title = f"Remaining plan (removed {len(event.removed)}, added {len(event.added)})"
        pending = [step for step in event.steps if not step.finished]
        if pending:
            self._console.print(_plan_table(title, event.reasoning, pending))
        else:
            self._line(f"  No steps remain. {escape(event.reasoning)}")

    def _plan_reviewed(self, event: PlanReviewed) -> None:
        self._console.print()
        verdict = "the evidence is enough" if event.sufficient else "more evidence is needed"
        self._line(f"[magenta]◆ Review: {verdict}.[/] {escape(event.reasoning)}")

    def _step_started(self, event: StepStarted) -> None:
        self._console.print()
        self._console.rule(f"[bold]{event.step_id}[/] {escape(event.title)}", align="left")

    def _step_finished(self, event: StepFinished) -> None:
        color = _STATUS_COLORS[event.status.value]
        self._line(f"  [{color}]■ step {event.step_id} {event.status.value}[/]")

    def _tool_call(self, event: ToolCall) -> None:
        attempt = f" [yellow](attempt {event.attempt})[/]" if event.attempt > 1 else ""
        args = escape(_show_args(event.args))
        self._line(f"  [cyan]→ {event.tool}[/]{attempt} [dim]{args}[/]")
        self._status.update(f"Running {event.tool}")

    def _tool_result(self, event: ToolResultEvent) -> None:
        seconds = event.duration_ms / 1000
        self._line(f"  [green]✓ {event.observation_id}[/] [dim]{seconds:.1f}s[/]")
        lines = event.summary.splitlines()
        for text in lines[:_SUMMARY_LINES]:
            self._console.print(Text(f"    {text[:150]}", style="dim"))
        if len(lines) > _SUMMARY_LINES:
            self._line(f"    [dim]and {len(lines) - _SUMMARY_LINES} more lines[/]")
        self._status.update("Checking the result")

    def _tool_error(self, event: ToolErrorEvent) -> None:
        error = event.error
        self._line(f"  [red]✗ {event.observation_id} {error['kind']}[/] {escape(error['message'])}")
        self._status.update("Deciding how to recover")

    def _verification(self, event: Verification) -> None:
        color = _VERDICT_COLORS.get(event.verdict, "white")
        self._line(f"  [{color}]◆ {event.verdict}[/] {escape(event.reasoning)}")
        self._status.update("Working")

    def _retry(self, event: Retry) -> None:
        changed = "with new arguments" if event.args_changed else "with the same arguments"
        wait = f" after {event.delay_s:g}s" if event.delay_s else ""
        self._line(f"  [yellow]↺ retry {changed}{wait}[/]")

    def _llm_call(self, event: LLMCall) -> None:
        tokens = f"{event.tokens_in}+{event.tokens_out} tokens"
        seconds = event.latency_ms / 1000
        self._line(f"  [dim]· {event.purpose} {event.model} {tokens} {seconds:.1f}s[/]")

    def _llm_repair(self, event: LLMRepair) -> None:
        self._line(f"  [yellow]⚒ repairing {event.purpose} output[/] {escape(event.error[:160])}")

    def _model_fallback(self, event: ModelFallback) -> None:
        self._line(
            f"  [yellow]⇄ {event.purpose}: {event.from_model} to {event.to_model}[/] "
            f"[dim]{escape(event.reason[:120])}[/]"
        )

    def _fault_injected(self, event: FaultInjected) -> None:
        self._line(
            f"  [black on yellow] FAULT INJECTED [/] [yellow]{event.fault}[/] "
            f"{escape(event.description)}"
        )

    def _budget_exhausted(self, event: BudgetExhausted) -> None:
        self._line(f"[red]■ {escape(event.message)}[/]")

    def _finding_dropped(self, event: FindingDropped) -> None:
        self._line(f"  [yellow]⊘ dropped {escape(event.title)}[/] {escape(event.reason)}")

    def _report_ready(self, event: ReportReady) -> None:
        self._status.update("Saving the report")

    def _run_finished(self, event: RunFinished) -> None:
        stats = event.stats
        self._console.print()
        self._console.print(
            Panel(
                f"tool calls {stats.tool_calls}   LLM calls {stats.llm_calls}   "
                f"retries {stats.retries}   replans {stats.replans}   "
                f"repairs {stats.llm_repairs}   fallbacks {stats.model_fallbacks}   "
                f"tokens {stats.tokens_in}+{stats.tokens_out}",
                title=f"{event.status} in {event.duration_s:.0f}s",
                border_style="green" if event.status == "completed" else "yellow",
            )
        )

    def _run_failed(self, event: RunFailed) -> None:
        self._console.print(Panel(escape(event.error), title="Run failed", border_style="red"))


def _show_args(args: dict[str, Any]) -> str:
    """Render arguments as key=value, leaving out the ones that are not set."""
    return " ".join(
        f"{key}={value if isinstance(value, str) else json.dumps(value)}"
        for key, value in args.items()
        if value is not None
    )


def _plan_table(title: str, reasoning: str, steps: list[Step]) -> Group:
    table = Table(title=title, title_justify="left", expand=True, show_lines=True)
    table.add_column("#", no_wrap=True)
    table.add_column("Step", ratio=2)
    table.add_column("Tool", ratio=2)
    table.add_column("Why", ratio=3)
    table.add_column("Expected", ratio=3)
    for step in steps:
        style = "dim" if step.finished else ""
        args = _show_args({k: v for k, v in step.args.items() if k != "repo_url"})
        tool = f"{step.tool}\n[dim]{escape(args)}[/]" if args else step.tool
        table.add_row(
            step.id,
            escape(step.title),
            tool,
            escape(step.rationale),
            escape(step.expected_outcome),
            style=style,
        )
    return Group(Text(reasoning, style="italic"), table)
