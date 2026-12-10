"""Phase 05 engine (ADR-018): beat grid arithmetic and validation, Beat This! chunking, the
`analyze_beats` job, its cache and the beat routes. Never touches the network; the real-weights
test only runs when MLAB_TEST_MODELS_DIR holds beat_this/final0.ckpt."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import torch
from fastapi import FastAPI
from fastapi.testclient import TestClient

from musicallab_engine.ai_models import catalog
from musicallab_engine.analysis import beats_backend, beats_job, grid
from musicallab_engine.config import Settings
from musicallab_engine.db.models import InstalledModel
from musicallab_engine.separation import demucs_backend
from tests.test_import import _import_new, _wait
from tests.test_separation import SOURCES, _tone


# -- grid ----------------------------------------------------------------------------------------
def test_tempo_ignores_outliers_and_frame_rounding() -> None:
    period = 60 / 97.5
    beats = [round(i * period / 0.02) * 0.02 for i in range(64)]  # 20 ms frame grid
    beats.insert(10, beats[9] + 0.15)                             # one extra beat
    del beats[40]                                                 # one missed beat
    assert grid.tempo_bpm(beats) == pytest.approx(97.5, abs=0.1)
    assert grid.tempo_bpm([1.0]) is None


def test_beats_per_bar_from_downbeats() -> None:
    beats = [i * 0.5 for i in range(24)]
    assert grid.beats_per_bar(beats, beats[::3]) == 3
    assert grid.beats_per_bar(beats, beats[::4]) == 4
    assert grid.beats_per_bar(beats, []) == grid.DEFAULT_BEATS_PER_BAR


@pytest.mark.parametrize(
    "beats, downbeats",
    [
        ([0.5, 0.4], []),                    # out of order
        ([0.5, 0.55], []),                   # closer than 100 ms
        ([-0.1, 0.5], []),                   # before the song
        ([0.5, 11.0], []),                   # after the song
        ([0.5, float("nan")], []),           # not finite
        ([0.5, 1.0], [0.75]),                # downbeat that is not a beat
        ([0.5, 1.0], [1.0, 0.5]),            # downbeats out of order
    ],
)
def test_validate_rejects_bad_grids(beats: list[float], downbeats: list[float]) -> None:
    with pytest.raises(grid.GridError):
        grid.validate(beats, downbeats, 10.0)


def test_validate_rounds_and_accepts() -> None:
    assert grid.validate([0.1234567, 1.0], [1.0], 10.0) == ([0.123457, 1.0], [1.0])


def test_clean_drops_close_beats_and_snaps_downbeats() -> None:
    beats, downbeats = grid.clean([0.0, 0.04, 0.5, 1.0, 1.5, 20.0], [0.03, 0.97, 1.02], 10.0)
    assert beats == [0.0, 0.5, 1.0, 1.5]
    assert downbeats == [0.0, 1.0]  # 0.97 and 1.02 both snap to 1.0: kept once


# -- backend chunking ----------------------------------------------------------------------------
@pytest.mark.parametrize("frames", [100, 1488, 1500, 3000, 4321])
def test_split_and_aggregate_cover_every_frame_once(frames: int) -> None:
    """A "model" that echoes the frame index must give back 0..frames-1 after aggregation."""
    spect = torch.arange(frames, dtype=torch.float32)[:, None].repeat(1, 3) + 1
    chunks, starts = beats_backend.split_piece(spect, 1500, 6)
    assert all(c.shape == (min(1500, c.shape[0]), 3) for c in chunks)
    preds = [{"beat": c[:, 0], "downbeat": -c[:, 0]} for c in chunks]
    beat, downbeat = beats_backend.aggregate(preds, starts, frames, 1500, 6, "cpu")
    assert torch.equal(beat, torch.arange(frames, dtype=torch.float32) + 1)
    assert torch.equal(downbeat, -beat)


# -- manifest ------------------------------------------------------------------------------------
def test_manifest_beat_this_entry() -> None:
    spec = catalog.get_spec("beat_this_final0")
    assert spec is not None and spec.pipeline == "beat_this" and spec.kind == "beats" and spec.sources == ()
    [f] = spec.files
    assert f.url == "https://cloud.cp.jku.at/public.php/dav/files/7ik4RrBKTS273gp/final0.ckpt"
    assert (f.size, f.sha256) == (81058141, "8c328b45f59d8dd3dff219253ff6a8d6482be57d0133a29140e2febbf8eb8331")
    assert catalog.host_allowed("cloud.cp.jku.at", catalog.manifest().allowed_hosts)
    assert {s.kind for s in catalog.manifest().models.values()} == {"separation", "beats", "chords", "runtime"}


# -- job and routes with a fake model ------------------------------------------------------------
BEAT_PAYLOAD = os.urandom(1024 * 1024 + 3)
PERIOD = 0.5  # 120 BPM


def _fake_manifest() -> catalog.Manifest:
    beats = catalog.ModelSpec(
        id="beatsy", family="beat_this", name="Beatsy", description="test", version="1", license="MIT",
        recommended=True, sources=(), pipeline="beat_this", weights=None,
        files=(catalog.ModelFile("beatsy.ckpt", "https://models.example/beatsy.ckpt", len(BEAT_PAYLOAD),
                                 hashlib.sha256(BEAT_PAYLOAD).hexdigest()),),
    )
    sep = catalog.ModelSpec(
        id="tiny", family="demucs", name="Tiny", description="test", version="1", license="MIT",
        recommended=True, sources=SOURCES, weights=None,
        files=(catalog.ModelFile("tiny-1.th", "https://models.example/tiny-1.th", 10, "0" * 64),),
    )
    return catalog.Manifest(allowed_hosts=frozenset({"models.example"}), models={"beatsy": beats, "tiny": sep})


def _install(app: FastAPI, settings: Settings, spec: catalog.ModelSpec) -> None:
    path = catalog.file_path(settings.models_dir, spec, spec.files[0])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(BEAT_PAYLOAD)
    with app.state.session_factory.begin() as session:
        session.add(InstalledModel(
            name=spec.id, version=spec.version, relative_path=spec.relative_dir(),
            sha256=spec.combined_sha256, size_bytes=spec.size_bytes, license=spec.license,
        ))


@pytest.fixture()
def fake_beats(
    monkeypatch: pytest.MonkeyPatch, app: FastAPI, settings: Settings
) -> dict[str, Any]:
    manifest = _fake_manifest()
    monkeypatch.setattr(catalog, "manifest", lambda: manifest)
    state: dict[str, Any] = {"calls": 0, "devices": [], "oom": False, "samples": None}
    monkeypatch.setattr(beats_backend, "load", lambda models_dir, spec: object())
    monkeypatch.setattr(demucs_backend, "best_device", lambda: "cuda")

    def analyze(model: Any, mono: np.ndarray, device: str, on_chunk: Any, check: Any) -> tuple[np.ndarray, np.ndarray]:
        state["calls"] += 1
        state["devices"].append(device)
        state["samples"] = mono.shape
        if state["oom"] and device == "cuda":
            raise demucs_backend.GpuOutOfMemory("CUDA out of memory")
        check()
        on_chunk(1, 1)
        duration = mono.shape[0] / beats_backend.SAMPLE_RATE
        beats = np.arange(0.0, duration, PERIOD)
        beats = np.concatenate([beats, [beats[2] + 0.03]])  # a spurious beat 30 ms after another
        return beats, beats[::4][:-1] if len(beats) > 4 else beats[:1]

    monkeypatch.setattr(beats_backend, "analyze", analyze)
    _install(app, settings, manifest.models["beatsy"])
    return state


def _analyze(app: FastAPI, client: TestClient, project_id: str) -> dict[str, Any]:
    response = client.post(f"/api/v1/projects/{project_id}/beats", json={"model_id": "beatsy"})
    assert response.status_code == 202, response.text
    job = _wait(app, client, response.json()["job"]["id"])
    assert job["status"] == "completed", job
    return client.get(f"/api/v1/projects/{project_id}/beats").json()


def test_analysis_stores_clean_grid_and_uses_cache(
    fake_beats: dict[str, Any], tmp_path: Path, app: FastAPI, client: TestClient
) -> None:
    source = _tone(tmp_path / "song.flac", seconds=4.0)
    project, _ = _import_new(app, client, source)
    pid = project["id"]
    assert client.get(f"/api/v1/projects/{pid}/beats").json() is None

    out = _analyze(app, client, pid)
    assert fake_beats["samples"] == (4 * beats_backend.SAMPLE_RATE,)  # 22 050 Hz mono
    assert out["beats"] == [i * PERIOD for i in range(8)]  # spurious beat dropped
    assert out["downbeats"] == [0.0, 2.0]
    assert out["bpm"] == 120.0 and out["beats_per_bar"] == 4 and out["edited"] is False
    assert out["detected_bpm"] == 120.0 and out["detected_beat_count"] == 8
    assert out["model_id"] == "beatsy" and out["device"] == "cuda"

    # Same song, same model: answered from the cache, no second run.
    again = client.post(f"/api/v1/projects/{pid}/beats", json={"model_id": "beatsy"})
    assert again.status_code == 200 and again.json()["beats"]["id"] == out["id"]
    # Another project with the same song: the detected grid is copied.
    other, _ = _import_new(app, client, source)
    copied = client.post(f"/api/v1/projects/{other['id']}/beats", json={"model_id": "beatsy"})
    assert copied.status_code == 200, copied.text
    body = copied.json()["beats"]
    assert body["id"] != out["id"] and body["device"] == "cache" and body["beats"] == out["beats"]
    assert fake_beats["calls"] == 1

    # Deleting the project removes its analyses.
    assert client.delete(f"/api/v1/projects/{other['id']}").status_code == 204
    assert client.get(f"/api/v1/projects/{other['id']}/beats").status_code == 404


def test_edit_validate_and_reset(
    fake_beats: dict[str, Any], tmp_path: Path, app: FastAPI, client: TestClient
) -> None:
    project, _ = _import_new(app, client, _tone(tmp_path / "song.flac", seconds=4.0))
    out = _analyze(app, client, project["id"])
    aid = out["id"]

    half = out["beats"][::2]  # "½×": 60 BPM
    edited = client.put(f"/api/v1/analyses/{aid}/beats", json={"beats": half, "downbeats": [0.0], "beats_per_bar": 3})
    assert edited.status_code == 200, edited.text
    body = edited.json()
    assert body["bpm"] == 60.0 and body["edited"] is True and body["beats_per_bar"] == 3
    assert body["detected_bpm"] == 120.0
    assert client.get(f"/api/v1/projects/{project['id']}/beats").json()["beats"] == half

    for bad in (
        {"beats": [1.0, 0.5], "downbeats": []},
        {"beats": [0.5, 1.0], "downbeats": [0.7]},
        {"beats": [0.5, 99.0], "downbeats": []},
        {"beats": [0.5], "downbeats": [], "extra": 1},
        {"beats": [0.5], "downbeats": [], "beats_per_bar": 13},
    ):
        assert client.put(f"/api/v1/analyses/{aid}/beats", json=bad).status_code == 422, bad

    reset = client.post(f"/api/v1/analyses/{aid}/beats/reset")
    assert reset.status_code == 200
    assert reset.json()["beats"] == out["beats"] and reset.json()["edited"] is False
    assert reset.json()["beats_per_bar"] == 4
    assert client.put("/api/v1/analyses/nope/beats", json={"beats": [], "downbeats": []}).status_code == 404


def test_gpu_out_of_memory_falls_back_to_cpu(
    fake_beats: dict[str, Any], tmp_path: Path, app: FastAPI, client: TestClient
) -> None:
    fake_beats["oom"] = True
    project, _ = _import_new(app, client, _tone(tmp_path / "song.flac"))
    out = _analyze(app, client, project["id"])
    assert fake_beats["devices"] == ["cuda", "cpu"] and out["device"] == "cpu"


def test_preconditions_and_model_kinds(
    fake_beats: dict[str, Any], tmp_path: Path, app: FastAPI, client: TestClient, settings: Settings
) -> None:
    empty = client.post("/api/v1/projects", json={"name": "vazio"}).json()
    r = client.post(f"/api/v1/projects/{empty['id']}/beats", json={"model_id": "beatsy"})
    assert r.status_code == 409
    project, _ = _import_new(app, client, _tone(tmp_path / "song.flac"))
    pid = project["id"]
    # A separation model cannot detect beats, nor a beats model separate.
    assert client.post(f"/api/v1/projects/{pid}/beats", json={"model_id": "tiny"}).status_code == 400
    assert client.post(f"/api/v1/projects/{pid}/separations", json={"model_id": "beatsy"}).status_code == 400
    assert client.post(f"/api/v1/projects/{pid}/beats", json={"model_id": "nope"}).status_code == 404
    assert client.get("/api/v1/projects/nope/beats").status_code == 404
    kinds = {m["id"]: m["kind"] for m in client.get("/api/v1/models").json()}
    assert kinds == {"beatsy": "beats", "tiny": "separation"}
    # Not installed: removed weights.
    shutil.rmtree(settings.models_dir / "beat_this")
    assert client.post(f"/api/v1/projects/{pid}/beats", json={"model_id": "beatsy"}).status_code == 409


def test_cache_key_changes_with_inputs() -> None:
    manifest = _fake_manifest()
    spec = manifest.models["beatsy"]

    class _T:
        sha256 = "a" * 64

    key = beats_job.compute_cache_key(_T(), spec)  # type: ignore[arg-type]
    other = catalog.ModelSpec(**{**spec.__dict__, "version": "2"})
    assert beats_job.compute_cache_key(_T(), other) != key  # type: ignore[arg-type]
    _T.sha256 = "b" * 64
    assert beats_job.compute_cache_key(_T(), spec) != key  # type: ignore[arg-type]


# -- real weights (optional) ---------------------------------------------------------------------
MODELS_DIR = os.environ.get("MLAB_TEST_MODELS_DIR")


@pytest.mark.skipif(
    not MODELS_DIR or not (Path(MODELS_DIR) / "beat_this" / "final0.ckpt").is_file(),
    reason="MLAB_TEST_MODELS_DIR without beat_this/final0.ckpt",
)
def test_real_beat_this_finds_a_click_track() -> None:
    spec = catalog.get_spec("beat_this_final0")
    assert spec is not None
    model = beats_backend.load(Path(str(MODELS_DIR)), spec)
    rate, bpm, seconds = beats_backend.SAMPLE_RATE, 120.0, 40.0  # > one 30 s chunk
    mono = np.zeros(int(rate * seconds), dtype=np.float32)
    rng = np.random.default_rng(0)

    def hit(start: int, length_s: float, decay_s: float, wave: np.ndarray, gain: float) -> None:
        n = min(int(length_s * rate), mono.size - start)
        mono[start:start + n] += (gain * np.exp(-np.arange(n) / (decay_s * rate)) * wave[:n]).astype(np.float32)

    # A drum-kit pattern (a bare click track is not music to the model): kick on 1 and 3, a
    # noise "snare" on 2 and 4, a hi-hat-like click on every beat, louder on the downbeat.
    for i, t in enumerate(np.arange(0.5, seconds - 0.5, 60 / bpm)):
        start = int(t * rate)
        n = np.arange(int(0.12 * rate))
        hit(start, 0.03, 0.006, np.sin(2 * np.pi * (1500 if i % 4 == 0 else 1000) * n / rate), 0.6 if i % 4 == 0 else 0.35)
        if i % 2 == 0:
            hit(start, 0.12, 0.03, np.sin(2 * np.pi * 60 * n / rate), 0.5)
        else:
            hit(start, 0.08, 0.02, rng.standard_normal(n.size), 0.2)
    chunks: list[tuple[int, int]] = []
    beats, _ = beats_backend.analyze(model, mono, demucs_backend.best_device(), lambda i, n: chunks.append((i, n)), lambda: None)
    assert chunks[-1][0] == chunks[-1][1] == 2
    assert grid.tempo_bpm(beats) == pytest.approx(bpm, abs=1.0)
    expected = np.arange(0.5, seconds - 0.5, 60 / bpm)
    errors = [np.min(np.abs(expected - b)) for b in beats]
    assert np.median(errors) < 0.03 and len(beats) >= 0.9 * len(expected)


def test_beats_data_json_is_plain_json(
    fake_beats: dict[str, Any], tmp_path: Path, app: FastAPI, client: TestClient
) -> None:
    project, _ = _import_new(app, client, _tone(tmp_path / "song.flac"))
    out = _analyze(app, client, project["id"])
    with app.state.session_factory() as session:
        from musicallab_engine.db.models import Analysis

        row = session.get(Analysis, out["id"])
        assert row is not None and row.analysis_type == "beats" and row.engine_version == "beat_this-1"
        data = json.loads(row.data_json)
        assert set(data) >= {"detected", "beats", "downbeats", "bpm", "beats_per_bar", "edited",
                             "model_id", "model_version", "model_sha256", "cache_key", "params",
                             "device", "processing_s"}
