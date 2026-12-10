"""Acceptance of the stage "decodificação sob demanda" (ADR-019) in the real app.

Criterion: the PCM the app holds in memory stays bounded whatever the song's length, and playback
keeps its F02-F05 behaviour. Measured from the running app (dev seam, so this needs `npm run dev`):
  - a song with stems (--project ID, e.g. "Laços" with 4 stems):
      * the engine's PCM cache files exist, one per layer, with the frames the engine plays;
      * PCM held in memory vs the whole song decoded;
      * at 1x the PCM player's output equals the PCM file sample for sample across >= 3 block
        seams, and so does the master output's left channel (listening to the original);
      * across a loop wrap (with a block seam inside the loop) as well;
      * seek-to-sound latency inside the held window and far from it;
  - a long song with 6 stems (--long ID, ~30 min, 7 layers): PCM held at the start, after a far
    seek, at 0.75x / +2 st and across a whole-song loop wrap; the end of the song; output equal to
    the PCM sample for sample past frame 2^24 and across a loop that ends at the last frame; no
    underruns; the WebView2 renderer's private memory.

Usage (see docs/TESTING_STRATEGY.md):
  1. $env:WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS="--remote-debugging-port=9333"; npm run dev
  2. engines\\ai-engine\\.venv\\Scripts\\python.exe tests\\integration\\ondemand_acceptance.py --project ID --long ID
"""
import json, os, subprocess, sys, time, urllib.request
from pathlib import Path

from websockets.sync.client import connect

PORT = 9333
args = sys.argv[1:]


def opt(name):
    if name in args:
        i = args.index(name)
        value = args[i + 1]
        del args[i : i + 2]
        return value
    return None


PROJECT = opt("--project")
LONG = opt("--long")
DATA_DIR = Path(opt("--data-dir") or Path(os.environ["LOCALAPPDATA"]) / "com.musicallab.studio")
if not PROJECT:
    sys.exit("usage: ondemand_acceptance.py --project ID [--long ID] [--data-dir DIR]")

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


PRELUDE = """const d = window.__mlabDev, e = d.engine, sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const MB = (m) => +((m.playerBytes + m.stretchBytes) / 2 ** 20).toFixed(1);
async function openProject(id) {
  if (d.studio().project?.id !== id) d.nav().openProject(id);
  for (let i = 0; i < 900 && !(d.studio().project?.id === id && d.studio().status === 'ready' && d.studio().stemsStatus === 'ready'); i++) await sleep(100);
  await sleep(800);
  return d.studio().project?.id === id && d.studio().stemsStatus === 'ready';
}
// Records, on the audio thread (dev recorder worklet, sample-exact), the player's output (original
// L) and the master output's left channel for `ms`, then compares them with the PCM file.
async function captureAndAlign(ms, fromSong, toSong, loop) {
  const { ctx } = e.auxiliaryOutput(); const sr = ctx.sampleRate;
  const merger = ctx.createChannelMerger(2), split = ctx.createChannelSplitter(2);
  e.player.splitter.connect(merger, 0, 0);
  e.master.connect(split); split.connect(merger, 0, 1);
  const rec = await d.record(ctx, merger, ms / 1000, 2);
  e.player.splitter.disconnect(merger); e.master.disconnect(split); merger.disconnect();
  let [L] = await e.readLayer('original', fromSong, toSong - fromSong);
  let base = Math.round(fromSong * sr);
  if (loop) {
    // Playback starts at the loop start: compare with the loop played over and over (unrolled), so
    // a chunk holding the wrap is found too. Wraps = how many times the run passes the loop end.
    const [seg] = await e.readLayer('original', loop[0], loop[1] - loop[0]);
    const reps = Math.ceil(ms / 1000 / (loop[1] - loop[0])) + 2;
    L = new Float32Array(seg.length * reps);
    for (let r = 0; r < reps; r++) L.set(seg, r * seg.length);
    base = Math.round(loop[0] * sr);
  }
  // Where the first 4096 recorded samples sit in the PCM, then every later sample against the
  // PCM that follows: equal = the output is the file, continuous, sample for sample.
  const align = (ch) => {
    const x = rec.channels[ch];
    const i0 = x.findIndex((v) => v !== 0);
    if (i0 < 0) return { continuous: false, runSeconds: 0, wraps: 0, firstSong: null, differing: null };
    let k0 = -1;
    for (let k = 0; k < L.length - 4096 && k0 < 0; k++) {
      let ok = true;
      for (let i = 0; i < 4096; i++) if (x[i0 + i] !== L[k + i]) { ok = false; break; }
      if (ok) k0 = k;
    }
    if (k0 < 0) return { continuous: false, runSeconds: 0, wraps: 0, firstSong: null, differing: null };
    const n = Math.min(x.length - i0, L.length - k0);
    let differing = 0, firstDiff = -1;
    for (let i = 0; i < n; i++) if (x[i0 + i] !== L[k0 + i]) { differing++; if (firstDiff < 0) firstDiff = i; }
    const loopLen = loop ? Math.round(loop[1] * sr) - Math.round(loop[0] * sr) : Infinity;
    const wraps = loop ? Math.floor((k0 + n) / loopLen) - Math.floor(k0 / loopLen) : 0;
    return { continuous: differing === 0, differing, firstDiff, frames: n, runSeconds: +(n / sr).toFixed(2), wraps, firstSong: (base + k0) / sr };
  };
  return { player: align(0), master: align(1) };
}
"""


def run(body):
    return js(f"(async () => {{ {PRELUDE} {body} }})()")


if not js("!!window.__mlabDev"):
    sys.exit("dev seam missing: run the app with npm run dev")
run("for (let i = 0; i < 300 && !(d.studio && document.body.innerText.includes('Motor conectado')); i++) await sleep(200); return true;")


def webview_renderer_mb():
    """Private memory (MB) of this app's WebView2 renderer processes."""
    ps = (
        "Get-CimInstance Win32_Process -Filter \"Name='msedgewebview2.exe'\" | "
        "Where-Object { $_.CommandLine -match 'com.musicallab.studio' -and $_.CommandLine -match '--type=renderer' } | "
        "ForEach-Object { (Get-Process -Id $_.ProcessId).PrivateMemorySize64 } | Measure-Object -Sum | "
        "ForEach-Object { [math]::Round($_.Sum / 1MB) }"
    )
    out = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True, timeout=60)
    try:
        return int(out.stdout.strip() or 0)
    except ValueError:
        return None


# -- 1. song with stems ----------------------------------------------------------------------------
info = run(f"""
  const ok = await openProject({json.dumps(PROJECT)});
  const sr = e.sampleRate;
  return {{ ok, sr, layers: e.layerNames, frames: e.layerNames.map((n) => e.layerFrames(n)), duration: e.duration,
           tracks: [d.studio().track.id, ...d.studio().separation.stems.map((s) => s.id)],
           heldMb: MB(e.memory), wholeMb: +(e.duration * sr * 8 * e.layerNames.length / 2 ** 20).toFixed(0) }};
""")
check(info["ok"], f"project opens with stems ({len(info['layers'])} layers, {info['duration']:.1f} s, {info['sr']} Hz)")
pcm_dir = DATA_DIR / "projects" / PROJECT / "cache" / "pcm"
files = {t: pcm_dir / f"{t}@{info['sr']}.v1.f32" for t in info["tracks"]}
sizes = [f.stat().st_size // 8 if f.is_file() else None for f in files.values()]
check(all(s is not None for s in sizes) and sorted(sizes) == sorted(info["frames"]),
      f"one PCM cache file per layer, frames = what the engine plays ({sizes[0]} frames)")
check(info["heldMb"] < 0.25 * info["wholeMb"],
      f"PCM held {info['heldMb']} MB (whole song decoded would be {info['wholeMb']} MB)")

exact = run("""
  d.studio().setListen('original'); e.setVolume(1); e.setMuted(false);
  await e.setTempo(1, 0); e.setLoop(null);
  e.seek(60); await e.play();
  const r = await captureAndAlign(10000, 59, 72, null);
  e.pause();
  const sr = e.sampleRate, B = 128000;
  const seams = []; for (let k = Math.ceil(60 * sr / B); k * B < 70 * sr; k++) seams.push(+(k * B / sr).toFixed(3));
  return { ...r, seams, underruns: e.memory.underruns };
""")
p, m = exact["player"], exact["master"]
print("  capture:", exact)
seams_in = [s for s in exact["seams"] if p["firstSong"] is not None and p["firstSong"] < s < p["firstSong"] + p["runSeconds"]]


def exact_ok(r):
    return r["continuous"] and r["runSeconds"] >= 9


check(exact_ok(p) and len(seams_in) >= 3,
      f"1x: player output = PCM, sample for sample, continuous for {p['runSeconds']} s across seams {seams_in}"
      f" ({p['frames']} samples, {p['differing']} different)")
check(exact_ok(m), f"1x: master output (left) = PCM, sample for sample, continuous for {m['runSeconds']} s")

looped = run("""
  e.setLoop({ start: 70.5, end: 72.9 }); await e.play();
  const r = await captureAndAlign(7000, 70, 73.5, [70.5, 72.9]);
  e.pause(); e.setLoop(null);
  return { ...r, underruns: e.memory.underruns };
""")
p = looped["player"]
print("  loop capture:", {k: looped[k] for k in looped if k != "seams"}, flush=True)
check(p["continuous"] and p["wraps"] >= 2,
      f"loop 70.5-72.9 s (seam at 72.0 s inside): player output = PCM for {p['runSeconds']} s across {p['wraps']} wraps")
check(looped["underruns"] == 0, "no underruns")

seeks = run("""
  e.seek(100); await e.play(); await sleep(1500);
  const rows = [];
  for (const t of [104, 200, 202, 30, 150]) {
    const c0 = e.currentTime; e.seek(t);
    for (let i = 0; i < 200 && (e.playerReport?.position ?? -1) < t * e.sampleRate; i++) await sleep(5);
    rows.push({ t, ms: Math.round((e.anchorClock - c0) * 1000) });
    await sleep(1200);
  }
  e.pause();
  return rows;
""")
near = [r["ms"] for r in seeks if r["t"] in (104, 202)]
far = [r["ms"] for r in seeks if r["t"] not in (104, 202)]
print("  seeks:", seeks)
# 20 ms is the scheduling lead; the audio clock advances in ~10 ms steps on this machine.
check(max(near) <= 40 and max(far) <= 250, f"seek to sound: {near} ms inside the held window, {far} ms when blocks must be read")

# -- 2. long song, 7 layers -----------------------------------------------------------------------
if LONG:
    long = run(f"""
      const ok = await openProject({json.dumps(LONG)});
      const out = {{ ok, layers: e.layerNames.length, duration: e.duration, wholeMb: +(e.duration * e.sampleRate * 8 * e.layerNames.length / 2 ** 20).toFixed(0) }};
      d.studio().setListen('stems'); await e.setTempo(1, 0); e.setLoop(null);
      e.seek(0); await e.play(); await sleep(3000);
      out.startMb = MB(e.memory);
      e.seek(e.duration - 8); await sleep(1500);
      out.farMb = MB(e.memory); out.farPos = e.position;
      let ended = false; const off = e.on('ended', () => (ended = true));
      for (let i = 0; i < 120 && !ended; i++) await sleep(100);
      off(); out.ended = ended && !e.playing;
      await e.setTempo(0.75, 2); e.seek(e.duration - 60); await e.play(); await sleep(4000);
      out.stretch = {{ path: e.stretchInfo.path, peak: e.measurePeak(), mb: MB(e.memory) }};
      e.pause(); await e.setTempo(1, 0);
      e.setLoop({{ start: 0, end: e.duration }}); e.seek(e.duration - 2); await e.play(); await sleep(4000);
      out.loop = {{ pos: e.position, report: e.playerReport.position / e.sampleRate, mb: MB(e.memory) }};
      e.pause(); e.setLoop(null);
      out.underruns = e.memory.underruns;
      return out;
    """)
    print("  long:", long)
    check(long["ok"] and long["layers"] == 7 and long["duration"] > 25 * 60,
          f"long song opens: {long['layers']} layers, {long['duration'] / 60:.1f} min (whole song decoded: {long['wholeMb']} MB)")
    worst = max(long["startMb"], long["farMb"], long["stretch"]["mb"], long["loop"]["mb"])
    check(worst < 100, f"PCM held stays bounded: start {long['startMb']} MB, near the end {long['farMb']} MB, "
          f"0.75x {long['stretch']['mb']} MB, loop wrap {long['loop']['mb']} MB")
    check(long["ended"], "the end of the song ends playback")
    check(long["stretch"]["path"] == "stretch" and long["stretch"]["peak"] > 0.05,
          f"0.75x / +2 st plays near the end (peak {long['stretch']['peak']:.2f})")
    check(1.5 < long["loop"]["pos"] < 2.5 and 1.4 < long["loop"]["report"] < 2.5,
          f"whole-song loop wraps from {long['duration'] - 2:.0f} s to {long['loop']['pos']:.2f} s (player at {long['loop']['report']:.2f} s)")
    check(long["underruns"] == 0, "no underruns on the long song")
    # Sample-exact far into the long song (frame indices past 2^24) and at its very end: a short loop
    # that ends at the last frame, so the partial last block and the wrap at end of file are covered.
    far = run("""
      d.studio().setListen('original'); e.setVolume(1); e.setMuted(false);
      await e.setTempo(1, 0); e.setLoop(null);
      e.seek(1700); await e.play();
      const straight = await captureAndAlign(10000, 1699, 1712, null);
      e.pause();
      const end = e.duration, loop = [end - 2.4, end];
      e.setLoop({ start: loop[0], end: loop[1] }); e.seek(loop[0]); await e.play();
      const tail = await captureAndAlign(6000, loop[0], loop[1], loop);
      e.pause(); e.setLoop(null);
      const sr = e.sampleRate, B = 128000;
      const seams = []; for (let k = Math.ceil(1700 * sr / B); k * B < 1710 * sr; k++) seams.push(+(k * B / sr).toFixed(3));
      return { straight: straight.player, master: straight.master, tail: tail.player, seams, lastBlockFrames: e.layerFrames('original') % B, underruns: e.memory.underruns };
    """)
    print("  long exact:", far)
    s = far["straight"]
    seams_in = [x for x in far["seams"] if s["firstSong"] is not None and s["firstSong"] < x < s["firstSong"] + s["runSeconds"]]
    check(exact_ok(s) and exact_ok(far["master"]) and len(seams_in) >= 3,
          f"long song, 1x from 1700 s (frame {round(1700 * 48000):,} > 2^24): player and master = PCM sample for sample "
          f"for {s['runSeconds']} s across seams {seams_in}")
    t = far["tail"]
    check(t["continuous"] and t["wraps"] >= 2,
          f"loop ending at the last frame (partial last block of {far['lastBlockFrames']} frames): = PCM for {t['runSeconds']} s across {t['wraps']} wraps")
    check(far["underruns"] == 0, "no underruns in the exact checks on the long song")
    renderer = webview_renderer_mb()
    check(renderer is not None and renderer < 1024, f"WebView2 renderer private memory with the long song open: {renderer} MB")

ws.close()
failed = [label for ok, label in results if not ok]
print(f"\n{len(results) - len(failed)}/{len(results)} passed")
sys.exit(1 if failed else 0)
