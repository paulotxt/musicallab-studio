// Main-thread side of the PCM player (ADR-019): the feeder that keeps the right blocks of the
// song inside the AudioWorklet node (the node itself is created in pcmPlayerNode.ts).

import type { PlayerMessage, PlayerReport } from "./pcmPlayerCore";
import { type PcmLayerSource, MAX_RANGE_FRAMES, readLayers } from "./pcmSource";

/** Frames per block: one Range request per layer per block (2.67 s at 48 kHz). */
export const BLOCK_FRAMES = MAX_RANGE_FRAMES;
/** Song seconds kept ahead of the play position (following the loop). */
export const PLAYER_AHEAD_SECONDS = 20;
/** Song seconds kept behind it. */
export const PLAYER_BEHIND_SECONDS = 3;
/** Block reads in flight at once. */
const MAX_IN_FLIGHT = 3;

/** The AudioWorkletNode, reduced to what the engine uses. */
export interface PlayerNode extends AudioNode {
  readonly port: {
    postMessage(message: PlayerMessage, transfer?: Transferable[]): void;
    onmessage: ((event: MessageEvent<PlayerReport>) => void) | null;
  };
}

export type PlayerFactory = (ctx: BaseAudioContext, channels: number, blockFrames: number) => Promise<PlayerNode>;

/** Song frame ranges [start, end) to hold, in the order they will be played, then behind. */
export function playRanges(
  position: number,
  loop: { start: number; end: number } | null,
  ahead: number,
  behind: number,
  total: number,
): [number, number][] {
  const ranges: [number, number][] = [];
  const p = Math.min(Math.max(0, position), total);
  if (loop && loop.end > loop.start && p < loop.end) {
    let at = p;
    let left = ahead;
    while (left > 0) {
      const end = Math.min(loop.end, at + left);
      ranges.push([at, end]);
      left -= end - at;
      at = loop.start;
      if (loop.end - loop.start >= ahead) continue;
      ranges.push([loop.start, loop.end]); // short loop: all of it
      break;
    }
  } else {
    ranges.push([p, Math.min(total, p + ahead)]);
  }
  ranges.push([Math.max(0, p - behind), p]);
  return ranges;
}

/** Block indices covering the ranges, in order, without repeats. */
export function blocksFor(ranges: [number, number][], blockFrames: number, total: number): number[] {
  const out: number[] = [];
  const add = (k: number) => {
    if (!out.includes(k)) out.push(k);
  };
  for (const [start, end] of ranges) {
    const last = Math.min(end, total);
    // An empty range at a position still needs the block that holds it.
    if (last <= start && start < total) add(Math.floor(start / blockFrames));
    for (let k = Math.floor(start / blockFrames); k * blockFrames < last; k++) add(k);
  }
  return out;
}

/**
 * Keeps the player's blocks in line with what playback needs: loads the wanted blocks (first
 * wanted first, a few reads in flight), sends them (transferred, not copied), drops the others.
 */
export class BlockFeeder {
  private layers: PcmLayerSource[] = [];
  private generation = 0;
  private held = new Set<number>();
  private loading = new Set<number>();
  private wanted: number[] = [];
  private waiters = new Map<number, ((ok: boolean) => void)[]>();
  private _error: string | null = null;

  constructor(
    private readonly post: (message: PlayerMessage, transfer?: Transferable[]) => void,
    readonly blockFrames: number,
  ) {}

  get heldBlocks(): number {
    return this.held.size;
  }

  get channels(): number {
    return 2 * this.layers.length;
  }

  get error(): string | null {
    return this._error;
  }

  /** New set of layers: everything held is dropped, pending reads are ignored. */
  setLayers(layers: PcmLayerSource[]): void {
    this.generation += 1;
    this.layers = layers;
    this.held.clear();
    this.loading.clear();
    this.wanted = [];
    this.post({ type: "clear" });
    for (const [, resolvers] of this.waiters) resolvers.forEach((r) => r(false));
    this.waiters.clear();
  }

  /** Blocks to hold, most urgent first. Others are released. */
  want(blocks: number[]): void {
    this.wanted = blocks;
    const keep = new Set(blocks);
    const drop = [...this.held].filter((k) => !keep.has(k));
    if (drop.length) {
      drop.forEach((k) => this.held.delete(k));
      this.post({ type: "drop", indices: drop });
    }
    this.pump();
  }

  /** Resolves when block `index` is held (true), or when it no longer can be (false). */
  waitFor(index: number): Promise<boolean> {
    if (this.held.has(index)) return Promise.resolve(true);
    return new Promise((resolve) => {
      const list = this.waiters.get(index) ?? [];
      list.push(resolve);
      this.waiters.set(index, list);
    });
  }

  private settle(index: number, ok: boolean): void {
    this.waiters.get(index)?.forEach((r) => r(ok));
    this.waiters.delete(index);
  }

  private pump(): void {
    if (!this.layers.length) return;
    const first = this.wanted[0];
    // The block playback starts in is read alone: it gets the whole disk bandwidth (seek latency).
    const urgent = first !== undefined && !this.held.has(first);
    for (const index of this.wanted) {
      if (this.loading.size >= (urgent && this.loading.has(first) ? 1 : MAX_IN_FLIGHT)) break;
      if (this.held.has(index) || this.loading.has(index)) continue;
      void this.load(index);
    }
    // Waiters on blocks nobody wants any more give up.
    const wanted = new Set(this.wanted);
    for (const index of [...this.waiters.keys()]) if (!wanted.has(index) && !this.loading.has(index)) this.settle(index, false);
  }

  private async load(index: number): Promise<void> {
    const generation = this.generation;
    this.loading.add(index);
    try {
      const channels = await readLayers(this.layers, index * this.blockFrames, this.blockFrames);
      if (generation !== this.generation) return;
      this.loading.delete(index);
      if (!this.wanted.includes(index)) {
        this.settle(index, false);
      } else {
        this.post({ type: "block", index, channels }, channels.map((c) => c.buffer));
        this.held.add(index);
        this._error = null;
        this.settle(index, true);
      }
    } catch (error) {
      if (generation !== this.generation) return;
      this.loading.delete(index);
      this._error = error instanceof Error ? error.message : String(error);
      this.settle(index, false);
      return; // not retried until the next want()
    }
    this.pump();
  }
}
