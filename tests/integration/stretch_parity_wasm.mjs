// Runs the playback WASM (node_modules signalsmith-stretch 1.3.2) with the worklet buffer-mode loop
// (web-wrapper.js process()) on planar float32 input. Used by stretch_parity.py (ADR-022).
import fs from "node:fs"; import vm from "node:vm";
const [,, mjsPath, inPath, outPath, C, SR, RATE, SEMIS] = process.argv;
const channels = +C, sr = +SR, rate = +RATE, semis = +SEMIS;
let src = fs.readFileSync(mjsPath, "utf8");
src = src.slice(0, src.indexOf("function registerWorkletProcessor")) + "\nglobalThis.__factory = SignalsmithStretch;";
const ctx = { WebAssembly, console, TextDecoder, Uint8Array, Float32Array, atob, globalThis: null };
ctx.globalThis = ctx; vm.createContext(ctx); vm.runInContext(src, ctx);
const m = await ctx.__factory();
m._main?.();
const raw = new Float32Array(fs.readFileSync(inPath).buffer.slice(0));
const frames = raw.length / channels;
const input = Array.from({ length: channels }, (_, c) => raw.subarray(c * frames, (c + 1) * frames));
m._presetDefault(channels, sr);
const inLat = m._inputLatency(), outLat = m._outputLatency(), bufLen = inLat + outLat;
const ptr = m._setBuffers(channels, bufLen);
const heap = () => m.HEAP8.buffer;
const B = 128, outFrames = Math.floor(frames / rate);
const out = Array.from({ length: channels }, () => new Float32Array(outFrames + B));
for (let k = 0; k * B < outFrames; k++) {
  m._setTransposeSemitones(semis, 8000 / sr); m._setFormantSemitones(0, false); m._setFormantBase(0);
  const outputTime = (k * B) / sr + outLat / sr;
  const inputTime = outputTime * rate + inLat / sr;
  const end = Math.round(inputTime * sr);
  for (let c = 0; c < channels; c++) {
    const buf = new Float32Array(heap(), ptr + bufLen * 4 * c, bufLen);
    for (let i = 0; i < bufLen; i++) { const f = end - bufLen + i; buf[i] = f >= 0 && f < frames ? input[c][f] : 0; }
  }
  m._seek(bufLen, rate); m._process(0, B);
  for (let c = 0; c < channels; c++) out[c].set(new Float32Array(heap(), ptr + bufLen * 4 * (c + channels), B), k * B);
}
const res = new Float32Array(channels * outFrames);
for (let c = 0; c < channels; c++) res.set(out[c].subarray(0, outFrames), c * outFrames);
fs.writeFileSync(outPath, Buffer.from(res.buffer));
console.log(JSON.stringify({ inLat, outLat, bufLen, outFrames }));
