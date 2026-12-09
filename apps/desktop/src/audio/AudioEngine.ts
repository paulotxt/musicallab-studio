// Playback engine. One AudioContext and a master GainNode for volume/mute. Each loaded layer
// (the original song, then optionally one per stem, Phase 03) has its own GainNode,
// StereoPannerNode and level meter (Phase 04 mixer).
//
// Decoding on demand (ADR-019): no layer is decoded whole in memory any more. The engine
// (Python) writes each layer once as raw float32 PCM at the context's rate (the playback cache)
// and the layers here are readers of those files (PcmLayerSource). Two paths play them:
// - "direct": at 1x and 0 semitones, the PCM player AudioWorklet (pcmPlayerCore.ts): blocks of
//   the song around the play position, every layer as a channel pair of one node, started on the
//   exact frame. At 1x the output is the PCM itself.
// - "stretch" (Phase 05, ADR-018): otherwise, ONE Signalsmith Stretch node, same channel layout,
//   fed from the same files in 10 s pieces (stretch.ts).
// Both nodes are split back into the per-layer gain/pan/meter chains, so stems stay aligned and
// the mixer works on either path. Switching paths while playing is scheduled `latency` ahead
// and crossfaded (equal power, the paths are not phase-coherent).
//
// The audio clock (AudioContext.currentTime) is the only time source (ADR-011). Song position =
// anchor + (clock - anchorClock) x rate. A start is anchored at once (a little ahead of the
// clock); if its audio is not loaded in time, the anchor moves to when it is, so the position
// shown never runs ahead of the sound.

import {
  BLOCK_FRAMES,
  BlockFeeder,
  blocksFor,
  PLAYER_AHEAD_SECONDS,
  PLAYER_BEHIND_SECONDS,
  type PlayerFactory,
  type PlayerNode,
  playRanges,
} from "./pcmPlayer";
import type { PlayerReport } from "./pcmPlayerCore";
import { type PcmLayerSource, readLayers } from "./pcmSource";
import {
  AHEAD_SECONDS,
  BEHIND_SECONDS,
  clampRate,
  clampSemitones,
  isUnity,
  MAX_STRETCH_LAYERS,
  STRETCH_CHANNELS,
  type StretchFactory,
  type StretchNode,
  StretchWindow,
} from "./stretch";
import {
  clampTime,
  initialState,
  isInsideLoop,
  type LoopRegion,
  normalizeLoop,
  positionAt,
  reachedEnd,
  type TransportState,
} from "./transport";

/** "anchor": the song-position ↔ audio-clock mapping changed (start, stop, seek, speed, loop). */
export type AudioEngineEvent =
  | "load" | "play" | "pause" | "seek" | "timeupdate" | "ended" | "volume" | "loop" | "tempo" | "anchor";

type Listener = () => void;

export const ORIGINAL_LAYER = "original";

export const MASTER_METER = "master";

/** Peak of the last ~43 ms per output channel, linear (1.0 = 0 dBFS). */
export interface MeterReading {
  left: number;
  right: number;
}

/** Post-fader, post-pan level tap: a splitter feeding one AnalyserNode per stereo channel. */
interface Meter {
  splitter: ChannelSplitterNode;
  analysers: [AnalyserNode, AnalyserNode];
  data: Float32Array<ArrayBuffer>;
}

// Graph per layer: (player splitter | stretch splitter) → merger → gain (fader × mute/solo ×
// compensation) → panner → master, with the panner also feeding the layer's meter.
// Master → destination, plus the master meter.
interface Layer {
  source: PcmLayerSource;
  merger: ChannelMergerNode;
  gain: GainNode;
  panner: StereoPannerNode;
  meter: Meter;
  /** Target gain (0 = silent). */
  level: number;
  /** −1 (left) … 1 (right). */
  pan: number;
}

/** A multichannel node → gain (path select) → splitter → one merger per layer. */
interface PathOutput {
  gain: GainNode;
  splitter: ChannelSplitterNode;
}

interface PlayerHost extends PathOutput {
  node: PlayerNode;
  feeder: BlockFeeder;
}

interface StretchHost extends PathOutput {
  node: StretchNode;
  window: StretchWindow;
  /** Seconds the node needs to be scheduled ahead (0.12 s). */
  latency: number;
}

type Path = "direct" | "stretch";

/** In-app verification: what the engine holds in memory (ADR-019). */
export interface MemoryInfo {
  /** Blocks held by the PCM player, and their bytes. */
  playerBlocks: number;
  playerBytes: number;
  /** Song frames held by the stretch node, and their bytes. */
  stretchFrames: number;
  stretchBytes: number;
  /** Frames the player played as silence because a block was late (since the node was made). */
  underruns: number;
}

const METER_FFT = 2048;
/** Crossfade between the direct and stretch paths. */
const FADE_SECONDS = 0.02;
/** Margin added to the stretch node latency when scheduling ahead. */
const LEAD_MARGIN_SECONDS = 0.03;
/** How far ahead of the clock a direct start is scheduled (the port message must arrive first). */
const DIRECT_LEAD_SECONDS = 0.02;
/** Audio fed before the start position (the stretcher looks back ~0.1 s). */
const PREROLL_SECONDS = 0.25;
/** Fed and awaited before a stretch start; the rest follows in the background. */
const FIRST_STRETCH_FEED_SECONDS = 2;
/** Fed right after the start; the update callback tops up to AHEAD_SECONDS. */
const STRETCH_FEED_SECONDS = 12;
const FADE_STEPS = 64;

function fadeCurve(out: boolean): Float32Array<ArrayBuffer> {
  const curve = new Float32Array(FADE_STEPS);
  for (let i = 0; i < FADE_STEPS; i++) {
    const x = (i / (FADE_STEPS - 1)) * (Math.PI / 2);
    curve[i] = out ? Math.cos(x) : Math.sin(x);
  }
  return curve;
}

/** Equal-power fade of a 0/1 path gain starting at `when`. */
function scheduleFade(param: AudioParam, now: number, when: number, out: boolean): void {
  param.cancelScheduledValues(now);
  param.setValueAtTime(out ? 1 : 0, now);
  param.setValueCurveAtTime(fadeCurve(out), when, FADE_SECONDS);
}

function setNow(param: AudioParam, now: number, value: number): void {
  param.cancelScheduledValues(now);
  param.setValueAtTime(value, now);
}

export class AudioEngine {
  private ctx: AudioContext | null = null;
  private master: GainNode | null = null;
  private masterMeter: Meter | null = null;
  private layers = new Map<string, Layer>();
  private path: Path | null = null;
  private state: TransportState = initialState(0);
  private listeners = new Map<AudioEngineEvent, Set<Listener>>();
  private frame = 0;
  private _volume = 1;
  private _muted = false;
  private _rate = 1;
  private _semitones = 0;
  private player: PlayerHost | null = null;
  private playerReady: Promise<PlayerHost> | null = null;
  private lastReport: PlayerReport | null = null;
  private stretch: StretchHost | null = null;
  private stretchReady: Promise<StretchHost> | null = null;
  private _stretchError: string | null = null;
  /** Bumped by every start/stop/switch: async steps of an older one give up. */
  private op = 0;
  private totalFrames = 0;

  constructor(
    private readonly createStretch: StretchFactory,
    private readonly createPlayer: PlayerFactory,
  ) {}

  // -- events -------------------------------------------------------------------------------
  on(event: AudioEngineEvent, listener: Listener): () => void {
    let set = this.listeners.get(event);
    if (!set) {
      set = new Set();
      this.listeners.set(event, set);
    }
    set.add(listener);
    return () => set.delete(listener);
  }

  private emit(event: AudioEngineEvent): void {
    for (const listener of [...(this.listeners.get(event) ?? [])]) listener();
  }

  // -- loading ------------------------------------------------------------------------------
  private context(): AudioContext {
    if (!this.ctx) {
      this.ctx = new AudioContext({ latencyHint: "interactive" });
      this.master = this.ctx.createGain();
      this.master.connect(this.ctx.destination);
      this.masterMeter = this.makeMeter(this.master);
      this.applyGain();
    }
    return this.ctx;
  }

  /** The AudioContext's sample rate: the rate the playback PCM must be decoded at. */
  get contextSampleRate(): number {
    return this.context().sampleRate;
  }

  /** Loads the song (its PCM at the context rate). Replaces any loaded song and stems. */
  async load(original: PcmLayerSource): Promise<void> {
    this.unload();
    const host = await this.ensurePlayer();
    this.layers.set(ORIGINAL_LAYER, this.makeLayer(original, 1));
    this.totalFrames = original.frames;
    this.relayer(host);
    this.state = initialState(original.frames / this.context().sampleRate);
    // Speed and pitch belong to the song being practised: a new song starts at 1x, 0 st.
    if (!isUnity(this._rate, this._semitones)) {
      this._rate = 1;
      this._semitones = 0;
      this.emit("tempo");
    }
    this.prefetch(0);
    this.emit("load");
    this.emit("timeupdate");
  }

  /**
   * Adds stem layers (silent until `setLayerLevels`). If playing, playback restarts at the
   * current position so the new layers share the anchor of the others.
   */
  async loadStems(stems: { name: string; source: PcmLayerSource }[]): Promise<void> {
    if (!this.layers.has(ORIGINAL_LAYER)) throw new Error("Carregue a música antes dos stems");
    if (stems.some((s) => s.name === ORIGINAL_LAYER)) throw new Error("Nome de stem reservado");
    const host = await this.ensurePlayer();
    const wasPlaying = this.state.playing;
    const position = this.position;
    if (wasPlaying) this.stopPlayback();
    this.removeStemLayers();
    for (const { name, source } of stems) this.layers.set(name, this.makeLayer(source, 0));
    this.relayer(host);
    if (wasPlaying) await this.startPlayback(position);
    else this.prefetch(position);
    this.emit("load");
  }

  unloadStems(): void {
    const host = this.player;
    const wasPlaying = this.state.playing;
    const position = this.position;
    if (wasPlaying) this.stopPlayback();
    this.removeStemLayers();
    if (host) this.relayer(host);
    if (wasPlaying) void this.startPlayback(position);
    else this.prefetch(position);
  }

  /** Sets the gain of each named layer (0 = silent); layers not listed keep their level. */
  setLayerLevels(levels: Record<string, number>): void {
    for (const [name, level] of Object.entries(levels)) {
      const layer = this.layers.get(name);
      if (!layer) continue;
      layer.level = Math.max(0, level);
      if (this.ctx) layer.gain.gain.setTargetAtTime(layer.level, this.ctx.currentTime, 0.005);
    }
  }

  /** Sets the pan (−1 left … 1 right) of each named layer; layers not listed keep theirs. */
  setLayerPans(pans: Record<string, number>): void {
    for (const [name, pan] of Object.entries(pans)) {
      const layer = this.layers.get(name);
      if (!layer || !Number.isFinite(pan)) continue;
      layer.pan = Math.min(Math.max(pan, -1), 1);
      if (this.ctx) layer.panner.pan.setTargetAtTime(layer.pan, this.ctx.currentTime, 0.005);
    }
  }

  get layerNames(): string[] {
    return [...this.layers.keys()];
  }

  layerLevel(name: string): number | null {
    return this.layers.get(name)?.level ?? null;
  }

  layerPan(name: string): number | null {
    return this.layers.get(name)?.pan ?? null;
  }

  /**
   * Current peak per channel of a layer (post-fader, post-pan) or of the master (`MASTER_METER`,
   * after the master volume). Read by the meters on each animation frame; null if unknown.
   */
  meter(name: string): MeterReading | null {
    const meter = name === MASTER_METER ? this.masterMeter : this.layers.get(name)?.meter;
    if (!meter) return null;
    const [left, right] = meter.analysers.map((analyser) => {
      analyser.getFloatTimeDomainData(meter.data);
      let peak = 0;
      for (const s of meter.data) peak = Math.max(peak, Math.abs(s));
      return peak;
    }) as [number, number];
    return { left, right };
  }

  /** Frames of a layer at the context rate (in-app verification). */
  layerFrames(name: string): number | null {
    return this.layers.get(name)?.source.frames ?? null;
  }

  /**
   * Reads seconds [start, start + seconds) of a layer as [left, right], straight from the PCM the
   * engine plays (in-app verification: alignment, sums, onsets).
   */
  async readLayer(name: string, start: number, seconds: number): Promise<[Float32Array, Float32Array] | null> {
    const layer = this.layers.get(name);
    if (!layer || !this.ctx) return null;
    const sr = this.ctx.sampleRate;
    return layer.source.read(Math.round(start * sr), Math.max(0, Math.round(seconds * sr)));
  }

  /** What the engine holds in memory now (ADR-019). */
  get memory(): MemoryInfo {
    const playerBlocks = this.player?.feeder.heldBlocks ?? 0;
    const channels = 2 * this.layers.size;
    const stretchFrames = this.stretch?.window.heldFrames ?? 0;
    return {
      playerBlocks,
      playerBytes: playerBlocks * BLOCK_FRAMES * channels * 4,
      stretchFrames,
      stretchBytes: stretchFrames * channels * 4,
      underruns: this.lastReport?.underruns ?? 0,
    };
  }

  unload(): void {
    this.stopPlayback();
    this.stopTicker();
    for (const layer of this.layers.values()) this.disconnectLayer(layer);
    this.layers.clear();
    this.totalFrames = 0;
    this.player?.feeder.setLayers([]);
    this.stretch?.window.clear();
    this.state = initialState(0);
  }

  async dispose(): Promise<void> {
    this.unload();
    this.listeners.clear();
    const ctx = this.ctx;
    this.ctx = null;
    this.master = null;
    this.masterMeter = null;
    this.stretch = null;
    this.stretchReady = null;
    this.player = null;
    this.playerReady = null;
    if (ctx && ctx.state !== "closed") await ctx.close();
  }

  // -- getters ------------------------------------------------------------------------------
  get loaded(): boolean {
    return this.layers.has(ORIGINAL_LAYER);
  }
  get duration(): number {
    return this.state.duration;
  }
  get playing(): boolean {
    return this.state.playing;
  }
  get position(): number {
    return positionAt(this.state, this.ctx?.currentTime ?? 0);
  }
  get loop(): LoopRegion | null {
    return this.state.loop;
  }
  get volume(): number {
    return this._volume;
  }
  get muted(): boolean {
    return this._muted;
  }
  get sampleRate(): number | null {
    return this.loaded && this.ctx ? this.ctx.sampleRate : null;
  }
  /** Audio-clock time at which the current play segment started (changes only when playback restarts). */
  get anchorClock(): number {
    return this.state.anchorClock;
  }
  /** Playback speed (1 = normal). */
  get rate(): number {
    return this._rate;
  }
  /** Pitch shift in semitones. */
  get semitones(): number {
    return this._semitones;
  }
  /** Why speed/pitch is unavailable (the stretch node failed to load), or null. */
  get stretchError(): string | null {
    return this._stretchError;
  }
  /** Why audio could not be read from the playback cache (last failure), or null. */
  get streamError(): string | null {
    return this.player?.feeder.error ?? null;
  }
  /** Transport snapshot (copy) for clock-accurate scheduling (metronome, verification). */
  get transport(): TransportState {
    return { ...this.state };
  }
  get currentTime(): number {
    return this.ctx?.currentTime ?? 0;
  }
  /** In-app verification: which path plays and what the stretch node holds. */
  get stretchInfo(): { path: Path | null; latency: number | null; base: number | null; held: { start: number; end: number } | null } {
    const s = this.stretch;
    return { path: this.path, latency: s?.latency ?? null, base: s?.window.base ?? null, held: s?.window.held ?? null };
  }
  /** In-app verification: the PCM player's last position report. */
  get playerReport(): PlayerReport | null {
    return this.lastReport;
  }

  /** Audio context and the master input, for sounds outside the song (metronome clicks). */
  auxiliaryOutput(): { ctx: AudioContext; destination: AudioNode } {
    const ctx = this.context();
    return { ctx, destination: this.master! };
  }

  /** Where play() will start from (end of song → 0, outside the loop → loop start). */
  get startPosition(): number {
    let from = this.state.anchorPosition;
    if (from >= this.state.duration) from = 0;
    if (this.state.loop && !isInsideLoop(from, this.state.loop)) from = this.state.loop.start;
    return from;
  }

  /** Resumes the context and creates the stretch node if needed, so play() starts at once. */
  async prepare(): Promise<void> {
    const ctx = this.context();
    if (ctx.state === "suspended") await ctx.resume();
    if (!isUnity(this._rate, this._semitones)) await this.ensureStretchOrReset();
  }

  /** Minimum time from now until audio can start on the current path. */
  get startLatency(): number {
    return this.wantedPath() === "stretch" && this.stretch ? this.stretch.latency + LEAD_MARGIN_SECONDS : DIRECT_LEAD_SECONDS;
  }

  // -- transport ----------------------------------------------------------------------------
  /** `at`: audio-clock time to start (count-in); the position stays put until then. */
  async play(options: { at?: number } = {}): Promise<void> {
    if (!this.loaded || this.state.playing) return;
    await this.prepare();
    if (this.state.playing || !this.loaded) return; // another play() finished while this one waited
    const started = this.startPlayback(this.startPosition, options.at);
    this.emit("play");
    this.startTicker();
    await started;
  }

  pause(): void {
    if (!this.state.playing) return;
    const position = this.position;
    this.stopPlayback();
    this.state = { ...this.state, playing: false, anchorPosition: position };
    this.stopTicker();
    this.prefetch(position);
    this.emit("pause");
    this.emit("timeupdate");
  }

  async toggle(): Promise<void> {
    if (this.state.playing) this.pause();
    else await this.play();
  }

  /** Pause and return to the loop start (if looping) or to 0. */
  stop(): void {
    const wasPlaying = this.state.playing;
    this.stopPlayback();
    this.stopTicker();
    this.state = { ...this.state, playing: false, anchorPosition: this.state.loop?.start ?? 0 };
    this.prefetch(this.state.anchorPosition);
    if (wasPlaying) this.emit("pause");
    this.emit("seek");
    this.emit("timeupdate");
  }

  /** Seeking outside an active loop turns the loop off (the region itself stays in the UI). */
  seek(time: number): void {
    if (!this.loaded) return;
    const target = clampTime(time, this.state.duration);
    if (this.state.loop && !isInsideLoop(target, this.state.loop)) {
      this.state = { ...this.state, loop: null };
      this.emit("loop");
    }
    if (this.state.playing) {
      this.stopPlayback();
      void this.startPlayback(target);
    } else {
      this.state = { ...this.state, anchorPosition: target };
      this.prefetch(target);
    }
    this.emit("seek");
    this.emit("timeupdate");
  }

  skip(delta: number): void {
    this.seek(this.position + delta);
  }

  /** null disables looping. While playing, playback restarts at the current position. */
  setLoop(loop: LoopRegion | null): void {
    const next = normalizeLoop(loop, this.state.duration);
    const position = this.position;
    this.state = { ...this.state, loop: next };
    if (this.state.playing) {
      const from = next && !isInsideLoop(position, next) ? next.start : position;
      this.stopPlayback();
      void this.startPlayback(from);
    } else if (next && !isInsideLoop(position, next)) {
      this.state = { ...this.state, anchorPosition: next.start };
      this.prefetch(next.start);
      this.emit("seek");
    } else {
      this.prefetch(position);
    }
    this.emit("loop");
    this.emit("timeupdate");
  }

  setVolume(volume: number): void {
    this._volume = Math.min(Math.max(volume, 0), 1);
    this.applyGain();
    this.emit("volume");
  }

  setMuted(muted: boolean): void {
    this._muted = muted;
    this.applyGain();
    this.emit("volume");
  }

  /**
   * Speed (0.5–1.5) and pitch (−12…+12 semitones), independent of each other. While playing the
   * change is heard `latency` later without a jump in position. Rejects (and returns to 1x/0 st)
   * if the stretch node cannot be created.
   */
  async setTempo(rate: number, semitones: number): Promise<void> {
    const r = clampRate(rate);
    const st = clampSemitones(semitones);
    if (r === this._rate && st === this._semitones) return;
    this._rate = r;
    this._semitones = st;
    this.emit("tempo");
    if (!isUnity(r, st)) {
      if (this.layers.size > MAX_STRETCH_LAYERS) {
        this.resetTempo();
        throw new Error(`Velocidade e tom suportam até ${MAX_STRETCH_LAYERS} faixas`);
      }
      await this.ensureStretchOrReset(true);
    }
    await this.reconcile();
  }

  /** Peak (linear) of the master output right now, the louder of the two channels. */
  measurePeak(): number {
    const reading = this.meter(MASTER_METER);
    return reading ? Math.max(reading.left, reading.right) : 0;
  }

  get contextState(): AudioContextState | "none" {
    return this.ctx?.state ?? "none";
  }

  // -- PCM player (ADR-019) -----------------------------------------------------------------
  private ensurePlayer(): Promise<PlayerHost> {
    if (this.player) return Promise.resolve(this.player);
    const ctx = this.context();
    this.playerReady ??= (async () => {
      const node = await this.createPlayer(ctx, STRETCH_CHANNELS, BLOCK_FRAMES);
      const output = this.makePathOutput(node);
      const feeder = new BlockFeeder((message, transfer) => node.port.postMessage(message, transfer), BLOCK_FRAMES);
      node.port.onmessage = (event) => this.onPlayerReport(event.data);
      const host: PlayerHost = { node, feeder, ...output };
      if (this.ctx !== ctx) throw new Error("Motor de áudio encerrado");
      this.player = host;
      return host;
    })();
    return this.playerReady.catch((error) => {
      this.playerReady = null;
      throw error;
    });
  }

  private makePathOutput(node: AudioNode): PathOutput {
    const ctx = this.context();
    const gain = ctx.createGain();
    gain.channelCount = STRETCH_CHANNELS;
    gain.channelCountMode = "explicit";
    gain.channelInterpretation = "discrete";
    gain.gain.value = 0;
    const splitter = ctx.createChannelSplitter(STRETCH_CHANNELS);
    node.connect(gain);
    gain.connect(splitter);
    return { gain, splitter };
  }

  /** Layers changed: rewire both paths and give the player its new sources. */
  private relayer(player: PlayerHost): void {
    this.wire(player);
    if (this.stretch) {
      this.wire(this.stretch);
      this.stretch.window.clear();
    }
    player.feeder.setLayers(this.layerSources());
  }

  /** Channel pair i of a path's splitter → layer i (in `layers` order). */
  private wire(output: PathOutput): void {
    output.splitter.disconnect();
    [...this.layers.values()].slice(0, MAX_STRETCH_LAYERS).forEach((layer, i) => {
      output.splitter.connect(layer.merger, 2 * i, 0);
      output.splitter.connect(layer.merger, 2 * i + 1, 1);
    });
  }

  private layerSources(): PcmLayerSource[] {
    return [...this.layers.values()].slice(0, MAX_STRETCH_LAYERS).map((layer) => layer.source);
  }

  private toFrame(seconds: number): number {
    return Math.round(seconds * (this.ctx?.sampleRate ?? 0));
  }

  /** Blocks the player needs to play from `position` (following the loop), most urgent first. */
  private blocksAround(position: number): number[] {
    const sr = this.ctx?.sampleRate ?? 0;
    const { loop } = this.state;
    const ranges = playRanges(
      this.toFrame(position),
      loop ? { start: this.toFrame(loop.start), end: this.toFrame(loop.end) } : null,
      Math.round(PLAYER_AHEAD_SECONDS * sr),
      Math.round(PLAYER_BEHIND_SECONDS * sr),
      this.totalFrames,
    );
    return blocksFor(ranges, BLOCK_FRAMES, this.totalFrames);
  }

  /** While paused: load what a play from `position` needs, so it starts at once. */
  private prefetch(position: number): void {
    if (!this.player || !this.loaded || this.wantedPath() !== "direct") return;
    this.player.feeder.want(this.blocksAround(position));
  }

  /** Loads the player's blocks for `position`; resolves when the first one is in. */
  private async readyDirect(position: number): Promise<void> {
    const host = this.player;
    if (!host) return;
    const blocks = this.blocksAround(position);
    host.feeder.want(blocks);
    if (blocks.length) await host.feeder.waitFor(blocks[0]!);
  }

  private onPlayerReport(report: PlayerReport): void {
    this.lastReport = report;
    const ctx = this.ctx;
    if (!this.state.playing || !ctx) return;
    if (reachedEnd(this.state, ctx.currentTime)) {
      this.stopPlayback();
      this.finish();
      return;
    }
    const settled = ctx.currentTime > this.state.anchorClock + FADE_SECONDS + 0.05;
    if (this.path === "direct") {
      this.player?.feeder.want(this.blocksAround(this.position));
      if (settled) this.stretch?.window.clear();
    } else if (this.path === "stretch" && settled && this.wantedPath() === "stretch") {
      // Not while a switch back to direct is loading the player's blocks.
      this.player?.feeder.want([]);
    }
  }

  // -- stretch (Phase 05) --------------------------------------------------------------------
  private resetTempo(): void {
    this._rate = 1;
    this._semitones = 0;
    this.emit("tempo");
  }

  private async ensureStretchOrReset(rethrow = false): Promise<void> {
    try {
      await this.ensureStretch();
      this._stretchError = null;
    } catch (error) {
      this._stretchError = error instanceof Error ? error.message : String(error);
      this.resetTempo();
      if (rethrow) throw error;
    }
  }

  private async ensureStretch(): Promise<StretchHost> {
    if (this.stretch) return this.stretch;
    const ctx = this.context();
    this.stretchReady ??= (async () => {
      const node = await this.createStretch(ctx, STRETCH_CHANNELS);
      const latency = await node.latency();
      const output = this.makePathOutput(node);
      // Port messages keep arriving while the window is hidden (rAF does not): refills ride on them.
      void node.setUpdateInterval(0.25, () => this.onStretchTime());
      node.onprocessorerror = () => this.onStretchFailure(node);
      const window = new StretchWindow(
        node,
        ctx.sampleRate,
        (start, count) => readLayers(this.layerSources(), start, count),
        () => this.totalFrames,
      );
      return { node, latency, window, ...output };
    })();
    try {
      const host = await this.stretchReady;
      if (this.ctx !== ctx) throw new Error("Motor de áudio encerrado");
      this.stretch = host;
      this.wire(host);
      return host;
    } catch (error) {
      this.stretchReady = null;
      throw error;
    }
  }

  /**
   * The worklet threw and will never run again: drop it (a later change creates a new one) and
   * carry on at 1x / 0 st from the current position, saying why.
   */
  private onStretchFailure(node: StretchNode): void {
    if (this.stretch?.node !== node) return;
    const host = this.stretch;
    const wasStretching = this.path === "stretch" && this.state.playing;
    const position = this.position;
    host.gain.disconnect();
    host.splitter.disconnect();
    this.stretch = null;
    this.stretchReady = null;
    this._stretchError = "O processador de velocidade/tom parou; reprodução voltou a 1,00×";
    this._rate = 1;
    this._semitones = 0;
    if (wasStretching) {
      this.stopPlayback();
      void this.startPlayback(position);
    } else {
      this.state = { ...this.state, rate: 1 };
    }
    this.emit("tempo");
  }

  private wantedPath(): Path {
    return isUnity(this._rate, this._semitones) || !this.stretch ? "direct" : "stretch";
  }

  private loopFields(host: StretchHost): { loopStart: number; loopEnd: number } {
    const { loop } = this.state;
    return loop ? { loopStart: host.window.toNode(loop.start), loopEnd: host.window.toNode(loop.end) } : { loopStart: 0, loopEnd: 0 };
  }

  /**
   * Fresh window around `from` (the whole loop when looping). Resolves once the first seconds
   * are in the node; the rest keeps loading.
   */
  private async feedFrom(host: StretchHost, from: number): Promise<void> {
    const { loop } = this.state;
    host.window.reset(Math.max(0, Math.min(from, loop?.start ?? from) - PREROLL_SECONDS));
    const first = host.window.topUp(from + FIRST_STRETCH_FEED_SECONDS * this._rate);
    void host.window.topUp(loop ? loop.end : from + STRETCH_FEED_SECONDS * this._rate).catch(() => {});
    await first;
  }

  private onStretchTime(): void {
    const host = this.stretch;
    if (!host || this.path !== "stretch" || !this.state.playing || !this.ctx) return;
    if (reachedEnd(this.state, this.ctx.currentTime)) {
      this.stopPlayback();
      this.finish();
      return;
    }
    const position = this.position;
    const { loop } = this.state;
    void host.window.topUp(loop ? loop.end : position + AHEAD_SECONDS * this.state.rate).catch(() => {});
    host.window.dropBefore((loop ? Math.min(position, loop.start) : position) - BEHIND_SECONDS);
  }

  /** Applies the wanted speed/pitch to the playback in progress (paused: nothing to do). */
  private async reconcile(): Promise<void> {
    const ctx = this.ctx;
    if (!this.state.playing || !ctx) {
      this.state = { ...this.state, rate: this.wantedPath() === "stretch" ? this._rate : 1 };
      if (!this.state.playing) this.prefetch(this.state.anchorPosition);
      return;
    }
    const want = this.wantedPath();
    if (this.path === "direct" && want === "direct") return;
    const host = this.stretch;
    if (!host) return;
    const now = ctx.currentTime;
    const pending = this.state.anchorClock > now;
    if (pending && this.path !== want) {
      // A start or switch is still in flight: restart cleanly on the wanted path (rare, fast toggling).
      const position = this.position;
      this.stopPlayback();
      await this.startPlayback(position);
      return;
    }
    if (this.path === "stretch" && want === "stretch") {
      // Only one change can be pending in the node: a new one replaces it at the same time.
      const when = pending ? this.state.anchorClock : now + host.latency + LEAD_MARGIN_SECONDS;
      const position = positionAt(this.state, when);
      const leadRate = pending ? this.state.leadRate : this.state.rate;
      void host.node.schedule({
        active: true, output: when, input: host.window.toNode(position), rate: this._rate, semitones: this._semitones,
        ...this.loopFields(host),
      });
      this.state = { ...this.state, anchorPosition: position, anchorClock: when, leadRate, rate: this._rate };
      this.emit("anchor");
      return;
    }
    const op = ++this.op;
    const lead = host.latency + LEAD_MARGIN_SECONDS;
    if (this.path === "direct") {
      // direct → stretch: load the stretch window first (the player keeps playing meanwhile),
      // then the node takes over at `when` and the player fades out and stops.
      await this.feedFrom(host, this.position).catch(() => {});
      if (op !== this.op || this.wantedPath() !== "stretch" || !this.ctx) return;
      const at = ctx.currentTime;
      const when = at + lead;
      const position = positionAt(this.state, when);
      if (!host.window.covers(position)) {
        this.stopPlayback();
        await this.startPlayback(position);
        return;
      }
      void host.node.schedule({
        active: true, output: when, input: host.window.toNode(position), rate: this._rate, semitones: this._semitones,
        ...this.loopFields(host),
      });
      scheduleFade(host.gain.gain, at, when, false);
      const player = this.player;
      if (player) {
        scheduleFade(player.gain.gain, at, when, true);
        player.node.port.postMessage({ type: "stop", output: this.toFrame(when + FADE_SECONDS) });
      }
      this.path = "stretch";
      this.state = { ...this.state, anchorPosition: position, anchorClock: when, leadRate: this.state.rate, rate: this._rate };
    } else {
      // stretch → direct: the player's blocks come first; it starts at `when` on the exact frame
      // and the node fades out.
      await this.readyDirect(positionAt(this.state, ctx.currentTime + lead));
      if (op !== this.op || this.wantedPath() !== "direct" || !this.ctx) return;
      const at = ctx.currentTime;
      const when = at + lead;
      const position = positionAt(this.state, when);
      this.postPlay(position, when);
      const player = this.player;
      if (player) scheduleFade(player.gain.gain, at, when, false);
      scheduleFade(host.gain.gain, at, when, true);
      void host.node.schedule({ active: false, output: when + FADE_SECONDS + 0.01 });
      this.path = "direct";
      this.state = { ...this.state, anchorPosition: position, anchorClock: when, leadRate: this.state.rate, rate: 1 };
    }
    this.emit("anchor");
  }

  // -- internals ----------------------------------------------------------------------------
  private applyGain(): void {
    if (!this.master || !this.ctx) return;
    const target = this._muted ? 0 : this._volume;
    // Short ramp avoids zipper clicks when dragging the volume slider.
    this.master.gain.setTargetAtTime(target, this.ctx.currentTime, 0.01);
  }

  private makeMeter(input: AudioNode): Meter {
    const ctx = this.context();
    const splitter = ctx.createChannelSplitter(2);
    const analysers = [ctx.createAnalyser(), ctx.createAnalyser()] as [AnalyserNode, AnalyserNode];
    input.connect(splitter);
    analysers.forEach((analyser, channel) => {
      analyser.fftSize = METER_FFT;
      splitter.connect(analyser, channel);
    });
    return { splitter, analysers, data: new Float32Array(METER_FFT) };
  }

  private makeLayer(source: PcmLayerSource, level: number): Layer {
    const ctx = this.context();
    const merger = ctx.createChannelMerger(2);
    const gain = ctx.createGain();
    gain.gain.value = level;
    const panner = ctx.createStereoPanner();
    merger.connect(gain);
    gain.connect(panner);
    if (this.master) panner.connect(this.master);
    return { source, merger, gain, panner, meter: this.makeMeter(panner), level, pan: 0 };
  }

  private disconnectLayer(layer: Layer): void {
    layer.merger.disconnect();
    layer.gain.disconnect();
    layer.panner.disconnect();
    layer.meter.splitter.disconnect();
  }

  private removeStemLayers(): void {
    for (const [name, layer] of [...this.layers]) {
      if (name === ORIGINAL_LAYER) continue;
      this.disconnectLayer(layer);
      this.layers.delete(name);
    }
  }

  /** Tells the player to play from song time `from` at audio-clock time `when`. */
  private postPlay(from: number, when: number): void {
    const { loop } = this.state;
    this.player?.node.port.postMessage({
      type: "play",
      output: this.toFrame(when),
      input: this.toFrame(from),
      loopStart: loop ? this.toFrame(loop.start) : 0,
      loopEnd: loop ? this.toFrame(loop.end) : 0,
      total: this.totalFrames,
    });
  }

  /**
   * Starts the wanted path at song position `from` and anchors the transport there; `at` (audio
   * clock) delays the start, e.g. after a count-in. Never earlier than the path allows. The
   * anchor is set at once; if the audio is not loaded in time it moves to when it is.
   */
  private async startPlayback(from: number, at?: number): Promise<void> {
    const ctx = this.context();
    const op = ++this.op;
    const host = this.stretch;
    const path: Path = this.wantedPath() === "stretch" && host ? "stretch" : "direct";
    const lead = path === "stretch" && host ? host.latency + LEAD_MARGIN_SECONDS : DIRECT_LEAD_SECONDS;
    let when = Math.max(ctx.currentTime + lead, at ?? 0);
    this.path = path;
    this.state = {
      ...this.state, playing: true, anchorPosition: from, anchorClock: when, leadRate: 0,
      rate: path === "stretch" ? this._rate : 1,
    };
    this.emit("anchor");
    if (path === "stretch" && host) await this.feedFrom(host, from).catch(() => {});
    else await this.readyDirect(from);
    if (op !== this.op || !this.ctx) return;
    const now = ctx.currentTime;
    if (now + lead > when) {
      when = now + lead;
      this.state = { ...this.state, anchorClock: when };
      this.emit("anchor");
    }
    const player = this.player;
    if (path === "stretch" && host) {
      void host.node.schedule({
        active: true, output: when, input: host.window.toNode(from), rate: this._rate, semitones: this._semitones,
        ...this.loopFields(host),
      });
      host.gain.gain.cancelScheduledValues(now);
      host.gain.gain.setValueAtTime(0, now);
      host.gain.gain.setValueAtTime(0, when);
      host.gain.gain.linearRampToValueAtTime(1, when + 0.005);
      if (player) setNow(player.gain.gain, now, 0);
    } else {
      this.postPlay(from, when);
      if (player) setNow(player.gain.gain, now, 1);
      if (host) setNow(host.gain.gain, now, 0);
    }
  }

  /** Silences whichever path is playing (the transport state is left to the caller). */
  private stopPlayback(): void {
    this.op += 1;
    if (this.ctx) {
      const now = this.ctx.currentTime;
      this.player?.node.port.postMessage({ type: "stop", output: this.toFrame(now) });
      const host = this.stretch;
      if (host) {
        host.gain.gain.cancelScheduledValues(now);
        host.gain.gain.setTargetAtTime(0, now, 0.003);
        void host.node.schedule({ active: false, output: now });
      }
    }
    this.path = null;
    this.emit("anchor");
  }

  private finish(): void {
    this.stopTicker();
    this.state = { ...this.state, playing: false, anchorPosition: this.state.duration };
    this.emit("timeupdate");
    this.emit("ended");
  }

  private startTicker(): void {
    this.stopTicker();
    const tick = () => {
      if (!this.state.playing) return;
      if (reachedEnd(this.state, this.ctx?.currentTime ?? 0)) {
        this.stopPlayback();
        this.finish();
        return;
      }
      this.emit("timeupdate");
      this.frame = requestAnimationFrame(tick);
    };
    this.frame = requestAnimationFrame(tick);
  }

  private stopTicker(): void {
    if (this.frame) cancelAnimationFrame(this.frame);
    this.frame = 0;
  }
}
