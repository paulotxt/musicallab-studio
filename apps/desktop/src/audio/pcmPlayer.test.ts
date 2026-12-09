import { describe, expect, it } from "vitest";

import { BlockFeeder, blocksFor, playRanges } from "./pcmPlayer";
import type { PlayerMessage } from "./pcmPlayerCore";
import { AssetPcmLayer, type PcmLayerSource, type RangeFetch } from "./pcmSource";

describe("playRanges / blocksFor", () => {
  it("holds ahead and behind the position, clipped to the song", () => {
    expect(playRanges(500, null, 300, 100, 1000)).toEqual([
      [500, 800],
      [400, 500],
    ]);
    expect(playRanges(900, null, 300, 100, 1000)).toEqual([
      [900, 1000],
      [800, 900],
    ]);
    expect(blocksFor(playRanges(500, null, 300, 100, 1000), 100, 1000)).toEqual([5, 6, 7, 4]);
  });

  it("follows a long loop back to its start, and holds a short loop whole", () => {
    expect(playRanges(450, { start: 200, end: 500 }, 200, 0, 1000)).toEqual([
      [450, 500],
      [200, 350],
      [450, 450],
    ]);
    expect(blocksFor(playRanges(450, { start: 200, end: 500 }, 200, 0, 1000), 100, 1000)).toEqual([4, 2, 3]);
    expect(playRanges(260, { start: 250, end: 300 }, 200, 0, 1000)).toEqual([
      [260, 300],
      [250, 300],
      [260, 260],
    ]);
  });

  it("at the very start or end still names a block, never one past the song", () => {
    expect(blocksFor(playRanges(0, null, 50, 10, 1000), 100, 1000)).toEqual([0]);
    expect(blocksFor(playRanges(1000, null, 50, 10, 1000), 100, 1000)).toEqual([9]);
  });
});

/** A layer whose frame f has value f in both channels. */
function rampLayer(frames: number): PcmLayerSource {
  return {
    frames,
    read: async (start, count) => {
      const data = Float32Array.from({ length: count }, (_, i) => (start + i < frames ? start + i : 0));
      return [data, data.slice()];
    },
  };
}

describe("BlockFeeder", () => {
  function setup(frames = 1000) {
    const messages: PlayerMessage[] = [];
    const feeder = new BlockFeeder((m) => messages.push(m), 100);
    feeder.setLayers([rampLayer(frames), rampLayer(frames)]);
    return { feeder, messages, blocks: () => messages.filter((m) => m.type === "block") };
  }

  it("loads wanted blocks in order and sends every layer as a channel pair", async () => {
    const { feeder, blocks } = setup();
    feeder.want([3, 4]);
    expect(await feeder.waitFor(3)).toBe(true);
    expect(await feeder.waitFor(4)).toBe(true);
    const [first] = blocks() as Extract<PlayerMessage, { type: "block" }>[];
    expect(first?.index).toBe(3);
    expect(first?.channels).toHaveLength(4);
    expect(first?.channels[2]?.[5]).toBe(305);
    expect(feeder.heldBlocks).toBe(2);
  });

  it("drops what is no longer wanted and ignores reads made for old layers", async () => {
    const { feeder, messages } = setup();
    feeder.want([1, 2]);
    await feeder.waitFor(2);
    feeder.want([2, 3]);
    expect(messages).toContainEqual({ type: "drop", indices: [1] });
    const pending = feeder.waitFor(3);
    feeder.setLayers([rampLayer(500)]);
    expect(await pending).toBe(false);
    expect(feeder.heldBlocks).toBe(0);
    expect(messages.at(-1)).toEqual({ type: "clear" });
    await Promise.resolve();
    expect(messages.filter((m) => m.type === "block" && m.index === 3)).toHaveLength(0);
  });

  it("reads the block playback starts in alone, then the rest in parallel", async () => {
    const pending: { start: number; release: () => void }[] = [];
    const layer: PcmLayerSource = {
      frames: 1000,
      read: (start, count) =>
        new Promise((resolve) => {
          const data = new Float32Array(count);
          pending.push({ start, release: () => resolve([data, data.slice()]) });
        }),
    };
    const feeder = new BlockFeeder(() => {}, 100);
    feeder.setLayers([layer]);
    feeder.want([0, 1, 2, 3]);
    expect(pending.map((p) => p.start)).toEqual([0]);
    const first = feeder.waitFor(0);
    pending[0]!.release();
    expect(await first).toBe(true);
    expect(pending.map((p) => p.start)).toEqual([0, 100, 200, 300]);
  });

  it("reports a read failure and gives up on that block", async () => {
    const messages: PlayerMessage[] = [];
    const feeder = new BlockFeeder((m) => messages.push(m), 100);
    feeder.setLayers([{ frames: 1000, read: () => Promise.reject(new Error("disco")) }]);
    feeder.want([0]);
    expect(await feeder.waitFor(0)).toBe(false);
    expect(feeder.error).toBe("disco");
  });
});

describe("AssetPcmLayer", () => {
  it("reads interleaved float32 with Range, continuing short answers, zero-padding past the end", async () => {
    const frames = 300_000;
    const file = new Float32Array(frames * 2).map((_, i) => (i % 2 ? -1 : 1) * Math.floor(i / 2));
    const requests: [number, number][] = [];
    const fetchBytes: RangeFetch = async (_url, a, b) => {
      requests.push([a, b]);
      const end = Math.min(b, a + 1_024_000, file.byteLength); // the asset protocol's cap
      return file.buffer.slice(a, end);
    };
    const layer = new AssetPcmLayer("asset://x", frames, fetchBytes);
    const [left, right] = await layer.read(250_000, 60_000);
    expect(left[0]).toBe(250_000);
    expect(right[1]).toBe(-250_001);
    expect(left[49_999]).toBe(299_999);
    expect(left[50_000]).toBe(0); // past the end
    expect(requests.every(([a, b]) => b - a <= 1_024_000)).toBe(true);
    const [l2] = await layer.read(0, 200_000); // two pieces
    expect(l2.every((v, i) => v === i)).toBe(true);
  });

  it("rejects a non-partial answer", async () => {
    const layer = new AssetPcmLayer("asset://x", 10, async () => new ArrayBuffer(3));
    await expect(layer.read(0, 10)).rejects.toThrow("incompleto");
  });
});
