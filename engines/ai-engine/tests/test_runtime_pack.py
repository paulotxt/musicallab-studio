"""GPU pack (Phase 07, ADR-021): manifest entry, unpacking, activation and the download route."""

from __future__ import annotations

import hashlib
import io
import sys
import zipfile
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from musicallab_engine import runtime_pack
from musicallab_engine.ai_models import catalog
from musicallab_engine.config import Settings
from tests.test_separation import _FakeResponse, _serve, _wait


def _wheel(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, text in files.items():
            z.writestr(name, text)
    return buf.getvalue()


TORCH = _wheel({"torch/__init__.py": "BUILD = 'gpu-pack'\n", "torch-9.9+cu130.dist-info/METADATA": "Name: torch\n"})
AUDIO = _wheel({"torchaudio/__init__.py": "", "torchaudio-9.9+cu130.dist-info/METADATA": "Name: torchaudio\n"})


def _spec(torch: bytes = TORCH, audio: bytes = AUDIO) -> catalog.ModelSpec:
    files = tuple(
        catalog.ModelFile(name, f"https://wheels.example/{name}", len(data), hashlib.sha256(data).hexdigest())
        for name, data in (("torch-9.9+cu130-cp312-cp312-win_amd64.whl", torch),
                           ("torchaudio-9.9+cu130-cp312-cp312-win_amd64.whl", audio))
    )
    return catalog.ModelSpec(
        id="torch_cuda", family="runtime", name="GPU", description="test", version="9.9-cu130",
        license="BSD", recommended=False, sources=(), files=files, weights=None, pipeline="torch_cuda",
    )


@pytest.fixture()
def clean_path(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.delitem(sys.modules, "torch", raising=False)
    monkeypatch.setattr(runtime_pack, "_active", None)


def _install(data_dir: Path, spec: catalog.ModelSpec, tmp: Path) -> Path:
    wheels = []
    for f, data in zip(spec.files, (TORCH, AUDIO)):
        (tmp / f.name).write_bytes(data)
        wheels.append(tmp / f.name)
    return runtime_pack.install(data_dir, spec.version, spec.combined_sha256, wheels)


def test_manifest_entry_is_pinned_to_pytorch() -> None:
    spec = catalog.get_spec("torch_cuda")
    assert spec is not None and spec.pipeline == "torch_cuda" and spec.kind == "runtime" and spec.sources == ()
    assert [f.name for f in spec.files] == [
        "torch-2.14.1+cu130-cp312-cp312-win_amd64.whl", "torchaudio-2.11.0+cu130-cp312-cp312-win_amd64.whl",
    ]
    for f in spec.files:
        assert f.url.startswith("https://download.pytorch.org/whl/cu130/") and len(f.sha256) == 64
    assert spec.files[0].size == 1990608063
    assert catalog.host_allowed("download.pytorch.org", catalog.manifest().allowed_hosts)
    assert not spec.recommended


def test_install_then_activate_puts_the_pack_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, clean_path: None,
) -> None:
    data, spec = tmp_path / "data", _spec()
    folder = _install(data, spec, tmp_path)
    assert (folder / "torch" / "__init__.py").read_text() == "BUILD = 'gpu-pack'\n"
    assert runtime_pack.installed(data, spec.version, spec.combined_sha256)
    assert not runtime_pack.installed(data, spec.version, "0" * 64)  # other weights: not this pack

    # dev engine (not packaged): never touched
    monkeypatch.delenv("MLAB_ENGINE_PACKAGED", raising=False)
    monkeypatch.setattr(runtime_pack, "driver_cuda_version", lambda: 13000)
    assert runtime_pack.activate(data, spec.version, spec.combined_sha256) is None

    monkeypatch.setenv("MLAB_ENGINE_PACKAGED", "1")
    monkeypatch.setattr(runtime_pack, "driver_cuda_version", lambda: 12080)  # driver too old
    assert runtime_pack.activate(data, spec.version, spec.combined_sha256) is None
    monkeypatch.setattr(runtime_pack, "driver_cuda_version", lambda: None)  # no NVIDIA driver
    assert runtime_pack.activate(data, spec.version, spec.combined_sha256) is None

    monkeypatch.setattr(runtime_pack, "driver_cuda_version", lambda: 13020)
    assert runtime_pack.activate(data, spec.version, spec.combined_sha256) == folder
    assert sys.path[0] == str(folder) and runtime_pack.active() == folder


def test_activate_skips_when_torch_is_already_imported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, clean_path: None,
) -> None:
    data, spec = tmp_path / "data", _spec()
    _install(data, spec, tmp_path)
    monkeypatch.setenv("MLAB_ENGINE_PACKAGED", "1")
    monkeypatch.setattr(runtime_pack, "driver_cuda_version", lambda: 13000)
    monkeypatch.setitem(sys.modules, "torch", object())
    assert runtime_pack.activate(data, spec.version, spec.combined_sha256) is None


def test_unsafe_wheel_is_refused(tmp_path: Path) -> None:
    evil = tmp_path / "evil.whl"
    evil.write_bytes(_wheel({"torch/__init__.py": "", "../../outside.txt": "x"}))
    with pytest.raises(ValueError):
        runtime_pack.install(tmp_path / "data", "1", "a" * 64, [evil])
    assert not (tmp_path / "outside.txt").exists()
    assert not runtime_pack.pack_dir(tmp_path / "data", "1").exists()


def test_remove_in_use_waits_for_the_next_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, clean_path: None,
) -> None:
    data, spec = tmp_path / "data", _spec()
    folder = _install(data, spec, tmp_path)
    monkeypatch.setenv("MLAB_ENGINE_PACKAGED", "1")
    monkeypatch.setattr(runtime_pack, "driver_cuda_version", lambda: 13000)
    assert runtime_pack.activate(data, spec.version, spec.combined_sha256) == folder

    assert runtime_pack.remove(data, spec.version) is False  # torch came from it: only marked
    assert folder.exists() and not runtime_pack.installed(data, spec.version, spec.combined_sha256)

    monkeypatch.setattr(runtime_pack, "_active", None)
    monkeypatch.setattr(sys, "path", [p for p in sys.path if p != str(folder)])
    assert runtime_pack.activate(data, spec.version, spec.combined_sha256) is None  # next start
    assert not folder.exists()


def test_download_route_installs_and_removes_the_pack(
    monkeypatch: pytest.MonkeyPatch, app: FastAPI, client: TestClient, settings: Settings, clean_path: None,
) -> None:
    spec = _spec()
    manifest = catalog.Manifest(allowed_hosts=frozenset({"wheels.example"}), models={"torch_cuda": spec})
    monkeypatch.setattr(catalog, "manifest", lambda: manifest)
    payload = {f.url: data for f, data in zip(spec.files, (TORCH, AUDIO))}
    _serve(monkeypatch, lambda url: _FakeResponse(payload[url], url))

    # Not usable on this machine: shown with the reason, download refused.
    monkeypatch.setenv("MLAB_ENGINE_PACKAGED", "1")
    monkeypatch.setattr(runtime_pack, "driver_cuda_version", lambda: None)
    [model] = client.get("/api/v1/models").json()
    assert model["kind"] == "runtime" and model["available"] is False and "NVIDIA" in model["unavailable_reason"]
    assert client.post("/api/v1/models/torch_cuda/download").status_code == 409
    monkeypatch.delenv("MLAB_ENGINE_PACKAGED")
    [model] = client.get("/api/v1/models").json()
    assert model["available"] is False and "desenvolvimento" in model["unavailable_reason"]

    monkeypatch.setenv("MLAB_ENGINE_PACKAGED", "1")
    monkeypatch.setattr(runtime_pack, "driver_cuda_version", lambda: 13000)
    response = client.post("/api/v1/models/torch_cuda/download")
    assert response.status_code == 202, response.text
    job = _wait(app, client, response.json()["id"])
    assert job["status"] == "completed", job

    folder = runtime_pack.pack_dir(settings.data_dir, spec.version)
    assert (folder / "torch" / "__init__.py").is_file() and (folder / "torchaudio" / "__init__.py").is_file()
    assert not list((settings.models_dir / "runtime").glob("*.whl"))  # wheels deleted after unpacking
    [model] = client.get("/api/v1/models").json()
    assert model["installed"] is True and model["available"] is True and model["active"] is False
    assert client.post("/api/v1/models/torch_cuda/download").status_code == 409

    assert client.delete("/api/v1/models/torch_cuda").status_code == 204
    assert not folder.exists()
    assert client.get("/api/v1/models").json()[0]["installed"] is False


@pytest.mark.parametrize("name", ["../../outside.txt", "/abs.txt", "C:/Windows/x.txt", r"torch\..\..\x.txt"])
def test_unsafe_names_are_refused(tmp_path: Path, name: str) -> None:
    evil = tmp_path / "evil.whl"
    evil.write_bytes(_wheel({"torch/__init__.py": "", name: "x"}))
    with pytest.raises(ValueError):
        runtime_pack.install(tmp_path / "data", "1", "a" * 64, [evil])
    # a failed install leaves neither the pack nor its temp folder
    assert not list(runtime_pack.runtime_dir(tmp_path / "data").iterdir())


def test_paths_longer_than_max_path(tmp_path: Path) -> None:
    deep = "torch-9.9.dist-info/licenses/" + "/".join(["third_party_component_folder"] * 9) + "/LICENSE"
    wheel = tmp_path / "deep.whl"
    wheel.write_bytes(_wheel({"torch/__init__.py": "", deep: "MIT"}))
    data = tmp_path / "data"
    folder = runtime_pack.install(data, "1", "a" * 64, [wheel])
    assert len(str(folder / deep)) > 260
    assert (runtime_pack._long(folder) / deep).read_text() == "MIT"
    assert runtime_pack.remove(data, "1") is True and not folder.exists()


def test_downloads_trust_certifi_roots(monkeypatch: pytest.MonkeyPatch) -> None:
    """A fresh Windows has few roots cached; the downloader must not depend on them alone."""
    import ssl

    from musicallab_engine.ai_models import downloader

    monkeypatch.setattr(ssl, "create_default_context", lambda: ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT))
    context = downloader.tls_context()
    assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname
    assert len(context.get_ca_certs()) > 100  # the certifi bundle, with an empty system store
