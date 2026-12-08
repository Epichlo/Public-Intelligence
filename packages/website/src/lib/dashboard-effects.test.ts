/**
 * What the host dashboard's poll and control button decide from an answer.
 *
 * These ran inside a React effect and a click handler, which nothing tested (F16
 * renders without running effects). See specs/dashboard-effects-decide-in-tested-code.md.
 */
import { describe, expect, it } from "vitest";

import { readControlResult, readTelemetry } from "./dashboard-effects";

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

describe("readTelemetry", () => {
  it.each([
    ["ready", "running"],
    ["running", "running"],
    ["stopped", "stopped"],
    ["starting", "unreachable"],
  ])("reads status %s as %s, with the frame", async (status, expected) => {
    const result = await readTelemetry(json({ status, cpu_percent: 5 }));
    expect(result.status).toBe(expected);
    expect(result.frame).toMatchObject({ status, cpu_percent: 5 });
  });

  it("is unreachable with no frame on a non-2xx answer", async () => {
    expect(await readTelemetry(json({ detail: "x" }, 503))).toEqual({
      frame: null,
      status: "unreachable",
    });
  });

  it("is unreachable with no frame when the body is not JSON", async () => {
    expect(await readTelemetry(new Response("<html>", { status: 200 }))).toEqual({
      frame: null,
      status: "unreachable",
    });
  });
});

describe("readControlResult", () => {
  it("reads runtime_running", async () => {
    expect(await readControlResult(json({ runtime_running: true }))).toEqual({ status: "running" });
    expect(await readControlResult(json({ runtime_running: false }))).toEqual({
      status: "stopped",
    });
  });

  it("does not call a node stopped when its answer does not say", async () => {
    const result = await readControlResult(json({ ok: true }));
    expect(result).not.toHaveProperty("status");
    expect(result).toHaveProperty("error");
  });

  it("shows the proxy's detail when the call fails", async () => {
    expect(await readControlResult(json({ detail: "Node refused the token" }, 401))).toEqual({
      error: "Node refused the token",
    });
  });

  it("names the status, not a parser error, when a failure's body is not JSON", async () => {
    const result = await readControlResult(new Response("<html>oops</html>", { status: 500 }));
    expect(result).toEqual({ error: "Node control call failed (500)" });
  });
});
