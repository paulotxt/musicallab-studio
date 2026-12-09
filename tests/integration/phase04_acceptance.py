"""Phase 04 acceptance in the real app: the user controls each instrument independently while the
song plays. Imports a real song, separates it with htdemucs (from the stems cache when the same song
was separated before), loops a 4 s passage where the voice is loudest and, during playback, drives
the mixer with trusted mouse/keyboard input:

  mute, several solos, mute over solo, fader (−12 dB ≈ ×0.251 on the channel meter), pan (hard
  left → right channel silent), master fader, clip indicator latched, reset; every change without
  restarting the audio sources (the play anchor stays the same); then the mix survives closing and
  reopening the project, and the reset is saved too.

Channel levels are read from the app's own meters (AnalyserNode after fader and pan), measured over
exactly one loop pass so every condition hears the same audio.

Usage (see docs/TESTING_STRATEGY.md):
  1. $env:WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS="--remote-debugging-port=9333"; npm run dev
  2. engines\\ai-engine\\.venv\\Scripts\\python.exe tests\\integration\\phase04_acceptance.py --song PATH [out_dir]
The htdemucs model must be installed (Phase 03).
"""
import argparse, base64, hashlib, json, subprocess, sys, tempfile, time, urllib.request
from pathlib import Path
from websockets.sync.client import connect

PORT = 9333
ap = argparse.ArgumentParser()
ap.add_argument("--song", required=True)
ap.add_argument("out", nargs="?")
args = ap.parse_args()
OUT = Path(args.out) if args.out else Path(tempfile.mkdtemp(prefix="mlab-p04-"))
OUT.mkdir(parents=True, exist_ok=True)
SONG = Path(args.song)
LOOP_S = 4.0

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

def mouse(x, y, count=1):
    for kind in ("mousePressed", "mouseReleased"):
        cdp("Input.dispatchMouseEvent", type=kind, x=x, y=y, button="left", clickCount=count)

def center_of(expr):
    r = js(f"(() => {{ const e = {expr}; if (!e) return null; e.scrollIntoView({{block:'nearest'}}); const r = e.getBoundingClientRect(); return {{x:r.x+r.width/2,y:r.y+r.height/2}}; }})()")
    if r is None:
        raise RuntimeError(f"element not found: {expr}")
    return r["x"], r["y"]

def by_label(label):
    return f"document.querySelector({json.dumps(f'[aria-label=\"{label}\"]')})"

def click(label):
    mouse(*center_of(by_label(label)))
    time.sleep(0.15)

def double_click(label):
    x, y = center_of(by_label(label))
    mouse(x, y, 1)
    mouse(x, y, 2)
    time.sleep(0.15)

KEYS = {"ArrowDown": ("ArrowDown", 40), "ArrowUp": ("ArrowUp", 38), "Home": ("Home", 36), "End": ("End", 35)}
def keys(label, key, times=1):
    """Focus a control (no click: a click on a slider would move it) and press a key with trusted events."""
    js(f"{by_label(label)}.focus()")
    code, vk = KEYS[key]
    for _ in range(times):
        for kind in ("rawKeyDown", "keyUp"):
            cdp("Input.dispatchKeyEvent", type=kind, key=key, code=code, windowsVirtualKeyCode=vk)
    time.sleep(0.15)

def button_with_text(text):
    return f"[...document.querySelectorAll('button')].find(b => b.innerText.trim() === {json.dumps(text)})"

def shot(name):
    data = cdp("Page.captureScreenshot", format="png")["data"]
    (OUT / name).write_bytes(base64.b64decode(data))
    print("  screenshot:", OUT / name)

def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

DEV = "window.__mlabDev"
STUDIO = f"{DEV}.studio()"
ENGINE = f"{DEV}.engine"
results = {}
def check(name, ok, detail=""):
    results[name] = bool(ok)
    print(f"[{'OK' if ok else 'FAIL'}] {name} {detail}")

def measure(seconds=LOOP_S):
    """Max peak per meter (stems + master), polled every 5 ms inside the page for `seconds`."""
    return js(f"""(async () => {{
      const e = {ENGINE}; const names = [...e.layerNames.filter(n => n !== 'original'), 'master'];
      const peak = Object.fromEntries(names.map(n => [n, {{left: 0, right: 0}}]));
      const end = performance.now() + {seconds * 1000};
      while (performance.now() < end) {{
        for (const n of names) {{ const m = e.meter(n); if (m) {{ peak[n].left = Math.max(peak[n].left, m.left); peak[n].right = Math.max(peak[n].right, m.right); }} }}
        await new Promise(r => setTimeout(r, 5));
      }}
      return peak;
    }})()""")

def level(m, name):
    return max(m[name]["left"], m[name]["right"])

def settle():
    time.sleep(0.12)  # gain/pan ramps use a 5 ms time constant

def mix_of(name):
    return js(f"{STUDIO}.mix[{json.dumps(name)}]")

def webview_private_mb():
    """Private memory of the app's WebView2 processes (its user data folder is under the app id)."""
    cmd = ("Get-CimInstance Win32_Process -Filter \"Name='msedgewebview2.exe'\" | "
           "Where-Object { $_.CommandLine -like '*com.musicallab.studio*' } | "
           "ForEach-Object { (Get-Process -Id $_.ProcessId -ErrorAction SilentlyContinue).PrivateMemorySize64 } | "
           "Measure-Object -Sum | ForEach-Object { $_.Sum }")
    out = subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True, text=True).stdout.strip()
    return round(int(out or 0) / 2**20)

check("engine connected", wait(text_present("Motor conectado"), 90))
check("dev seam present", wait(f"!!window.__mlabDev && !!{DEV}.clips", 10))
print("  song:", SONG)
before = (sha(SONG), SONG.stat().st_mtime_ns)

# -- setup: import, separate (cache if available), open the Studio --------------------------------
mem_idle = webview_private_mb()
js(f"{DEV}.importFile({json.dumps(str(SONG))})")
check("import -> studio ready", wait(text_present("Clique para posicionar"), 120))
project_id = js(f"{STUDIO}.project.id")
js(f"void {DEV}.separation().separate({json.dumps(project_id)}, 'htdemucs')")
check("separation htdemucs completed", wait(f"{DEV}.separation().job?.status === 'completed'", 300, 0.3))
# The app loads the new stems itself when the job completes (separationStore); wait for that load.
wait(f"({DEV}.separation().separations[{json.dumps(project_id)}] ?? []).length > 0", 30)
sep_id = js(f"{DEV}.separation().separations[{json.dumps(project_id)}][0].id")
check("stems loaded", wait(f"{STUDIO}.stemsStatus === 'ready' && {STUDIO}.separation?.id === {json.dumps(sep_id)} && {ENGINE}.layerNames.length === 5", 60))
time.sleep(1.0)
check("mixer shows 4 stem strips + master", js("document.querySelectorAll('[data-strip]').length") == 5,
      str(js("[...document.querySelectorAll('[data-strip]')].map(e => e.dataset.strip)")))
mem_loaded = webview_private_mb()
# PCM held by the engine (ADR-019: blocks around the play position, not whole layers).
pcm_mb = js(f"(() => {{ const m = {ENGINE}.memory; return (m.playerBytes + m.stretchBytes) / 2**20; }})()")
print(f"  memory: PCM held {pcm_mb:.0f} MB (original + 4 stems); WebView2 private {mem_idle} -> {mem_loaded} MB")

start_at = js(f"""(async () => {{
  const e = {ENGINE}; const sr = e.sampleRate;
  const [d] = await e.readLayer('vocals', 0, e.layerFrames('vocals') / sr); const w = 5 * sr;
  let best = 0, bestAt = 0;
  for (let s = 0; s + w < d.length; s += w) {{ let e = 0; for (let i = s; i < s + w; i += 16) e += d[i] * d[i]; if (e > best) {{ best = e; bestAt = s; }} }}
  return bestAt / sr;
}})()""")
# Same path as selecting a region on the waveform and pressing L.
js(f"{STUDIO}.setSelection({{start: {start_at}, end: {start_at + LOOP_S}}})")
js(f"{STUDIO}.toggleLoop()")
check("loop on", js(f"{STUDIO}.loopOn") and js(f"{ENGINE}.loop?.start") == start_at)
js(f"{ENGINE}.setVolume(0.5)")  # the master fader is checked later
print(f"  loop {start_at:.1f}-{start_at + LOOP_S:.1f}s (loudest vocal window)")

click("Reproduzir")
check("playing", wait(f"{ENGINE}.playing", 5))
time.sleep(0.3)
anchor = js(f"{ENGINE}.anchorClock")
STEMS = ["drums", "bass", "other", "vocals"]

# -- 1. baseline ---------------------------------------------------------------------------------
base = measure()
print("  baseline:", {k: round(level(base, k), 3) for k in base})
check("every stem meter shows signal", all(level(base, s) > 0.01 for s in STEMS))

# -- 2. mute ---------------------------------------------------------------------------------------
click("Mudo Bateria")
settle()
m = measure()
check("mute: drums silent, others play", level(m, "drums") < 1e-4 and all(level(m, s) > 0.01 for s in STEMS if s != "drums"),
      f"drums={level(m, 'drums'):.5f}")
click("Mudo Outros")
settle()
m = measure(1.0)
check("mute several: drums+other silent", level(m, "drums") < 1e-4 and level(m, "other") < 1e-4 and level(m, "vocals") > 0.01)
click("Mudo Bateria")
click("Mudo Outros")

# -- 3. several solos, mute wins over solo ----------------------------------------------------------
click("Solo Voz")
click("Solo Baixo")
settle()
m = measure()
check("solo voz+baixo: only those two play",
      level(m, "vocals") > 0.01 and level(m, "bass") > 0.01 and level(m, "drums") < 1e-4 and level(m, "other") < 1e-4,
      str({s: round(level(m, s), 4) for s in STEMS}))
click("Mudo Baixo")
settle()
m = measure(1.0)
check("mute wins over solo", level(m, "bass") < 1e-4 and level(m, "vocals") > 0.01 and level(m, "drums") < 1e-4)
click("Mudo Baixo")
click("Solo Voz")
click("Solo Baixo")
settle()
check("solos cleared", js(f"Object.values({STUDIO}.mix).every(c => !c.soloed && !c.muted)"))

# -- 4. fader: −12 dB with the keyboard ----------------------------------------------------------
keys("Volume Voz", "ArrowDown", 24)
settle()
check("fader readout −12 dB", mix_of("vocals")["gainDb"] == -12
      and js("document.querySelector('[data-strip=vocals] [data-readout=gain]').innerText") == "−12.0 dB")
m = measure()
ratio = level(m, "vocals") / level(base, "vocals")
check("fader −12 dB scales the channel by ×0.251", 0.235 < ratio < 0.268, f"ratio={ratio:.4f} (expected 0.2512)")
check("other channels unchanged by the vocals fader",
      all(abs(level(m, s) / level(base, s) - 1) < 0.02 for s in ("drums", "bass", "other")))
double_click("Volume Voz")
check("double click returns the fader to 0 dB", mix_of("vocals")["gainDb"] == 0)

# -- 5. pan ----------------------------------------------------------------------------------------
keys("Pan Voz", "Home")
settle()
m = measure()
check("pan hard left: vocals right channel silent", mix_of("vocals")["pan"] == -1 and m["vocals"]["right"] < 1e-4 and m["vocals"]["left"] > 0.01,
      f"L={m['vocals']['left']:.3f} R={m['vocals']['right']:.6f}")
check("pan readout L100", js("document.querySelector('[data-strip=vocals] [data-readout=pan]').innerText") == "L100")
double_click("Pan Voz")
check("double click centres the pan", mix_of("vocals")["pan"] == 0)

# -- 6. master fader and clipping ------------------------------------------------------------------
keys("Volume Master", "End")
check("master fader to 0 dB sets the app volume to 1", js(f"{ENGINE}.volume") == 1)
js(f"{DEV}.clips()")  # (no reset needed: nothing above 0 dBFS so far at volume 0.5)
for s in ("Voz", "Bateria", "Baixo", "Outros"):
    keys(f"Volume {s}", "End")
settle()
measure()
clips = js(f"{DEV}.clips()")
led = js("document.querySelector('[data-meter-clip=master]').dataset.clip")
check("all faders at +6 dB: master clip indicator latched", clips.get("master") is True and led == "true", f"{clips}")
shot("p04_mixer_clip.png")
mouse(*center_of(button_with_text("Resetar mixer")))
time.sleep(0.6)
check("reset: every channel neutral", js(f"Object.values({STUDIO}.mix).every(c => c.gainDb === 0 && c.pan === 0 && !c.muted && !c.soloed)"))
check("reset clears the clip indicators", js(f"Object.keys({DEV}.clips()).length") == 0)

# -- 7. no restarts, still in sync -----------------------------------------------------------------
check("still playing, sources never restarted", js(f"{ENGINE}.playing") and js(f"{ENGINE}.anchorClock") == anchor,
      f"anchor {anchor:.3f} -> {js(f'{ENGINE}.anchorClock'):.3f}")
pos = js(f"{ENGINE}.position")
check("position inside the loop", start_at - 0.01 <= pos <= start_at + LOOP_S + 0.01, f"{pos:.2f}")

# -- 8. original vs stems ----------------------------------------------------------------------------
mouse(*center_of("[...document.querySelectorAll('[role=radio]')].find(b => b.innerText.includes('Original'))"))
settle()
m = measure(1.0)
check("listening to the original: stems silent, original plays",
      all(level(m, s) < 1e-4 for s in STEMS) and level(m, "master") > 0.01 and js(f"{ENGINE}.layerLevel('original')") == 1)
click("Mudo Baixo")  # touching a channel switches back to the stems
settle()
check("touching a channel switches back to the stems", js(f"{STUDIO}.listen") == "stems" and js(f"{ENGINE}.layerLevel('original')") == 0)
click("Mudo Baixo")
click("Pausar")
shot("p04_mixer.png")

# -- 9. persistence -------------------------------------------------------------------------------------
keys("Volume Voz", "ArrowDown", 12)   # −6 dB
keys("Pan Baixo", "ArrowDown", 30)    # L30
click("Mudo Bateria")
click("Solo Outros")
time.sleep(0.8)  # saves are debounced (300 ms)
wanted = {s: mix_of(s) for s in STEMS}
mouse(*center_of(button_with_text("Fechar")))
check("project closed", wait(f"{STUDIO}.project === null", 10))
js(f"{DEV}.nav().openProject({json.dumps(project_id)})")
check("reopened with stems", wait(f"{STUDIO}.project?.id === {json.dumps(project_id)} && {STUDIO}.stemsStatus === 'ready'", 60))
got = {s: mix_of(s) for s in STEMS}
check("mix restored after reopening", got == wanted,
      f"vocals={got['vocals']} bass={got['bass']} drums.muted={got['drums']['muted']} other.soloed={got['other']['soloed']}")
check("restored mix reaches the audio graph",
      abs(js(f"{ENGINE}.layerPan('bass')") + 0.3) < 1e-9 and js(f"{ENGINE}.layerLevel('drums')") == 0 and js(f"{ENGINE}.layerLevel('vocals')") == 0)
mouse(*center_of(button_with_text("Resetar mixer")))
time.sleep(0.6)
js(f"{DEV}.nav().closeProject()")
wait(f"{STUDIO}.project === null", 10)
js(f"{DEV}.nav().openProject({json.dumps(project_id)})")
wait(f"{STUDIO}.project?.id === {json.dumps(project_id)} && {STUDIO}.stemsStatus === 'ready'", 60)
check("reset is saved too", js(f"Object.values({STUDIO}.mix).every(c => c.gainDb === 0 && c.pan === 0 && !c.muted && !c.soloed)"))
check("no mixer save errors", not js(f"{STUDIO}.error"), str(js(f"{STUDIO}.error")))

# -- 10. separated lanes on screen, on the main waveform's time axis --------------------------------
SCROLL = "document.querySelector('.studio-waveform div').shadowRoot.querySelector('.scroll')"
check("one lane per stem", js("[...document.querySelectorAll('[data-lane]')].map(e => e.dataset.lane)") == STEMS)
geo = js("""(() => { const w = document.querySelector('.studio-waveform').getBoundingClientRect();
  return [...document.querySelectorAll('[data-lane-canvas]')].map(c => { const r = c.getBoundingClientRect(); return [r.left - w.left, r.width - w.width]; }); })()""")
check("lanes aligned with the waveform (same left and width)", all(abs(a) <= 1 and abs(b) <= 1 for a, b in geo), str(geo))
time.sleep(0.3)
ink = js("""[...document.querySelectorAll('[data-lane-canvas]')].map(c => { const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data;
  let n = 0; for (let i = 3; i < d.length; i += 4) if (d[i] > 0) n++; return n / (c.width * c.height); })""")
check("every lane shows its waveform", all(v > 0.05 for v in ink), str([round(v, 2) for v in ink]))

def lane_click_check(name, frac):
    rect = js(f"(() => {{ const r = document.querySelector('[data-lane-canvas={name}]').getBoundingClientRect(); return {{x: r.left, y: r.top, w: r.width, h: r.height}}; }})()")
    x = rect["w"] * frac
    mouse(rect["x"] + x, rect["y"] + rect["h"] / 2)
    time.sleep(0.2)
    scroll = js(f"{SCROLL}.scrollLeft")
    pps = js(f"{DEV}.view().pxPerSec")
    expected = (scroll + x) / pps
    return js(f"{ENGINE}.position"), expected, 1.5 / pps

got_pos, want_pos, tol = lane_click_check("bass", 0.25)
check("click on a lane seeks to the time under it", abs(got_pos - want_pos) <= tol, f"{got_pos:.3f} vs {want_pos:.3f}")
for _ in range(4):
    mouse(*center_of(by_label("Aumentar zoom")))
    time.sleep(0.1)
time.sleep(0.4)
js(f"{SCROLL}.scrollLeft = {SCROLL}.scrollWidth / 3")  # scroll the main waveform; lanes must follow
time.sleep(0.3)
got_pos, want_pos, tol = lane_click_check("vocals", 0.6)
check("zoomed and scrolled: lanes follow the main waveform", abs(got_pos - want_pos) <= tol and js(f"{STUDIO}.zoomLevel") == 4,
      f"{got_pos:.3f} vs {want_pos:.3f} (zoom {js(f'{STUDIO}.zoomLevel')})")
shot("p04_lanes_zoom.png")
js(f"{STUDIO}.setZoom(0)")
click("Mudo da faixa Voz")
check("lane mute = mixer mute (shared state)", mix_of("vocals")["muted"] is True
      and js("document.querySelector('[aria-label=\"Mudo Voz\"]').getAttribute('aria-pressed')") == "true"
      and js(f"{ENGINE}.layerLevel('vocals')") == 0)
click("Mudo da faixa Voz")
keys("Volume da faixa Baixo", "ArrowDown", 6)
check("lane volume = mixer fader", mix_of("bass")["gainDb"] == -3
      and js("document.querySelector('[data-strip=bass] [data-readout=gain]').innerText") == "−3.0 dB")
time.sleep(0.3)
shot("p04_lanes.png")
mouse(*center_of(button_with_text("Resetar mixer")))
time.sleep(0.6)
check("original file untouched", (sha(SONG), SONG.stat().st_mtime_ns) == before)

ws.close()
failed = [k for k, v in results.items() if not v]
print(f"\n{len(results) - len(failed)}/{len(results)} checks passed")
sys.exit(1 if failed else 0)
