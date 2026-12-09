// Reading the playback PCM cache in blocks (ADR-019). Each layer is a file of raw float32
// little-endian frames, stereo interleaved, at the AudioContext's rate, written by the engine
// (POST /projects/{id}/playback). Reads go through Tauri's asset protocol with HTTP Range; it
// answers at most 1,024,000 bytes per request (measured), so a read is split into pieces of at
// most MAX_RANGE_FRAMES and a short answer is continued.

/** One layer of the song as the engine sees it: frames at the context rate, read in pieces. */
export interface PcmLayerSource {
  readonly frames: number;
  /** Frames [start, start + count) as [left, right], zero-padded outside the file. */
  read(start: number, count: number): Promise<[Float32Array, Float32Array]>;
}

export const CHANNELS = 2;
const BYTES_PER_FRAME = 4 * CHANNELS;
/** 1,024,000 bytes: the asset protocol's largest answer to a Range request. */
export const MAX_RANGE_FRAMES = 128_000;

export type RangeFetch = (url: string, startByte: number, endByte: number) => Promise<ArrayBuffer>;

/** GET with `Range: bytes=start-(end-1)`; anything but 206 is an error (it would be the whole file). */
export const fetchRange: RangeFetch = async (url, startByte, endByte) => {
  const response = await fetch(url, { headers: { Range: `bytes=${startByte}-${endByte - 1}` } });
  if (response.status !== 206) {
    throw new Error(`Leitura parcial do áudio falhou (HTTP ${response.status})`);
  }
  return response.arrayBuffer();
};

export class AssetPcmLayer implements PcmLayerSource {
  constructor(
    private readonly url: string,
    readonly frames: number,
    private readonly fetchBytes: RangeFetch = fetchRange,
  ) {}

  async read(start: number, count: number): Promise<[Float32Array, Float32Array]> {
    const left = new Float32Array(count);
    const right = new Float32Array(count);
    const from = Math.max(0, start);
    const to = Math.min(this.frames, start + count);
    const pieces: [number, number][] = [];
    for (let f = from; f < to; f += MAX_RANGE_FRAMES) pieces.push([f, Math.min(f + MAX_RANGE_FRAMES, to)]);
    await Promise.all(
      pieces.map(async ([pieceStart, pieceEnd]) => {
        let f = pieceStart;
        while (f < pieceEnd) {
          const bytes = await this.fetchBytes(this.url, f * BYTES_PER_FRAME, pieceEnd * BYTES_PER_FRAME);
          const got = Math.floor(bytes.byteLength / BYTES_PER_FRAME);
          if (got === 0 || bytes.byteLength % BYTES_PER_FRAME) throw new Error("Bloco de áudio incompleto");
          // x86/ARM are little-endian, like the file: the bytes are the floats.
          const data = new Float32Array(bytes, 0, got * CHANNELS);
          const offset = f - start;
          for (let i = 0; i < got && f + i < pieceEnd; i++) {
            left[offset + i] = data[2 * i]!;
            right[offset + i] = data[2 * i + 1]!;
          }
          f += got;
        }
      }),
    );
    return [left, right];
  }
}

/** Frames [start, start + count) of every layer: [L0, R0, L1, R1, ...] (the node's channel order). */
export async function readLayers(layers: PcmLayerSource[], start: number, count: number): Promise<Float32Array[]> {
  const parts = await Promise.all(layers.map((layer) => layer.read(start, count)));
  return parts.flat();
}
