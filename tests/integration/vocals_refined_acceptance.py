""""Voz refinada" (ADR-017) acceptance in the real app: download the Mel-Band RoFormer from the
Separation screen (HT Demucs file reused, not downloaded again), separate a real song with the
button, check the 4 stems (same length as the original, exact sum, aligned with the HT Demucs
vocals), compare vocal leakage with HT Demucs, and load the stems in the Studio.

Usage (see docs/TESTING_STRATEGY.md):
  1. $env:WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS="--remote-debugging-port=9333"; npm run dev
  2. engines\\ai-engine\\.venv\\Scripts\\python.exe tests\\integration\\vocals_refined_acceptance.py --song PATH [out_dir]
Needs HT Demucs installed (Phase 03). Downloads 913 MB once if "Voz refinada" is not installed.
"""
import argparse, base64, hashlib, json, subprocess, sys, tempfile, time, urllib.request
from pathlib import Path

import numpy as np
from websockets.sync.client import connect

PORT = 9333
REPO = Path(__file__).resolve().parents[2]
# Same FFmpeg as the engine under test: MLAB_FFMPEG_DIR (e.g. the LGPL build) or the dev build.
FFMPEG = Path(__import__("os").environ.get("MLAB_FFMPEG_DIR") or REPO / "engines" / "ai-engine" / "vendor" / "ffmpeg") / "ffmpeg.exe"
ROFORMER_SHA = "87201f4d31afb5bc79993230fc49446918425574db48c01c405e44f365c7559e"
ROFORMER_SIZE = 913106900
ap = argparse.ArgumentParser()
ap.add_argument("--song", required=True)
ap.add_argument("out", nargs="?")
args = ap.parse_args()
SONG = Path(args.song)
OUT = Path(args.out) if args.out else Path(tempfile.mkdtemp(prefix="mlab-vr-"))
OUT.mkdir(parents=True, exist_ok=True)

deadline = time.time() + 180
while True:
    try:
        targets = json.load(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json", timeout=2))
        page = next(t for t in targets if t.get("type") == "page")
        break
    except Exception:
        if time.time() > deadline:
            sys.exit("no CDP target")
        time.sleep(1)

ws = connect(page["webSocketDebuggerUrl"], max_size=None)
seq = 0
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

def wait(cond_js, timeout=60, step=0.25):
    end = time.time() + timeout
    while time.time() < end:
        if js(cond_js):
            return True
        time.sleep(step)
    return False

def text_present(t):
    return f"document.body.innerText.includes({json.dumps(t)})"

def click(x, y):
    for kind in ("mousePressed", "mouseReleased"):
        cdp("Input.dispatchMouseEvent", type=kind, x=x, y=y, button="left", clickCount=1)
    time.sleep(0.15)

def center_of(expr):
    r = js(f"(() => {{ const e = {expr}; if (!e) return null; e.scrollIntoView({{block:'center'}}); const r = e.getBoundingClientRect(); return {{x:r.x+r.width/2,y:r.y+r.height/2}}; }})()")
    if r is None:
        raise RuntimeError(f"element not found: {expr}")
    return r["x"], r["y"]

def button_with_text(text, within="document"):
    return f"[...{within}.querySelectorAll('button')].find(b => b.innerText.trim() === {json.dumps(text)})"

def card(model_id):
    return f"document.querySelector('[data-model=\"{model_id}\"]')"

def click_expr(expr):
    click(*center_of(expr))

def shot(name):
    data = cdp("Page.captureScreenshot", format="png")["data"]
    (OUT / name).write_bytes(base64.b64decode(data))
    print("  screenshot:", OUT / name)

def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        while b := f.read(1 << 20):
            h.update(b)
    return h.hexdigest()

def decode(path, rate):
    raw = subprocess.run([str(FFMPEG), "-v", "error", "-nostdin", "-i", str(path), "-f", "f32le", "-ac", "2",
                          "-ar", str(rate), "-"], capture_output=True, check=True, stdin=subprocess.DEVNULL).stdout
    return np.frombuffer(raw, dtype=np.float32).reshape(-1, 2).T

DEV = "window.__mlabDev"
SEP = f"{DEV}.separation()"
STUDIO = f"{DEV}.studio()"
results = {}
def check(name, ok, detail=""):
    results[name] = bool(ok)
    print(f"[{'OK' if ok else 'FAIL'}] {name} {detail}")

check("engine connected", wait(text_present("Motor conectado"), 90))
data_dir = Path(js("window.__TAURI_INTERNALS__.invoke('engine_status').then(s => s.data_dir)"))
song_before = (sha(SONG), SONG.stat().st_mtime_ns)
print("  song:", SONG)

js(f"{DEV}.importFile({json.dumps(str(SONG))})")
check("import -> studio ready", wait(text_present("Clique para posicionar"), 120))
project_id = js(f"{STUDIO}.project.id")
P = json.dumps(project_id)

# -- 1. download from the Separation screen --------------------------------------------------------
click_expr(button_with_text("Separação"))
check("model card shown", wait(f"!!{card('vocals_refined')}", 15))
js(f"{SEP}.loadModels?.()")
models = {m["id"]: m for m in js(f"{SEP}.models")}
check("HT Demucs installed (prerequisite)", models["htdemucs"]["installed"])
demucs_file = data_dir / "models" / "demucs" / "955717e8-8726e21a.th"
demucs_stat = demucs_file.stat().st_mtime_ns
vocal_file = data_dir / "models" / "roformer" / "MelBandRoformer.ckpt"
if not models["vocals_refined"]["installed"]:
    t0 = time.time()
    click_expr(button_with_text("Baixar", card("vocals_refined")))
    seen, state = [], {}
    end = time.time() + 1800
    while time.time() < end:
        state = js(f"(() => {{ const s = {SEP}; const m = s.models.find(m => m.id === 'vocals_refined'); const j = s.downloads['vocals_refined']; return {{installed: m.installed, p: j?.progress ?? null, st: j?.status ?? null, label: j?.progress_label ?? null, err: s.modelsError}}; }})()")
        if state["p"] is not None:
            seen.append(state["p"])
        if state["installed"] or state["st"] in ("failed", "cancelled"):
            break
        time.sleep(1.0)
    check("download vocals_refined", state.get("installed") and seen == sorted(seen),
          f"({time.time() - t0:.0f}s, {len(seen)} progress reads, last={state.get('label')}, err={state.get('err')})")
else:
    print("  vocals_refined already installed")
check("RoFormer file pinned (size + SHA-256)", vocal_file.stat().st_size == ROFORMER_SIZE and sha(vocal_file) == ROFORMER_SHA)
check("HT Demucs file reused, not downloaded again", demucs_file.stat().st_mtime_ns == demucs_stat)
check("no .part files", not list((data_dir / "models").rglob("*.part")))
shot("vr_models.png")

# -- 2. reference: HT Demucs separation of the same song (cache if available) ------------------------
js(f"(async () => {{ await {SEP}.separate({P}, 'htdemucs'); }})()")
check("htdemucs separation", wait(f"({SEP}.separations[{P}] ?? []).some(s => s.model_id === 'htdemucs')", 600, 0.5))

# -- 3. "Voz refinada" with the screen's own controls -------------------------------------------------
js(f"""(() => {{
  const sel = [...document.querySelectorAll('select')].find(s => [...s.options].some(o => o.value === 'vocals_refined'));
  const set = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value').set;
  set.call(sel, 'vocals_refined'); sel.dispatchEvent(new Event('change', {{bubbles: true}}));
}})()""")
time.sleep(0.3)
t0 = time.time()
click_expr(button_with_text("Separar"))
labels, progress, job = [], [], None
end = time.time() + 1800
while time.time() < end:
    job = js(f"{SEP}.job")
    if job and job.get("type", "separate_stems") and js(f"{SEP}.jobModelId") == "vocals_refined":
        progress.append(job["progress"] or 0)
        if job["progress_label"] and (not labels or labels[-1] != job["progress_label"]):
            labels.append(job["progress_label"])
        if job["status"] in ("completed", "failed", "cancelled"):
            break
    time.sleep(0.2)
elapsed = time.time() - t0
print("  labels:", labels[:2], "...", labels[-3:], f"({len(labels)} distinct)")
check("separation vocals_refined completed", job and job["status"] == "completed", f"({elapsed:.1f}s) err={js(f'{SEP}.error')}")
seps = js(f"{SEP}.separations[{P}]")
refined = next(s for s in seps if s["model_id"] == "vocals_refined")
reference = next(s for s in seps if s["model_id"] == "htdemucs")
fresh = refined["device"] != "cache"
if fresh:
    check("progress: vocal chunks then instrument segments, monotonic",
          any("Separando a voz" in l for l in labels) and any("instrumentos" in l for l in labels) and progress == sorted(progress),
          f"{sum('voz' in l for l in labels)} vocal / {sum('instrumentos' in l for l in labels)} instrument labels")
    check("ran on GPU", refined["device"] == "cuda", f"device={refined['device']} {refined['processing_s']}s")
else:
    print("[SKIP] progress / GPU (stems copied from an earlier separation of the same song)")
check("4 stems in order", [s["stem_name"] for s in refined["stems"]] == ["drums", "bass", "other", "vocals"])
check("params recorded", refined["params"].get("pipeline") == "vocals_refined" and "roformer" in refined["params"], json.dumps(refined["params"]))
shot("vr_separated.png")

# -- 4. signal checks ----------------------------------------------------------------------------------
rate = refined["stems"][0]["sample_rate"]
original = decode(SONG, rate)
stems = {s["stem_name"]: decode(data_dir / s["relative_path"], rate) for s in refined["stems"]}
ref_vocals = decode(data_dir / next(s for s in reference["stems"] if s["stem_name"] == "vocals")["relative_path"], rate)
n = original.shape[1]
check("same length as the original (±1 sample)", all(abs(a.shape[1] - n) <= 1 for a in stems.values()),
      str({k: a.shape[1] - n for k, a in stems.items()}))
m = min([n, *(a.shape[1] for a in stems.values()), ref_vocals.shape[1]])
total = sum(a[:, :m] for a in stems.values()) / refined["output_gain"]
resid = np.sqrt(((total - original[:, :m]) ** 2).mean()) / np.sqrt((original[:, :m] ** 2).mean())
check("stems sum back to the original", resid < 0.05, f"(relative RMS residual {resid:.4f}; HT Demucs alone was 0.052 in F03)")

voc = stems["vocals"][:, :m].mean(0) / refined["output_gain"]
ref = ref_vocals[:, :m].mean(0) / reference["output_gain"]
seg = slice(m // 3, m // 3 + 20 * rate)
a, b = voc[seg], ref[seg]
lags = range(-2000, 2001)
corr = [float(np.dot(a[max(0, l):len(a) + min(0, l)], b[max(0, -l):len(b) - max(0, l)])) for l in lags]
best = list(lags)[int(np.argmax(corr))]
check("aligned with the HT Demucs vocals (lag 0)", best == 0, f"lag={best}")

def frame_db(x, size):
    usable = len(x) // size * size
    r = np.sqrt((x[:usable].reshape(-1, size) ** 2).mean(1) + 1e-12)
    return 20 * np.log10(r)

size = rate // 10
f_ref, f_voc = frame_db(ref, size), frame_db(voc, size)
mix_db = frame_db(original[:, :m].mean(0), size)
# Frames where HT Demucs itself hears no voice (its vocal stem 35 dB under the mix): what the vocal
# stem still carries there is leakage from instruments.
quiet = (f_ref < mix_db - 35) & (mix_db > -40)
leak_ref = float(np.mean(f_ref[quiet] - mix_db[quiet])) if quiet.any() else float("nan")
leak_voc = float(np.mean(f_voc[quiet] - mix_db[quiet])) if quiet.any() else float("nan")
print(f"  leakage in {int(quiet.sum())} instrumental frames (vocal stem vs mix): HT Demucs {leak_ref:.1f} dB, Voz refinada {leak_voc:.1f} dB")
print(f"  vocal stem level overall: HT Demucs {np.percentile(f_ref, 50):.1f} dB, Voz refinada {np.percentile(f_voc, 50):.1f} dB (median frame)")
check("original untouched", (sha(SONG), SONG.stat().st_mtime_ns) == song_before)

# -- 5. Studio loads and plays the refined stems --------------------------------------------------------
js(f"{DEV}.nav().openProject({P})")
check("Studio loads the refined stems", wait(f"{STUDIO}.stemsStatus === 'ready' && {STUDIO}.separation?.id === {json.dumps(refined['id'])}", 90),
      f"(separation shown: {js(f'{STUDIO}.separation?.model_id')})")
check("4 stem lanes", wait("document.querySelectorAll('[data-lane]').length === 4", 10))
shot("vr_studio.png")

print()
failed = [k for k, v in results.items() if not v]
print(f"{len(results) - len(failed)}/{len(results)} checks passed")
if failed:
    print("FAILED:", failed)
    sys.exit(1)
