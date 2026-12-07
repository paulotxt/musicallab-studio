// Single-song playback engine (Phase 02). One AudioContext, one decoded AudioBuffer, one
// AudioBufferSourceNode per play segment (sources are one-shot by Web Audio design), a master
// GainNode for volume/mute. The audio clock (AudioContext.currentTime) is the only time source;
// the UI reads positions from it and never drives timing with setTimeout/setInterval.
//
// Phase 04 extends this to N synchronized stem sources sharing the same anchor (ADR-011).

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

export class AudioEngine {
  private ctx: AudioContext | null = null;
  private master: GainNode | null = null;
  private analyser: AnalyserNode | null = null;
  private buffer: AudioBuffer | null = null;
  private source: AudioBufferSourceNode | null = null;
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
      this.applyGain();
    }
    return this.ctx;
  }

  /** Decodes encoded audio bytes (mp3/wav/flac/ogg/aac). Replaces any loaded song. */
  async load(encoded: ArrayBuffer): Promise<void> {
    this.unload();
    const buffer = await this.context().decodeAudioData(encoded);
    this.buffer = buffer;
    this.state = initialState(buffer.duration);
    this.emit("load");
    this.emit("timeupdate");
  }

  unload(): void {
    this.stopSource();
    this.stopTicker();
    this.buffer = null;
    this.state = initialState(0);
  }

  async dispose(): Promise<void> {
    this.unload();
    this.listeners.clear();
    const ctx = this.ctx;
    this.ctx = null;
    this.master = null;
    this.analyser = null;
    if (ctx && ctx.state !== "closed") await ctx.close();
  }

  // -- getters ------------------------------------------------------------------------------
  get loaded(): boolean {
    return this.buffer !== null;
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
    return this.buffer?.sampleRate ?? null;
  }

  // -- transport ----------------------------------------------------------------------------
  async play(): Promise<void> {
    if (!this.buffer || this.state.playing) return;
    const ctx = this.context();
    if (ctx.state === "suspended") await ctx.resume();
    let from = this.state.anchorPosition;
    if (from >= this.state.duration) from = 0; // play after the end restarts
    if (this.state.loop && !isInsideLoop(from, this.state.loop)) from = this.state.loop.start;
    this.startSource(from);
    this.emit("play");
    this.startTicker();
  }

  pause(): void {
    if (!this.state.playing) return;
    const position = this.position;
    this.stopSource();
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
    this.stopSource();
    this.stopTicker();
    this.state = { ...this.state, playing: false, anchorPosition: this.state.loop?.start ?? 0 };
    if (wasPlaying) this.emit("pause");
    this.emit("seek");
    this.emit("timeupdate");
  }

  /** Seeking outside an active loop turns the loop off (the region itself stays in the UI). */
  seek(time: number): void {
    if (!this.buffer) return;
    const target = clampTime(time, this.state.duration);
    if (this.state.loop && !isInsideLoop(target, this.state.loop)) {
      this.state = { ...this.state, loop: null };
      this.emit("loop");
    }
    if (this.state.playing) {
      this.stopSource();
      this.startSource(target);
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
      this.stopSource();
      this.startSource(from);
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
   * Peak level (0–1) of the master output right now, measured with an AnalyserNode after the
   * gain stage. Used by in-app verification; level meters (Phase 04) build on the same tap.
   */
  measurePeak(): number {
    if (!this.ctx || !this.master) return 0;
    if (!this.analyser) {
      this.analyser = this.ctx.createAnalyser();
      this.analyser.fftSize = 2048;
      this.master.connect(this.analyser);
    }
    const samples = new Float32Array(this.analyser.fftSize);
    this.analyser.getFloatTimeDomainData(samples);
    let peak = 0;
    for (const s of samples) peak = Math.max(peak, Math.abs(s));
    return peak;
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

  private startSource(from: number): void {
    const ctx = this.context();
    if (!this.buffer || !this.master) return;
    const source = ctx.createBufferSource();
    source.buffer = this.buffer;
    const { loop } = this.state;
    if (loop) {
      source.loop = true;
      source.loopStart = loop.start;
      source.loopEnd = loop.end;
    }
    source.connect(this.master);
    source.onended = () => {
      if (this.source !== source) return; // replaced by seek/loop change/pause
      this.source = null;
      this.finish();
    };
    const when = ctx.currentTime;
    source.start(when, from);
    this.source = source;
    this.state = { ...this.state, playing: true, anchorPosition: from, anchorClock: when };
  }

  private stopSource(): void {
    const source = this.source;
    this.source = null;
    if (!source) return;
    source.onended = null;
    try {
      source.stop();
    } catch {
      // already stopped
    }
    source.disconnect();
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
        this.stopSource();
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
