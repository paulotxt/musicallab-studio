import { AudioEngine } from "./AudioEngine";

/** The app has one playback engine (one AudioContext); screens share it. */
export const audioEngine = new AudioEngine();
