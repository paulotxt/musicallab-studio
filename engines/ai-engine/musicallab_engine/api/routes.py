"""API v1 routes. Contracts in docs/API_CONTRACTS.md."""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import time
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy import select, text
from sqlalchemy.orm import Session, sessionmaker

from musicallab_engine import API_VERSION, __version__
from musicallab_engine.api.deps import get_job_manager, get_session, get_settings
from musicallab_engine.api.schemas import (
    SETTING_KEY_PATTERN,
    AudioFormatOut,
    HealthOut,
    ImportIn,
    ImportOut,
    JobOut,
    MarkerCreate,
    MarkerOut,
    MarkerUpdate,
    ProjectCreate,
    ProjectOut,
    ProjectUpdate,
    SettingIn,
    SettingOut,
    StorageOut,
    TrackOut,
)
from musicallab_engine.audio import formats
from musicallab_engine.audio.importer import JOB_TYPE as IMPORT_JOB_TYPE
from musicallab_engine.config import Settings
from musicallab_engine.db.models import (
    ACTIVE_JOB_STATUSES,
    JobStatus,
    Marker,
    ProcessingJob,
    Project,
    Setting,
    Track,
    utcnow,
)
from musicallab_engine.hardware import HardwareReport, detect_hardware
from musicallab_engine.jobs import JobAlreadyFinished, JobManager, JobNotFound
from musicallab_engine.security import InvalidSourcePath, validate_source_path

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1")

SessionDep = Annotated[Session, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_settings)]
JobManagerDep = Annotated[JobManager, Depends(get_job_manager)]

# WebView2 keeps its browser profile inside the app data dir; it is not user data.
WEBVIEW_CACHE_DIRNAME = "EBWebView"


# -- system --------------------------------------------------------------------------
@router.get("/health", response_model=HealthOut)
def health(request: Request, session: SessionDep) -> HealthOut:
    try:
        session.execute(text("SELECT 1"))
        database = "ok"
    except Exception:  # noqa: BLE001
        database = "error"
    return HealthOut(
        status="ok",
        version=__version__,
        api=API_VERSION,
        uptime_s=round(time.monotonic() - request.app.state.started_monotonic, 3),
        database=database,  # type: ignore[arg-type]
    )


@router.get("/system/hardware", response_model=HardwareReport)
def hardware(settings: SettingsDep) -> HardwareReport:
    return detect_hardware(settings.data_dir)


def _dir_size(path: Path, skip_top: frozenset[str] = frozenset()) -> int:
    total = 0
    for root, dirs, files in os.walk(path):
        if Path(root) == path and skip_top:
            dirs[:] = [d for d in dirs if d not in skip_top]
        for name in files:
            try:
                total += (Path(root) / name).stat().st_size
            except OSError:
                continue
    return total


@router.get("/system/storage", response_model=StorageOut)
def storage(settings: SettingsDep) -> StorageOut:
    usage = shutil.disk_usage(settings.data_dir)
    return StorageOut(
        data_dir=str(settings.data_dir),
        disk_total_bytes=usage.total,
        disk_free_bytes=usage.free,
        app_data_bytes=_dir_size(settings.data_dir, frozenset({WEBVIEW_CACHE_DIRNAME})),
        webview_cache_bytes=_dir_size(settings.data_dir / WEBVIEW_CACHE_DIRNAME),
    )


@router.get("/system/audio-formats", response_model=list[AudioFormatOut])
def audio_formats() -> list[AudioFormatOut]:
    return [AudioFormatOut(extension=f.extension, label=f.label) for f in formats.supported_formats()]


# -- projects ------------------------------------------------------------------------
def _get_project(session: Session, project_id: str) -> Project:
    project = session.get(Project, project_id)
    if project is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Project not found")
    return project


def _original_track(session: Session, project_id: str) -> Track | None:
    return session.scalar(
        select(Track).where(Track.project_id == project_id, Track.kind == "original").limit(1)
    )


def _project_out(project: Project, track: Track | None) -> ProjectOut:
    return ProjectOut(
        id=project.id,
        name=project.name,
        created_at=project.created_at,
        updated_at=project.updated_at,
        last_opened_at=project.last_opened_at,
        original_filename=track.original_filename if track else None,
        duration_s=track.duration_s if track else None,
        format=track.format if track else None,
    )


@router.get("/projects", response_model=list[ProjectOut])
def list_projects(
    session: SessionDep, q: Annotated[str | None, Query(max_length=200)] = None
) -> list[ProjectOut]:
    stmt = (
        select(Project, Track)
        .outerjoin(Track, (Track.project_id == Project.id) & (Track.kind == "original"))
        .order_by(Project.updated_at.desc())
    )
    if q:
        escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        stmt = stmt.where(Project.name.ilike(f"%{escaped}%", escape="\\"))
    return [_project_out(project, track) for project, track in session.execute(stmt).all()]


@router.post("/projects", response_model=ProjectOut, status_code=status.HTTP_201_CREATED)
def create_project(body: ProjectCreate, session: SessionDep) -> ProjectOut:
    project = Project(name=body.name)
    session.add(project)
    session.flush()
    return _project_out(project, None)


@router.get("/projects/{project_id}", response_model=ProjectOut)
def open_project(project_id: str, session: SessionDep) -> ProjectOut:
    project = _get_project(session, project_id)
    project.last_opened_at = utcnow()
    session.flush()
    return _project_out(project, _original_track(session, project_id))


@router.patch("/projects/{project_id}", response_model=ProjectOut)
def rename_project(project_id: str, body: ProjectUpdate, session: SessionDep) -> ProjectOut:
    project = _get_project(session, project_id)
    project.name = body.name
    project.updated_at = utcnow()
    session.flush()
    return _project_out(project, _original_track(session, project_id))


@router.delete("/projects/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_project(
    project_id: str, request: Request, settings: SettingsDep, manager: JobManagerDep
) -> Response:
    """Cancels the project's active jobs, deletes the rows, then (after commit) its directory.

    Only the copies inside the app data dir are removed; the user's original file is untouched.
    Uses its own session so the commit happens before any file is removed.
    """
    factory: sessionmaker[Session] = request.app.state.session_factory
    with factory() as session:
        if session.get(Project, project_id) is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Project not found")
        active = session.scalars(
            select(ProcessingJob.id).where(
                ProcessingJob.project_id == project_id,
                ProcessingJob.status.in_(list(ACTIVE_JOB_STATUSES)),
            )
        ).all()
    for job_id in active:
        try:
            manager.request_cancel(job_id)
            manager.wait(job_id, timeout=15)
        except (JobNotFound, JobAlreadyFinished):
            pass
        except Exception:  # noqa: BLE001 â€” a slow job must not block deletion
            logger.warning("Job %s did not stop within the timeout", job_id)
    with factory.begin() as session:
        project = session.get(Project, project_id)
        if project is not None:
            session.delete(project)
    project_dir = settings.projects_dir / project_id
    if project_dir.is_dir():
        shutil.rmtree(project_dir, onexc=lambda *_a: logger.warning("Could not remove %s", project_dir))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# -- import --------------------------------------------------------------------------
def _validated_source(raw: str) -> Path:
    try:
        return validate_source_path(raw)
    except InvalidSourcePath as exc:
        raise HTTPException(422, str(exc)) from None


def _project_name_from_file(path: Path) -> str:
    name = "".join(ch for ch in path.stem if ord(ch) >= 32).strip()[:200]
    return name or "MÃºsica importada"


def _ensure_importable(session: Session, project_id: str) -> None:
    if _original_track(session, project_id) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Este projeto jÃ¡ tem uma mÃºsica importada")
    running = session.scalar(
        select(ProcessingJob.id).where(
            ProcessingJob.project_id == project_id,
            ProcessingJob.job_type == IMPORT_JOB_TYPE,
            ProcessingJob.status.in_(list(ACTIVE_JOB_STATUSES)),
        )
    )
    if running is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "JÃ¡ existe uma importaÃ§Ã£o em andamento")


def _job_out(factory: sessionmaker[Session], job_id: str) -> JobOut:
    with factory() as session:
        job = session.get(ProcessingJob, job_id)
        assert job is not None
        return JobOut.model_validate(job)


@router.post(
    "/projects/{project_id}/import", response_model=JobOut, status_code=status.HTTP_202_ACCEPTED
)
def import_into_project(
    project_id: str, body: ImportIn, request: Request, manager: JobManagerDep
) -> JobOut:
    source = _validated_source(body.source_path)
    factory: sessionmaker[Session] = request.app.state.session_factory
    with factory() as session:
        _get_project(session, project_id)
        _ensure_importable(session, project_id)
    job_id = manager.submit(
        IMPORT_JOB_TYPE, {"project_id": project_id, "source_path": str(source)}, project_id=project_id
    )
    return _job_out(factory, job_id)


@router.post("/imports", response_model=ImportOut, status_code=status.HTTP_202_ACCEPTED)
def import_new_project(body: ImportIn, request: Request, manager: JobManagerDep) -> ImportOut:
    """Creates a project named after the file and starts importing the file into it."""
    source = _validated_source(body.source_path)
    factory: sessionmaker[Session] = request.app.state.session_factory
    with factory.begin() as session:
        project = Project(name=_project_name_from_file(source))
        session.add(project)
        session.flush()
        project_out = _project_out(project, None)
    job_id = manager.submit(
        IMPORT_JOB_TYPE,
        {"project_id": project_out.id, "source_path": str(source)},
        project_id=project_out.id,
    )
    return ImportOut(project=project_out, job=_job_out(factory, job_id))


@router.get("/projects/{project_id}/tracks", response_model=list[TrackOut])
def list_tracks(project_id: str, session: SessionDep) -> list[Track]:
    _get_project(session, project_id)
    return list(
        session.scalars(
            select(Track).where(Track.project_id == project_id).order_by(Track.created_at)
        )
    )


# -- markers -------------------------------------------------------------------------
def _get_marker(session: Session, marker_id: str) -> Marker:
    marker = session.get(Marker, marker_id)
    if marker is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Marker not found")
    return marker


@router.get("/projects/{project_id}/markers", response_model=list[MarkerOut])
def list_markers(project_id: str, session: SessionDep) -> list[Marker]:
    _get_project(session, project_id)
    return list(
        session.scalars(
            select(Marker).where(Marker.project_id == project_id).order_by(Marker.time_s)
        )
    )


@router.post(
    "/projects/{project_id}/markers", response_model=MarkerOut, status_code=status.HTTP_201_CREATED
)
def create_marker(project_id: str, body: MarkerCreate, session: SessionDep) -> Marker:
    _get_project(session, project_id)
    count = len(session.scalars(select(Marker.id).where(Marker.project_id == project_id)).all())
    marker = Marker(project_id=project_id, time_s=body.time_s, label=body.label or f"Marcador {count + 1}")
    session.add(marker)
    session.flush()
    return marker


@router.patch("/markers/{marker_id}", response_model=MarkerOut)
def update_marker(marker_id: str, body: MarkerUpdate, session: SessionDep) -> Marker:
    marker = _get_marker(session, marker_id)
    if body.time_s is not None:
        marker.time_s = body.time_s
    if body.label is not None:
        if not body.label:
            raise HTTPException(422, "label must not be blank")
        marker.label = body.label
    session.flush()
    return marker


@router.delete("/markers/{marker_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_marker(marker_id: str, session: SessionDep) -> Response:
    session.delete(_get_marker(session, marker_id))
    session.flush()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# -- jobs ----------------------------------------------------------------------------
@router.get("/jobs", response_model=list[JobOut])
def list_jobs(
    session: SessionDep,
    status_filter: Annotated[JobStatus | None, Query(alias="status")] = None,
    project_id: str | None = None,
) -> list[ProcessingJob]:
    stmt = select(ProcessingJob).order_by(ProcessingJob.created_at.desc())
    if status_filter is not None:
        stmt = stmt.where(ProcessingJob.status == status_filter)
    if project_id is not None:
        stmt = stmt.where(ProcessingJob.project_id == project_id)
    return list(session.scalars(stmt))


@router.get("/jobs/{job_id}", response_model=JobOut)
def get_job(job_id: str, session: SessionDep) -> ProcessingJob:
    job = session.get(ProcessingJob, job_id)
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Job not found")
    return job


@router.post("/jobs/{job_id}/cancel", response_model=JobOut)
def cancel_job(job_id: str, request: Request, manager: JobManagerDep) -> ProcessingJob:
    try:
        manager.request_cancel(job_id)
    except JobNotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Job not found") from None
    except JobAlreadyFinished:
        raise HTTPException(status.HTTP_409_CONFLICT, "Job already finished") from None
    with request.app.state.session_factory() as session:
        job = session.get(ProcessingJob, job_id)
        assert job is not None
        return job


# -- settings ------------------------------------------------------------------------
@router.get("/settings", response_model=dict[str, Any])
def list_settings(session: SessionDep) -> dict[str, Any]:
    return {row.key: json.loads(row.value_json) for row in session.scalars(select(Setting))}


@router.put("/settings/{key}", response_model=SettingOut)
def put_setting(key: str, body: SettingIn, session: SessionDep) -> SettingOut:
    if not re.fullmatch(SETTING_KEY_PATTERN, key):
        raise HTTPException(422, "Invalid setting key")
    encoded = json.dumps(body.value)
    if len(encoded) > 64 * 1024:
        raise HTTPException(422, "Setting value too large")
    row = session.get(Setting, key)
    if row is None:
        session.add(Setting(key=key, value_json=encoded))
    else:
        row.value_json = encoded
        row.updated_at = utcnow()
    return SettingOut(key=key, value=body.value)
