/**
 * The playground's server-side credential (decision D17).
 *
 * The dashboard asks its own Scheduler for a one-hour `playground` token with the
 * operator token `.env.local` already holds, keeps it in memory and renews it
 * before it expires. Nothing is written to disk and nothing reaches the browser.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { provedRequest, withdrawProof } from "@/testing/proved-request";

import REQUEST_BODY from "./playground-credential-request.json";

const HOUR_MS = 3_600_000;

function issuance(token: string, expiresInMs = HOUR_MS, status = 201) {
  return new Response(
    JSON.stringify({
      token,
      tenant_id: "playground",
      subject: "dashboard-playground",
      expires_at: new Date(Date.now() + expiresInMs).toISOString(),
      kid: "primary",
    }),
    { status, headers: { "content-type": "application/json" } }
  );
}

function configure() {
  process.env.SCHEDULER_URL = "http://scheduler.test/";
  process.env.SCHEDULER_NETWORK_AUTH_TOKEN = "fleet-secret";
  process.env.SCHEDULER_OPERATOR_TOKEN = "operator-secret";
}

/** A request server.mjs proved: the getters in credentials.server demand one (D18 item 6). */
let req: Request;

beforeEach(() => {
  req = provedRequest();
});

afterEach(() => {
  withdrawProof();
  vi.unstubAllGlobals();
  vi.resetModules();
  vi.useRealTimers();
  delete process.env.SCHEDULER_URL;
  delete process.env.SCHEDULER_NETWORK_AUTH_TOKEN;
  delete process.env.SCHEDULER_OPERATOR_TOKEN;
  delete process.env.SCHEDULER_PLAYGROUND_JWT;
});

describe("playgroundCredential", () => {
  it("asks the Scheduler for a one-hour playground token with the operator's headers", async () => {
    configure();
    const spy = vi.fn(async () => issuance("minted-1"));
    vi.stubGlobal("fetch", spy);

    const { playgroundCredential } = await import("./playground-credential");
    expect(await playgroundCredential(req)).toBe("minted-1");

    const [url, init] = spy.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://scheduler.test/v1/credentials");
    expect(init.method).toBe("POST");
    const headers = init.headers as Record<string, string>;
    expect(headers["X-Network-Auth-Token"]).toBe("fleet-secret");
    expect(headers["X-Operator-Token"]).toBe("operator-secret");
    expect(JSON.parse(String(init.body))).toEqual(REQUEST_BODY);
    expect(REQUEST_BODY).toMatchObject({ tenant_id: "playground", ttl_hours: 1 });
    expect(init.signal).toBeInstanceOf(AbortSignal);
  });

  it("reuses the token, and fetches a new one ten minutes before it expires", async () => {
    configure();
    vi.useFakeTimers();
    const spy = vi
      .fn()
      .mockImplementationOnce(async () => issuance("minted-1"))
      .mockImplementationOnce(async () => issuance("minted-2"));
    vi.stubGlobal("fetch", spy);

    const { playgroundCredential } = await import("./playground-credential");
    expect(await playgroundCredential(req)).toBe("minted-1");
    vi.advanceTimersByTime(49 * 60_000);
    expect(await playgroundCredential(req)).toBe("minted-1");
    expect(spy).toHaveBeenCalledTimes(1);

    vi.advanceTimersByTime(60_000); // 50 minutes in: ten left
    expect(await playgroundCredential(req)).toBe("minted-2");
    expect(spy).toHaveBeenCalledTimes(2);
  });

  it("issues once for two concurrent first requests", async () => {
    configure();
    const spy = vi.fn(async () => issuance("minted-1"));
    vi.stubGlobal("fetch", spy);

    const { playgroundCredential } = await import("./playground-credential");
    const [a, b] = await Promise.all([playgroundCredential(req), playgroundCredential(req)]);

    expect([a, b]).toEqual(["minted-1", "minted-1"]);
    expect(spy).toHaveBeenCalledTimes(1);
  });

  it("does not cache a failed issuance, and its error never carries a secret", async () => {
    configure();
    const spy = vi
      .fn()
      .mockImplementationOnce(
        async () => new Response(JSON.stringify({ detail: "operator-secret?" }), { status: 503 })
      )
      .mockImplementationOnce(async () => issuance("minted-2"));
    vi.stubGlobal("fetch", spy);

    const { playgroundCredential, PlaygroundIssuanceError } = await import(
      "./playground-credential"
    );
    const failure = await playgroundCredential(req).catch((e: unknown) => e);
    expect(failure).toBeInstanceOf(PlaygroundIssuanceError);
    expect(String((failure as Error).message)).toContain("503");
    expect(String((failure as Error).message)).not.toContain("operator-secret");
    expect(String((failure as Error).message)).not.toContain("fleet-secret");

    expect(await playgroundCredential(req)).toBe("minted-2");
  });

  it("refuses a response that is not a token", async () => {
    configure();
    vi.stubGlobal("fetch", vi.fn(async () => new Response("{}", { status: 201 })));

    const { playgroundCredential, PlaygroundIssuanceError } = await import(
      "./playground-credential"
    );
    await expect(playgroundCredential(req)).rejects.toBeInstanceOf(PlaygroundIssuanceError);
  });

  it("prefers an explicitly configured SCHEDULER_PLAYGROUND_JWT and issues nothing", async () => {
    configure();
    process.env.SCHEDULER_PLAYGROUND_JWT = "pasted-jwt";
    const spy = vi.fn(async () => issuance("minted-1"));
    vi.stubGlobal("fetch", spy);

    const { playgroundCredential } = await import("./playground-credential");
    expect(await playgroundCredential(req)).toBe("pasted-jwt");
    expect(spy).not.toHaveBeenCalled();
  });

  it("has no fallback without the operator token, as on a host's dashboard", async () => {
    process.env.SCHEDULER_NETWORK_AUTH_TOKEN = "fleet-secret";
    const spy = vi.fn(async () => issuance("minted-1"));
    vi.stubGlobal("fetch", spy);

    const { playgroundCredential } = await import("./playground-credential");
    expect(await playgroundCredential(req)).toBeNull();
    expect(spy).not.toHaveBeenCalled();
  });

  it("reads nothing and hands out nothing for a request without a socket proof, cached or not", async () => {
    configure();
    const spy = vi.fn(async () => issuance("minted-1"));
    vi.stubGlobal("fetch", spy);
    const { playgroundCredential } = await import("./playground-credential");
    const { NoSocketProof } = await import("@/lib/credentials.server");
    expect(await playgroundCredential(req)).toBe("minted-1");
    expect(spy).toHaveBeenCalledTimes(1);

    const unproved = new Request("http://localhost:3000/api", { headers: { host: "localhost:3000" } });
    await expect(playgroundCredential(unproved)).rejects.toBeInstanceOf(NoSocketProof);
    withdrawProof();
    await expect(playgroundCredential(req)).rejects.toBeInstanceOf(NoSocketProof);
    expect(spy).toHaveBeenCalledTimes(1);
  });
});
