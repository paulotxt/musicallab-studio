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

/**
 * The slice of the song held by the worklet. Song frame f is node time (f - baseFrame) / sampleRate.
 * Layer buffers go in as channels [L0, R0, L1, R1, ...] in `layers` order (mono doubled).
 */
export class StretchWindow {
  private baseFrame = 0;
  private chunks: Chunk[] = [];

  constructor(
    private readonly node: StretchNode,
    private readonly sampleRate: number,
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
    void this.node.dropBuffers();
    this.baseFrame = Math.max(0, Math.floor(from * this.sampleRate));
    this.chunks = [];
  }

  /** True when [from, to) can be served without a reset (`to` may still need topping up). */
  covers(from: number): boolean {
    return this.chunks.length > 0 && from >= this.held.start && from <= this.held.end;
  }

  /** Appends song audio until `until` (s), in CHUNK_SECONDS buffers. */
  topUp(until: number, layers: AudioBuffer[]): void {
    const total = layers[0]?.length ?? 0;
    const target = Math.min(Math.ceil(until * this.sampleRate), total);
    const chunk = Math.round(CHUNK_SECONDS * this.sampleRate);
    let end = this.chunks.at(-1)?.end ?? this.baseFrame;
    while (end < target) {
      const n = Math.min(chunk, total - end);
      const arrays: Float32Array[] = [];
      for (const buffer of layers) {
        for (let c = 0; c < 2; c++) {
          const data = buffer.getChannelData(Math.min(c, buffer.numberOfChannels - 1));
          const out = new Float32Array(n); // stems can be a few frames shorter: zero-padded
          out.set(data.subarray(end, Math.min(end + n, data.length)));
          arrays.push(out);
        }
      }
      void this.node.addBuffers(arrays, arrays.map((a) => a.buffer));
      this.chunks.push({ start: end, end: end + n });
      end += n;
    }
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
