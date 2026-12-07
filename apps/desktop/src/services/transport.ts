import type { ApiErrorBody, EngineStatus } from "@musicallab/shared-types";
import { invoke } from "@tauri-apps/api/core";

export type HttpMethod = "GET" | "POST" | "PUT" | "PATCH" | "DELETE";

/** How the UI reaches the engine. The session token lives only in Rust (ADR-002). */
export interface EngineTransport {
  request(method: HttpMethod, path: string, body?: unknown): Promise<unknown>;
  status(): Promise<EngineStatus>;
  restart(): Promise<EngineStatus>;
}

export class EngineError extends Error {
  readonly status: number;
  readonly code: string;

  constructor(status: number, code: string, message: string) {
    super(message);
    this.name = "EngineError";
    this.status = status;
    this.code = code;
  }
}

interface ProxyResponse {
  status: number;
  body: unknown;
}

function isErrorBody(value: unknown): value is ApiErrorBody {
  if (typeof value !== "object" || value === null || !("error" in value)) return false;
  const error = (value as { error: unknown }).error;
  return typeof error === "object" && error !== null && "code" in error && "message" in error;
}

export function unwrapProxyResponse(response: ProxyResponse): unknown {
  if (response.status >= 200 && response.status < 300) return response.body;
  if (isErrorBody(response.body)) {
    throw new EngineError(response.status, response.body.error.code, response.body.error.message);
  }
  throw new EngineError(response.status, "http_error", `Engine responded with HTTP ${response.status}`);
}

function toEngineError(error: unknown): EngineError {
  if (error instanceof EngineError) return error;
  const message = typeof error === "string" ? error : error instanceof Error ? error.message : "Unknown error";
  return new EngineError(0, "transport_error", message);
}

export function isTauriRuntime(): boolean {
  return typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;
}

export const tauriTransport: EngineTransport = {
  async request(method, path, body) {
    try {
      const response = await invoke<ProxyResponse>("engine_request", { method, path, body: body ?? null });
      return unwrapProxyResponse(response);
    } catch (error) {
      throw toEngineError(error);
    }
  },
  status: () => invoke<EngineStatus>("engine_status"),
  restart: () => invoke<EngineStatus>("engine_restart"),
};

/** Used when the UI runs in a plain browser (vite dev without Tauri): says so instead of faking data. */
export const unavailableTransport: EngineTransport = {
  request: () =>
    Promise.reject(new EngineError(0, "no_desktop_runtime", "O motor só está disponível dentro do app desktop.")),
  status: () =>
    Promise.resolve({
      state: "stopped",
      version: null,
      pid: null,
      data_dir: null,
      error: "Executando fora do app desktop (Tauri). Use `npm run dev` na raiz do projeto.",
    }),
  restart: () => Promise.reject(new EngineError(0, "no_desktop_runtime", "Indisponível fora do app desktop.")),
};

let current: EngineTransport = isTauriRuntime() ? tauriTransport : unavailableTransport;

export function getTransport(): EngineTransport {
  return current;
}

/** Test seam. */
export function setTransport(transport: EngineTransport): void {
  current = transport;
}
