"""Playback PCM cache (stage "decodificação sob demanda", ADR-019)."""

from __future__ import annotations

import os
import subprocess
import threading
import time
from pathlib import Path

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from musicallab_engine.audio import ffmpeg, pcm_cache
from musicallab_engine.config import Settings
from musicallab_engine.db.models import Track

SR = 44100


def _ffmpeg(*args: str) -> None:
    subprocess.run(
        [str(ffmpeg.locate().ffmpeg), "-v", "error", "-nostdin", "-y", *args],
        stdin=subprocess.DEVNULL, check=True, capture_output=True,
    )


def _tone(dest: Path, seconds: float = 3.0, channels: int = 2) -> Path:
    _ffmpeg(
        "-f", "lavfi", "-i", f"aevalsrc=0.5*sin(2*PI*440*t)|0.25*sin(2*PI*660*t):s={SR}:d={seconds}",
        "-ac", str(channels), "-c:a", "flac", str(dest),
    )
    return dest


def _import(app: FastAPI, client: TestClient, source: Path) -> tuple[str, dict]:  # type: ignore[type-arg]
    response = client.post("/api/v1/imports", json={"source_path": str(source)})
    assert response.status_code == 202, response.text
    body = response.json()
    app.state.job_manager.wait(body["job"]["id"], timeout=60)
    project_id = body["project"]["id"]
    tracks = client.get(f"/api/v1/projects/{project_id}/tracks").json()
    return project_id, next(t for t in tracks if t["kind"] == "original")


def _prepare(client: TestClient, project_id: str, track_ids: list[str], rate: int = 48000):  # type: ignore[no-untyped-def]
    return client.post(
        f"/api/v1/projects/{project_id}/playback", json={"sample_rate": rate, "track_ids": track_ids}
    )


def test_prepare_decodes_to_float32_stereo_at_the_requested_rate(
    tmp_path: Path, app: FastAPI, client: TestClient, settings: Settings
) -> None:
    project_id, track = _import(app, client, _tone(tmp_path / "tone.flac"))
    response = _prepare(client, project_id, [track["id"]])
    assert response.status_code == 200, response.text
    [pcm] = response.json()
    assert pcm["track_id"] == track["id"]
    assert pcm["sample_rate"] == 48000 and pcm["channels"] == 2
    assert pcm["relative_path"].startswith(f"projects/{project_id}/cache/pcm/")
    assert abs(pcm["frames"] - 3 * 48000) <= 1
    path = settings.data_dir / pcm["relative_path"]
    data = np.fromfile(path, dtype="<f4").reshape(-1, 2)
    assert data.shape[0] == pcm["frames"]
    # Left and right stay distinct channels (440 Hz at 0.5, 660 Hz at 0.25).
    assert 0.45 < np.abs(data[:, 0]).max() <= 0.51
    assert 0.2 < np.abs(data[:, 1]).max() <= 0.26
    spectrum = np.abs(np.fft.rfft(data[48000:96000, 0]))
    assert abs(int(np.argmax(spectrum)) - 440) <= 1  # 1 s window: bin = 1 Hz
    assert not list(path.parent.glob("*.part"))


def test_mono_is_doubled_and_second_call_reuses_the_file(
    tmp_path: Path, app: FastAPI, client: TestClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    project_id, track = _import(app, client, _tone(tmp_path / "mono.flac", channels=1))
    first = _prepare(client, project_id, [track["id"]]).json()[0]
    path = settings.data_dir / first["relative_path"]
    data = np.fromfile(path, dtype="<f4").reshape(-1, 2)
    assert np.array_equal(data[:, 0], data[:, 1])
    os.utime(path, (time.time() - 1000, time.time() - 1000))
    calls: list[Path] = []
    monkeypatch.setattr(pcm_cache, "_decode", lambda *a: calls.append(a[1]))
    second = _prepare(client, project_id, [track["id"]]).json()[0]
    assert second == first and calls == []
    assert time.time() - path.stat().st_mtime < 60  # touched: counts as recently used


def test_each_rate_has_its_own_file(tmp_path: Path, app: FastAPI, client: TestClient) -> None:
    project_id, track = _import(app, client, _tone(tmp_path / "t.flac", seconds=1.0))
    a = _prepare(client, project_id, [track["id"]], 48000).json()[0]
    b = _prepare(client, project_id, [track["id"]], 44100).json()[0]
    assert a["relative_path"] != b["relative_path"]
    assert abs(b["frames"] - 44100) <= 1


@pytest.mark.parametrize("rate", [7999, 192001])
def test_rate_out_of_range_rejected(rate: int, tmp_path: Path, app: FastAPI, client: TestClient) -> None:
    project_id, track = _import(app, client, _tone(tmp_path / "t.flac", seconds=0.5))
    assert _prepare(client, project_id, [track["id"]], rate).status_code == 422


def test_track_of_another_project_is_not_found(tmp_path: Path, app: FastAPI, client: TestClient) -> None:
    project_a, _ = _import(app, client, _tone(tmp_path / "a.flac", seconds=0.5))
    _, track_b = _import(app, client, _tone(tmp_path / "b.flac", seconds=0.5))
    assert _prepare(client, project_a, [track_b["id"]]).status_code == 404
    assert _prepare(client, project_a, ["no-such-track"]).status_code == 404


def test_extra_fields_and_empty_list_rejected(tmp_path: Path, app: FastAPI, client: TestClient) -> None:
    project_id, track = _import(app, client, _tone(tmp_path / "t.flac", seconds=0.5))
    url = f"/api/v1/projects/{project_id}/playback"
    assert client.post(url, json={"sample_rate": 48000, "track_ids": []}).status_code == 422
    body = {"sample_rate": 48000, "track_ids": [track["id"]], "path": "C:/Windows"}
    assert client.post(url, json=body).status_code == 422


def test_concurrent_requests_decode_once(
    tmp_path: Path, app: FastAPI, client: TestClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, track = _import(app, client, _tone(tmp_path / "t.flac", seconds=1.0))
    real = pcm_cache._decode
    calls: list[Path] = []

    def slow(source: Path, destination: Path, rate: int) -> None:
        calls.append(destination)
        time.sleep(0.2)
        real(source, destination, rate)

    monkeypatch.setattr(pcm_cache, "_decode", slow)
    row = Track(
        id=track["id"], project_id=track["project_id"], kind="original", relative_path=track["relative_path"]
    )
    results: list[pcm_cache.PcmFile] = []
    threads = [threading.Thread(target=lambda: results.append(pcm_cache.ensure(settings, row, 48000))) for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(calls) == 1 and len(results) == 3 and len({r.frames for r in results}) == 1


def test_missing_source_is_a_conflict(
    tmp_path: Path, app: FastAPI, client: TestClient, settings: Settings
) -> None:
    project_id, track = _import(app, client, _tone(tmp_path / "t.flac", seconds=0.5))
    (settings.data_dir / track["relative_path"]).unlink()
    response = _prepare(client, project_id, [track["id"]])
    assert response.status_code == 409
    directory = pcm_cache.pcm_dir(settings, project_id)
    assert not directory.exists() or not list(directory.iterdir())


def _fake_cache(settings: Settings, project_id: str, name: str, size: int, age_s: float) -> Path:
    directory = pcm_cache.pcm_dir(settings, project_id)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_bytes(b"\0" * size)
    stamp = time.time() - age_s
    os.utime(path, (stamp, stamp))
    return path


def test_evict_keeps_open_project_and_drops_oldest_others(settings: Settings) -> None:
    open_file = _fake_cache(settings, "open", "a@48000.v1.f32", 800, age_s=10_000)
    old = _fake_cache(settings, "p1", "b@48000.v1.f32", 400, age_s=5_000)
    mid = _fake_cache(settings, "p2", "c@48000.v1.f32", 400, age_s=3_000)
    new = _fake_cache(settings, "p3", "d@48000.v1.f32", 400, age_s=10)
    stale_part = _fake_cache(settings, "p3", "e@48000.v1.f32.part", 100, age_s=2 * pcm_cache.STALE_PART_SECONDS)
    live_part = _fake_cache(settings, "p2", "f@48000.v1.f32.part", 100, age_s=5)
    freed = pcm_cache.evict(settings, keep_project_id="open", limit_bytes=800)
    assert open_file.exists() and mid.exists() and new.exists() and live_part.exists()
    assert not old.exists() and not stale_part.exists()
    assert freed == 500
    assert pcm_cache.evict(settings, keep_project_id="open", limit_bytes=10_000) == 0


def test_remove_tracks_deletes_every_rate_of_those_tracks_only(settings: Settings) -> None:
    a1 = _fake_cache(settings, "p", "aaa@48000.v1.f32", 8, 0)
    a2 = _fake_cache(settings, "p", "aaa@44100.v1.f32", 8, 0)
    b = _fake_cache(settings, "p", "bbb@48000.v1.f32", 8, 0)
    pcm_cache.remove_tracks(settings, "p", ["aaa"])
    assert not a1.exists() and not a2.exists() and b.exists()
    pcm_cache.remove_tracks(settings, "p", [])
    assert b.exists()


def test_delete_project_removes_its_cache(tmp_path: Path, app: FastAPI, client: TestClient, settings: Settings) -> None:
    project_id, track = _import(app, client, _tone(tmp_path / "t.flac", seconds=0.5))
    pcm = _prepare(client, project_id, [track["id"]]).json()[0]
    assert (settings.data_dir / pcm["relative_path"]).is_file()
    assert client.delete(f"/api/v1/projects/{project_id}").status_code == 204
    assert not (settings.data_dir / pcm["relative_path"]).exists()
