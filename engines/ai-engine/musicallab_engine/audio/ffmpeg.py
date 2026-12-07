"""FFmpeg/ffprobe access. Every call uses a fixed argument list (no shell), stdin=DEVNULL
(see hardware/detect.py for why) and the `file:` protocol so a path can never be read as an
option or a network URL.

Lookup order: MLAB_FFMPEG_DIR, <engine>/vendor/ffmpeg (dev, see infrastructure/scripts/
setup-ffmpeg-dev.ps1), then PATH. The packaged app (Phase 07) sets MLAB_FFMPEG_DIR to an
LGPL build shipped with the installer.
"""

from __future__ import annotations

import functools
import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

import numpy as np

ENGINE_ROOT = Path(__file__).resolve().parents[2]
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_EXE = ".exe" if sys.platform == "win32" else ""


class FFmpegNotFound(RuntimeError):
    pass


class FFmpegError(RuntimeError):
    pass


@dataclass(frozen=True)
class FFmpegTools:
    ffmpeg: Path
    ffprobe: Path


@functools.lru_cache(maxsize=1)
def locate() -> FFmpegTools:
    candidates: list[Path] = []
    if env_dir := os.environ.get("MLAB_FFMPEG_DIR"):
        candidates.append(Path(env_dir))
    candidates.append(ENGINE_ROOT / "vendor" / "ffmpeg")
    for directory in candidates:
        ffmpeg, ffprobe = directory / f"ffmpeg{_EXE}", directory / f"ffprobe{_EXE}"
        if ffmpeg.is_file() and ffprobe.is_file():
            return FFmpegTools(ffmpeg, ffprobe)
    on_path = shutil.which("ffmpeg"), shutil.which("ffprobe")
    if on_path[0] and on_path[1]:
        return FFmpegTools(Path(on_path[0]), Path(on_path[1]))
    raise FFmpegNotFound(
        "FFmpeg not found. Set MLAB_FFMPEG_DIR or run infrastructure/scripts/setup-ffmpeg-dev.ps1"
    )


def _run(args: list[str], timeout: float) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        args, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout,
        check=False, creationflags=_NO_WINDOW,
    )


def _input(path: Path) -> str:
    return "file:" + str(path)


@functools.lru_cache(maxsize=1)
def version() -> str:
    out = _run([str(locate().ffmpeg), "-hide_banner", "-version"], timeout=15)
    first = out.stdout.decode(errors="replace").splitlines()
    return first[0] if first else "unknown"


@functools.lru_cache(maxsize=1)
def available_codecs() -> tuple[frozenset[str], frozenset[str]]:
    """(decoders, demuxers) present in this FFmpeg build."""
    def _names(flag: str) -> frozenset[str]:
        out = _run([str(locate().ffmpeg), "-hide_banner", flag], timeout=15).stdout.decode(errors="replace")
        # Output: a legend, a line of dashes, then "<flags> <name[,alias...]> <description>".
        names: set[str] = set()
        in_table = False
        for line in out.splitlines():
            parts = line.split()
            if not in_table:
                in_table = bool(parts) and set(parts[0]) == {"-"}
                continue
            if len(parts) >= 2:
                names.update(parts[1].split(","))
        return frozenset(names)

    return _names("-decoders"), _names("-demuxers")


@dataclass(frozen=True)
class ProbeResult:
    format_name: str
    codec: str
    sample_rate: int
    channels: int
    duration_s: float
    bit_rate: int | None
    bits_per_sample: int | None


def probe(path: Path) -> ProbeResult:
    out = _run(
        [
            str(locate().ffprobe), "-v", "error", "-print_format", "json",
            "-show_format", "-show_streams", "-select_streams", "a:0", _input(path),
        ],
        timeout=60,
    )
    if out.returncode != 0:
        message = out.stderr.decode(errors="replace").strip().splitlines()
        raise FFmpegError(message[-1] if message else "ffprobe failed")
    data = json.loads(out.stdout or b"{}")
    streams = data.get("streams") or []
    if not streams:
        raise FFmpegError("file has no audio stream")
    stream, fmt = streams[0], data.get("format", {})
    duration = stream.get("duration") or fmt.get("duration")
    try:
        duration_s = float(duration)
    except (TypeError, ValueError):
        raise FFmpegError("could not determine duration") from None
    if duration_s <= 0:
        raise FFmpegError("audio has zero duration")

    def _int(value: object) -> int | None:
        try:
            return int(value)  # type: ignore[call-overload]
        except (TypeError, ValueError):
            return None

    bits = _int(stream.get("bits_per_raw_sample")) or _int(stream.get("bits_per_sample")) or None
    return ProbeResult(
        format_name=str(fmt.get("format_name", "")),
        codec=str(stream.get("codec_name", "")),
        sample_rate=_int(stream.get("sample_rate")) or 0,
        channels=_int(stream.get("channels")) or 0,
        duration_s=duration_s,
        bit_rate=_int(stream.get("bit_rate")) or _int(fmt.get("bit_rate")),
        bits_per_sample=bits if bits else None,
    )


class Cancelled(Exception):
    pass


def _stream_pcm(
    path: Path,
    sample_rate: int,
    should_stop: Callable[[], bool],
    chunk_samples: int = 1 << 16,
    channels: int = 1,
) -> Iterator[np.ndarray]:
    """Decodes to interleaved float32 at `sample_rate` (`channels` channels: FFmpeg downmixes or
    duplicates as needed), yielding whole frames. Constant memory."""
    frame = 4 * channels
    with tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(
            [
                str(locate().ffmpeg), "-v", "error", "-nostdin", "-i", _input(path),
                "-vn", "-ac", str(channels), "-ar", str(sample_rate), "-f", "f32le", "pipe:1",
            ],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=err, creationflags=_NO_WINDOW,
        )
        assert proc.stdout is not None
        try:
            pending = b""
            while True:
                if should_stop():
                    raise Cancelled()
                block = proc.stdout.read(chunk_samples * frame)
                if not block:
                    break
                block = pending + block
                usable = len(block) - len(block) % frame
                pending = block[usable:]
                yield np.frombuffer(block[:usable], dtype="<f4")
            if proc.wait(timeout=30) != 0:
                err.seek(0)
                lines = err.read().decode(errors="replace").strip().splitlines()
                raise FFmpegError(lines[-1] if lines else "ffmpeg decode failed")
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()


@dataclass(frozen=True)
class Peaks:
    sample_rate: int
    peaks_per_second: int
    mins: np.ndarray
    maxs: np.ndarray

    def to_json(self) -> dict[str, object]:
        interleaved = np.empty(self.mins.size * 2, dtype=np.float32)
        interleaved[0::2] = self.mins
        interleaved[1::2] = self.maxs
        return {
            "version": 1,
            "peaks_per_second": self.peaks_per_second,
            "length": int(self.mins.size),
            # [min0, max0, min1, max1, ...] in [-1, 1]
            "data": [round(float(v), 4) for v in interleaved],
        }


def compute_peaks(
    path: Path,
    duration_s: float,
    *,
    peaks_per_second: int = 200,
    sample_rate: int = 24000,
    on_progress: Callable[[float], None] | None = None,
    should_stop: Callable[[], bool] = lambda: False,
) -> Peaks:
    """Min/max per window from a streamed decode: the file is never fully loaded in memory."""
    if sample_rate % peaks_per_second:
        raise ValueError("sample_rate must be a multiple of peaks_per_second")
    window = sample_rate // peaks_per_second
    expected = max(1.0, duration_s * sample_rate)
    mins: list[np.ndarray] = []
    maxs: list[np.ndarray] = []
    carry = np.empty(0, dtype=np.float32)
    decoded = 0
    for chunk in _stream_pcm(path, sample_rate, should_stop):
        decoded += chunk.size
        data = np.concatenate([carry, chunk]) if carry.size else chunk
        full = data.size - data.size % window
        if full:
            frames = data[:full].reshape(-1, window)
            mins.append(frames.min(axis=1))
            maxs.append(frames.max(axis=1))
        carry = data[full:].copy()
        if on_progress is not None:
            on_progress(min(1.0, decoded / expected))
    if carry.size:
        mins.append(np.array([carry.min()], dtype=np.float32))
        maxs.append(np.array([carry.max()], dtype=np.float32))
    if not mins:
        raise FFmpegError("decoder produced no audio")
    return Peaks(
        sample_rate=sample_rate,
        peaks_per_second=peaks_per_second,
        mins=np.clip(np.concatenate(mins), -1.0, 1.0),
        maxs=np.clip(np.concatenate(maxs), -1.0, 1.0),
    )


def transcode_to_flac(source: Path, destination: Path) -> None:
    out = _run(
        [
            str(locate().ffmpeg), "-v", "error", "-nostdin", "-y", "-i", _input(source),
            "-vn", "-map", "0:a:0", "-c:a", "flac", _input(destination),
        ],
        timeout=1800,
    )
    if out.returncode != 0:
        lines = out.stderr.decode(errors="replace").strip().splitlines()
        raise FFmpegError(lines[-1] if lines else "transcode failed")


def decode_pcm(
    path: Path,
    sample_rate: int,
    channels: int,
    duration_s: float,
    *,
    on_progress: Callable[[float], None] | None = None,
    should_stop: Callable[[], bool] = lambda: False,
) -> np.ndarray:
    """Whole-file decode to float32, shape (channels, samples). Used as model input."""
    expected = max(1.0, duration_s * sample_rate)
    parts: list[np.ndarray] = []
    frames = 0
    for chunk in _stream_pcm(path, sample_rate, should_stop, chunk_samples=1 << 17, channels=channels):
        parts.append(chunk)
        frames += chunk.size // channels
        if on_progress is not None:
            on_progress(min(1.0, frames / expected))
    if not parts:
        raise FFmpegError("decoder produced no audio")
    return np.ascontiguousarray(np.concatenate(parts).reshape(-1, channels).T)


def encode_flac(
    pcm: np.ndarray,
    sample_rate: int,
    destination: Path,
    *,
    out_sample_rate: int | None = None,
    out_samples: int | None = None,
    should_stop: Callable[[], bool] = lambda: False,
) -> None:
    """Encodes float32 PCM shaped (channels, samples) to 24-bit FLAC through a pipe.

    With `out_sample_rate`, FFmpeg resamples; `out_samples` then pads/trims the result to an exact
    length so it lines up sample-for-sample with the source it was derived from.
    """
    channels = int(pcm.shape[0])
    filters: list[str] = []
    if out_sample_rate and out_sample_rate != sample_rate:
        filters.append(f"aresample={out_sample_rate}")
    if out_samples is not None:
        filters += [f"apad=whole_len={out_samples}", f"atrim=end_sample={out_samples}"]
    args = [
        str(locate().ffmpeg), "-v", "error", "-nostdin", "-y",
        "-f", "f32le", "-ar", str(sample_rate), "-ac", str(channels), "-i", "pipe:0",
    ]
    if filters:
        args += ["-af", ",".join(filters)]
    args += ["-c:a", "flac", "-sample_fmt", "s32", "-bits_per_raw_sample", "24", _input(destination)]
    interleaved = np.ascontiguousarray(pcm.T, dtype="<f4")
    step = 1 << 17
    with tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(
            args, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=err, creationflags=_NO_WINDOW,
        )
        assert proc.stdin is not None
        try:
            try:
                for start in range(0, interleaved.shape[0], step):
                    if should_stop():
                        raise Cancelled()
                    proc.stdin.write(interleaved[start : start + step].tobytes())
            finally:
                try:
                    proc.stdin.close()
                except OSError:
                    pass
            if proc.wait(timeout=600) != 0:
                err.seek(0)
                lines = err.read().decode(errors="replace").strip().splitlines()
                raise FFmpegError(lines[-1] if lines else "flac encode failed")
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
