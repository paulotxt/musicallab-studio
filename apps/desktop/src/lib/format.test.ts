import { describe, expect, it } from "vitest";

import { formatBytes, formatDateTime, formatUptime } from "./format";

describe("formatBytes", () => {
  it("scales units", () => {
    expect(formatBytes(0)).toBe("0 B");
    expect(formatBytes(1536)).toBe("1.5 KB");
    expect(formatBytes(8188 * 1024 * 1024)).toBe("8.0 GB");
    expect(formatBytes(219.5 * 1024 ** 3)).toBe("220 GB");
  });

  it("rejects invalid input", () => {
    expect(formatBytes(-1)).toBe("—");
    expect(formatBytes(Number.NaN)).toBe("—");
  });
});

describe("formatUptime", () => {
  it("formats seconds, minutes and hours", () => {
    expect(formatUptime(5.9)).toBe("5s");
    expect(formatUptime(125)).toBe("2m 5s");
    expect(formatUptime(3725)).toBe("1h 2m");
  });
});

describe("formatDateTime", () => {
  it("handles null and invalid dates", () => {
    expect(formatDateTime(null)).toBe("—");
    expect(formatDateTime("not-a-date")).toBe("—");
    expect(formatDateTime("2026-12-04T12:00:00Z")).not.toBe("—");
  });
});
