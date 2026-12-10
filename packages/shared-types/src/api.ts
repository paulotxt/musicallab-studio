// Contracts of the local engine API (docs/API_CONTRACTS.md).
// Keep in sync with engines/ai-engine/musicallab_engine/api/schemas.py and hardware/detect.py.

export type IsoDateTime = string;

export interface ApiErrorBody {
  error: { code: string; message: string };
}

export interface Health {
  status: "ok";
  version: string;
  api: string;
  uptime_s: number;
  database: "ok" | "error";
}

export interface Storage {
  data_dir: string;
  disk_total_bytes: number;
  disk_free_bytes: number;
  app_data_bytes: number;
  /** WebView2 browser profile inside the data dir; not user data. */
  webview_cache_bytes: number;
  /** Downloaded AI model weights (<data_dir>/models). */
  models_bytes: number;
}

export interface Project {
  id: string;
  name: string;
  created_at: IsoDateTime;
  updated_at: IsoDateTime;
  last_opened_at: IsoDateTime | null;
  /** From the imported original (null until a song is imported). */
  original_filename: string | null;
  duration_s: number | null;
  format: string | null;
}

export interface Track {
  id: string;
  project_id: string;
  kind: "original" | "stem" | "mix";
  stem_name: string | null;
  /** Relative to EngineStatus.data_dir, POSIX separators. */
  relative_path: string;
  original_filename: string | null;
  /** FLAC copy for codecs the WebView cannot decode (e.g. ALAC); null otherwise. */
  playback_relative_path: string | null;
  peaks_relative_path: string | null;
  format: string | null;
  codec: string | null;
  sample_rate: number | null;
  channels: number | null;
  duration_s: number | null;
  size_bytes: number | null;
  sha256: string | null;
  /** Mixer channel (Phase 04): fader in dB relative to the original; MIX_MIN_DB = silence. */
  gain_db: number;
  /** −1 (left) … 1 (right). */
  pan: number;
  muted: boolean;
  soloed: boolean;
  created_at: IsoDateTime;
}

/** Peaks file written by the import job: [min0, max0, min1, max1, ...] in [-1, 1]. */
export interface PeaksFile {
  version: 1;
  peaks_per_second: number;
  length: number;
  data: number[];
}

export interface Marker {
  id: string;
  project_id: string;
  time_s: number;
  label: string;
  created_at: IsoDateTime;
}

export interface AudioFormat {
  extension: string;
  label: string;
}

export interface ImportResult {
  project: Project;
  job: Job;
}

/** An AI model from the engine's pinned manifest (ADR-013). */
export interface AiModel {
  id: string;
  family: string;
  name: string;
  description: string;
  version: string;
  license: string;
  recommended: boolean;
  /**
   * Which screen uses it: stem separation, beat/tempo detection (Phase 05), chords (Phase 06) or
   * "runtime": the GPU pack (Phase 07), the CUDA build of PyTorch used by every analysis.
   */
  kind: "separation" | "beats" | "chords" | "runtime";
  sources: string[];
  size_bytes: number;
  installed: boolean;
  installed_at: IsoDateTime | null;
  /** Active download job, if any. */
  download_job: Job | null;
  /** False when this machine cannot use it (GPU pack without a suitable NVIDIA driver). */
  available: boolean;
  unavailable_reason: string | null;
  /** GPU pack only: the running engine uses it (false = installed, restart the engine). */
  active: boolean | null;
}

export interface Separation {
  id: string;
  project_id: string;
  source_track_id: string;
  model_id: string;
  model_version: string;
  /** "cuda" | "cpu" | "cache" (stems copied from an identical earlier separation). */
  device: string;
  processing_s: number;
  /** Linear gain applied to the stem files to avoid clipping; playback multiplies by 1/output_gain. */
  output_gain: number;
  params: Record<string, unknown>;
  created_at: IsoDateTime;
  /** In the model's stem order. */
  stems: Track[];
}

/** Either a job was started, or an identical separation already existed (no job). */
export interface SeparateResult {
  job: Job | null;
  separation: Separation | null;
}

/** Beat grid of a project's song (Phase 05, ADR-018). Times in seconds of the original. */
export interface Beats {
  id: string;
  project_id: string;
  track_id: string | null;
  model_id: string;
  /** "cuda" | "cpu" | "cache" (copied from an identical analysis in another project). */
  device: string;
  processing_s: number;
  bpm: number | null;
  beats_per_bar: number;
  beats: number[];
  /** Each one is also in `beats`. */
  downbeats: number[];
  /** What the model detected (kept for "restore"). */
  detected_bpm: number | null;
  detected_beat_count: number;
  edited: boolean;
  created_at: IsoDateTime;
}

/** Either a job was started, or the song was already analysed (no job). */
export interface AnalyzeBeatsResult {
  job: Job | null;
  beats: Beats | null;
}

/** The whole corrected grid; the engine validates it and recomputes the tempo. */
export interface BeatsEdit {
  beats: number[];
  downbeats: number[];
  beats_per_bar?: number;
}

/** One chord of the song (Phase 06, ADR-020). Harte label: "C:maj", "A:min7", "G:maj/3", "N" (no chord). */
export interface ChordSegment {
  start: number;
  end: number;
  label: string;
  /** Mean posterior of the label over its frames (0–1). */
  confidence: number;
}

export interface MusicalKey {
  /** "C:maj" | "A:min" … */
  key: string;
  tonic: string;
  /** Pitch class of the tonic, C = 0. */
  pc: number;
  mode: "major" | "minor";
  score: number;
  /** How clearly it beats the runner-up (0–1). */
  confidence: number;
  candidates: { key: string; score: number }[];
}

export interface KeyRegion {
  start: number;
  end: number;
  key: string;
  tonic: string;
  pc: number;
  mode: "major" | "minor";
  confidence: number;
}

/** A part of the song; equal letters sound alike (no "verse"/"chorus" names). */
export interface Section {
  start: number;
  end: number;
  label: string;
}

/** Chords, key and structure of a project's song (Phase 06). Times in seconds of the original. */
export interface ChordAnalysis {
  id: string;
  project_id: string;
  track_id: string | null;
  model_id: string;
  /** "cuda" | "cpu" | "cache" (copied from an identical analysis in another project). */
  device: string;
  processing_s: number;
  chords: ChordSegment[];
  /** The key the song spends most time in; null without chords. */
  key: MusicalKey | null;
  /** Key regions (more than one when the song modulates). */
  keys: KeyRegion[];
  sections: Section[];
  created_at: IsoDateTime;
}

/** Either a job was started, or the song was already analysed (no job). */
export interface AnalyzeChordsResult {
  job: Job | null;
  chords: ChordAnalysis | null;
}

export type JobStatus = "pending" | "preparing" | "processing" | "completed" | "failed" | "cancelled";

export interface Job {
  id: string;
  project_id: string | null;
  job_type: string;
  status: JobStatus;
  /** 0–1, null when no real measurement exists. */
  progress: number | null;
  progress_label: string | null;
  result_path: string | null;
  error_message: string | null;
  created_at: IsoDateTime;
  started_at: IsoDateTime | null;
  finished_at: IsoDateTime | null;
}

export type Device = "cuda" | "mps" | "cpu";

export interface GpuInfo {
  vendor: string;
  name: string;
  vram_total_mb: number | null;
  vram_free_mb: number | null;
  driver_version: string | null;
  compute_capability: string | null;
}

export interface TorchInfo {
  installed: boolean;
  version: string | null;
  cuda_build: string | null;
  cuda_available: boolean;
  cuda_functional: boolean;
  mps_available: boolean;
  error: string | null;
}

export interface HardwareReport {
  os: { system: string; release: string; version: string; machine: string };
  cpu: { model: string; physical_cores: number | null; logical_cores: number | null };
  memory: { total_bytes: number; available_bytes: number };
  gpus: GpuInfo[];
  torch: TorchInfo;
  selected_device: Device;
  disk: { path: string; total_bytes: number; free_bytes: number };
}

/** Returned by the Tauri command `engine_status`. */
export interface EngineStatus {
  state: "starting" | "ready" | "failed" | "stopped";
  version: string | null;
  pid: number | null;
  data_dir: string | null;
  error: string | null;
}

/** PATCH /tracks/{id}/mix (Phase 04); omitted fields keep their value. */
export interface TrackMixPatch {
  gain_db?: number;
  pan?: number;
  muted?: boolean;
  soloed?: boolean;
}

/**
 * POST /projects/{id}/playback: a layer decoded to raw float32 little-endian PCM, channels
 * interleaved, at the AudioContext's rate (ADR-019). The app reads it in blocks (HTTP Range).
 */
export interface PcmFile {
  track_id: string;
  /** POSIX, relative to the engine data dir (projects/<id>/cache/pcm/...). */
  relative_path: string;
  frames: number;
  sample_rate: number;
  channels: number;
}

// -- export (ADR-022) ------------------------------------------------------------------------

export type ExportKind = "mix" | "stems";
export type ExportFormat = "wav" | "flac" | "mp3" | "m4a";

/** One AudioEngine layer as it plays now (gain and pan exactly as the app sets them). */
export interface ExportLayer {
  track_id: string;
  /** Layer name: "original" or the stem name. */
  name: string;
  /** Display name used in the file name of a stem ("Voz"). */
  label: string;
  gain: number;
  pan: number;
}

/** POST /projects/{id}/exports: a snapshot of what the user hears. */
export interface ExportRequest {
  kind: ExportKind;
  format: ExportFormat;
  /** WAV and FLAC only. */
  bit_depth: 16 | 24;
  /** The AudioContext rate (the playback PCM cache). */
  sample_rate: number;
  rate: number;
  semitones: number;
  start_s: number;
  end_s: number | null;
  /** Playback order: the original first. */
  layers: ExportLayer[];
  /** kind "stems": the stems to write. */
  stem_ids: string[];
}

export interface ExportFile {
  name: string;
  label: string;
  /** POSIX, relative to the engine data dir (projects/<id>/exports/<job>/...). */
  relative_path: string;
  size_bytes: number;
  peak_dbfs: number | null;
  /** Samples beyond full scale (they clip in the file). */
  clipped_samples: number;
  track_id: string | null;
}

/** GET /projects/{id}/exports/{job_id}. */
export interface ExportResult {
  job_id: string;
  project_id: string;
  kind: ExportKind;
  format: ExportFormat;
  format_label: string;
  bit_depth: number | null;
  /** Of the files (the song's rate; MP3 at most 48 kHz). */
  sample_rate: number;
  render_rate: number;
  rate: number;
  semitones: number;
  start_s: number;
  end_s: number;
  duration_s: number;
  /** Level of the stem files relative to the original (anti-clipping scale of the separation). */
  stems_level_db: number;
  processing_s: number;
  files: ExportFile[];
}
