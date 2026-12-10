"""API v1 routes. Contracts in docs/API_CONTRACTS.md."""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session, sessionmaker

from musicallab_engine import API_VERSION, __version__, runtime_pack
from musicallab_engine.api.deps import get_job_manager, get_session, get_settings
from musicallab_engine.api.schemas import (
    SETTING_KEY_PATTERN,
    AnalyzeBeatsIn,
    AnalyzeBeatsOut,
    AnalyzeChordsIn,
    AnalyzeChordsOut,
    AudioFormatOut,
    ExportIn,
    ExportOut,
    BeatsEdit,
    BeatsOut,
    ChordsOut,
    HealthOut,
    ImportIn,
    ImportOut,
    JobOut,
    MarkerCreate,
    MarkerOut,
    MarkerUpdate,
    MixIn,
    ModelOut,
    PcmFileOut,
    PlaybackIn,
    ProjectCreate,
    ProjectOut,
    ProjectUpdate,
    SeparateIn,
    SeparateOut,
    SeparationOut,
    SettingIn,
    SettingOut,
    StorageOut,
    TrackOut,
)
from musicallab_engine.ai_models import catalog
from musicallab_engine.analysis import beats_job, chords_job, grid
from musicallab_engine.ai_models.downloader import JOB_TYPE as DOWNLOAD_JOB_TYPE
from musicallab_engine.ai_models.downloader import is_installed
from musicallab_engine.audio import ffmpeg as ffmpeg_tools
from musicallab_engine.audio import formats, pcm_cache
from musicallab_engine.audio.importer import JOB_TYPE as IMPORT_JOB_TYPE
from musicallab_engine.audio import stretch as native_stretch
from musicallab_engine.config import Settings
from musicallab_engine.export import encoder as export_encoder
from musicallab_engine.export import job as export_job
from musicallab_engine.db.models import (
    ACTIVE_JOB_STATUSES,
    Analysis,
    InstalledModel,
    JobStatus,
    Marker,
    ProcessingJob,
    Project,
    Separation,
    Setting,
    Track,
    utcnow,
)
from musicallab_engine.hardware import HardwareReport, detect_hardware
from musicallab_engine.jobs import JobAlreadyFinished, JobManager, JobNotFound
from musicallab_engine.security import InvalidSourcePath, validate_source_path
from musicallab_engine.separation import job as separation_job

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
        models_bytes=_dir_size(settings.models_dir),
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
        except Exception:  # noqa: BLE001 — a slow job must not block deletion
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
    return name or "Música importada"


def _ensure_importable(session: Session, project_id: str) -> None:
    if _original_track(session, project_id) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Este projeto já tem uma música importada")
    running = session.scalar(
        select(ProcessingJob.id).where(
            ProcessingJob.project_id == project_id,
            ProcessingJob.job_type == IMPORT_JOB_TYPE,
            ProcessingJob.status.in_(list(ACTIVE_JOB_STATUSES)),
        )
    )
    if running is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Já existe uma importação em andamento")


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


@router.post("/projects/{project_id}/playback", response_model=list[PcmFileOut])
def prepare_playback(project_id: str, body: PlaybackIn, session: SessionDep, settings: SettingsDep) -> list[PcmFileOut]:
    """Makes sure each listed track of the project has its PCM cache at `sample_rate` (decoding
    the missing ones in parallel, ~0.1-0.5 s per 4-min layer), then trims the other projects'
    caches to the limit. Synchronous: the answer lists files that are complete."""
    _get_project(session, project_id)
    ids = list(dict.fromkeys(body.track_ids))
    tracks = {
        t.id: t
        for t in session.scalars(select(Track).where(Track.project_id == project_id, Track.id.in_(ids)))
    }
    missing = [i for i in ids if i not in tracks]
    if missing:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Track not found in this project")
    session.expunge_all()  # the rows are only read below, from worker threads
    try:
        with ThreadPoolExecutor(max_workers=min(4, len(ids))) as pool:
            files = list(pool.map(lambda i: pcm_cache.ensure(settings, tracks[i], body.sample_rate), ids))
    except ffmpeg_tools.FFmpegNotFound as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from None
    except pcm_cache.PcmCacheError as exc:
        logger.warning("PCM cache failed for project %s: %s", project_id, exc)
        raise HTTPException(status.HTTP_409_CONFLICT, f"Não foi possível preparar o áudio: {exc}") from None
    pcm_cache.evict(settings, keep_project_id=project_id)
    return [PcmFileOut(**vars(f)) for f in files]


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


# -- AI models -----------------------------------------------------------------------
def _active_job(session: Session, job_type: str, **params: str) -> ProcessingJob | None:
    """Active job of a type whose params contain all the given key/values."""
    for job in session.scalars(
        select(ProcessingJob)
        .where(ProcessingJob.job_type == job_type, ProcessingJob.status.in_(list(ACTIVE_JOB_STATUSES)))
        .order_by(ProcessingJob.created_at)
    ):
        job_params = json.loads(job.params_json)
        if all(job_params.get(k) == v for k, v in params.items()):
            return job
    return None


def _spec_or_404(model_id: str) -> catalog.ModelSpec:
    spec = catalog.get_spec(model_id)
    if spec is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Model not found")
    return spec


def _runtime_unavailable(spec: catalog.ModelSpec) -> str | None:
    """Why the GPU pack cannot be used on this machine, or None."""
    if spec.kind != "runtime":
        return None
    if not runtime_pack.packaged():
        return "Este motor já usa o próprio PyTorch (ambiente de desenvolvimento)."
    driver = runtime_pack.driver_cuda_version()
    if driver is None:
        return "Nenhum driver NVIDIA encontrado. Sem placa NVIDIA, o app usa o processador."
    if driver < runtime_pack.MIN_DRIVER_CUDA:
        return (f"O driver NVIDIA instalado suporta até CUDA {driver // 1000}.{driver % 1000 // 10}. "
                "Atualize o driver para um com CUDA 13.0 ou mais.")
    return None


def _model_out(session: Session, settings: Settings, spec: catalog.ModelSpec) -> ModelOut:
    row = is_installed(session, spec)
    installed = row is not None and catalog.files_present(settings.models_dir, spec)
    job = _active_job(session, DOWNLOAD_JOB_TYPE, model_id=spec.id)
    reason = _runtime_unavailable(spec)
    active = runtime_pack.is_active(settings.data_dir, spec.version) if spec.kind == "runtime" else None
    return ModelOut(
        id=spec.id, family=spec.family, name=spec.name, description=spec.description,
        version=spec.version, license=spec.license, recommended=spec.recommended, kind=spec.kind,
        sources=list(spec.sources), size_bytes=spec.size_bytes, installed=installed,
        installed_at=row.installed_at if row is not None and installed else None,
        download_job=JobOut.model_validate(job) if job is not None else None,
        available=reason is None, unavailable_reason=reason, active=active,
    )


@router.get("/models", response_model=list[ModelOut])
def list_models(session: SessionDep, settings: SettingsDep) -> list[ModelOut]:
    return [_model_out(session, settings, spec) for spec in catalog.manifest().models.values()]


@router.post("/models/{model_id}/download", response_model=JobOut, status_code=status.HTTP_202_ACCEPTED)
def download_model(
    model_id: str, request: Request, settings: SettingsDep, manager: JobManagerDep
) -> JobOut:
    spec = _spec_or_404(model_id)
    factory: sessionmaker[Session] = request.app.state.session_factory
    with factory() as session:
        if is_installed(session, spec) is not None and catalog.files_present(settings.models_dir, spec):
            raise HTTPException(status.HTTP_409_CONFLICT, "Modelo já instalado")
        if (reason := _runtime_unavailable(spec)) is not None:
            raise HTTPException(status.HTTP_409_CONFLICT, reason)
        if _active_job(session, DOWNLOAD_JOB_TYPE, model_id=spec.id) is not None:
            raise HTTPException(status.HTTP_409_CONFLICT, "Download já em andamento")
    job_id = manager.submit(DOWNLOAD_JOB_TYPE, {"model_id": spec.id})
    return _job_out(factory, job_id)


@router.delete("/models/{model_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_model(model_id: str, request: Request, settings: SettingsDep) -> Response:
    """Removes the weight files and the installed row. Existing stems are kept."""
    spec = _spec_or_404(model_id)
    factory: sessionmaker[Session] = request.app.state.session_factory
    with factory.begin() as session:
        if any(
            _active_job(session, job_type, model_id=spec.id) is not None
            for job_type in (DOWNLOAD_JOB_TYPE, separation_job.JOB_TYPE, beats_job.JOB_TYPE, chords_job.JOB_TYPE)
        ):
            raise HTTPException(status.HTTP_409_CONFLICT, "O modelo está em uso")
        for row in session.scalars(select(InstalledModel).where(InstalledModel.name == spec.id)):
            session.delete(row)
        # A file shared with another installed model (e.g. HT Demucs inside "Voz refinada") stays.
        still_used = {
            catalog.file_path(settings.models_dir, other, f)
            for other in catalog.manifest().models.values()
            if other.id != spec.id and is_installed(session, other) is not None
            for f in other.files
        }
    for f in spec.files:
        path = catalog.file_path(settings.models_dir, spec, f)
        if path not in still_used:
            path.unlink(missing_ok=True)
    if spec.kind == "runtime":
        # In use by this engine: marked, and deleted at the next start (before torch loads).
        runtime_pack.remove(settings.data_dir, spec.version)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# -- separations ---------------------------------------------------------------------
def _separation_out(session: Session, separation: Separation) -> SeparationOut:
    return SeparationOut(
        id=separation.id, project_id=separation.project_id,
        source_track_id=separation.source_track_id, model_id=separation.model_id,
        model_version=separation.model_version, device=separation.device,
        processing_s=separation.processing_s, output_gain=separation.output_gain,
        params=json.loads(separation.params_json), created_at=separation.created_at,
        stems=[TrackOut.model_validate(t) for t in separation_job.stems_of(session, separation.id)],
    )


@router.get("/projects/{project_id}/separations", response_model=list[SeparationOut])
def list_separations(project_id: str, session: SessionDep) -> list[SeparationOut]:
    _get_project(session, project_id)
    rows = session.scalars(
        select(Separation).where(Separation.project_id == project_id).order_by(Separation.created_at.desc())
    )
    return [_separation_out(session, s) for s in rows]


@router.post("/projects/{project_id}/separations", response_model=SeparateOut)
def start_separation(
    project_id: str,
    body: SeparateIn,
    request: Request,
    response: Response,
    settings: SettingsDep,
    manager: JobManagerDep,
) -> SeparateOut:
    """202 with a job, or 200 with the existing separation when an identical one is cached."""
    spec = _spec_or_404(body.model_id)
    if spec.kind != "separation":
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"{spec.name} não é um modelo de separação")
    factory: sessionmaker[Session] = request.app.state.session_factory
    with factory() as session:
        _get_project(session, project_id)
        original = _original_track(session, project_id)
        if original is None:
            raise HTTPException(status.HTTP_409_CONFLICT, "Importe uma música antes de separar")
        if is_installed(session, spec) is None or not catalog.files_present(settings.models_dir, spec):
            raise HTTPException(status.HTTP_409_CONFLICT, f"O modelo {spec.name} não está instalado")
        cached = separation_job.find_cached(
            session, settings, separation_job.compute_cache_key(original, spec), project_id
        )
        if cached is not None:
            response.status_code = status.HTTP_200_OK
            return SeparateOut(job=None, separation=_separation_out(session, cached))
        if _active_job(session, separation_job.JOB_TYPE, project_id=project_id) is not None:
            raise HTTPException(status.HTTP_409_CONFLICT, "Já existe uma separação em andamento neste projeto")
    job_id = manager.submit(
        separation_job.JOB_TYPE, {"project_id": project_id, "model_id": spec.id}, project_id=project_id
    )
    response.status_code = status.HTTP_202_ACCEPTED
    return SeparateOut(job=_job_out(factory, job_id), separation=None)


@router.delete("/separations/{separation_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_separation(separation_id: str, request: Request, settings: SettingsDep) -> Response:
    factory: sessionmaker[Session] = request.app.state.session_factory
    with factory.begin() as session:
        separation = session.get(Separation, separation_id)
        if separation is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Separation not found")
        stems = separation_job.stems_of(session, separation_id)
        paths = [settings.data_dir / t.peaks_relative_path for t in stems if t.peaks_relative_path]
        stems_dir = settings.data_dir / separation.relative_dir
        project_id = separation.project_id
        stem_ids = [t.id for t in stems]
        session.expunge_all()  # stem tracks go by ON DELETE CASCADE (tracks.separation_id)
        session.execute(delete(Separation).where(Separation.id == separation_id))
    for path in paths:
        path.unlink(missing_ok=True)
    pcm_cache.remove_tracks(settings, project_id, stem_ids)
    if stems_dir.is_dir() and stems_dir.is_relative_to(settings.projects_dir):
        shutil.rmtree(stems_dir, ignore_errors=True)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# -- mixer (Phase 04) ----------------------------------------------------------------
@router.patch("/tracks/{track_id}/mix", response_model=TrackOut)
def update_track_mix(track_id: str, body: MixIn, session: SessionDep) -> Track:
    track = session.get(Track, track_id)
    if track is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Track not found")
    for field, value in body.model_dump(exclude_none=True).items():
        setattr(track, field, value)
    session.flush()
    return track


@router.post("/separations/{separation_id}/mix/reset", response_model=SeparationOut)
def reset_separation_mix(separation_id: str, session: SessionDep) -> SeparationOut:
    """Every stem of the separation back to 0 dB, centre, not muted, not soloed (one transaction)."""
    separation = session.get(Separation, separation_id)
    if separation is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Separation not found")
    for track in separation_job.stems_of(session, separation_id):
        track.gain_db, track.pan, track.muted, track.soloed = 0.0, 0.0, False, False
    session.flush()
    return _separation_out(session, separation)


# -- beats (Phase 05) ----------------------------------------------------------------
def _beats_out(row: Analysis) -> BeatsOut:
    data = json.loads(row.data_json)
    detected = data["detected"]
    return BeatsOut(
        id=row.id, project_id=row.project_id, track_id=row.track_id, model_id=data["model_id"],
        device=data["device"], processing_s=data["processing_s"], bpm=data["bpm"],
        beats_per_bar=data["beats_per_bar"], beats=data["beats"], downbeats=data["downbeats"],
        detected_bpm=grid.summary(detected["beats"], detected["downbeats"])["bpm"],  # type: ignore[arg-type]
        detected_beat_count=len(detected["beats"]), edited=data["edited"], created_at=row.created_at,
    )


def _beats_row(session: Session, analysis_id: str) -> Analysis:
    row = session.get(Analysis, analysis_id)
    if row is None or row.analysis_type != beats_job.ANALYSIS_TYPE:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Analysis not found")
    return row


@router.get("/projects/{project_id}/beats", response_model=BeatsOut | None)
def get_beats(project_id: str, session: SessionDep) -> BeatsOut | None:
    """The newest beat grid of the project, or null when it was never analysed."""
    _get_project(session, project_id)
    row = beats_job.latest(session, project_id)
    return _beats_out(row) if row is not None else None


@router.post("/projects/{project_id}/beats", response_model=AnalyzeBeatsOut)
def analyze_beats(
    project_id: str,
    body: AnalyzeBeatsIn,
    request: Request,
    response: Response,
    settings: SettingsDep,
    manager: JobManagerDep,
) -> AnalyzeBeatsOut:
    """202 with a job; 200 with the grid when this song was already analysed with this model
    (in this project, or in another one: then the detected grid is copied, edits are not)."""
    spec = _spec_or_404(body.model_id)
    if spec.kind != "beats":
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"{spec.name} não é um modelo de batidas")
    factory: sessionmaker[Session] = request.app.state.session_factory
    with factory.begin() as session:
        _get_project(session, project_id)
        original = _original_track(session, project_id)
        if original is None:
            raise HTTPException(status.HTTP_409_CONFLICT, "Importe uma música antes de analisar")
        if is_installed(session, spec) is None or not catalog.files_present(settings.models_dir, spec):
            raise HTTPException(status.HTTP_409_CONFLICT, f"O modelo {spec.name} não está instalado")
        key = beats_job.compute_cache_key(original, spec)
        cached = beats_job.find_cached(session, key, project_id)
        if cached is None and (other := beats_job.find_cached(session, key)) is not None:
            cached = beats_job.copy_for_project(session, other, project_id, original.id)
        if cached is not None:
            response.status_code = status.HTTP_200_OK
            return AnalyzeBeatsOut(job=None, beats=_beats_out(cached))
        if _active_job(session, beats_job.JOB_TYPE, project_id=project_id) is not None:
            raise HTTPException(status.HTTP_409_CONFLICT, "Já existe uma análise em andamento neste projeto")
    job_id = manager.submit(
        beats_job.JOB_TYPE, {"project_id": project_id, "model_id": spec.id}, project_id=project_id
    )
    response.status_code = status.HTTP_202_ACCEPTED
    return AnalyzeBeatsOut(job=_job_out(factory, job_id), beats=None)


@router.put("/analyses/{analysis_id}/beats", response_model=BeatsOut)
def edit_beats(analysis_id: str, body: BeatsEdit, session: SessionDep) -> BeatsOut:
    """Replaces the grid in use with the user's corrected one; the detected grid is kept."""
    row = _beats_row(session, analysis_id)
    track = session.get(Track, row.track_id) if row.track_id else None
    duration = (track.duration_s if track is not None else None) or 0.0
    try:
        beats, downbeats = grid.validate(body.beats, body.downbeats, duration)
    except grid.GridError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    data = json.loads(row.data_json)
    data.update(beats=beats, downbeats=downbeats, edited=True, **grid.summary(beats, downbeats))
    if body.beats_per_bar is not None:
        data["beats_per_bar"] = body.beats_per_bar
    row.data_json = json.dumps(data)
    session.flush()
    return _beats_out(row)


@router.post("/analyses/{analysis_id}/beats/reset", response_model=BeatsOut)
def reset_beats(analysis_id: str, session: SessionDep) -> BeatsOut:
    """Back to the grid the model detected."""
    row = _beats_row(session, analysis_id)
    data = json.loads(row.data_json)
    detected = data["detected"]
    data.update(
        beats=detected["beats"], downbeats=detected["downbeats"], edited=False,
        **grid.summary(detected["beats"], detected["downbeats"]),
    )
    row.data_json = json.dumps(data)
    session.flush()
    return _beats_out(row)


# -- chords, key and structure (Phase 06) ----------------------------------------------
def _chords_out(row: Analysis) -> ChordsOut:
    data = json.loads(row.data_json)
    return ChordsOut(
        id=row.id, project_id=row.project_id, track_id=row.track_id, model_id=data["model_id"],
        device=data["device"], processing_s=data["processing_s"], chords=data["chords"], key=data["key"],
        keys=data["keys"], sections=data["sections"], created_at=row.created_at,
    )


@router.get("/projects/{project_id}/chords", response_model=ChordsOut | None)
def get_chords(project_id: str, session: SessionDep) -> ChordsOut | None:
    """The newest chord analysis of the project, or null when it was never analysed."""
    _get_project(session, project_id)
    row = chords_job.latest(session, project_id)
    return _chords_out(row) if row is not None else None


@router.post("/projects/{project_id}/chords", response_model=AnalyzeChordsOut)
def analyze_chords(
    project_id: str,
    body: AnalyzeChordsIn,
    request: Request,
    response: Response,
    settings: SettingsDep,
    manager: JobManagerDep,
) -> AnalyzeChordsOut:
    """202 with a job; 200 with the analysis when this song was already analysed with this model
    (in this project, or in another one: then it is copied)."""
    spec = _spec_or_404(body.model_id)
    if spec.kind != "chords":
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"{spec.name} não é um modelo de acordes")
    factory: sessionmaker[Session] = request.app.state.session_factory
    with factory.begin() as session:
        _get_project(session, project_id)
        original = _original_track(session, project_id)
        if original is None:
            raise HTTPException(status.HTTP_409_CONFLICT, "Importe uma música antes de analisar")
        if is_installed(session, spec) is None or not catalog.files_present(settings.models_dir, spec):
            raise HTTPException(status.HTTP_409_CONFLICT, f"O modelo {spec.name} não está instalado")
        key = chords_job.compute_cache_key(original, spec)
        cached = chords_job.find_cached(session, key, project_id)
        if cached is None and (other := chords_job.find_cached(session, key)) is not None:
            cached = chords_job.copy_for_project(session, other, project_id, original.id)
        if cached is not None:
            response.status_code = status.HTTP_200_OK
            return AnalyzeChordsOut(job=None, chords=_chords_out(cached))
        if _active_job(session, chords_job.JOB_TYPE, project_id=project_id) is not None:
            raise HTTPException(status.HTTP_409_CONFLICT, "Já existe uma análise de acordes em andamento neste projeto")
    job_id = manager.submit(
        chords_job.JOB_TYPE, {"project_id": project_id, "model_id": spec.id}, project_id=project_id
    )
    response.status_code = status.HTTP_202_ACCEPTED
    return AnalyzeChordsOut(job=_job_out(factory, job_id), chords=None)


# -- export (ADR-022) -------------------------------------------------------------------
_JOB_ID = re.compile(r"^[0-9a-f-]{36}$")
_FORMAT_ENCODERS = {"wav": ("pcm_s16le", "pcm_s24le"), "flac": ("flac",), "mp3": ("libmp3lame",), "m4a": ("aac",)}
_missing_encoders: list[str] | None = None


def _encoders_missing_for(fmt: str) -> list[str]:
    global _missing_encoders
    if _missing_encoders is None:
        _missing_encoders = export_encoder.missing_encoders()
    return [name for name in _FORMAT_ENCODERS[fmt] if name in _missing_encoders]


@router.post("/projects/{project_id}/exports", response_model=JobOut, status_code=status.HTTP_202_ACCEPTED)
def start_export(
    project_id: str, body: ExportIn, request: Request, manager: JobManagerDep
) -> JobOut:
    """Renders the mix or the stems as the app plays them now (the body is a snapshot of the
    mixer, speed and pitch). Result: GET /projects/{id}/exports/{job_id}."""
    factory: sessionmaker[Session] = request.app.state.session_factory
    with factory() as session:
        _get_project(session, project_id)
        original = _original_track(session, project_id)
        if original is None:
            raise HTTPException(status.HTTP_409_CONFLICT, "Importe uma música antes de exportar")
        ids = [layer.track_id for layer in body.layers]
        if len(set(ids)) != len(ids) or ids[0] != original.id:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Camadas inválidas: a primeira deve ser a música original")
        for track_id in ids[1:]:
            track = session.get(Track, track_id)
            if track is None or track.project_id != project_id or track.kind != "stem":
                raise HTTPException(status.HTTP_400_BAD_REQUEST, "Camada que não é um stem deste projeto")
        if body.kind == "stems":
            if not body.stem_ids or len(set(body.stem_ids)) != len(body.stem_ids) or not set(body.stem_ids) <= set(ids[1:]):
                raise HTTPException(status.HTTP_400_BAD_REQUEST, "Escolha os stems a exportar")
        elif not any(layer.gain > 0 for layer in body.layers):
            raise HTTPException(status.HTTP_409_CONFLICT, "Nada audível na mixagem: todos os canais estão mudos")
        duration = original.duration_s or 0.0
        if body.start_s >= duration or (body.end_s is not None and body.end_s - body.start_s < 0.5):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Trecho inválido para exportar")
        if _active_job(session, export_job.JOB_TYPE, project_id=project_id) is not None:
            raise HTTPException(status.HTTP_409_CONFLICT, "Já existe uma exportação em andamento neste projeto")
    if not (body.rate == 1 and body.semitones == 0) and not native_stretch.available():
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Velocidade/tom indisponível para exportação nesta instalação")
    if missing := _encoders_missing_for(body.format):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, f"O FFmpeg desta instalação não tem o codificador {', '.join(missing)}")
    params = {"project_id": project_id, **body.model_dump()}
    job_id = manager.submit(export_job.JOB_TYPE, params, project_id=project_id)
    return _job_out(factory, job_id)


@router.get("/projects/{project_id}/exports/{job_id}", response_model=ExportOut)
def get_export(project_id: str, job_id: str, settings: SettingsDep, session: SessionDep) -> ExportOut:
    _get_project(session, project_id)
    if not _JOB_ID.fullmatch(job_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Exportação não encontrada")
    path = export_job.manifest_path(settings, project_id, job_id)
    if not path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Exportação não encontrada (substituída por outra mais nova?)")
    manifest = ExportOut.model_validate_json(path.read_text("utf-8"))
    if any(not (settings.data_dir / f.relative_path).is_file() for f in manifest.files):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Arquivos da exportação não encontrados")
    return manifest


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
