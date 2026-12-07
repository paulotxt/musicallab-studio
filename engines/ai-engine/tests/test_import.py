"""Phase 02 engine: import job, peaks, playback proxy, path validation, markers."""

from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from musicallab_engine.audio import ffmpeg, importer
from musicallab_engine.config import Settings
from musicallab_engine.security import InvalidSourcePath, validate_source_path

SR = 44100


def _ffmpeg(*args: str) -> None:
    subprocess.run(
        [str(ffmpeg.locate().ffmpeg), "-v", "error", "-nostdin", "-y", *args],
        stdin=subprocess.DEVNULL, check=True, capture_output=True,
    )


def _sine(dest: Path, seconds: float, codec_args: list[str]) -> Path:
    _ffmpeg(
        "-f", "lavfi", "-i", f"aevalsrc=0.5*sin(2*PI*440*t):s={SR}:d={seconds}",
        "-ac", "2", *codec_args, str(dest),
    )
    return dest


@pytest.fixture(scope="session")
def audio_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("audio")


FORMATS = {
    "wav": ("tone.wav", ["-c:a", "pcm_s16le"], "pcm_s16le", False),
    "mp3": ("tone.mp3", ["-c:a", "libmp3lame", "-b:a", "192k"], "mp3", False),
    "flac": ("tone.flac", ["-c:a", "flac"], "flac", False),
    "ogg": ("tone.ogg", ["-c:a", "libvorbis"], "vorbis", False),
    "m4a-aac": ("tone_aac.m4a", ["-c:a", "aac", "-b:a", "160k"], "aac", False),
    "m4a-alac": ("tone_alac.m4a", ["-c:a", "alac"], "alac", True),
}


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _wait(app: FastAPI, client: TestClient, job_id: str) -> dict[str, object]:
    app.state.job_manager.wait(job_id, timeout=60)
    job = client.get(f"/api/v1/jobs/{job_id}").json()
    assert job["status"] in {"completed", "failed", "cancelled"}, job
    return job


def _import_new(app: FastAPI, client: TestClient, source: Path) -> tuple[dict, dict]:  # type: ignore[type-arg]
    response = client.post("/api/v1/imports", json={"source_path": str(source)})
    assert response.status_code == 202, response.text
    body = response.json()
    return body["project"], _wait(app, client, body["job"]["id"])


# -- import of every supported format ----------------------------------------------------
@pytest.mark.parametrize("key", list(FORMATS))
def test_import_each_format(
    key: str, audio_dir: Path, app: FastAPI, client: TestClient, settings: Settings
) -> None:
    name, codec_args, codec, needs_proxy = FORMATS[key]
    source = audio_dir / name
    if not source.exists():
        _sine(source, 3.0, codec_args)
    before = (_sha(source), source.stat().st_mtime_ns)

    project, job = _import_new(app, client, source)
    assert job["status"] == "completed", job
    assert job["progress"] == 1.0
    assert project["name"] == Path(name).stem

    tracks = client.get(f"/api/v1/projects/{project['id']}/tracks").json()
    assert len(tracks) == 1
    track = tracks[0]
    assert track["kind"] == "original"
    assert track["codec"] == codec
    assert track["original_filename"] == name
    assert track["duration_s"] == pytest.approx(3.0, abs=0.08)
    assert track["sample_rate"] == SR and track["channels"] == 2

    # The user's file is untouched; the copy is byte-identical.
    assert (_sha(source), source.stat().st_mtime_ns) == before
    copy = settings.data_dir / track["relative_path"]
    assert copy.is_file() and track["sha256"] == before[0] == _sha(copy)

    # Proxy only when the WebView cannot decode the codec.
    if needs_proxy:
        proxy = settings.data_dir / track["playback_relative_path"]
        assert proxy.suffix == ".flac" and proxy.is_file()
        assert ffmpeg.probe(proxy).codec == "flac"
    else:
        assert track["playback_relative_path"] is None

    peaks = json.loads((settings.data_dir / track["peaks_relative_path"]).read_text("utf-8"))
    assert peaks["peaks_per_second"] == 200
    assert len(peaks["data"]) == 2 * peaks["length"]
    assert peaks["length"] == pytest.approx(600, abs=25)

    opened = client.get(f"/api/v1/projects/{project['id']}").json()
    assert opened["original_filename"] == name and opened["format"] is not None
    assert opened["duration_s"] == pytest.approx(3.0, abs=0.08)

    staging = settings.projects_dir / project["id"] / ".staging"
    assert not staging.exists()


def test_unicode_file_name(tmp_path: Path, app: FastAPI, client: TestClient, settings: Settings) -> None:
    folder = tmp_path / "Músicas ção"
    folder.mkdir()
    source = _sine(folder / "Canção — Ação ♫.mp3", 1.0, ["-c:a", "libmp3lame"])
    project, job = _import_new(app, client, source)
    assert job["status"] == "completed", job
    assert project["name"] == "Canção — Ação ♫"
    track = client.get(f"/api/v1/projects/{project['id']}/tracks").json()[0]
    assert track["original_filename"] == "Canção — Ação ♫.mp3"
    assert (settings.data_dir / track["relative_path"]).is_file()
    log = (settings.logs_dir / "engine.log").read_text("utf-8") if (settings.logs_dir / "engine.log").exists() else ""
    assert "�" not in log


def test_peaks_follow_the_signal(tmp_path: Path) -> None:
    source = tmp_path / "silence_then_tone.wav"
    _ffmpeg(
        "-f", "lavfi", "-i", f"anullsrc=r={SR}:cl=mono:d=1",
        "-f", "lavfi", "-i", f"aevalsrc=0.5*sin(2*PI*440*t):s={SR}:d=1",
        "-filter_complex", "[0][1]concat=n=2:v=0:a=1", "-c:a", "pcm_s16le", str(source),
    )
    progress: list[float] = []
    peaks = ffmpeg.compute_peaks(source, 2.0, on_progress=progress.append)
    assert peaks.mins.size == pytest.approx(400, abs=2)
    silent, tone = peaks.maxs[:190], peaks.maxs[210:390]
    assert np.abs(silent).max() < 1e-3
    assert tone.min() == pytest.approx(0.5, abs=0.03)
    assert peaks.mins[210:390].max() == pytest.approx(-0.5, abs=0.03)
    assert progress == sorted(progress) and progress[-1] == pytest.approx(1.0, abs=0.01)


# -- rejection -------------------------------------------------------------------------------
def test_corrupt_file_fails_without_leftovers(
    tmp_path: Path, app: FastAPI, client: TestClient, settings: Settings
) -> None:
    source = tmp_path / "broken.mp3"
    source.write_bytes(np.random.default_rng(1).integers(0, 256, 50_000, dtype=np.uint8).tobytes())
    project, job = _import_new(app, client, source)
    assert job["status"] == "failed"
    assert "invÃ¡lido" in str(job["error_message"]) or "decodificar" in str(job["error_message"])
    assert client.get(f"/api/v1/projects/{project['id']}/tracks").json() == []
    project_dir = settings.projects_dir / project["id"]
    assert not (project_dir / ".staging").exists() and not (project_dir / "source").exists()


@pytest.mark.parametrize(
    "make",
    [
        lambda d: "relative/file.mp3",
        lambda d: r"\\server\share\file.mp3",
        lambda d: "//server/share/file.mp3",
        lambda d: str(d / "missing.mp3"),
        lambda d: str(d),
        lambda d: str((d / "notes.txt").resolve()) if (d / "notes.txt").write_text("x") else "",
        lambda d: str(d / "empty.wav") if (d / "empty.wav").write_bytes(b"") is not None else "",
        lambda d: "C:\\a\x00b.mp3",
    ],
    ids=["relative", "unc", "unc-slash", "missing", "directory", "extension", "empty", "nul"],
)
def test_invalid_source_paths_rejected(make, tmp_path: Path, client: TestClient) -> None:  # type: ignore[no-untyped-def]
    raw = make(tmp_path)
    with pytest.raises(InvalidSourcePath):
        validate_source_path(raw)
    response = client.post("/api/v1/imports", json={"source_path": raw})
    assert response.status_code == 422
    assert client.get("/api/v1/projects").json() == []


def test_second_import_into_project_conflicts(
    audio_dir: Path, app: FastAPI, client: TestClient
) -> None:
    source = _sine(audio_dir / "second.wav", 1.0, ["-c:a", "pcm_s16le"])
    project, job = _import_new(app, client, source)
    assert job["status"] == "completed"
    again = client.post(f"/api/v1/projects/{project['id']}/import", json={"source_path": str(source)})
    assert again.status_code == 409


def test_import_into_existing_project(audio_dir: Path, app: FastAPI, client: TestClient) -> None:
    source = _sine(audio_dir / "existing.flac", 1.0, ["-c:a", "flac"])
    project = client.post("/api/v1/projects", json={"name": "Ensaio"}).json()
    response = client.post(f"/api/v1/projects/{project['id']}/import", json={"source_path": str(source)})
    assert response.status_code == 202
    assert _wait(app, client, response.json()["id"])["status"] == "completed"
    listed = client.get("/api/v1/projects").json()
    assert listed[0]["name"] == "Ensaio" and listed[0]["format"] == "FLAC"
    missing = client.post("/api/v1/projects/nope/import", json={"source_path": str(source)})
    assert missing.status_code == 404


# -- cancellation ------------------------------------------------------------------------
def test_cancel_during_peaks(
    tmp_path: Path, app: FastAPI, client: TestClient, settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import threading
    import time

    source = _sine(tmp_path / "long.wav", 30.0, ["-c:a", "pcm_s16le"])
    reached = threading.Event()
    real = ffmpeg.compute_peaks

    def slow_peaks(*args, on_progress=None, **kwargs):  # type: ignore[no-untyped-def]
        def wrapped(p: float) -> None:
            reached.set()
            time.sleep(0.1)
            assert on_progress is not None
            on_progress(p)
        return real(*args, on_progress=wrapped, **kwargs)

    monkeypatch.setattr(importer.ffmpeg, "compute_peaks", slow_peaks)
    body = client.post("/api/v1/imports", json={"source_path": str(source)}).json()
    assert reached.wait(20)
    assert client.post(f"/api/v1/jobs/{body['job']['id']}/cancel").status_code == 200
    job = _wait(app, client, body["job"]["id"])
    assert job["status"] == "cancelled"
    assert client.get(f"/api/v1/projects/{body['project']['id']}/tracks").json() == []
    project_dir = settings.projects_dir / body["project"]["id"]
    assert not (project_dir / ".staging").exists() and not (project_dir / "source").exists()
    assert source.is_file()


# -- delete / storage / formats ------------------------------------------------------------
def test_delete_project_removes_copies_not_original(
    audio_dir: Path, app: FastAPI, client: TestClient, settings: Settings
) -> None:
    source = _sine(audio_dir / "delete_me.mp3", 1.0, ["-c:a", "libmp3lame"])
    digest = _sha(source)
    project, job = _import_new(app, client, source)
    assert job["status"] == "completed"
    project_dir = settings.projects_dir / project["id"]
    assert project_dir.is_dir()
    assert client.delete(f"/api/v1/projects/{project['id']}").status_code == 204
    assert not project_dir.exists()
    assert _sha(source) == digest
    assert client.get(f"/api/v1/projects/{project['id']}").status_code == 404


def test_storage_separates_webview_cache(client: TestClient, settings: Settings) -> None:
    cache = settings.data_dir / "EBWebView" / "Default"
    cache.mkdir(parents=True)
    (cache / "blob").write_bytes(b"x" * 12345)
    body = client.get("/api/v1/system/storage").json()
    assert body["webview_cache_bytes"] == 12345
    total_db = sum(p.stat().st_size for p in (settings.data_dir / "db").iterdir())
    assert body["app_data_bytes"] >= total_db
    assert body["app_data_bytes"] < total_db + 12345 or total_db >= 12345


def test_audio_formats_endpoint(client: TestClient) -> None:
    listed = {f["extension"] for f in client.get("/api/v1/system/audio-formats").json()}
    assert listed == {".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg"}


# -- markers -------------------------------------------------------------------------------
def test_markers_crud_and_cascade(client: TestClient) -> None:
    project = client.post("/api/v1/projects", json={"name": "Marcadores"}).json()
    base = f"/api/v1/projects/{project['id']}/markers"
    first = client.post(base, json={"time_s": 12.5}).json()
    assert first["label"] == "Marcador 1"
    second = client.post(base, json={"time_s": 3.0, "label": " RefrÃ£o "}).json()
    assert second["label"] == "RefrÃ£o"
    assert [m["time_s"] for m in client.get(base).json()] == [3.0, 12.5]

    moved = client.patch(f"/api/v1/markers/{first['id']}", json={"time_s": 1.0, "label": "Intro"})
    assert moved.status_code == 200 and moved.json()["label"] == "Intro"
    assert client.patch(f"/api/v1/markers/{first['id']}", json={"label": "  "}).status_code == 422
    assert client.post(base, json={"time_s": -1}).status_code == 422
    assert client.post(base, json={"time_s": 1, "label": "a\nb"}).status_code == 422

    assert client.delete(f"/api/v1/markers/{second['id']}").status_code == 204
    assert client.delete(f"/api/v1/markers/{second['id']}").status_code == 404
    assert client.delete(f"/api/v1/projects/{project['id']}").status_code == 204
    assert client.patch(f"/api/v1/markers/{first['id']}", json={"time_s": 2}).status_code == 404
