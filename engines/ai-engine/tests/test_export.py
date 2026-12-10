"""Audio export (ADR-022): mixer math, native stretch, the export job and migration 0005."""

from __future__ import annotations

import math
import subprocess
from pathlib import Path

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text

from musicallab_engine.audio import ffmpeg
from musicallab_engine.audio import stretch as native_stretch
from musicallab_engine.config import Settings
from musicallab_engine.db import create_db_engine, upgrade_to_head
from musicallab_engine.db.models import ExportHistory, Separation, Track
from musicallab_engine.export import encoder as enc
from musicallab_engine.export import job as export_job
from musicallab_engine.export.mixdown import PeakMeter, mix, stereo_panner

SR = 48000
needs_stretch = pytest.mark.skipif(not native_stretch.available(), reason="mlab_stretch.dll not built")


# -- mixer math ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("pan", "expected"),
    [
        (0.0, ([1.0], [0.5])),
        (-1.0, ([1.5], [0.0])),  # L + R*cos(0), R*sin(0)
        (1.0, ([0.0], [1.5])),  # L*cos(pi/2), R + L*sin(pi/2)
        (0.5, ([math.cos(math.pi / 4)], [0.5 + math.sin(math.pi / 4)])),
        (-0.5, ([1.0 + 0.5 * math.cos(math.pi / 4)], [0.5 * math.sin(math.pi / 4)])),
    ],
)
def test_stereo_panner_is_the_web_audio_algorithm(pan: float, expected: tuple[list[float], list[float]]) -> None:
    left, right = stereo_panner(np.array([1.0], np.float32), np.array([0.5], np.float32), pan)
    assert left == pytest.approx(expected[0], abs=1e-6) and right == pytest.approx(expected[1], abs=1e-6)


def test_mix_of_the_original_alone_is_bit_exact() -> None:
    rng = np.random.default_rng(0)
    layers = rng.uniform(-1, 1, (6, 1000)).astype(np.float32)
    assert np.array_equal(mix(layers, [1.0, 0.0, 0.0], [0.0, 0.3, -0.2]), layers[:2])


def test_mix_sums_gained_layers_and_meter_counts_clipping() -> None:
    layers = np.array([[0.5, 0.5], [0.25, 0.25], [0.5, -0.5], [0.5, -0.5]], np.float32)
    out = mix(layers, [1.0, 2.0], [0.0, 0.0])
    assert out.tolist() == [[1.5, -0.5], [1.25, -0.75]]
    meter = PeakMeter()
    meter.add(out)
    assert meter.clipped == 2 and meter.peak_dbfs == pytest.approx(20 * math.log10(1.5), abs=0.01)


# -- native stretch -------------------------------------------------------------------------
def _render(signal: np.ndarray, rate: float, semitones: int) -> np.ndarray:
    frames = signal.shape[1]
    total = export_job.output_frames(frames, rate)
    window = np.zeros((export_job.STRETCH_CHANNELS, frames), np.float32)
    window[: signal.shape[0]] = signal
    with native_stretch.Stretch(export_job.STRETCH_CHANNELS, SR) as st:
        blocks = -(-total // native_stretch.BLOCK)
        first, last = st.input_range(0.0, rate, 0, blocks)
        padded = np.zeros((export_job.STRETCH_CHANNELS, last - first), np.float32)
        a, b = max(first, 0), min(last, frames)
        padded[:, a - first:b - first] = window[:, a:b]
        out = st.render(padded, first, frames, 0.0, rate, semitones, 0, blocks)
    return out[:, :total]


@needs_stretch
def test_stretch_keeps_onsets_on_the_playback_time_map() -> None:
    clicks = np.zeros((2, SR * 4), np.float32)
    beats = np.arange(0.25, 3.8, 0.5)
    for t in beats:
        i = int(t * SR)
        clicks[:, i:i + 240] = np.hanning(480)[240:] * np.sin(2 * np.pi * 2000 * np.arange(240) / SR)
    out = _render(clicks, 0.75, 0)
    assert out.shape[1] == round(SR * 4 / 0.75)
    envelope = np.abs(out[0])
    found = []
    for t in beats:
        expected = t / 0.75
        lo, hi = int((expected - 0.1) * SR), int((expected + 0.1) * SR)
        onset = lo + int(np.argmax(envelope[lo:hi] > 0.3 * envelope[lo:hi].max()))
        found.append(onset / SR - expected)
    assert max(abs(d) for d in found) < 0.006, found  # within 6 ms of input time / rate


@needs_stretch
def test_stretch_transposes_and_is_deterministic() -> None:
    t = np.arange(SR * 3) / SR
    tone = np.vstack([0.5 * np.sin(2 * np.pi * 440 * t)] * 2).astype(np.float32)
    out = _render(tone, 1.0, 3)
    assert np.array_equal(out, _render(tone, 1.0, 3))
    seg = out[0, SR // 2: SR // 2 + SR * 2]
    spectrum = np.abs(np.fft.rfft(seg * np.hanning(seg.size)))
    peak_hz = np.argmax(spectrum) * SR / seg.size
    # Same few cents sharp as playback: Phase 05 measured +3 st at 524.60 Hz in the app (+4.5 cents).
    assert peak_hz == pytest.approx(440 * 2 ** (3 / 12), abs=2.0)


def test_layers_shorter_than_the_song_read_as_silence() -> None:
    maps = [np.ones((10, 2), np.float32), np.full((4, 2), 2.0, np.float32)]
    window = export_job.read_window(maps, -2, 8, 4)
    assert window.shape == (4, 10)
    assert window[0].tolist() == [0, 0] + [1] * 8 and window[2].tolist() == [0, 0, 2, 2, 2, 2, 0, 0, 0, 0]


def test_unused_channels_repeat_the_layers_like_the_worklet() -> None:
    # The worklet reads node channel c from queued array c % arrays: 2 layers (4 arrays) in 7
    # channels -> channels 4, 5, 6 are L0, R0, L1.
    maps = [np.stack([np.full(3, 1.0), np.full(3, 2.0)], 1).astype(np.float32),
            np.stack([np.full(3, 3.0), np.full(3, 4.0)], 1).astype(np.float32)]
    window = export_job.read_window(maps, 0, 3, 7)
    assert window[:, 0].tolist() == [1, 2, 3, 4, 1, 2, 3]


def test_names_and_output_rate() -> None:
    assert export_job.safe_name('a<b>:c/"d\\e|f?*g.  ') == "abcdefg"
    assert export_job.tempo_suffix(0.75, -2) == " (0,75x, -2 st)" and export_job.tempo_suffix(1, 0) == ""
    assert enc.output_rate(enc.FORMATS["mp3"], 96000) == 48000 and enc.output_rate(enc.FORMATS["mp3"], 88200) == 44100
    assert enc.output_rate(enc.FORMATS["flac"], 96000) == 96000


# -- the job, through the API -------------------------------------------------------------------
def _ffmpeg(*args: str) -> None:
    subprocess.run([str(ffmpeg.locate().ffmpeg), "-v", "error", "-nostdin", "-y", *args],
                   stdin=subprocess.DEVNULL, check=True, capture_output=True)


def _decode(path: Path, rate: int = SR) -> np.ndarray:
    out = subprocess.run([str(ffmpeg.locate().ffmpeg), "-v", "error", "-i", str(path), "-f", "f32le", "-ac", "2",
                          "-ar", str(rate), "-"], capture_output=True, check=True).stdout
    return np.frombuffer(out, "<f4").reshape(-1, 2)


@pytest.fixture()
def project(tmp_path: Path, app: FastAPI, client: TestClient, settings: Settings) -> dict:  # type: ignore[type-arg]
    song = tmp_path / "song.flac"
    _ffmpeg("-f", "lavfi", "-i", f"aevalsrc=0.4*sin(2*PI*440*t)|0.3*sin(2*PI*330*t):s={SR}:d=4",
            "-c:a", "flac", "-sample_fmt", "s32", str(song))
    response = client.post("/api/v1/imports", json={"source_path": str(song)})
    assert response.status_code == 202, response.text
    body = response.json()
    app.state.job_manager.wait(body["job"]["id"], timeout=60)
    project_id = body["project"]["id"]
    original = next(t for t in client.get(f"/api/v1/projects/{project_id}/tracks").json() if t["kind"] == "original")
    stem_dir = settings.projects_dir / project_id / "stems" / "s1"
    stem_dir.mkdir(parents=True)
    stems = {}
    factory = app.state.session_factory
    with factory.begin() as session:
        sep = Separation(project_id=project_id, source_track_id=original["id"], model_id="htdemucs", model_version="4",
                         model_sha256="x", cache_key="k", relative_dir=stem_dir.relative_to(settings.data_dir).as_posix(),
                         device="cpu", processing_s=1.0, output_gain=0.5)
        session.add(sep)
        session.flush()
        for name, expr in (("vocals", "0.2*sin(2*PI*440*t)|0.15*sin(2*PI*330*t)"), ("drums", "0.2*sin(2*PI*440*t)|0.15*sin(2*PI*330*t)")):
            path = stem_dir / f"{name}.flac"
            _ffmpeg("-f", "lavfi", "-i", f"aevalsrc={expr}:s={SR}:d=4", "-c:a", "flac", str(path))
            track = Track(project_id=project_id, kind="stem", stem_name=name, separation_id=sep.id, sample_rate=SR,
                          relative_path=path.relative_to(settings.data_dir).as_posix(), duration_s=4.0)
            session.add(track)
            session.flush()
            stems[name] = track.id
    return {"id": project_id, "original": original["id"], "stems": stems}


def _body(project: dict, **overrides: object) -> dict:  # type: ignore[type-arg]
    layers = [{"track_id": project["original"], "name": "original", "gain": 1.0, "pan": 0.0}]
    layers += [{"track_id": tid, "name": name, "label": name.title(), "gain": 0.0, "pan": 0.0} for name, tid in project["stems"].items()]
    body = {"kind": "mix", "format": "wav", "bit_depth": 24, "sample_rate": SR, "rate": 1.0, "semitones": 0, "layers": layers}
    body.update(overrides)
    return body


def _export(app: FastAPI, client: TestClient, project: dict, body: dict) -> dict:  # type: ignore[type-arg]
    response = client.post(f"/api/v1/projects/{project['id']}/exports", json=body)
    assert response.status_code == 202, response.text
    job_id = response.json()["id"]
    app.state.job_manager.wait(job_id, timeout=120)
    job = client.get(f"/api/v1/jobs/{job_id}").json()
    assert job["status"] == "completed", job
    result = client.get(f"/api/v1/projects/{project['id']}/exports/{job_id}")
    assert result.status_code == 200, result.text
    return result.json()


def test_mix_at_unity_is_the_playback_pcm(app: FastAPI, client: TestClient, settings: Settings, project: dict) -> None:  # type: ignore[type-arg]
    manifest = _export(app, client, project, _body(project))
    [item] = manifest["files"]
    assert item["name"].endswith(" - mix.wav") and manifest["sample_rate"] == SR
    got = _decode(settings.data_dir / item["relative_path"])
    pcm = next((settings.projects_dir / project["id"] / "cache" / "pcm").glob(f"{project['original']}@{SR}*.f32"))
    want = np.fromfile(pcm, "<f4").reshape(-1, 2)
    assert got.shape == want.shape
    assert np.abs(got - want).max() <= 2 ** -23 + 1e-9  # 24-bit quantisation only
    with app.state.session_factory() as session:
        rows = session.query(ExportHistory).all()
    assert [(r.export_type, r.format) for r in rows] == [("mix", "wav")]


@needs_stretch
def test_stems_at_075x_and_formats(app: FastAPI, client: TestClient, settings: Settings, project: dict) -> None:  # type: ignore[type-arg]
    ids = list(project["stems"].values())
    manifest = _export(app, client, project, _body(project, kind="stems", format="flac", bit_depth=16, rate=0.75,
                                                    semitones=2, stem_ids=ids))
    assert [f["label"] for f in manifest["files"]] == ["Vocals", "Drums"]
    assert manifest["files"][0]["name"].endswith(" - Vocals (0,75x, +2 st).flac")
    assert manifest["stems_level_db"] == pytest.approx(-6.02, abs=0.01)
    for item in manifest["files"]:
        audio = _decode(settings.data_dir / item["relative_path"])
        assert abs(audio.shape[0] - round(4 * SR / 0.75)) <= 1
    first = settings.projects_dir / project["id"] / "exports" / manifest["job_id"]
    for fmt in ("mp3", "m4a"):
        m = _export(app, client, project, _body(project, format=fmt, rate=1.25, layers=_body(project)["layers"]))
        audio = _decode(settings.data_dir / m["files"][0]["relative_path"])
        assert abs(audio.shape[0] / SR - 4 / 1.25) < 0.08  # encoder padding only
    assert not first.exists()  # only the latest export of a project is kept


def test_range_and_validation(app: FastAPI, client: TestClient, settings: Settings, project: dict) -> None:  # type: ignore[type-arg]
    manifest = _export(app, client, project, _body(project, start_s=1.0, end_s=3.0))
    assert manifest["duration_s"] == pytest.approx(2.0)
    url = f"/api/v1/projects/{project['id']}/exports"
    muted = _body(project)
    muted["layers"][0]["gain"] = 0.0
    assert client.post(url, json=muted).status_code == 409
    wrong_order = _body(project)
    wrong_order["layers"].reverse()
    assert client.post(url, json=wrong_order).status_code == 400
    assert client.post(url, json=_body(project, kind="stems")).status_code == 400
    assert client.post(url, json=_body(project, rate=2.0)).status_code == 422
    assert client.get(f"/api/v1/projects/{project['id']}/exports/../../x").status_code == 404


def test_0005_keeps_export_history_and_accepts_m4a(tmp_path: Path) -> None:
    from alembic import command

    from musicallab_engine.db.migrate import alembic_config

    eng = create_db_engine(tmp_path / "old.sqlite3")
    config = alembic_config()
    with eng.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "0004_track_mix")
        connection.execute(text("INSERT INTO projects (id, name, created_at, updated_at) VALUES ('p', 'P', '2026-01-01', '2026-01-01')"))
        connection.execute(text("INSERT INTO export_history (id, project_id, export_type, format, params_json, relative_path, created_at)"
                                " VALUES ('e', 'p', 'mix', 'mp3', '{}', 'a.mp3', '2026-01-01')"))
    upgrade_to_head(eng)
    with eng.begin() as conn:
        assert conn.execute(text("SELECT format, relative_path FROM export_history")).one() == ("mp3", "a.mp3")
        conn.execute(text("INSERT INTO export_history (id, project_id, export_type, format, params_json, relative_path, created_at)"
                          " VALUES ('f', 'p', 'mix', 'm4a', '{}', 'a.m4a', '2026-01-01')"))
        with pytest.raises(Exception):
            conn.execute(text("INSERT INTO export_history (id, project_id, export_type, format, params_json, relative_path, created_at)"
                              " VALUES ('g', 'p', 'mix', 'ogg', '{}', 'a.ogg', '2026-01-01')"))
    eng.dispose()
