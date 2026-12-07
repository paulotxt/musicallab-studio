""""Voz refinada" pipeline (ADR-017): vendored Mel-Band RoFormer, chunked inference, manifest
entries shared between models, host suffixes, and the hybrid separation job. Never touches the
network; the real-weights test only runs when MLAB_TEST_MODELS_DIR holds the downloaded files."""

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

from musicallab_engine.ai_models import catalog, downloader
from musicallab_engine.config import Settings
from musicallab_engine.db.models import InstalledModel
from musicallab_engine.separation import demucs_backend as backend
from musicallab_engine.separation import job as separation_job
from musicallab_engine.separation import roformer_backend
from musicallab_engine.separation.mel_band_roformer import MelBandRoformer, mel_filter_bank
from tests.test_import import _import_new, _wait
from tests.test_separation import PAYLOAD, SOURCES, _decode, _FakeResponse, _serve, _tone

VOCAL_PAYLOAD = os.urandom(2 * 1024 * 1024 + 7)


# -- manifest ------------------------------------------------------------------------------------
def test_manifest_vocals_refined_entry() -> None:
    spec = catalog.get_spec("vocals_refined")
    assert spec is not None and spec.pipeline == "vocals_refined" and spec.sources == SOURCES
    roformer, demucs = spec.files
    assert roformer.url == "https://huggingface.co/KimberleyJSN/melbandroformer/resolve/main/MelBandRoformer.ckpt"
    assert roformer.size == 913106900 and roformer.family is None
    assert roformer.sha256 == "87201f4d31afb5bc79993230fc49446918425574db48c01c405e44f365c7559e"
    htdemucs = catalog.get_spec("htdemucs")
    assert htdemucs is not None
    assert demucs.family == "demucs" and (demucs.name, demucs.sha256) == (htdemucs.files[0].name, htdemucs.files[0].sha256)
    models = Path("/m")
    assert catalog.file_path(models, spec, roformer) == models / "roformer" / "MelBandRoformer.ckpt"
    assert catalog.file_path(models, spec, demucs) == catalog.file_path(models, htdemucs, htdemucs.files[0])
    part = catalog.demucs_part(spec)
    assert part.files == (demucs,) and part.sources == SOURCES and part.weights is None
    assert part.combined_sha256 == htdemucs.combined_sha256  # shares Demucs' in-memory cache


def test_manifest_rejects_bad_pipelines() -> None:
    base = json.loads(catalog.MANIFEST_PATH.read_text("utf-8"))
    bad = json.loads(json.dumps(base))
    bad["models"][0]["pipeline"] = "shell"
    with pytest.raises(ValueError):
        catalog._parse(bad)
    bad = json.loads(json.dumps(base))
    refined = next(m for m in bad["models"] if m["id"] == "vocals_refined")
    refined["files"] = refined["files"][:1]
    with pytest.raises(ValueError):
        catalog._parse(bad)
    bad = json.loads(json.dumps(base))
    bad["models"][0]["files"][0]["family"] = "../x"
    with pytest.raises(ValueError):
        catalog._parse(bad)


def test_host_suffixes() -> None:
    allowed = catalog.manifest().allowed_hosts
    for ok in ("huggingface.co", "us.aws.cdn.hf.co", "cas-bridge.xethub.hf.co", "dl.fbaipublicfiles.com"):
        assert catalog.host_allowed(ok, allowed)
    for bad in ("hf.co.evil.com", "evilhf.co", "evil.huggingface.co.example", "example.com", None, ""):
        assert not catalog.host_allowed(bad, allowed)
    downloader._check_url("https://us.aws.cdn.hf.co/xet-bridge-us/abc", allowed)
    with pytest.raises(downloader.ModelDownloadError):
        downloader._check_url("http://huggingface.co/x", allowed)


# -- model -------------------------------------------------------------------------------------
def test_mel_filter_bank_bands() -> None:
    mel = mel_filter_bank(44100, 2048, 60)
    assert mel.shape == (60, 1025) and mel.dtype == np.float32
    mask = mel > 0
    for row in mask:  # each band is one contiguous run of bins
        idx = np.flatnonzero(row)
        assert idx.size and (np.diff(idx) == 1).all()
    starts = [int(np.flatnonzero(r)[0]) for r in mask]
    assert starts == sorted(starts)
    mask[0, 0] = mask[-1, -1] = True  # what the model forces
    assert mask.any(axis=0).all()
    # Slaney filters: the area of every triangle is the same (norm="slaney"), up to sampling
    hz = np.fft.rfftfreq(2048, 1 / 44100)
    areas = (mel * np.diff(hz)[0]).sum(axis=1)
    assert np.allclose(areas[5:-5], 1.0, atol=0.15)


TINY = {
    "dim": 16, "depth": 1, "stereo": True, "num_stems": 1, "time_transformer_depth": 1,
    "freq_transformer_depth": 1, "num_bands": 8, "dim_head": 8, "heads": 2, "sample_rate": 44100,
    "stft_n_fft": 256, "stft_hop_length": 64, "stft_win_length": 256, "stft_normalized": False,
    "mask_estimator_depth": 2,
}


def test_tiny_model_round_trips_state_and_shapes() -> None:
    torch.manual_seed(0)
    model = roformer_backend.build(TINY).eval()
    state = model.state_dict()
    assert any(k.endswith("rotary_embed.freqs") for k in state)
    clone = roformer_backend.build(TINY)
    clone.load_state_dict(state, strict=True)
    with torch.no_grad():
        out = model(torch.randn(1, 2, 64 * 40))
    assert out.shape == (1, 2, 64 * 40) and torch.isfinite(out).all()
    with pytest.raises(RuntimeError):  # wrong band layout does not load
        roformer_backend.build({**TINY, "num_bands": 9}).load_state_dict(state, strict=True)


def test_full_size_architecture_parameter_count() -> None:
    """The KJ config builds the published 228M-parameter network (913 MB in float32)."""
    model = MelBandRoformer(**{k: v for k, v in roformer_backend.KJ_VOCALS_CONFIG.items() if k != "dim"},
                            dim=roformer_backend.KJ_VOCALS_CONFIG["dim"])
    count = sum(p.numel() for p in model.state_dict().values())
    assert abs(count * 4 - 913106900) < 2_000_000  # file = float32 tensors + pickle overhead


class _Identity(torch.nn.Module):
    def __init__(self) -> None:
        super().__init__()
        self.calls = 0

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        self.calls += 1
        return x.clone()


@pytest.mark.parametrize("length", [37, 700, 1000, 2600, 10_007])
def test_chunked_overlap_add_reconstructs_the_input(length: int) -> None:
    rng = np.random.default_rng(length)
    mix = rng.standard_normal((2, length)).astype(np.float32)
    seen: list[tuple[int, int]] = []
    model = _Identity()
    out = roformer_backend.separate(model, mix, "cpu", lambda d, t: seen.append((d, t)), lambda: None,
                                    chunk_size=1000, num_overlap=2)
    assert out.shape == mix.shape and out.dtype == np.float32
    assert np.abs(out - mix).max() < 1e-5
    assert seen and [d for d, _ in seen] == list(range(1, len(seen) + 1))
    assert all(t == len(seen) for _, t in seen) and model.calls == len(seen)


def test_chunked_inference_cancels_between_chunks() -> None:
    class Stop(Exception):
        pass

    calls = {"n": 0}

    def check() -> None:
        calls["n"] += 1
        if calls["n"] == 3:
            raise Stop

    model = _Identity()
    with pytest.raises(Stop):
        roformer_backend.separate(model, np.zeros((2, 10_000), np.float32), "cpu", lambda d, t: None, check,
                                  chunk_size=1000)
    assert model.calls == 2


def test_refine_stems_sum_back_to_the_mix() -> None:
    rng = np.random.default_rng(1)
    mix = rng.standard_normal((2, 500)).astype(np.float32)
    vocals = 0.3 * mix
    stems = separation_job.refine_stems(mix, vocals, lambda inst: np.stack([0.5 * inst, 0.25 * inst, 0 * inst, 0.2 * inst]))
    assert stems.shape == (4, 2, 500)
    np.testing.assert_allclose(stems[3], vocals)
    np.testing.assert_allclose(stems.sum(0), mix, atol=1e-5)
    np.testing.assert_allclose(stems[2], 0.7 * mix - 0.5 * 0.7 * mix - 0.25 * 0.7 * mix, atol=1e-5)


# -- download, removal and the separation job with fakes ----------------------------------------
def _refined_manifest() -> catalog.Manifest:
    tiny = catalog.ModelSpec(
        id="tiny", family="demucs", name="Tiny", description="t", version="1", license="MIT",
        recommended=True, sources=SOURCES,
        files=(catalog.ModelFile("tiny-1.th", "https://models.example/tiny-1.th", len(PAYLOAD),
                                 hashlib.sha256(PAYLOAD).hexdigest()),),
        weights=None,
    )
    refined = catalog.ModelSpec(
        id="refined", family="roformer", name="Refined", description="t", version="1", license="MIT",
        recommended=False, sources=SOURCES,
        files=(
            catalog.ModelFile("voc.ckpt", "https://cdn.models.example/voc.ckpt", len(VOCAL_PAYLOAD),
                              hashlib.sha256(VOCAL_PAYLOAD).hexdigest()),
            catalog.ModelFile("tiny-1.th", "https://models.example/tiny-1.th", len(PAYLOAD),
                              hashlib.sha256(PAYLOAD).hexdigest(), family="demucs"),
        ),
        weights=None, pipeline="vocals_refined",
    )
    return catalog.Manifest(allowed_hosts=frozenset({"models.example", ".models.example"}),
                            models={"tiny": tiny, "refined": refined})


@pytest.fixture()
def refined_catalog(monkeypatch: pytest.MonkeyPatch) -> catalog.Manifest:
    manifest = _refined_manifest()
    monkeypatch.setattr(catalog, "manifest", lambda: manifest)
    return manifest


def _payload_for(url: str) -> bytes:
    return VOCAL_PAYLOAD if url.endswith("voc.ckpt") else PAYLOAD


def test_refined_download_reuses_the_installed_demucs_file_and_removal_keeps_it(
    refined_catalog: catalog.Manifest, monkeypatch: pytest.MonkeyPatch, app: FastAPI,
    client: TestClient, settings: Settings,
) -> None:
    requested = _serve(monkeypatch, lambda url: _FakeResponse(_payload_for(url), url))
    assert _wait(app, client, client.post("/api/v1/models/tiny/download").json()["id"])["status"] == "completed"
    job = _wait(app, client, client.post("/api/v1/models/refined/download").json()["id"])
    assert job["status"] == "completed", job
    assert requested == ["https://models.example/tiny-1.th", "https://cdn.models.example/voc.ckpt"]
    shared = settings.models_dir / "demucs" / "tiny-1.th"
    vocal = settings.models_dir / "roformer" / "voc.ckpt"
    assert shared.is_file() and vocal.is_file()
    assert {m["id"]: m["installed"] for m in client.get("/api/v1/models").json()} == {"tiny": True, "refined": True}

    assert client.delete("/api/v1/models/refined").status_code == 204
    assert shared.is_file() and not vocal.exists()  # still used by "tiny"
    assert client.get("/api/v1/models").json()[0]["installed"] is True
    assert client.delete("/api/v1/models/tiny").status_code == 204
    assert not shared.exists()


def _install(app: FastAPI, settings: Settings, spec: catalog.ModelSpec) -> None:
    for f in spec.files:
        path = catalog.file_path(settings.models_dir, spec, f)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(_payload_for(f.url))
    with app.state.session_factory.begin() as session:
        session.add(InstalledModel(
            name=spec.id, version=spec.version, relative_path=spec.relative_dir(),
            sha256=spec.combined_sha256, size_bytes=spec.size_bytes, license=spec.license,
        ))


def test_refined_separation_job(
    refined_catalog: catalog.Manifest, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
    app: FastAPI, client: TestClient, settings: Settings,
) -> None:
    calls: list[str] = []
    monkeypatch.setattr(backend, "best_device", lambda: "cuda")
    monkeypatch.setattr(roformer_backend, "load", lambda models_dir, spec, f: calls.append(f"load:{f.name}") or "R")
    monkeypatch.setattr(backend, "load", lambda models_dir, spec: calls.append(f"load:{spec.files[0].name}") or "D")

    def vocals(model: Any, mix: np.ndarray, device: str, on_segment: Any, check: Any) -> np.ndarray:
        assert model == "R"
        calls.append("vocals")
        for i in (1, 2):
            check()
            on_segment(i, 2)
        return (0.5 * mix).astype(np.float32)

    def rest(model: Any, inst: np.ndarray, device: str, on_segment: Any, check: Any) -> np.ndarray:
        assert model == "D"
        calls.append("demucs")
        on_segment(1, 1)
        return (np.array([0.1, 0.2, 0.3, 0.4], np.float32)[:, None, None] * inst[None]).astype(np.float32)

    monkeypatch.setattr(roformer_backend, "separate", vocals)
    monkeypatch.setattr(backend, "separate", rest)
    _install(app, settings, refined_catalog.models["refined"])

    project, _ = _import_new(app, client, _tone(tmp_path / "song.flac"))
    r = client.post(f"/api/v1/projects/{project['id']}/separations", json={"model_id": "refined"})
    assert r.status_code == 202, r.text
    job = _wait(app, client, r.json()["job"]["id"])
    assert job["status"] == "completed", job
    assert calls == ["load:voc.ckpt", "load:tiny-1.th", "vocals", "demucs"]

    [sep] = client.get(f"/api/v1/projects/{project['id']}/separations").json()
    assert sep["model_id"] == "refined" and sep["params"]["pipeline"] == "vocals_refined"
    assert sep["params"]["roformer"] == roformer_backend.params()
    assert [s["stem_name"] for s in sep["stems"]] == list(SOURCES)
    original = client.get(f"/api/v1/projects/{project['id']}/tracks").json()[0]
    mix = _decode(settings, original["relative_path"], 44100)
    audio = {s["stem_name"]: _decode(settings, s["relative_path"], 44100) for s in sep["stems"]}
    expected = {"drums": 0.05, "bass": 0.1, "other": 0.35, "vocals": 0.5}
    for name, factor in expected.items():
        assert audio[name].shape == mix.shape
        assert np.abs(audio[name] - factor * mix).max() < 1e-4, name
    assert np.abs(sum(audio.values()) - mix).max() < 1e-4

    # A different pipeline gives a different cache key for the same file
    tiny_key = separation_job.compute_cache_key(_track(original), refined_catalog.models["tiny"])
    refined_key = separation_job.compute_cache_key(_track(original), refined_catalog.models["refined"])
    assert tiny_key != refined_key


def _track(out: dict[str, Any]) -> Any:
    from musicallab_engine.db.models import Track

    return Track(sha256=out["sha256"], sample_rate=out["sample_rate"])


def test_refined_oom_falls_back_to_cpu_for_both_models(
    refined_catalog: catalog.Manifest, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
    app: FastAPI, client: TestClient, settings: Settings,
) -> None:
    devices: list[tuple[str, str]] = []
    monkeypatch.setattr(backend, "best_device", lambda: "cuda")
    monkeypatch.setattr(roformer_backend, "load", lambda *a: "R")
    monkeypatch.setattr(backend, "load", lambda *a: "D")

    def vocals(model: Any, mix: np.ndarray, device: str, on_segment: Any, check: Any) -> np.ndarray:
        devices.append(("vocals", device))
        return (0.5 * mix).astype(np.float32)

    def rest(model: Any, inst: np.ndarray, device: str, on_segment: Any, check: Any) -> np.ndarray:
        devices.append(("demucs", device))
        if device == "cuda":
            raise backend.GpuOutOfMemory("CUDA out of memory")
        return np.stack([0.25 * inst] * 4).astype(np.float32)

    monkeypatch.setattr(roformer_backend, "separate", vocals)
    monkeypatch.setattr(backend, "separate", rest)
    _install(app, settings, refined_catalog.models["refined"])
    project, _ = _import_new(app, client, _tone(tmp_path / "oom.flac"))
    job_id = client.post(f"/api/v1/projects/{project['id']}/separations", json={"model_id": "refined"}).json()["job"]["id"]
    assert _wait(app, client, job_id)["status"] == "completed"
    assert devices == [("vocals", "cuda"), ("demucs", "cuda"), ("vocals", "cpu"), ("demucs", "cpu")]
    assert client.get(f"/api/v1/projects/{project['id']}/separations").json()[0]["device"] == "cpu"


# -- real weights (optional) ---------------------------------------------------------------------
REAL_DIR = os.environ.get("MLAB_TEST_MODELS_DIR")


@pytest.mark.skipif(
    not REAL_DIR or not (Path(REAL_DIR) / "MelBandRoformer.ckpt").is_file(),
    reason="MLAB_TEST_MODELS_DIR without MelBandRoformer.ckpt",
)
def test_real_roformer_loads_strict_and_separates(tmp_path: Path) -> None:
    spec = catalog.get_spec("vocals_refined")
    assert spec is not None
    (tmp_path / "roformer").mkdir()
    shutil.copyfile(Path(str(REAL_DIR)) / "MelBandRoformer.ckpt", tmp_path / "roformer" / "MelBandRoformer.ckpt")
    model = roformer_backend.load(tmp_path, spec, spec.files[0])
    t = np.arange(44100 * 10) / 44100
    mix = np.stack([0.3 * np.sin(2 * np.pi * 220 * t), 0.3 * np.sin(2 * np.pi * 330 * t)]).astype(np.float32)
    out = roformer_backend.separate(model, mix, backend.best_device(), lambda d, n: None, lambda: None)
    assert out.shape == mix.shape and np.isfinite(out).all()
