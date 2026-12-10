"""FastAPI application factory: token auth, loopback Host check, uniform error bodies."""

from __future__ import annotations

import hmac
import logging
import shutil
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from starlette.exceptions import HTTPException as StarletteHTTPException

from musicallab_engine import __version__
from musicallab_engine.ai_models.downloader import JOB_TYPE as DOWNLOAD_JOB_TYPE
from musicallab_engine.ai_models.downloader import make_download_handler, remove_partial_downloads
from musicallab_engine.analysis.beats_job import JOB_TYPE as BEATS_JOB_TYPE
from musicallab_engine.analysis.beats_job import make_beats_handler
from musicallab_engine.analysis.chords_job import JOB_TYPE as CHORDS_JOB_TYPE
from musicallab_engine.analysis.chords_job import make_chords_handler
from musicallab_engine.api.routes import router
from musicallab_engine.audio.importer import JOB_TYPE as IMPORT_JOB_TYPE
from musicallab_engine.audio.importer import make_import_handler
from musicallab_engine.config import Settings
from musicallab_engine.db import create_db_engine, create_session_factory, upgrade_to_head
from musicallab_engine.export.job import JOB_TYPE as EXPORT_JOB_TYPE
from musicallab_engine.export.job import make_export_handler
from musicallab_engine.jobs import JobManager
from musicallab_engine.separation.job import JOB_TYPE as SEPARATION_JOB_TYPE
from musicallab_engine.separation.job import make_separation_handler

logger = logging.getLogger(__name__)

ALLOWED_HOSTS = frozenset({"127.0.0.1", "localhost"})
_STATUS_CODES = {
    400: "bad_request",
    401: "unauthorized",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    422: "validation_error",
}


def _error(status_code: int, message: str, code: str | None = None) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"error": {"code": code or _STATUS_CODES.get(status_code, "error"), "message": message}},
    )


def _host_without_port(host_header: str) -> str:
    host = host_header.strip().lower()
    if host.startswith("["):
        return host.split("]", 1)[0] + "]"
    return host.rsplit(":", 1)[0] if ":" in host else host


def _remove_stale_staging(settings: Settings) -> None:
    """Work areas of imports/separations interrupted by a crash (their jobs were just marked failed)."""
    for staging in settings.projects_dir.glob("*/.staging"):
        shutil.rmtree(staging, ignore_errors=True)


def create_app(settings: Settings) -> FastAPI:
    settings.ensure_dirs()
    db_engine = create_db_engine(settings.db_path)
    upgrade_to_head(db_engine)
    session_factory = create_session_factory(db_engine)
    job_manager = JobManager(session_factory)
    job_manager.register(IMPORT_JOB_TYPE, make_import_handler(settings, session_factory))
    job_manager.register(DOWNLOAD_JOB_TYPE, make_download_handler(settings, session_factory))
    job_manager.register(
        SEPARATION_JOB_TYPE, make_separation_handler(settings, session_factory), queue="gpu"
    )
    job_manager.register(BEATS_JOB_TYPE, make_beats_handler(settings, session_factory), queue="gpu")
    job_manager.register(CHORDS_JOB_TYPE, make_chords_handler(settings, session_factory), queue="gpu")
    job_manager.register(EXPORT_JOB_TYPE, make_export_handler(settings, session_factory), queue="export")
    job_manager.recover_interrupted()
    _remove_stale_staging(settings)
    remove_partial_downloads(settings)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        logger.info("Engine %s started (data_dir=%s)", __version__, settings.data_dir)
        yield
        job_manager.shutdown(wait=False)
        db_engine.dispose()
        logger.info("Engine stopped")

    app = FastAPI(
        title="MusicalLab Engine",
        version=__version__,
        docs_url=None,
        redoc_url=None,
        openapi_url="/api/v1/openapi.json",
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.db_engine = db_engine
    app.state.session_factory = session_factory
    app.state.job_manager = job_manager
    app.state.started_monotonic = time.monotonic()

    expected = f"Bearer {settings.session_token}".encode()

    @app.middleware("http")
    async def _security(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        if _host_without_port(request.headers.get("host", "")) not in ALLOWED_HOSTS:
            return _error(400, "Invalid host", "invalid_host")
        provided = request.headers.get("authorization", "").encode()
        if not hmac.compare_digest(provided, expected):
            return _error(401, "Missing or invalid session token")
        return await call_next(request)

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(_request: Request, exc: StarletteHTTPException) -> JSONResponse:
        return _error(exc.status_code, str(exc.detail))

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_request: Request, exc: RequestValidationError) -> JSONResponse:
        first = exc.errors()[0] if exc.errors() else {"msg": "Invalid request"}
        location = ".".join(str(p) for p in first.get("loc", ()))
        return _error(422, f"{location}: {first.get('msg')}" if location else str(first.get("msg")))

    @app.exception_handler(Exception)
    async def _unhandled(_request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled error", exc_info=exc)
        return _error(500, "Internal engine error", "internal_error")

    app.include_router(router)
    return app
