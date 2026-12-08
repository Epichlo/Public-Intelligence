/**
 * Every /api route is a credentialed proxy.
 *
 * The dashboard's API routes attach server-side secrets — SCHEDULER_NETWORK_AUTH_TOKEN,
 * SCHEDULER_PLAYGROUND_JWT, NODE_AUTH_TOKEN — to whatever they forward, and none of
 * them authenticated the visitor: `next start` binds all interfaces, so any host on
 * the network could read fleet telemetry, relay arbitrary bodies into `/infer`, or
 * start and stop the local runtime. The routes themselves cannot tell an operator
 * from a stranger; the boundary has to sit in front of all of them, which is what
 * this middleware is.
 *
 * The gate is loopback-only because the dashboard is documented as a localhost
 * control plane (`packages/website/README.md`: "the dashboard and playground need a
 * Scheduler"; every default upstream is localhost). Both sides of the request are
 * checked:
 *
 * - **Host** catches DNS rebinding. An attacker page at `evil.example` that resolves
 *   to 127.0.0.1 can make a victim's browser send perfectly valid requests to this
 *   server; only the Host header ("evil.example:3000") gives the request away.
 * - **Origin/Referer** catch cross-site requests aimed at a real loopback Host. A
 *   page anywhere on the internet can `fetch("http://localhost:3000/api/node/control")`;
 *   the Host checks out but the Origin does not.
 *
 * X-Forwarded-* headers are deliberately ignored: on a directly reachable port they
 * are attacker-controlled, so honouring them would let a remote caller widen its own
 * access by asserting a forwarded loopback host.
 */
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import type { NextRequest } from "next/server";

import { PROOF_HEADER, PROOF_SLOT, installSocketProof } from "@/lib/dashboard-exposure.mjs";

/** The secret server.mjs installed at start; "" when it is not running. */
let proof = "";

/** A request as server.mjs passes it on: stamped, unless the test says otherwise. */
function apiRequest(headers: Record<string, string> = {}): NextRequest {
  return new Request("http://localhost:3000/api/telemetry/all", {
    headers: { [PROOF_HEADER]: proof, ...headers },
  }) as NextRequest;
}

function withdrawProof() {
  delete (globalThis as Record<symbol, unknown>)[PROOF_SLOT];
  proof = "";
}

async function callMiddleware(request: Request) {
  const { middleware } = await import("./middleware");
  return middleware(request as NextRequest);
}

const LOOPBACK_HOST = { host: "localhost:3000" };

beforeEach(() => {
  proof = installSocketProof();
});

afterEach(() => {
  withdrawProof();
  delete process.env.DASHBOARD_ALLOW_REMOTE;
  delete process.env.PI_DASHBOARD_BIND;
});

/**
 * D18: neither a header nor the environment can prove where a request came from.
 * The verifier ran the dashboard on 0.0.0.0, connected from the LAN with
 * `Host: localhost:<port>`, and was served; then ran `next start` directly with
 * PI_DASHBOARD_BIND=127.0.0.1 inherited, and was served again. The gate is now the
 * secret server.mjs holds in memory and stamps on a request whose socket peer it
 * checked; the headers are a same-origin check on top of it and nothing more.
 */
describe("the gate is server.mjs's socket proof, not headers or environment (D18)", () => {
  const CREDENTIALED = [["/api/telemetry/all"], ["/api/status"], ["/api/node/control"], ["/api/usage"]];

  it.each(CREDENTIALED)(
    "refuses %s with a forged loopback Host when server.mjs did not stamp it",
    async (path) => {
      const request = new Request(`http://localhost:3000${path}`, {
        headers: LOOPBACK_HOST,
      }) as NextRequest;
      const response = await callMiddleware(request);
      expect(response.status).toBe(403);
    }
  );

  it.each(CREDENTIALED)(
    "refuses %s under a bare `next start` even with PI_DASHBOARD_BIND=127.0.0.1 inherited",
    async (path) => {
      withdrawProof();
      process.env.PI_DASHBOARD_BIND = "127.0.0.1";
      const request = new Request(`http://localhost:3000${path}`, {
        headers: { ...LOOPBACK_HOST, origin: "http://localhost:3000", [PROOF_HEADER]: "a-guess" },
      }) as NextRequest;
      const response = await callMiddleware(request);
      expect(response.status).toBe(403);
      expect(await response.json()).toMatchObject({ detail: expect.stringContaining("server.mjs") });
    }
  );

  it("refuses a proof that is not this process's secret", async () => {
    for (const forged of ["", "a-guess", proof.slice(1), `${proof}x`, proof.toUpperCase()]) {
      if (forged === proof) continue;
      const response = await callMiddleware(apiRequest({ ...LOOPBACK_HOST, [PROOF_HEADER]: forged }));
      expect(response.status).toBe(403);
    }
  });

  it("ignores PI_DASHBOARD_BIND entirely: it is information, not a security input", async () => {
    process.env.PI_DASHBOARD_BIND = "0.0.0.0";
    expect((await callMiddleware(apiRequest(LOOPBACK_HOST))).status).toBe(200);
    process.env.PI_DASHBOARD_BIND = "127.0.0.1";
    const unstamped = new Request("http://localhost:3000/api/status", { headers: LOOPBACK_HOST });
    expect((await callMiddleware(unstamped)).status).toBe(403);
  });

  it("serves a stamped same-origin visitor", async () => {
    const response = await callMiddleware(apiRequest(LOOPBACK_HOST));
    expect(response.status).toBe(200);
  });

  it("generates a fresh 256-bit secret on every start", () => {
    const first = installSocketProof();
    const second = installSocketProof();
    expect(first).not.toBe(second);
    expect(Buffer.from(first, "base64url")).toHaveLength(32);
    // Memory only: nothing lands in the environment for a child process to inherit.
    expect(JSON.stringify(process.env)).not.toContain(second);
    proof = second;
  });

  it("DASHBOARD_ALLOW_REMOTE=1 disables credentialed routes rather than opening them", async () => {
    process.env.DASHBOARD_ALLOW_REMOTE = "1";
    const response = await callMiddleware(apiRequest(LOOPBACK_HOST));
    expect(response.status).toBe(403);
    expect(await response.json()).toMatchObject({ detail: expect.stringContaining("remote") });
  });

  it.each([["yes"], ["true"], ["on"]])(
    "reads any other DASHBOARD_ALLOW_REMOTE value (%s) as remote too: fail closed",
    async (value) => {
      process.env.DASHBOARD_ALLOW_REMOTE = value;
      const response = await callMiddleware(apiRequest(LOOPBACK_HOST));
      expect(response.status).toBe(403);
    }
  );

  it("lets the chat proxy through unstamped: it forwards only the caller's own token", async () => {
    const response = await callMiddleware(
      new Request("http://localhost:3000/api/chat/completions", {
        headers: { host: "dashboard.example.com:3000" },
      }) as NextRequest
    );
    expect(response.status).toBe(200);
  });
});

describe("same-origin check layered on a stamped request", () => {
  it.each([
    ["localhost:3000"],
    ["127.0.0.1:3000"],
    ["[::1]:3000"],
    ["localhost"],
    ["127.0.0.1"],
  ])("allows a loopback Host (%s)", async (host) => {
    const response = await callMiddleware(apiRequest({ host }));
    expect(response.status).toBe(200);
  });

  it.each([
    ["dashboard.example.com:3000"],
    ["192.168.1.50:3000"],
    // The DNS-rebinding shape: a non-loopback name, however it resolves.
    ["evil.example:3000"],
  ])("denies a remote Host (%s) with 403", async (host) => {
    const response = await callMiddleware(apiRequest({ host }));
    expect(response.status).toBe(403);
    expect(await response.json()).toMatchObject({ detail: expect.stringContaining("loopback") });
  });

  it("denies a request with no Host header rather than guessing", async () => {
    const request = new Request("http://localhost:3000/api/telemetry/all") as NextRequest;
    Object.defineProperty(request, "headers", {
      value: new Headers(),
      configurable: true,
    });
    const response = await callMiddleware(request);
    expect(response.status).toBe(403);
  });

  it("denies a cross-site Origin even when the Host is loopback", async () => {
    // A hostile page's fetch to http://localhost:3000 arrives with a legitimate
    // loopback Host; only the Origin betrays it.
    const response = await callMiddleware(
      apiRequest({ ...LOOPBACK_HOST, origin: "https://evil.example" })
    );
    expect(response.status).toBe(403);
  });

  it("allows a same-origin loopback Origin alongside a loopback Host", async () => {
    const response = await callMiddleware(
      apiRequest({ ...LOOPBACK_HOST, origin: "http://localhost:3000" })
    );
    expect(response.status).toBe(200);
  });

  it("denies a remote Referer even when the Host is loopback", async () => {
    const response = await callMiddleware(
      apiRequest({ ...LOOPBACK_HOST, referer: "https://evil.example/dashboard" })
    );
    expect(response.status).toBe(403);
  });

  it("denies an unparseable Origin instead of failing open", async () => {
    const response = await callMiddleware(apiRequest({ ...LOOPBACK_HOST, origin: "::not a url::" }));
    expect(response.status).toBe(403);
  });

  it("gates every /api route and nothing else", async () => {
    const { config } = await import("./middleware");
    expect(config.matcher).toEqual(["/api/:path*"]);
  });
});
