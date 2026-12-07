import { describe, expect, it } from "vitest";

import { projectFilePath, parsePeaks } from "../../audio/projectFiles";
import { fileNameOf, hasAudioExtension } from "../../stores/importStore";
import { actionForKey } from "./shortcuts";

const key = (k: string, mods: Partial<KeyboardEvent> = {}) => ({
  key: k,
  shiftKey: false,
  ctrlKey: false,
  metaKey: false,
  altKey: false,
  ...mods,
});

describe("studio shortcuts", () => {
  it("maps keys to actions", () => {
    expect(actionForKey(key(" "))).toEqual({ type: "toggle" });
    expect(actionForKey(key("Home"))).toEqual({ type: "seek", to: "start" });
    expect(actionForKey(key("ArrowLeft"))).toEqual({ type: "skip", seconds: -5 });
    expect(actionForKey(key("ArrowRight", { shiftKey: true }))).toEqual({ type: "skip", seconds: 1 });
    expect(actionForKey(key("L"))).toEqual({ type: "loop" });
    expect(actionForKey(key("m"))).toEqual({ type: "marker" });
    expect(actionForKey(key("+"))).toEqual({ type: "zoom", delta: 1 });
    expect(actionForKey(key("Escape"))).toEqual({ type: "clearSelection" });
  });

  it("leaves modified keys to the system", () => {
    expect(actionForKey(key("l", { ctrlKey: true }))).toBeNull();
    expect(actionForKey(key("x"))).toBeNull();
  });
});

describe("project files", () => {
  it("joins the data dir with stored POSIX paths", () => {
    expect(projectFilePath("C:\\Users\\u\\AppData\\Local\\com.musicallab.studio\\", "projects/p1/source/original.mp3")).toBe(
      "C:\\Users\\u\\AppData\\Local\\com.musicallab.studio\\projects\\p1\\source\\original.mp3",
    );
    expect(projectFilePath("/home/u/.local/share/app", "projects/p1/peaks/t.json")).toBe(
      "/home/u/.local/share/app/projects/p1/peaks/t.json",
    );
  });

  it("rejects traversal in stored paths", () => {
    expect(() => projectFilePath("C:\\data", "projects/../../secret.txt")).toThrow();
    expect(() => projectFilePath("C:\\data", "projects//x")).toThrow();
  });

  it("validates the peaks file", () => {
    expect(parsePeaks({ version: 1, peaks_per_second: 200, length: 2, data: [-1, 1, -0.5, 0.5] }).length).toBe(2);
    expect(() => parsePeaks({ version: 1, peaks_per_second: 200, length: 3, data: [0, 0] })).toThrow();
    expect(() => parsePeaks(null)).toThrow();
  });

  it("recognizes importable files by extension", () => {
    expect(hasAudioExtension("C:\\Music\\Song.FLAC")).toBe(true);
    expect(hasAudioExtension("C:\\Music\\notes.txt")).toBe(false);
    expect(fileNameOf("C:\\Music\\Song.mp3")).toBe("Song.mp3");
  });
});
