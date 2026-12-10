"""Phase 02 acceptance in the real app: import a song, play it, navigate the timeline.

Drives the Tauri WebView through the dev-only CDP port with *trusted* input events
(Input.dispatchMouseEvent / dispatchKeyEvent), so the AudioContext gets a real user gesture.

Usage (see docs/TESTING_STRATEGY.md):
  1. $env:WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS="--remote-debugging-port=9333"; npm run dev
  2. engines\\ai-engine\\.venv\\Scripts\\python.exe tests\\integration\\phase02_acceptance.py [out_dir]
Synthetic test audio and screenshots are written to out_dir (default: a temp folder).
"""
import base64, hashlib, json, subprocess, sys, tempfile, time, urllib.request
from pathlib import Path
from websockets.sync.client import connect

PORT = 9333
REPO = Path(__file__).resolve().parents[2]
# Same FFmpeg as the engine under test: MLAB_FFMPEG_DIR (e.g. the LGPL build) or the dev build.
FFMPEG = Path(__import__("os").environ.get("MLAB_FFMPEG_DIR") or REPO / "engines" / "ai-engine" / "vendor" / "ffmpeg") / "ffmpeg.exe"
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(tempfile.mkdtemp(prefix="mlab-p02-"))
OUT.mkdir(parents=True, exist_ok=True)
SONG = OUT / "Musica Teste MusicalLab.mp3"
ALAC = OUT / "Teste ALAC.m4a"

# 40 s stereo test "song" (chord with tremolo + 55 Hz pulse every 0.5 s), then a 20 s ALAC copy.
CH = "0.25*sin(2*PI*220*t)*(0.6+0.4*{f}(2*PI*0.25*t))+0.18*sin(2*PI*277.18*t)+0.15*sin(2*PI*329.63*t)+0.5*sin(2*PI*55*t)*exp(-12*mod(t\\,0.5))"
if not SONG.exists():
    subprocess.run([str(FFMPEG), "-v", "error", "-nostdin", "-y", "-f", "lavfi", "-i",
                    f"aevalsrc={CH.format(f='sin')}|{CH.format(f='cos')}:s=44100:d=40",
                    "-af", "afade=t=in:d=2,afade=t=out:st=36:d=4", "-c:a", "libmp3lame", "-b:a", "192k", str(SONG)],
                   check=True, stdin=subprocess.DEVNULL)
if not ALAC.exists():
    subprocess.run([str(FFMPEG), "-v", "error", "-nostdin", "-y", "-i", str(SONG), "-t", "20", "-c:a", "alac", str(ALAC)],
                   check=True, stdin=subprocess.DEVNULL)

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

ws = connect(page["webSocketDebuggerUrl"], max_size=None)  # noqa: SIM115 (closed at the end)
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

def drag(x1, x2, y, steps=12):
    cdp("Input.dispatchMouseEvent", type="mousePressed", x=x1, y=y, button="left", clickCount=1)
    for i in range(1, steps + 1):
        cdp("Input.dispatchMouseEvent", type="mouseMoved", x=x1 + (x2 - x1) * i / steps, y=y, button="left", buttons=1)
        time.sleep(0.02)
    cdp("Input.dispatchMouseEvent", type="mouseReleased", x=x2, y=y, button="left", clickCount=1)

KEYS = {" ": ("Space", 32), "ArrowRight": ("ArrowRight", 39), "Home": ("Home", 36), "m": ("KeyM", 77),
        "l": ("KeyL", 76), "+": ("Equal", 187), "Escape": ("Escape", 27)}
def key(k):
    code, vk = KEYS[k]
    for kind in ("keyDown", "keyUp"):
        cdp("Input.dispatchKeyEvent", type=kind, key=k, code=code, windowsVirtualKeyCode=vk)
    time.sleep(0.15)

def rect(selector):
    return js(f"(() => {{ const r = document.querySelector({json.dumps(selector)}).getBoundingClientRect(); return {{x:r.x,y:r.y,w:r.width,h:r.height}}; }})()")

def button_center(label):
    r = rect(f'button[aria-label="{label}"]')
    return r["x"] + r["w"] / 2, r["y"] + r["h"] / 2

def pos():
    return js("window.__mlabDev.engine.position")

def peak_while(seconds):
    end, peak = time.time() + seconds, 0.0
    while time.time() < end:
        peak = max(peak, js("window.__mlabDev.engine.measurePeak()") or 0.0)
        time.sleep(0.05)
    return peak

def shot(name):
    data = cdp("Page.captureScreenshot", format="png")["data"]
    (OUT / name).write_bytes(base64.b64decode(data))
    print("  screenshot:", OUT / name)

def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

results = {}
def check(name, ok, detail=""):
    results[name] = bool(ok)
    print(f"[{'OK' if ok else 'FAIL'}] {name} {detail}")

print("url:", page["url"])
check("engine connected", wait(text_present("Motor conectado"), 90))
check("dev seam present", wait("!!window.__mlabDev", 10))

# -- 1. import ---------------------------------------------------------------------------------
before = (sha(SONG), SONG.stat().st_mtime_ns)
t0 = time.time()
js(f"window.__mlabDev.importFile({json.dumps(str(SONG))})")
ready = wait(text_present("Clique para posicionar"), 60)
check("import -> studio ready", ready, f"({time.time() - t0:.1f}s)")
check("original untouched", (sha(SONG), SONG.stat().st_mtime_ns) == before)
duration = js("window.__mlabDev.engine.duration")
check("decoded duration", abs(duration - 40) < 0.2, f"{duration:.2f}s")
check("waveform canvas rendered", js("""(() => { const host = document.querySelector('.studio-waveform div');
  const root = host && host.shadowRoot; return !!root && root.querySelectorAll('canvas').length > 0; })()"""))
shot("p02_studio_loaded.png")

# -- 2. play / pause -----------------------------------------------------------------------------
click(*button_center("Reproduzir"))
time.sleep(0.3)
p0 = pos()
level = peak_while(2.0)
p1 = pos()
check("audio context running", js("window.__mlabDev.engine.contextState") == "running")
check("position advances while playing", 1.6 < p1 - p0 < 2.6, f"{p0:.2f}->{p1:.2f}")
check("audible output (master peak)", level > 0.05, f"peak={level:.3f}")
clock_text = js("document.querySelector('[aria-label=\"Posição\"]').innerText")
print("  clock:", clock_text)
key(" ")
pa = pos(); time.sleep(0.6); pb = pos()
check("space pauses", js("!window.__mlabDev.engine.playing") and abs(pb - pa) < 1e-6, f"{pa:.2f}")

# -- 3. navigate the timeline --------------------------------------------------------------------
wf = rect(".studio-waveform")
y_wave = wf["y"] + 18 + 90
click(wf["x"] + wf["w"] * 0.5, y_wave)
time.sleep(0.2)
check("click on waveform seeks", abs(pos() - duration * 0.5) < 0.6, f"{pos():.2f}s")
key("ArrowRight")
check("ArrowRight +5s", abs(pos() - (duration * 0.5 + 5)) < 0.7, f"{pos():.2f}s")
key("Home")
check("Home -> 0", pos() < 0.05)

# -- 4. selection + loop -------------------------------------------------------------------------
drag(wf["x"] + wf["w"] * 0.25, wf["x"] + wf["w"] * 0.375, y_wave)
time.sleep(0.3)
loop_btn_enabled = js("!document.querySelector('button[data-transport=\"loop\"]').disabled")
check("drag creates selection", loop_btn_enabled)
key("l")
check("L turns loop on", js("document.querySelector('button[data-transport=\"loop\"]').getAttribute('aria-pressed')") == "true")
loop = js("window.__mlabDev.engine.loop")
print("  loop region:", loop)
key(" ")
samples = []
for _ in range(14):
    time.sleep(0.5)
    samples.append(pos())
key(" ")
inside = loop and all(loop["start"] - 0.05 <= s <= loop["end"] + 0.05 for s in samples)
wrapped = any(b < a for a, b in zip(samples, samples[1:]))
check("playback stays inside loop and wraps", inside and wrapped, f"{[round(s, 1) for s in samples]}")

# -- 5. markers + zoom ---------------------------------------------------------------------------
key("m")
check("M adds marker", wait(text_present("Marcador 1"), 5))
sw0 = js("(() => { const r = document.querySelector('.studio-waveform div').shadowRoot.querySelector('.scroll'); return r.scrollWidth; })()")
for _ in range(3):
    key("+")
time.sleep(0.4)
sw1 = js("(() => { const r = document.querySelector('.studio-waveform div').shadowRoot.querySelector('.scroll'); return [r.scrollWidth, r.clientWidth]; })()")
check("zoom widens the timeline", sw1[0] > sw0 * 3, f"{sw0} -> {sw1[0]} (view {sw1[1]})")
shot("p02_loop_marker_zoom.png")
key("Escape")
check("Esc clears selection", js("document.querySelector('button[data-transport=\"loop\"]').disabled"))

# -- 6. ALAC -> FLAC playback proxy --------------------------------------------------------------
js(f"window.__mlabDev.importFile({json.dumps(str(ALAC))})")
ok = wait(text_present("Cópia FLAC") + " && " + text_present("Clique para posicionar"), 60)
check("ALAC import uses FLAC proxy", ok)
click(*button_center("Reproduzir"))
level = peak_while(1.5)
key(" ")
check("ALAC proxy plays", level > 0.05, f"peak={level:.3f}")

print("\nSUMMARY:", sum(results.values()), "/", len(results), "passed")
ws.close()
sys.exit(0 if all(results.values()) else 1)
