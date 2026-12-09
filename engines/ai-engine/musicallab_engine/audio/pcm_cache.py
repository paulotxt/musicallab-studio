"""Playback PCM cache (stage "decodificação sob demanda", ADR-019).

The app no longer decodes whole songs in memory. Each layer (original or stem) is decoded once
by FFmpeg to raw float32 little-endian, stereo interleaved, at the sample rate of the app's
AudioContext, and stored at

    <data_dir>/projects/<project_id>/cache/pcm/<track_id>@<rate>.v1.f32

The app reads only the blocks around the play position through the asset protocol (HTTP Range,
the scope is limited to projects/**). Frames = file size / 8. A file exists only when complete
(written to `.part`, then renamed). It is derived data: deleting it loses nothing, it is
rebuilt on the next open.

Format and size decided by the user (2026-12-09): float32 (exact, 23 MB per minute per layer at
48 kHz) and at most 2 GB for the projects that are not open, least recently used deleted first.
The open project's cache is never evicted.

The source is the track's `relative_path` (the copy of the original, or the stem FLAC): the same
file the separation decoded, so layers line up frame for frame (measured on "Laços": the stems'
sum matches the original at lag 0, residual −32 dB).
"""

from __future__ import annotations

import logging
import os
import subprocess
import threading
import time
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from musicallab_engine.audio import ffmpeg
from musicallab_engine.config import Settings
from musicallab_engine.db.models import Track

logger = logging.getLogger(__name__)

FORMAT_VERSION = 1
CHANNELS = 2
BYTES_PER_FRAME = 4 * CHANNELS
MIN_SAMPLE_RATE = 8_000
MAX_SAMPLE_RATE = 192_000
# User decision: the projects that are not open may hold at most this much cache.
OTHER_PROJECTS_LIMIT_BYTES = 2 * 1024**3
CACHE_DIRNAME = "cache"
PCM_DIRNAME = "pcm"
SUFFIX = f".v{FORMAT_VERSION}.f32"
# A `.part` older than this belongs to a decode that died (crash, kill): safe to delete.
STALE_PART_SECONDS = 3600
DECODE_TIMEOUT_S = 1800

_locks_guard = threading.Lock()
_locks: dict[Path, threading.Lock] = {}


class PcmCacheError(RuntimeError):
    pass


@dataclass(frozen=True)
class PcmFile:
    track_id: str
    relative_path: str  # POSIX, relative to data_dir
    frames: int
    sample_rate: int
    channels: int = CHANNELS


def pcm_dir(settings: Settings, project_id: str) -> Path:
    return settings.projects_dir / project_id / CACHE_DIRNAME / PCM_DIRNAME


def cache_path(settings: Settings, track: Track, sample_rate: int) -> Path:
    return pcm_dir(settings, track.project_id) / f"{track.id}@{sample_rate}{SUFFIX}"


def _lock_for(path: Path) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(path, threading.Lock())


def _relative(settings: Settings, path: Path) -> str:
    return path.relative_to(settings.data_dir).as_posix()


def _decode(source: Path, destination: Path, sample_rate: int) -> None:
    part = destination.with_name(destination.name + ".part")
    args = [
        str(ffmpeg.locate().ffmpeg), "-v", "error", "-nostdin", "-y", "-i", "file:" + str(source),
        "-vn", "-map", "0:a:0", "-ac", str(CHANNELS), "-ar", str(sample_rate),
        "-c:a", "pcm_f32le", "-f", "f32le", "file:" + str(part),
    ]
    try:
        out = subprocess.run(
            args, stdin=subprocess.DEVNULL, capture_output=True, timeout=DECODE_TIMEOUT_S,
            check=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if out.returncode != 0:
            lines = out.stderr.decode(errors="replace").strip().splitlines()
            raise PcmCacheError(lines[-1] if lines else "ffmpeg decode failed")
        size = part.stat().st_size
        if size == 0 or size % BYTES_PER_FRAME:
            raise PcmCacheError(f"decoded PCM has an invalid size ({size} bytes)")
        os.replace(part, destination)
    finally:
        part.unlink(missing_ok=True)


def ensure(settings: Settings, track: Track, sample_rate: int) -> PcmFile:
    """Returns the track's PCM at `sample_rate`, decoding it first if it is not cached."""
    if not MIN_SAMPLE_RATE <= sample_rate <= MAX_SAMPLE_RATE:
        raise ValueError("sample_rate out of range")
    source = settings.data_dir / track.relative_path
    if not source.is_file() or not source.resolve().is_relative_to(settings.projects_dir.resolve()):
        raise PcmCacheError(f"audio file of track {track.id} is missing")
    destination = cache_path(settings, track, sample_rate)
    with _lock_for(destination):
        if not destination.is_file():
            destination.parent.mkdir(parents=True, exist_ok=True)
            started = time.monotonic()
            _decode(source, destination, sample_rate)
            logger.info(
                "PCM cache: %s at %d Hz in %.2f s", track.id, sample_rate, time.monotonic() - started
            )
        else:
            os.utime(destination)  # last use, for eviction
        size = destination.stat().st_size
    return PcmFile(
        track_id=track.id,
        relative_path=_relative(settings, destination),
        frames=size // BYTES_PER_FRAME,
        sample_rate=sample_rate,
    )


def _cache_files(settings: Settings) -> Iterable[tuple[str, Path]]:
    """(project_id, path) of every cache file, `.part` files included."""
    if not settings.projects_dir.is_dir():
        return
    for project in settings.projects_dir.iterdir():
        directory = project / CACHE_DIRNAME / PCM_DIRNAME
        if not directory.is_dir():
            continue
        for path in directory.iterdir():
            if path.is_file():
                yield project.name, path


def evict(settings: Settings, keep_project_id: str, limit_bytes: int = OTHER_PROJECTS_LIMIT_BYTES) -> int:
    """Deletes the least recently used cache files of the other projects until they fit in
    `limit_bytes`. Also removes stale `.part` files. Returns the bytes freed."""
    now = time.time()
    entries: list[tuple[float, int, Path]] = []
    freed = 0
    for project_id, path in _cache_files(settings):
        try:
            stat = path.stat()
        except OSError:
            continue
        if path.name.endswith(".part"):
            if now - stat.st_mtime > STALE_PART_SECONDS:
                path.unlink(missing_ok=True)
                freed += stat.st_size
            continue
        if project_id != keep_project_id:
            entries.append((stat.st_mtime, stat.st_size, path))
    total = sum(size for _, size, _ in entries)
    for _, size, path in sorted(entries):
        if total <= limit_bytes:
            break
        try:
            path.unlink()
        except OSError:
            logger.warning("Could not remove cache file %s", path)
            continue
        total -= size
        freed += size
    if freed:
        logger.info("PCM cache: freed %.1f MB", freed / 2**20)
    return freed


def remove_tracks(settings: Settings, project_id: str, track_ids: Iterable[str]) -> None:
    """Deletes the cached PCM of these tracks (all sample rates), e.g. when a separation goes."""
    directory = pcm_dir(settings, project_id)
    if not directory.is_dir():
        return
    prefixes = tuple(f"{track_id}@" for track_id in track_ids)
    if not prefixes:
        return
    for path in directory.iterdir():
        if path.name.startswith(prefixes):
            path.unlink(missing_ok=True)


def cache_bytes(settings: Settings) -> int:
    total = 0
    for _, path in _cache_files(settings):
        try:
            total += path.stat().st_size
        except OSError:
            continue
    return total
