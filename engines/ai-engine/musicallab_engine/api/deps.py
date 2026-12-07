from __future__ import annotations

from collections.abc import Iterator

from fastapi import Request
from sqlalchemy.orm import Session

from musicallab_engine.config import Settings
from musicallab_engine.jobs import JobManager


def get_session(request: Request) -> Iterator[Session]:
    """One transaction per request: commit on success, rollback on any exception."""
    with request.app.state.session_factory.begin() as session:
        yield session


def get_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def get_job_manager(request: Request) -> JobManager:
    manager: JobManager = request.app.state.job_manager
    return manager
