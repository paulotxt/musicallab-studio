import { useEffect, useState } from "react";

import type { AudioEngineEvent } from "../../audio/AudioEngine";
import { audioEngine } from "../../audio/engineInstance";

/** Re-renders on the given engine events and returns a value read from the engine. */
export function useEngineValue<T>(events: AudioEngineEvent[], read: () => T): T {
  const [value, setValue] = useState(read);
  useEffect(() => {
    const update = () => setValue(read);
    update();
    const offs = events.map((e) => audioEngine.on(e, update));
    return () => offs.forEach((off) => off());
    // eslint-disable-next-line react-hooks/exhaustive-deps -- events/read are static per call site
  }, []);
  return value;
}

export function useEnginePosition(): number {
  return useEngineValue(["timeupdate", "seek", "load"], () => audioEngine.position);
}

export function useEnginePlaying(): boolean {
  return useEngineValue(["play", "pause", "ended", "load"], () => audioEngine.playing);
}
