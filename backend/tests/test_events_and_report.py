import asyncio
from io import StringIO

from fakes import FakeLLM, finding, report, run_agent
from rich.console import Console
from test_loop import repo_dir  # noqa: F401

from reposentinel.agent.events import EVENT_ADAPTER, EventBus, NeedsClarification, PlanCreated
from reposentinel.agent.report import to_markdown
from reposentinel.console import ConsoleRenderer
from reposentinel.faults import FaultMode
from reposentinel.trace import TraceWriter, read_trace, save_observations, save_report


def question(text):
    return NeedsClarification(question=text)


async def collect(bus, after=0):
    return [event.question async for event in bus.subscribe(after)]


async def test_subscribers_get_history_then_live_events():
    bus = EventBus("r")
    bus.emit(question("one"))
    task = asyncio.create_task(collect(bus))
    await asyncio.sleep(0)
    bus.emit(question("two"))
    bus.close()
    assert await task == ["one", "two"]
    assert await collect(bus) == ["one", "two"]
    assert await collect(bus, after=1) == ["two"]


def test_the_bus_numbers_events_and_stamps_the_run():
    bus = EventBus("r")
    bus.emit(question("one"))
    bus.emit(question("two"))
    assert [(e.run_id, e.seq) for e in bus.history] == [("r", 1), ("r", 2)]


def test_trace_round_trips_and_tolerates_a_cut_off_line(tmp_path):
    bus = EventBus("r", sinks=[TraceWriter(tmp_path / "r")])
    bus.emit(question("one"))
    bus.emit(question("two"))
    with (tmp_path / "r" / "trace.jsonl").open("a", encoding="utf-8") as file:
        file.write('{"type": "needs_clar')
    assert [event.question for event in read_trace(tmp_path / "r")] == ["one", "two"]


async def test_every_event_of_a_run_survives_serialisation(repo_dir):  # noqa: F811
    run = await run_agent(FakeLLM(), repo_dir)
    for event in run.events:
        assert EVENT_ADAPTER.validate_json(event.model_dump_json()) == event


async def test_events_are_snapshots(repo_dir):  # noqa: F811
    run = await run_agent(FakeLLM(), repo_dir)
    created = next(event for event in run.events if isinstance(event, PlanCreated))
    assert {step.status.value for step in created.steps} == {"pending"}


async def test_markdown_report_has_every_section(repo_dir, tmp_path):  # noqa: F811
    run = await run_agent(FakeLLM(), repo_dir, fault=FaultMode.BAD_TOOL_ARGS)
    text = to_markdown(run.report)
    for heading in (
        "## Summary",
        "## Top recommendations",
        "## Findings (1)",
        "## Dismissed warnings",
        "## What the agent did",
        "## Recovery log",
        "## Limitations",
        "## Run statistics",
    ):
        assert heading in text
    assert "`pkg/a.py:3` | evidence: `obs_3`" in text
    assert "1. Fix the shell call (F1)" in text


async def test_markdown_tables_survive_hostile_text(repo_dir):  # noqa: F811
    nasty = report([finding(title="a | b\nc")])
    run = await run_agent(FakeLLM(reporter=[nasty]), repo_dir)
    run.report.plan_overview[0].title = "x | y\nz"
    row = next(line for line in to_markdown(run.report).splitlines() if line.startswith("| s1."))
    assert "x \\| y z" in row


async def test_report_files_are_written(repo_dir, tmp_path):  # noqa: F811
    run = await run_agent(FakeLLM(), repo_dir)
    save_report(tmp_path, run.report)
    save_observations(tmp_path, run.state.store.all())
    assert {"report.json", "report.md", "observations.json"} <= {p.name for p in tmp_path.iterdir()}


async def test_the_console_can_render_every_event(repo_dir):  # noqa: F811
    output = StringIO()
    renderer = ConsoleRenderer(Console(file=output, width=120))
    for fault in (None, FaultMode.BAD_TOOL_ARGS, FaultMode.LLM_429, FaultMode.MALFORMED_LLM_JSON):
        run = await run_agent(
            FakeLLM(reporter=[report([finding(), finding(evidence_ref="obs_9")])]),
            repo_dir,
            fault=fault,
            budget_tool_calls=3,
        )
        for event in run.events:
            renderer.render(event)
        renderer.report(run.report)
    text = output.getvalue()
    for expected in ("Plan", "FAULT INJECTED", "repairing planner", "budget", "dropped", "Summary"):
        assert expected in text
