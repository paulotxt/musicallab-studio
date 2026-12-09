// Playback engine. One AudioContext and a master GainNode for volume/mute. Each loaded layer
// (the original song, then optionally one per stem, Phase 03) has its own AudioBuffer, GainNode,
// StereoPannerNode and level meter (Phase 04 mixer).
// Every play segment starts one AudioBufferSourceNode per layer with the SAME `when` and offset,
// so the layers stay sample-aligned; switching what is heard only changes layer gains, never
// restarts sources. The audio clock (AudioContext.currentTime) is the only time source; the UI
// reads positions from it and never drives timing with setTimeout/setInterval (ADR-011).
//
// Speed and pitch (Phase 05, ADR-018) use two paths:
// - "direct": at 1x and 0 semitones, the AudioBufferSourceNodes above (bit-exact, as in F02-F04);
// - "stretch": otherwise, ONE Signalsmith Stretch node holding every layer as a channel pair,
//   split back into the same per-layer gain/pan/meter chains, so stems stay aligned and the mixer
//   keeps working. Its input is a window of the song fed in 10 s buffers (see stretch.ts).
// Switching paths while playing is scheduled `latency` ahead and crossfaded (equal power, the two
// paths are not phase-coherent). Song position = anchor + (clock - anchorClock) x rate.

import {
  AHEAD_SECONDS,
  BEHIND_SECONDS,
  clampRate,
  clampSemitones,
  createSignalsmithStretch,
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

// Graph per layer: source → direct → gain (fader × mute/solo × compensation) → panner → master,
// with the panner also feeding the layer's meter. The stretch node's two channels for this layer
// enter through `merger` → gain. `direct` only selects the path (0/1, crossfaded).
// Master → destination, plus the master meter.
interface Layer {
  buffer: AudioBuffer;
  direct: GainNode;
  merger: ChannelMergerNode;
  gain: GainNode;
  panner: StereoPannerNode;
  meter: Meter;
  /** Target gain (0 = silent). */
  level: number;
  /** −1 (left) … 1 (right). */
  pan: number;
  source: AudioBufferSourceNode | null;
}

/** Stretch node → gain (path select) → splitter → one merger per layer. */
interface StretchHost {
  node: StretchNode;
  gain: GainNode;
  splitter: ChannelSplitterNode;
  window: StretchWindow;
  /** Seconds the node needs to be scheduled ahead (0.12 s). */
  latency: number;
}

type Path = "direct" | "stretch";

const METER_FFT = 2048;
/** Crossfade between the direct and stretch paths. */
const FADE_SECONDS = 0.02;
/** Margin added to the node latency when scheduling ahead. */
const LEAD_MARGIN_SECONDS = 0.03;
/** Audio fed before the start position (the stretcher looks back ~0.1 s). */
const PREROLL_SECONDS = 0.25;
/** First feed on start; the update callback tops up to AHEAD_SECONDS. */
const FIRST_FEED_SECONDS = 12;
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
  private playingSources = false;
  /** Sources of the direct path still fading out after a switch to the stretch path. */
  private retiring: AudioBufferSourceNode[] = [];
  private path: Path | null = null;
  private state: TransportState = initialState(0);
  private listeners = new Map<AudioEngineEvent, Set<Listener>>();
  private frame = 0;
  private _volume = 1;
  private _muted = false;
  private _rate = 1;
  private _semitones = 0;
  private stretch: StretchHost | null = null;
  private stretchReady: Promise<StretchHost> | null = null;
  private _stretchError: string | null = null;

  constructor(private readonly createStretch: StretchFactory = createSignalsmithStretch) {}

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

  /** Decodes encoded audio bytes (mp3/wav/flac/ogg/aac). Replaces any loaded song and stems. */
  async load(encoded: ArrayBuffer): Promise<void> {
    this.unload();
    const buffer = await this.context().decodeAudioData(encoded);
    this.layers.set(ORIGINAL_LAYER, this.makeLayer(buffer, 1));
    this.wireStretch();
    this.state = initialState(buffer.duration);
    // Speed and pitch belong to the song being practised: a new song starts at 1x, 0 st.
    if (!isUnity(this._rate, this._semitones)) {
      this._rate = 1;
      this._semitones = 0;
      this.emit("tempo");
    }
    this.emit("load");
    this.emit("timeupdate");
  }

  /**
   * Adds stem layers (silent until `setLayerLevels`). Decoding happens first; the layers are
   * swapped in together, and if playing, all sources restart at the current position so the new
   * layers share the anchor of the others.
   */
  async loadStems(stems: { name: string; encoded: ArrayBuffer }[]): Promise<void> {
    if (!this.layers.has(ORIGINAL_LAYER)) throw new Error("Carregue a música antes dos stems");
    const ctx = this.context();
    const decoded = await Promise.all(stems.map(async (s) => ({ name: s.name, buffer: await ctx.decodeAudioData(s.encoded) })));
    const wasPlaying = this.state.playing;
    const position = this.position;
    if (wasPlaying) this.stopPlayback();
    this.removeStemLayers();
    for (const { name, buffer } of decoded) {
      if (name === ORIGINAL_LAYER) throw new Error("Nome de stem reservado");
      this.layers.set(name, this.makeLayer(buffer, 0));
    }
    this.wireStretch();
    if (wasPlaying) this.startPlayback(position);
    this.emit("load");
  }

  unloadStems(): void {
    const wasPlaying = this.state.playing;
    const position = this.position;
    if (wasPlaying) this.stopPlayback();
    this.removeStemLayers();
    this.wireStretch();
    if (wasPlaying) this.startPlayback(position);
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

  /** Decoded buffer of a layer (in-app verification: alignment/sum checks). */
  layerBuffer(name: string): AudioBuffer | null {
    return this.layers.get(name)?.buffer ?? null;
  }

  unload(): void {
    this.stopPlayback();
    this.stopTicker();
    for (const layer of this.layers.values()) this.disconnectLayer(layer);
    this.layers.clear();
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
    return this.layers.get(ORIGINAL_LAYER)?.buffer.sampleRate ?? null;
  }
  /** Audio-clock time at which the current play segment started (changes only when sources restart). */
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
    return this.wantedPath() === "stretch" && this.stretch ? this.stretch.latency + LEAD_MARGIN_SECONDS : 0;
  }

  // -- transport ----------------------------------------------------------------------------
  /** `at`: audio-clock time to start (count-in); the position stays put until then. */
  async play(options: { at?: number } = {}): Promise<void> {
    if (!this.loaded || this.state.playing) return;
    await this.prepare();
    if (this.state.playing) return; // another play() finished while this one waited
    this.startPlayback(this.startPosition, options.at);
    this.emit("play");
    this.startTicker();
  }

  pause(): void {
    if (!this.state.playing) return;
    const position = this.position;
    this.stopPlayback();
    this.state = { ...this.state, playing: false, anchorPosition: position };
    this.stopTicker();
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
      this.startPlayback(target);
    } else {
      this.state = { ...this.state, anchorPosition: target };
    }
    this.emit("seek");
    this.emit("timeupdate");
  }

  skip(delta: number): void {
    this.seek(this.position + delta);
  }

  /** null disables looping. While playing, the source restarts at the current position. */
  setLoop(loop: LoopRegion | null): void {
    const next = normalizeLoop(loop, this.state.duration);
    const position = this.position;
    this.state = { ...this.state, loop: next };
    if (this.state.playing) {
      const from = next && !isInsideLoop(position, next) ? next.start : position;
      this.stopPlayback();
      this.startPlayback(from);
    } else if (next && !isInsideLoop(position, next)) {
      this.state = { ...this.state, anchorPosition: next.start };
      this.emit("seek");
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
    this.reconcile();
  }

  /** Peak (linear) of the master output right now, the louder of the two channels. */
  measurePeak(): number {
    const reading = this.meter(MASTER_METER);
    return reading ? Math.max(reading.left, reading.right) : 0;
  }

  get contextState(): AudioContextState | "none" {
    return this.ctx?.state ?? "none";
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
      const gain = ctx.createGain();
      gain.channelCount = STRETCH_CHANNELS;
      gain.channelCountMode = "explicit";
      gain.channelInterpretation = "discrete";
      gain.gain.value = 0;
      const splitter = ctx.createChannelSplitter(STRETCH_CHANNELS);
      node.connect(gain);
      gain.connect(splitter);
      // Port messages keep arriving while the window is hidden (rAF does not): refills ride on them.
      void node.setUpdateInterval(0.25, () => this.onStretchTime());
      node.onprocessorerror = () => this.onStretchFailure(node);
      return { node, gain, splitter, latency, window: new StretchWindow(node, ctx.sampleRate) };
    })();
    try {
      const host = await this.stretchReady;
      if (this.ctx !== ctx) throw new Error("Motor de áudio encerrado");
      this.stretch = host;
      this.wireStretch();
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
      this.startSources(position);
    } else {
      this.state = { ...this.state, rate: 1 };
    }
    this.emit("tempo");
  }

  /** Channel pair i of the stretch node → layer i (in `layers` order). */
  private wireStretch(): void {
    const host = this.stretch;
    if (!host) return;
    host.splitter.disconnect();
    [...this.layers.values()].slice(0, MAX_STRETCH_LAYERS).forEach((layer, i) => {
      host.splitter.connect(layer.merger, 2 * i, 0);
      host.splitter.connect(layer.merger, 2 * i + 1, 1);
    });
  }

  private wantedPath(): Path {
    return isUnity(this._rate, this._semitones) || !this.stretch ? "direct" : "stretch";
  }

  private loopFields(host: StretchHost): { loopStart: number; loopEnd: number } {
    const { loop } = this.state;
    return loop ? { loopStart: host.window.toNode(loop.start), loopEnd: host.window.toNode(loop.end) } : { loopStart: 0, loopEnd: 0 };
  }

  /** Fresh window around `from` (the whole loop when looping). */
  private feedFrom(host: StretchHost, from: number): void {
    const { loop } = this.state;
    host.window.reset(Math.max(0, Math.min(from, loop?.start ?? from) - PREROLL_SECONDS));
    host.window.topUp(loop ? loop.end : from + FIRST_FEED_SECONDS * this._rate, this.layerBuffers());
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
    host.window.topUp(loop ? loop.end : position + AHEAD_SECONDS * this.state.rate, this.layerBuffers());
    host.window.dropBefore((loop ? Math.min(position, loop.start) : position) - BEHIND_SECONDS);
  }

  /** Applies the wanted speed/pitch to the playback in progress (paused: nothing to do). */
  private reconcile(): void {
    const ctx = this.ctx;
    if (!this.state.playing || !ctx) {
      this.state = { ...this.state, rate: this.wantedPath() === "stretch" ? this._rate : 1 };
      return;
    }
    const want = this.wantedPath();
    if (this.path === "direct" && want === "direct") return;
    const host = this.stretch;
    if (!host) return;
    const now = ctx.currentTime;
    const pending = this.state.anchorClock > now;
    if (pending && this.path !== want) {
      // A switch is still in flight: restart cleanly on the wanted path (rare, fast toggling).
      const position = this.position;
      this.stopPlayback();
      this.startPlayback(position);
      return;
    }
    // Only one change can be pending in the node: a new one replaces it at the same time.
    const when = pending ? this.state.anchorClock : now + host.latency + LEAD_MARGIN_SECONDS;
    const position = positionAt(this.state, when);
    const leadRate = pending ? this.state.leadRate : this.state.rate;
    if (this.path === "stretch" && want === "stretch") {
      void host.node.schedule({
        active: true, output: when, input: host.window.toNode(position), rate: this._rate, semitones: this._semitones,
        ...this.loopFields(host),
      });
    } else if (this.path === "direct") {
      // direct → stretch: the node takes over at `when`; the sources fade out and stop.
      this.feedFrom(host, position);
      void host.node.schedule({
        active: true, output: when, input: host.window.toNode(position), rate: this._rate, semitones: this._semitones,
        ...this.loopFields(host),
      });
      scheduleFade(host.gain.gain, now, when, false);
      for (const layer of this.layers.values()) {
        scheduleFade(layer.direct.gain, now, when, true);
        const source = layer.source;
        layer.source = null;
        if (!source) continue;
        source.onended = () => {
          source.disconnect();
          this.retiring = this.retiring.filter((s) => s !== source);
        };
        source.stop(when + FADE_SECONDS);
        this.retiring.push(source);
      }
      this.playingSources = false;
      this.path = "stretch";
    } else {
      // stretch → direct: sources start at `when` on the exact frame; the node fades out.
      this.startSources(position, when, true);
      scheduleFade(host.gain.gain, now, when, true);
      void host.node.schedule({ active: false, output: when + FADE_SECONDS + 0.01 });
      this.path = "direct";
    }
    this.state = { ...this.state, anchorPosition: position, anchorClock: when, leadRate, rate: want === "stretch" ? this._rate : 1 };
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

  private makeLayer(buffer: AudioBuffer, level: number): Layer {
    const ctx = this.context();
    const direct = ctx.createGain();
    const merger = ctx.createChannelMerger(2);
    const gain = ctx.createGain();
    gain.gain.value = level;
    const panner = ctx.createStereoPanner();
    direct.connect(gain);
    merger.connect(gain);
    gain.connect(panner);
    if (this.master) panner.connect(this.master);
    return { buffer, direct, merger, gain, panner, meter: this.makeMeter(panner), level, pan: 0, source: null };
  }

  private disconnectLayer(layer: Layer): void {
    layer.direct.disconnect();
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

  private layerBuffers(): AudioBuffer[] {
    return [...this.layers.values()].map((layer) => layer.buffer);
  }

  /**
   * Starts the wanted path at song position `from` and anchors the transport there; `at` (audio
   * clock) delays the start, e.g. after a count-in. Never earlier than the path allows.
   */
  private startPlayback(from: number, at?: number): void {
    const host = this.stretch;
    if (this.wantedPath() === "direct" || !host || !this.ctx) {
      this.startSources(from, at !== undefined ? Math.max(at, this.context().currentTime) : undefined);
      return;
    }
    const now = this.ctx.currentTime;
    const when = Math.max(now + host.latency + LEAD_MARGIN_SECONDS, at ?? 0);
    this.feedFrom(host, from);
    void host.node.schedule({
      active: true, output: when, input: host.window.toNode(from), rate: this._rate, semitones: this._semitones,
      ...this.loopFields(host),
    });
    host.gain.gain.cancelScheduledValues(now);
    host.gain.gain.setValueAtTime(0, now);
    host.gain.gain.setValueAtTime(0, when);
    host.gain.gain.linearRampToValueAtTime(1, when + 0.005);
    this.path = "stretch";
    this.state = { ...this.state, playing: true, anchorPosition: from, anchorClock: when, leadRate: 0, rate: this._rate };
    this.emit("anchor");
  }

  /** Silences whichever path is playing (the transport state is left to the caller). */
  private stopPlayback(): void {
    this.stopSources();
    for (const source of this.retiring.splice(0)) {
      source.onended = null;
      try {
        source.stop();
      } catch {
        // already stopped
      }
      source.disconnect();
    }
    const host = this.stretch;
    if (host && this.ctx) {
      const now = this.ctx.currentTime;
      host.gain.gain.cancelScheduledValues(now);
      host.gain.gain.setTargetAtTime(0, now, 0.003);
      void host.node.schedule({ active: false, output: now });
    }
    this.path = null;
    this.emit("anchor");
  }

  /**
   * Starts one source per layer at `when` (default: now) from song position `from`.
   * `fadeIn`: the direct path gains rise with an equal-power curve (switch from stretch).
   */
  private startSources(from: number, when?: number, fadeIn = false): void {
    const ctx = this.context();
    const original = this.layers.get(ORIGINAL_LAYER);
    if (!original || !this.master) return;
    const { loop } = this.state;
    const now = ctx.currentTime;
    // One `when` for every layer: the sources start on the same audio frame.
    const start = when ?? now;
    for (const [name, layer] of this.layers) {
      if (fadeIn) scheduleFade(layer.direct.gain, now, start, false);
      else setNow(layer.direct.gain, now, 1);
      const source = ctx.createBufferSource();
      source.buffer = layer.buffer;
      if (loop) {
        source.loop = true;
        source.loopStart = loop.start;
        source.loopEnd = loop.end;
      }
      source.connect(layer.direct);
      if (name === ORIGINAL_LAYER) {
        source.onended = () => {
          if (layer.source !== source) return; // replaced by seek/loop change/pause
          this.stopPlayback();
          this.finish();
        };
      }
      source.start(start, Math.min(from, layer.buffer.duration));
      layer.source = source;
    }
    if (!fadeIn && this.stretch) setNow(this.stretch.gain.gain, now, 0);
    this.playingSources = true;
    this.path = "direct";
    this.state = { ...this.state, playing: true, anchorPosition: from, anchorClock: start, leadRate: 0, rate: 1 };
    this.emit("anchor");
  }

  private stopSources(): void {
    if (!this.playingSources) return;
    this.playingSources = false;
    for (const layer of this.layers.values()) {
      const source = layer.source;
      layer.source = null;
      if (!source) continue;
      source.onended = null;
      try {
        source.stop();
      } catch {
        // already stopped
      }
      source.disconnect();
    }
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
