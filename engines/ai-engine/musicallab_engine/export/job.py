"""`export_audio` job (ADR-022): renders the mix or the stems the way the app plays them and
encodes them with FFmpeg.

Params (validated by the route, re-checked here): project_id, kind ("mix" | "stems"), format,
bit_depth, sample_rate (the app's AudioContext rate: the rate of the playback PCM cache, the one
the user hears), rate, semitones, start_s, end_s, layers [{track_id, name, label, gain, pan}] in
playback order (original first) and, for stems, stem_ids.

Pipeline, in chunks of CHUNK_BLOCKS * 128 output frames (memory stays bounded whatever the song
length): read the layers from the PCM cache (memory-mapped) -> at 1.00x / 0 st nothing else (the
direct playback path, bit for bit); otherwise all layers go through ONE 14-channel Signalsmith
instance, as in playback (its peak detection sums the energy of every channel, muted layers
included) -> mix: gain and Web Audio stereo panner per layer, summed; stems: each selected layer
at the level of its file -> FFmpeg (stdin, float32).

Output: <data_dir>/projects/<id>/exports/<job_id>/ with the files and export.json (the
manifest, the job's result_path). Only the latest export of a project is kept: a new one deletes
the previous folder. The user copies files out with the app's native save dialog (Rust), never
by a path sent from the WebView.
"""

from __future__ import annotations

import json
import logging
import math
import shutil
import time
from pathlib import Path
from typing import Any

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from musicallab_engine.audio import pcm_cache
from musicallab_engine.audio import stretch as native_stretch
from musicallab_engine.audio.importer import _Throttled
from musicallab_engine.config import Settings
from musicallab_engine.db.models import ExportHistory, Project, Separation, Track
from musicallab_engine.export import encoder as enc
from musicallab_engine.export.mixdown import PeakMeter, mix
from musicallab_engine.jobs import JobContext, JobHandler

logger = logging.getLogger(__name__)

JOB_TYPE = "export_audio"
EXPORTS_DIRNAME = "exports"
MANIFEST_NAME = "export.json"
MAX_LAYERS = 7
STRETCH_CHANNELS = 2 * MAX_LAYERS  # the playback node is always 14 channels (stretch.ts)
CHUNK_BLOCKS = 1024  # 131 072 frames (~2.7 s at 48 kHz) per step


class ExportError(RuntimeError):
    """Export failed for a reason the user can act on."""


def exports_root(settings: Settings, project_id: str) -> Path:
    return settings.projects_dir / project_id / EXPORTS_DIRNAME


def manifest_path(settings: Settings, project_id: str, job_id: str) -> Path:
    return exports_root(settings, project_id) / job_id / MANIFEST_NAME


def safe_name(text: str, limit: int = 80) -> str:
    cleaned = "".join(ch for ch in text if ch.isprintable() and ch not in '<>:"/\\|?*')
    cleaned = " ".join(cleaned.split())[:limit].strip().rstrip(". ")
    return cleaned or "musica"


def tempo_suffix(rate: float, semitones: int) -> str:
    parts = []
    if rate != 1:
        parts.append(f"{rate:.2f}".replace(".", ",") + "x")
    if semitones:
        parts.append(f"{semitones:+d} st")
    return f" ({', '.join(parts)})" if parts else ""


def output_frames(input_frames: int, rate: float) -> int:
    return input_frames if rate == 1 else int(math.floor(input_frames / rate + 0.5))


def read_window(maps: list[np.ndarray], first: int, last: int, channels: int) -> np.ndarray:
    """Song frames [first, last) of every layer, planar [L0, R0, L1, R1, ...] filled up to
    `channels` the way the playback worklet fills its node: the app queues 2 arrays per layer and
    the worklet reads input channel c from array `c % arrays`, so the channels past the layers
    repeat the first ones (10 arrays in a 14-channel node: channels 10-13 = L0 R0 L1 R1). Every
    channel feeds the stretch's shared peak detection, so the export fills them the same way to
    render exactly what the node renders (on the acceptance song the difference from zeros was
    under 0.01 dB per band, but it is not zero in general). Frames a layer does not have read as
    silence."""
    window = np.zeros((channels, last - first), np.float32)
    for index, frames in enumerate(maps):
        a, b = max(first, 0), min(last, frames.shape[0])
        if a < b:
            window[2 * index, a - first:b - first] = frames[a:b, 0]
            window[2 * index + 1, a - first:b - first] = frames[a:b, 1]
    used = 2 * len(maps)
    for c in range(used, channels):
        window[c] = window[c % used]
    return window


def _remove_other_exports(settings: Settings, project_id: str, keep: str) -> None:
    root = exports_root(settings, project_id)
    if root.is_dir():
        for entry in root.iterdir():
            if entry.is_dir() and entry.name != keep:
                shutil.rmtree(entry, ignore_errors=True)


def make_export_handler(settings: Settings, session_factory: sessionmaker[Session]) -> JobHandler:
    def handler(ctx: JobContext) -> str:
        p = ctx.params
        project_id = str(p["project_id"])
        kind, fmt = str(p["kind"]), enc.FORMATS[str(p["format"])]
        bit_depth, render_rate = int(p["bit_depth"]), int(p["sample_rate"])
        rate, semitones = float(p["rate"]), int(p["semitones"])
        layers: list[dict[str, Any]] = list(p["layers"])
        report = _Throttled(ctx)
        report(0.0, "Preparando a exportação", force=True)

        with session_factory() as session:
            project = session.get(Project, project_id)
            if project is None:
                raise ExportError("Projeto não encontrado")
            tracks = []
            for layer in layers:
                track = session.get(Track, str(layer["track_id"]))
                if track is None or track.project_id != project_id:
                    raise ExportError("Uma das faixas não existe mais")
                session.expunge(track)
                tracks.append(track)
            if tracks[0].kind != "original":
                raise ExportError("A primeira camada deve ser a música original")
            output_gain = 1.0
            if len(tracks) > 1 and tracks[1].separation_id:
                separation = session.get(Separation, tracks[1].separation_id)
                output_gain = separation.output_gain if separation is not None else 1.0
            project_name = project.name
        song_rate = tracks[0].sample_rate or render_rate

        started = time.monotonic()
        pcm = []
        for index, track in enumerate(tracks):
            report(0.1 * index / len(tracks), "Preparando o áudio das faixas")
            try:
                pcm.append(pcm_cache.ensure(settings, track, render_rate))
            except pcm_cache.PcmCacheError as exc:
                raise ExportError(f"Falha ao ler uma faixa ({exc})") from None
        maps = [np.memmap(settings.data_dir / f.relative_path, dtype="<f4", mode="r").reshape(-1, 2) for f in pcm]
        song_frames = pcm[0].frames
        start_frame = min(max(int(round(float(p["start_s"]) * render_rate)), 0), song_frames)
        end_frame = song_frames if p.get("end_s") is None else min(int(round(float(p["end_s"]) * render_rate)), song_frames)
        if end_frame - start_frame < render_rate // 2:
            raise ExportError("Trecho curto demais para exportar")
        unity = rate == 1 and semitones == 0
        total = output_frames(end_frame - start_frame, rate)

        folder = exports_root(settings, project_id) / ctx.job_id
        _remove_other_exports(settings, project_id, keep=ctx.job_id)
        folder.mkdir(parents=True, exist_ok=True)
        base = safe_name(project_name)
        suffix = tempo_suffix(rate, semitones)
        targets: list[tuple[str, int | None, str]] = []  # (file name, layer index or None = mix, label)
        if kind == "mix":
            targets.append((f"{base} - mix{suffix}.{fmt.extension}", None, "Mixagem"))
        else:
            index_of = {str(layer["track_id"]): i for i, layer in enumerate(layers)}
            for stem_id in p["stem_ids"]:
                i = index_of[str(stem_id)]
                label = safe_name(str(layers[i].get("label") or layers[i]["name"]), 40)
                targets.append((f"{base} - {label}{suffix}.{fmt.extension}", i, label))

        encoders: list[enc.Encoder] = []
        stretch: native_stretch.Stretch | None = None
        try:
            for name, _index, label in targets:
                title = f"{project_name} - {label}{suffix}"
                encoders.append(enc.Encoder(folder / name, fmt, bit_depth, render_rate, song_rate, title))
            meters = [PeakMeter() for _ in targets]
            gains = [float(layer["gain"]) for layer in layers]
            pans = [float(layer["pan"]) for layer in layers]
            if not unity:
                stretch = native_stretch.Stretch(STRETCH_CHANNELS, render_rate)
            start_s = start_frame / render_rate
            done = 0
            block = 0
            label = "Exportando" if unity else "Aplicando velocidade/tom e exportando"
            while done < total:
                ctx.check_cancelled()
                if stretch is None:
                    count = min(CHUNK_BLOCKS * native_stretch.BLOCK, total - done)
                    a = start_frame + done
                    chunk = read_window(maps, a, a + count, 2 * len(maps))
                else:
                    first, last = stretch.input_range(start_s, rate, block, CHUNK_BLOCKS)
                    window = read_window(maps, first, last, STRETCH_CHANNELS)
                    rendered = stretch.render(window, first, song_frames, start_s, rate, semitones, block, CHUNK_BLOCKS)
                    count = min(rendered.shape[1], total - done)
                    chunk = rendered[: 2 * len(maps), :count]
                    block += CHUNK_BLOCKS
                for (_name, index, _label), encoder, meter in zip(targets, encoders, meters, strict=True):
                    out = mix(chunk, gains, pans) if index is None else chunk[2 * index: 2 * index + 2]
                    meter.add(out)
                    encoder.write(out)
                done += count
                report(0.1 + 0.88 * done / total, label)
            report(0.99, "Finalizando os arquivos", force=True)
            files = []
            for (name, index, label), encoder, meter in zip(targets, encoders, meters, strict=True):
                size = encoder.finish()
                files.append({
                    "name": name, "label": label,
                    "relative_path": (folder / name).relative_to(settings.data_dir).as_posix(),
                    "size_bytes": size, "peak_dbfs": meter.peak_dbfs, "clipped_samples": meter.clipped,
                    "track_id": None if index is None else str(layers[index]["track_id"]),
                })
        except BaseException:
            for encoder in encoders:
                encoder.abort()
            shutil.rmtree(folder, ignore_errors=True)
            raise
        finally:
            if stretch is not None:
                stretch.close()
            del maps

        manifest = {
            "job_id": ctx.job_id, "project_id": project_id, "kind": kind, "format": fmt.id,
            "format_label": fmt.label, "bit_depth": bit_depth if fmt.lossless else None,
            "sample_rate": encoders[0].out_rate, "render_rate": render_rate, "rate": rate,
            "semitones": semitones, "start_s": start_frame / render_rate, "end_s": end_frame / render_rate,
            "duration_s": total / render_rate,
            "stems_level_db": round(20 * math.log10(output_gain), 2) if kind == "stems" and 0 < output_gain < 1 else 0.0,
            "processing_s": round(time.monotonic() - started, 2), "files": files,
        }
        target = folder / MANIFEST_NAME
        target.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), "utf-8")
        snapshot = {k: p[k] for k in ("kind", "bit_depth", "sample_rate", "rate", "semitones", "start_s", "end_s", "layers")}
        with session_factory.begin() as session:
            for item in files:
                session.add(ExportHistory(
                    project_id=project_id, export_type="mix" if item["track_id"] is None else "stem",
                    format=fmt.id, relative_path=item["relative_path"],
                    params_json=json.dumps({**snapshot, "job_id": ctx.job_id, "name": item["name"]}),
                ))
        logger.info("Export %s: %d file(s), %s, %.1f s of audio in %.1f s", ctx.job_id, len(files), fmt.id,
                    manifest["duration_s"], manifest["processing_s"])
        return target.relative_to(settings.data_dir).as_posix()

    return handler
