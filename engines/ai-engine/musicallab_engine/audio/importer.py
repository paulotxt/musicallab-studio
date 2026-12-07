"""`import_audio` job: copies the user's file into the project (the original is only read, never
modified), verifies the copy by SHA-256, creates a playback proxy when the WebView cannot decode
the codec, computes waveform peaks and records the Track.

Layout under <data_dir> (paths stored relative to data_dir, POSIX separators):
    projects/<project_id>/source/original<ext>
    projects/<project_id>/playback/playback.flac      (only for codecs not browser-safe)
    projects/<project_id>/peaks/<track_id>.json
    projects/<project_id>/.staging/<job_id>/          (work area, removed on success/failure)

Progress is measured: bytes copied (0.02-0.45), copy verification (0.45-0.5), proxy
(0.5-0.55, indeterminate within), decoded samples for peaks (0.55-0.97).
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import time
from collections.abc import Callable
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from musicallab_engine.audio import ffmpeg
from musicallab_engine.audio.formats import BROWSER_SAFE_CODECS, spec_for
from musicallab_engine.config import Settings
from musicallab_engine.db.models import Project, Track, new_id, utcnow
from musicallab_engine.jobs import JobContext, JobHandler
from musicallab_engine.security import validate_source_path

logger = logging.getLogger(__name__)

JOB_TYPE = "import_audio"
_CHUNK = 1024 * 1024


class AudioImportError(RuntimeError):  # noqa: N801 â€” avoid shadowing builtin ImportError
    """Import failed for a reason the user can act on."""


class _Throttled:
    """Forwards progress to the job at most every `interval` seconds (plus the final value)."""

    def __init__(self, ctx: JobContext, interval: float = 0.25) -> None:
        self._ctx = ctx
        self._interval = interval
        self._last = 0.0

    def __call__(self, progress: float, label: str, force: bool = False) -> None:
        now = time.monotonic()
        if force or now - self._last >= self._interval:
            self._last = now
            self._ctx.report(round(min(max(progress, 0.0), 1.0), 4), label)


def _rel(settings: Settings, path: Path) -> str:
    return path.relative_to(settings.data_dir).as_posix()


def _sha256(path: Path, on_bytes: Callable[[int], None] | None = None) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while block := handle.read(_CHUNK):
            digest.update(block)
            if on_bytes is not None:
                on_bytes(len(block))
    return digest.hexdigest()


def _copy_with_hash(source: Path, dest: Path, on_bytes: Callable[[int], None]) -> str:
    digest = hashlib.sha256()
    with source.open("rb") as src, dest.open("xb") as dst:
        while block := src.read(_CHUNK):
            digest.update(block)
            dst.write(block)
            on_bytes(len(block))
        dst.flush()
        os.fsync(dst.fileno())
    return digest.hexdigest()


def has_original(session: Session, project_id: str) -> bool:
    return (
        session.scalar(
            select(Track.id).where(Track.project_id == project_id, Track.kind == "original").limit(1)
        )
        is not None
    )


def make_import_handler(settings: Settings, session_factory: sessionmaker[Session]) -> JobHandler:
    def handler(ctx: JobContext) -> str:
        project_id = str(ctx.params["project_id"])
        report = _Throttled(ctx)
        report(0.0, "Verificando arquivo", force=True)

        source = validate_source_path(str(ctx.params["source_path"]))
        spec = spec_for(source.suffix)
        assert spec is not None  # guaranteed by validate_source_path
        try:
            info = ffmpeg.probe(source)
        except ffmpeg.FFmpegError as exc:
            raise AudioImportError(f"Arquivo de Ã¡udio invÃ¡lido ou corrompido ({exc})") from None
        decoders, _ = ffmpeg.available_codecs()
        if info.codec not in decoders:
            raise AudioImportError(f"Codec nÃ£o suportado: {info.codec or 'desconhecido'}")

        project_dir = settings.projects_dir / project_id
        staging = project_dir / ".staging" / ctx.job_id
        staging.mkdir(parents=True, exist_ok=False)
        moved: list[Path] = []
        try:
            size = source.stat().st_size
            copied = 0

            def on_copy(n: int) -> None:
                nonlocal copied
                copied += n
                report(0.02 + 0.43 * copied / size, "Copiando para o projeto")

            staged_original = staging / f"original{spec.extension}"
            source_hash = _copy_with_hash(source, staged_original, on_copy)

            verified = 0

            def on_verify(n: int) -> None:
                nonlocal verified
                verified += n
                report(0.45 + 0.05 * verified / size, "Verificando cÃ³pia")

            if _sha256(staged_original, on_verify) != source_hash:
                raise AudioImportError("A cÃ³pia nÃ£o confere com o original (SHA-256)")

            staged_playback: Path | None = None
            if info.codec not in BROWSER_SAFE_CODECS:
                report(0.5, "Gerando cÃ³pia de reproduÃ§Ã£o (FLAC)", force=True)
                staged_playback = staging / "playback.flac"
                try:
                    ffmpeg.transcode_to_flac(staged_original, staged_playback)
                except ffmpeg.FFmpegError as exc:
                    raise AudioImportError(f"Falha ao gerar cÃ³pia de reproduÃ§Ã£o ({exc})") from None
                ctx.check_cancelled()

            report(0.55, "Gerando forma de onda", force=True)
            try:
                peaks = ffmpeg.compute_peaks(
                    staged_original,
                    info.duration_s,
                    on_progress=lambda p: report(0.55 + 0.42 * p, "Gerando forma de onda"),
                )
            except ffmpeg.FFmpegError as exc:
                raise AudioImportError(f"Falha ao decodificar o Ã¡udio ({exc})") from None

            track_id = new_id()
            staged_peaks = staging / "peaks.json"
            staged_peaks.write_text(json.dumps(peaks.to_json(), separators=(",", ":")), "utf-8")
            report(0.98, "Finalizando", force=True)

            final_original = project_dir / "source" / f"original{spec.extension}"
            final_peaks = project_dir / "peaks" / f"{track_id}.json"
            final_playback = project_dir / "playback" / "playback.flac" if staged_playback else None
            pairs = [(staged_original, final_original), (staged_peaks, final_peaks)]
            if staged_playback is not None and final_playback is not None:
                pairs.append((staged_playback, final_playback))

            with session_factory.begin() as session:
                project = session.get(Project, project_id)
                if project is None:
                    raise AudioImportError("O projeto foi excluÃ­do durante a importaÃ§Ã£o")
                if has_original(session, project_id):
                    raise AudioImportError("Este projeto jÃ¡ tem uma mÃºsica importada")
                for _staged, final in pairs:
                    if final.exists():
                        raise AudioImportError(f"Arquivo de destino jÃ¡ existe: {final.name}")
                for staged, final in pairs:
                    final.parent.mkdir(parents=True, exist_ok=True)
                    os.replace(staged, final)
                    moved.append(final)
                session.add(
                    Track(
                        id=track_id,
                        project_id=project_id,
                        kind="original",
                        relative_path=_rel(settings, final_original),
                        original_filename=source.name,
                        playback_relative_path=_rel(settings, final_playback) if final_playback else None,
                        peaks_relative_path=_rel(settings, final_peaks),
                        format=spec.label,
                        codec=info.codec,
                        sample_rate=info.sample_rate or None,
                        channels=info.channels or None,
                        duration_s=info.duration_s,
                        size_bytes=size,
                        sha256=source_hash,
                    )
                )
                project.updated_at = utcnow()
            moved.clear()  # committed: the files now belong to the track
            logger.info("Imported %s into project %s (%s, %.1fs)", source.name, project_id, info.codec, info.duration_s)
            return _rel(settings, final_original)
        finally:
            for path in moved:  # only non-empty if the DB transaction failed
                path.unlink(missing_ok=True)
            shutil.rmtree(staging, ignore_errors=True)
            try:
                staging.parent.rmdir()  # .staging, only if empty
            except OSError:
                pass

    return handler
