// Dev-only: sample-exact recording of a node's output (see recorder.worklet.ts).

import workletUrl from "./recorder.worklet.ts?worker&url";

const loaded = new WeakMap<BaseAudioContext, Promise<void>>();

/**
 * Records `seconds` of `source` (output `output`, `channels` channels, discrete) starting now.
 * Resolves with the audio-clock frame of the first sample and one array per channel.
 */
export async function record(
  ctx: AudioContext,
  source: AudioNode,
  seconds: number,
  channels = 2,
  output = 0,
): Promise<{ startFrame: number; channels: Float32Array[] }> {
  let loading = loaded.get(ctx);
  if (!loading) {
    loading = ctx.audioWorklet.addModule(workletUrl);
    loaded.set(ctx, loading);
  }
  await loading;
  const frames = Math.round(seconds * ctx.sampleRate);
  const node = new AudioWorkletNode(ctx, "mlab-dev-recorder", {
    numberOfInputs: 1,
    numberOfOutputs: 0,
    channelCount: channels,
    channelCountMode: "explicit",
    channelInterpretation: "discrete",
    processorOptions: { frames, channels },
  });
  const result = new Promise<{ startFrame: number; channels: Float32Array[] }>((resolve) => {
    node.port.onmessage = (event) => resolve(event.data);
  });
  source.connect(node, output);
  try {
    return await result;
  } finally {
    source.disconnect(node);
  }
}
