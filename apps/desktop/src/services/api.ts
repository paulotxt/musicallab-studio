import type {
  AiModel,
  AnalyzeBeatsResult,
  AnalyzeChordsResult,
  AudioFormat,
  Beats,
  BeatsEdit,
  ChordAnalysis,
  ExportRequest,
  ExportResult,
  HardwareReport,
  Health,
  ImportResult,
  Job,
  Marker,
  PcmFile,
  Project,
  SeparateResult,
  Separation,
  Storage,
  Track,
  TrackMixPatch,
} from "@musicallab/shared-types";

import { getTransport } from "./transport";

const BASE = "/api/v1";

async function call<T>(method: "GET" | "POST" | "PUT" | "PATCH" | "DELETE", path: string, body?: unknown): Promise<T> {
  return (await getTransport().request(method, `${BASE}${path}`, body)) as T;
}

export const api = {
  health: () => call<Health>("GET", "/health"),
  hardware: () => call<HardwareReport>("GET", "/system/hardware"),
  storage: () => call<Storage>("GET", "/system/storage"),

  listProjects: (query?: string) => {
    const q = query?.trim();
    return call<Project[]>("GET", q ? `/projects?q=${encodeURIComponent(q)}` : "/projects");
  },
  createProject: (name: string) => call<Project>("POST", "/projects", { name }),
  openProject: (id: string) => call<Project>("GET", `/projects/${encodeURIComponent(id)}`),
  renameProject: (id: string, name: string) => call<Project>("PATCH", `/projects/${encodeURIComponent(id)}`, { name }),
  deleteProject: (id: string) => call<null>("DELETE", `/projects/${encodeURIComponent(id)}`),

  audioFormats: () => call<AudioFormat[]>("GET", "/system/audio-formats"),
  /** Creates a project named after the file and starts the import job. */
  importNew: (sourcePath: string) => call<ImportResult>("POST", "/imports", { source_path: sourcePath }),
  importInto: (projectId: string, sourcePath: string) =>
    call<Job>("POST", `/projects/${encodeURIComponent(projectId)}/import`, { source_path: sourcePath }),
  listTracks: (projectId: string) => call<Track[]>("GET", `/projects/${encodeURIComponent(projectId)}/tracks`),
  /** Decodes the layers to the playback PCM cache if needed (ADR-019). */
  preparePlayback: (projectId: string, sampleRate: number, trackIds: string[]) =>
    call<PcmFile[]>("POST", `/projects/${encodeURIComponent(projectId)}/playback`, {
      sample_rate: sampleRate,
      track_ids: trackIds,
    }),

  listMarkers: (projectId: string) => call<Marker[]>("GET", `/projects/${encodeURIComponent(projectId)}/markers`),
  createMarker: (projectId: string, timeS: number, label?: string) =>
    call<Marker>("POST", `/projects/${encodeURIComponent(projectId)}/markers`, { time_s: timeS, label: label ?? "" }),
  updateMarker: (id: string, patch: { time_s?: number; label?: string }) =>
    call<Marker>("PATCH", `/markers/${encodeURIComponent(id)}`, patch),
  deleteMarker: (id: string) => call<null>("DELETE", `/markers/${encodeURIComponent(id)}`),

  listModels: () => call<AiModel[]>("GET", "/models"),
  downloadModel: (id: string) => call<Job>("POST", `/models/${encodeURIComponent(id)}/download`),
  removeModel: (id: string) => call<null>("DELETE", `/models/${encodeURIComponent(id)}`),

  listSeparations: (projectId: string) =>
    call<Separation[]>("GET", `/projects/${encodeURIComponent(projectId)}/separations`),
  startSeparation: (projectId: string, modelId: string) =>
    call<SeparateResult>("POST", `/projects/${encodeURIComponent(projectId)}/separations`, { model_id: modelId }),
  deleteSeparation: (id: string) => call<null>("DELETE", `/separations/${encodeURIComponent(id)}`),

  updateTrackMix: (trackId: string, patch: TrackMixPatch) =>
    call<Track>("PATCH", `/tracks/${encodeURIComponent(trackId)}/mix`, patch),
  resetMix: (separationId: string) =>
    call<Separation>("POST", `/separations/${encodeURIComponent(separationId)}/mix/reset`),

  getBeats: (projectId: string) => call<Beats | null>("GET", `/projects/${encodeURIComponent(projectId)}/beats`),
  analyzeBeats: (projectId: string, modelId: string) =>
    call<AnalyzeBeatsResult>("POST", `/projects/${encodeURIComponent(projectId)}/beats`, { model_id: modelId }),
  editBeats: (analysisId: string, edit: BeatsEdit) =>
    call<Beats>("PUT", `/analyses/${encodeURIComponent(analysisId)}/beats`, edit),
  resetBeats: (analysisId: string) => call<Beats>("POST", `/analyses/${encodeURIComponent(analysisId)}/beats/reset`),
  getChords: (projectId: string) => call<ChordAnalysis | null>("GET", `/projects/${encodeURIComponent(projectId)}/chords`),
  analyzeChords: (projectId: string, modelId: string) =>
    call<AnalyzeChordsResult>("POST", `/projects/${encodeURIComponent(projectId)}/chords`, { model_id: modelId }),

  /** Renders the mix or the stems as heard now (ADR-022); the result: getExport. */
  startExport: (projectId: string, body: ExportRequest) =>
    call<Job>("POST", `/projects/${encodeURIComponent(projectId)}/exports`, body),
  getExport: (projectId: string, jobId: string) =>
    call<ExportResult>("GET", `/projects/${encodeURIComponent(projectId)}/exports/${encodeURIComponent(jobId)}`),

  listJobs: () => call<Job[]>("GET", "/jobs"),
  getJob: (id: string) => call<Job>("GET", `/jobs/${encodeURIComponent(id)}`),
  cancelJob: (id: string) => call<Job>("POST", `/jobs/${encodeURIComponent(id)}/cancel`),
};
