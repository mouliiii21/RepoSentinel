import os

_DEV_ORIGINS = ["http://localhost:5173", "http://127.0.0.1:5173"]
_DEV_ORIGINS += [o.strip() for o in os.getenv("CORS_ORIGINS", "").split(",") if o.strip()]

"""The FastAPI application."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse
from fastapi.staticfiles import StaticFiles

from reposentinel import __version__
from reposentinel.api.manager import AuditRunner, RunManager
from reposentinel.api.routes import router
from reposentinel.config import PROJECT_ROOT, Settings, get_settings
from reposentinel.logging_setup import configure_logging
from reposentinel.runner import run_audit

FRONTEND_DIST = PROJECT_ROOT / "frontend" / "dist"
_DEV_ORIGINS = ["http://localhost:5173", "http://127.0.0.1:5173"]


def create_app(settings: Settings | None = None, runner: AuditRunner = run_audit) -> FastAPI:
    """Build the app. Tests pass their own settings and a fake runner."""
    settings = settings or get_settings()
    manager = RunManager(settings, runner)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        configure_logging(settings.log_level)
        yield
        await manager.shutdown()

    app = FastAPI(title="RepoSentinel", version=__version__, lifespan=lifespan)
    app.state.manager = manager
    app.state.settings = settings
    app.add_middleware(
        CORSMiddleware, allow_origins=_DEV_ORIGINS, allow_methods=["*"], allow_headers=["*"]
    )
    app.include_router(router)
    _serve_frontend(app)
    return app


def _serve_frontend(app: FastAPI) -> None:
    """Serve the built frontend, so a reviewer needs only one server."""
    if FRONTEND_DIST.is_dir():
        app.mount("/", StaticFiles(directory=FRONTEND_DIST, html=True), name="frontend")
        return

    @app.get("/", response_class=PlainTextResponse)
    async def not_built() -> str:
        return (
            "The API is running, but the frontend has not been built.\n"
            "Run `npm install` and `npm run build` in the frontend directory, then restart.\n"
        )
