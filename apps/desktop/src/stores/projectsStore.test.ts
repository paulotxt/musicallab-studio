import type { Project } from "@musicallab/shared-types";
import { beforeEach, describe, expect, it } from "vitest";

import { EngineError, type EngineTransport, type HttpMethod, setTransport } from "../services/transport";
import { useProjectsStore } from "./projectsStore";

/** In-memory fake of the engine's /projects routes, to test the store's behaviour (not the engine). */
function fakeEngine(): { transport: EngineTransport; calls: string[] } {
  const projects: Project[] = [];
  const calls: string[] = [];
  let seq = 0;
  const transport: EngineTransport = {
    status: () => Promise.resolve({ state: "ready", version: "test", pid: 1, data_dir: null, error: null }),
    restart: () => Promise.reject(new Error("unused")),
    async request(method: HttpMethod, path: string, body?: unknown) {
      calls.push(`${method} ${path}`);
      const [route, search] = path.split("?");
      const now = new Date(Date.UTC(2026, 11, 4, 12, 0, seq)).toISOString();
      if (method === "GET" && route === "/api/v1/projects") {
        const q = new URLSearchParams(search ?? "").get("q")?.toLowerCase();
        return projects.filter((p) => !q || p.name.toLowerCase().includes(q));
      }
      if (method === "POST" && route === "/api/v1/projects") {
        const name = (body as { name: string }).name.trim();
        if (!name) throw new EngineError(422, "validation_error", "name must not be blank");
        const project = { id: `p${++seq}`, name, created_at: now, updated_at: now, last_opened_at: null,
          original_filename: null, duration_s: null, format: null };
        projects.unshift(project);
        return project;
      }
      const id = route?.split("/").pop();
      const index = projects.findIndex((p) => p.id === id);
      if (index < 0) throw new EngineError(404, "not_found", "Project not found");
      if (method === "PATCH") {
        projects[index] = { ...projects[index]!, name: (body as { name: string }).name };
        return projects[index];
      }
      if (method === "DELETE") {
        projects.splice(index, 1);
        return null;
      }
      throw new Error(`unexpected ${method} ${path}`);
    },
  };
  return { transport, calls };
}

describe("projectsStore", () => {
  let calls: string[];

  beforeEach(() => {
    const engine = fakeEngine();
    calls = engine.calls;
    setTransport(engine.transport);
    useProjectsStore.setState({ items: [], query: "", loading: false, error: null });
  });

  it("creates, renames and deletes, reloading after each change", async () => {
    const store = useProjectsStore.getState();
    expect(await store.create("Estudo")).toBe(true);
    expect(useProjectsStore.getState().items.map((p) => p.name)).toEqual(["Estudo"]);

    const id = useProjectsStore.getState().items[0]!.id;
    expect(await store.rename(id, "Groove")).toBe(true);
    expect(useProjectsStore.getState().items[0]!.name).toBe("Groove");

    expect(await store.remove(id)).toBe(true);
    expect(useProjectsStore.getState().items).toEqual([]);
    expect(calls.filter((c) => c.startsWith("GET"))).toHaveLength(3);
  });

  it("passes the search query to the engine", async () => {
    await useProjectsStore.getState().create("Rock");
    await useProjectsStore.getState().create("Jazz");
    useProjectsStore.getState().setQuery("ja");
    await useProjectsStore.getState().load();
    expect(useProjectsStore.getState().items.map((p) => p.name)).toEqual(["Jazz"]);
    expect(calls.at(-1)).toBe("GET /api/v1/projects?q=ja");
  });

  it("surfaces engine errors instead of hiding them", async () => {
    expect(await useProjectsStore.getState().remove("missing")).toBe(false);
    expect(useProjectsStore.getState().error).toBe("Project not found");
  });
});
