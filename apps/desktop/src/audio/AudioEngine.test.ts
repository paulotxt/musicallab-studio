// AudioEngine against a fake Web Audio graph with a controllable clock. Verifies what the engine
// asks the audio graph to do (start offsets, loop points, gain) — real decoding/output is covered
// by the in-app verification (docs/TESTING_STRATEGY.md).

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AudioEngine } from "./AudioEngine";
import { EngineMediaAdapter } from "./EngineMediaAdapter";

class FakeParam {
  value = 1;
  setTargetAtTime(v: number) {
    this.value = v;
  }
}

class FakeSource {
  buffer: unknown = null;
  loop = false;
  loopStart = 0;
  loopEnd = 0;
  onended: (() => void) | null = null;
  started: { when: number; offset: number } | null = null;
  stopped = false;
  connect() {}
  disconnect() {}
  start(when: number, offset: number) {
    this.started = { when, offset };
  }
  stop() {
    this.stopped = true;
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
  createChannelSplitter() {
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
    const g = { gain: new FakeParam(), connect() {}, disconnect() {} };
    this.gains.push(g);
    return g;
  }
  createBufferSource() {
    const s = new FakeSource();
    this.sources.push(s);
    return s;
  }
  decodeAudioData() {
    return Promise.resolve({ duration: 100, sampleRate: 44100 });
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
  engine = new AudioEngine();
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
