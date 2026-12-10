"""Phase 03 engine: model manifest, downloads, safe loading, segment progress/cancellation,
separation job, cache and GPU queue. Never touches the network; the real-weights test only runs
when MLAB_TEST_MODELS_DIR points at already downloaded Demucs files."""

from __future__ import annotations

import hashlib
import io
import os
import pickle
import shutil
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import torch
from fastapi import FastAPI
from fastapi.testclient import TestClient

from musicallab_engine.ai_models import catalog, downloader
from musicallab_engine.audio import ffmpeg
from musicallab_engine.config import Settings
from musicallab_engine.db.models import InstalledModel
from musicallab_engine.jobs import JobContext, JobManager
from musicallab_engine.separation import demucs_backend as backend
from musicallab_engine.separation import job as separation_job
from tests.test_import import _ffmpeg, _import_new, _wait

SOURCES = ("drums", "bass", "other", "vocals")


# -- manifest ------------------------------------------------------------------------------
def test_manifest_pins_every_file() -> None:
    m = catalog.manifest()
    assert set(m.models) == {"htdemucs", "htdemucs_ft", "htdemucs_6s", "vocals_refined", "beat_this_final0", "lv_chordia", "torch_cuda"}
    for spec in m.models.values():
        assert spec.files
        for f in spec.files:
            if f.name in {"MelBandRoformer.ckpt", "final0.ckpt"} or spec.id in {"lv_chordia", "torch_cuda"}:  # see test_roformer.py, test_beats.py, test_chords.py, test_runtime_pack.py
                continue
            assert f.url.startswith("https://dl.fbaipublicfiles.com/")
            assert f.url.endswith("/" + f.name)
            # Demucs names files <signature>-<first 8 hex of the SHA-256>.th
            assert f.sha256.startswith(f.name.split("-")[1][:8])
            assert f.size > 10_000_000
    assert len(m.models["htdemucs_ft"].files) == 4
    assert m.models["htdemucs_6s"].sources == ("drums", "bass", "other", "vocals", "guitar", "piano")


# -- fake catalog used by the download/separation tests ------------------------------------
PAYLOAD = os.urandom(3 * 1024 * 1024 + 123)


def _fake_manifest(payload: bytes = PAYLOAD, url: str = "https://models.example/tiny-1.th") -> catalog.Manifest:
    spec = catalog.ModelSpec(
        id="tiny", family="demucs", name="Tiny", description="test", version="1", license="MIT",
        recommended=True, sources=SOURCES,
        files=(catalog.ModelFile("tiny-1.th", url, len(payload), hashlib.sha256(payload).hexdigest()),),
        weights=None,
    )
    return catalog.Manifest(allowed_hosts=frozenset({"models.example"}), models={"tiny": spec})


class _FakeResponse:
    def __init__(self, data: bytes, url: str, length: int | None = None, delay: float = 0.0) -> None:
        self._buf = io.BytesIO(data)
        self._url = url
        self._delay = delay
        self.headers = {"Content-Length": str(len(data) if length is None else length)}

    def read(self, n: int) -> bytes:
        if self._delay:
            time.sleep(self._delay)
        return self._buf.read(n)

    def geturl(self) -> str:
        return self._url

    def close(self) -> None:
        pass


@pytest.fixture()
def fake_catalog(monkeypatch: pytest.MonkeyPatch) -> catalog.Manifest:
    manifest = _fake_manifest()
    monkeypatch.setattr(catalog, "manifest", lambda: manifest)
    return manifest


def _serve(monkeypatch: pytest.MonkeyPatch, make: Callable[[str], _FakeResponse]) -> list[str]:
    requested: list[str] = []

    def factory(allowed: frozenset[str]) -> Callable[[str], _FakeResponse]:
        def fetch(url: str) -> _FakeResponse:
            downloader._check_url(url, allowed)
            requested.append(url)
            return make(url)

        return fetch

    monkeypatch.setattr(downloader, "default_fetch", factory)
    return requested


def _download(app: FastAPI, client: TestClient, model_id: str = "tiny") -> dict[str, Any]:
    response = client.post(f"/api/v1/models/{model_id}/download")
    assert response.status_code == 202, response.text
    return _wait(app, client, response.json()["id"])


def test_download_installs_verified_model(
    fake_catalog: catalog.Manifest, monkeypatch: pytest.MonkeyPatch, app: FastAPI,
    client: TestClient, settings: Settings,
) -> None:
    requested = _serve(monkeypatch, lambda url: _FakeResponse(PAYLOAD, url))
    models = client.get("/api/v1/models").json()
    assert [m["installed"] for m in models] == [False]

    job = _download(app, client)
    assert job["status"] == "completed", job
    assert requested == ["https://models.example/tiny-1.th"]
    path = settings.models_dir / "demucs" / "tiny-1.th"
    assert path.read_bytes() == PAYLOAD
    assert not list(settings.models_dir.rglob("*.part"))
    model = client.get("/api/v1/models").json()[0]
    assert model["installed"] is True and model["installed_at"] and model["download_job"] is None
    assert client.post("/api/v1/models/tiny/download").status_code == 409
    assert client.get("/api/v1/system/storage").json()["models_bytes"] == len(PAYLOAD)

    assert client.delete("/api/v1/models/tiny").status_code == 204
    assert not path.exists()
    assert client.get("/api/v1/models").json()[0]["installed"] is False


@pytest.mark.parametrize(
    "make, message",
    [
        (lambda url: _FakeResponse(PAYLOAD[:-1] + b"\x00", url), "SHA-256"),
        (lambda url: _FakeResponse(PAYLOAD + b"extra", url, length=len(PAYLOAD)), "maior"),
        (lambda url: _FakeResponse(PAYLOAD, url, length=10), "Tamanho inesperado"),
        (lambda url: _FakeResponse(PAYLOAD[:1000], url, length=len(PAYLOAD)), "incompleto"),
        (lambda url: _FakeResponse(PAYLOAD, "https://evil.example/x.th"), "não permitido"),
        (lambda url: _FakeResponse(PAYLOAD, "http://models.example/tiny-1.th"), "não permitido"),
    ],
)
def test_download_rejects_bad_data(
    make: Callable[[str], _FakeResponse], message: str, fake_catalog: catalog.Manifest,
    monkeypatch: pytest.MonkeyPatch, app: FastAPI, client: TestClient, settings: Settings,
) -> None:
    _serve(monkeypatch, make)
    job = _download(app, client)
    assert job["status"] == "failed" and message in job["error_message"], job
    assert not list((settings.models_dir / "demucs").iterdir())
    assert client.get("/api/v1/models").json()[0]["installed"] is False


def test_redirect_to_other_host_is_refused() -> None:
    handler = downloader._AllowlistRedirects(frozenset({"models.example"}))
    with pytest.raises(downloader.ModelDownloadError):
        handler.redirect_request(None, None, 302, "Found", {}, "https://evil.example/x")
    with pytest.raises(downloader.ModelDownloadError):
        downloader._check_url("http://models.example/x", frozenset({"models.example"}))


def test_download_cancel_leaves_nothing(
    fake_catalog: catalog.Manifest, monkeypatch: pytest.MonkeyPatch, app: FastAPI,
    client: TestClient, settings: Settings,
) -> None:
    _serve(monkeypatch, lambda url: _FakeResponse(PAYLOAD, url, delay=0.1))
    job_id = client.post("/api/v1/models/tiny/download").json()["id"]
    deadline = time.monotonic() + 10
    while client.get(f"/api/v1/jobs/{job_id}").json()["status"] != "processing":
        assert time.monotonic() < deadline
        time.sleep(0.02)
    assert client.post(f"/api/v1/jobs/{job_id}/cancel").status_code == 200
    assert _wait(app, client, job_id)["status"] == "cancelled"
    assert not list((settings.models_dir / "demucs").iterdir())


def test_download_needs_free_space(
    fake_catalog: catalog.Manifest, monkeypatch: pytest.MonkeyPatch, app: FastAPI, client: TestClient,
) -> None:
    _serve(monkeypatch, lambda url: _FakeResponse(PAYLOAD, url))
    monkeypatch.setattr(downloader.shutil, "disk_usage", lambda _p: type("U", (), {"free": 1000})())
    job = _download(app, client)
    assert job["status"] == "failed" and "Espaço insuficiente" in job["error_message"]


def test_verify_files_detects_tampering(fake_catalog: catalog.Manifest, tmp_path: Path) -> None:
    spec = fake_catalog.models["tiny"]
    path = catalog.file_path(tmp_path, spec, spec.files[0])
    path.parent.mkdir(parents=True)
    path.write_bytes(PAYLOAD)
    assert catalog.verify_files(tmp_path, spec) == [path]
    tampered = bytearray(PAYLOAD)
    tampered[10] ^= 1
    path.write_bytes(bytes(tampered))
    os.utime(path, ns=(time.time_ns(), time.time_ns() + 1_000_000))
    with pytest.raises(catalog.ModelIntegrityError):
        catalog.verify_files(tmp_path, spec)


# -- safe loading and segment-wise inference with a tiny random HTDemucs --------------------
def _tiny_model() -> Any:
    from demucs.htdemucs import HTDemucs

    torch.manual_seed(0)
    return HTDemucs(
        sources=list(SOURCES), channels=4, depth=2, t_layers=1, t_heads=1, t_hidden_scale=1.0,
        segment=1, nfft=1024, bottom_channels=0, dconv_mode=0, t_cross_first=False,
    ).eval()


def _package(model: Any) -> dict[str, Any]:
    from demucs.htdemucs import HTDemucs

    args, kwargs = model._init_args_kwargs
    return {
        "klass": HTDemucs, "args": args, "kwargs": kwargs,
        "state": {k: v.clone() for k, v in model.state_dict().items()},
        "training_args": {"seed": 1},
        "metrics": {"nsdr": np.float64(7.5), "dtype": np.dtype("float32")},
    }


def test_safe_loader_restores_model(tmp_path: Path) -> None:
    model = _tiny_model()
    path = tmp_path / "tiny.th"
    torch.save(_package(model), path)
    loaded = backend._load_file(path)
    for (k, a), (_, b) in zip(model.state_dict().items(), loaded.state_dict().items(), strict=True):
        assert torch.equal(a, b), k


class _Evil:
    def __reduce__(self) -> tuple[Any, ...]:
        return (os.system, ("echo pwned",))


def test_safe_loader_refuses_arbitrary_code(tmp_path: Path) -> None:
    path = tmp_path / "evil.th"
    torch.save({"klass": _Evil(), "args": [], "kwargs": {}, "state": {}}, path, pickle_module=pickle)
    with pytest.raises(pickle.UnpicklingError):
        backend._load_file(path)


def test_segmented_separation_matches_demucs_and_reports_progress(monkeypatch: pytest.MonkeyPatch) -> None:
    from demucs.apply import apply_model

    monkeypatch.setattr(backend, "SHIFTS", 0)  # deterministic
    model = _tiny_model()
    rng = np.random.default_rng(1)
    mix = (0.3 * rng.standard_normal((2, 44100 * 4))).astype(np.float32)
    seen: list[tuple[int, int]] = []
    out = backend.separate(model, mix, "cpu", lambda d, t: seen.append((d, t)), lambda: None)

    wav = torch.from_numpy(mix)
    ref = wav.mean(0)
    with torch.no_grad():
        expected = apply_model(model, ((wav - ref.mean()) / ref.std())[None], shifts=0, split=True, overlap=0.25)[0]
    expected = (expected * ref.std() + ref.mean()).numpy()
    assert out.shape == (4, 2, mix.shape[1])
    np.testing.assert_allclose(out, expected, atol=1e-5)
    totals = {t for _d, t in seen}
    assert len(totals) == 1
    total = totals.pop()
    assert [d for d, _t in seen] == list(range(1, total + 1))
    assert total == len(range(0, mix.shape[1], int(0.75 * 44100)))


def test_separation_cancels_between_segments(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(backend, "SHIFTS", 0)
    calls = {"n": 0}

    class Stop(Exception):
        pass

    def check() -> None:
        calls["n"] += 1
        if calls["n"] == 3:
            raise Stop()

    mix = np.zeros((2, 44100 * 4), dtype=np.float32)
    with pytest.raises(Stop):
        backend.separate(_tiny_model(), mix, "cpu", lambda d, t: None, check)
    assert calls["n"] == 3


def test_bag_of_models_counts_every_pass(monkeypatch: pytest.MonkeyPatch) -> None:
    from demucs.apply import BagOfModels

    monkeypatch.setattr(backend, "SHIFTS", 0)
    bag = BagOfModels([_tiny_model(), _tiny_model()], [[1.0, 0, 0, 0], [0, 1.0, 1.0, 1.0]])
    seen: list[tuple[int, int]] = []
    backend.separate(bag, np.zeros((2, 44100 * 2), dtype=np.float32), "cpu",
                     lambda d, t: seen.append((d, t)), lambda: None)
    assert backend.passes(bag) == 2
    assert seen[-1][0] == seen[-1][1] == 2 * len(range(0, 44100 * 2, int(0.75 * 44100)))


# -- separation job end to end with a fake model --------------------------------------------
SPLIT = np.array([0.1, 0.2, 0.3, 0.4], dtype=np.float32)


def _install_fake_model(app: FastAPI, settings: Settings, spec: catalog.ModelSpec) -> None:
    path = catalog.file_path(settings.models_dir, spec, spec.files[0])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(PAYLOAD)
    with app.state.session_factory.begin() as session:
        session.add(InstalledModel(
            name=spec.id, version=spec.version, relative_path=spec.relative_dir(),
            sha256=spec.combined_sha256, size_bytes=spec.size_bytes, license=spec.license,
        ))


@pytest.fixture()
def fake_model(
    fake_catalog: catalog.Manifest, monkeypatch: pytest.MonkeyPatch, app: FastAPI, settings: Settings
) -> dict[str, Any]:
    state: dict[str, Any] = {"calls": 0, "gain": 1.0, "oom": False, "devices": [], "block": None}
    monkeypatch.setattr(backend, "load", lambda models_dir, spec: object())
    monkeypatch.setattr(backend, "best_device", lambda: "cuda")

    def separate(model: Any, mix: np.ndarray, device: str, on_segment: Any, check: Any) -> np.ndarray:
        state["calls"] += 1
        state["devices"].append(device)
        if state["oom"] and device == "cuda":
            raise backend.GpuOutOfMemory("CUDA out of memory")
        for i in range(1, 5):
            if state["block"] is not None:
                state["block"].wait(5)
            check()
            on_segment(i, 4)
        return (SPLIT[:, None, None] * mix[None] * state["gain"]).astype(np.float32)

    monkeypatch.setattr(backend, "separate", separate)
    _install_fake_model(app, settings, fake_catalog.models["tiny"])
    return state


def _tone(path: Path, seconds: float = 3.0, rate: int = 44100) -> Path:
    _ffmpeg(
        "-f", "lavfi", "-i", f"aevalsrc=0.4*sin(2*PI*220*t)|0.3*sin(2*PI*330*t):s={rate}:d={seconds}",
        "-c:a", "flac", str(path),
    )
    return path


def _separate(app: FastAPI, client: TestClient, project_id: str) -> dict[str, Any]:
    response = client.post(f"/api/v1/projects/{project_id}/separations", json={"model_id": "tiny"})
    assert response.status_code == 202, response.text
    return _wait(app, client, response.json()["job"]["id"])


def _decode(settings: Settings, rel: str, rate: int) -> np.ndarray:
    path = settings.data_dir / rel
    return ffmpeg.decode_pcm(path, rate, 2, ffmpeg.probe(path).duration_s)


def test_separation_produces_aligned_stems_and_uses_cache(
    fake_model: dict[str, Any], tmp_path: Path, app: FastAPI, client: TestClient, settings: Settings
) -> None:
    source = _tone(tmp_path / "song.flac")
    project, _ = _import_new(app, client, source)
    job = _separate(app, client, project["id"])
    assert job["status"] == "completed", job
    assert job["result_path"].startswith(f"projects/{project['id']}/stems/")

    [sep] = client.get(f"/api/v1/projects/{project['id']}/separations").json()
    assert sep["model_id"] == "tiny" and sep["device"] == "cuda" and sep["output_gain"] == 1.0
    assert [s["stem_name"] for s in sep["stems"]] == list(SOURCES)
    original = client.get(f"/api/v1/projects/{project['id']}/tracks").json()[0]
    mix = _decode(settings, original["relative_path"], 44100)
    total = np.zeros_like(mix)
    for stem in sep["stems"]:
        assert stem["kind"] == "stem" and stem["sample_rate"] == 44100 and stem["codec"] == "flac"
        assert (settings.data_dir / stem["peaks_relative_path"]).is_file()
        audio = _decode(settings, stem["relative_path"], 44100)
        assert audio.shape == mix.shape  # same number of samples as the original
        total += audio
    assert np.abs(total - mix).max() < 1e-4  # stems sum back to the original
    tracks = client.get(f"/api/v1/projects/{project['id']}/tracks").json()
    assert len(tracks) == 5

    again = client.post(f"/api/v1/projects/{project['id']}/separations", json={"model_id": "tiny"})
    assert again.status_code == 200 and again.json()["job"] is None
    assert again.json()["separation"]["id"] == sep["id"]
    assert fake_model["calls"] == 1

    other, _ = _import_new(app, client, source)  # same file, another project: stems copied
    job2 = _separate(app, client, other["id"])
    assert job2["status"] == "completed" and fake_model["calls"] == 1
    [sep2] = client.get(f"/api/v1/projects/{other['id']}/separations").json()
    assert sep2["device"] == "cache" and len(sep2["stems"]) == 4
    assert {s["sha256"] for s in sep2["stems"]} == {s["sha256"] for s in sep["stems"]}

    stems_dir = settings.data_dir / job["result_path"]
    assert client.delete(f"/api/v1/separations/{sep['id']}").status_code == 204
    assert not stems_dir.exists()
    assert len(client.get(f"/api/v1/projects/{project['id']}/tracks").json()) == 1
    assert not list((settings.projects_dir / project["id"] / "peaks").glob("*.json"))[1:]
    assert all((settings.data_dir / s["relative_path"]).is_file() for s in sep2["stems"])


def test_loud_stems_are_scaled_and_gain_recorded(
    fake_model: dict[str, Any], tmp_path: Path, app: FastAPI, client: TestClient, settings: Settings
) -> None:
    fake_model["gain"] = 8.0  # stems up to 0.4*0.4*8 = 1.28: would clip
    project, _ = _import_new(app, client, _tone(tmp_path / "loud.flac"))
    assert _separate(app, client, project["id"])["status"] == "completed"
    [sep] = client.get(f"/api/v1/projects/{project['id']}/separations").json()
    gain = sep["output_gain"]
    assert 0.7 < gain < 0.8
    vocals = _decode(settings, sep["stems"][3]["relative_path"], 44100)
    mix = _decode(settings, client.get(f"/api/v1/projects/{project['id']}/tracks").json()[0]["relative_path"], 44100)
    assert np.abs(vocals).max() <= 1.0
    assert np.abs(vocals / gain - 0.4 * 8.0 * mix).max() < 1e-3


def test_48k_original_gives_48k_stems_of_equal_length(
    fake_model: dict[str, Any], tmp_path: Path, app: FastAPI, client: TestClient, settings: Settings
) -> None:
    project, _ = _import_new(app, client, _tone(tmp_path / "hd.flac", seconds=2.5, rate=48000))
    assert _separate(app, client, project["id"])["status"] == "completed"
    [sep] = client.get(f"/api/v1/projects/{project['id']}/separations").json()
    original = client.get(f"/api/v1/projects/{project['id']}/tracks").json()[0]
    n = _decode(settings, original["relative_path"], 48000).shape[1]
    for stem in sep["stems"]:
        assert stem["sample_rate"] == 48000
        assert abs(_decode(settings, stem["relative_path"], 48000).shape[1] - n) <= 1


def test_gpu_out_of_memory_falls_back_to_cpu(
    fake_model: dict[str, Any], tmp_path: Path, app: FastAPI, client: TestClient
) -> None:
    fake_model["oom"] = True
    project, _ = _import_new(app, client, _tone(tmp_path / "oom.flac"))
    assert _separate(app, client, project["id"])["status"] == "completed"
    assert fake_model["devices"] == ["cuda", "cpu"]
    assert client.get(f"/api/v1/projects/{project['id']}/separations").json()[0]["device"] == "cpu"


def test_cancel_separation_leaves_nothing(
    fake_model: dict[str, Any], tmp_path: Path, app: FastAPI, client: TestClient, settings: Settings
) -> None:
    gate = threading.Event()
    fake_model["block"] = gate
    project, _ = _import_new(app, client, _tone(tmp_path / "c.flac"))
    job_id = client.post(
        f"/api/v1/projects/{project['id']}/separations", json={"model_id": "tiny"}
    ).json()["job"]["id"]
    deadline = time.monotonic() + 10
    while fake_model["calls"] == 0:
        assert time.monotonic() < deadline
        time.sleep(0.02)
    assert client.post(
        f"/api/v1/projects/{project['id']}/separations", json={"model_id": "tiny"}
    ).status_code == 409
    client.post(f"/api/v1/jobs/{job_id}/cancel")
    gate.set()
    assert _wait(app, client, job_id)["status"] == "cancelled"
    project_dir = settings.projects_dir / project["id"]
    assert not (project_dir / "stems").exists() and not (project_dir / ".staging").exists()
    assert client.get(f"/api/v1/projects/{project['id']}/separations").json() == []


def test_separation_preconditions(
    fake_catalog: catalog.Manifest, tmp_path: Path, app: FastAPI, client: TestClient, settings: Settings
) -> None:
    empty = client.post("/api/v1/projects", json={"name": "vazio"}).json()
    body = {"model_id": "tiny"}
    assert client.post(f"/api/v1/projects/{empty['id']}/separations", json=body).status_code == 409
    project, _ = _import_new(app, client, _tone(tmp_path / "p.flac"))
    r = client.post(f"/api/v1/projects/{project['id']}/separations", json=body)
    assert r.status_code == 409 and "não está instalado" in r.json()["error"]["message"]
    assert client.post(
        f"/api/v1/projects/{project['id']}/separations", json={"model_id": "nope"}
    ).status_code == 404
    assert client.post(
        f"/api/v1/projects/{project['id']}/separations", json={"model_id": "../x"}
    ).status_code == 422
    assert client.post("/api/v1/projects/missing/separations", json=body).status_code == 404
    assert client.delete("/api/v1/separations/missing").status_code == 404


def test_cache_key_changes_with_inputs(fake_catalog: catalog.Manifest) -> None:
    from musicallab_engine.db.models import Track

    spec = fake_catalog.models["tiny"]
    a = Track(sha256="a" * 64, sample_rate=44100)
    b = Track(sha256="b" * 64, sample_rate=44100)
    c = Track(sha256="a" * 64, sample_rate=48000)
    keys = {separation_job.compute_cache_key(t, spec) for t in (a, b, c)}
    assert len(keys) == 3
    assert separation_job.compute_cache_key(a, spec) == separation_job.compute_cache_key(
        Track(sha256="a" * 64, sample_rate=44100), spec
    )


# -- GPU queue -----------------------------------------------------------------------------
def test_gpu_queue_runs_one_job_at_a_time(app: FastAPI) -> None:
    manager = JobManager(app.state.session_factory)
    running = {"now": 0, "max": 0}
    lock = threading.Lock()

    def handler(ctx: JobContext) -> None:
        with lock:
            running["now"] += 1
            running["max"] = max(running["max"], running["now"])
        time.sleep(0.15)
        with lock:
            running["now"] -= 1

    manager.register("gpu_test", handler, queue="gpu")
    ids = [manager.submit("gpu_test", {}) for _ in range(3)]
    for job_id in ids:
        manager.wait(job_id, timeout=10)
    manager.shutdown(wait=True)
    assert running["max"] == 1


# -- real weights (optional) -----------------------------------------------------------------
REAL_DIR = os.environ.get("MLAB_TEST_MODELS_DIR")


def _has_htdemucs(directory: str | None) -> bool:
    spec = catalog.get_spec("htdemucs")
    return bool(directory) and spec is not None and all((Path(directory) / f.name).is_file() for f in spec.files)


@pytest.mark.skipif(not _has_htdemucs(REAL_DIR), reason="MLAB_TEST_MODELS_DIR without the htdemucs files")
def test_real_htdemucs_separates(tmp_path: Path) -> None:
    models_dir = tmp_path / "models"
    (models_dir / "demucs").mkdir(parents=True)
    spec = catalog.get_spec("htdemucs")
    assert spec is not None
    for f in spec.files:
        shutil.copyfile(Path(REAL_DIR) / f.name, models_dir / "demucs" / f.name)
    model = backend.load(models_dir, spec)
    t = np.arange(44100 * 10) / 44100
    mix = np.stack([0.3 * np.sin(2 * np.pi * 220 * t), 0.3 * np.sin(2 * np.pi * 330 * t)]).astype(np.float32)
    seen: list[int] = []
    out = backend.separate(model, mix, backend.best_device(), lambda d, n: seen.append(d), lambda: None)
    assert out.shape == (4, 2, mix.shape[1])
    assert seen and np.isfinite(out).all()
    residual = np.sqrt(((out.sum(0) - mix) ** 2).mean()) / np.sqrt((mix**2).mean())
    assert residual < 0.2


# -- mixer channel state (Phase 04) ----------------------------------------------------------
def test_stem_mix_is_saved_validated_and_reset(
    fake_model: dict[str, Any], tmp_path: Path, app: FastAPI, client: TestClient
) -> None:
    source = _tone(tmp_path / "song.flac")
    project, _ = _import_new(app, client, source)
    assert _separate(app, client, project["id"])["status"] == "completed"
    [sep] = client.get(f"/api/v1/projects/{project['id']}/separations").json()
    first, second = sep["stems"][0], sep["stems"][1]
    assert all((s["gain_db"], s["pan"], s["muted"], s["soloed"]) == (0.0, 0.0, False, False) for s in sep["stems"])

    response = client.patch(f"/api/v1/tracks/{first['id']}/mix", json={"gain_db": -12.5, "pan": -0.4})
    assert response.status_code == 200
    assert (response.json()["gain_db"], response.json()["pan"], response.json()["muted"]) == (-12.5, -0.4, False)
    assert client.patch(f"/api/v1/tracks/{second['id']}/mix", json={"muted": True, "soloed": True}).status_code == 200

    for bad in ({"gain_db": 6.1}, {"gain_db": -60.5}, {"pan": 1.2}, {"pan": "NaN"}, {"volume": 1}, {"gain_db": "Infinity"}):
        assert client.patch(f"/api/v1/tracks/{first['id']}/mix", json=bad).status_code == 422, bad
    assert client.patch("/api/v1/tracks/missing/mix", json={"pan": 0}).status_code == 404

    [saved] = client.get(f"/api/v1/projects/{project['id']}/separations").json()
    by_id = {s["id"]: s for s in saved["stems"]}
    assert (by_id[first["id"]]["gain_db"], by_id[first["id"]]["pan"]) == (-12.5, -0.4)
    assert (by_id[second["id"]]["muted"], by_id[second["id"]]["soloed"]) == (True, True)

    # Another project with the same song reuses the stems (cache), not the mix.
    other, _ = _import_new(app, client, source)
    assert _separate(app, client, other["id"])["status"] == "completed"
    [copied] = client.get(f"/api/v1/projects/{other['id']}/separations").json()
    assert all((s["gain_db"], s["muted"], s["soloed"]) == (0.0, False, False) for s in copied["stems"])

    reset = client.post(f"/api/v1/separations/{sep['id']}/mix/reset")
    assert reset.status_code == 200
    assert all((s["gain_db"], s["pan"], s["muted"], s["soloed"]) == (0.0, 0.0, False, False) for s in reset.json()["stems"])
    assert client.post("/api/v1/separations/missing/mix/reset").status_code == 404
