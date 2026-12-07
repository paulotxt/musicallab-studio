// Playback engine. One AudioContext and a master GainNode for volume/mute. Each loaded layer
// (the original song, then optionally one per stem, Phase 03) has its own AudioBuffer, GainNode,
// StereoPannerNode and level meter (Phase 04 mixer).
// Every play segment starts one AudioBufferSourceNode per layer with the SAME `when` and offset,
// so the layers stay sample-aligned; switching what is heard only changes layer gains, never
// restarts sources. The audio clock (AudioContext.currentTime) is the only time source; the UI
// reads positions from it and never drives timing with setTimeout/setInterval (ADR-011).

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

export type AudioEngineEvent = "load" | "play" | "pause" | "seek" | "timeupdate" | "ended" | "volume" | "loop";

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

// Graph per layer: source → gain (fader × mute/solo × compensation) → panner → master,
// with the panner also feeding the layer's meter. Master → destination, plus the master meter.
interface Layer {
  buffer: AudioBuffer;
  gain: GainNode;
  panner: StereoPannerNode;
  meter: Meter;
  /** Target gain (0 = silent). */
  level: number;
  /** −1 (left) … 1 (right). */
  pan: number;
  source: AudioBufferSourceNode | null;
}

const METER_FFT = 2048;

export class AudioEngine {
  private ctx: AudioContext | null = null;
  private master: GainNode | null = null;
  private masterMeter: Meter | null = null;
  private layers = new Map<string, Layer>();
  private playingSources = false;
  private state: TransportState = initialState(0);
  private listeners = new Map<AudioEngineEvent, Set<Listener>>();
  private frame = 0;
  private _volume = 1;
  private _muted = false;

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
    this.state = initialState(buffer.duration);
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
    if (wasPlaying) this.stopSources();
    this.removeStemLayers();
    for (const { name, buffer } of decoded) {
      if (name === ORIGINAL_LAYER) throw new Error("Nome de stem reservado");
      this.layers.set(name, this.makeLayer(buffer, 0));
    }
    if (wasPlaying) this.startSources(position);
    this.emit("load");
  }

  unloadStems(): void {
    const wasPlaying = this.state.playing;
    const position = this.position;
    if (wasPlaying) this.stopSources();
    this.removeStemLayers();
    if (wasPlaying) this.startSources(position);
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
    this.stopSources();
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

  // -- transport ----------------------------------------------------------------------------
  async play(): Promise<void> {
    if (!this.loaded || this.state.playing) return;
    const ctx = this.context();
    if (ctx.state === "suspended") await ctx.resume();
    let from = this.state.anchorPosition;
    if (from >= this.state.duration) from = 0; // play after the end restarts
    if (this.state.loop && !isInsideLoop(from, this.state.loop)) from = this.state.loop.start;
    this.startSources(from);
    this.emit("play");
    this.startTicker();
  }

  pause(): void {
    if (!this.state.playing) return;
    const position = this.position;
    this.stopSources();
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
    this.stopSources();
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
      this.stopSources();
      this.startSources(target);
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
      this.stopSources();
      this.startSources(from);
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

  /** Peak (linear) of the master output right now, the louder of the two channels. */
  measurePeak(): number {
    const reading = this.meter(MASTER_METER);
    return reading ? Math.max(reading.left, reading.right) : 0;
  }

  get contextState(): AudioContextState | "none" {
    return this.ctx?.state ?? "none";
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
    const gain = ctx.createGain();
    gain.gain.value = level;
    const panner = ctx.createStereoPanner();
    gain.connect(panner);
    if (this.master) panner.connect(this.master);
    return { buffer, gain, panner, meter: this.makeMeter(panner), level, pan: 0, source: null };
  }

  private disconnectLayer(layer: Layer): void {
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

  private startSources(from: number): void {
    const ctx = this.context();
    const original = this.layers.get(ORIGINAL_LAYER);
    if (!original || !this.master) return;
    const { loop } = this.state;
    // One `when` for every layer: the sources start on the same audio frame.
    const when = ctx.currentTime;
    for (const [name, layer] of this.layers) {
      const source = ctx.createBufferSource();
      source.buffer = layer.buffer;
      if (loop) {
        source.loop = true;
        source.loopStart = loop.start;
        source.loopEnd = loop.end;
      }
      source.connect(layer.gain);
      if (name === ORIGINAL_LAYER) {
        source.onended = () => {
          if (layer.source !== source) return; // replaced by seek/loop change/pause
          this.stopSources();
          this.finish();
        };
      }
      source.start(when, Math.min(from, layer.buffer.duration));
      layer.source = source;
    }
    this.playingSources = true;
    this.state = { ...this.state, playing: true, anchorPosition: from, anchorClock: when };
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
        this.stopSources();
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
