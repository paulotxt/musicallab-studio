import { describe, expect, it } from "vitest";

import { EngineError, isTauriRuntime, unavailableTransport, unwrapProxyResponse } from "./transport";

describe("unwrapProxyResponse", () => {
  it("returns the body on 2xx", () => {
    expect(unwrapProxyResponse({ status: 200, body: { ok: true } })).toEqual({ ok: true });
    expect(unwrapProxyResponse({ status: 204, body: null })).toBeNull();
  });

  it("maps the engine error envelope", () => {
    const run = () => unwrapProxyResponse({ status: 404, body: { error: { code: "not_found", message: "Project not found" } } });
    expect(run).toThrow(EngineError);
    try {
      run();
    } catch (error) {
      expect((error as EngineError).status).toBe(404);
      expect((error as EngineError).code).toBe("not_found");
      expect((error as EngineError).message).toBe("Project not found");
    }
  });

  it("handles non-envelope errors", () => {
    expect(() => unwrapProxyResponse({ status: 502, body: "bad gateway" })).toThrow(/HTTP 502/);
  });
});

describe("outside Tauri", () => {
  it("is detected and reports itself as stopped instead of faking data", async () => {
    expect(isTauriRuntime()).toBe(false);
    const status = await unavailableTransport.status();
    expect(status.state).toBe("stopped");
    await expect(unavailableTransport.request("GET", "/api/v1/health")).rejects.toMatchObject({ code: "no_desktop_runtime" });
  });
});
