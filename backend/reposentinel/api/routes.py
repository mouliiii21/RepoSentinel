"""HTTP endpoints."""

import time
from collections.abc import AsyncIterator
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from reposentinel import __version__
from reposentinel.api.manager import RunManager, RunSummary, TooManyRuns, UnknownRun, to_sse
from reposentinel.config import Settings
from reposentinel.faults import DESCRIPTIONS, FaultMode
from reposentinel.llm.client import LLMError, unavailable_models

router = APIRouter(prefix="/api")

_HEALTH_CACHE_S = 60


class RunRequest(BaseModel):
    """Body of a request to start a run."""

    goal: str = Field(min_length=3, max_length=2000)
    inject_failure: FaultMode | None = None


class RunCreated(BaseModel):
    """Identifies the run that was started."""

    run_id: str


class FaultInfo(BaseModel):
    """A fault mode the UI can offer."""

    mode: FaultMode
    description: str


class Health(BaseModel):
    """Whether the server can do useful work."""

    status: str
    version: str
    api_key_configured: bool
    models: list[str]
    unavailable_models: list[str]
    error: str | None = None


def get_manager(request: Request) -> RunManager:
    """Return the manager created with the app."""
    return request.app.state.manager


def get_app_settings(request: Request) -> Settings:
    """Return the settings the app was created with."""
    return request.app.state.settings


ManagerDep = Annotated[RunManager, Depends(get_manager)]
SettingsDep = Annotated[Settings, Depends(get_app_settings)]


@router.post("/runs", status_code=202)
async def start_run(body: RunRequest, manager: ManagerDep) -> RunCreated:
    """Start an audit in the background."""
    try:
        return RunCreated(run_id=manager.start(body.goal.strip(), body.inject_failure))
    except TooManyRuns:
        raise HTTPException(429, "Too many audits are running. Try again in a minute") from None


@router.get("/runs")
async def list_runs(manager: ManagerDep) -> list[RunSummary]:
    """List recent runs."""
    return await manager.history()


@router.get("/runs/{run_id}/events")
async def stream_events(
    run_id: str,
    manager: ManagerDep,
    last_event_id: Annotated[str | None, Header()] = None,
) -> StreamingResponse:
    """Stream the events of a run, starting with those that already happened.

    A browser that reconnects says which event it saw last, so nothing is sent twice. The final
    `end` event tells it not to reconnect.
    """
    _require(manager, run_id)
    after = int(last_event_id) if last_event_id and last_event_id.isdigit() else 0

    async def stream() -> AsyncIterator[str]:
        async for event in manager.events(run_id, after):
            yield to_sse(event)
        yield "event: end\ndata: {}\n\n"

    headers = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    return StreamingResponse(stream(), media_type="text/event-stream", headers=headers)


@router.get("/runs/{run_id}/report")
async def get_report(run_id: str, manager: ManagerDep) -> Response:
    """Return the report as JSON."""
    _require(manager, run_id)
    content = await manager.report_json(run_id)
    if content is None:
        raise HTTPException(404, "This run has no report")
    return Response(content, media_type="application/json")


@router.get("/runs/{run_id}/report.md")
async def get_report_markdown(run_id: str, manager: ManagerDep) -> Response:
    """Download the report as Markdown."""
    _require(manager, run_id)
    content = await manager.report_markdown(run_id)
    if content is None:
        raise HTTPException(404, "This run has no report")
    headers = {"Content-Disposition": f'attachment; filename="audit-{run_id}.md"'}
    return Response(content, media_type="text/markdown; charset=utf-8", headers=headers)


@router.get("/faults")
async def list_faults() -> list[FaultInfo]:
    """List the failures that can be injected."""
    return [FaultInfo(mode=mode, description=text) for mode, text in DESCRIPTIONS.items()]


@router.get("/health")
async def health(request: Request, settings: SettingsDep) -> Health:
    """Report whether the LLM provider is reachable and offers the configured models."""
    cached: tuple[float, Health] | None = getattr(request.app.state, "health", None)
    if cached and time.monotonic() - cached[0] < _HEALTH_CACHE_S:
        return cached[1]
    result = await _check_health(settings)
    request.app.state.health = (time.monotonic(), result)
    return result


async def _check_health(settings: Settings) -> Health:
    base: dict[str, Any] = {
        "version": __version__,
        "api_key_configured": settings.groq_api_key is not None,
        "models": settings.llm_models,
    }
    try:
        missing = await unavailable_models(settings)
    except LLMError as exc:
        return Health(status="degraded", unavailable_models=[], error=str(exc), **base)
    return Health(status="degraded" if missing else "ok", unavailable_models=missing, **base)


def _require(manager: RunManager, run_id: str) -> None:
    try:
        manager.run_dir(run_id)
    except UnknownRun:
        raise HTTPException(404, "No such run") from None
