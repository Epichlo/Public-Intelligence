/**
 * The host's contribution figures come from the host's own node (decision D15).
 *
 * The panel used to read the Scheduler's operator-only usage route, which no host
 * can call. This proxy talks to the local node with the node's control token and
 * must never carry a Scheduler secret.
 */
import { afterEach, describe, expect, it, vi } from "vitest";

import { provedRequest, withdrawProof } from "@/testing/proved-request";

function mockFetch(status = 200, body: unknown = { node_id: "node-1" }) {
  const spy = vi.fn(
    async (_url: string, _init?: RequestInit) =>
      new Response(JSON.stringify(body), {
        status,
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
  delete process.env.NODE_URL;
  delete process.env.NODE_AUTH_TOKEN;
  delete process.env.SCHEDULER_OPERATOR_TOKEN;
  delete process.env.SCHEDULER_NETWORK_AUTH_TOKEN;
});

describe("GET /api/node/contribution", () => {
  it("asks the local node, with the node's control token", async () => {
    process.env.NODE_URL = "http://node.test:8080/";
    process.env.NODE_AUTH_TOKEN = "node-s3cret";
    const spy = mockFetch();

    const { GET } = await import("./route");
    const response = await GET(provedRequest("http://localhost:3000/api/node/contribution"));

    expect(spy.mock.calls[0][0]).toBe("http://node.test:8080/api/v1/node/contribution");
    const headers = spy.mock.calls[0][1]?.headers as Record<string, string>;
    expect(headers["X-Network-Auth-Token"]).toBe("node-s3cret");
    expect(response.status).toBe(200);
    expect(await response.text()).not.toContain("node-s3cret");
  });

  it("never sends a Scheduler secret, even when the dashboard holds them", async () => {
    process.env.SCHEDULER_OPERATOR_TOKEN = "op-s3cret";
    process.env.SCHEDULER_NETWORK_AUTH_TOKEN = "fleet-s3cret";
    const spy = mockFetch();

    const { GET } = await import("./route");
    await GET(provedRequest("http://localhost:3000/api/node/contribution"));

    const sent = JSON.stringify(spy.mock.calls[0]);
    expect(sent).not.toContain("op-s3cret");
    expect(sent).not.toContain("fleet-s3cret");
    expect(spy.mock.calls[0][1]?.headers).not.toHaveProperty("X-Operator-Token");
  });

  it("passes the node's status through with its explanation", async () => {
    mockFetch(502, { detail: "The Scheduler could not be reached" });

    const { GET } = await import("./route");
    const response = await GET(provedRequest("http://localhost:3000/api/node/contribution"));

    expect(response.status).toBe(502);
    expect((await response.json()).detail).toContain("could not be reached");
  });

  it("explains a 401 as a dashboard credential problem", async () => {
    mockFetch(401, { detail: "Unauthorized" });

    const { GET } = await import("./route");
    const response = await GET(provedRequest("http://localhost:3000/api/node/contribution"));

    expect(response.status).toBe(401);
    expect((await response.json()).detail).toContain("NODE_AUTH_TOKEN");
  });

  it("answers 502 when the node cannot be reached at all", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => {
        throw new Error("connect ECONNREFUSED");
      })
    );

    const { GET } = await import("./route");
    const response = await GET(provedRequest("http://localhost:3000/api/node/contribution"));

    expect(response.status).toBe(502);
  });
});
