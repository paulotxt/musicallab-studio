"""`analyze_chords` job (Phase 06, ADR-020): original track -> chords, key, key changes and
sections, stored as an `analyses` row (analysis_type "chords"). Runs on the single-worker "gpu"
queue, like separation and beats.

data_json:
    chords: [{start, end, label, confidence}]     Harte labels ("C:maj", "A:min7", "G:maj/3", "N")
    key: {key, tonic, pc, mode, score, confidence, candidates} | null
    keys: [{start, end, key, tonic, pc, mode, confidence}]      key regions (modulations)
    sections: [{start, end, label}]               "A", "B"... equal letters sound alike
    model_id, model_version, model_sha256, cache_key, params, device, lstm_device, processing_s

Cache: `cache_key` = SHA-256 of (SHA-256 of the original, model, weights, parameters, code
version). Same key in the same project: answered without a job; in another project: copied.
Progress: decode 0.02-0.20, CQT 0.20-0.45, load 0.45-0.50, one step per ensemble member
0.50-0.85, chords 0.88, key and structure 0.92.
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
from musicallab_engine.analysis import chords_backend as backend
from musicallab_engine.analysis import harmony, structure
from musicallab_engine.audio import ffmpeg
from musicallab_engine.audio.importer import _Throttled
from musicallab_engine.config import Settings
from musicallab_engine.db.models import Analysis, Project, Track, utcnow
from musicallab_engine.jobs import JobContext, JobHandler
from musicallab_engine.separation import demucs_backend

logger = logging.getLogger(__name__)

JOB_TYPE = "analyze_chords"
ANALYSIS_TYPE = "chords"
MAX_DURATION_S = 30 * 60


class ChordAnalysisError(RuntimeError):
    """Analysis failed for a reason the user can act on."""


def compute_cache_key(original: Track, spec: catalog.ModelSpec) -> str:
    payload = {
        "source_sha256": original.sha256, "model": spec.id, "model_version": spec.version,
        "weights_sha256": spec.combined_sha256, "params": backend.params(),
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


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


def copy_for_project(session: Session, source: Analysis, project_id: str, track_id: str) -> Analysis:
    data = json.loads(source.data_json)
    data["device"] = "cache"
    row = Analysis(
        project_id=project_id, track_id=track_id, analysis_type=ANALYSIS_TYPE,
        data_json=json.dumps(data), engine_version=source.engine_version,
    )
    session.add(row)
    session.flush()
    return row


def analyze_harmony(chords: list[dict], cqt: Any, duration: float) -> dict[str, Any]:
    return {
        "key": harmony.global_key(chords, duration),
        "keys": harmony.key_segments(chords, duration),
        "sections": structure.segment(cqt, chords, duration),
    }


def make_chords_handler(settings: Settings, session_factory: sessionmaker[Session]) -> JobHandler:
    def handler(ctx: JobContext) -> str:
        project_id = str(ctx.params["project_id"])
        report = _Throttled(ctx)
        report(0.0, "Preparando análise", force=True)
        spec = catalog.get_spec(str(ctx.params["model_id"]))
        if spec is None or spec.kind != "chords":
            raise ChordAnalysisError("Modelo de acordes desconhecido")
        with session_factory() as session:
            if session.get(Project, project_id) is None:
                raise ChordAnalysisError("Projeto não encontrado")
            original = session.scalar(
                select(Track).where(Track.project_id == project_id, Track.kind == "original").limit(1)
            )
            if original is None:
                raise ChordAnalysisError("Importe uma música antes de analisar")
            if is_installed(session, spec) is None or not catalog.files_present(settings.models_dir, spec):
                raise ChordAnalysisError(f"O modelo {spec.name} não está instalado")
            session.expunge(original)
            key = compute_cache_key(original, spec)
            if (same := find_cached(session, key, project_id)) is not None:
                return same.id
        duration = original.duration_s or 0.0
        if duration > MAX_DURATION_S:
            raise ChordAnalysisError(f"Música longa demais ({duration / 60:.0f} min; limite {MAX_DURATION_S // 60} min)")

        started = time.monotonic()
        report(0.02, "Decodificando a música", force=True)
        try:
            mono = ffmpeg.decode_pcm(
                settings.data_dir / original.relative_path, backend.SAMPLE_RATE, 1, duration,
                on_progress=lambda p: report(0.02 + 0.18 * p, "Decodificando a música"),
            )[0]
        except ffmpeg.FFmpegError as exc:
            raise ChordAnalysisError(f"Falha ao decodificar a música ({exc})") from None
        ctx.check_cancelled()
        report(0.20, "Calculando o espectro (CQT)", force=True)
        features = backend.cqt(mono)
        del mono
        ctx.check_cancelled()
        report(0.45, f"Carregando o modelo {spec.name}", force=True)
        nets = backend.load(settings.models_dir, spec)
        ctx.check_cancelled()

        def run(device: str, where: str) -> tuple[list[Any], str]:
            return backend.infer(
                nets, features, device,
                lambda i, n: report(0.50 + 0.35 * i / n, f"Reconhecendo acordes{where}: modelo {i} de {n}", force=i == n),
                ctx.check_cancelled,
            )

        device = demucs_backend.best_device()
        try:
            probs, lstm_device = run(device, "")
        except demucs_backend.GpuOutOfMemory:
            logger.warning("CUDA out of memory; retrying chord analysis on CPU")
            device = "cpu"
            probs, lstm_device = run(device, " na CPU")
        report(0.88, "Montando a sequência de acordes", force=True)
        chords = backend.decode(probs, duration)
        del probs
        ctx.check_cancelled()
        report(0.92, "Tonalidade e estrutura", force=True)
        extra = analyze_harmony(chords, features, duration)
        data = {
            "chords": chords, **extra,
            "model_id": spec.id, "model_version": spec.version, "model_sha256": spec.combined_sha256,
            "cache_key": key, "params": backend.params(), "device": device, "lstm_device": lstm_device,
            "processing_s": round(time.monotonic() - started, 3),
        }
        report(0.97, "Gravando", force=True)
        with session_factory.begin() as session:
            if session.get(Project, project_id) is None or session.get(Track, original.id) is None:
                raise ChordAnalysisError("O projeto ou a música foi removido durante a análise")
            row = Analysis(
                project_id=project_id, track_id=original.id, analysis_type=ANALYSIS_TYPE,
                data_json=json.dumps(data), engine_version=f"lv_chordia-{spec.version}",
                confidence=extra["key"]["confidence"] if extra["key"] else None,
            )
            session.add(row)
            session.flush()
            project = session.get(Project, project_id)
            assert project is not None
            project.updated_at = utcnow()
            logger.info("Chords for project %s: %d segments, key %s, %d sections on %s",
                        project_id, len(chords), extra["key"] and extra["key"]["key"], len(extra["sections"]), device)
            return row.id

    return handler
