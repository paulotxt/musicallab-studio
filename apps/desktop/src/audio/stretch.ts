// Real-time time-stretch and pitch-shift (Phase 05, ADR-018) with Signalsmith Stretch
// (MIT, npm signalsmith-stretch 1.3.2): an AudioWorklet running WebAssembly.
//
// Facts about 1.3.2 this code relies on (read from its source, measured in the app):
// - `schedule({output, input, rate, semitones, active, loopStart, loopEnd})` maps output clock
//   time `output` to input time `input` and compensates its own latency (0.12 s): scheduled at
//   least `latency()` ahead, a sound at input time x is heard exactly at output + (x - input)/rate
//   (measured: 0-3 ms, no constant lag).
// - Every `schedule` call removes all changes scheduled at or after the current time, so only ONE
//   future change can be pending. The engine never queues two.
// - Before a scheduled start the node keeps its previous segment (inactive = silence).
// - It must be created with one input (left unconnected), see createSignalsmithStretch.
// - The worklet's `process()` always returns true, so a node can never be released: an inactive
//   node still runs its STFT on zeros (~3 % of a core for 14 channels). One node per AudioContext,
//   created on first use, with a fixed channel count.
// - With more than one buffer queued, the published worklet throws in process() (and dies); the
//   app serves it with a fix applied at build time (signalsmithWorklet.ts).
// - `addBuffers(arrays, transfer)` appends after the buffers already held; `dropBuffers(t)` drops
//   whole buffers ending before node time t; `dropBuffers()` clears everything and resets node
//   time 0. Node time 0 is song time `StretchWindow.base`.

export const MIN_RATE = 0.5;
export const MAX_RATE = 1.5;
export const MIN_SEMITONES = -12;
export const MAX_SEMITONES = 12;
/** Original + up to 6 stems, stereo. Fixed for the life of the node (see above). */
export const MAX_STRETCH_LAYERS = 7;
export const STRETCH_CHANNELS = 2 * MAX_STRETCH_LAYERS;

/** Song seconds per buffer handed to the worklet. */
const CHUNK_SECONDS = 10;
/** Song audio kept ahead of the play position, in real (clock) seconds. */
export const AHEAD_SECONDS = 30;
/** Song audio kept behind the play position (seconds). */
export const BEHIND_SECONDS = 5;

export interface StretchChange {
  output: number;
  active?: boolean;
  input?: number;
  rate?: number;
  semitones?: number;
  loopStart?: number;
  loopEnd?: number;
}

/** The AudioWorkletNode returned by SignalsmithStretch, with its message-based methods. */
export interface StretchNode extends AudioNode {
  /** Fired if the worklet's process() throws: the node is dead from then on. */
  onprocessorerror: ((event: Event) => void) | null;
  schedule(change: StretchChange): Promise<unknown>;
  addBuffers(buffers: Float32Array[], transfer?: Transferable[]): Promise<number>;
  dropBuffers(toSeconds?: number): Promise<{ start: number; end: number }>;
  latency(): Promise<number>;
  setUpdateInterval(seconds: number, callback?: (inputTime: number) => void): Promise<unknown>;
}

export type StretchFactory = (ctx: BaseAudioContext, channels: number) => Promise<StretchNode>;

/** Served by the Vite plugin in signalsmithWorklet.ts (same origin, with the multi-buffer fix). */
export const WORKLET_URL = `${import.meta.env.BASE_URL}signalsmith-stretch.worklet.js`;

/**
 * Loads the package lazily (its WASM is ~100 KB of base64). The worklet module is the package's
 * own file, patched at build time and served from the app origin, never a blob: URL, so the CSP
 * needs only 'wasm-unsafe-eval' added to script-src.
 */
export const createSignalsmithStretch: StretchFactory = async (ctx, channels) => {
  const { default: SignalsmithStretch } = await import("signalsmith-stretch");
  SignalsmithStretch.moduleUrl = WORKLET_URL;
  const node = (await SignalsmithStretch(ctx, {
    // One (unconnected) input, as in the package's defaults: with none, its process() throws
    // while inactive (`inputs[c % inputs.length]` on undefined) and the browser never calls it
    // again, so the node would stay silent forever.
    numberOfInputs: 1,
    numberOfOutputs: 1,
    outputChannelCount: [channels],
  })) as unknown as StretchNode;
  node.channelInterpretation = "discrete";
  return node;
};

export function clampRate(rate: number): number {
  return Number.isFinite(rate) ? Math.min(Math.max(rate, MIN_RATE), MAX_RATE) : 1;
}

export function clampSemitones(semitones: number): number {
  return Number.isFinite(semitones) ? Math.min(Math.max(semitones, MIN_SEMITONES), MAX_SEMITONES) : 0;
}

export function isUnity(rate: number, semitones: number): boolean {
  return rate === 1 && semitones === 0;
}

interface Chunk {
  start: number; // song frame
  end: number;
}

/** Reads song frames [start, start + count) of every layer as [L0, R0, L1, R1, ...]. */
export type FrameReader = (start: number, count: number) => Promise<Float32Array[]>;

/**
 * The slice of the song held by the worklet. Song frame f is node time (f - baseFrame) / sampleRate.
 * Layer audio goes in as channels [L0, R0, L1, R1, ...] in layer order, read from the playback PCM
 * cache (ADR-019). Reads start in parallel but are appended in order; `reset` discards reads
 * still in flight.
 */
export class StretchWindow {
  private baseFrame = 0;
  private chunks: Chunk[] = [];
  /** End of what has been requested (appended or in flight). */
  private requested = 0;
  private generation = 0;
  private appending: Promise<void> = Promise.resolve();

  constructor(
    private readonly node: StretchNode,
    private readonly sampleRate: number,
    private readonly read: FrameReader,
    private readonly totalFrames: () => number,
  ) {}

  /** Song time (s) of node time 0. */
  get base(): number {
    return this.baseFrame / this.sampleRate;
  }

  /** Song seconds held: [start, end). */
  get held(): { start: number; end: number } {
    const sr = this.sampleRate;
    return this.chunks.length
      ? { start: this.chunks[0]!.start / sr, end: this.chunks.at(-1)!.end / sr }
      : { start: this.base, end: this.base };
  }

  toNode(song: number): number {
    return song - this.base;
  }

  /** Drops everything; node time 0 becomes song time `from` (frame-aligned). */
  reset(from: number): void {
    this.generation += 1;
    void this.node.dropBuffers();
    this.baseFrame = Math.max(0, Math.floor(from * this.sampleRate));
    this.requested = this.baseFrame;
    this.chunks = [];
    this.appending = Promise.resolve();
  }

  /** True when song time `from` is held (appended), so the node can be scheduled there. */
  covers(from: number): boolean {
    return this.chunks.length > 0 && from >= this.held.start && from < this.held.end;
  }

  /**
   * Requests song audio until `until` (s), in pieces of at most CHUNK_SECONDS. Resolves when all
   * of it is appended (or the window was reset meanwhile).
   */
  topUp(until: number): Promise<void> {
    const total = this.totalFrames();
    const target = Math.min(Math.ceil(until * this.sampleRate), total);
    const chunk = Math.round(CHUNK_SECONDS * this.sampleRate);
    const generation = this.generation;
    while (this.requested < target) {
      const start = this.requested;
      const n = Math.min(chunk, target - start);
      this.requested += n;
      const reading = this.read(start, n);
      reading.catch(() => {}); // reported where it is awaited below
      this.appending = this.appending.then(async () => {
        const arrays = await reading;
        if (generation !== this.generation) return;
        void this.node.addBuffers(arrays, arrays.map((a) => a.buffer));
        this.chunks.push({ start, end: start + n });
      });
    }
    const done = this.appending;
    // A failed read stops the chain for this window; the next reset starts a new one.
    this.appending = done.catch(() => {
      if (generation === this.generation) this.requested = this.chunks.at(-1)?.end ?? this.baseFrame;
    });
    return done;
  }

  /** Releases everything (another path is playing). */
  clear(): void {
    if (this.chunks.length || this.requested !== this.baseFrame) this.reset(this.base);
  }

  get heldFrames(): number {
    return this.chunks.reduce((sum, c) => sum + (c.end - c.start), 0);
  }

  /** Releases whole buffers that end before song time `before`. */
  dropBefore(before: number): void {
    const frame = Math.floor(before * this.sampleRate);
    let dropped = false;
    while (this.chunks.length > 1 && this.chunks[0]!.end <= frame) {
      this.chunks.shift();
      dropped = true;
    }
    if (dropped) void this.node.dropBuffers((this.chunks[0]!.start - this.baseFrame) / this.sampleRate);
  }
}
