"""FFmpeg encoders fed with float32 stereo through stdin (ADR-022).

Formats (user decision 2026-12-10): WAV and FLAC (16 or 24 bit; 16 bit with triangular dither),
MP3 320 kbit/s (LAME) and M4A with AAC 256 kbit/s (FFmpeg's native encoder). The PCM arrives
at the playback sample rate; when the song's own rate differs, FFmpeg resamples to it. Each file
is written as `<name>.part` and renamed when FFmpeg exits cleanly, so a file under its final
name is always complete.
"""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from musicallab_engine.audio import ffmpeg

ENCODE_TIMEOUT_S = 600  # after the last write: FFmpeg only flushes by then


@dataclass(frozen=True)
class Format:
    id: str
    extension: str
    label: str
    encoder: str
    lossless: bool
    max_rate: int = 384_000


FORMATS: dict[str, Format] = {
    "wav": Format("wav", "wav", "WAV", "pcm_s24le", True),
    "flac": Format("flac", "flac", "FLAC", "flac", True),
    "mp3": Format("mp3", "mp3", "MP3 320 kbit/s", "libmp3lame", False, max_rate=48_000),
    "m4a": Format("m4a", "m4a", "M4A (AAC 256 kbit/s)", "aac", False, max_rate=96_000),
}
BIT_DEPTHS = (16, 24)


class EncoderError(RuntimeError):
    pass


def output_rate(fmt: Format, song_rate: int) -> int:
    """The song's rate, or the closest the format allows (MP3 tops at 48 kHz)."""
    if song_rate <= fmt.max_rate:
        return song_rate
    return 44_100 if song_rate % 44_100 == 0 else 48_000


def codec_args(fmt: Format, bit_depth: int, in_rate: int, out_rate: int) -> list[str]:
    filters = []
    if out_rate != in_rate:
        filters.append(f"osr={out_rate}")
    if fmt.lossless and bit_depth == 16:
        filters.append("dither_method=triangular")
    args = ["-af", "aresample=" + ":".join(filters)] if filters else []
    if fmt.id == "wav":
        return args + ["-c:a", "pcm_s16le" if bit_depth == 16 else "pcm_s24le", "-rf64", "auto", "-f", "wav"]
    if fmt.id == "flac":
        depth = ["-sample_fmt", "s16"] if bit_depth == 16 else ["-sample_fmt", "s32", "-bits_per_raw_sample", "24"]
        return args + ["-c:a", "flac", *depth, "-compression_level", "5", "-f", "flac"]
    if fmt.id == "mp3":
        return args + ["-c:a", "libmp3lame", "-b:a", "320k", "-id3v2_version", "3", "-f", "mp3"]
    return args + ["-c:a", "aac", "-b:a", "256k", "-movflags", "+faststart", "-f", "mp4"]


def clean_metadata(text: str, limit: int = 200) -> str:
    return "".join(ch for ch in text if ch.isprintable())[:limit]


class Encoder:
    """One FFmpeg process writing `destination`; `write` takes (2, frames) float32."""

    def __init__(self, destination: Path, fmt: Format, bit_depth: int, in_rate: int, song_rate: int,
                 title: str) -> None:
        self.destination = destination
        self.part = destination.with_name(destination.name + ".part")
        self.log = destination.with_name(destination.name + ".log")
        self.out_rate = output_rate(fmt, song_rate)
        args = [
            str(ffmpeg.locate().ffmpeg), "-hide_banner", "-v", "error", "-y",
            "-f", "f32le", "-ar", str(in_rate), "-ac", "2", "-i", "pipe:0",
            "-map_metadata", "-1", "-metadata", f"title={clean_metadata(title)}",
            *codec_args(fmt, bit_depth, in_rate, self.out_rate), "file:" + str(self.part),
        ]
        self._stderr = self.log.open("wb")
        self._proc = subprocess.Popen(
            args, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=self._stderr,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

    def write(self, stereo: np.ndarray) -> None:
        assert self._proc.stdin is not None
        data = np.ascontiguousarray(stereo.T, dtype="<f4").tobytes()
        try:
            self._proc.stdin.write(data)
        except (BrokenPipeError, OSError):
            raise EncoderError(self._error() or "o FFmpeg parou durante a exportação") from None

    def _error(self) -> str:
        try:
            self._stderr.flush()
            lines = self.log.read_text("utf-8", errors="replace").strip().splitlines()
        except OSError:
            return ""
        return lines[-1] if lines else ""

    def finish(self) -> int:
        """Closes stdin, waits for FFmpeg, renames the file; returns its size."""
        assert self._proc.stdin is not None
        try:
            self._proc.stdin.close()
        except OSError:
            pass
        try:
            code = self._proc.wait(timeout=ENCODE_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            self.abort()
            raise EncoderError("o FFmpeg não terminou a tempo") from None
        message = self._error()
        self._stderr.close()
        if code != 0 or not self.part.is_file():
            self._cleanup()
            raise EncoderError(message or f"FFmpeg saiu com código {code}")
        os.replace(self.part, self.destination)
        self.log.unlink(missing_ok=True)
        return self.destination.stat().st_size

    def abort(self) -> None:
        try:
            if self._proc.stdin is not None:
                self._proc.stdin.close()
        except OSError:
            pass
        if self._proc.poll() is None:
            self._proc.kill()
            try:
                self._proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                pass
        self._stderr.close()
        self._cleanup()

    def _cleanup(self) -> None:
        self.part.unlink(missing_ok=True)
        self.log.unlink(missing_ok=True)


def missing_encoders() -> list[str]:
    """Encoders of FORMATS this FFmpeg build lacks."""
    out = subprocess.run(
        [str(ffmpeg.locate().ffmpeg), "-hide_banner", "-encoders"], stdin=subprocess.DEVNULL,
        capture_output=True, timeout=15, check=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ).stdout.decode(errors="replace")
    names = {line.split()[1] for line in out.splitlines() if len(line.split()) >= 2 and len(line.split()[0]) == 6}
    needed = {"pcm_s16le", "pcm_s24le", "flac", "libmp3lame", "aac"}
    return sorted(needed - names)
