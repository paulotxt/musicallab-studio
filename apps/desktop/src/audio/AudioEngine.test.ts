// AudioEngine against a fake Web Audio graph with a controllable clock. Verifies what the engine
// asks the audio graph to do (player/stretch messages, loop points, gains) — real output is
// covered by the in-app verification (docs/TESTING_STRATEGY.md).

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AudioEngine } from "./AudioEngine";
import { EngineMediaAdapter } from "./EngineMediaAdapter";
import type { PlayerFactory, PlayerNode } from "./pcmPlayer";
import type { PlayerMessage, PlayerReport } from "./pcmPlayerCore";
import type { PcmLayerSource } from "./pcmSource";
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
  static last: FakeStretch | undefined;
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

/** Records the messages sent to the PCM player worklet. */
class FakePlayer {
  static last: FakePlayer;
  messages: PlayerMessage[] = [];
  port = {
    postMessage: (m: PlayerMessage) => this.messages.push(m),
    onmessage: null as ((event: MessageEvent<PlayerReport>) => void) | null,
  };
  constructor(public channels: number) {
    FakePlayer.last = this;
  }
  connect() {}
  disconnect() {}
  plays() {
    return this.messages.filter((m): m is Extract<PlayerMessage, { type: "play" }> => m.type === "play");
  }
  lastOf(type: PlayerMessage["type"]) {
    return this.messages.filter((m) => m.type === type).at(-1);
  }
  heldBlocks() {
    const held = new Set<number>();
    for (const m of this.messages) {
      if (m.type === "block") held.add(m.index);
      else if (m.type === "drop") m.indices.forEach((i) => held.delete(i));
      else if (m.type === "clear") held.clear();
    }
    return [...held].sort((a, b) => a - b);
  }
  report(frame = 0) {
    this.port.onmessage?.({ data: { type: "time", frame, position: 0, underruns: 0, blocks: 0 } } as MessageEvent<PlayerReport>);
  }
}

const fakePlayer: PlayerFactory = (_ctx, channels) => Promise.resolve(new FakePlayer(channels) as unknown as PlayerNode);
const fakeStretch = (_ctx: BaseAudioContext, channels: number) => Promise.resolve(new FakeStretch(channels) as unknown as StretchNode);

const RATE = 1000; // fake sample rate: small blocks of audio

/** A layer of `seconds` of silence; `gate` (if set) holds every read until it resolves. */
function layer(seconds = 100, gate?: () => Promise<void>): PcmLayerSource {
  return {
    frames: seconds * RATE,
    read: async (_start, count) => {
      if (gate) await gate();
      return [new Float32Array(count), new Float32Array(count)];
    },
  };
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
  gains: { gain: FakeParam; connect(): void; disconnect(): void }[] = [];
  panners: { pan: FakeParam; connect(): void; disconnect(): void }[] = [];
  analysers: FakeAnalyser[] = [];
  sampleRate = RATE;
  createStereoPanner() {
    const p = { pan: new FakeParam(), connect() {}, disconnect() {} };
    p.pan.value = 0;
    this.panners.push(p);
    return p;
  }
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
  /** The master gain (created first). */
  get gain() {
    return this.gains[0]!;
  }
  createGain() {
    const g = { gain: new FakeParam(), connect() {}, disconnect() {}, channelCount: 2, channelCountMode: "max", channelInterpretation: "speakers" };
    this.gains.push(g);
    return g;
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
const player = () => FakePlayer.last;
/** Lets pending reads and async steps finish. */
const settle = () => new Promise((resolve) => setTimeout(resolve, 0));

beforeEach(async () => {
  FakeStretch.last = undefined;
  vi.stubGlobal("AudioContext", FakeContext);
  vi.stubGlobal("requestAnimationFrame", () => 1);
  vi.stubGlobal("cancelAnimationFrame", () => {});
  engine = new AudioEngine(fakeStretch, fakePlayer);
  await engine.load(layer());
  await settle();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("AudioEngine", () => {
  it("plays from the current position on the exact frame and follows the audio clock", async () => {
    ctx().currentTime = 5;
    await engine.play();
    expect(player().lastOf("play")).toMatchObject({ output: 5020, input: 0, loopStart: 0, loopEnd: 0, total: 100_000 });
    expect(engine.anchorClock).toBeCloseTo(5.02);
    expect(engine.position).toBe(0); // until the scheduled frame
    ctx().currentTime = 7.52;
    expect(engine.position).toBeCloseTo(2.5);
    engine.pause();
    expect(player().messages.at(-1)).toEqual({ type: "stop", output: 7520 });
    ctx().currentTime = 20;
    expect(engine.position).toBeCloseTo(2.5);
    await engine.play();
    expect(player().lastOf("play")).toMatchObject({ input: 2500, output: 20_020 });
  });

  it("seeks while playing by stopping and restarting the player at the new frame", async () => {
    await engine.play();
    engine.seek(42);
    await settle();
    expect(player().lastOf("play")).toMatchObject({ input: 42_000 });
    engine.seek(500);
    await settle();
    expect(player().lastOf("play")).toMatchObject({ input: 100_000 });
  });

  it("a newer seek wins over one still loading", async () => {
    await engine.play();
    const before = player().plays().length;
    engine.seek(10);
    engine.seek(20);
    await settle();
    expect(player().plays().slice(before).map((p) => p.input)).toEqual([20_000]);
  });

  it("stop returns to the start", async () => {
    await engine.play();
    ctx().currentTime = 3;
    engine.stop();
    expect(engine.playing).toBe(false);
    expect(engine.position).toBe(0);
  });

  it("loops with the player's loop points and jumps into the region", async () => {
    engine.seek(50);
    engine.setLoop({ start: 10, end: 20 });
    expect(engine.position).toBe(10);
    await engine.play();
    expect(player().lastOf("play")).toMatchObject({ input: 10_000, loopStart: 10_000, loopEnd: 20_000 });
    ctx().currentTime = engine.anchorClock + 12;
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

  it("finishes on the real end, noticed by the player's reports", async () => {
    await engine.play();
    const ended = vi.fn();
    engine.on("ended", ended);
    ctx().currentTime = engine.anchorClock + 50;
    player().report();
    expect(engine.playing).toBe(true);
    ctx().currentTime = engine.anchorClock + 100;
    player().report();
    expect(engine.playing).toBe(false);
    expect(engine.position).toBe(100);
    expect(ended).toHaveBeenCalledOnce();
    await engine.play(); // play after the end restarts from 0
    expect(player().lastOf("play")).toMatchObject({ input: 0 });
  });

  it("waits for the first block: the anchor moves to when the audio is there", async () => {
    let open!: () => void;
    const gate = new Promise<void>((resolve) => (open = resolve));
    await engine.load(layer(100, () => gate));
    ctx().currentTime = 1;
    const playing = engine.play();
    await settle();
    expect(engine.anchorClock).toBeCloseTo(1.02);
    expect(player().plays()).toHaveLength(0);
    ctx().currentTime = 1.5; // the read took 0.5 s
    open();
    await playing;
    expect(engine.anchorClock).toBeCloseTo(1.52);
    expect(player().lastOf("play")).toMatchObject({ output: 1520, input: 0 });
    expect(engine.position).toBe(0);
  });

  it("holds only the blocks around the position, and preloads them while paused", async () => {
    await engine.load(layer(1000)); // 1,000,000 frames = 8 blocks of 128,000
    await settle();
    expect(player().heldBlocks()).toEqual([0]);
    engine.seek(500); // 500,000-520,000 ahead, 497,000 behind
    await settle();
    expect(player().heldBlocks()).toEqual([3, 4]);
    expect(engine.memory).toMatchObject({ playerBlocks: 2, playerBytes: 2 * 128_000 * 2 * 4 });
    await engine.play();
    ctx().currentTime = engine.anchorClock + 30; // position 530
    player().report();
    await settle();
    expect(player().heldBlocks()).toEqual([4]);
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

  it("plays every stem layer from one node, so all start on the same frame", async () => {
    await engine.loadStems([
      { name: "vocals", source: layer() },
      { name: "drums", source: layer() },
    ]);
    await settle();
    expect(engine.layerNames).toEqual(["original", "vocals", "drums"]);
    const block = player().messages.filter((m) => m.type === "block").at(-1) as Extract<PlayerMessage, { type: "block" }>;
    expect(block.channels).toHaveLength(6);
    ctx().currentTime = 3;
    engine.seek(12);
    const before = player().plays().length;
    await engine.play();
    expect(player().plays().slice(before)).toEqual([expect.objectContaining({ output: 3020, input: 12_000 })]);
    // Changing what is heard does not restart playback.
    engine.setLayerLevels({ original: 0, vocals: 1, drums: 0 });
    expect(player().plays().length).toBe(before + 1);
    expect(engine.layerLevel("vocals")).toBe(1);
    expect(engine.layerLevel("original")).toBe(0);
  });

  it("mixer changes (gain, pan) ramp params without restarting playback", async () => {
    await engine.loadStems([
      { name: "vocals", source: layer() },
      { name: "drums", source: layer() },
    ]);
    ctx().currentTime = 2;
    await engine.play();
    const anchor = engine.anchorClock;
    const before = player().plays().length;
    engine.setLayerLevels({ vocals: 0.25, drums: 0 });
    engine.setLayerPans({ vocals: -1, drums: 3, original: Number.NaN });
    expect(player().plays().length).toBe(before);
    expect(engine.anchorClock).toBe(anchor);
    expect(engine.layerPan("vocals")).toBe(-1);
    expect(engine.layerPan("drums")).toBe(1); // clamped
    expect(engine.layerPan("original")).toBe(0); // NaN ignored
    // Layer order of creation: original, vocals, drums → panners[1] is vocals.
    expect(ctx().panners[1]?.pan.value).toBe(-1);
  });

  it("meters report the peak per channel of a layer and of the master", async () => {
    await engine.loadStems([{ name: "vocals", source: layer() }]);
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
    ctx().currentTime = 4.02;
    await engine.loadStems([{ name: "bass", source: layer() }]);
    expect(player().lastOf("play")).toMatchObject({ output: 4040, input: 3000 });
    expect(engine.layerLevel("bass")).toBe(0); // silent until a listening mode enables it
    engine.unloadStems();
    await settle();
    expect(engine.layerNames).toEqual(["original"]);
    expect(player().lastOf("play")).toMatchObject({ output: 4040, input: 3000 });
  });

  it("reads a layer's PCM for verification", async () => {
    const [left, right] = (await engine.readLayer("original", 1, 0.5))!;
    expect(left).toHaveLength(500);
    expect(right).toHaveLength(500);
    expect(await engine.readLayer("nope", 0, 1)).toBeNull();
    expect(engine.layerFrames("original")).toBe(100_000);
  });
});

describe("AudioEngine speed and pitch (Phase 05)", () => {
  const node = () => FakeStretch.last!;
  const lastSchedule = () => node().schedules.at(-1)!;

  it("stays on the PCM player at 1x / 0 st", async () => {
    await engine.setTempo(1, 0);
    await engine.play();
    expect(engine.stretchInfo.path).toBe("direct");
    expect(FakeStretch.last).toBeUndefined();
  });

  it("plays through one stretch node, scheduled latency ahead, and advances at the speed", async () => {
    await engine.loadStems([{ name: "vocals", source: layer() }]);
    await engine.setTempo(0.75, 3);
    expect(node().channels).toBe(14);
    ctx().currentTime = 10;
    engine.seek(40);
    const playsBefore = player().plays().length;
    await engine.play();
    expect(player().plays().length).toBe(playsBefore); // the player stays silent on this path
    expect(engine.stretchInfo.path).toBe("stretch");
    const when = 10 + 0.12 + 0.03;
    const base = 40 - 0.25;
    expect(lastSchedule()).toMatchObject({ active: true, rate: 0.75, semitones: 3, loopStart: 0, loopEnd: 0 });
    expect(lastSchedule()["output"]).toBeCloseTo(when);
    expect(lastSchedule()["input"]).toBeCloseTo(40 - base);
    await settle();
    // Window: 2 layers × 2 channels, from 0.25 s before the start; first 2 s × rate, then up to 12 s × rate.
    expect(node().added.every((a) => a.channels === 4)).toBe(true);
    expect(node().added.map((a) => a.frames)).toEqual([1750, 7500]);
    expect(engine.stretchInfo.held?.start).toBeCloseTo(base);
    expect(engine.stretchInfo.held?.end).toBeCloseTo(49);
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
    ctx().currentTime = 8.02; // position 3
    await engine.setTempo(1.25, 0);
    const when = 8.17;
    expect(engine.stretchInfo.path).toBe("stretch");
    expect(lastSchedule()["output"]).toBeCloseTo(when);
    expect(lastSchedule()["input"]).toBeCloseTo(3.15 - (3 - 0.25));
    expect(player().messages.at(-1)).toEqual({ type: "stop", output: 8190 }); // fades, then stops
    expect(engine.position).toBeCloseTo(3); // still 1x until `when`
    ctx().currentTime = 8.12;
    expect(engine.position).toBeCloseTo(3.1);
    ctx().currentTime = when + 1;
    expect(engine.position).toBeCloseTo(4.4);

    await engine.setTempo(1, 0);
    const back = when + 1 + 0.15;
    expect(engine.stretchInfo.path).toBe("direct");
    expect(player().lastOf("play")).toMatchObject({ output: Math.round(back * RATE), input: Math.round((4.4 + 0.15 * 1.25) * RATE) });
    expect(lastSchedule()).toMatchObject({ active: false });
    expect(lastSchedule()["output"]).toBeCloseTo(back + 0.03);
  });

  it("each path releases its audio once the other has taken over", async () => {
    await engine.play();
    await engine.setTempo(0.8, 0);
    await settle();
    expect(player().heldBlocks()).toEqual([0]);
    ctx().currentTime = engine.anchorClock + 1;
    player().report(); // stretch playing, fade done: the player lets go
    expect(player().heldBlocks()).toEqual([]);
    await engine.setTempo(1, 0);
    await settle();
    expect(engine.memory.stretchFrames).toBeGreaterThan(0);
    ctx().currentTime = engine.anchorClock + 1;
    player().report(); // direct again: the stretch window is cleared
    expect(engine.memory.stretchFrames).toBe(0);
    expect(player().heldBlocks()).toEqual([0]);
  });

  it("loops through the node's loop points and holds the whole region", async () => {
    await engine.setTempo(0.75, 0);
    engine.setLoop({ start: 10, end: 50 });
    await engine.play();
    await settle();
    const s = lastSchedule();
    const base = 10 - 0.25;
    expect(s["loopStart"]).toBeCloseTo(10 - base);
    expect(s["loopEnd"]).toBeCloseTo(50 - base);
    expect(engine.stretchInfo.held?.end).toBeGreaterThanOrEqual(50);
  });

  it("refills ahead and releases audio behind from the worklet's time callback", async () => {
    await engine.setTempo(1.5, 0);
    await engine.play();
    await settle();
    const start = engine.transport.anchorClock;
    ctx().currentTime = start + 20; // position 30
    node().onTime?.();
    await settle();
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
    await engine.load(layer());
    expect([engine.rate, engine.semitones]).toEqual([1, 0]);
  });

  it("returns to 1x and reports why when the stretch node cannot load", async () => {
    const broken = new AudioEngine(() => Promise.reject(new Error("CSP: wasm bloqueado")), fakePlayer);
    await broken.load(layer());
    await expect(broken.setTempo(0.8, 0)).rejects.toThrow("wasm");
    expect([broken.rate, broken.semitones]).toEqual([1, 0]);
    expect(broken.stretchError).toContain("wasm");
    await broken.play();
    expect(broken.stretchInfo.path).toBe("direct");
  });
});
