// Core of the PCM player AudioWorklet (ADR-019), free of worklet globals so it can be unit-tested.
//
// The song is held as fixed-size blocks indexed by song frame (block k = frames [k·B, (k+1)·B)),
// each with one Float32Array per output channel (layer i → channels 2i, 2i+1). The main thread
// decides which blocks are held (around the play position, following the loop) and sends them.
//
// Timing is in frames of the AudioContext clock. A "play" event maps output frame `output` to
// song frame `input`: at any later output frame f the song frame is input + (f − output), wrapped
// into [loopStart, loopEnd) when looping. So:
// - the start is on the exact frame (no interpolation: at 1x the output is the PCM, bit for bit);
// - an event that arrives late keeps the mapping (the first frames are skipped, sync is kept);
// - a missing block plays silence for its frames and is counted, without shifting the mapping.
// Only events at or after a new event's time are replaced by it (like the stretch node), so a
// "stop now" followed by "play later" both happen.

export type PlayerEvent =
  | { type: "play"; output: number; input: number; loopStart: number; loopEnd: number; total: number }
  | { type: "stop"; output: number };

export type PlayerMessage =
  | { type: "block"; index: number; channels: Float32Array[] }
  | { type: "drop"; indices: number[] }
  | { type: "clear" }
  | PlayerEvent;

export interface PlayerReport {
  type: "time";
  /** Output frame of the report. */
  frame: number;
  /** Song frame playing at `frame`, or −1 when stopped. */
  position: number;
  /** Frames played as silence because their block was missing (since creation). */
  underruns: number;
  /** Blocks held. */
  blocks: number;
}

export class PlayerCore {
  private blocks = new Map<number, Float32Array[]>();
  private queue: PlayerEvent[] = [];
  private active = false;
  private outBase = 0;
  private inBase = 0;
  private loopStart = 0;
  private loopEnd = 0;
  private total = 0;
  private underruns = 0;

  constructor(readonly blockFrames: number) {}

  handle(message: PlayerMessage): void {
    switch (message.type) {
      case "block":
        this.blocks.set(message.index, message.channels);
        break;
      case "drop":
        for (const index of message.indices) this.blocks.delete(index);
        break;
      case "clear":
        this.blocks.clear();
        break;
      default:
        this.queue = this.queue.filter((e) => e.output < message.output);
        this.queue.push(message);
    }
  }

  private apply(event: PlayerEvent): void {
    if (event.type === "stop") {
      this.active = false;
      return;
    }
    this.active = true;
    this.outBase = event.output;
    this.inBase = event.input;
    this.loopStart = event.loopStart;
    this.loopEnd = event.loopEnd;
    this.total = event.total;
  }

  /** Song frame heard at output frame `frame` (current segment). */
  positionAt(frame: number): number {
    let p = this.inBase + (frame - this.outBase);
    const span = this.loopEnd - this.loopStart;
    if (span > 0 && p >= this.loopEnd) p = this.loopStart + ((p - this.loopStart) % span);
    return p;
  }

  /** Fills `out` (one array per channel, same length) for output frames [start, start + n). */
  render(out: Float32Array[], start: number): void {
    const n = out[0]?.length ?? 0;
    const B = this.blockFrames;
    let i = 0;
    while (i < n) {
      const frame = start + i;
      while (this.queue.length && this.queue[0]!.output <= frame) this.apply(this.queue.shift()!);
      const nextEvent = this.queue.length ? this.queue[0]!.output - start : n;
      const end = Math.min(n, Math.max(nextEvent, i + 1));
      if (!this.active) {
        for (const channel of out) channel.fill(0, i, end);
        i = end;
        continue;
      }
      const pos = this.positionAt(frame);
      let len = end - i;
      if (pos < 0) len = Math.min(len, -pos);
      else {
        len = Math.min(len, B - (pos % B));
        if (this.loopEnd > this.loopStart && pos < this.loopEnd) len = Math.min(len, this.loopEnd - pos);
        if (pos < this.total) len = Math.min(len, this.total - pos);
      }
      const block = pos >= 0 && pos < this.total ? this.blocks.get(Math.floor(pos / B)) : undefined;
      if (block) {
        const offset = pos % B;
        out.forEach((channel, c) => {
          const data = block[c];
          if (data) channel.set(data.subarray(offset, offset + len), i);
          else channel.fill(0, i, i + len);
        });
      } else {
        for (const channel of out) channel.fill(0, i, i + len);
        if (pos >= 0 && pos < this.total) this.underruns += len;
      }
      i += len;
    }
  }

  report(frame: number): PlayerReport {
    return {
      type: "time",
      frame,
      position: this.active ? this.positionAt(frame) : -1,
      underruns: this.underruns,
      blocks: this.blocks.size,
    };
  }
}
