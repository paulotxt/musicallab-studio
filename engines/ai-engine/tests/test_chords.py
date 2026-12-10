"""Phase 06 engine (ADR-020): chord labels, key and key changes, structure, segment decoding, the
`analyze_chords` job, its cache and the chord routes. Never touches the network; the real-weights
test only runs when MLAB_TEST_MODELS_DIR holds chords/lv_chordia_s0..4.sdict."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import torch
from fastapi import FastAPI
from fastapi.testclient import TestClient

from musicallab_engine.ai_models import catalog
from musicallab_engine.analysis import chords_backend, chords_job, harmony, structure
from musicallab_engine.analysis.lv_chordia import xhmm
from musicallab_engine.config import Settings
from musicallab_engine.db.models import Analysis, InstalledModel
from musicallab_engine.separation import demucs_backend
from tests.test_import import _import_new, _wait
from tests.test_separation import SOURCES, _tone

MAJOR_PROGRESSION = [(0, "maj"), (5, "maj"), (7, "7"), (9, "min"), (5, "maj"), (7, "maj"), (0, "maj")]  # I IV V7 vi IV V I
MINOR_PROGRESSION = [(0, "min"), (5, "min"), (7, "7"), (0, "min"), (8, "maj"), (7, "maj"), (0, "min")]  # i iv V7 i VI V i


def _progression(tonic: int, steps: list[tuple[int, str]], start: float = 0.0, each: float = 2.0, times: int = 2) -> list[dict]:
    out, t = [], start
    for _ in range(times):
        for interval, quality in steps:
            out.append({"start": t, "end": t + each, "label": f"{harmony.PC_NAMES[(tonic + interval) % 12]}:{quality}", "confidence": 0.9})
            t += each
    return out


# -- labels ---------------------------------------------------------------------------------------
def test_parse_labels() -> None:
    c = harmony.parse("C:maj")
    assert c is not None and (c.root, c.bass, c.pitch_classes) == (0, 0, (0, 4, 7))
    g = harmony.parse("G:maj/3")
    assert g is not None and (g.root, g.bass, g.pitch_classes) == (7, 11, (2, 7, 11))
    f = harmony.parse("F#:hdim7")
    assert f is not None and f.pitch_classes == (0, 4, 6, 9)
    s = harmony.parse("C:sus4(b7)")
    assert s is not None and s.pitch_classes == (0, 5, 7, 10)
    assert harmony.parse("N") is None and harmony.parse("X") is None
    for bad in ("C", "H:maj", "C:foo", "C:maj/9", ":maj", "C:maj/"):
        with pytest.raises(ValueError):
            harmony.parse(bad)


def test_every_label_the_decoder_can_output_parses() -> None:
    decoder = xhmm.XHMMDecoder(chords_backend.CHORD_LIST)
    names = [name for _, name in decoder.known_chord_array]
    assert len(names) > 150 and names[0] == "N"
    for name in names[1:]:
        parsed = harmony.parse(name)
        assert parsed is not None, name
        assert parsed.bass in parsed.pitch_classes


# -- key --------------------------------------------------------------------------------------------
@pytest.mark.parametrize("tonic", range(12))
@pytest.mark.parametrize("mode", ["major", "minor"])
def test_global_key_of_cadential_progressions(tonic: int, mode: str) -> None:
    chords = _progression(tonic, MAJOR_PROGRESSION if mode == "major" else MINOR_PROGRESSION)
    key = harmony.global_key(chords, chords[-1]["end"])
    assert key is not None
    assert (key["pc"], key["mode"]) == (tonic, mode), key
    assert key["key"] == harmony.key_name(tonic, mode)
    assert 0 < key["confidence"] <= 1 and key["candidates"][0]["key"] == key["key"]


def test_no_chords_no_key() -> None:
    silence = [{"start": 0.0, "end": 30.0, "label": "N", "confidence": 1.0}]
    assert harmony.global_key(silence, 30.0) is None
    assert harmony.key_segments(silence, 30.0) == []


def test_modulation_starts_at_the_first_chord_of_the_new_key() -> None:
    # 56 s in C major, then 56 s in D major: the key change lands exactly on the first D chord.
    c = _progression(0, MAJOR_PROGRESSION, times=4)
    d = _progression(2, MAJOR_PROGRESSION, start=c[-1]["end"], times=4)
    duration = d[-1]["end"]
    regions = harmony.key_segments(c + d, duration)
    assert [r["key"] for r in regions] == ["C:maj", "D:maj"]
    assert regions[0]["start"] == 0.0 and regions[-1]["end"] == pytest.approx(duration)
    assert regions[1]["start"] == pytest.approx(d[0]["start"])
    # Equal time in both keys: the global key is one of them, never a third key in between.
    key = harmony.global_key(c + d, duration)
    assert key is not None and key["key"] in {"C:maj", "D:maj"}


def test_a_short_borrowed_chord_is_not_a_modulation() -> None:
    chords = _progression(0, MAJOR_PROGRESSION, times=6)
    chords[20]["label"] = "Ab:maj"  # one borrowed chord (bVI) for 2 s
    regions = harmony.key_segments(chords, chords[-1]["end"])
    assert [r["key"] for r in regions] == ["C:maj"]


# -- structure --------------------------------------------------------------------------------------
def _synthetic_cqt(chords: list[dict], duration: float, timbre: dict[str, float] | None = None) -> np.ndarray:
    """(frames, 288) "CQT": energy in every octave of the chord's notes, plus a broadband floor
    whose level can differ per section label (timbre)."""
    frames = int(duration * structure.FPS)
    out = np.full((frames, 288), 0.01, dtype=np.float32)
    rng = np.random.default_rng(0)
    for c in chords:
        a, b = int(c["start"] * structure.FPS), int(c["end"] * structure.FPS)
        parsed = harmony.parse(c["label"])
        if parsed is None:
            continue
        for pc in parsed.pitch_classes:
            m = (pc - 6) % 12
            out[a:b, [3 * (m + 12 * o) for o in range(8) if 3 * (m + 12 * o) < 288]] += 1.0
        if timbre:
            out[a:b, 200:] += timbre.get(c.get("section", ""), 0.0)
    return out + 0.01 * rng.random(out.shape, dtype=np.float32)


def test_structure_finds_repeated_sections() -> None:
    verse = _progression(0, [(0, "maj"), (5, "maj")], each=2.0, times=4)        # C F, 16 s
    chorus = _progression(0, [(9, "min"), (7, "maj"), (2, "min"), (7, "maj")], each=2.0, times=2)  # Am G Dm G
    chords, t = [], 0.0
    for part in (verse, chorus, verse, chorus):
        for c in part:
            chords.append({**c, "start": c["start"] + t, "end": c["end"] + t})
        t += part[-1]["end"]
    sections = structure.segment(_synthetic_cqt(chords, t), chords, t)
    assert [s["label"] for s in sections] == ["A", "B", "A", "B"], sections
    assert [s["start"] for s in sections] == pytest.approx([0.0, 16.0, 32.0, 48.0])
    assert sections[-1]["end"] == pytest.approx(t)


def test_structure_of_a_short_or_empty_song() -> None:
    chords = [{"start": 0.0, "end": 10.0, "label": "C:maj", "confidence": 1.0}]
    assert structure.segment(_synthetic_cqt(chords, 10.0), chords, 10.0) == [{"start": 0.0, "end": 10.0, "label": "A"}]
    assert structure.segment(np.zeros((0, 288), dtype=np.float32), [], 0.0) == []


# -- decoding to segments ---------------------------------------------------------------------------
def test_decode_builds_segments_with_posterior_confidence(monkeypatch: pytest.MonkeyPatch) -> None:
    names = ["N", "C:maj", "G:maj"]
    ids = np.array([1, 1, 1, 2, 2, 0])
    logprob = np.log(np.array([
        [0.1, 0.8, 0.1], [0.1, 0.8, 0.1], [0.2, 0.6, 0.2],
        [0.25, 0.25, 0.5], [0.0001, 0.0001, 0.9998], [0.7, 0.2, 0.1],
    ]))
    monkeypatch.setattr(xhmm.XHMMDecoder, "decode_frames", lambda self, probs: (names, ids, logprob))
    dt = chords_backend.HOP / chords_backend.SAMPLE_RATE
    out = chords_backend.decode([], duration=5.5 * dt)
    assert [c["label"] for c in out] == ["C:maj", "G:maj", "N"]
    assert out[0]["start"] == 0.0 and out[1]["start"] == round(3 * dt, 3)
    assert out[-1]["end"] == round(5.5 * dt, 3)  # the last segment ends at the song's end
    assert out[0]["confidence"] == pytest.approx((0.8 + 0.8 + 0.6) / 3, abs=1e-4)
    assert out[1]["confidence"] == pytest.approx((0.5 + 0.9998) / 2, abs=1e-4)


@pytest.mark.skipif(not torch.cuda.is_available(), reason="needs CUDA")
def test_infer_moves_the_lstm_to_cpu_when_cudnn_refuses() -> None:
    calls: list[tuple[str, bool]] = []

    class _Net:
        def __init__(self) -> None:
            self.device = "cpu"

        def to(self, device: str) -> _Net:
            self.device = device
            return self

        def infer(self, x: torch.Tensor, lstm_on_cpu: bool = False) -> tuple[torch.Tensor, ...]:
            calls.append((self.device, lstm_on_cpu))
            if not lstm_on_cpu:
                raise RuntimeError("cuDNN error: CUDNN_STATUS_NOT_SUPPORTED. This error may appear if ...")
            return tuple(torch.full((x.shape[0], 2), 0.5) for _ in range(6))

    progress: list[tuple[int, int]] = []
    probs, where = chords_backend.infer([_Net(), _Net()], np.zeros((10, 288), np.float32), "cuda",
                                        lambda i, n: progress.append((i, n)), lambda: None)
    assert where == "cpu" and progress == [(1, 2), (2, 2)]
    assert calls == [("cuda", False), ("cuda", True), ("cuda", True)]  # 2nd member goes straight to the CPU LSTM
    assert len(probs) == 6 and probs[0].shape == (10, 2)


# -- manifest -------------------------------------------------------------------------------------
def test_manifest_lv_chordia_entry() -> None:
    spec = catalog.get_spec("lv_chordia")
    assert spec is not None and spec.pipeline == "lv_chordia" and spec.kind == "chords" and spec.sources == ()
    assert [f.name for f in spec.files] == [f"lv_chordia_s{i}.sdict" for i in range(5)]
    commit = "91f77c5f829cf5839b7a28af84728153eebd7a53"
    for i, f in enumerate(spec.files):
        assert f.url == (f"https://raw.githubusercontent.com/openmirlab/lv-chordia/{commit}/weights/"
                         f"joint_chord_net_ismir_naive_v1.0_reweight%280.0%2C10.0%29_s{i}.best.sdict")
        assert 5_700_000 < f.size < 5_800_000 and len(f.sha256) == 64
    assert spec.files[0].sha256 == "921b42d5d1cf9ce1c0c0e45a74d409b8066e0acec46058ef74e24ee0fb540761"
    assert catalog.host_allowed("raw.githubusercontent.com", catalog.manifest().allowed_hosts)
    assert not catalog.host_allowed("evil.githubusercontent.com", catalog.manifest().allowed_hosts)


def test_manifest_rejects_a_chord_model_without_five_files() -> None:
    raw = json.loads(catalog.MANIFEST_PATH.read_text("utf-8"))
    entry = next(m for m in raw["models"] if m["id"] == "lv_chordia")
    entry["files"] = entry["files"][:4]
    with pytest.raises(ValueError, match="invalid lv_chordia model"):
        catalog._parse(raw)


# -- job and routes with a fake model ---------------------------------------------------------------
PAYLOAD = os.urandom(4096)


def _fake_manifest() -> catalog.Manifest:
    chords = catalog.ModelSpec(
        id="chordy", family="chords", name="Chordy", description="test", version="1", license="MIT",
        recommended=True, sources=(), pipeline="lv_chordia", weights=None,
        files=tuple(catalog.ModelFile(f"chordy_s{i}.sdict", f"https://models.example/s{i}", len(PAYLOAD),
                                      hashlib.sha256(PAYLOAD).hexdigest()) for i in range(5)),
    )
    sep = catalog.ModelSpec(
        id="tiny", family="demucs", name="Tiny", description="test", version="1", license="MIT",
        recommended=True, sources=SOURCES, weights=None,
        files=(catalog.ModelFile("tiny-1.th", "https://models.example/tiny-1.th", 10, "0" * 64),),
    )
    return catalog.Manifest(allowed_hosts=frozenset({"models.example"}), models={"chordy": chords, "tiny": sep})


@pytest.fixture()
def fake_chords(monkeypatch: pytest.MonkeyPatch, app: FastAPI, settings: Settings) -> dict[str, Any]:
    manifest = _fake_manifest()
    monkeypatch.setattr(catalog, "manifest", lambda: manifest)
    state: dict[str, Any] = {"calls": 0, "devices": [], "oom": False, "frames": None}
    monkeypatch.setattr(chords_backend, "load", lambda models_dir, spec: [object()] * 5)
    monkeypatch.setattr(demucs_backend, "best_device", lambda: "cuda")

    def infer(nets: Any, features: np.ndarray, device: str, on_net: Any, check: Any) -> tuple[list[np.ndarray], str]:
        state["calls"] += 1
        state["devices"].append(device)
        state["frames"] = features.shape
        if state["oom"] and device == "cuda":
            raise demucs_backend.GpuOutOfMemory("CUDA out of memory")
        check()
        for i in range(5):
            on_net(i + 1, 5)
        return [np.zeros((features.shape[0], 1))] * 6, device

    def decode(probs: list[np.ndarray], duration: float) -> list[dict]:
        out = _progression(7, MAJOR_PROGRESSION, each=0.5, times=1)  # G major, 3.5 s
        out[-1]["end"] = duration
        return out

    monkeypatch.setattr(chords_backend, "infer", infer)
    monkeypatch.setattr(chords_backend, "decode", decode)
    spec = manifest.models["chordy"]
    for f in spec.files:
        path = catalog.file_path(settings.models_dir, spec, f)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(PAYLOAD)
    with app.state.session_factory.begin() as session:
        session.add(InstalledModel(
            name=spec.id, version=spec.version, relative_path=spec.relative_dir(),
            sha256=spec.combined_sha256, size_bytes=spec.size_bytes, license=spec.license,
        ))
    return state


def _analyze(app: FastAPI, client: TestClient, project_id: str) -> dict[str, Any]:
    response = client.post(f"/api/v1/projects/{project_id}/chords", json={"model_id": "chordy"})
    assert response.status_code == 202, response.text
    job = _wait(app, client, response.json()["job"]["id"])
    assert job["status"] == "completed", job
    return client.get(f"/api/v1/projects/{project_id}/chords").json()


def test_analysis_stores_chords_key_sections_and_uses_cache(
    fake_chords: dict[str, Any], tmp_path: Path, app: FastAPI, client: TestClient
) -> None:
    source = _tone(tmp_path / "song.flac", seconds=4.0)
    project, _ = _import_new(app, client, source)
    pid = project["id"]
    assert client.get(f"/api/v1/projects/{pid}/chords").json() is None

    out = _analyze(app, client, pid)
    frames = fake_chords["frames"]
    assert frames[1] == 288 and abs(frames[0] - 4.0 * chords_backend.SAMPLE_RATE / chords_backend.HOP) <= 2
    assert [c["label"] for c in out["chords"]][:3] == ["G:maj", "C:maj", "D:7"]
    assert out["chords"][-1]["end"] == pytest.approx(4.0, abs=0.01)
    assert out["key"]["key"] == "G:maj" and out["keys"][0]["key"] == "G:maj"
    assert out["sections"] == [{"start": 0.0, "end": pytest.approx(4.0, abs=0.01), "label": "A"}]
    assert out["model_id"] == "chordy" and out["device"] == "cuda"

    again = client.post(f"/api/v1/projects/{pid}/chords", json={"model_id": "chordy"})
    assert again.status_code == 200 and again.json()["chords"]["id"] == out["id"]
    other, _ = _import_new(app, client, source)
    copied = client.post(f"/api/v1/projects/{other['id']}/chords", json={"model_id": "chordy"})
    assert copied.status_code == 200, copied.text
    body = copied.json()["chords"]
    assert body["id"] != out["id"] and body["device"] == "cache" and body["chords"] == out["chords"]
    assert fake_chords["calls"] == 1

    with app.state.session_factory() as session:
        row = session.get(Analysis, out["id"])
        assert row is not None and row.analysis_type == "chords" and row.engine_version == "lv_chordia-1"
        data = json.loads(row.data_json)
        assert set(data) >= {"chords", "key", "keys", "sections", "model_id", "model_version", "model_sha256",
                             "cache_key", "params", "device", "lstm_device", "processing_s"}

    assert client.delete(f"/api/v1/projects/{other['id']}").status_code == 204
    assert client.get(f"/api/v1/projects/{other['id']}/chords").status_code == 404


def test_gpu_out_of_memory_falls_back_to_cpu(
    fake_chords: dict[str, Any], tmp_path: Path, app: FastAPI, client: TestClient
) -> None:
    fake_chords["oom"] = True
    project, _ = _import_new(app, client, _tone(tmp_path / "song.flac"))
    out = _analyze(app, client, project["id"])
    assert fake_chords["devices"] == ["cuda", "cpu"] and out["device"] == "cpu"


def test_preconditions_and_model_kinds(
    fake_chords: dict[str, Any], tmp_path: Path, app: FastAPI, client: TestClient, settings: Settings
) -> None:
    empty = client.post("/api/v1/projects", json={"name": "vazio"}).json()
    assert client.post(f"/api/v1/projects/{empty['id']}/chords", json={"model_id": "chordy"}).status_code == 409
    project, _ = _import_new(app, client, _tone(tmp_path / "song.flac"))
    pid = project["id"]
    assert client.post(f"/api/v1/projects/{pid}/chords", json={"model_id": "tiny"}).status_code == 400
    assert client.post(f"/api/v1/projects/{pid}/separations", json={"model_id": "chordy"}).status_code == 400
    assert client.post(f"/api/v1/projects/{pid}/beats", json={"model_id": "chordy"}).status_code == 400
    assert client.post(f"/api/v1/projects/{pid}/chords", json={"model_id": "nope"}).status_code == 404
    assert client.post(f"/api/v1/projects/{pid}/chords", json={"model_id": "../x"}).status_code == 422
    assert client.get("/api/v1/projects/nope/chords").status_code == 404
    kinds = {m["id"]: m["kind"] for m in client.get("/api/v1/models").json()}
    assert kinds == {"chordy": "chords", "tiny": "separation"}
    (settings.models_dir / "chords" / "chordy_s3.sdict").unlink()
    assert client.post(f"/api/v1/projects/{pid}/chords", json={"model_id": "chordy"}).status_code == 409


def test_cache_key_changes_with_inputs() -> None:
    spec = _fake_manifest().models["chordy"]

    class _T:
        sha256 = "a" * 64

    key = chords_job.compute_cache_key(_T(), spec)  # type: ignore[arg-type]
    assert chords_job.compute_cache_key(_T(), catalog.ModelSpec(**{**spec.__dict__, "version": "2"})) != key  # type: ignore[arg-type]
    _T.sha256 = "b" * 64
    assert chords_job.compute_cache_key(_T(), spec) != key  # type: ignore[arg-type]


# -- real weights (optional) ------------------------------------------------------------------------
MODELS_DIR = os.environ.get("MLAB_TEST_MODELS_DIR")


@pytest.mark.skipif(
    not MODELS_DIR or not all((Path(MODELS_DIR) / "chords" / f"lv_chordia_s{i}.sdict").is_file() for i in range(5)),
    reason="MLAB_TEST_MODELS_DIR without chords/lv_chordia_s0..4.sdict",
)
def test_real_lv_chordia_names_synthesized_chords() -> None:
    """Piano-like tones (decaying harmonics) playing C, G/B, A:min, F, G:7, C: 2.5 s each."""
    spec = catalog.get_spec("lv_chordia")
    assert spec is not None
    nets = chords_backend.load(Path(str(MODELS_DIR)), spec)
    rate, each = chords_backend.SAMPLE_RATE, 2.5
    progression = [("C:maj", [48, 52, 55, 60, 64]), ("G:maj/3", [47, 55, 59, 62, 67]), ("A:min", [45, 52, 57, 60, 64]),
                   ("F:maj", [41, 53, 57, 60, 65]), ("G:7", [43, 53, 59, 62, 67]), ("C:maj", [36, 48, 55, 60, 64])]
    t = np.arange(int(each * rate)) / rate
    mono = np.concatenate([
        sum(np.exp(-t * 1.5) * sum(0.5 ** h * np.sin(2 * np.pi * 440 * 2 ** ((m - 69) / 12) * (h + 1) * t) for h in range(4))
            for m in notes) / len(notes)
        for _, notes in progression
    ]).astype(np.float32)
    probs, _ = chords_backend.infer(nets, chords_backend.cqt(mono), demucs_backend.best_device(), lambda i, n: None, lambda: None)
    chords = chords_backend.decode(probs, mono.size / rate)
    for i, (expected, _) in enumerate(progression):
        mid = (i + 0.5) * each
        [got] = [c for c in chords if c["start"] <= mid < c["end"]]
        exp, gotp = harmony.parse(expected), harmony.parse(got["label"])
        assert exp is not None and gotp is not None
        major = ((gotp.root + 4) % 12 in gotp.pitch_classes, (exp.root + 4) % 12 in exp.pitch_classes)
        assert gotp.root == exp.root and major[0] == major[1], (expected, got)
    changes = [c["start"] for c in chords if c["start"] > 0.5]
    for i in range(1, len(progression)):
        assert min(abs(s - i * each) for s in changes) < 0.15  # boundary error < 150 ms
    key = harmony.global_key(chords, mono.size / rate)
    assert key is not None and key["key"] == "C:maj"
