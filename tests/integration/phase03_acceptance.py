"""Phase 03 acceptance in the real app: download models, separate a song into stems on the GPU,
check progress/cancel/cache, then load the stems in the Studio and verify they are aligned with
the original (same length, cross-correlation lag, residual of their sum) and play in sync.

Drives the Tauri WebView through the dev-only CDP port with trusted input events.

Usage (see docs/TESTING_STRATEGY.md):
  1. $env:WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS="--remote-debugging-port=9333"; npm run dev
  2. engines\\ai-engine\\.venv\\Scripts\\python.exe tests\\integration\\phase03_acceptance.py [--song PATH] [out_dir]
Without --song a synthetic 30 s MP3 is generated. Downloads the three Demucs models (~453 MB) if
they are not installed yet. Screenshots go to out_dir (default: a temp folder).
"""
import argparse, base64, hashlib, json, subprocess, sys, tempfile, time, urllib.request
from pathlib import Path
from websockets.sync.client import connect

PORT = 9333
REPO = Path(__file__).resolve().parents[2]
# Same FFmpeg as the engine under test: MLAB_FFMPEG_DIR (e.g. the LGPL build) or the dev build.
FFMPEG = Path(__import__("os").environ.get("MLAB_FFMPEG_DIR") or REPO / "engines" / "ai-engine" / "vendor" / "ffmpeg") / "ffmpeg.exe"
ap = argparse.ArgumentParser()
ap.add_argument("--song")
ap.add_argument("out", nargs="?")
args = ap.parse_args()
OUT = Path(args.out) if args.out else Path(tempfile.mkdtemp(prefix="mlab-p03-"))
OUT.mkdir(parents=True, exist_ok=True)

SEED = int(time.time()) % 100000  # new file (new SHA-256) per run, so the cache does not answer
LONG = OUT / f"Musica Longa {SEED}.mp3"
if args.song:
    SONG = Path(args.song)
else:
    SONG = OUT / f"Musica Sintetica {SEED}.mp3"
    if not SONG.exists():
        # Kick + hi-hat noise, bass line, chord pad and a vibrato "voice" with harmonics.
        kick = "0.9*sin(2*PI*(50+80*exp(-30*mod(t\\,0.5)))*t)*exp(-9*mod(t\\,0.5))"
        hat = "0.15*(random(0)*2-1)*exp(-40*mod(t+0.25\\,0.5))"
        tag = f"0.002*sin(2*PI*{1000 + SEED % 997}*t)"  # makes each run's file unique
        bass = "0.35*sin(2*PI*(55*(1+0.5*(mod(floor(t/2)\\,2))))*t)"
        pad = "0.08*(sin(2*PI*220*t)+sin(2*PI*277.18*t)+sin(2*PI*329.63*t))"
        f0 = "(330+30*sin(2*PI*5*t))"
        voice = f"0.2*(sin(2*PI*{f0}*t)+0.5*sin(4*PI*{f0}*t)+0.25*sin(6*PI*{f0}*t))*(0.5+0.5*sin(2*PI*0.25*t))"
        mix = f"{kick}+{hat}+{bass}+{pad}+{voice}+{tag}"
        subprocess.run([str(FFMPEG), "-v", "error", "-nostdin", "-y", "-f", "lavfi", "-i",
                        f"aevalsrc=0.5*({mix})|0.5*({mix}):s=44100:d=30",
                        "-c:a", "libmp3lame", "-b:a", "192k", str(SONG)],
                       check=True, stdin=subprocess.DEVNULL)
# 3 min version for the cancel test (enough segments to cancel mid-way on a fast GPU).
subprocess.run([str(FFMPEG), "-v", "error", "-nostdin", "-y", "-stream_loop", "5", "-i", str(SONG),
                "-t", "180", "-c:a", "libmp3lame", "-b:a", "192k", str(LONG)], check=True, stdin=subprocess.DEVNULL)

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
    return hashlib.sha256(p.read_bytes()).hexdigest()

SEP = "window.__mlabDev.separation()"
STUDIO = "window.__mlabDev.studio()"
results = {}
def check(name, ok, detail=""):
    results[name] = bool(ok)
    print(f"[{'OK' if ok else 'FAIL'}] {name} {detail}")

check("engine connected", wait(text_present("Motor conectado"), 90))
check("dev seam present", wait("!!window.__mlabDev && !!window.__mlabDev.separation", 10))
data_dir = Path(js("window.__TAURI_INTERNALS__.invoke('engine_status').then(s => s.data_dir)"))
print("  data_dir:", data_dir)
print("  song:", SONG)

# -- 1. import -----------------------------------------------------------------------------------
before = (sha(SONG), SONG.stat().st_mtime_ns)
js(f"window.__mlabDev.importFile({json.dumps(str(SONG))})")
check("import -> studio ready", wait(text_present("Clique para posicionar"), 120))
project_id = js(f"{STUDIO}.project.id")
check("stems panel offers separation", wait(text_present("Esta música ainda não foi separada."), 10))

# -- 2. models ------------------------------------------------------------------------------------
click_expr(button_with_text("Separação"))
check("separation screen lists the Demucs models", wait(
    "['htdemucs','htdemucs_ft','htdemucs_6s'].every(id => document.querySelector(`[data-model=\"${id}\"]`))", 15))
models = {m["id"]: m for m in js(f"{SEP}.models")}
shot("p03_models.png")

if not models["htdemucs_6s"]["installed"]:
    click_expr(button_with_text("Baixar", card("htdemucs_6s")))
    started = wait(f"({SEP}.downloads['htdemucs_6s']?.progress ?? 0) > 0.05", 120, 0.1)
    click_expr(button_with_text("Cancelar", card("htdemucs_6s")))
    cancelled = wait(f"{SEP}.downloads['htdemucs_6s']?.status === 'cancelled'", 30)
    leftovers = list((data_dir / "models" / "demucs").glob("5c90dfd2*")) if (data_dir / "models" / "demucs").exists() else []
    check("download cancel leaves no file", started and cancelled and not leftovers, f"{leftovers}")

progress_seen: dict[str, list[float]] = {}
for model_id in ("htdemucs", "htdemucs_ft", "htdemucs_6s"):
    if js(f"{SEP}.models.find(m => m.id === '{model_id}').installed"):
        print(f"  {model_id} already installed")
        continue
    t0 = time.time()
    click_expr(button_with_text("Baixar", card(model_id)))
    seen = []
    end = time.time() + 900
    while time.time() < end:
        state = js(f"(() => {{ const s = {SEP}; const m = s.models.find(m => m.id === '{model_id}'); const j = s.downloads['{model_id}']; return {{installed: m.installed, p: j?.progress ?? null, st: j?.status ?? null, err: s.modelsError}}; }})()")
        if state["p"] is not None:
            seen.append(state["p"])
        if state["installed"] or state["st"] in ("failed", "cancelled"):
            break
        time.sleep(0.5)
    progress_seen[model_id] = seen
    ok = js(f"{SEP}.models.find(m => m.id === '{model_id}').installed")
    check(f"download {model_id}", ok and seen == sorted(seen), f"({time.time() - t0:.0f}s, {len(seen)} progress reads, err={state['err']})")
for f in sorted((data_dir / "models" / "demucs").glob("*")):
    print("  model file:", f.name, f.stat().st_size)
check("no .part files", not list((data_dir / "models").rglob("*.part")))

# -- 3. separate with the button (htdemucs) ------------------------------------------------------------
js(f"{SEP}.loadSeparations({json.dumps(project_id)})")
time.sleep(0.5)
existing = len(js(f"{SEP}.separations[{json.dumps(project_id)}] ?? []"))
t0 = time.time()
click_expr(button_with_text("Separar"))
labels, progress = [], []
end = time.time() + 600
while time.time() < end:
    job = js(f"{SEP}.job")
    if job:
        progress.append(job["progress"] or 0)
        if job["progress_label"] and (not labels or labels[-1] != job["progress_label"]):
            labels.append(job["progress_label"])
        if job["status"] in ("completed", "failed", "cancelled"):
            break
    time.sleep(0.1)
elapsed = time.time() - t0
print("  labels:", labels[:3], "...", labels[-3:], f"({len(labels)} distinct)")
check("separation htdemucs completed", job and job["status"] == "completed", f"({elapsed:.1f}s) err={js(f'{SEP}.error')}")
seps = js(f"{SEP}.separations[{json.dumps(project_id)}]")
first = seps[0]
# A song already separated in another project is served by copying those stems (device "cache"): no
# segments run and no GPU is used, so those two checks only apply to a fresh separation.
from_cache = first["device"] == "cache"
def skip(name, why):
    print(f"[SKIP] {name} ({why})")
if from_cache:
    skip("progress per segment", "stems copied from an earlier separation of the same song")
else:
    check("progress per segment", any("segmento" in l for l in labels) and progress == sorted(progress),
          f"{sum('segmento' in l for l in labels)} segment labels")
check("4 stems recorded", len(seps) == existing + 1 and [s["stem_name"] for s in first["stems"]] == ["drums", "bass", "other", "vocals"],
      f"device={first['device']} {first['processing_s']}s gain={first['output_gain']:.3f}")
if from_cache:
    skip("ran on GPU", "stems copied from an earlier separation of the same song")
else:
    check("ran on GPU", first["device"] == "cuda")
stems_dir = data_dir / first["stems"][0]["relative_path"].rsplit("/", 1)[0]
print("  stems dir:", stems_dir)
for s in first["stems"]:
    p = data_dir / s["relative_path"]
    print(f"   {s['stem_name']:7s} {s['sample_rate']} Hz {s['channels']} ch {s['duration_s']:.3f}s {p.stat().st_size} B")
shot("p03_separated.png")

# -- 4. cache: same model again answers without a job ------------------------------------------------
t0 = time.time()
click_expr(button_with_text("Separar"))
time.sleep(1.0)
seps2 = js(f"{SEP}.separations[{json.dumps(project_id)}]")
check("cache hit (no new separation, no job)", len(seps2) == len(seps) and js(f"{SEP}.job") is None, f"({time.time() - t0:.1f}s)")

# -- 5. cancel a separation in progress (htdemucs_ft on the 3 min song) ------------------------------------
js(f"window.__mlabDev.importFile({json.dumps(str(LONG))})")
wait(f"{STUDIO}.project && {STUDIO}.project.id !== {json.dumps(project_id)} && {STUDIO}.status === 'ready'", 120)
long_id = js(f"{STUDIO}.project.id")
click_expr(button_with_text("Separação"))
js(f"void {SEP}.separate({json.dumps(long_id)}, 'htdemucs_ft')")  # do not await the promise
reached = wait(f"({SEP}.job?.progress_label ?? '').includes('segmento 3 ')", 120, 0.05)
click_expr(button_with_text("Cancelar"))
cancelled = wait(f"{SEP}.job?.status === 'cancelled'", 60, 0.1)
at = js(f"{SEP}.job?.progress")
long_dir = data_dir / "projects" / long_id
staging = long_dir / ".staging"
check("separation cancel", reached and cancelled and not (long_dir / "stems").exists()
      and not (staging.exists() and any(staging.iterdir())) and js(f"{SEP}.separations[{json.dumps(long_id)}]") == [],
      f"at progress {at}")
shot("p03_cancelled.png")
js(f"{SEP}.dismissError()")
# Back to the first song for the rest.
js(f"window.__mlabDev.nav().openProject({json.dumps(project_id)})")
wait(f"{STUDIO}.project?.id === {json.dumps(project_id)} && {STUDIO}.stemsStatus === 'ready'", 60)
click_expr(button_with_text("Separação"))

# -- 6. 6-stem model, then the Studio ---------------------------------------------------------------------
t0 = time.time()
js(f"void {SEP}.separate({json.dumps(project_id)}, 'htdemucs_6s')")
wait(f"['completed','failed','cancelled'].includes({SEP}.job?.status)", 600, 0.2)
check("separation htdemucs_6s completed", js(f"{SEP}.job.status") == "completed", f"({time.time() - t0:.1f}s)")

click_expr(button_with_text("Music Studio"))
check("studio loads stems", wait(f"{STUDIO}.stemsStatus === 'ready'", 60))
names = js("window.__mlabDev.engine.layerNames")
check("6 stem layers + original", names == ["original", "drums", "bass", "other", "vocals", "guitar", "piano"], f"{names}")
# The engine plays the PCM cache in blocks (ADR-019): read the first 25 s of each layer from it.
align = js("""(async () => {
  const e = window.__mlabDev.engine, s = window.__mlabDev.studio();
  const stems = e.layerNames.filter(n => n !== 'original');
  const gain = s.separation.output_gain; const sr = e.sampleRate; const frames = e.layerFrames('original');
  const lengths = stems.map(n2 => e.layerFrames(n2));
  const span = Math.min(frames / sr, 25);
  const [o] = await e.readLayer('original', 0, span); const n = o.length;
  const sum = new Float32Array(n);
  for (const name of stems) { const [d] = await e.readLayer(name, 0, span); for (let i = 0; i < n; i++) sum[i] += d[i] / gain; }
  const a = Math.floor(5 * sr), len = Math.floor(0.5 * sr), maxLag = 2000;
  let best = -Infinity, bestLag = 0;
  for (let lag = -maxLag; lag <= maxLag; lag++) {
    let acc = 0; for (let i = 0; i < len; i++) acc += o[a + i] * sum[a + i + lag];
    if (acc > best) { best = acc; bestLag = lag; }
  }
  let r = 0, p = 0; const b = Math.floor(2 * sr), c = Math.min(n, Math.floor(25 * sr));
  for (let i = b; i < c; i++) { const d = sum[i] - o[i]; r += d * d; p += o[i] * o[i]; }
  return { sr, n: frames, lengths, bestLag, residual: Math.sqrt(r / p) };
})()""")
print("  alignment:", align)
check("stems have the original's length", all(abs(l - align["n"]) <= 1 for l in align["lengths"]), f"{align['n']} vs {align['lengths']}")
check("stems aligned with original (xcorr lag 0)", align["bestLag"] == 0, f"lag={align['bestLag']} samples @ {align['sr']} Hz")
check("sum of stems ~ original", align["residual"] < 0.35, f"residual RMS ratio={align['residual']:.3f}")

def peak_while(seconds):
    end, peak = time.time() + seconds, 0.0
    while time.time() < end:
        peak = max(peak, js("window.__mlabDev.engine.measurePeak()") or 0.0)
        time.sleep(0.05)
    return peak

# Real songs can open with silence and bring the voice in late: start playback where the vocal stem is
# loudest (5 s windows), so every listening mode below is measured over actual signal.
start_at = js("""(async () => {
  const e = window.__mlabDev.engine; const sr = e.sampleRate;
  const [d] = await e.readLayer('vocals', 0, e.layerFrames('vocals') / sr); const w = 5 * sr;
  let best = 0, bestAt = 0;
  for (let s = 0; s + w < d.length; s += w) { let e = 0; for (let i = s; i < s + w; i += 16) e += d[i] * d[i]; if (e > best) { best = e; bestAt = s; } }
  return bestAt / sr;
})()""")
js(f"window.__mlabDev.engine.seek({start_at})")
print(f"  playback starts at {start_at:.1f}s (loudest vocal window)")
click_expr("document.querySelector('button[aria-label=\"Reproduzir\"]')")
time.sleep(0.3)
p0 = js("window.__mlabDev.engine.position")
lvl_stems = peak_while(1.5)
click_expr("document.querySelector('button[aria-label=\"Solo Voz\"]')")
lvl_vocals = peak_while(1.5)
levels_solo = {n: js(f"window.__mlabDev.engine.layerLevel('{n}')") for n in names}
click_expr("[...document.querySelectorAll('[role=radio]')].find(b => b.innerText.includes('Original'))")
lvl_orig = peak_while(1.5)
p1 = js("window.__mlabDev.engine.position")
shot("p03_studio_stems.png")
click_expr("document.querySelector('button[aria-label=\"Pausar\"]')")
print("  solo levels:", levels_solo)
check("stems audible", lvl_stems > 0.02, f"peak={lvl_stems:.3f}")
check("solo vocals only vocals", lvl_vocals > 0.005 and all((v or 0) == 0 for k, v in levels_solo.items() if k != "vocals"), f"peak={lvl_vocals:.3f}")
check("original audible", lvl_orig > 0.02, f"peak={lvl_orig:.3f}")
check("position advanced without restarts", 4.0 < p1 - p0 < 5.5, f"{p0:.2f}->{p1:.2f}")
check("original file untouched", (sha(SONG), SONG.stat().st_mtime_ns) == before)

ws.close()
failed = [k for k, v in results.items() if not v]
print(f"\n{len(results) - len(failed)}/{len(results)} checks passed")
sys.exit(1 if failed else 0)
