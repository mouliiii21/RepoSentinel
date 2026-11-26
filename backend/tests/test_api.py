import asyncio
import json

import httpx
import pytest
from fakes import GOAL, FakeLLM, run_agent
from test_loop import repo_dir  # noqa: F401

from reposentinel.agent.events import RunFailed, RunFinished, RunStarted
from reposentinel.agent.loop import RunOutcome, RunStatus
from reposentinel.agent.state import RunStats
from reposentinel.api import routes
from reposentinel.api.app import create_app
from reposentinel.config import Settings
from reposentinel.faults import FaultMode
from reposentinel.llm.client import LLMError, LLMErrorKind
from reposentinel.trace import save_report


class FakeRunner:
    """Stands in for a real audit. It can be held in the middle of a run."""

    def __init__(self):
        self.calls = []
        self.gate = asyncio.Event()
        self.gate.set()
        self.report = None

    async def __call__(self, goal, settings, bus, fault):
        self.calls.append((goal, fault))
        bus.emit(RunStarted(goal=goal, inject_failure=fault, models=["m"], prompt_version="1"))
        try:
            await self.gate.wait()
        except asyncio.CancelledError:
            bus.emit(RunFailed(error="The run was cancelled"))
            raise
        finally:
            if self.report:
                save_report(settings.runs_dir / bus.run_id, self.report)
            if self.gate.is_set():
                bus.emit(RunFinished(status="completed", duration_s=1, stats=RunStats()))
            bus.close()
        return RunOutcome(bus.run_id, RunStatus.COMPLETED)


@pytest.fixture
def runner():
    return FakeRunner()


@pytest.fixture
def app(tmp_path, runner):
    settings = Settings(_env_file=None, runs_dir=tmp_path / "runs", max_concurrent_runs=1)
    return create_app(settings, runner)


@pytest.fixture
async def client(app):
    transport = httpx.ASGITransport(app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


async def start(client, **body):
    response = await client.post("/api/runs", json={"goal": GOAL} | body)
    assert response.status_code == 202
    return response.json()["run_id"]


async def stream(client, run_id, **headers):
    response = await client.get(f"/api/runs/{run_id}/events", headers=headers)
    assert response.headers["content-type"].startswith("text/event-stream")
    blocks = response.text.strip().split("\n\n")
    assert blocks[-1].startswith("event: end")
    return [json.loads(block.split("data: ")[1])["type"] for block in blocks[:-1]]


async def test_a_run_starts_in_the_background_and_streams_to_its_end(client, runner):
    run_id = await start(client, inject_failure="tool_timeout")
    assert await stream(client, run_id) == ["run_started", "run_finished"]
    assert runner.calls == [(GOAL, FaultMode.TOOL_TIMEOUT)]


async def test_a_late_subscriber_sees_the_past_and_then_the_present(client, runner):
    runner.gate.clear()
    run_id = await start(client)
    await asyncio.sleep(0.01)
    late = asyncio.create_task(stream(client, run_id))
    await asyncio.sleep(0.01)
    assert not late.done()
    runner.gate.set()
    assert await late == ["run_started", "run_finished"]


async def test_a_finished_run_is_replayed_from_disk(client):
    run_id = await start(client)
    await stream(client, run_id)
    await asyncio.sleep(0)
    assert await stream(client, run_id) == ["run_started", "run_finished"]


async def test_reconnecting_skips_events_already_seen(client):
    run_id = await start(client)
    await stream(client, run_id)
    assert await stream(client, run_id, **{"Last-Event-ID": "1"}) == ["run_finished"]


async def test_concurrent_runs_are_limited(client, runner):
    runner.gate.clear()
    await start(client)
    response = await client.post("/api/runs", json={"goal": GOAL})
    assert response.status_code == 429
    runner.gate.set()
    await asyncio.sleep(0.01)
    await start(client)


@pytest.mark.parametrize(
    "body", [{}, {"goal": ""}, {"goal": "x" * 2001}, {"goal": GOAL, "inject_failure": "nope"}]
)
async def test_bad_requests_are_rejected(client, body):
    assert (await client.post("/api/runs", json=body)).status_code == 422


@pytest.mark.parametrize(
    "run_id", ["20260101-000000-abcd", "..", "..%2F..%2Fsecrets", "not-a-run", "%00"]
)
@pytest.mark.parametrize("suffix", ["events", "report", "report.md"])
async def test_unknown_and_hostile_run_ids_are_not_found(client, run_id, suffix):
    response = await client.get(f"/api/runs/{run_id}/{suffix}")
    assert response.status_code == 404


async def test_reports_are_served(client, runner, repo_dir):  # noqa: F811
    runner.report = (await run_agent(FakeLLM(), repo_dir)).report
    run_id = await start(client)
    await stream(client, run_id)
    assert (await client.get(f"/api/runs/{run_id}/report")).json()["goal"] == GOAL
    markdown = await client.get(f"/api/runs/{run_id}/report.md")
    assert markdown.text.startswith("# Audit report")
    assert "attachment" in markdown.headers["content-disposition"]


async def test_a_run_without_a_report_says_so(client):
    run_id = await start(client)
    await stream(client, run_id)
    assert (await client.get(f"/api/runs/{run_id}/report")).status_code == 404


async def test_history_lists_runs_and_their_state(client, runner, app):
    assert (await client.get("/api/runs")).json() == []
    run_id = await start(client)
    await stream(client, run_id)
    runner.gate.clear()
    await start(client)
    await asyncio.sleep(0.01)
    states = {run["status"] for run in (await client.get("/api/runs")).json()}
    assert states == {"completed", "running"}
    await app.state.manager.shutdown()
    states = {run["status"] for run in (await client.get("/api/runs")).json()}
    assert states == {"completed", "failed"}


async def test_a_run_cut_off_by_a_crash_is_shown_as_interrupted(client, app):
    run_id = await start(client)
    await stream(client, run_id)
    trace = app.state.settings.runs_dir / run_id / "trace.jsonl"
    trace.write_text(trace.read_text().splitlines()[0] + "\n")
    assert (await client.get("/api/runs")).json()[0]["status"] == "interrupted"


async def test_faults_are_listed(client):
    faults = (await client.get("/api/faults")).json()
    assert {item["mode"] for item in faults} == set(FaultMode)
    assert all(item["description"] for item in faults)


async def test_health_without_a_key_is_degraded(client):
    body = (await client.get("/api/health")).json()
    assert body["status"] == "degraded"
    assert body["api_key_configured"] is False
    assert "GROQ_API_KEY" in body["error"]


async def test_health_reports_missing_models_and_is_cached(client, monkeypatch):
    calls = []

    async def check(settings):
        calls.append(1)
        return ["openai/gpt-oss-120b"]

    monkeypatch.setattr(routes, "unavailable_models", check)
    for _ in range(2):
        body = (await client.get("/api/health")).json()
        assert body["status"] == "degraded"
        assert body["unavailable_models"] == ["openai/gpt-oss-120b"]
    assert len(calls) == 1


async def test_health_survives_a_provider_outage(client, monkeypatch):
    async def check(settings):
        raise LLMError(LLMErrorKind.SERVER_ERROR, "down")

    monkeypatch.setattr(routes, "unavailable_models", check)
    assert (await client.get("/api/health")).json()["error"] == "down"
