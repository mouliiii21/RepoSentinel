"""Starts runs in the background and gives access to live and past ones."""

import asyncio
import json
import re
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel

from reposentinel.agent.events import (
    BaseEvent,
    EventBus,
    GoalAnalyzed,
    ReportReady,
    RunFailed,
    RunFinished,
    RunStarted,
)
from reposentinel.agent.loop import RunOutcome
from reposentinel.config import Settings
from reposentinel.faults import FaultMode
from reposentinel.runner import create_bus, run_audit
from reposentinel.trace import REPORT_JSON, REPORT_MARKDOWN, TRACE_FILE, read_trace

_RUN_ID = re.compile(r"\d{8}-\d{6}-[0-9a-f]{4}")
_MAX_HISTORY = 50

AuditRunner = Callable[[str, Settings, EventBus, FaultMode | None], Awaitable[RunOutcome]]


class TooManyRuns(Exception):
    """The limit on concurrent runs has been reached."""


class UnknownRun(Exception):
    """There is no such run."""


class RunSummary(BaseModel):
    """One line of the run history."""

    run_id: str
    goal: str
    status: str
    started_at: datetime
    repo: str | None = None
    inject_failure: str | None = None
    duration_s: float | None = None
    findings_by_severity: dict[str, int] = {}


class RunManager:
    """Keeps track of live runs. Past runs live on disk and need no bookkeeping."""

    def __init__(self, settings: Settings, runner: AuditRunner = run_audit) -> None:
        self._settings = settings
        self._runner = runner
        self._live: dict[str, EventBus] = {}
        self._tasks: set[asyncio.Task[RunOutcome]] = set()

    def start(self, goal: str, fault: FaultMode | None) -> str:
        """Start a run and return its id at once."""
        if len(self._live) >= self._settings.max_concurrent_runs:
            raise TooManyRuns
        bus = create_bus(self._settings)
        self._live[bus.run_id] = bus
        task = asyncio.create_task(self._runner(goal, self._settings, bus, fault))
        # A reference is kept because asyncio only holds weak ones to running tasks.
        self._tasks.add(task)

        def finished(done: asyncio.Task[RunOutcome]) -> None:
            self._tasks.discard(done)
            self._live.pop(bus.run_id, None)

        task.add_done_callback(finished)
        return bus.run_id

    async def events(self, run_id: str, after_seq: int = 0) -> AsyncIterator[BaseEvent]:
        """Yield the events of a run, past ones first. Ends when the run does."""
        bus = self._live.get(run_id)
        if bus:
            async for event in bus.subscribe(after_seq):
                yield event
            return
        for event in await asyncio.to_thread(lambda: list(read_trace(self.run_dir(run_id)))):
            if event.seq > after_seq:
                yield event

    async def history(self) -> list[RunSummary]:
        """Return recent runs, newest first."""
        return await asyncio.to_thread(self._read_history)

    def run_dir(self, run_id: str) -> Path:
        """Return the directory of a run.

        The id comes from a URL and becomes a path, so its exact form is checked first.
        """
        path = self._settings.runs_dir / run_id
        if not _RUN_ID.fullmatch(run_id) or not (path / TRACE_FILE).is_file():
            raise UnknownRun(run_id)
        return path

    async def report_json(self, run_id: str) -> str | None:
        """Return the report as JSON text, or None if the run has none."""
        return await self._read(run_id, REPORT_JSON)

    async def report_markdown(self, run_id: str) -> str | None:
        """Return the report as Markdown, or None if the run has none."""
        return await self._read(run_id, REPORT_MARKDOWN)

    async def shutdown(self) -> None:
        """Cancel live runs, which makes them clean up their clones."""
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _read(self, run_id: str, name: str) -> str | None:
        path = self.run_dir(run_id) / name

        def read() -> str | None:
            return path.read_text(encoding="utf-8") if path.is_file() else None

        return await asyncio.to_thread(read)

    def _read_history(self) -> list[RunSummary]:
        if not self._settings.runs_dir.is_dir():
            return []
        directories = sorted(
            (p for p in self._settings.runs_dir.iterdir() if _RUN_ID.fullmatch(p.name)),
            reverse=True,
        )
        summaries = (self._summarize(path) for path in directories[:_MAX_HISTORY])
        return [summary for summary in summaries if summary]

    def _summarize(self, run_dir: Path) -> RunSummary | None:
        try:
            events = list(read_trace(run_dir))
        except OSError:
            return None
        started = next((e for e in events if isinstance(e, RunStarted)), None)
        if started is None:
            return None
        summary = RunSummary(
            run_id=run_dir.name,
            goal=started.goal,
            status="running" if run_dir.name in self._live else "interrupted",
            started_at=started.ts,
            inject_failure=started.inject_failure,
        )
        for event in events:
            match event:
                case GoalAnalyzed():
                    summary.repo = event.analysis.repo_url
                case ReportReady():
                    summary.findings_by_severity = event.findings_by_severity
                case RunFinished():
                    summary.status = event.status
                    summary.duration_s = event.duration_s
                case RunFailed():
                    summary.status = "failed"
        return summary


def to_sse(event: BaseEvent) -> str:
    """Format an event for a server-sent event stream."""
    return f"id: {event.seq}\ndata: {json.dumps(event.model_dump(mode='json'))}\n\n"
