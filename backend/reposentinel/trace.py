"""Files a run leaves behind: the event trace, the observations and the report."""

import json
from collections.abc import Iterator
from pathlib import Path

from reposentinel.agent.events import EVENT_ADAPTER, BaseEvent
from reposentinel.agent.report import Report, to_markdown
from reposentinel.agent.state import Observation

TRACE_FILE = "trace.jsonl"
REPORT_JSON = "report.json"
REPORT_MARKDOWN = "report.md"
OBSERVATIONS_FILE = "observations.json"


class TraceWriter:
    """Appends each event as one JSON line.

    The file is reopened for every event and so is complete up to the last event even if the
    process is killed.
    """

    def __init__(self, run_dir: Path) -> None:
        run_dir.mkdir(parents=True, exist_ok=True)
        self._path = run_dir / TRACE_FILE

    def __call__(self, event: BaseEvent) -> None:
        with self._path.open("a", encoding="utf-8", newline="\n") as file:
            file.write(event.model_dump_json() + "\n")


def read_trace(run_dir: Path) -> Iterator[BaseEvent]:
    """Yield the events of a finished run, ignoring a last line that was cut off."""
    path = run_dir / TRACE_FILE
    with path.open(encoding="utf-8") as file:
        for line in file:
            try:
                yield EVENT_ADAPTER.validate_json(line)
            except ValueError:
                return


def save_report(run_dir: Path, report: Report) -> None:
    """Write the report as JSON and as Markdown."""
    (run_dir / REPORT_JSON).write_text(
        report.model_dump_json(indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    (run_dir / REPORT_MARKDOWN).write_text(to_markdown(report), encoding="utf-8", newline="\n")


def save_observations(run_dir: Path, observations: list[Observation]) -> None:
    """Write the complete tool outputs, so every `evidence_ref` can be looked up."""
    data = [observation.model_dump(mode="json") for observation in observations]
    (run_dir / OBSERVATIONS_FILE).write_text(
        json.dumps(data, indent=1) + "\n", encoding="utf-8", newline="\n"
    )
