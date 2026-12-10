"""Phase 06 acceptance in the real app: chords, key, structure, synced display, navigation,
transposition and the chord chart export.

Criterion: "Informação musical sincronizada com o áudio". Everything is measured from the running
app (dev seam `window.__mlabDev`, so this needs `npm run dev`):
  - a synthetic song (drums at 120 BPM from 0.5 s + piano-like chords changing on every downbeat,
    sections A B A B in G major) is imported, its beats and chords detected (the first run downloads
    the lv-chordia weights through the engine's verified downloader);
  - chord accuracy (root + major/minor) over time and chord-change timing against the known score;
  - key (G major) and sections (boundaries and the A B A B pattern);
  - sync: the chord the panel shows while paused and while playing vs the score at the transport
    position; click on the chord strip; next/previous chord and section (keys . , > <);
  - transposition: the names follow the pitch control and the chart-only adjustment;
  - export: the chart text (bars from the beat grid) and the native save dialog writing the file;
  - optional: a real song (--project ID): its key, key changes, sections and chart are written to
    out_dir for a person to check by ear.

Usage (see docs/TESTING_STRATEGY.md):
  1. $env:WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS="--remote-debugging-port=9333"; npm run dev
  2. engines\\ai-engine\\.venv\\Scripts\\python.exe tests\\integration\\phase06_acceptance.py [--project ID] [--no-save-dialog] [out_dir]
"""
import json, statistics, subprocess, sys, tempfile, time, urllib.request, wave
from pathlib import Path

import numpy as np
from websockets.sync.client import connect

PORT = 9333
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
args = sys.argv[1:]
PROJECT = None
if "--project" in args:
    i = args.index("--project")
    PROJECT = args[i + 1]
    del args[i : i + 2]
SAVE_DIALOG = "--no-save-dialog" not in args
args = [a for a in args if a != "--no-save-dialog"]
OUT = Path(args[0]) if args else Path(tempfile.mkdtemp(prefix="mlab-p06-"))
OUT.mkdir(parents=True, exist_ok=True)
SONG = OUT / "Teste F06 acordes em Sol.wav"

SR, BPM, FIRST = 48000, 120.0, 0.5
BAR = 4 * 60 / BPM
A = ["G", "C", "G", "D", "G", "C", "D", "G"]
B = ["Em", "Am", "C", "D", "Em", "Am", "C", "D"]
SCORE = A + B + A + B + ["G"]          # one chord per bar
DUR = FIRST + len(SCORE) * BAR + 1.5
VOICING = {"G": [43, 55, 59, 62, 67], "C": [48, 55, 60, 64, 67], "D": [50, 57, 62, 66, 69],
           "Em": [40, 55, 59, 64, 67], "Am": [45, 57, 60, 64, 69]}
PC = {"C": 0, "C#": 1, "Db": 1, "D": 2, "D#": 3, "Eb": 3, "E": 4, "F": 5, "F#": 6, "Gb": 6, "G": 7, "G#": 8, "Ab": 8,
      "A": 9, "A#": 10, "Bb": 10, "B": 11}
SECTION_STARTS = [FIRST + 8 * BAR, FIRST + 16 * BAR, FIRST + 24 * BAR]

if not SONG.exists():
    rng = np.random.default_rng(6)
    n = int(SR * DUR)
    out = np.zeros(n)

    def hit(at, sig):
        i = int(at * SR)
        j = min(n, i + len(sig))
        out[i:j] += sig[: j - i]

    k = np.arange(int(0.25 * SR)) / SR
    kick = np.sin(2 * np.pi * (50 + 90 * np.exp(-k * 30)) * k) * np.exp(-k * 12) * 0.9
    s = np.arange(int(0.18 * SR)) / SR
    snare = (rng.standard_normal(len(s)) * 0.5 + np.sin(2 * np.pi * 190 * s) * 0.4) * np.exp(-s * 22)
    h = np.arange(int(0.05 * SR)) / SR
    hat = np.diff(rng.standard_normal(len(h) + 1)) * np.exp(-h * 80) * 0.15
    for b in range(len(SCORE) * 4):
        at = FIRST + b * 60 / BPM
        hit(at, kick if b % 4 in (0, 2) else snare)
        hit(at, hat)
    t = np.arange(int(BAR * SR)) / SR
    for bar, chord in enumerate(SCORE):
        tone = sum(sum(0.5 ** h * np.sin(2 * np.pi * 440 * 2 ** ((m - 69) / 12) * (h + 1) * t) for h in range(4))
                   * np.exp(-t * 1.2) for m in VOICING[chord]) / len(VOICING[chord])
        hit(FIRST + bar * BAR, 0.9 * tone)
    out *= 0.8 / np.max(np.abs(out))
    with wave.open(str(SONG), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((np.stack([out, out], axis=1) * 32767).astype("<i2").tobytes())


def score_at(time):
    bar = int((time - FIRST) // BAR)
    return SCORE[bar] if 0 <= bar < len(SCORE) else None


def near_change(time, margin):
    return abs(((time - FIRST) / BAR) - round((time - FIRST) / BAR)) * BAR < margin


def harte_simple(label):
    """'G:maj/3' -> 'G', 'E:min7' -> 'Em', 'N' -> None (root + major/minor only)."""
    if label in ("N", "X"):
        return None
    root, _, quality = label.partition(":")
    minor = quality.split("/")[0] in ("min", "min7", "min9", "hdim7", "dim", "dim7")
    names = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]
    return names[PC[root]] + ("m" if minor else "")


def symbol_simple(symbol):
    """Display symbol ('Em7', 'G/B', 'A') -> 'Em' / 'G' / 'A'."""
    if not symbol or symbol == "—":
        return None
    root = symbol[:2] if len(symbol) > 1 and symbol[1] in "#b" else symbol[:1]
    rest = symbol[len(root):].split("/")[0]
    names = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]
    minor = rest.startswith("m") and not rest.startswith("maj") or rest.startswith("°")
    return names[PC[root]] + ("m" if minor else "")


def transpose_simple(name, semis):
    names = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]
    minor = name.endswith("m")
    return names[(PC[name.rstrip("m")] + semis) % 12] + ("m" if minor else "")


deadline = time.time() + 240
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
                raise RuntimeError(r["exceptionDetails"].get("exception", {}).get("description", r["exceptionDetails"]))
            return r.get("result", {}).get("value")


results: list[tuple[bool, str]] = []


def check(ok, label):
    results.append((bool(ok), label))
    print(("PASS " if ok else "FAIL ") + label, flush=True)


PRELUDE = """const d = window.__mlabDev, e = d.engine, sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const nowText = () => document.querySelector('[data-testid=chord-now] span')?.textContent ?? null;
const key = (k) => window.dispatchEvent(new KeyboardEvent('keydown', { key: k, bubbles: true }));"""


def run(body):
    return js(f"(async () => {{ {PRELUDE} {body} }})()")


if not js("!!window.__mlabDev && !!window.__mlabDev.chords"):
    sys.exit("dev seam missing: run the app with npm run dev")
run("for (let i = 0; i < 300 && !(d.studio && document.body.innerText.includes('Motor conectado')); i++) await sleep(200); return true;")

# -- 1. import, beats and chords on the synthetic song -------------------------------------------
t0 = time.time()
info = run(f"""
  const before = d.nav().studioProjectId;
  await d.importFile({json.dumps(str(SONG))});
  for (let i = 0; i < 600 && (d.nav().studioProjectId === before || d.studio().status !== 'ready'); i++) await sleep(200);
  for (let i = 0; i < 50 && (d.beats().status !== 'idle' || d.chords().status !== 'idle'); i++) await sleep(200);
  if (!d.beats().beats) await d.beats().detect();
  const hadModel = d.separation().models.some((m) => m.kind === 'chords' && m.installed);
  if (!d.chords().analysis) await d.chords().detect();
  const a = d.chords().analysis;
  return {{ status: d.studio().status, error: d.chords().error, hadModel, analysis: a, bpm: d.beats().beats?.bpm,
           panel: !!document.querySelector('[data-testid=chords-panel]'), strip: !!document.querySelector('[data-testid=chord-strip]'),
           model: d.separation().models.find((m) => m.kind === 'chords') }};
""")
a = info["analysis"]
check(info["status"] == "ready" and a, f"song open and chords detected in {time.time() - t0:.1f} s "
      f"(model {'already installed' if info['hadModel'] else 'downloaded now'}, device {a and a['device']}, error {info['error']})")
check(info["model"] and info["model"]["installed"], f"chord model installed: {info['model'] and info['model']['name']}")
if not a:
    sys.exit(1)
check(info["bpm"] is not None and abs(info["bpm"] - BPM) <= 0.5, f"beat grid for the bars: {info['bpm']} BPM")
check(info["panel"] and info["strip"], "Harmonia panel and chord strip on screen")
(OUT / "synthetic_analysis.json").write_text(json.dumps(a, indent=1), "utf-8")

chords = a["chords"]
samples = [t for t in np.arange(FIRST + 0.05, FIRST + len(SCORE) * BAR - 0.05, 0.05) if not near_change(t, 0.15)]
def detected_at(t):
    c = next((c for c in chords if c["start"] <= t < c["end"]), None)
    return harte_simple(c["label"]) if c else None
hits = sum(detected_at(t) == score_at(t) for t in samples)
check(hits / len(samples) >= 0.9, f"chord accuracy (root + major/minor) {hits / len(samples):.1%} over {len(samples)} points")
changes = [c["start"] for c in chords if c["start"] > FIRST + 0.5]
true_changes = [FIRST + b * BAR for b in range(1, len(SCORE)) if SCORE[b] != SCORE[b - 1]]
errors = [min(abs(c - t) for c in changes) for t in true_changes]
check(statistics.median(errors) <= 0.1 and max(errors) <= 0.25,
      f"chord changes on time: median {statistics.median(errors) * 1000:.0f} ms, max {max(errors) * 1000:.0f} ms ({len(true_changes)} changes)")
check(a["key"] and a["key"]["key"] == "G:maj", f"key {a['key'] and a['key']['key']} (expected G:maj), confidence {a['key'] and a['key']['confidence']}")
check(len(a["keys"]) == 1, f"no false modulation ({[k['key'] for k in a['keys']]})")
sections = a["sections"]
starts = [s["start"] for s in sections]
sec_err = [min(abs(s - t) for s in starts) for t in SECTION_STARTS]
check(max(sec_err) <= 1.0, f"section boundaries near {SECTION_STARTS}: errors {[round(x, 2) for x in sec_err]} s")
def section_at(t):
    return next((s["label"] for s in sections if s["start"] <= t < s["end"]), None)
mids = [section_at(FIRST + (4 + 8 * i) * BAR) for i in range(4)]
check(mids[0] == mids[2] and mids[1] == mids[3] and mids[0] != mids[1], f"sections repeat as A B A B: {mids} (all: {[(s['label'], s['start']) for s in sections]})")

# -- 2. sync on screen -------------------------------------------------------------------------------
paused = run(f"""
  e.pause(); d.chords().setFollowPitch(true); d.chords().setChartShift(0); await e.setTempo(1, 0);
  const out = [];
  for (const t of {json.dumps([FIRST + (b + 0.5) * BAR for b in range(0, len(SCORE), 3)])}) {{ e.seek(t); await sleep(120); out.push([t, nowText()]); }}
  return out;
""")
ok = sum(symbol_simple(text) == score_at(t) for t, text in paused)
check(ok == len(paused), f"paused: panel shows the chord under the cursor {ok}/{len(paused)}")
playing = run("""
  e.seek(20); await e.play();
  const out = [];
  for (let i = 0; i < 60; i++) { await sleep(150); out.push([e.position, nowText()]); }
  e.pause();
  return out;
""")
valid = [(t, txt) for t, txt in playing if not near_change(t, 0.2)]
ok = sum(symbol_simple(txt) == score_at(t) for t, txt in valid)
check(ok / len(valid) >= 0.95, f"playing: panel follows the audio {ok}/{len(valid)} samples (outside ±200 ms of changes)")

nav = run(f"""
  d.studio().setZoom(0); await sleep(300);
  const canvas = document.querySelector('[data-testid=chord-strip]');
  const rect = canvas.getBoundingClientRect(), view = d.view(), chords = d.chords().analysis.chords;
  const target = chords.find((c) => c.start > 30 && c.label !== 'N');
  const x = rect.left + (target.start + target.end) / 2 * view.pxPerSec - view.scrollPx;
  canvas.dispatchEvent(new PointerEvent('pointerdown', {{ clientX: x, clientY: rect.top + 26, bubbles: true }}));
  await sleep(100);
  const click = [target.start, e.position];
  e.seek({FIRST + 4 * BAR + 0.7}); await sleep(50); key('.'); await sleep(80); const next = e.position;
  e.seek({FIRST + 5 * BAR + 1.2}); await sleep(50); key(','); await sleep(80); const prevSame = e.position;
  e.seek({FIRST + 5 * BAR + 0.3}); await sleep(50); key(','); await sleep(80); const prevBefore = e.position;
  e.seek({FIRST + 2 * BAR}); await sleep(50); key('>'); await sleep(80); const nextSection = e.position;
  const sec = d.chords().analysis.sections.find((s) => s.start > {FIRST + 2 * BAR});
  const band = [rect.left + (sec.start + 1) * view.pxPerSec - view.scrollPx, rect.top + 5];
  canvas.dispatchEvent(new PointerEvent('pointerdown', {{ clientX: band[0], clientY: band[1], bubbles: true }}));
  await sleep(100);
  const sel = d.studio().selection;
  return {{ click, next, prevSame, prevBefore, nextSection, secStart: sec.start, sel, secEnd: sec.end }};
""")
check(abs(nav["click"][1] - nav["click"][0]) < 1e-3, f"click on a chord goes to its start ({nav['click'][0]:.3f} -> {nav['click'][1]:.3f})")
check(abs(nav["next"] - (FIRST + 5 * BAR)) <= 0.25, f"'.' next chord: {nav['next']:.3f} (bar at {FIRST + 5 * BAR})")
check(abs(nav["prevSame"] - (FIRST + 5 * BAR)) <= 0.25, f"',' restarts the current chord: {nav['prevSame']:.3f}")
check(abs(nav["prevBefore"] - (FIRST + 4 * BAR)) <= 0.25, f"',' right after a change goes to the chord before: {nav['prevBefore']:.3f}")
check(abs(nav["nextSection"] - nav["secStart"]) < 1e-3, f"'>' next section: {nav['nextSection']:.2f}")
check(nav["sel"] and abs(nav["sel"]["start"] - nav["secStart"]) < 1e-3 and abs(nav["sel"]["end"] - nav["secEnd"]) < 1e-3,
      f"click on a section selects it ({nav['sel']})")

# -- 3. transposition ---------------------------------------------------------------------------------
mid = FIRST + 0.5 * BAR  # G
tr = run(f"""
  e.seek({mid}); await sleep(50);
  const read = async () => {{ await sleep(150); return [nowText(), document.querySelector('[data-testid=chord-key]')?.textContent]; }};
  const out = {{ base: await read() }};
  await e.setTempo(1, 2); out.pitch = await read();
  d.chords().setChartShift(-2); out.compensated = await read();
  d.chords().setChartShift(0); d.chords().setFollowPitch(false); out.notFollowing = await read();
  d.chords().setFollowPitch(true); d.chords().setChartShift(5); out.capo = await read();
  out.chart = d.chords().chartText();
  d.chords().setChartShift(0); await e.setTempo(1, 0);
  return out;
""")
check(symbol_simple(tr["base"][0]) == "G" and "G maior" in tr["base"][1], f"original: {tr['base']}")
check(symbol_simple(tr["pitch"][0]) == "A" and "A maior" in tr["pitch"][1], f"pitch +2 st: names follow the tone {tr['pitch']}")
check(symbol_simple(tr["compensated"][0]) == "G", f"pitch +2 and chart −2: {tr['compensated']}")
check(symbol_simple(tr["notFollowing"][0]) == "G", f"not following the pitch: {tr['notFollowing']}")
check(symbol_simple(tr["capo"][0]) == transpose_simple("G", 7), f"pitch +2 and chart +5 (+7): {tr['capo']}")
check(tr["chart"] and "Transposição: +7" in tr["chart"]["text"] and tr["chart"]["name"].endswith("(D).txt"),
      f"transposed chart header and file name ({tr['chart'] and tr['chart']['name']})")

# -- 4. chart text and the native save dialog -------------------------------------------------------
chart = run("return d.chords().chartText();")
text = chart["text"]
(OUT / "synthetic_chart.txt").write_text(text, "utf-8")
check("Tom: G maior" in text and "Andamento: 120 BPM · 4 tempos por compasso" in text, "chart header: key and tempo")
cells = [c.strip() for line in text.split("\r\n") if line.startswith("|") for c in line.strip("|").split("|")]
if cells and cells[0] == "N.C.":
    cells = cells[1:]  # pickup before the first downbeat
first_of_bar = [symbol_simple(c.split(" ")[0]) if c != "N.C." else None for c in cells]
bar_ok = sum(1 for i, chord in enumerate(SCORE) if i < len(first_of_bar) and first_of_bar[i] == chord)
check(bar_ok / len(SCORE) >= 0.9, f"chart bars: {bar_ok}/{len(SCORE)} bars start with the right chord ({len(cells)} cells)")
check(text.count("\r\n[") >= 4, f"chart sections: {text.count(chr(13) + chr(10) + '[')} section headers")

if SAVE_DIALOG:
    target = OUT / "cifra exportada.txt"
    target.unlink(missing_ok=True)
    run("window.__p06save = window.__TAURI_INTERNALS__.invoke('save_text_file', { suggestedName: 'teste.txt', contents: d.chords().chartText().text }); return true;")
    time.sleep(1.5)
    ps = ("Add-Type -AssemblyName System.Windows.Forms; $w = New-Object -ComObject WScript.Shell; "
          "for ($i = 0; $i -lt 20 -and -not $w.AppActivate('Salvar como'); $i++) { Start-Sleep -Milliseconds 300 }; "
          "Start-Sleep -Milliseconds 400; "
          f"[System.Windows.Forms.SendKeys]::SendWait('{str(target).replace('(', '{(}').replace(')', '{)}')}'); "
          "Start-Sleep -Milliseconds 300; [System.Windows.Forms.SendKeys]::SendWait('{ENTER}')")
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=False, timeout=30)
    saved = run("return await window.__p06save;")
    raw = target.read_bytes() if target.exists() else b""
    check(saved and Path(saved) == target and raw[:3] == b"\xef\xbb\xbf" and raw[3:].decode("utf-8") == text,
          f"native save dialog wrote the chart: {saved} ({len(raw)} bytes, UTF-8 with BOM)")

# -- 5. optional: a real song -------------------------------------------------------------------------
if PROJECT:
    real = run(f"""
      d.nav().openProject({json.dumps(PROJECT)});
      for (let i = 0; i < 600 && !(d.studio().project?.id === {json.dumps(PROJECT)} && d.studio().status === 'ready'); i++) await sleep(200);
      for (let i = 0; i < 50 && (d.beats().status !== 'idle' || d.chords().status !== 'idle'); i++) await sleep(200);
      const t = performance.now();
      if (!d.chords().analysis) await d.chords().detect();
      return {{ analysis: d.chords().analysis, ms: performance.now() - t, chart: d.chords().chartText(), error: d.chords().error, name: d.studio().project?.name }};
    """)
    ra = real["analysis"]
    check(ra and len(ra["chords"]) > 10, f"real song '{real['name']}': {ra and len(ra['chords'])} chords in {real['ms'] / 1000:.1f} s "
          f"(device {ra and ra['device']}, {ra and ra['processing_s']} s in the engine, error {real['error']})")
    if ra:
        (OUT / "real_analysis.json").write_text(json.dumps(ra, indent=1), "utf-8")
        print("  key", ra["key"] and ra["key"]["key"], "| regions", [(k["start"], k["key"]) for k in ra["keys"]])
        print("  sections", [(s["label"], s["start"]) for s in ra["sections"]])
    if real["chart"]:
        (OUT / "real_chart.txt").write_text(real["chart"]["text"], "utf-8")
        print(f"  chart written to {OUT / 'real_chart.txt'}")

ws.close()
passed = sum(ok for ok, _ in results)
print(f"\n{passed}/{len(results)} checks passed; files in {OUT}")
sys.exit(0 if passed == len(results) else 1)
