/**
 * Every credentialed route checks the socket proof itself, not only the middleware.
 *
 * D18's middleware is the first gate. The independent verifier returned FAIL on
 * defence in depth: only the chat route also checked the proof, so the other eight
 * handlers would forward the fleet, operator and node tokens to anyone the
 * middleware failed to stop (a matcher typo, a path normalisation Next does
 * differently from us, a future framework change that skips middleware).
 *
 * These tests call each handler DIRECTLY -- no middleware, no server.mjs -- with every
 * secret configured, and ask the only question that matters: did any secret reach
 * the (stubbed) upstream? A positive control per route proves the stub would have
 * seen it, so a pass is not a pass about a handler that forwards nothing anyway.
 *
 * The table below is checked against the filesystem: a route file of any
 * extension (`route.js` too) that is not in it fails, so a new route cannot
 * escape these tests by not being listed.
 */
import { readdirSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import { fileURLToPath } from "node:url";

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { PROOF_HEADER, PROOF_SLOT, installSocketProof } from "@/lib/dashboard-exposure.mjs";

/**
 * Lets a test remove every route's `refuseWithoutSocketProof` early return at
 * once, as if each handler had been written without it. Everything else in the
 * gate module, `socketProofHolds` included, stays real, so what is left is the
 * credential getters' own check and the routes' handling of `NoSocketProof`.
 */
const earlyReturn = vi.hoisted(() => ({ removed: false }));
vi.mock("@/lib/socket-proof-gate", async (importOriginal) => {
  const real = await importOriginal<typeof import("@/lib/socket-proof-gate")>();
  return {
    ...real,
    refuseWithoutSocketProof: (request: Request) => (earlyReturn.removed ? null : real.refuseWithoutSocketProof(request)),
  };
});

import * as chat from "./chat/completions/route";
import * as models from "./models/route";
import * as contribution from "./node/contribution/route";
import * as control from "./node/control/route";
import * as nodeTelemetry from "./node/telemetry/route";
import * as sandboxLogs from "./sandbox/logs/stream/route";
import * as status from "./status/route";
import * as telemetryAll from "./telemetry/all/route";
import * as usage from "./usage/route";

const SECRETS = {
  SCHEDULER_NETWORK_AUTH_TOKEN: "FLEET-SECRET-route",
  SCHEDULER_OPERATOR_TOKEN: "OPERATOR-SECRET-route",
  NODE_AUTH_TOKEN: "NODE-SECRET-route",
  SCHEDULER_PLAYGROUND_JWT: "PLAYGROUND-SECRET-route",
};

type Handler = (request: Request) => Promise<Response>;

/** [name, handler, method, path, body]. Chat is separate: it has no 403 to give. */
const CREDENTIALED: Array<[string, Handler, string, string, string | undefined]> = [
  ["GET /api/status", status.GET, "GET", "/api/status", undefined],
  ["POST /api/status", status.POST, "POST", "/api/status", JSON.stringify({ prompt: "x" })],
  ["GET /api/usage", usage.GET, "GET", "/api/usage", undefined],
  ["GET /api/models", models.GET, "GET", "/api/models", undefined],
  ["GET /api/telemetry/all", telemetryAll.GET, "GET", "/api/telemetry/all", undefined],
  ["GET /api/node/contribution", contribution.GET, "GET", "/api/node/contribution", undefined],
  ["POST /api/node/control", control.POST, "POST", "/api/node/control", JSON.stringify({ action: "status" })],
  ["GET /api/node/telemetry", nodeTelemetry.GET, "GET", "/api/node/telemetry", undefined],
  ["GET /api/sandbox/logs/stream", sandboxLogs.GET, "GET", "/api/sandbox/logs/stream", undefined],
];

/** Every route module this file exercises, by its directory under app/api. */
const COVERED = [
  "chat/completions",
  "models",
  "node/contribution",
  "node/control",
  "node/telemetry",
  "sandbox/logs/stream",
  "status",
  "telemetry/all",
  "usage",
];

function routeFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((entry) => {
    const path = join(dir, entry);
    if (statSync(path).isDirectory()) return routeFiles(path);
    return /^route\.[cm]?[jt]sx?$/.test(entry) ? [path] : [];
  });
}

it("covers every route file under app/api, of every extension", () => {
  const api = fileURLToPath(new URL(".", import.meta.url));
  const found = routeFiles(api).map((file) => relative(api, file).split("\\").join("/"));
  expect(found.sort()).toEqual(COVERED.map((dir) => `${dir}/route.ts`).sort());
});

let proof = "";
let upstreamSaw: string[] = [];

function request(method: string, path: string, body: string | undefined, headers: Record<string, string>) {
  return new Request(`http://localhost:3000${path}`, {
    method,
    headers: { "content-type": "application/json", ...headers },
    body,
  });
}

/** Every secret that reached the upstream stub. */
function leaked(): string[] {
  const seen = upstreamSaw.join("\n");
  return Object.values(SECRETS).filter((secret) => seen.includes(secret));
}

beforeEach(() => {
  upstreamSaw = [];
  Object.assign(process.env, SECRETS, {
    SCHEDULER_URL: "http://scheduler.test",
    NODE_URL: "http://node.test",
  });
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      upstreamSaw.push(`${url} ${JSON.stringify(init?.headers ?? {})} ${String(init?.body ?? "")}`);
      return new Response("{}", { status: 200, headers: { "content-type": "application/json" } });
    })
  );
});

afterEach(() => {
  earlyReturn.removed = false;
  delete (globalThis as Record<symbol, unknown>)[PROOF_SLOT];
  vi.unstubAllGlobals();
  for (const name of [...Object.keys(SECRETS), "SCHEDULER_URL", "NODE_URL", "DASHBOARD_ALLOW_REMOTE"]) {
    delete process.env[name];
  }
});

/** The ways a request can arrive without proof server.mjs checked its socket. */
const UNPROVED: Array<[string, () => Record<string, string>]> = [
  [
    "no server.mjs at all (bare `next start`): no secret, no header",
    () => ({ host: "localhost:3000" }),
  ],
  [
    "server.mjs running, request unstamped",
    () => {
      proof = installSocketProof();
      return { host: "localhost:3000" };
    },
  ],
  [
    "server.mjs running, proof guessed by the client",
    () => {
      proof = installSocketProof();
      return { host: "localhost:3000", [PROOF_HEADER]: proof.slice(0, -1) + (proof.endsWith("A") ? "B" : "A") };
    },
  ],
  [
    "valid proof, but remote mode is on",
    () => {
      proof = installSocketProof();
      process.env.DASHBOARD_ALLOW_REMOTE = "1";
      return { host: "localhost:3000", [PROOF_HEADER]: proof };
    },
  ],
  [
    "valid proof, but a cross-site Origin (the CSRF layer)",
    () => {
      proof = installSocketProof();
      return { host: "localhost:3000", origin: "https://evil.example", [PROOF_HEADER]: proof };
    },
  ],
];

describe.each(CREDENTIALED)("%s called directly, without the middleware", (_name, handler, method, path, body) => {
  it.each(UNPROVED)("forwards no credential: %s", async (_case, arrange) => {
    const response = await handler(request(method, path, body, arrange()));

    expect(response.status).toBe(403);
    expect(upstreamSaw).toEqual([]);
    expect(await response.text()).not.toMatch(/SECRET-route/);
  });

  it("does forward with a valid proof (positive control: the stub would have seen it)", async () => {
    proof = installSocketProof();
    await handler(request(method, path, body, { host: "localhost:3000", [PROOF_HEADER]: proof }));

    expect(leaked().length).toBeGreaterThan(0);
  });
});

/**
 * Every early return removed: the getters throw `NoSocketProof`, and each route
 * must turn that into the same 403 the early return gives, through the shared
 * helper, not a 502 or an unhandled 500 -- and still forward nothing.
 */
describe.each(CREDENTIALED)("%s with its early return removed", (_name, handler, method, path, body) => {
  it.each(UNPROVED)("answers 403 and forwards nothing: %s", async (_case, arrange) => {
    earlyReturn.removed = true;
    const response = await handler(request(method, path, body, arrange()));

    expect(response.status).toBe(403);
    expect(upstreamSaw).toEqual([]);
    expect(await response.text()).not.toMatch(/SECRET-route/);
  });

  it("still forwards with a valid proof (the removal is real, and the route works without it)", async () => {
    earlyReturn.removed = true;
    proof = installSocketProof();
    await handler(request(method, path, body, { host: "localhost:3000", [PROOF_HEADER]: proof }));

    expect(leaked().length).toBeGreaterThan(0);
  });
});

describe("POST /api/chat/completions called directly, without the middleware", () => {
  const chatBody = JSON.stringify({ model: "m", messages: [] });

  it.each(UNPROVED)("spends no server credential: %s", async (_case, arrange) => {
    const response = await chat.POST(request("POST", "/api/chat/completions", chatBody, arrange()));

    expect(response.status).toBe(401);
    expect(leaked()).toEqual([]);
  });

  it("does spend the playground credential with a valid proof (positive control)", async () => {
    proof = installSocketProof();
    await chat.POST(
      request("POST", "/api/chat/completions", chatBody, { host: "localhost:3000", [PROOF_HEADER]: proof })
    );

    expect(leaked()).toContain(SECRETS.SCHEDULER_PLAYGROUND_JWT);
  });
});
