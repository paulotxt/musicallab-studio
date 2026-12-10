import { describe, expect, it } from "vitest";

import { projectFilePath, parsePeaks } from "../../audio/projectFiles";
import { fileNameOf, hasAudioExtension } from "../../stores/importStore";
import { actionForKey, focusKeepsKey } from "./shortcuts";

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
    expect(actionForKey(key(","))).toEqual({ type: "chord", direction: -1 });
    expect(actionForKey(key("."))).toEqual({ type: "chord", direction: 1 });
    expect(actionForKey(key("<"))).toEqual({ type: "section", direction: -1 });
    expect(actionForKey(key(">"))).toEqual({ type: "section", direction: 1 });
  });

  it("leaves modified keys to the system", () => {
    expect(actionForKey(key("l", { ctrlKey: true }))).toBeNull();
    expect(actionForKey(key("x"))).toBeNull();
  });

  it("a focused slider keeps only its own keys; text fields keep all", () => {
    const slider = Object.assign(document.createElement("input"), { type: "range" });
    for (const k of ["ArrowUp", "ArrowDown", "ArrowLeft", "Home", "End", "PageDown"]) expect(focusKeepsKey(slider, k)).toBe(true);
    for (const k of [" ", "l", "m", "Escape", "+", "0"]) expect(focusKeepsKey(slider, k)).toBe(false);
    const text = Object.assign(document.createElement("input"), { type: "text" });
    expect(focusKeepsKey(text, " ")).toBe(true);
    expect(focusKeepsKey(document.createElement("textarea"), "l")).toBe(true);
    expect(focusKeepsKey(document.createElement("button"), " ")).toBe(false);
    expect(focusKeepsKey(null, " ")).toBe(false);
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
