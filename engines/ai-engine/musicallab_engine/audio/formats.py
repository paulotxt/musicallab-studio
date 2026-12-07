"""Supported input formats, checked against what the FFmpeg build actually decodes."""

from __future__ import annotations

from dataclasses import dataclass

from musicallab_engine.audio import ffmpeg


@dataclass(frozen=True)
class FormatSpec:
    extension: str
    label: str
    demuxer: str
    codecs: frozenset[str]


FORMATS: tuple[FormatSpec, ...] = (
    FormatSpec(".mp3", "MP3", "mp3", frozenset({"mp3"})),
    FormatSpec(".wav", "WAV", "wav", frozenset({"pcm_s16le", "pcm_s24le", "pcm_s32le", "pcm_f32le", "pcm_u8", "pcm_f64le"})),
    FormatSpec(".flac", "FLAC", "flac", frozenset({"flac"})),
    FormatSpec(".m4a", "M4A", "mov,mp4,m4a,3gp,3g2,mj2", frozenset({"aac", "alac", "mp3"})),
    FormatSpec(".aac", "AAC", "aac", frozenset({"aac"})),
    FormatSpec(".ogg", "OGG", "ogg", frozenset({"vorbis", "opus", "flac"})),
)

# Codecs the WebView (Chromium decodeAudioData) plays directly; others get a FLAC playback copy.
BROWSER_SAFE_CODECS = frozenset(
    {"mp3", "aac", "flac", "vorbis", "opus", "pcm_s16le", "pcm_s24le", "pcm_f32le", "pcm_u8"}
)

MAX_IMPORT_BYTES = 2 * 1024**3


def spec_for(extension: str) -> FormatSpec | None:
    ext = extension.lower()
    return next((f for f in FORMATS if f.extension == ext), None)


def supported_formats() -> list[FormatSpec]:
    """Formats whose demuxer and at least one codec exist in the installed FFmpeg."""
    decoders, demuxers = ffmpeg.available_codecs()
    usable = []
    for spec in FORMATS:
        demuxer_ok = any(name in demuxers for name in spec.demuxer.split(",")) or spec.demuxer in demuxers
        if demuxer_ok and spec.codecs & decoders:
            usable.append(spec)
    return usable
