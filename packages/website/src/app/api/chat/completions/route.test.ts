/**
 * The chat proxy must forward the caller's credential and never invent one.
 *
 * ROADMAP 4.1. This route is the one a user actually exercises -- the playground
 * posts to it -- and it was covered by nothing.
 *
 * It also had a real defect, found by writing these. The fallback branch sent
 * `SCHEDULER_NETWORK_AUTH_TOKEN` as `Authorization: Bearer <it>`. That variable is
 * the **fleet shared secret**: the value of the `X-Network-Auth-Token` header used by
 * node registration, the read surface and credential issuance. The gateway expects an
 * **RS256 JWT** there and would reject it, so the branch could never have worked --
 * and while failing it put the fleet secret into an Authorization header on every
 * unauthenticated playground request. Two different credentials with two different
 * trust levels had been given one name.
 *
 * The fix is a separate `SCHEDULER_PLAYGROUND_JWT`, which is what the variable was
 * always describing.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { PROOF_HEADER, PROOF_SLOT, installSocketProof } from "@/lib/dashboard-exposure.mjs";

// What server.mjs does at start, and stamps on a request from a loopback peer of a
// loopback bind (D18). Tests about an unstamped request override the header; tests
// about a bare `next start` withdraw the secret.
let proof = "";

const UPSTREAM_BODY = { id: "chatcmpl-1", choices: [] };

function mockFetch(status = 200, body: unknown = UPSTREAM_BODY, contentType = "application/json") {
  const spy = vi.fn(
    async () =>
      new Response(JSON.stringify(body), {
        status,
        headers: { "content-type": contentType },
      })
  );
  vi.stubGlobal("fetch", spy);
  return spy;
}
function post(body: unknown = { model: "llama3", messages: [] }, headers: HeadersInit = {}) {
  return new Request("http://localhost/api/chat/completions", {
    method: "POST",
    // A real Next request always carries Host; the fallback depends on it (D17).
    headers: {
      "content-type": "application/json",
      host: "localhost:3000",
      [PROOF_HEADER]: proof,
      ...headers,
    },
    body: JSON.stringify(body),
  });
}

beforeEach(() => {
  proof = installSocketProof();
});

afterEach(() => {
  delete (globalThis as Record<symbol, unknown>)[PROOF_SLOT];
  delete process.env.PI_DASHBOARD_BIND;
  vi.unstubAllGlobals();
  vi.resetModules();
  vi.useRealTimers();
  delete process.env.SCHEDULER_URL;
  delete process.env.SCHEDULER_NETWORK_AUTH_TOKEN;
  delete process.env.SCHEDULER_PLAYGROUND_JWT;
  delete process.env.SCHEDULER_OPERATOR_TOKEN;
  delete process.env.DASHBOARD_ALLOW_REMOTE;
});

describe("POST /api/chat/completions", () => {
  it("forwards the caller's Authorization header unchanged", async () => {
    process.env.SCHEDULER_URL = "http://scheduler.test";
    const spy = mockFetch();

    const { POST } = await import("./route");
    await POST(post({ model: "llama3", messages: [] }, { authorization: "Bearer caller-jwt" }));

    const [url, init] = spy.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://scheduler.test/v1/chat/completions");
    expect((init.headers as Record<string, string>)["Authorization"]).toBe("Bearer caller-jwt");
  });

  it("rejects an unauthenticated request instead of synthesising a credential", async () => {
    const spy = mockFetch();

    const { POST } = await import("./route");
    const response = await POST(post());

    expect(response.status).toBe(401);
    // The important half: nothing was sent upstream under a fallback identity.
    expect(spy).not.toHaveBeenCalled();
  });

  it("never sends the fleet shared secret as a Bearer token", async () => {
    // The defect this file was written to find. SCHEDULER_NETWORK_AUTH_TOKEN is the
    // X-Network-Auth-Token value -- a shared secret, not a JWT. The gateway would
    // reject it, and sending it here puts a fleet-wide credential in an
    // Authorization header for no benefit.
    process.env.SCHEDULER_NETWORK_AUTH_TOKEN = "fleet-shared-secret";
    const spy = mockFetch();

    const { POST } = await import("./route");
    const response = await POST(post());

    expect(response.status).toBe(401);
    expect(spy).not.toHaveBeenCalled();
    expect(JSON.stringify(spy.mock.calls)).not.toContain("fleet-shared-secret");
  });

  it("uses SCHEDULER_PLAYGROUND_JWT as the server-side fallback when configured", async () => {
    process.env.SCHEDULER_PLAYGROUND_JWT = "a-real-rs256-jwt";
    const spy = mockFetch();

    const { POST } = await import("./route");
    await POST(post());

    const [, init] = spy.mock.calls[0] as unknown as [string, RequestInit];
    expect((init.headers as Record<string, string>)["Authorization"]).toBe(
      "Bearer a-real-rs256-jwt"
    );
  });

  it("prefers the caller's credential over the server-side fallback", async () => {
    // Otherwise a deployment with a fallback configured would silently run every
    // request as the operator, and per-tenant metering and rate limiting would all
    // attribute to one identity.
    process.env.SCHEDULER_PLAYGROUND_JWT = "operator-jwt";
    const spy = mockFetch();

    const { POST } = await import("./route");
    await POST(post({ model: "llama3", messages: [] }, { authorization: "Bearer caller-jwt" }));

    const [, init] = spy.mock.calls[0] as unknown as [string, RequestInit];
    expect((init.headers as Record<string, string>)["Authorization"]).toBe("Bearer caller-jwt");
  });

  describe("the server-side fallback (D17)", () => {
    function sentBody(spy: ReturnType<typeof vi.fn>, call = 0) {
      const [, init] = spy.mock.calls[call] as unknown as [string, RequestInit];
      return JSON.parse(String(init.body));
    }

    it("is never spent on a non-loopback Host, even with DASHBOARD_ALLOW_REMOTE=1", async () => {
      process.env.SCHEDULER_PLAYGROUND_JWT = "a-real-rs256-jwt";
      process.env.DASHBOARD_ALLOW_REMOTE = "1";
      const spy = mockFetch();

      const { POST } = await import("./route");
      const response = await POST(post(undefined, { host: "dashboard.example:3000" }));

      expect(response.status).toBe(401);
      expect(spy).not.toHaveBeenCalled();
      expect(await response.text()).not.toContain("a-real-rs256-jwt");
    });

    // D18. The verifier's attack: a LAN peer of a dashboard bound to 0.0.0.0 sends
    // `Host: localhost:<port>` and no Origin. Every header checks out; server.mjs
    // did not stamp the request, because its socket was not loopback.
    it("is never spent on a request server.mjs did not stamp, whatever the headers say", async () => {
      process.env.SCHEDULER_PLAYGROUND_JWT = "a-real-rs256-jwt";
      const spy = mockFetch();

      const { POST } = await import("./route");
      const response = await POST(post(undefined, { host: "localhost:3000", [PROOF_HEADER]: "" }));

      expect(response.status).toBe(401);
      expect(spy).not.toHaveBeenCalled();
      expect(await response.text()).not.toContain("a-real-rs256-jwt");
    });

    it("is never spent under DASHBOARD_ALLOW_REMOTE=1, even for a loopback visitor", async () => {
      process.env.SCHEDULER_PLAYGROUND_JWT = "a-real-rs256-jwt";
      process.env.DASHBOARD_ALLOW_REMOTE = "1";
      const spy = mockFetch();

      const { POST } = await import("./route");
      const response = await POST(
        post(undefined, { host: "localhost:3000", origin: "http://localhost:3000" })
      );

      expect(response.status).toBe(401);
      expect(spy).not.toHaveBeenCalled();
      expect(await response.text()).toContain("remote");
    });

    // The verifier's second attack: a bare `next start` with PI_DASHBOARD_BIND
    // inherited from the shell. No server.mjs, so no secret, so nothing to match.
    it("is never spent under a bare `next start`, whatever PI_DASHBOARD_BIND says", async () => {
      process.env.SCHEDULER_PLAYGROUND_JWT = "a-real-rs256-jwt";
      process.env.PI_DASHBOARD_BIND = "127.0.0.1";
      delete (globalThis as Record<symbol, unknown>)[PROOF_SLOT];
      const spy = mockFetch();

      const { POST } = await import("./route");
      const response = await POST(post(undefined, { [PROOF_HEADER]: "a-guess" }));

      expect(response.status).toBe(401);
      expect(spy).not.toHaveBeenCalled();
      expect(await response.text()).toContain("server.mjs");
    });

    it("is never spent for a proof the client guessed", async () => {
      process.env.SCHEDULER_PLAYGROUND_JWT = "a-real-rs256-jwt";
      const spy = mockFetch();

      const { POST } = await import("./route");
      const response = await POST(post(undefined, { [PROOF_HEADER]: proof.slice(0, -1) + (proof.endsWith("x") ? "y" : "x") }));

      expect(response.status).toBe(401);
      expect(spy).not.toHaveBeenCalled();
    });

    it("is never spent for a cross-site Origin aimed at a loopback Host", async () => {
      process.env.SCHEDULER_PLAYGROUND_JWT = "a-real-rs256-jwt";
      const spy = mockFetch();

      const { POST } = await import("./route");
      const response = await POST(post(undefined, { origin: "https://evil.example" }));

      expect(response.status).toBe(401);
      expect(spy).not.toHaveBeenCalled();
    });

    it("still forwards a remote caller's own token", async () => {
      process.env.DASHBOARD_ALLOW_REMOTE = "1";
      const spy = mockFetch();

      const { POST } = await import("./route");
      await POST(
        post(undefined, { host: "dashboard.example:3000", authorization: "Bearer caller-jwt" })
      );

      const [, init] = spy.mock.calls[0] as unknown as [string, RequestInit];
      expect((init.headers as Record<string, string>)["Authorization"]).toBe("Bearer caller-jwt");
    });

    it("caps max_tokens at 1024, and sets it when absent", async () => {
      process.env.SCHEDULER_PLAYGROUND_JWT = "a-real-rs256-jwt";
      const spy = mockFetch();

      const { POST } = await import("./route");
      await POST(post({ model: "llama3", messages: [], max_tokens: 100_000 }));
      await POST(post({ model: "llama3", messages: [] }));
      await POST(post({ model: "llama3", messages: [], max_tokens: 64 }));

      expect(sentBody(spy, 0).max_tokens).toBe(1024);
      expect(sentBody(spy, 1).max_tokens).toBe(1024);
      expect(sentBody(spy, 2).max_tokens).toBe(64);
    });

    it("leaves a caller's own request body untouched", async () => {
      const spy = mockFetch();

      const { POST } = await import("./route");
      await POST(
        post({ model: "llama3", messages: [], max_tokens: 4096 }, { authorization: "Bearer c" })
      );

      expect(sentBody(spy).max_tokens).toBe(4096);
    });

    it("obtains a token from the Scheduler with the operator token, and never returns it", async () => {
      process.env.SCHEDULER_URL = "http://scheduler.test";
      process.env.SCHEDULER_NETWORK_AUTH_TOKEN = "fleet-secret";
      process.env.SCHEDULER_OPERATOR_TOKEN = "operator-secret";
      const spy = vi.fn(async (url: string) =>
        url.endsWith("/v1/credentials")
          ? new Response(
              JSON.stringify({
                token: "minted-playground-jwt",
                expires_at: new Date(Date.now() + 3_600_000).toISOString(),
              }),
              { status: 201, headers: { "content-type": "application/json" } }
            )
          : new Response(JSON.stringify(UPSTREAM_BODY), {
              status: 200,
              headers: { "content-type": "application/json" },
            })
      );
      vi.stubGlobal("fetch", spy);

      const { POST } = await import("./route");
      const response = await POST(post());

      expect(response.status).toBe(200);
      expect(spy.mock.calls.map(([url]) => url)).toEqual([
        "http://scheduler.test/v1/credentials",
        "http://scheduler.test/v1/chat/completions",
      ]);
      const [, init] = spy.mock.calls[1] as unknown as [string, RequestInit];
      const headers = init.headers as Record<string, string>;
      expect(headers["Authorization"]).toBe("Bearer minted-playground-jwt");
      // The chat request carries the requester token and nothing of the operator's.
      expect(JSON.stringify(headers)).not.toContain("operator-secret");
      expect(JSON.stringify(headers)).not.toContain("fleet-secret");
      expect(await response.text()).not.toContain("minted-playground-jwt");
    });

    it("drops a token the Scheduler rejects with 401, so the next request issues anew", async () => {
      // A rotated signing key makes the cached token worthless. Kept, it would be
      // sent for the rest of its hour and every playground request would be a 401.
      process.env.SCHEDULER_URL = "http://scheduler.test";
      process.env.SCHEDULER_NETWORK_AUTH_TOKEN = "fleet-secret";
      process.env.SCHEDULER_OPERATOR_TOKEN = "operator-secret";
      let issued = 0;
      let chats = 0;
      const spy = vi.fn(async (url: string) => {
        if (url.endsWith("/v1/credentials")) {
          issued += 1;
          return new Response(
            JSON.stringify({
              token: `minted-${issued}`,
              expires_at: new Date(Date.now() + 3_600_000).toISOString(),
            }),
            { status: 201, headers: { "content-type": "application/json" } }
          );
        }
        chats += 1;
        return new Response(JSON.stringify(chats === 1 ? { detail: "bad token" } : UPSTREAM_BODY), {
          status: chats === 1 ? 401 : 200,
          headers: { "content-type": "application/json" },
        });
      });
      vi.stubGlobal("fetch", spy);

      const { POST } = await import("./route");
      expect((await POST(post())).status).toBe(401);
      expect((await POST(post())).status).toBe(200);

      expect(issued).toBe(2);
      const [, init] = spy.mock.calls[3] as unknown as [string, RequestInit];
      expect((init.headers as Record<string, string>)["Authorization"]).toBe("Bearer minted-2");
    });

    it("keeps a cached token the Scheduler did not reject", async () => {
      process.env.SCHEDULER_NETWORK_AUTH_TOKEN = "fleet-secret";
      process.env.SCHEDULER_OPERATOR_TOKEN = "operator-secret";
      let issued = 0;
      vi.stubGlobal(
        "fetch",
        vi.fn(async (url: string) => {
          if (url.endsWith("/v1/credentials")) {
            issued += 1;
            return new Response(
              JSON.stringify({
                token: "minted",
                expires_at: new Date(Date.now() + 3_600_000).toISOString(),
              }),
              { status: 201, headers: { "content-type": "application/json" } }
            );
          }
          return new Response(JSON.stringify({ detail: "rate limited" }), {
            status: 429,
            headers: { "content-type": "application/json" },
          });
        })
      );

      const { POST } = await import("./route");
      await POST(post());
      await POST(post());

      expect(issued).toBe(1);
    });

    it("answers 502 when the Scheduler will not issue, and sends no chat request", async () => {
      process.env.SCHEDULER_NETWORK_AUTH_TOKEN = "fleet-secret";
      process.env.SCHEDULER_OPERATOR_TOKEN = "operator-secret";
      const spy = mockFetch(503, { detail: "No signing key configured" });

      const { POST } = await import("./route");
      const response = await POST(post());

      expect(response.status).toBe(502);
      expect(spy).toHaveBeenCalledTimes(1);
      const text = await response.text();
      expect(text).toContain("playground credential");
      expect(text).not.toContain("operator-secret");
    });
  });

  it("passes an upstream failure through instead of masking it as success", async () => {
    mockFetch(429, { detail: "Rate limit exceeded" });

    const { POST } = await import("./route");
    const response = await POST(post({ model: "llama3", messages: [] }, { authorization: "Bearer x" }));

    expect(response.status).toBe(429);
  });

  it("streams an SSE response through rather than buffering it", async () => {
    // The playground reads tokens as they arrive. Buffering would work in a test and
    // destroy the only user-visible property of streaming.
    const stream = new ReadableStream({
      start(controller) {
        controller.enqueue(new TextEncoder().encode("data: {}\n\n"));
        controller.close();
      },
    });
    vi.stubGlobal(
      "fetch",
      vi.fn(
        async () =>
          new Response(stream, {
            status: 200,
            headers: { "content-type": "text/event-stream" },
          })
      )
    );

    const { POST } = await import("./route");
    const response = await POST(post({ model: "llama3", messages: [] }, { authorization: "Bearer x" }));

    expect(response.headers.get("content-type")).toContain("text/event-stream");
    expect(await response.text()).toContain("data:");
  });

  describe("upstream lifetime", () => {
    // The connect timeout and the disconnect cancel are about one thing: this proxy
    // used to hand the upstream connection an unbounded, unwired lifetime. It was the
    // only proxy fetch without AbortSignal.timeout -- a hung Scheduler held every
    // playground request open forever -- and nothing tied the upstream body to the
    // browser's socket either, so a visitor who closed the tab kept a stream (and an
    // inference) running server-side.
    it("gives the upstream fetch an abort signal to bound its lifetime", async () => {
      const spy = mockFetch();

      const { POST } = await import("./route");
      await POST(post({ model: "llama3", messages: [] }, { authorization: "Bearer x" }));

      const [, init] = spy.mock.calls[0] as unknown as [string, RequestInit];
      expect(init.signal).toBeInstanceOf(AbortSignal);
    });

    it("aborts a connection that never establishes once the deadline elapses", async () => {
      vi.useFakeTimers();
      // A real dead upstream neither resolves nor rejects; only its signal fires.
      vi.stubGlobal(
        "fetch",
        vi.fn((_url: string, init?: RequestInit) => {
          return new Promise<Response>((_resolve, reject) => {
            init?.signal?.addEventListener(
              "abort",
              () => reject(init.signal?.reason ?? new Error("aborted")),
              { once: true }
            );
          });
        })
      );

      const { POST } = await import("./route");
      const pending = POST(post({ model: "llama3", messages: [] }, { authorization: "Bearer x" }));
      await vi.advanceTimersByTimeAsync(5_000);
      const response = await pending;

      expect(response.status).toBe(502);
      expect(await response.json()).toMatchObject({
        detail: expect.stringContaining("timed out"),
      });
    });

    it("does not kill a stream that is already established when the deadline elapses", async () => {
      // This pins the difference between "connect deadline" and "AbortSignal.timeout":
      // the naive version fires at 5s whether or not tokens are flowing, and would cut
      // off any completion longer than the deadline.
      vi.useFakeTimers();
      const stream = new ReadableStream({
        start(controller) {
          controller.enqueue(new TextEncoder().encode("data: {}\n\n"));
          // Deliberately never closed: the point is surviving past the deadline.
        },
      });
      vi.stubGlobal(
        "fetch",
        vi.fn(
          async () =>
            new Response(stream, {
              status: 200,
              headers: { "content-type": "text/event-stream" },
            })
        )
      );

      const { POST } = await import("./route");
      const response = await POST(post({ model: "llama3", messages: [] }, { authorization: "Bearer x" }));
      await vi.advanceTimersByTimeAsync(60_000);

      // Read one chunk rather than draining: the fixture stream is deliberately
      // never closed, so waiting for its end would be waiting on nothing.
      const reader = response.body!.getReader();
      const { value } = await reader.read();
      expect(new TextDecoder().decode(value)).toContain("data:");
      await reader.cancel();
    });

    it("cancels the upstream body when the downstream client disconnects", async () => {
      let cancelled = false;
      const upstreamBody = new ReadableStream<Uint8Array>({
        start(controller) {
          controller.enqueue(new TextEncoder().encode("data: {}\n\n"));
        },
        cancel() {
          cancelled = true;
        },
      });
      vi.stubGlobal(
        "fetch",
        vi.fn(async (_url: string, init?: RequestInit) => {
          // Emulate what a real fetch does with its signal: aborting it tears down
          // the upstream body. The assertion below is really about whether the route
          // wired the browser's disconnect through to that signal at all.
          init?.signal?.addEventListener("abort", () => void upstreamBody.cancel(), {
            once: true,
          });
          return new Response(upstreamBody, {
            status: 200,
            headers: { "content-type": "text/event-stream" },
          });
        })
      );

      const client = new AbortController();
      const request = new Request("http://localhost/api/chat/completions", {
        method: "POST",
        headers: { "content-type": "application/json", authorization: "Bearer x" },
        body: JSON.stringify({ model: "llama3", messages: [] }),
        signal: client.signal,
      });

      const { POST } = await import("./route");
      const response = await POST(request);
      expect(response.headers.get("content-type")).toContain("text/event-stream");

      client.abort();
      expect(cancelled).toBe(true);
    });
  });
});
