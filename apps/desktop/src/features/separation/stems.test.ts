import { describe, expect, it } from "vitest";

import { deviceLabel, stemLabel } from "./stems";

describe("stem labels", () => {
  it("labels known stems in Portuguese", () => {
    expect(stemLabel("vocals")).toBe("Voz");
    expect(stemLabel("piano")).toBe("Piano");
    expect(stemLabel("xyz")).toBe("xyz");
  });

  it("labels devices", () => {
    expect(deviceLabel("cuda")).toBe("GPU (CUDA)");
    expect(deviceLabel("cache")).toBe("cache");
  });
});
