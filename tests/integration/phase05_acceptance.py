"""Phase 05 acceptance in the real app: speed/pitch in real time, beats, metronome, count-in.

Criterion: "Ferramentas produzem resultado real junto com a reprodução". Everything is measured
from the running app (dev seam `window.__mlabDev`, so this needs `npm run dev`):
  - a synthetic song (120 BPM drums from 0.5 s + steady 440 Hz tone) is imported and analysed;
  - BPM and beat positions against the known grid;
  - pitch by FFT of the master output (+3 st, -2 st, 0 st at 0.75x) and speed by the transport;
  - continuity of the direct <-> stretch switch, from drum onsets in the captured master output;
  - metronome and count-in click times, also after a speed change;
  - optional: a real song's grid against its separated drums (--project ID, with stems).

Usage (see docs/TESTING_STRATEGY.md):
  1. $env:WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS="--remote-debugging-port=9333"; npm run dev
  2. engines\\ai-engine\\.venv\\Scripts\\python.exe tests\\integration\\phase05_acceptance.py [--project ID] [out_dir]
The production CSP (worklet + 'wasm-unsafe-eval') is checked separately: see TESTING_STRATEGY.md.
"""
import json, statistics, sys, tempfile, time, urllib.request, wave
from pathlib import Path

import numpy as np
from websockets.sync.client import connect

PORT = 9333
args = sys.argv[1:]
PROJECT = None
if "--project" in args:
    i = args.index("--project")
    PROJECT = args[i + 1]
    del args[i : i + 2]
OUT = Path(args[0]) if args else Path(tempfile.mkdtemp(prefix="mlab-p05-"))
OUT.mkdir(parents=True, exist_ok=True)
SONG = OUT / "Teste F05 120 BPM 440 Hz.wav"

SR, DUR, BPM, FIRST = 48000, 40.0, 120.0, 0.5
BEATS = [FIRST + k * 60 / BPM for k in range(79)]
if not SONG.exists():
    rng = np.random.default_rng(5)
    n = int(SR * DUR)
    t = np.arange(n) / SR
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
    for b, at in enumerate(BEATS):
        hit(at, kick if b % 4 in (0, 2) else snare)
        hit(at, hat)
        hit(at + 30 / BPM, hat)
    out += 0.12 * np.sin(2 * np.pi * 440 * t)
    out *= 0.8 / np.max(np.abs(out))
    with wave.open(str(SONG), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((np.stack([out, out], axis=1) * 32767).astype("<i2").tobytes())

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


PRELUDE = "const d = window.__mlabDev, e = d.engine, sleep = (ms) => new Promise((r) => setTimeout(r, ms));"


def run(body):
    return js(f"(async () => {{ {PRELUDE} {body} }})()")


if not js("!!window.__mlabDev"):
    sys.exit("dev seam missing: run the app with npm run dev")
run("for (let i = 0; i < 300 && !(d.studio && document.body.innerText.includes('Motor conectado')); i++) await sleep(200); return true;")

# -- 1. import + beat detection on the synthetic song --------------------------------------------
info = run(f"""
  const before = d.nav().studioProjectId;
  await d.importFile({json.dumps(str(SONG))});
  for (let i = 0; i < 600 && (d.nav().studioProjectId === before || d.studio().status !== 'ready'); i++) await sleep(200);
  for (let i = 0; i < 50 && d.beats().status !== 'idle'; i++) await sleep(200);
  if (!d.beats().beats) await d.beats().detect();
  const b = d.beats().beats;
  return {{ status: d.studio().status, error: d.beats().error, bpm: b?.bpm, beats: b?.beats, device: b?.device,
           panel: !!document.querySelector('[data-testid=tempo-panel]'), strip: !!document.querySelector('[data-testid=beat-strip]') }};
""")
check(info["status"] == "ready", f"synthetic song imported and open ({info['status']})")
check(info["beats"], f"beats detected (device {info.get('device')}, error {info.get('error')})")
beats = info["beats"] or []
check(info["bpm"] is not None and abs(info["bpm"] - BPM) <= 0.5, f"BPM {info['bpm']} (expected {BPM})")
errs = [min(abs(b - t) for b in beats) for t in BEATS] if beats else [1]
check(statistics.mean(errs) <= 0.025 and max(errs) <= 0.04,
      f"beats on the true grid: mean {statistics.mean(errs) * 1000:.1f} ms, max {max(errs) * 1000:.1f} ms")
check(info["panel"] and info["strip"], "Tempo panel and beat strip on screen")

# -- 2. speed and pitch: FFT of the master output, rate from the transport -------------------------
runs = run("""
  const { ctx, destination } = e.auxiliaryOutput();
  const an = ctx.createAnalyser(); an.fftSize = 32768; an.smoothingTimeConstant = 0;
  destination.connect(an);
  const spec = new Float32Array(an.frequencyBinCount);
  const peakHz = () => {
    an.getFloatFrequencyData(spec);
    const bin = ctx.sampleRate / an.fftSize;
    let best = Math.round(300 / bin);
    for (let i = best; i <= Math.round(700 / bin); i++) if (spec[i] > spec[best]) best = i;
    const a = spec[best - 1], c = spec[best], g = spec[best + 1];
    return (best + 0.5 * (a - g) / (a - 2 * c + g)) * bin;
  };
  const out = [];
  e.seek(2);
  await e.play();
  for (const [rate, st] of [[1, 0], [1, 3], [0.75, 0], [0.75, 3], [1.25, -2], [1, 0]]) {
    await e.setTempo(rate, st);
    await sleep(1500);
    const hz = peakHz();
    const p0 = e.position, c0 = e.currentTime;
    await sleep(2000);
    out.push({ rate, st, hz, path: e.stretchInfo.path, measured: (e.position - p0) / (e.currentTime - c0) });
  }
  e.pause();
  destination.disconnect(an);
  return { out, error: e.stretchError };
""")
for r in runs["out"]:
    expected = 440 * 2 ** (r["st"] / 12)
    cents = 1200 * np.log2(r["hz"] / expected)
    unity = r["rate"] == 1 and r["st"] == 0
    check(abs(cents) <= 10 and abs(r["measured"] - r["rate"]) <= 0.01 and r["path"] == ("direct" if unity else "stretch"),
          f"{r['rate']}x {r['st']:+d} st: {r['hz']:.2f} Hz ({cents:+.1f} cents), speed {r['measured']:.4f}, path {r['path']}")
check(runs["error"] is None, f"no stretch error ({runs['error']})")

# -- 3. switch continuity from the audio ------------------------------------------------------------
sw = run("""
  const { ctx, destination } = e.auxiliaryOutput();
  const sp = ctx.createScriptProcessor(1024, 1, 1);
  const chunks = [];
  sp.onaudioprocess = (ev) => chunks.push({ t: ev.playbackTime, x: Float32Array.from(ev.inputBuffer.getChannelData(0)) });
  const silent = ctx.createGain(); silent.gain.value = 0;
  destination.connect(sp); sp.connect(silent).connect(ctx.destination);
  const seg = [];
  const snap = () => { const t = e.transport; seg.push({ c: t.anchorClock, p: t.anchorPosition, r: t.rate }); };
  await e.setTempo(1, 0); e.seek(1.9); await e.play(); snap();
  await sleep(3000); await e.setTempo(0.75, 0); snap();
  await sleep(4000); await e.setTempo(1, 0); snap();
  await sleep(3000); e.pause();
  destination.disconnect(sp); sp.disconnect();
  const clockOf = (s) => { let best = null; seg.forEach((g, i) => { const c = g.c + (s - g.p) / g.r; if (c >= g.c - 1e-6 && c < (seg[i + 1]?.c ?? Infinity)) best = c; }); return best; };
  const sr = ctx.sampleRate, hop = Math.round(sr * 0.002), en = [];
  for (const ch of chunks) for (let i = 0; i + hop <= ch.x.length; i += hop) { let s = 0; for (let k = i; k < i + hop; k++) s += ch.x[k] * ch.x[k]; en.push({ t: ch.t + i / sr, e: s / hop }); }
  const onsets = [];
  for (let i = 15; i < en.length; i++) { let m = 0; for (let k = i - 15; k < i; k++) m += en[k].e; m /= 15;
    if (en[i].e > 6 * m && en[i].e > 1e-3 && (!onsets.length || en[i].t - onsets.at(-1) > 0.15)) onsets.push(en[i].t); }
  const rows = [];
  for (let k = 0; k < 80; k++) { const s = 0.5 + k * 0.5, c = clockOf(s);
    if (c === null || c < seg[0].c + 0.05 || c > chunks.at(-1).t) continue;
    const near = onsets.reduce((b, o) => (Math.abs(o - c) < Math.abs(b - c) ? o : b), Infinity);
    rows.push({ path: c < seg[1].c ? 'direct' : c < seg[2].c ? 'stretch' : 'direct2', ms: (near - c) * 1000 }); }
  return rows;
""")
med = {p: statistics.median([r["ms"] for r in sw if r["path"] == p]) for p in ("direct", "stretch", "direct2")}
counts = {p: sum(r["path"] == p for r in sw) for p in med}
# The capture itself has a constant offset (ScriptProcessor); the direct path is the reference.
check(min(counts.values()) >= 4 and abs(med["stretch"] - med["direct"]) <= 10 and abs(med["direct2"] - med["direct"]) <= 10,
      f"switch continuity: onset offset direct {med['direct']:.1f} / stretch {med['stretch']:.1f} / back {med['direct2']:.1f} ms")

# -- 4. metronome and count-in ------------------------------------------------------------------------
mt = run("""
  const m = d.metronome;
  await d.beats().edit((g) => ({ ...g, beatsPerBar: 4, downbeats: g.beats.filter((_, i) => i % 4 === 0) }));
  await e.setTempo(1, 0); e.seek(0.5);
  d.beats().setMetronome(true); d.beats().setCountIn(1);
  const startAt = e.currentTime;
  await d.beats().togglePlay();
  await sleep(4500);
  const pos = (clock) => { const t = e.transport, el = clock - t.anchorClock; return el < 0 ? t.anchorPosition + el * t.leadRate : t.anchorPosition + el * t.rate; };
  const h = m.history.filter((c) => c.clock >= startAt);
  const count = h.filter((c) => c.song === null), song = h.filter((c) => c.song !== null);
  const res = { countIn: count.map((c) => c.clock - count[0].clock), accents: count.map((c) => c.accent),
    gap: song[0].clock - count.at(-1).clock, firstBeat: song[0].song,
    drift1: Math.max(...song.map((c) => Math.abs(pos(c.clock) - c.song))) };
  await e.setTempo(0.75, 0);
  const t1 = e.currentTime + 0.5;
  await sleep(4000);
  const after = m.history.filter((c) => c.song !== null && c.clock > t1);
  res.ratio = after.slice(1).map((c, i) => (c.clock - after[i].clock) / (c.song - after[i].song));
  res.drift075 = Math.max(...after.filter((c) => c.clock > e.transport.anchorClock).map((c) => Math.abs(pos(c.clock) - c.song)));
  res.duplicates = after.length - new Set(after.map((c) => c.clock.toFixed(5))).size;
  e.pause(); await sleep(300);
  res.pendingAfterPause = m.history.filter((c) => c.clock > e.currentTime).length;
  d.beats().setMetronome(false); d.beats().setCountIn(0);
  await e.setTempo(1, 0);
  await d.beats().restore();
  res.restored = !d.beats().beats.edited;
  return res;
""")
check(len(mt["countIn"]) == 4 and all(abs(v - 0.5 * i) < 1e-3 for i, v in enumerate(mt["countIn"])) and mt["accents"] == [True, False, False, False],
      f"count-in: 4 clicks 0.5 s apart, accent on 1 ({[round(v, 3) for v in mt['countIn']]})")
check(abs(mt["gap"] - 0.5) < 1e-3 and abs(mt["firstBeat"] - FIRST) < 0.05,
      f"first song beat {mt['firstBeat']} one beat after the last count-in click (gap {mt['gap']:.4f} s)")
check(mt["drift1"] < 1e-3, f"clicks where the transport plays each beat at 1x (max {mt['drift1'] * 1000:.3f} ms)")
check(mt["ratio"] and all(abs(r - 1 / 0.75) < 1e-3 for r in mt["ratio"]) and mt["drift075"] < 1e-3,
      f"clicks follow 0.75x: clock/song spacing {statistics.mean(mt['ratio']):.4f} (expected 1.3333)")
check(mt["duplicates"] == 0 and mt["pendingAfterPause"] == 0, "no duplicate clicks; pause cancels pending clicks")
check(mt["restored"], "grid edit saved and restored")

# -- 4b. count-in from the audio, direct and stretch paths ------------------------------------------
# Clicks and drums are captured together, so the capture's own delay cancels out: the first kick
# must sound one beat (0.5 s / speed) after the last count-in click.
for rate, st in ((1, 0), (0.75, 2)):
    ci = run(f"""
      const m = d.metronome;
      await d.beats().edit((g) => ({{ ...g, beatsPerBar: 4, downbeats: g.beats.filter((_, i) => i % 4 === 0) }}));
      d.beats().setMetronome(false); d.beats().setCountIn(1);
      await e.setTempo({rate}, {st});
      e.seek(0.3);  // playback starts 0.2 song s before the first kick (the tone starts with it)
      await sleep(800);
      const {{ ctx, destination }} = e.auxiliaryOutput();
      const sp = ctx.createScriptProcessor(1024, 1, 1);
      const chunks = [];
      sp.onaudioprocess = (ev) => chunks.push({{ t: ev.playbackTime, x: Float32Array.from(ev.inputBuffer.getChannelData(0)) }});
      const silent = ctx.createGain(); silent.gain.value = 0;
      destination.connect(sp); sp.connect(silent).connect(ctx.destination);
      const startAt = e.currentTime;
      await d.beats().togglePlay();
      await sleep(4500);
      e.pause();
      destination.disconnect(sp); sp.disconnect();
      const clicks = m.history.filter((c) => c.clock >= startAt && c.song === null).map((c) => c.clock);
      const sr = ctx.sampleRate, hop = Math.round(sr * 0.002), en = [];
      for (const ch of chunks) for (let i = 0; i + hop <= ch.x.length; i += hop) {{ let s = 0; for (let k = i; k < i + hop; k++) s += ch.x[k] * ch.x[k]; en.push({{ t: ch.t + i / sr, e: s / hop }}); }}
      const onsets = [];
      for (let i = 15; i < en.length; i++) {{ let mm = 0; for (let k = i - 15; k < i; k++) mm += en[k].e; mm /= 15;
        if (en[i].e > 6 * mm && en[i].e > 1e-4 && (!onsets.length || en[i].t - onsets.at(-1) > 0.1)) onsets.push(en[i].t); }}
      await d.beats().setCountIn(0);
      await e.setTempo(1, 0);
      await d.beats().restore();
      return {{ clicks, onsets: onsets.slice(0, 8), anchor: e.transport.anchorClock }};
    """)
    period = 0.5 / rate
    clicks, onsets = ci["clicks"], ci["onsets"]
    ok_clicks = len(clicks) == 4 and all(abs(b - a - period) < 1e-3 for a, b in zip(clicks, clicks[1:]))
    # Onsets: the 4 clicks, then the tone starting with playback, then the first kick.
    heard = onsets[:4]
    # The tone starts 0.2 song s before the kick (< 0.75 beat after the last click): skip it.
    kick = next((o for o in onsets[4:] if o > heard[-1] + 0.75 * period), None) if len(heard) == 4 else None
    gap = (kick - heard[-1]) if kick is not None and len(heard) == 4 else float("nan")
    check(ok_clicks and len(heard) == 4 and abs(gap - period) <= 0.010,
          f"count-in heard at {rate}x {st:+d} st: 4 clicks every {period:.3f} s, first kick {gap:.4f} s after the last click (expected {period:.4f})")

# -- 5. optional: real song grid against its drums stem ---------------------------------------------
if PROJECT:
    real = run(f"""
      if (d.studio().project?.id !== {json.dumps(PROJECT)}) d.nav().openProject({json.dumps(PROJECT)});
      for (let i = 0; i < 600 && !(d.studio().status === 'ready' && d.studio().stemsStatus === 'ready'); i++) await sleep(200);
      for (let i = 0; i < 50 && d.beats().status !== 'idle'; i++) await sleep(200);
      if (!d.beats().beats) await d.beats().detect();
      const b = d.beats().beats, buf = e.layerBuffer('drums');
      if (!b || !buf) return null;
      const sr = buf.sampleRate, x = buf.getChannelData(0), y = buf.numberOfChannels > 1 ? buf.getChannelData(1) : x;
      const hop = Math.round(sr * 0.005), en = [];
      for (let i = 0; i + hop <= x.length; i += hop) {{ let s = 0; for (let k = i; k < i + hop; k++) s += x[k] * x[k] + y[k] * y[k]; en.push(Math.log10(1e-9 + s / hop)); }}
      const flux = en.map((v, i) => (i < 2 ? 0 : Math.max(0, v - en[i - 2])));
      const onsets = [];
      for (let i = 1; i < flux.length - 1; i++) {{
        if (flux[i] < flux[i - 1] || flux[i] < flux[i + 1]) continue;
        let m = 0, q = 0, n = 0;
        for (let k = Math.max(0, i - 100); k < Math.min(flux.length, i + 100); k++) {{ m += flux[k]; q += flux[k] * flux[k]; n++; }}
        m /= n; const sd = Math.sqrt(Math.max(0, q / n - m * m)), t = i * hop / sr;
        if (flux[i] > m + 1.5 * sd && flux[i] > 0.3 && (!onsets.length || t - onsets.at(-1) > 0.06)) onsets.push(t);
      }}
      const dist = (t) => Math.min(...onsets.filter((o) => Math.abs(o - t) < 0.2).map((o) => Math.abs(o - t)), Infinity);
      return {{ bpm: b.bpm, n: b.beats.length, hit: b.beats.filter((t) => dist(t) <= 0.07).length / b.beats.length }};
    """)
    check(real and real["hit"] >= 0.9,
          f"real song: {real and real['n']} beats at {real and real['bpm']} BPM, {real and real['hit'] * 100:.1f}% on a drum onset (<=70 ms)")

ws.close()
failed = [label for ok, label in results if not ok]
print(f"\n{len(results) - len(failed)}/{len(results)} passed")
sys.exit(1 if failed else 0)
