// Lets WaveSurfer render and interact (click/drag to seek, cursor, auto-scroll) while the
// AudioEngine stays the only player (ADR-011). WaveSurfer's Player accepts a `media` object with
// the HTMLMediaElement surface it touches (documented in wavesurfer.js dist/player.js); this class
// implements exactly that surface and forwards everything to the engine.

import type { AudioEngine, AudioEngineEvent } from "./AudioEngine";

type MediaEvent =
  | "loadedmetadata"
  | "durationchange"
  | "canplay"
  | "play"
  | "pause"
  | "seeking"
  | "seeked"
  | "timeupdate"
  | "volumechange"
  | "ratechange"
  | "emptied"
  | "ended"
  | "error";

type Handler = (...args: unknown[]) => void;

const HAVE_ENOUGH_DATA = 4;

export class EngineMediaAdapter {
  private handlers = new Map<MediaEvent, Set<Handler>>();
  private unsubscribe: (() => void)[] = [];

  // HTMLMediaElement fields Player reads or writes.
  autoplay = false;
  controls = false;
  crossOrigin: string | null = null;
  preservesPitch = true;
  seeking = false;
  error: Error | null = null;
  private _src = "";

  constructor(private readonly engine: AudioEngine) {
    const forward = (from: AudioEngineEvent, ...to: MediaEvent[]) => {
      this.unsubscribe.push(engine.on(from, () => to.forEach((e) => this.dispatch(e))));
    };
    forward("load", "loadedmetadata", "durationchange", "canplay");
    forward("play", "play");
    forward("pause", "pause");
    forward("ended", "ended");
    forward("timeupdate", "timeupdate");
    forward("seek", "seeking", "seeked");
    forward("volume", "volumechange");
  }

  // -- EventTarget-like surface -------------------------------------------------------------
  addEventListener(event: MediaEvent, handler: Handler, options?: { once?: boolean }): () => void {
    let set = this.handlers.get(event);
    if (!set) {
      set = new Set();
      this.handlers.set(event, set);
    }
    const wrapped: Handler = options?.once
      ? (...args) => {
          this.removeEventListener(event, wrapped);
          handler(...args);
        }
      : handler;
    set.add(wrapped);
    return () => this.removeEventListener(event, wrapped);
  }

  removeEventListener(event: MediaEvent, handler: Handler): void {
    this.handlers.get(event)?.delete(handler);
  }

  private dispatch(event: MediaEvent): void {
    for (const handler of [...(this.handlers.get(event) ?? [])]) handler();
  }

  // -- media surface ------------------------------------------------------------------------
  get readyState(): number {
    return this.engine.loaded ? HAVE_ENOUGH_DATA : 0;
  }
  get src(): string {
    return this._src;
  }
  set src(value: string) {
    this._src = value; // audio is loaded into the engine by the Studio, not by WaveSurfer
  }
  get currentSrc(): string {
    return this._src;
  }
  get currentTime(): number {
    return this.engine.position;
  }
  set currentTime(value: number) {
    this.engine.seek(value);
  }
  get duration(): number {
    return this.engine.loaded ? this.engine.duration : Number.NaN;
  }
  get paused(): boolean {
    return !this.engine.playing;
  }
  get ended(): boolean {
    return false; // after the end the engine is simply paused at `duration`
  }
  get volume(): number {
    return this.engine.volume;
  }
  set volume(value: number) {
    this.engine.setVolume(value);
  }
  get muted(): boolean {
    return this.engine.muted;
  }
  set muted(value: boolean) {
    this.engine.setMuted(value);
  }
  get playbackRate(): number {
    return 1; // speed control arrives with time-stretch in Phase 05
  }
  set playbackRate(_value: number) {
    // ignored until Phase 05
  }

  play(): Promise<void> {
    return this.engine.play();
  }
  pause(): void {
    this.engine.pause();
  }
  load(): void {}
  remove(): void {}
  removeAttribute(_name: string): void {
    this._src = "";
  }
  canPlayType(_type: string): string {
    return "probably";
  }
  setSinkId(_id: string): Promise<void> {
    return Promise.reject(new Error("Output device selection is not implemented"));
  }

  destroy(): void {
    this.unsubscribe.forEach((off) => off());
    this.unsubscribe = [];
    this.handlers.clear();
  }
}
