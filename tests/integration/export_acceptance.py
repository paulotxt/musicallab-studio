"""Acceptance of the audio export (ADR-022) in the real app, over CDP.

Start the dev app with WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=--remote-debugging-port=9334, then
  engines\\ai-engine\\.venv\\Scripts\\python.exe tests\\integration\\export_acceptance.py OUT [--port 9334] [--long]

Song: drums at 120 BPM + C G Am F, generated at the AudioContext's rate (so the 1.00x export of a
lone layer is comparable sample for sample), separated with HT Demucs. Checks:
  1. mix at 1.00x with a non-neutral mixer (stems mode, fader, pan, mute), WAV 24, started by a
     click on "Exportar": the file IS what the app plays (master output recorded on the audio
     thread, aligned, residual vs signal);
  2. mix at 0.75x / +2 st: duration = song / 0.75; the app's own analysis of the exported file
     finds 90 BPM and the chords a whole tone up (D A Bm G); its spectrum matches the recorded
     playback at the same speed and pitch;
  3. stems (FLAC 16) at 0.75x: one file per stem, named with the stem label, same length;
  4. MP3 and M4A of the loop: duration = loop / rate;
  5. cancel: the job stops and leaves no export;
  6. save_export_files refuses a path outside projects/*/exports from the WebView;
  7. --long: a 30-minute song at 0.75x keeps the engine's memory bounded (chunked rendering).
"""

from __future__ import annotations

import base64
import json
import subprocess
import sys
import time
import urllib.request
import wave
from pathlib import Path

import numpy as np
from websockets.sync.client import connect

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "engines" / "ai-engine"))
from musicallab_engine.audio import ffmpeg  # noqa: E402

args = sys.argv[1:]
PORT = int(args[args.index("--port") + 1]) if "--port" in args else 9334
LONG = "--long" in args
OUT = Path(next((a for a in args if not a.startswith("--") and not a.isdigit()), "export-out")).resolve()
OUT.mkdir(parents=True, exist_ok=True)
results: list[dict] = []
facts: dict = {}


def check(ok, label):
    results.append({"ok": bool(ok), "label": label})
    print(("PASS " if ok else "FAIL ") + label, flush=True)
    (OUT / "export_result.json").write_text(json.dumps({"results": results, "facts": facts}, indent=1, default=str), "utf-8")


# -- CDP ------------------------------------------------------------------------------------------
pages = json.load(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json", timeout=5))
ws = connect(next(p for p in pages if p.get("type") == "page")["webSocketDebuggerUrl"], max_size=None)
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
        time.sleep(0.4)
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


PRELUDE = "const d = window.__mlabDev, e = d.engine, sleep = (ms) => new Promise((r) => setTimeout(r, ms));"


def run(body):
    return js(f"(async () => {{ {PRELUDE} {body} }})()")


# -- song ------------------------------------------------------------------------------------------
SR = js("(async () => { const c = new AudioContext(); const r = c.sampleRate; await c.close(); return r; })()")
facts["context_rate"] = SR
BPM, FIRST, BAR = 120.0, 0.5, 2.0
PROG = ["C", "G", "Am", "F"] * 3
VOICING = {"C": [48, 55, 60, 64, 67], "G": [43, 55, 59, 62, 67], "Am": [45, 57, 60, 64, 69], "F": [41, 53, 57, 60, 65]}


def make_song(path: Path, bars: list[str]) -> None:
    rng = np.random.default_rng()
    n = int(SR * (FIRST + len(bars) * BAR + 1.0))
    mono = np.zeros(n, np.float32)
    t = np.arange(int(SR * 0.25)) / SR
    kick = np.sin(2 * np.pi * (50 + 80 * np.exp(-t * 30)) * t) * np.exp(-t * 18)
    hat = rng.standard_normal(len(t)) * np.exp(-t * 60) * 0.2
    for beat in range(len(bars) * 4):
        i = int((FIRST + beat * 60 / BPM) * SR)
        seg = kick if beat % 2 == 0 else hat
        mono[i:i + len(seg)] += (seg[: n - i] * 0.8).astype(np.float32)
    tt = np.arange(int(BAR * SR)) / SR
    env = np.exp(-tt * 1.2)
    chord_audio = {name: sum(sum(np.sin(2 * np.pi * 440 * 2 ** ((m - 69) / 12) * k * tt) / k**1.5 for k in (1, 2, 3))
                             for m in VOICING[name]) * env * 0.08 for name in VOICING}
    for bar, name in enumerate(bars):
        i0 = int((FIRST + bar * BAR) * SR)
        mono[i0:i0 + len(tt)] += chord_audio[name][: n - i0].astype(np.float32)
    mono += (rng.standard_normal(n) * 1e-3).astype(np.float32)
    mono = np.clip(mono / np.max(np.abs(mono)) * 0.8, -1, 1)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2), w.setsampwidth(2), w.setframerate(SR)
        w.writeframes((np.repeat(mono, 2) * 32767).astype("<i2").tobytes())


def decode(path: Path) -> np.ndarray:
    out = subprocess.run([str(ffmpeg.locate().ffmpeg), "-v", "error", "-i", str(path), "-f", "f32le", "-ac", "2",
                          "-ar", str(SR), "-"], capture_output=True, check=True).stdout
    return np.frombuffer(out, "<f4").reshape(-1, 2).copy()


def import_song(path: Path) -> str:
    code, imported = api("POST", "/imports", {"source_path": str(path)})
    assert code == 202, imported
    job = wait_job(imported["job"]["id"], 600)
    assert job["status"] == "completed", job
    return imported["project"]["id"]


SONG = OUT / f"Teste Exportacao {time.strftime('%H%M%S')}.wav"
make_song(SONG, PROG)
song_s = FIRST + len(PROG) * BAR + 1.0
project_id = import_song(SONG)
code, out = api("POST", f"/projects/{project_id}/separations", {"model_id": "htdemucs"})
if out.get("job"):
    wait_job(out["job"]["id"], 1800)
_, seps = api("GET", f"/projects/{project_id}/separations")
check(seps and len(seps[0]["stems"]) == 4, f"song {SONG.name} at {SR} Hz imported and separated on {seps and seps[0]['device']}")

opened = run(f"""
  if (d.studio().project?.id !== '{project_id}') d.nav().openProject('{project_id}');
  for (let i = 0; i < 900 && !(d.studio().project?.id === '{project_id}' && d.studio().status === 'ready' && d.studio().stemsStatus === 'ready'); i++) await sleep(100);
  await sleep(800);
  return d.studio().stemsStatus === 'ready' && !!document.querySelector('[data-testid=export-panel]');""")
check(opened, "project open in the Music Studio with its stems; export panel shown")


def export_via_ui(kind, fmt, bits=24, rng="song", timeout=600):
    """Sets the choices in the export store, clicks "Exportar", waits for the result."""
    run(f"const x = d.exporter(); x.setKind('{kind}'); x.setFormat('{fmt}'); x.setBitDepth({bits}); x.setRange('{rng}'); await sleep(200);")
    t0 = time.time()
    assert click("[data-testid=export-start]"), "no export button"
    state = None
    for _ in range(int(timeout / 0.4)):
        time.sleep(0.4)
        state = run("const x = d.exporter(); return { status: x.status, result: x.result, error: x.error };")
        if state["status"] == "idle" and (state["result"] or state["error"]):
            break
    return state, time.time() - t0


def capture(seconds):
    """Master output, recorded on the audio thread; returns (song time of the first sample, stereo)."""
    r = run(f"""
      const {{ ctx }} = e.auxiliaryOutput();
      const rec = await d.record(ctx, e.master, {seconds}, 2);
      const b64 = (a) => {{ const u = new Uint8Array(a.buffer); let s = ''; for (let i = 0; i < u.length; i += 0x8000) s += String.fromCharCode.apply(null, u.subarray(i, i + 0x8000)); return btoa(s); }};
      return {{ startFrame: rec.startFrame, sr: ctx.sampleRate, L: b64(rec.channels[0]), R: b64(rec.channels[1]) }};""")
    stereo = np.stack([np.frombuffer(base64.b64decode(r[k]), "<f4") for k in ("L", "R")], 1)
    return stereo


def align(rec, exp, near_s=None, span_s=3.0):
    """Offset of `rec` inside `exp` by cross-correlation of the left channels (FFT). The song
    repeats every 8 s, so with `near_s` (expected offset) the search stays within +-span_s of it:
    otherwise a later repetition (other noise floor, other separation) can win."""
    if near_s is not None:
        lo = max(0, int((near_s - span_s) * SR))
        return lo + align(rec, exp[lo:lo + len(rec) + int(2 * span_s * SR)])
    a, b = rec[:, 0], exp[:, 0]
    nfft = 1 << int(np.ceil(np.log2(len(a) + len(b))))
    corr = np.fft.irfft(np.fft.rfft(b, nfft) * np.conj(np.fft.rfft(a, nfft)), nfft)[: len(b) - len(a) + 1]
    return int(np.argmax(corr))


def spectra(x, n=2048, hop=512):
    w = np.hanning(n)
    return np.abs(np.fft.rfft(np.stack([x[s:s + n] * w for s in range(0, len(x) - n, hop)]), axis=-1))


# -- 1. mix at 1.00x with a non-neutral mixer, through the UI ----------------------------------------
run("""const s = d.studio(); s.setChannelGain('vocals', 3); s.setChannelPan('vocals', -0.5); s.setChannelGain('other', -4.5);
       s.setChannelPan('bass', 0.6); s.toggleMute('drums'); e.setVolume(1); await e.setTempo(1, 0); e.setLoop(null); await sleep(300);""")
state, secs = export_via_ui("mix", "wav", 24)
res = state["result"]
facts["mix_1x"] = res and {k: res[k] for k in ("processing_s", "duration_s", "sample_rate")} | {"files": [f["name"] for f in res["files"]]}
check(res and len(res["files"]) == 1 and res["files"][0]["name"].endswith(" - mix.wav") and not state["error"],
      f"click on Exportar: mix WAV 24 at 1.00x in {secs:.1f} s ({res and res['files'][0]['name']}; error {state['error']})")
data_dir = Path(ipc("engine_status")["data_dir"])
mix_1x = decode(data_dir / res["files"][0]["relative_path"]) if res else None
check(mix_1x is not None and abs(len(mix_1x) - round(song_s * SR)) <= 1, f"duration {mix_1x is not None and len(mix_1x) / SR:.3f} s = song")
run("e.seek(6.0); await e.play(); await sleep(1200);")
rec = capture(4.0)
run("e.pause();")
if mix_1x is not None:
    k = align(rec, mix_1x, near_s=6.0 + 1.2)  # played from 6.0 s, recording ~1.2 s later
    seg = mix_1x[k:k + len(rec)]
    resid = 20 * np.log10(np.sqrt(np.mean((seg - rec) ** 2)) / np.sqrt(np.mean(rec ** 2)))
    facts["mix_1x_vs_playback"] = {"offset_s": k / SR, "residual_db": float(resid)}
    check(resid < -90, f"1.00x export = what the app plays: recorded master at song {k / SR:.2f} s, residual {resid:.1f} dB "
          "(24-bit file)")

# -- 2. mix at 0.75x / +2 st ------------------------------------------------------------------------
run("await e.setTempo(0.75, 2); await sleep(300);")
state, secs = export_via_ui("mix", "wav", 24)
res = state["result"]
check(res and res["files"][0]["name"].endswith(" - mix (0,75x, +2 st).wav"), f"mix at 0.75x/+2 st in {secs:.1f} s ({res and res['files'][0]['name']})")
mix_slow = decode(data_dir / res["files"][0]["relative_path"]) if res else None
want = round(round(song_s * SR) / 0.75)
check(mix_slow is not None and abs(len(mix_slow) - want) <= 1, f"duration {mix_slow is not None and len(mix_slow) / SR:.3f} s = song / 0.75 ({want / SR:.3f} s)")
# The stretch output depends on where the 128-frame render grid falls in the song (each block
# seeks to its own input position), so two playbacks started at different points differ too: the
# yardstick is the playback against itself, started 0.8 s earlier.
recs = []
for start, wait in ((4.0, 1500), (3.2, 2567)):
    run(f"e.seek({start}); await e.play(); await sleep({wait});")
    recs.append(capture(6.0))
    run("e.pause(); await sleep(300);")


def frame_snr(a, b):
    A, B = spectra(a[:, 0]), spectra(b[:, 0])
    m = min(len(A), len(B))
    return 10 * np.log10((A[:m] ** 2).sum() / ((A[:m] - B[:m]) ** 2).sum())


def ltas_dev(a, b):
    """Mean |dB| difference of the long-term average spectra, 50 Hz-16 kHz."""
    A, B = spectra(a[:, 0]).mean(0), spectra(b[:, 0]).mean(0)
    f = np.fft.rfftfreq(2048, 1 / SR)
    band = (f >= 50) & (f <= 16000)
    return float(np.mean(np.abs(20 * np.log10((A[band] + 1e-9) / (B[band] + 1e-9)))))


if mix_slow is not None:
    rec = recs[0][SR // 2: -SR // 2]
    # Played from song 4.0 s, recording from ~1.5 s later, trimmed 0.5 s: song ~5.5 s, file ~7.3 s.
    k = align(rec, mix_slow, near_s=(4.0 + (1.5 + 0.5) * 0.75) / 0.75)
    exported = mix_slow[k:k + len(rec)]
    pad = np.concatenate([np.zeros((SR, 2), np.float32), recs[1], np.zeros((SR, 2), np.float32)])
    j = align(rec, pad)
    other = pad[j:j + len(rec)]
    snr, base = frame_snr(rec, exported), frame_snr(rec, other)
    dev, base_dev = ltas_dev(rec, exported), ltas_dev(rec, other)
    facts["mix_slow_vs_playback"] = {"offset_s": k / SR, "snr_export_db": float(snr), "snr_playback_db": float(base),
                                     "ltas_export_db": dev, "ltas_playback_db": base_dev}
    # Frame spectra depend on where the 128-frame grid falls (playback vs itself: 4-9 dB between runs),
    # so they only have to be in the same range; the long-term spectrum is the measure.
    check(snr >= base - 3 and dev < 0.5,
          f"0.75x/+2 st export sounds like the playback: frame spectra vs the recorded master {snr:.1f} dB "
          f"(playback vs itself from another start {base:.1f} dB), long-term spectrum {dev:.2f} dB apart "
          f"(playback vs itself {base_dev:.2f} dB)")
    slow_project = import_song(data_dir / res["files"][0]["relative_path"])
    code, out = api("POST", f"/projects/{slow_project}/beats", {"model_id": "beat_this_final0"})
    if out.get("job"):
        wait_job(out["job"]["id"], 600)
    _, beats = api("GET", f"/projects/{slow_project}/beats")
    check(beats and abs(beats["bpm"] - 90) < 1, f"the app finds {beats and beats['bpm']} BPM in the 0.75x file (120 x 0.75 = 90)")
    code, out = api("POST", f"/projects/{slow_project}/chords", {"model_id": "lv_chordia"})
    if out.get("job"):
        wait_job(out["job"]["id"], 900)
    _, chords = api("GET", f"/projects/{slow_project}/chords")
    up = {"C": "D:maj", "G": "A:maj", "Am": "B:min", "F": "G:maj"}
    ok = total = 0
    for bar, name in enumerate(PROG):
        for frac in (0.25, 0.5, 0.75):
            tt = (FIRST + (bar + frac) * BAR) / 0.75
            seg = next((c for c in (chords or {}).get("chords", []) if c["start"] <= tt < c["end"]), None)
            total += 1
            ok += bool(seg and seg["label"].split("/")[0].replace("maj7", "maj").replace("min7", "min") == up[name])
    facts["chords_up"] = {"right": ok, "total": total, "key": chords and chords["key"] and chords["key"]["key"]}
    check(ok / total >= 0.85, f"chords a whole tone up in the file: {ok}/{total} points are D A Bm G (key {facts['chords_up']['key']})")
    api("DELETE", f"/projects/{slow_project}")

# -- 3. stems at 0.75x, FLAC 16 ---------------------------------------------------------------------
state, secs = export_via_ui("stems", "flac", 16)
res = state["result"]
names = [f["name"] for f in res["files"]] if res else []
lengths = {len(decode(data_dir / f["relative_path"])) for f in res["files"]} if res else set()
facts["stems"] = {"names": names, "lengths": sorted(lengths), "level_db": res and res["stems_level_db"], "seconds": secs}
check(len(names) == 4 and all(any(f" - {lab} (0,75x, +2 st).flac" in n for n in names) for lab in ("Voz", "Bateria", "Baixo", "Outros"))
      and len(lengths) == 1 and abs(lengths.pop() - want) <= 1,
      f"stems FLAC 16 at 0.75x/+2 st in {secs:.1f} s: {names}")

# -- 4. MP3 and M4A of the loop --------------------------------------------------------------------
run("e.setLoop({ start: 4.5, end: 12.5 }); await sleep(300);")
for fmt in ("mp3", "m4a"):
    state, secs = export_via_ui("mix", fmt, 24, "loop")
    res = state["result"]
    got = len(decode(data_dir / res["files"][0]["relative_path"])) / SR if res else 0
    check(res and abs(got - 8 / 0.75) < 0.08, f"{fmt.upper()} of the loop (8 s at 0.75x): {got:.3f} s, {res and res['files'][0]['size_bytes']} bytes")
run("e.setLoop(null); await e.setTempo(1, 0);")

# -- 5. cancel --------------------------------------------------------------------------------------
run("await e.setTempo(0.75, 0); const x = d.exporter(); x.setKind('stems'); x.setFormat('wav'); x.setBitDepth(24); x.setRange('song'); await sleep(200);")
click("[data-testid=export-start]")
job = None
for _ in range(100):
    time.sleep(0.1)
    job = run("return d.exporter().job;")
    if job:
        break
api("POST", f"/jobs/{job['id']}/cancel") if job else None
done = wait_job(job["id"], 60) if job else {"status": None}
code, _ = api("GET", f"/projects/{project_id}/exports/{job['id']}") if job else (None, None)
check(done["status"] == "cancelled" and code == 404, f"cancel: job {done['status']}, its export {code}")
run("await e.setTempo(1, 0);")

# -- 6. the save command only copies exported audio -------------------------------------------------
err = js("window.__TAURI_INTERNALS__.invoke('save_export_files', { files: ['../db/musicallab.sqlite3'] }).then(() => 'accepted', (e) => String(e))")
_, tracks = api("GET", f"/projects/{project_id}/tracks")
original_rel = tracks[0]["relative_path"]
err2 = js(f"window.__TAURI_INTERNALS__.invoke('save_export_files', {{ files: [{json.dumps(original_rel)}] }}).then(() => 'accepted', (e) => String(e))")
check((data_dir / original_rel).is_file() and "inválido" in err and "inválido" in err2, f"save_export_files refuses paths outside projects/*/exports: {err!r}, {err2!r}")

# -- 7. a 30-minute song keeps memory bounded -------------------------------------------------------
if LONG:
    import psutil

    long_song = OUT / f"Teste Exportacao longa {time.strftime('%H%M%S')}.wav"
    make_song(long_song, PROG * 75)  # 900 bars x 2 s = 30 min
    long_project = import_song(long_song)
    pid = ipc("engine_status")["pid"]
    proc = psutil.Process(pid)
    # Private bytes, not RSS: the export memory-maps the 691 MB PCM file and the pages it touches
    # count in RSS (file-backed, reclaimable); the private memory is what the chunking bounds.
    rss0, priv0 = proc.memory_info().rss, proc.memory_info().private
    _, tracks = api("GET", f"/projects/{long_project}/tracks")
    body = {"kind": "mix", "format": "flac", "bit_depth": 16, "sample_rate": SR, "rate": 0.75, "semitones": 0,
            "layers": [{"track_id": tracks[0]["id"], "name": "original", "label": "Original", "gain": 1.0, "pan": 0.0}]}
    t0 = time.time()
    code, job = api("POST", f"/projects/{long_project}/exports", body)
    peak, ppeak = rss0, priv0
    while code == 202:
        info = proc.memory_info()
        peak, ppeak = max(peak, info.rss), max(ppeak, info.private)
        _, job = api("GET", f"/jobs/{job['id']}")
        if job["status"] in ("completed", "failed", "cancelled"):
            break
        time.sleep(0.5)
    secs = time.time() - t0
    facts["long"] = {"status": job.get("status"), "seconds": secs, "rss_before_mb": rss0 / 2**20, "rss_peak_mb": peak / 2**20,
                     "private_before_mb": priv0 / 2**20, "private_peak_mb": ppeak / 2**20}
    check(job.get("status") == "completed" and ppeak - priv0 < 200 * 2**20,
          f"30-min song at 0.75x: {job.get('status')} in {secs:.0f} s, engine private memory {priv0 / 2**20:.0f} -> peak "
          f"{ppeak / 2**20:.0f} MB (RSS with the mapped PCM {rss0 / 2**20:.0f} -> {peak / 2**20:.0f} MB)")
    api("DELETE", f"/projects/{long_project}")

cdp("Page.captureScreenshot", format="png")
shot = cdp("Page.captureScreenshot", format="png")
(OUT / "studio-export.png").write_bytes(base64.b64decode(shot["data"]))
passed = sum(r["ok"] for r in results)
print(f"\n{passed}/{len(results)} checks passed; results in {OUT / 'export_result.json'}")
sys.exit(0 if passed == len(results) else 1)
