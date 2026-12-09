// Vite plugin: serves/emits the Signalsmith Stretch AudioWorklet module (npm signalsmith-stretch
// 1.3.2, MIT, Geraint Luff) as a same-origin file, with one fix applied (ADR-018).
//
// The fix: in WasmProcessor.process(), the loop that copies input from the queued buffers adds
// `count` to the buffer-start counter and never advances `inputSamples`, so whenever more than one
// buffer is queued and the read window does not end exactly at a buffer end, the next iteration
// copies a too-long slice and throws RangeError. A processor that throws is never called again:
// the node goes silent for good (measured in the app: processorerror with two 1 s buffers). The fix
// advances `inputSamples` by what was copied and moves the buffer-start counter to the buffer end.
//
// The source is read from the pinned package in node_modules (nothing vendored); the build fails if
// the original snippet is not found exactly once, so a package update cannot silently skip the fix.

/// <reference types="node" />
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname, join } from "node:path";

import type { Plugin } from "vite";

export const WORKLET_FILE = "signalsmith-stretch.worklet.js";

const BUGGY = /audioSamples \+= count;(\s*)blockSamples \+= count;(\s*)\} else \{ \/\/ we're already past this buffer - skip it\s*audioSamples \+= audioBuffer\[0\]\.length;\s*\}/g;
const FIXED = "inputSamples += count;$1blockSamples += count;$2}$2audioSamples = bufferEnd; // MusicalLab fix (ADR-018)";

export function patchedWorkletSource(): string {
  const entry = createRequire(import.meta.url).resolve("signalsmith-stretch");
  const source = readFileSync(join(dirname(entry), "SignalsmithStretch.mjs"), "utf8");
  const matches = source.match(BUGGY)?.length ?? 0;
  if (matches !== 1) {
    throw new Error(`signalsmith-stretch: expected the multi-buffer read snippet once, found ${matches}; review the ADR-018 fix`);
  }
  return source.replace(BUGGY, FIXED);
}

export function signalsmithWorklet(): Plugin {
  let cached: string | null = null;
  const source = () => (cached ??= patchedWorkletSource());
  return {
    name: "musicallab-signalsmith-worklet",
    configureServer(server) {
      server.middlewares.use(`/${WORKLET_FILE}`, (_req, res) => {
        res.setHeader("Content-Type", "text/javascript");
        res.end(source());
      });
    },
    generateBundle() {
      this.emitFile({ type: "asset", fileName: WORKLET_FILE, source: source() });
    },
  };
}
