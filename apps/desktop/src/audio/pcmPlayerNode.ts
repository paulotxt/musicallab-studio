// Creates the PCM player AudioWorkletNode (ADR-019). Kept apart from the engine so unit tests
// never import the worklet bundle.

import type { PlayerFactory, PlayerNode } from "./pcmPlayer";
import workletUrl from "./pcmPlayer.worklet.ts?worker&url";

const modulesLoaded = new WeakMap<BaseAudioContext, Promise<void>>();

export const createPcmPlayer: PlayerFactory = async (ctx, channels, blockFrames) => {
  let loading = modulesLoaded.get(ctx);
  if (!loading) {
    loading = ctx.audioWorklet.addModule(workletUrl);
    modulesLoaded.set(ctx, loading);
  }
  await loading;
  const node = new AudioWorkletNode(ctx, "mlab-pcm-player", {
    numberOfInputs: 0,
    numberOfOutputs: 1,
    outputChannelCount: [channels],
    processorOptions: { blockFrames },
  });
  node.channelInterpretation = "discrete";
  return node as unknown as PlayerNode;
};
