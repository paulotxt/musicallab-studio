"""Export (ADR-022) in an installed release build: no dev seam, only the app's own IPC and its UI.

Start the installed app with WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=--remote-debugging-port=9333 and
run phase07_acceptance.py first (it leaves a separated project open), then
  <python> tests\\integration\\export_installed_check.py OUT [--port 9333]
Checks: the export panel is in the Studio; a mix at 0.75x/+2 st (the packaged stretch DLL) has the
right length and is not silent; stems FLAC 16 give one file per stem; the save command refuses a
path outside the exports.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import numpy as np
from websockets.sync.client import connect

args = sys.argv[1:]
PORT = int(args[args.index("--port") + 1]) if "--port" in args else 9333
OUT = Path(next((a for a in args if not a.startswith("--") and not a.isdigit()), "export-installed")).resolve()
OUT.mkdir(parents=True, exist_ok=True)
results: list[dict] = []


def check(ok, label):
    results.append({"ok": bool(ok), "label": label})
    print(("PASS " if ok else "FAIL ") + label, flush=True)
    (OUT / "export_installed.json").write_text(json.dumps(results, indent=1), "utf-8")


pages = json.load(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json", timeout=5))
ws = connect(next(p for p in pages if p.get("type") == "page")["webSocketDebuggerUrl"], max_size=None)
seq = 0


def js(expr):
    global seq
    seq += 1
    ws.send(json.dumps({"id": seq, "method": "Runtime.evaluate",
                        "params": {"expression": expr, "awaitPromise": True, "returnByValue": True}}))
    while True:
        msg = json.loads(ws.recv())
        if msg.get("id") == seq:
            r = msg.get("result", {})
            if "exceptionDetails" in r:
                raise RuntimeError(r["exceptionDetails"])
            return r.get("result", {}).get("value")


def ipc(cmd, payload=None):
    return js(f"window.__TAURI_INTERNALS__.invoke({json.dumps(cmd)}, {json.dumps(payload or {})})")


def api(method, path, body=None):
    r = ipc("engine_request", {"method": method, "path": "/api/v1" + path, "body": body})
    return r["status"], r["body"]


def wait_job(job_id, timeout=600):
    end = time.time() + timeout
    while time.time() < end:
        _, job = api("GET", f"/jobs/{job_id}")
        if job["status"] in ("completed", "failed", "cancelled"):
            return job
        time.sleep(0.4)
    return job


status = ipc("engine_status")
data_dir = Path(status["data_dir"])
check(js("!!window.__mlabDev") is False, "release build: no dev seam")
check(js("!!document.querySelector('[data-testid=export-panel]')"), "export panel shown in the open Studio")

_, projects = api("GET", "/projects")
project = None
for p in projects:
    _, seps = api("GET", f"/projects/{p['id']}/separations")
    if seps and seps[0].get("stems"):
        project, stems = p, seps[0]["stems"]
        break
assert project, "no separated project"
_, tracks = api("GET", f"/projects/{project['id']}/tracks")
original = next(t for t in tracks if t["kind"] == "original")
sr = js("(async () => { const c = new AudioContext(); const r = c.sampleRate; await c.close(); return r; })()")
layers = [{"track_id": original["id"], "name": "original", "label": "Original", "gain": 0.0, "pan": 0.0}] + [
    {"track_id": s["id"], "name": s["stem_name"], "label": s["stem_name"], "gain": 1.0, "pan": 0.0} for s in stems]

def decode(path: Path) -> np.ndarray:
    # Run with the installed engine's Python: its FFmpeg is <install>/engine/ffmpeg/ffmpeg.exe.
    exe = Path(sys.executable).resolve().parents[1] / "ffmpeg" / "ffmpeg.exe"
    raw = subprocess.run([str(exe), "-v", "error", "-i", str(path), "-f", "f32le", "-ac", "2", "-ar", str(sr), "-"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, "<f4").reshape(-1, 2)


song_frames = None
for kind, fmt, bits in (("mix", "wav", 24), ("stems", "flac", 16)):
    body = {"kind": kind, "format": fmt, "bit_depth": bits, "sample_rate": sr, "rate": 0.75, "semitones": 2,
            "start_s": 0, "layers": layers}
    if kind == "stems":
        body["stem_ids"] = [s["id"] for s in stems]
    t0 = time.time()
    code, job = api("POST", f"/projects/{project['id']}/exports", body)
    job = wait_job(job["id"]) if code == 202 else {"status": f"HTTP {code}: {job}"}
    secs = time.time() - t0
    code, man = api("GET", f"/projects/{project['id']}/exports/{job.get('id')}") if job.get("id") else (None, None)
    files = man["files"] if code == 200 else []
    audio = [decode(data_dir / f["relative_path"]) for f in files]
    if kind == "mix" and audio:
        duration = float(original["duration_s"] or 0)
        want = duration / 0.75
        got = len(audio[0]) / sr
        rms = float(np.sqrt(np.mean(audio[0] ** 2)))
        check(job["status"] == "completed" and abs(got - want) < 0.05 and rms > 1e-3,
              f"mix 0.75x/+2 st WAV 24 in {secs:.1f} s: {got:.3f} s (song {duration:.3f} s / 0.75 = {want:.3f}), RMS {20 * np.log10(rms):.1f} dBFS")
    elif kind == "stems":
        check(job["status"] == "completed" and len(files) == len(stems) and len({len(a) for a in audio}) == 1,
              f"stems FLAC 16 at 0.75x/+2 st in {secs:.1f} s: {[f['name'] for f in files]}")
    if not files:
        check(False, f"{kind} export: {job.get('status')} {job.get('error')}")

err = js("window.__TAURI_INTERNALS__.invoke('save_export_files', { files: ['../db/musicallab.sqlite3'] }).then(() => 'accepted', (e) => String(e))")
check("accepted" not in err, f"save_export_files refuses a path outside the exports: {err!r}")
passed = sum(r["ok"] for r in results)
print(f"\n{passed}/{len(results)} checks passed")
sys.exit(0 if passed == len(results) else 1)
