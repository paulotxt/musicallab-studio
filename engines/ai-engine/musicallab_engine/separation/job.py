"""`separate_stems` job: original track -> one 24-bit FLAC per stem (+ waveform peaks), recorded as
a Separation with its stem Tracks. Runs on the single-worker "gpu" queue.

Layout under <data_dir>:
    projects/<project_id>/stems/<separation_id>/<stem>.flac
    projects/<project_id>/peaks/<track_id>.json
    projects/<project_id>/.staging/<job_id>/      (work area, always removed)

Cache: `cache_key` = SHA-256 over (SHA-256 of the original file, model id, hash of the weights,
parameters, Demucs version, this module's version, output format). The same key in the same
project is answered without a job (see the route); in another project the stems are copied.

Progress (measured): decode 0.02-0.10, load 0.10-0.15, one step per model segment 0.15-0.88
("vocals_refined": RoFormer chunks 0.15-0.58, Demucs segments 0.58-0.88), encode 0.88-0.94,
peaks 0.94-0.98. Cancellation is checked between segments.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import time
from datetime import timedelta
from pathlib import Path

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from musicallab_engine.ai_models import catalog
from musicallab_engine.ai_models.downloader import is_installed
from musicallab_engine.audio import ffmpeg
from musicallab_engine.audio.importer import _Throttled
from musicallab_engine.config import Settings
from musicallab_engine.db.models import Project, Separation, Track, new_id, utcnow
from musicallab_engine.jobs import JobContext, JobHandler
from musicallab_engine.separation import demucs_backend as backend
from musicallab_engine.separation import roformer_backend

logger = logging.getLogger(__name__)

JOB_TYPE = "separate_stems"
SEPARATION_CODE_VERSION = "1"
MAX_DURATION_S = 30 * 60
CLIP_LIMIT = 0.999


class SeparationError(RuntimeError):
    """Separation failed for a reason the user can act on."""


def separation_params(spec: catalog.ModelSpec | None = None) -> dict[str, object]:
    params: dict[str, object] = {"shifts": backend.SHIFTS, "overlap": backend.OVERLAP, "segment": None}
    if spec is not None and spec.pipeline == "vocals_refined":
        params["pipeline"] = spec.pipeline
        params["roformer"] = roformer_backend.params()
    return params


def output_sample_rate(track: Track) -> int:
    rate = track.sample_rate or 0
    return rate if 8000 <= rate <= 192000 else backend.SAMPLE_RATE


def compute_cache_key(original: Track, spec: catalog.ModelSpec) -> str:
    payload = {
        "source_sha256": original.sha256,
        "model": spec.id,
        "model_version": spec.version,
        "weights_sha256": spec.combined_sha256,
        "params": separation_params(spec),
        "demucs": backend.demucs_version(),
        "code": SEPARATION_CODE_VERSION,
        "output": {"codec": "flac", "bits": 24, "sample_rate": output_sample_rate(original)},
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def original_track(session: Session, project_id: str) -> Track | None:
    return session.scalar(
        select(Track).where(Track.project_id == project_id, Track.kind == "original").limit(1)
    )


def stems_of(session: Session, separation_id: str) -> list[Track]:
    return list(
        session.scalars(
            select(Track).where(Track.separation_id == separation_id).order_by(Track.created_at, Track.id)
        )
    )


def find_cached(
    session: Session, settings: Settings, cache_key: str, project_id: str | None = None
) -> Separation | None:
    """Newest separation with this key whose files are all still on disk."""
    stmt = select(Separation).where(Separation.cache_key == cache_key).order_by(Separation.created_at.desc())
    if project_id is not None:
        stmt = stmt.where(Separation.project_id == project_id)
    for candidate in session.scalars(stmt):
        stems = stems_of(session, candidate.id)
        if stems and all(
            (settings.data_dir / t.relative_path).is_file()
            and (t.peaks_relative_path is None or (settings.data_dir / t.peaks_relative_path).is_file())
            for t in stems
        ):
            return candidate
    return None


def _rel(settings: Settings, path: Path) -> str:
    return path.relative_to(settings.data_dir).as_posix()


def make_separation_handler(settings: Settings, session_factory: sessionmaker[Session]) -> JobHandler:
    def handler(ctx: JobContext) -> str:
        project_id = str(ctx.params["project_id"])
        model_id = str(ctx.params["model_id"])
        report = _Throttled(ctx)
        report(0.0, "Preparando separação", force=True)

        spec = catalog.get_spec(model_id)
        if spec is None:
            raise SeparationError("Modelo desconhecido")
        with session_factory() as session:
            if session.get(Project, project_id) is None:
                raise SeparationError("Projeto não encontrado")
            original = original_track(session, project_id)
            if original is None:
                raise SeparationError("Importe uma música antes de separar")
            if is_installed(session, spec) is None or not catalog.files_present(settings.models_dir, spec):
                raise SeparationError(f"O modelo {spec.name} não está instalado")
            session.expunge(original)
            key = compute_cache_key(original, spec)
            same = find_cached(session, settings, key, project_id)
            if same is not None:
                return same.relative_dir
            other = find_cached(session, settings, key)
            reuse: list[tuple[str, Path, Path | None]] = []
            reuse_gain = 1.0
            if other is not None:
                reuse_gain = other.output_gain
                reuse = [
                    (
                        t.stem_name or "stem",
                        settings.data_dir / t.relative_path,
                        settings.data_dir / t.peaks_relative_path if t.peaks_relative_path else None,
                    )
                    for t in stems_of(session, other.id)
                ]
        duration = original.duration_s or 0.0
        if duration > MAX_DURATION_S:
            raise SeparationError(
                f"Música longa demais para separar ({duration / 60:.0f} min; limite {MAX_DURATION_S // 60} min)"
            )
        out_rate = output_sample_rate(original)

        project_dir = settings.projects_dir / project_id
        staging = project_dir / ".staging" / ctx.job_id
        staging.mkdir(parents=True, exist_ok=False)
        separation_id = new_id()
        stems_dir = project_dir / "stems" / separation_id
        committed = False
        final_peaks_paths: list[Path] = []
        started = time.monotonic()
        try:
            staged: list[tuple[str, Path, Path]] = []  # (stem, flac, peaks)
            if reuse:
                device = "cache"
                gain = reuse_gain
                for i, (stem, flac, peaks) in enumerate(reuse):
                    report(0.05 + 0.9 * i / len(reuse), "Reaproveitando separação já feita")
                    dst = staging / f"{stem}.flac"
                    shutil.copyfile(flac, dst)
                    dst_peaks = staging / f"{stem}.peaks.json"
                    if peaks is not None:
                        shutil.copyfile(peaks, dst_peaks)
                    else:
                        _write_peaks(dst, dst_peaks)
                    staged.append((stem, dst, dst_peaks))
                    ctx.check_cancelled()
            else:
                source = settings.data_dir / original.relative_path
                report(0.02, "Decodificando a música", force=True)
                try:
                    mix = ffmpeg.decode_pcm(
                        source, backend.SAMPLE_RATE, 2, duration,
                        on_progress=lambda p: report(0.02 + 0.08 * p, "Decodificando a música"),
                    )
                except ffmpeg.FFmpegError as exc:
                    raise SeparationError(f"Falha ao decodificar a música ({exc})") from None
                ctx.check_cancelled()

                report(0.10, f"Carregando o modelo {spec.name}", force=True)
                run = _pipeline(settings, spec, ctx, report)
                ctx.check_cancelled()

                device = backend.best_device()
                report(0.15, "Separando", force=True)
                try:
                    stems = run(mix, device, "")
                except backend.GpuOutOfMemory:
                    logger.warning("CUDA out of memory; retrying separation on CPU")
                    device = "cpu"
                    report(0.15, "Memória da GPU insuficiente; separando na CPU", force=True)
                    stems = run(mix, device, " na CPU")
                del mix
                peak = float(np.abs(stems).max()) if stems.size else 0.0
                gain = CLIP_LIMIT / peak if peak > CLIP_LIMIT else 1.0
                if gain != 1.0:
                    stems *= gain

                n_out = round(stems.shape[-1] * out_rate / backend.SAMPLE_RATE)
                for i, stem in enumerate(spec.sources):
                    report(0.88 + 0.06 * i / len(spec.sources), "Gravando stems", force=True)
                    dst = staging / f"{stem}.flac"
                    ffmpeg.encode_flac(
                        stems[i], backend.SAMPLE_RATE, dst,
                        out_sample_rate=out_rate if out_rate != backend.SAMPLE_RATE else None,
                        out_samples=n_out if out_rate != backend.SAMPLE_RATE else None,
                    )
                    staged.append((stem, dst, staging / f"{stem}.peaks.json"))
                    ctx.check_cancelled()
                del stems
                for i, (stem, flac, peaks_path) in enumerate(staged):
                    report(0.94 + 0.04 * i / len(staged), "Gerando formas de onda", force=True)
                    _write_peaks(flac, peaks_path)
                    ctx.check_cancelled()

            report(0.98, "Finalizando", force=True)
            rows: list[Track] = []
            with session_factory.begin() as session:
                if session.get(Project, project_id) is None:
                    raise SeparationError("O projeto foi excluído durante a separação")
                if session.get(Track, original.id) is None:
                    raise SeparationError("A música original foi removida durante a separação")
                stems_dir.mkdir(parents=True, exist_ok=False)
                created = utcnow()
                for position, (stem, flac, peaks_path) in enumerate(staged):
                    info = ffmpeg.probe(flac)
                    track_id = new_id()
                    final_flac = stems_dir / flac.name
                    final_peaks = project_dir / "peaks" / f"{track_id}.json"
                    final_peaks.parent.mkdir(parents=True, exist_ok=True)
                    os.replace(flac, final_flac)
                    final_peaks_paths.append(final_peaks)
                    os.replace(peaks_path, final_peaks)
                    rows.append(
                        Track(
                            id=track_id, project_id=project_id, kind="stem", stem_name=stem,
                            relative_path=_rel(settings, final_flac),
                            peaks_relative_path=_rel(settings, final_peaks),
                            format="FLAC", codec=info.codec, sample_rate=info.sample_rate,
                            channels=info.channels, duration_s=info.duration_s,
                            size_bytes=final_flac.stat().st_size,
                            sha256=catalog.sha256_file(final_flac), separation_id=separation_id,
                            # Keeps the model's stem order when listing (ordered by created_at).
                            created_at=created + timedelta(microseconds=position),
                        )
                    )
                session.add(
                    Separation(
                        id=separation_id, project_id=project_id, source_track_id=original.id,
                        model_id=spec.id, model_version=spec.version, model_sha256=spec.combined_sha256,
                        params_json=json.dumps(separation_params(spec)), cache_key=key,
                        relative_dir=_rel(settings, stems_dir), device=device,
                        processing_s=round(time.monotonic() - started, 3), output_gain=gain,
                    )
                )
                session.flush()
                session.add_all(rows)
                project = session.get(Project, project_id)
                assert project is not None
                project.updated_at = utcnow()
            committed = True
            logger.info(
                "Separated project %s with %s on %s in %.1fs",
                project_id, spec.id, device, time.monotonic() - started,
            )
            return _rel(settings, stems_dir)
        finally:
            if not committed:  # the DB transaction failed after files were moved
                shutil.rmtree(stems_dir, ignore_errors=True)
                for path in final_peaks_paths:
                    path.unlink(missing_ok=True)
            shutil.rmtree(staging, ignore_errors=True)
            try:
                staging.parent.rmdir()
            except OSError:
                pass

    return handler


def _pipeline(settings: Settings, spec: catalog.ModelSpec, ctx: JobContext, report: _Throttled):  # type: ignore[no-untyped-def]
    """Loads the model(s) and returns run(mix, device, where) -> (sources, 2, samples)."""
    if spec.pipeline == "demucs":
        model = backend.load(settings.models_dir, spec)

        def run_demucs(mix: np.ndarray, device: str, where: str) -> np.ndarray:
            def on_segment(done: int, total: int) -> None:
                report(0.15 + 0.73 * done / total, f"Separando{where}: segmento {done} de {total}",
                       force=done == total)

            return backend.separate(model, mix, device, on_segment, ctx.check_cancelled)

        return run_demucs

    # vocals_refined (ADR-017): vocals from the RoFormer, the rest from HT Demucs on the
    # instrumental; "other" takes whatever is left so the four stems sum back to the mix.
    vocal_model = roformer_backend.load(settings.models_dir, spec, spec.files[0])
    ctx.check_cancelled()
    demucs_model = backend.load(settings.models_dir, catalog.demucs_part(spec))

    def run_refined(mix: np.ndarray, device: str, where: str) -> np.ndarray:
        def on_vocals(done: int, total: int) -> None:
            report(0.15 + 0.43 * done / total, f"Separando a voz{where}: trecho {done} de {total}",
                   force=done == total)

        def on_rest(done: int, total: int) -> None:
            report(0.58 + 0.30 * done / total, f"Separando os instrumentos{where}: segmento {done} de {total}",
                   force=done == total)

        vocals = roformer_backend.separate(vocal_model, mix, device, on_vocals, ctx.check_cancelled)
        return refine_stems(mix, vocals, lambda inst: backend.separate(
            demucs_model, inst, device, on_rest, ctx.check_cancelled))

    return run_refined


def refine_stems(mix: np.ndarray, vocals: np.ndarray, split_instrumental) -> np.ndarray:  # type: ignore[no-untyped-def]
    """(drums, bass, other, vocals) with other = instrumental - drums - bass (exact sum)."""
    instrumental = mix - vocals
    parts = split_instrumental(instrumental)  # Demucs order: drums, bass, other, vocals
    drums, bass = parts[0], parts[1]
    other = instrumental - drums - bass
    return np.stack([drums, bass, other, vocals]).astype(np.float32, copy=False)


def _write_peaks(flac: Path, destination: Path) -> None:
    info = ffmpeg.probe(flac)
    peaks = ffmpeg.compute_peaks(flac, info.duration_s)
    destination.write_text(json.dumps(peaks.to_json(), separators=(",", ":")), "utf-8")
