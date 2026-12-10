import { describe, expect, it } from "vitest";

import { buildExportRequest, formatPeak, type PlaybackSnapshot, tempoSummary } from "./exportPlan";

const snapshot: PlaybackSnapshot = {
  layers: [
    { track_id: "o", name: "original", label: "Original", gain: 0, pan: 0 },
    { track_id: "v", name: "vocals", label: "Voz", gain: 2, pan: -0.5 },
    { track_id: "d", name: "drums", label: "Bateria", gain: 0, pan: 0 },
  ],
  rate: 0.75,
  semitones: 2,
  sampleRate: 48000,
  loop: { start: 10, end: 20 },
};

describe("buildExportRequest", () => {
  it("sends the layers exactly as they play", () => {
    const result = buildExportRequest({ kind: "mix", format: "wav", bitDepth: 24, range: "song", stems: [] }, snapshot);
    expect(result).toEqual({
      request: {
        kind: "mix", format: "wav", bit_depth: 24, sample_rate: 48000, rate: 0.75, semitones: 2,
        start_s: 0, end_s: null, layers: snapshot.layers, stem_ids: [],
      },
    });
  });

  it("maps stem names to track ids in playback order and uses the loop", () => {
    const result = buildExportRequest(
      { kind: "stems", format: "flac", bitDepth: 16, range: "loop", stems: ["drums", "vocals"] }, snapshot);
    expect("request" in result && result.request).toMatchObject({ stem_ids: ["v", "d"], start_s: 10, end_s: 20 });
  });

  it("refuses what cannot be exported", () => {
    const silent = { ...snapshot, layers: snapshot.layers.map((l) => ({ ...l, gain: 0 })) };
    expect(buildExportRequest({ kind: "mix", format: "mp3", bitDepth: 24, range: "song", stems: [] }, silent)).toHaveProperty("error");
    expect(buildExportRequest({ kind: "stems", format: "mp3", bitDepth: 24, range: "song", stems: [] }, snapshot)).toHaveProperty("error");
    expect(buildExportRequest({ kind: "mix", format: "mp3", bitDepth: 24, range: "loop", stems: [] }, { ...snapshot, loop: null }))
      .toHaveProperty("error");
    expect(buildExportRequest({ kind: "mix", format: "mp3", bitDepth: 24, range: "song", stems: [] }, { ...snapshot, layers: [] }))
      .toHaveProperty("error");
  });
});

describe("summaries", () => {
  it("formats speed, pitch and peaks", () => {
    expect(tempoSummary(1, 0)).toBeNull();
    expect(tempoSummary(0.75, -2)).toBe("0,75× · −2 st");
    expect(tempoSummary(1, 3)).toBe("+3 st");
    expect(formatPeak(-0.43)).toBe("−0,4 dBFS");
    expect(formatPeak(1.24)).toBe("+1,2 dBFS");
    expect(formatPeak(null)).toBe("silêncio");
  });
});
