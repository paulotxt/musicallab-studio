// Dev-only: records a node's output on the audio thread, sample for sample (no main-thread
// ScriptProcessor, which loses render quanta when the main thread is late). Used by the in-app
// verification (tests/integration/ondemand_acceptance.py). Not part of production builds.

declare const currentFrame: number;
declare class AudioWorkletProcessor {
  readonly port: MessagePort;
  constructor(options?: unknown);
}
declare function registerProcessor(name: string, processor: unknown): void;

class RecorderProcessor extends AudioWorkletProcessor {
  private data: Float32Array[];
  private filled = 0;
  private startFrame = -1;
  private done = false;

  constructor(options: { processorOptions: { frames: number; channels: number } }) {
    super(options);
    const { frames, channels } = options.processorOptions;
    this.data = [...Array(channels)].map(() => new Float32Array(frames));
  }

  process(inputs: Float32Array[][]): boolean {
    if (this.done) return false;
    const input = inputs[0] ?? [];
    const n = input[0]?.length ?? 128;
    if (this.startFrame < 0) this.startFrame = currentFrame;
    const take = Math.min(n, this.data[0]!.length - this.filled);
    this.data.forEach((out, c) => {
      const src = input[c];
      if (src) out.set(src.subarray(0, take), this.filled);
    });
    this.filled += take;
    if (this.filled >= this.data[0]!.length) {
      this.done = true;
      this.port.postMessage({ startFrame: this.startFrame, channels: this.data }, this.data.map((d) => d.buffer));
      return false;
    }
    return true;
  }
}

registerProcessor("mlab-dev-recorder", RecorderProcessor);
