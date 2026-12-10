"""Phase 07 acceptance: the packaged app, driven only through what a release build has.

Criterion: "Funciona num Windows limpo, sem ambiente de desenvolvimento". No dev seam (`__mlabDev`
is not in release builds): the script talks to the running app over CDP and uses
  - the app's own IPC proxy (`engine_status`, `engine_request`: the same calls the UI makes), and
  - trusted mouse/keyboard events on the real UI.
So the same script checks the dev app started with MLAB_ENGINE_DIR=build/engine, the installed
release build on this machine, and the installed build inside Windows Sandbox (run there with the
app's own embedded Python, which has websockets and numpy).

What it checks:
  - engine ready; the engine process is the packaged runtime (python.exe -I -m musicallab_engine
    from the install folder), when --install-dir is given;
  - hardware report and the GPU pack offer (available, or the reason it is not);
  - the models the checks need are installed, downloading the missing ones through the app;
  - a fresh song (new random noise every run, so no cache): import, beats (~120 BPM), chords (the
    known C G Am F loop), separation into 4 stems, playback cache; device and time of each step;
  - the UI: the project opens from the library, Play moves the clock.
Results: <out_dir>/phase07_result.json (also when a check fails).

Usage:
  1. app running with WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=--remote-debugging-port=9333
  2. <python> tests\\integration\\phase07_acceptance.py [--install-dir DIR] [--expect-device cpu|cuda] out_dir
With --direct-engine (needs --install-dir, no app and no CDP): the installed engine is started the way
the Rust supervisor starts it, with its own token and data folder (out_dir/engine-data), and every
engine check runs against its API; the UI checks are skipped. Used inside Windows Sandbox, whose
WebView2 ignores --remote-debugging-port.
"""
import json, os, subprocess, sys, time, urllib.error, urllib.request, wave
from pathlib import Path

import numpy as np
from websockets.sync.client import connect

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
PORT = 9333
args = sys.argv[1:]


def opt(name):
    if name in args:
        i = args.index(name)
        value = args[i + 1]
        del args[i : i + 2]
        return value
    return None


INSTALL_DIR = opt("--install-dir")
DIRECT = "--direct-engine" in args
args = [a for a in args if a != "--direct-engine"]
if DIRECT and not INSTALL_DIR:
    sys.exit("--direct-engine needs --install-dir")
EXPECT_DEVICE = opt("--expect-device")
OUT = Path(args[0] if args else "phase07-out").resolve()
OUT.mkdir(parents=True, exist_ok=True)
results: list[dict] = []
facts: dict = {}


def check(ok, label):
    results.append({"ok": bool(ok), "label": label})
    print(("PASS " if ok else "FAIL ") + label, flush=True)
    save()


def save():
    (OUT / "phase07_result.json").write_text(json.dumps({"results": results, "facts": facts}, indent=1), "utf-8")


# -- song: drums at 120 BPM + C G Am F (one chord per bar), fresh noise every run ----------------
SR, BPM, FIRST = 44100, 120.0, 0.5
BAR = 4 * 60 / BPM
PROG = ["C", "G", "Am", "F"] * 3
VOICING = {"C": [48, 55, 60, 64, 67], "G": [43, 55, 59, 62, 67], "Am": [45, 57, 60, 64, 69], "F": [41, 53, 57, 60, 65]}
SONG = OUT / f"Teste F07 {time.strftime('%H%M%S')}.wav"
rng = np.random.default_rng()
n = int(SR * (FIRST + len(PROG) * BAR + 1.0))
mix = np.zeros(n)
t = np.arange(int(SR * 0.25)) / SR
kick = np.sin(2 * np.pi * (50 + 80 * np.exp(-t * 30)) * t) * np.exp(-t * 18)
hat = rng.standard_normal(len(t)) * np.exp(-t * 60) * 0.2
for beat in range(len(PROG) * 4):
    i = int((FIRST + beat * 60 / BPM) * SR)
    seg = kick if beat % 2 == 0 else hat
    mix[i : i + len(seg)] += seg[: n - i] * 0.8
for bar, name in enumerate(PROG):
    i0, length = int((FIRST + bar * BAR) * SR), int(BAR * SR)
    tt = np.arange(length) / SR
    env = np.exp(-tt * 1.2)
    for midi in VOICING[name]:
        f = 440 * 2 ** ((midi - 69) / 12)
        mix[i0 : i0 + length] += sum(np.sin(2 * np.pi * f * k * tt) / k**1.5 for k in (1, 2, 3)) * env * 0.08
mix += rng.standard_normal(n) * 1e-3  # unique file every run: no analysis cache
mix = np.clip(mix / np.max(np.abs(mix)) * 0.8, -1, 1)
with wave.open(str(SONG), "wb") as w:
    w.setnchannels(2), w.setsampwidth(2), w.setframerate(SR)
    w.writeframes((np.repeat(mix, 2) * 32767).astype("<i2").tobytes())

# -- engine access: the app over CDP, or the installed engine directly ---------------------------

ws = None
seq = 0


def connect_cdp():
    global ws
    deadline = time.time() + 300  # a cold WebView2 in a fresh Windows can take a while
    while True:
        try:
            pages = json.load(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json", timeout=3))
            page = next(p for p in pages if p.get("type") == "page")
            break
        except Exception:
            if time.time() > deadline:
                sys.exit("no CDP target: start the app with --remote-debugging-port=9333")
            time.sleep(1)
    ws = connect(page["webSocketDebuggerUrl"], max_size=None)

def cdp(method, **params):
    global seq
    seq += 1
    ws.send(json.dumps({"id": seq, "method": method, "params": params}))
    while True:
        msg = json.loads(ws.recv())
        if msg.get("id") == seq:
            if "error" in msg:
                raise RuntimeError(msg["error"])
            return msg.get("result", {})


def js(expr):
    r = cdp("Runtime.evaluate", expression=expr, awaitPromise=True, returnByValue=True)
    if "exceptionDetails" in r:
        raise RuntimeError(r["exceptionDetails"].get("exception", {}).get("description", r["exceptionDetails"]))
    return r.get("result", {}).get("value")


def ipc(cmd, payload=None):
    return js(f"window.__TAURI_INTERNALS__.invoke({json.dumps(cmd)}, {json.dumps(payload or {})})")


def api(method, path, body=None):
    r = ipc("engine_request", {"method": method, "path": "/api/v1" + path, "body": body})
    return r["status"], r["body"]


def wait_job(job_id, timeout):
    end = time.time() + timeout
    while time.time() < end:
        _, job = api("GET", f"/jobs/{job_id}")
        if job["status"] in ("completed", "failed", "cancelled"):
            return job
        time.sleep(0.5)
    return job


def click(selector):
    box = js(f"(() => {{ const el = document.querySelector({json.dumps(selector)}); if (!el) return null;"
             " el.scrollIntoView({block: 'center'}); const r = el.getBoundingClientRect();"
             " return [r.x + r.width / 2, r.y + r.height / 2]; })()")
    if not box:
        return False
    for kind in ("mousePressed", "mouseReleased"):
        cdp("Input.dispatchMouseEvent", type=kind, x=box[0], y=box[1], button="left", clickCount=1)
    return True



def start_direct_engine():
    """Starts the installed engine the way the Rust supervisor does (same interpreter, flags, cwd and
    variables), with a token and a data folder of its own, and returns its handshake."""
    import secrets
    root = Path(INSTALL_DIR) / "engine"
    data = OUT / "engine-data"
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONHOME", "PYTHONPATH")}
    env.update({"MLAB_SESSION_TOKEN": TOKEN, "MLAB_DATA_DIR": str(data), "MLAB_ENGINE_PACKAGED": "1",
                "MLAB_FFMPEG_DIR": str(root / "ffmpeg"), "MLAB_PARENT_PID": str(os.getpid()),
                "MLAB_WATCH_STDIN": "1"})
    proc = subprocess.Popen([str(root / "python" / "python.exe"), "-I", "-m", "musicallab_engine"],
                            cwd=root / "app", env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=open(OUT / "engine-stderr.txt", "wb"))
    t0 = time.time()
    for line in proc.stdout:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if event.get("event") == "ready":
            event["startup_s"] = round(time.time() - t0, 1)
            return proc, event
    sys.exit(f"engine exited before the handshake (code {proc.wait()}): see engine-stderr.txt")

if DIRECT:
    # No CDP (the WebView2 inside Windows Sandbox ignores --remote-debugging-port): the engine API is
    # called directly, as the app's proxy does; the UI part is covered by a screenshot of the app.
    import secrets
    TOKEN = secrets.token_urlsafe(32)
    engine_proc, handshake = start_direct_engine()

    def ipc(cmd, payload=None):
        if cmd == "engine_status":
            return {"state": "ready", "pid": handshake["pid"], "version": handshake["version"], "error": None}
        raise RuntimeError(f"{cmd} needs the app (CDP)")

    def api(method, path, body=None):
        req = urllib.request.Request(f"http://127.0.0.1:{handshake['port']}/api/v1{path}", method=method,
                                     data=None if body is None else json.dumps(body).encode(),
                                     headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                raw = r.read()
                return r.status, json.loads(raw) if raw else None
        except urllib.error.HTTPError as e:
            raw = e.read()
            return e.code, json.loads(raw) if raw else None

    facts["direct_engine_startup_s"] = handshake["startup_s"]
    print(f"  direct engine: port {handshake['port']}, ready in {handshake['startup_s']} s")
else:
    engine_proc = None
    connect_cdp()


# -- 1. engine -------------------------------------------------------------------------------------
status = None
for _ in range(240):
    status = ipc("engine_status")
    if status["state"] in ("ready", "failed"):
        break
    time.sleep(0.5)
facts["engine_status"] = status
check(status["state"] == "ready", f"engine ready (version {status.get('version')}, error {status.get('error')})")
if status["state"] != "ready":
    sys.exit(1)

if INSTALL_DIR:
    expected = str(Path(INSTALL_DIR) / "engine" / "python" / "python.exe").lower()
    out = subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         f"(Get-CimInstance Win32_Process -Filter \"ProcessId={status['pid']}\").CommandLine"],
        capture_output=True, text=True, timeout=60).stdout.strip()
    facts["engine_command_line"] = out
    check(expected in out.lower() and " -I -m musicallab_engine" in out,
          f"engine is the packaged runtime: {out}")

_, hw = api("GET", "/system/hardware")
facts["hardware"] = {"os": hw["os"], "cpu": hw["cpu"]["model"], "gpus": [g["name"] for g in hw["gpus"]],
                     "torch": hw["torch"], "device": hw["selected_device"]}
print("  hardware:", json.dumps(facts["hardware"], ensure_ascii=False))
check(hw["torch"]["installed"] and hw["torch"]["version"].startswith("2.14.1"), f"torch {hw['torch']['version']}")
if EXPECT_DEVICE:
    check(hw["selected_device"] == EXPECT_DEVICE, f"device {hw['selected_device']} (expected {EXPECT_DEVICE})")

_, models = api("GET", "/models")
pack = next(m for m in models if m["kind"] == "runtime")
facts["gpu_pack"] = {k: pack[k] for k in ("installed", "active", "available", "unavailable_reason")}
print("  GPU pack:", facts["gpu_pack"])
if hw["torch"]["cuda_build"]:
    check(pack["installed"] and pack["active"], "CUDA torch comes from the GPU pack (installed and active)")
elif not hw["gpus"]:
    check(not pack["available"] and pack["unavailable_reason"], f"no NVIDIA GPU: pack not offered ({pack['unavailable_reason']})")
else:
    check(True, f"GPU pack offered: {pack['available']} ({pack['unavailable_reason']})")

# -- 2. models -------------------------------------------------------------------------------------
NEEDED = ["htdemucs", "beat_this_final0", "lv_chordia"]
for model_id in NEEDED:
    m = next(m for m in models if m["id"] == model_id)
    if m["installed"]:
        check(True, f"model {model_id} installed")
        continue
    t0 = time.time()
    code, job = api("POST", f"/models/{model_id}/download")
    job = wait_job(job["id"], 1800) if code == 202 else job
    check(job["status"] == "completed", f"model {model_id} downloaded and verified in {time.time() - t0:.0f} s "
          f"({m['size_bytes'] / 2**20:.0f} MB, error {job.get('error_message')})")

# -- 3. a fresh song through every engine job ------------------------------------------------------
t0 = time.time()
code, imported = api("POST", "/imports", {"source_path": str(SONG)})
project_id = imported["project"]["id"] if code == 202 else None
job = wait_job(imported["job"]["id"], 300) if project_id else {"status": "failed", "error_message": imported}
check(job["status"] == "completed", f"import {SONG.name} in {time.time() - t0:.1f} s (error {job.get('error_message')})")
if job["status"] != "completed":
    sys.exit(1)
_, tracks = api("GET", f"/projects/{project_id}/tracks")
facts["project_id"] = project_id


def analyze(kind, model_id, timeout):
    t0 = time.time()
    code, out = api("POST", f"/projects/{project_id}/{kind}", {"model_id": model_id})
    if code >= 400:
        return None, out, time.time() - t0
    if out.get("job"):
        job = wait_job(out["job"]["id"], timeout)
        if job["status"] != "completed":
            return None, job.get("error_message"), time.time() - t0
    _, result = api("GET", f"/projects/{project_id}/{kind}")
    return result, None, time.time() - t0


beats, err, secs = analyze("beats", "beat_this_final0", 600)
facts["beats"] = beats and {"bpm": beats["bpm"], "device": beats["device"], "processing_s": beats["processing_s"]}
check(beats and abs(beats["bpm"] - BPM) < 1.0, f"beats: {beats and beats['bpm']} BPM on {beats and beats['device']} "
      f"in {secs:.1f} s (error {err})")

chords, err, secs = analyze("chords", "lv_chordia", 900)
ok_points = total = 0
if chords:
    roots = {"C": "C:maj", "G": "G:maj", "Am": "A:min", "F": "F:maj"}
    for bar, name in enumerate(PROG):
        for frac in (0.25, 0.5, 0.75):
            tt = FIRST + (bar + frac) * BAR
            seg = next((c for c in chords["chords"] if c["start"] <= tt < c["end"]), None)
            total += 1
            ok_points += bool(seg and seg["label"].split("/")[0].replace("maj7", "maj").replace("min7", "min") == roots[name])
facts["chords"] = chords and {"device": chords["device"], "processing_s": chords["processing_s"],
                              "key": chords["key"] and chords["key"]["key"], "accuracy": ok_points / max(1, total)}
check(chords and ok_points / max(1, total) >= 0.85,
      f"chords: {ok_points}/{total} points right, key {chords and chords['key'] and chords['key']['key']}, "
      f"on {chords and chords['device']} in {secs:.1f} s (error {err})")

t0 = time.time()
code, out = api("POST", f"/projects/{project_id}/separations", {"model_id": "htdemucs"})
if code < 400 and out.get("job"):
    job = wait_job(out["job"]["id"], 1800)
else:
    job = {"status": "completed" if code < 400 and out.get("separation") else "failed", "error_message": out}
_, seps = api("GET", f"/projects/{project_id}/separations")
sep = seps[0] if seps else None
facts["separation"] = sep and {"device": sep["device"], "processing_s": sep["processing_s"],
                               "stems": [s["stem_name"] for s in sep["stems"]]}
check(job["status"] == "completed" and sep and len(sep["stems"]) == 4,
      f"separation into {sep and [s['stem_name'] for s in sep['stems']]} on {sep and sep['device']} "
      f"in {time.time() - t0:.1f} s (error {job.get('error_message')})")
if EXPECT_DEVICE:
    devices = {x and x.get("device") for x in (facts["beats"], facts["chords"], facts["separation"])}
    check(devices == {EXPECT_DEVICE}, f"every job ran on {EXPECT_DEVICE}: {devices}")

track_ids = [tracks[0]["id"]] + ([s["id"] for s in sep["stems"]] if sep else [])
code, pcm = api("POST", f"/projects/{project_id}/playback", {"sample_rate": 48000, "track_ids": track_ids})
check(code == 200 and len(pcm) == len(track_ids), f"playback cache for {len(track_ids)} layers")

# -- 4. the UI -------------------------------------------------------------------------------------
if DIRECT:
    print("  UI: not driven in --direct-engine mode (see the screenshot of the installed app)")
    engine_proc.stdin.close()  # the engine exits when its stdin closes (MLAB_WATCH_STDIN)
    engine_proc.wait(timeout=60)
else:
    cdp("Page.reload")
    time.sleep(4)
    name = imported["project"]["name"]
    opened = False
    for _ in range(60):
        if click(f'[aria-label="Abrir {name}"]'):
            opened = True
            break
        time.sleep(0.5)
    ready = False
    for _ in range(120):
        ready = js("!!document.querySelector('[aria-label=\"Posição\"]') && !!document.querySelector('[aria-label=\"Reproduzir\"]:not([disabled])')")
        if ready:
            break
        time.sleep(0.5)
    check(opened and ready, f"project opens in the Music Studio from the library ({name})")
    clock0 = js("document.querySelector('[aria-label=\"Posição\"] span')?.textContent")
    click('[aria-label="Reproduzir"]')
    time.sleep(3)
    clock1 = js("document.querySelector('[aria-label=\"Posição\"] span')?.textContent")
    click('[aria-label="Pausar"]')
    facts["clock"] = [clock0, clock1]
    check(clock1 and clock1 != clock0, f"Play moves the clock: {clock0} -> {clock1}")
    cdp("Page.captureScreenshot", format="png")  # renders a frame; the image itself is not kept

passed = sum(r["ok"] for r in results)
print(f"\n{passed}/{len(results)} checks passed; results in {OUT / 'phase07_result.json'}")
save()
sys.exit(0 if passed == len(results) else 1)
