import { AudioEngine } from "./AudioEngine";
import { Metronome } from "./metronome";

/** The app has one playback engine (one AudioContext); screens share it. */
export const audioEngine = new AudioEngine();

/** Metronome and count-in on the engine's audio clock (Phase 05). */
export const metronome = new Metronome(audioEngine);
