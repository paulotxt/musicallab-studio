"""`analyze_beats` job (ADR-018): original track -> beats, downbeats, tempo and meter, stored as an
`analyses` row (analysis_type "beats"). Runs on the single-worker "gpu" queue.

data_json:
    detected: {beats, downbeats}     what the model found (kept for "restore")
    beats, downbeats                 the grid in use (equal to detected until the user edits it)
    bpm, beats_per_bar, edited
    model_id, model_version, model_sha256, cache_key, params, device, processing_s

Cache: `cache_key` = SHA-256 of (SHA-256 of the original, model, weights, parameters, code
version). Same key in the same project: answered without a job; in another project: copied.
Progress: decode 0.02-0.30, load 0.30-0.40, one step per 30 s chunk 0.40-0.95.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from musicallab_engine.ai_models import catalog
from musicallab_engine.ai_models.downloader import is_installed
from musicallab_engine.analysis import beats_backend as backend
from musicallab_engine.analysis import grid
from musicallab_engine.audio import ffmpeg
from musicallab_engine.audio.importer import _Throttled
from musicallab_engine.config import Settings
from musicallab_engine.db.models import Analysis, Project, Track, utcnow
from musicallab_engine.jobs import JobContext, JobHandler
from musicallab_engine.separation import demucs_backend

logger = logging.getLogger(__name__)

JOB_TYPE = "analyze_beats"
ANALYSIS_TYPE = "beats"
MAX_DURATION_S = 30 * 60


class BeatAnalysisError(RuntimeError):
    """Analysis failed for a reason the user can act on."""


def compute_cache_key(original: Track, spec: catalog.ModelSpec) -> str:
    payload = {
        "source_sha256": original.sha256, "model": spec.id, "model_version": spec.version,
        "weights_sha256": spec.combined_sha256, "params": backend.params(),
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def original_track(session: Session, project_id: str) -> Track | None:
    return session.scalar(
        select(Track).where(Track.project_id == project_id, Track.kind == "original").limit(1)
    )


def latest(session: Session, project_id: str) -> Analysis | None:
    return session.scalar(
        select(Analysis)
        .where(Analysis.project_id == project_id, Analysis.analysis_type == ANALYSIS_TYPE)
        .order_by(Analysis.created_at.desc())
        .limit(1)
    )


def find_cached(session: Session, cache_key: str, project_id: str | None = None) -> Analysis | None:
    stmt = select(Analysis).where(Analysis.analysis_type == ANALYSIS_TYPE).order_by(Analysis.created_at.desc())
    if project_id is not None:
        stmt = stmt.where(Analysis.project_id == project_id)
    for row in session.scalars(stmt):
        if json.loads(row.data_json).get("cache_key") == cache_key:
            return row
    return None


def build_data(beats: list[float], downbeats: list[float], meta: dict[str, Any]) -> dict[str, Any]:
    return {
        **meta,
        "detected": {"beats": beats, "downbeats": downbeats},
        "beats": beats, "downbeats": downbeats, "edited": False,
        **grid.summary(beats, downbeats),
    }


def copy_for_project(session: Session, source: Analysis, project_id: str, track_id: str) -> Analysis:
    data = json.loads(source.data_json)
    detected = data["detected"]
    meta = {k: v for k, v in data.items() if k not in {"detected", "beats", "downbeats", "edited", "bpm", "beats_per_bar"}}
    meta["device"] = "cache"
    row = Analysis(
        project_id=project_id, track_id=track_id, analysis_type=ANALYSIS_TYPE,
        data_json=json.dumps(build_data(detected["beats"], detected["downbeats"], meta)),
        engine_version=source.engine_version,
    )
    session.add(row)
    session.flush()
    return row


def make_beats_handler(settings: Settings, session_factory: sessionmaker[Session]) -> JobHandler:
    def handler(ctx: JobContext) -> str:
        project_id = str(ctx.params["project_id"])
        report = _Throttled(ctx)
        report(0.0, "Preparando análise", force=True)
        spec = catalog.get_spec(str(ctx.params["model_id"]))
        if spec is None or spec.kind != "beats":
            raise BeatAnalysisError("Modelo de batidas desconhecido")
        with session_factory() as session:
            if session.get(Project, project_id) is None:
                raise BeatAnalysisError("Projeto não encontrado")
            original = original_track(session, project_id)
            if original is None:
                raise BeatAnalysisError("Importe uma música antes de analisar")
            if is_installed(session, spec) is None or not catalog.files_present(settings.models_dir, spec):
                raise BeatAnalysisError(f"O modelo {spec.name} não está instalado")
            session.expunge(original)
            key = compute_cache_key(original, spec)
            if (same := find_cached(session, key, project_id)) is not None:
                return same.id
        duration = original.duration_s or 0.0
        if duration > MAX_DURATION_S:
            raise BeatAnalysisError(f"Música longa demais ({duration / 60:.0f} min; limite {MAX_DURATION_S // 60} min)")

        started = time.monotonic()
        report(0.02, "Decodificando a música", force=True)
        try:
            mono = ffmpeg.decode_pcm(
                settings.data_dir / original.relative_path, backend.SAMPLE_RATE, 1, duration,
                on_progress=lambda p: report(0.02 + 0.28 * p, "Decodificando a música"),
            )[0]
        except ffmpeg.FFmpegError as exc:
            raise BeatAnalysisError(f"Falha ao decodificar a música ({exc})") from None
        ctx.check_cancelled()
        report(0.30, f"Carregando o modelo {spec.name}", force=True)
        model = backend.load(settings.models_dir, spec)
        ctx.check_cancelled()

        def run(device: str, where: str) -> tuple[Any, Any]:
            return backend.analyze(
                model, mono, device,
                lambda i, n: report(0.40 + 0.55 * i / n, f"Detectando batidas{where}: trecho {i} de {n}", force=i == n),
                ctx.check_cancelled,
            )

        device = demucs_backend.best_device()
        try:
            beats, downbeats = run(device, "")
        except demucs_backend.GpuOutOfMemory:
            logger.warning("CUDA out of memory; retrying beat analysis on CPU")
            device = "cpu"
            beats, downbeats = run(device, " na CPU")
        b, d = grid.clean(beats, downbeats, duration + 1e-3)
        meta = {
            "model_id": spec.id, "model_version": spec.version, "model_sha256": spec.combined_sha256,
            "cache_key": key, "params": backend.params(), "device": device,
            "processing_s": round(time.monotonic() - started, 3),
        }
        report(0.97, "Gravando", force=True)
        with session_factory.begin() as session:
            if session.get(Project, project_id) is None or session.get(Track, original.id) is None:
                raise BeatAnalysisError("O projeto ou a música foi removido durante a análise")
            row = Analysis(
                project_id=project_id, track_id=original.id, analysis_type=ANALYSIS_TYPE,
                data_json=json.dumps(build_data(b, d, meta)), engine_version=f"beat_this-{spec.version}",
            )
            session.add(row)
            session.flush()
            project = session.get(Project, project_id)
            assert project is not None
            project.updated_at = utcnow()
            logger.info("Beats for project %s: %d beats, %s BPM on %s", project_id, len(b), grid.tempo_bpm(b), device)
            return row.id

    return handler
