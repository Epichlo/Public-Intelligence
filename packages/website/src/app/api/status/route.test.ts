/**
 * `/status` on the Scheduler is an operator read since decision D11: the proxy must
 * send the operator token on the GET, keep it server-side, and not attach it to the
 * inference POST, which is not a dashboard read.
 *
 * Decision D20: the inference probe goes through `/v1/chat/completions` with a
 * requester credential, never the Scheduler's removed `/infer` with the fleet token.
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
  delete process.env.SCHEDULER_PLAYGROUND_JWT;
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
    process.env.SCHEDULER_PLAYGROUND_JWT = "jwt-abc";
    const spy = mockFetch({ response: "ok" });

    const { POST } = await import("./route");
    await POST(provedRequest("http://localhost:3000/api/status", { method: "POST", body: "{}" }));

    expect(spy.mock.calls[0][1]?.headers).not.toHaveProperty("X-Operator-Token");
  });

  it("sends the probe to /v1/chat/completions as a requester, never the fleet token", async () => {
    process.env.SCHEDULER_URL = "http://scheduler.test";
    process.env.SCHEDULER_NETWORK_AUTH_TOKEN = "fleet-s3cret";
    process.env.SCHEDULER_PLAYGROUND_JWT = "jwt-abc";
    const spy = mockFetch({
      model: "llama3",
      choices: [{ message: { role: "assistant", content: "pong" } }],
    });

    const { POST } = await import("./route");
    const response = await POST(
      provedRequest("http://localhost:3000/api/status", {
        method: "POST",
        body: JSON.stringify({ model: "llama3", prompt: "ping", stream: false }),
      })
    );

    const [url, init] = spy.mock.calls[0];
    expect(url).toBe("http://scheduler.test/v1/chat/completions");
    const headers = init?.headers as Record<string, string>;
    expect(headers["Authorization"]).toBe("Bearer jwt-abc");
    expect(headers).not.toHaveProperty("X-Network-Auth-Token");
    expect(JSON.parse(String(init?.body))).toEqual({
      model: "llama3",
      messages: [{ role: "user", content: "ping" }],
      stream: false,
      max_tokens: 1024,
    });
    expect(await response.json()).toEqual({ result: { model: "llama3", response: "pong" } });
  });

  it("never calls the removed /infer (D20)", async () => {
    process.env.SCHEDULER_PLAYGROUND_JWT = "jwt-abc";
    const spy = mockFetch({ model: "m", choices: [{ message: { content: "x" } }] });

    const { POST } = await import("./route");
    await POST(
      provedRequest("http://localhost:3000/api/status", {
        method: "POST",
        body: JSON.stringify({ model: "m", prompt: "p" }),
      })
    );

    expect(spy.mock.calls.map(([url]) => url).some((url) => String(url).endsWith("/infer"))).toBe(false);
  });

  it("mints the playground credential with the operator token when no JWT is set (D17)", async () => {
    process.env.SCHEDULER_URL = "http://scheduler.test";
    process.env.SCHEDULER_NETWORK_AUTH_TOKEN = "fleet-s3cret";
    process.env.SCHEDULER_OPERATOR_TOKEN = "op-s3cret";
    const spy = vi.fn(async (url: string, _init?: RequestInit) => {
      const body = url.endsWith("/v1/credentials")
        ? { token: "minted-jwt", expires_at: new Date(Date.now() + 3_600_000).toISOString() }
        : { model: "m", choices: [{ message: { content: "pong" } }] };
      return new Response(JSON.stringify(body), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    });
    vi.stubGlobal("fetch", spy);

    const { POST } = await import("./route");
    const response = await POST(
      provedRequest("http://localhost:3000/api/status", {
        method: "POST",
        body: JSON.stringify({ model: "m", prompt: "p" }),
      })
    );

    expect(spy.mock.calls.map(([url]) => url)).toEqual([
      "http://scheduler.test/v1/credentials",
      "http://scheduler.test/v1/chat/completions",
    ]);
    const probe = spy.mock.calls[1][1]?.headers as Record<string, string>;
    expect(probe["Authorization"]).toBe("Bearer minted-jwt");
    expect(probe).not.toHaveProperty("X-Network-Auth-Token");
    expect(probe).not.toHaveProperty("X-Operator-Token");
    const text = await response.text();
    expect(text).not.toContain("minted-jwt");
    expect(text).not.toContain("op-s3cret");
  });

  it("prefers the caller's own Authorization header, uncapped", async () => {
    process.env.SCHEDULER_PLAYGROUND_JWT = "jwt-abc";
    const spy = mockFetch({ model: "m", choices: [{ message: { content: "x" } }] });

    const { POST } = await import("./route");
    await POST(
      provedRequest("http://localhost:3000/api/status", {
        method: "POST",
        headers: { authorization: "Bearer caller" },
        body: JSON.stringify({ model: "m", prompt: "p" }),
      })
    );

    expect((spy.mock.calls[0][1]?.headers as Record<string, string>)["Authorization"]).toBe(
      "Bearer caller"
    );
    expect(JSON.parse(String(spy.mock.calls[0][1]?.body))).not.toHaveProperty("max_tokens");
  });

  it("refuses the probe with no requester credential and forwards nothing", async () => {
    process.env.SCHEDULER_NETWORK_AUTH_TOKEN = "fleet-s3cret";
    const spy = mockFetch();

    const { POST } = await import("./route");
    const response = await POST(
      provedRequest("http://localhost:3000/api/status", {
        method: "POST",
        body: JSON.stringify({ model: "m", prompt: "p" }),
      })
    );

    expect(response.status).toBe(401);
    expect(spy).not.toHaveBeenCalled();
  });

  it("refuses an unproved request even when it brings its own token (D18)", async () => {
    process.env.SCHEDULER_PLAYGROUND_JWT = "jwt-abc";
    const spy = mockFetch();

    const { POST } = await import("./route");
    const response = await POST(
      new Request("http://localhost:3000/api/status", {
        method: "POST",
        headers: { authorization: "Bearer caller", host: "localhost:3000" },
        body: JSON.stringify({ model: "m", prompt: "p" }),
      })
    );

    expect(response.status).toBe(403);
    expect(spy).not.toHaveBeenCalled();
  });
});
