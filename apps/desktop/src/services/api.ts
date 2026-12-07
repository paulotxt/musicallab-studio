import type {
  AudioFormat,
  HardwareReport,
  Health,
  ImportResult,
  Job,
  Marker,
  Project,
  Storage,
  Track,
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

  listMarkers: (projectId: string) => call<Marker[]>("GET", `/projects/${encodeURIComponent(projectId)}/markers`),
  createMarker: (projectId: string, timeS: number, label?: string) =>
    call<Marker>("POST", `/projects/${encodeURIComponent(projectId)}/markers`, { time_s: timeS, label: label ?? "" }),
  updateMarker: (id: string, patch: { time_s?: number; label?: string }) =>
    call<Marker>("PATCH", `/markers/${encodeURIComponent(id)}`, patch),
  deleteMarker: (id: string) => call<null>("DELETE", `/markers/${encodeURIComponent(id)}`),

  listJobs: () => call<Job[]>("GET", "/jobs"),
  getJob: (id: string) => call<Job>("GET", `/jobs/${encodeURIComponent(id)}`),
  cancelJob: (id: string) => call<Job>("POST", `/jobs/${encodeURIComponent(id)}/cancel`),
};
