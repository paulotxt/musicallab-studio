// AudioEngine against a fake Web Audio graph with a controllable clock. Verifies what the engine
// asks the audio graph to do (start offsets, loop points, gain) — real decoding/output is covered
// by the in-app verification (docs/TESTING_STRATEGY.md).

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AudioEngine } from "./AudioEngine";
import { EngineMediaAdapter } from "./EngineMediaAdapter";
import type { StretchNode } from "./stretch";

class FakeParam {
  value = 1;
  /** Automation calls after the last cancel, for assertions. */
  events: [string, number, number][] = [];
  setTargetAtTime(v: number, t = 0) {
    this.value = v;
    this.events.push(["target", v, t]);
  }
  cancelScheduledValues() {
    this.events = [];
  }
  setValueAtTime(v: number, t: number) {
    this.events.push(["set", v, t]);
  }
  linearRampToValueAtTime(v: number, t: number) {
    this.events.push(["ramp", v, t]);
  }
  setValueCurveAtTime(curve: Float32Array, t: number) {
    this.events.push(["curve", curve.at(-1)!, t]);
  }
}

/** Records what the engine asks of the Signalsmith node. */
class FakeStretch {
  static last: FakeStretch;
  channelInterpretation = "discrete";
  schedules: Record<string, unknown>[] = [];
  added: { channels: number; frames: number }[] = [];
  drops: (number | undefined)[] = [];
  onTime: (() => void) | null = null;
  constructor(public channels: number) {
    FakeStretch.last = this;
  }
  connect() {}
  disconnect() {}
  schedule(change: Record<string, unknown>) {
    this.schedules.push(change);
    return Promise.resolve();
  }
  addBuffers(buffers: Float32Array[]) {
    this.added.push({ channels: buffers.length, frames: buffers[0]!.length });
    return Promise.resolve(0);
  }
  dropBuffers(to?: number) {
    this.drops.push(to);
    return Promise.resolve({ start: 0, end: 0 });
  }
  latency() {
    return Promise.resolve(0.12);
  }
  setUpdateInterval(_s: number, cb: () => void) {
    this.onTime = cb;
    return Promise.resolve();
  }
}

const RATE = 1000; // fake sample rate: small buffers

function fakeBuffer(duration = 100) {
  const length = duration * RATE;
  const data = new Float32Array(length).map((_, i) => i / RATE); // sample value = its song time
  return { duration, sampleRate: RATE, length, numberOfChannels: 1, getChannelData: () => data };
}

class FakeSource {
  buffer: unknown = null;
  loop = false;
  loopStart = 0;
  loopEnd = 0;
  onended: (() => void) | null = null;
  started: { when: number; offset: number } | null = null;
  stopped = false;
  stopAt: number | null = null;
  connect() {}
  disconnect() {}
  start(when: number, offset: number) {
    this.started = { when, offset };
  }
  stop(when?: number) {
    if (when === undefined) this.stopped = true;
    else this.stopAt = when;
  }
}

class FakeAnalyser {
  fftSize = 2048;
  /** What getFloatTimeDomainData reports. */
  samples: number[] = [];
  connect() {}
  disconnect() {}
  getFloatTimeDomainData(out: Float32Array) {
    out.fill(0);
    out.set(this.samples.slice(0, out.length));
  }
}

class FakeContext {
  static last: FakeContext;
  currentTime = 0;
  state: AudioContextState = "running";
  destination = {};
  sources: FakeSource[] = [];
  gains: { gain: FakeParam; connect(): void; disconnect(): void }[] = [];
  panners: { pan: FakeParam; connect(): void; disconnect(): void }[] = [];
  analysers: FakeAnalyser[] = [];
  createStereoPanner() {
    const p = { pan: new FakeParam(), connect() {}, disconnect() {} };
    p.pan.value = 0;
    this.panners.push(p);
    return p;
  }
  sampleRate = RATE;
  createChannelSplitter() {
    return { connect() {}, disconnect() {} };
  }
  createChannelMerger() {
    return { connect() {}, disconnect() {} };
  }
  createAnalyser() {
    const a = new FakeAnalyser();
    this.analysers.push(a);
    return a;
  }
  constructor() {
    FakeContext.last = this;
  }
  /** The master gain (created first); layer gains follow. */
  get gain() {
    return this.gains[0]!;
  }
  createGain() {
    const g = { gain: new FakeParam(), connect() {}, disconnect() {}, channelCount: 2, channelCountMode: "max", channelInterpretation: "speakers" };
    this.gains.push(g);
    return g;
  }
  createBufferSource() {
    const s = new FakeSource();
    this.sources.push(s);
    return s;
  }
  decodeAudioData() {
    return Promise.resolve(fakeBuffer());
  }
  resume() {
    this.state = "running";
    return Promise.resolve();
  }
  close() {
    this.state = "closed";
    return Promise.resolve();
  }
}

let engine: AudioEngine;
const ctx = () => FakeContext.last;
const active = () => ctx().sources.at(-1)!;

beforeEach(async () => {
  vi.stubGlobal("AudioContext", FakeContext);
  vi.stubGlobal("requestAnimationFrame", () => 1);
  vi.stubGlobal("cancelAnimationFrame", () => {});
  engine = new AudioEngine((_ctx, channels) => Promise.resolve(new FakeStretch(channels) as unknown as StretchNode));
  await engine.load(new ArrayBuffer(8));
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("AudioEngine", () => {
  it("plays from the current position and follows the audio clock", async () => {
    ctx().currentTime = 5;
    await engine.play();
    expect(active().started).toEqual({ when: 5, offset: 0 });
    ctx().currentTime = 7.5;
    expect(engine.position).toBeCloseTo(2.5);
    engine.pause();
    expect(active().stopped).toBe(true);
    ctx().currentTime = 20;
    expect(engine.position).toBeCloseTo(2.5);
    await engine.play();
    expect(active().started?.offset).toBeCloseTo(2.5);
  });

  it("seeks while playing by restarting the source at the new offset", async () => {
    await engine.play();
    const first = active();
    engine.seek(42);
    expect(first.stopped).toBe(true);
    expect(active().started?.offset).toBe(42);
    engine.seek(500);
    expect(active().started?.offset).toBe(100);
  });

  it("stop returns to the start", async () => {
    await engine.play();
    ctx().currentTime = 3;
    engine.stop();
    expect(engine.playing).toBe(false);
    expect(engine.position).toBe(0);
  });

  it("loops with native loop points and jumps into the region", async () => {
    engine.seek(50);
    engine.setLoop({ start: 10, end: 20 });
    expect(engine.position).toBe(10);
    await engine.play();
    expect(active()).toMatchObject({ loop: true, loopStart: 10, loopEnd: 20 });
    expect(active().started?.offset).toBe(10);
    ctx().currentTime += 12;
    expect(engine.position).toBeCloseTo(12);
  });

  it("seeking outside the loop disables it", async () => {
    engine.setLoop({ start: 10, end: 20 });
    const onLoop = vi.fn();
    engine.on("loop", onLoop);
    engine.seek(60);
    expect(engine.loop).toBeNull();
    expect(onLoop).toHaveBeenCalled();
  });

  it("ignores onended from a replaced source and finishes on the real end", async () => {
    await engine.play();
    const first = active();
    engine.seek(10);
    first.onended?.();
    expect(engine.playing).toBe(true);
    const ended = vi.fn();
    engine.on("ended", ended);
    active().onended?.();
    expect(engine.playing).toBe(false);
    expect(engine.position).toBe(100);
    expect(ended).toHaveBeenCalledOnce();
    await engine.play(); // play after the end restarts from 0
    expect(active().started?.offset).toBe(0);
  });

  it("applies volume and mute through the master gain", () => {
    engine.setVolume(0.4);
    expect(ctx().gain.gain.value).toBeCloseTo(0.4);
    engine.setMuted(true);
    expect(ctx().gain.gain.value).toBe(0);
    engine.setMuted(false);
    expect(ctx().gain.gain.value).toBeCloseTo(0.4);
    engine.setVolume(3);
    expect(engine.volume).toBe(1);
  });
});

describe("EngineMediaAdapter", () => {
  it("exposes the engine as a ready media element and forwards events", async () => {
    const media = new EngineMediaAdapter(engine);
    expect(media.readyState).toBe(4);
    expect(media.duration).toBe(100);
    const events: string[] = [];
    for (const e of ["play", "pause", "seeking", "seeked", "timeupdate"] as const) {
      media.addEventListener(e, () => events.push(e));
    }
    const once = vi.fn();
    media.addEventListener("timeupdate", once, { once: true });

    await media.play();
    media.currentTime = 30;
    expect(engine.position).toBeCloseTo(30);
    media.pause();
    expect(media.paused).toBe(true);
    expect(events).toEqual(expect.arrayContaining(["play", "seeking", "seeked", "timeupdate", "pause"]));
    expect(once).toHaveBeenCalledOnce();

    media.volume = 0.5;
    expect(engine.volume).toBe(0.5);
    media.destroy();
    events.length = 0;
    await engine.play();
    expect(events).toEqual([]);
  });

  it("starts every stem layer on the same audio frame and offset", async () => {
    await engine.loadStems([
      { name: "vocals", encoded: new ArrayBuffer(8) },
      { name: "drums", encoded: new ArrayBuffer(8) },
    ]);
    expect(engine.layerNames).toEqual(["original", "vocals", "drums"]);
    ctx().currentTime = 3;
    engine.seek(12);
    await engine.play();
    const started = ctx().sources.slice(-3).map((s) => s.started);
    expect(started).toEqual([
      { when: 3, offset: 12 },
      { when: 3, offset: 12 },
      { when: 3, offset: 12 },
    ]);
    // Changing what is heard does not restart sources.
    const before = ctx().sources.length;
    engine.setLayerLevels({ original: 0, vocals: 1, drums: 0 });
    expect(ctx().sources.length).toBe(before);
    expect(engine.layerLevel("vocals")).toBe(1);
    expect(engine.layerLevel("original")).toBe(0);
  });

  it("mixer changes (gain, pan) ramp params without restarting sources", async () => {
    await engine.loadStems([
      { name: "vocals", encoded: new ArrayBuffer(8) },
      { name: "drums", encoded: new ArrayBuffer(8) },
    ]);
    ctx().currentTime = 2;
    await engine.play();
    const anchor = engine.anchorClock;
    const before = ctx().sources.length;
    engine.setLayerLevels({ vocals: 0.25, drums: 0 });
    engine.setLayerPans({ vocals: -1, drums: 3, original: Number.NaN });
    expect(ctx().sources.length).toBe(before);
    expect(engine.anchorClock).toBe(anchor);
    expect(engine.layerPan("vocals")).toBe(-1);
    expect(engine.layerPan("drums")).toBe(1); // clamped
    expect(engine.layerPan("original")).toBe(0); // NaN ignored
    // Layer order of creation: original, vocals, drums → panners[1] is vocals.
    expect(ctx().panners[1]?.pan.value).toBe(-1);
  });

  it("meters report the peak per channel of a layer and of the master", async () => {
    await engine.loadStems([{ name: "vocals", encoded: new ArrayBuffer(8) }]);
    // Analysers in creation order: master L/R, original L/R, vocals L/R.
    const [masterL, masterR, , , vocalsL, vocalsR] = ctx().analysers;
    masterL!.samples = [0.1, -0.6, 0.2];
    masterR!.samples = [1.2];
    vocalsL!.samples = [-0.3];
    vocalsR!.samples = [0];
    expect(engine.meter("master")).toEqual({ left: expect.closeTo(0.6), right: expect.closeTo(1.2) });
    expect(engine.meter("vocals")).toEqual({ left: expect.closeTo(0.3), right: 0 });
    expect(engine.meter("nope")).toBeNull();
    expect(engine.measurePeak()).toBeCloseTo(1.2);
  });

  it("adding stems while playing restarts all layers at the current position", async () => {
    ctx().currentTime = 1;
    await engine.play();
    ctx().currentTime = 4;
    await engine.loadStems([{ name: "bass", encoded: new ArrayBuffer(8) }]);
    const [a, b] = ctx().sources.slice(-2);
    expect(a?.started).toEqual({ when: 4, offset: 3 });
    expect(b?.started).toEqual({ when: 4, offset: 3 });
    expect(engine.layerLevel("bass")).toBe(0); // silent until a listening mode enables it
    engine.unloadStems();
    expect(engine.layerNames).toEqual(["original"]);
    expect(ctx().sources.at(-1)?.started).toEqual({ when: 4, offset: 3 });
  });
});

describe("AudioEngine speed and pitch (Phase 05)", () => {
  const node = () => FakeStretch.last;
  const lastSchedule = () => node().schedules.at(-1)!;

  it("stays on the bit-exact source path at 1x / 0 st", async () => {
    await engine.setTempo(1, 0);
    await engine.play();
    expect(engine.stretchInfo.path).toBe("direct");
    expect(FakeStretch.last).toBeUndefined();
  });

  it("plays through one stretch node, scheduled latency ahead, and advances at the speed", async () => {
    await engine.loadStems([{ name: "vocals", encoded: new ArrayBuffer(8) }]);
    await engine.setTempo(0.75, 3);
    expect(node().channels).toBe(14);
    ctx().currentTime = 10;
    engine.seek(40);
    const sourcesBefore = ctx().sources.length;
    await engine.play();
    expect(ctx().sources.length).toBe(sourcesBefore); // no buffer sources on this path
    expect(engine.stretchInfo.path).toBe("stretch");
    const when = 10 + 0.12 + 0.03;
    const base = 40 - 0.25;
    expect(lastSchedule()).toMatchObject({ active: true, rate: 0.75, semitones: 3, loopStart: 0, loopEnd: 0 });
    expect(lastSchedule()["output"]).toBeCloseTo(when);
    expect(lastSchedule()["input"]).toBeCloseTo(40 - base);
    // Window: 2 layers × 2 channels, from 0.25 s before the start, 12 s × rate ahead.
    expect(node().added.every((a) => a.channels === 4)).toBe(true);
    // Whole 10 s buffers until 40 + 12 × 0.75 = 49 s is covered.
    expect(node().added.map((a) => a.frames)).toEqual([10 * RATE]);
    expect(engine.stretchInfo.held?.start).toBeCloseTo(base);
    expect(engine.stretchInfo.held?.end).toBeGreaterThanOrEqual(49);
    expect(engine.position).toBe(40); // frozen until the scheduled start
    ctx().currentTime = when + 4;
    expect(engine.position).toBeCloseTo(43);
  });

  it("changing speed while stretched re-anchors without a jump", async () => {
    await engine.setTempo(0.5, 0);
    await engine.play();
    const start = engine.transport.anchorClock;
    ctx().currentTime = start + 2; // position 1.0
    await engine.setTempo(1.5, -2);
    const when = start + 2 + 0.15;
    const s = lastSchedule();
    expect(s["output"]).toBeCloseTo(when);
    expect(s).toMatchObject({ rate: 1.5, semitones: -2, active: true });
    expect(engine.position).toBeCloseTo(1.0); // still at 0.5x until `when`
    ctx().currentTime = when;
    expect(engine.position).toBeCloseTo(1.075);
    ctx().currentTime = when + 2;
    expect(engine.position).toBeCloseTo(4.075);
  });

  it("a second change before the first takes effect replaces it at the same time", async () => {
    await engine.setTempo(0.5, 0);
    await engine.play();
    const start = engine.transport.anchorClock;
    ctx().currentTime = start + 1;
    await engine.setTempo(0.8, 0);
    const first = lastSchedule()["output"] as number;
    ctx().currentTime = start + 1.05; // before `first`
    await engine.setTempo(0.9, 0);
    expect(lastSchedule()["output"]).toBeCloseTo(first);
    expect(engine.transport.leadRate).toBe(0.5);
  });

  it("switches direct → stretch → direct with a scheduled crossfade and continuous position", async () => {
    ctx().currentTime = 5;
    await engine.play();
    const source = active();
    ctx().currentTime = 8; // position 3
    await engine.setTempo(1.25, 0);
    const when = 8.15;
    expect(engine.stretchInfo.path).toBe("stretch");
    expect(lastSchedule()["output"]).toBeCloseTo(when);
    expect(lastSchedule()["input"]).toBeCloseTo(3.15 - (3.15 - 0.25));
    expect(source.stopAt).toBeCloseTo(when + 0.02); // fades, then stops
    expect(source.stopped).toBe(false);
    expect(engine.position).toBeCloseTo(3); // still 1x until `when`
    ctx().currentTime = 8.1;
    expect(engine.position).toBeCloseTo(3.1);
    ctx().currentTime = when + 1;
    expect(engine.position).toBeCloseTo(4.4);

    await engine.setTempo(1, 0);
    const back = when + 1 + 0.15;
    expect(engine.stretchInfo.path).toBe("direct");
    expect(active().started?.when).toBeCloseTo(back);
    expect(active().started?.offset).toBeCloseTo(4.4 + 0.15 * 1.25);
    expect(lastSchedule()).toMatchObject({ active: false });
    expect(lastSchedule()["output"]).toBeCloseTo(back + 0.03);
  });

  it("loops through the node's loop points and holds the whole region", async () => {
    await engine.setTempo(0.75, 0);
    engine.setLoop({ start: 10, end: 50 });
    await engine.play();
    const s = lastSchedule();
    const base = 10 - 0.25;
    expect(s["loopStart"]).toBeCloseTo(10 - base);
    expect(s["loopEnd"]).toBeCloseTo(50 - base);
    expect(engine.stretchInfo.held?.end).toBeGreaterThanOrEqual(50);
  });

  it("refills ahead and releases audio behind from the worklet's time callback", async () => {
    await engine.setTempo(1.5, 0);
    await engine.play();
    const start = engine.transport.anchorClock;
    ctx().currentTime = start + 20; // position 30
    node().onTime?.();
    expect(engine.stretchInfo.held?.end).toBeGreaterThanOrEqual(30 + 30 * 1.5);
    expect(node().drops.at(-1)).toBeGreaterThan(0); // dropped buffers before 25 s
    ctx().currentTime = start + 100; // past the end
    node().onTime?.();
    expect(engine.playing).toBe(false);
    expect(engine.position).toBe(100);
  });

  it("pausing silences the node and keeps the position", async () => {
    await engine.setTempo(0.5, 0);
    await engine.play();
    ctx().currentTime = engine.transport.anchorClock + 4;
    engine.pause();
    expect(lastSchedule()).toMatchObject({ active: false });
    expect(engine.position).toBeCloseTo(2);
    expect(engine.stretchInfo.path).toBeNull();
  });

  it("clamps speed and pitch, and a new song starts at 1x", async () => {
    await engine.setTempo(9, -40);
    expect([engine.rate, engine.semitones]).toEqual([1.5, -12]);
    await engine.load(new ArrayBuffer(8));
    expect([engine.rate, engine.semitones]).toEqual([1, 0]);
  });

  it("returns to 1x and reports why when the stretch node cannot load", async () => {
    const broken = new AudioEngine(() => Promise.reject(new Error("CSP: wasm bloqueado")));
    await broken.load(new ArrayBuffer(8));
    await expect(broken.setTempo(0.8, 0)).rejects.toThrow("wasm");
    expect([broken.rate, broken.semitones]).toEqual([1, 0]);
    expect(broken.stretchError).toContain("wasm");
    await broken.play();
    expect(broken.stretchInfo.path).toBe("direct");
  });
});
