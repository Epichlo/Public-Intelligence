/**
 * `/status` on the Scheduler is an operator read since decision D11: the proxy must
 * send the operator token on the GET, keep it server-side, and not attach it to the
 * inference POST, which is not a dashboard read.
 */
import { afterEach, describe, expect, it, vi } from "vitest";

import { provedRequest, withdrawProof } from "@/testing/proved-request";

function mockFetch(body: unknown = { nodes: [] }) {
  const spy = vi.fn(
    async (_url: string, _init?: RequestInit) =>
      new Response(JSON.stringify(body), {
        status: 200,
        headers: { "content-type": "application/json" },
      })
  );
  vi.stubGlobal("fetch", spy);
  return spy;
}

afterEach(() => {
  withdrawProof();
  vi.unstubAllGlobals();
  vi.resetModules();
  delete process.env.SCHEDULER_URL;
  delete process.env.SCHEDULER_NETWORK_AUTH_TOKEN;
  delete process.env.SCHEDULER_OPERATOR_TOKEN;
  delete process.env.NODE_URL;
});

describe("/api/status", () => {
  it("sends the operator token to /status and never returns it", async () => {
    process.env.SCHEDULER_URL = "http://scheduler.test";
    process.env.SCHEDULER_OPERATOR_TOKEN = "op-s3cret";
    const spy = mockFetch();

    const { GET } = await import("./route");
    const response = await GET(provedRequest("http://localhost:3000/api/status"));

    const [url, init] = spy.mock.calls[0];
    expect(url).toBe("http://scheduler.test/status");
    expect((init?.headers as Record<string, string>)["X-Operator-Token"]).toBe("op-s3cret");
    expect(await response.text()).not.toContain("op-s3cret");
  });

  it("sends no operator header when none is configured", async () => {
    const spy = mockFetch();

    const { GET } = await import("./route");
    await GET(provedRequest("http://localhost:3000/api/status"));

    expect(spy.mock.calls[0][1]?.headers).not.toHaveProperty("X-Operator-Token");
  });

  it("does not attach the operator token to the inference POST", async () => {
    process.env.SCHEDULER_OPERATOR_TOKEN = "op-s3cret";
    const spy = mockFetch({ response: "ok" });

    const { POST } = await import("./route");
    await POST(provedRequest("http://localhost:3000/api/status", { method: "POST", body: "{}" }));

    expect(spy.mock.calls[0][1]?.headers).not.toHaveProperty("X-Operator-Token");
  });
});
