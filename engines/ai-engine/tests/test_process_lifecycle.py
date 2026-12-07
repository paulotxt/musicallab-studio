"""Runs the real engine process, as the Tauri supervisor does (ADR-004)."""

from __future__ import annotations

import json
import os
import secrets
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import psutil
import pytest

ENGINE_ROOT = Path(__file__).resolve().parents[1]


def _spawn(data_dir: Path, token: str, **extra_env: str) -> subprocess.Popen[bytes]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("MLAB_")}
    env.update(
        MLAB_SESSION_TOKEN=token,
        MLAB_DATA_DIR=str(data_dir),
        MLAB_WATCH_STDIN="1",
        PYTHONUNBUFFERED="1",
    )
    env.update(extra_env)
    return subprocess.Popen(
        [sys.executable, "-m", "musicallab_engine"],
        cwd=ENGINE_ROOT,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )


def _read_event(proc: subprocess.Popen[bytes], timeout: float = 30) -> dict[str, Any]:
    assert proc.stdout is not None
    deadline = time.monotonic() + timeout
    line = proc.stdout.readline()
    assert time.monotonic() < deadline, "handshake timeout"
    return json.loads(line)


def _get(port: int, path: str, token: str | None) -> tuple[int, dict[str, Any]]:
    request = urllib.request.Request(f"http://127.0.0.1:{port}{path}")
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read())


def test_handshake_auth_and_exit_on_stdin_eof(tmp_path: Path) -> None:
    token = secrets.token_urlsafe(32)
    proc = _spawn(tmp_path / "data", token)
    try:
        event = _read_event(proc)
        assert event["event"] == "ready"
        # A Windows venv python.exe is a launcher that runs the real interpreter as a child process,
        # so the handshake pid may be a child of the spawned pid. The supervisor must use it.
        family = {proc.pid} | {c.pid for c in psutil.Process(proc.pid).children(recursive=True)}
        assert event["pid"] in family
        port = event["port"]

        assert _get(port, "/api/v1/health", None)[0] == 401
        status, body = _get(port, "/api/v1/health", token)
        assert status == 200 and body["status"] == "ok"

        engine = psutil.Process(event["pid"])
        listening = [c for c in engine.net_connections(kind="tcp") if c.status == psutil.CONN_LISTEN]
        assert listening and all(c.laddr.ip == "127.0.0.1" for c in listening)

        assert proc.stdin is not None
        proc.stdin.close()  # what the OS does when the Tauri process dies
        assert proc.wait(timeout=10) == 0
        try:
            engine.wait(timeout=10)
        except psutil.NoSuchProcess:
            pass
        assert not engine.is_running()
    finally:
        if proc.poll() is None:
            proc.kill()


def test_hardware_probe_does_not_deadlock_with_stdin_watch(tmp_path: Path) -> None:
    """Regression: subprocesses inheriting the watched stdin pipe hung forever on Windows."""
    token = secrets.token_urlsafe(32)
    proc = _spawn(tmp_path / "data", token)
    try:
        port = _read_event(proc)["port"]
        request = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/v1/system/hardware",
            headers={"Authorization": f"Bearer {token}"},
        )
        with urllib.request.urlopen(request, timeout=90) as response:
            body = json.loads(response.read())
        assert body["selected_device"] in {"cuda", "mps", "cpu"}
        assert proc.stdin is not None
        proc.stdin.close()
        assert proc.wait(timeout=10) == 0
    finally:
        if proc.poll() is None:
            proc.kill()


def test_exits_when_parent_pid_dies(tmp_path: Path) -> None:
    parent = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    token = secrets.token_urlsafe(32)
    proc = _spawn(tmp_path / "data", token, MLAB_PARENT_PID=str(parent.pid), MLAB_WATCH_STDIN="0")
    try:
        assert _read_event(proc)["event"] == "ready"
        parent.kill()
        parent.wait()
        assert proc.wait(timeout=15) == 0
    finally:
        for p in (proc, parent):
            if p.poll() is None:
                p.kill()


def test_missing_token_emits_fatal(tmp_path: Path) -> None:
    env = {k: v for k, v in os.environ.items() if not k.startswith("MLAB_")}
    env["MLAB_DATA_DIR"] = str(tmp_path)
    result = subprocess.run(
        [sys.executable, "-m", "musicallab_engine"],
        cwd=ENGINE_ROOT, env=env, capture_output=True, timeout=60, check=False,
    )
    assert result.returncode == 2
    event = json.loads(result.stdout.decode().strip().splitlines()[-1])
    assert event["event"] == "fatal"
    assert "session_token" in event["message"]


@pytest.mark.parametrize("bad", ["relative/path"])
def test_relative_data_dir_rejected(bad: str) -> None:
    env = {k: v for k, v in os.environ.items() if not k.startswith("MLAB_")}
    env.update(MLAB_SESSION_TOKEN="t" * 40, MLAB_DATA_DIR=bad)
    result = subprocess.run(
        [sys.executable, "-m", "musicallab_engine"],
        cwd=ENGINE_ROOT, env=env, capture_output=True, timeout=60, check=False,
    )
    assert result.returncode == 2
