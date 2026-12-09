// AudioWorklet entry of the PCM player (ADR-019). Loaded with `?worker&url`, so Vite bundles it
// (with pcmPlayerCore) into one same-origin file: no blob: URL, no CSP change.

import { PlayerCore, type PlayerMessage } from "./pcmPlayerCore";

declare const currentFrame: number;
declare const sampleRate: number;
declare class AudioWorkletProcessor {
  readonly port: MessagePort;
  constructor(options?: unknown);
}
declare function registerProcessor(name: string, processor: unknown): void;

/** Position reports per second (refills and the end of the song ride on them). */
const REPORTS_PER_SECOND = 8;

class PcmPlayerProcessor extends AudioWorkletProcessor {
  private core: PlayerCore;
  private nextReport = 0;
  private readonly reportEvery: number;

  constructor(options: { processorOptions: { blockFrames: number } }) {
    super(options);
    this.core = new PlayerCore(options.processorOptions.blockFrames);
    this.reportEvery = Math.round(sampleRate / REPORTS_PER_SECOND);
    this.port.onmessage = (event: MessageEvent<PlayerMessage>) => this.core.handle(event.data);
  }

  process(_inputs: Float32Array[][], outputs: Float32Array[][]): boolean {
    const out = outputs[0];
    if (out && out.length) this.core.render(out, currentFrame);
    if (currentFrame >= this.nextReport) {
      this.nextReport = currentFrame + this.reportEvery;
      this.port.postMessage(this.core.report(currentFrame));
    }
    return true;
  }
}

registerProcessor("mlab-pcm-player", PcmPlayerProcessor);
