/**
 * The real processes, end to end (D18).
 *
 * The unit tests in middleware.test.ts and dashboard-server.test.ts each pin one
 * half of the gate. This file pins what the verifier actually attacked: a built
 * dashboard started by a real `next start`, a stand-in Scheduler and Node that
 * record every header they receive, and requests sent over real sockets. The
 * question asked of each run is the only one that matters: did any server-side
 * credential leave the process?
 *
 * The verifier ran `next start` directly with PI_DASHBOARD_BIND=127.0.0.1
 * inherited from the shell, reached /api/status, /api/node/control and chat from
 * the LAN with a forged Host, and the stand-in received the fleet, operator, node
 * and playground tokens. An environment variable is not proof that server.mjs
 * looked at a socket; only the per-process secret server.mjs stamps on a request
 * it checked is.
 *
 * It builds the site first (`next build`, a few seconds warm), because a test
 * against a stale `.next` would be a test of code that no longer exists.
 */
import http from "node:http";
import { spawn, spawnSync, type ChildProcess } from "node:child_process";
import { networkInterfaces } from "node:os";
import { fileURLToPath } from "node:url";
import { afterAll, beforeAll, describe, expect, it } from "vitest";

import { PROOF_HEADER } from "./lib/dashboard-exposure.mjs";

const WEBSITE_DIR = fileURLToPath(new URL("..", import.meta.url));

const SECRETS = {
  SCHEDULER_NETWORK_AUTH_TOKEN: "FLEET-SECRET-d18",
  SCHEDULER_OPERATOR_TOKEN: "OPERATOR-SECRET-d18",
  NODE_AUTH_TOKEN: "NODE-SECRET-d18",
  SCHEDULER_PLAYGROUND_JWT: "PLAYGROUND-SECRET-d18",
};

function lanAddress(): string | null {
  for (const entries of Object.values(networkInterfaces())) {
    for (const entry of entries ?? []) {
      if (entry.family === "IPv4" && !entry.internal) return entry.address;
    }
  }
  return null;
}

const LAN = lanAddress();

declare module "vitest" {
  interface TaskMeta {
    /** Why this test did not run; the gate records it as UNVERIFIED. */
    unverified?: string;
  }
}

/**
 * Why a LAN-peer check could not run, or null when it can.
 *
 * These checks used a bare conditional skip, which skips without a word: vitest
 * exits 0 and the gate recorded "website tests: pass" over the two checks D18 most
 * depends on. A loopback alias such as 127.0.0.2 is no substitute -- it is
 * loopback, so server.mjs would rightly stamp it, and the test would prove nothing
 * about a LAN peer. So the skip is loud instead: the reason is printed, and set as
 * `meta.unverified`, which scripts/vitest_skips.py turns into an UNVERIFIED entry in
 * the gate receipt's `skipped` list. A CI runner without a LAN interface reports it
 * there the same way.
 */
const LAN_UNAVAILABLE =
  LAN === null
    ? "no non-loopback IPv4 address on this machine, so no request can arrive " +
      "from a LAN peer; this LAN-peer check did not run"
    : null;
if (LAN_UNAVAILABLE) console.warn(`dashboard-processes.test.ts: UNVERIFIED: ${LAN_UNAVAILABLE}`);

/** A check that needs a LAN peer: runs, or skips with its reason recorded. */
function lanIt(name: string, run: (lan: string) => Promise<void>, timeout: number) {
  it(
    name,
    async (ctx) => {
      if (LAN === null) {
        ctx.task.meta.unverified = LAN_UNAVAILABLE ?? "no LAN address";
        ctx.skip(LAN_UNAVAILABLE ?? undefined);
        return;
      }
      await run(LAN);
    },
    timeout
  );
}

/** Every header block the stand-in upstream received, serialised. */
const upstreamSaw: string[] = [];
let upstream: http.Server;
let upstreamUrl = "";

async function freePort(): Promise<number> {
  const probe = http.createServer();
  await new Promise<void>((resolve) => probe.listen(0, "127.0.0.1", () => resolve()));
  const address = probe.address();
  await new Promise<void>((resolve) => probe.close(() => resolve()));
  if (typeof address !== "object" || address === null) throw new Error("no port");
  return address.port;
}

type Dashboard = { child: ChildProcess; port: number; output: () => string };
const running: ChildProcess[] = [];

function send(
  address: string,
  port: number,
  path: string,
  method: string,
  headers: Record<string, string>,
  body?: string
): Promise<number> {
  return new Promise((resolve, reject) => {
    const request = http.request({ host: address, port, path, method, headers, agent: false }, (res) => {
      res.resume();
      res.on("end", () => resolve(res.statusCode ?? 0));
    });
    request.on("error", reject);
    if (body) request.write(body);
    request.end();
  });
}

async function start(args: string[], env: Record<string, string>): Promise<Dashboard> {
  const port = await freePort();
  const child = spawn(process.execPath, [...args, "--port", String(port)], {
    cwd: WEBSITE_DIR,
    env: { ...process.env, NODE_ENV: "production", ...env, SCHEDULER_URL: upstreamUrl, NODE_URL: upstreamUrl, ...SECRETS },
    stdio: ["ignore", "pipe", "pipe"],
  });
  running.push(child);
  let output = "";
  child.stdout?.on("data", (chunk) => (output += chunk));
  child.stderr?.on("data", (chunk) => (output += chunk));
  for (let attempt = 0; attempt < 100; attempt += 1) {
    try {
      await send("127.0.0.1", port, "/", "GET", {});
      return { child, port, output: () => output };
    } catch {
      await new Promise((resolve) => setTimeout(resolve, 200));
    }
  }
  throw new Error(`dashboard did not start:\n${output}`);
}

const CREDENTIALED: Array<[string, string, string | undefined]> = [
  ["/api/status", "GET", undefined],
  ["/api/node/control", "POST", JSON.stringify({ action: "status" })],
  ["/api/chat/completions", "POST", JSON.stringify({ model: "m", messages: [] })],
];

/** The credentials that reached the upstream while `run` ran. */
async function credentialsLeaked(run: () => Promise<unknown>): Promise<string[]> {
  const before = upstreamSaw.length;
  await run();
  const seen = upstreamSaw.slice(before).join("\n");
  return Object.values(SECRETS).filter((secret) => seen.includes(secret));
}

function forgedLoopback(port: number, extra: Record<string, string> = {}) {
  return {
    host: `localhost:${port}`,
    origin: `http://localhost:${port}`,
    "content-type": "application/json",
    ...extra,
  };
}

async function hitAll(address: string, port: number, extra: Record<string, string> = {}) {
  for (const [path, method, body] of CREDENTIALED) {
    await send(address, port, path, method, forgedLoopback(port, extra), body);
  }
}

beforeAll(async () => {
  const build = spawnSync(process.execPath, ["node_modules/next/dist/bin/next", "build"], {
    cwd: WEBSITE_DIR,
    encoding: "utf8",
    // Vitest sets NODE_ENV=test, under which `next build` cannot resolve next/font.
    env: { ...process.env, NODE_ENV: "production", NEXT_TELEMETRY_DISABLED: "1" },
  });
  if (build.status !== 0) throw new Error(`next build failed:\n${build.stdout}\n${build.stderr}`);

  upstream = http.createServer((req, res) => {
    upstreamSaw.push(JSON.stringify(req.headers));
    res.writeHead(200, { "content-type": "application/json" });
    res.end("{}");
  });
  await new Promise<void>((resolve) => upstream.listen(0, "127.0.0.1", () => resolve()));
  const address = upstream.address();
  if (typeof address !== "object" || address === null) throw new Error("no upstream");
  upstreamUrl = `http://127.0.0.1:${address.port}`;
}, 300_000);

afterAll(async () => {
  for (const child of running.splice(0)) child.kill("SIGTERM");
  await new Promise<void>((resolve) => upstream?.close(() => resolve()));
});

describe("a bare `next start` with a forged bind record in its environment", () => {
  const NEXT = ["node_modules/next/dist/bin/next", "start"];
  const FORGED_ENV = { PI_DASHBOARD_BIND: "127.0.0.1" };

  lanIt(
    "forwards no credential to a LAN peer with a forged Host",
    async (lan) => {
      const dashboard = await start([...NEXT, "-H", "0.0.0.0"], FORGED_ENV);
      expect(await credentialsLeaked(() => hitAll(lan, dashboard.port))).toEqual([]);
    },
    60_000
  );

  it(
    "forwards no credential to a loopback peer either: no server.mjs, no proof",
    async () => {
      const dashboard = await start([...NEXT, "-H", "127.0.0.1"], FORGED_ENV);
      expect(await credentialsLeaked(() => hitAll("127.0.0.1", dashboard.port))).toEqual([]);
    },
    60_000
  );
});

describe("server.mjs, the real launcher", () => {
  it(
    "still serves its own loopback visitor",
    async () => {
      const dashboard = await start(["server.mjs"], {});
      const leaked = await credentialsLeaked(() => hitAll("127.0.0.1", dashboard.port));
      expect(leaked).toEqual(expect.arrayContaining(Object.values(SECRETS)));
      // The proof itself never leaves the process.
      expect(upstreamSaw.join("\n")).not.toContain(PROOF_HEADER);
    },
    60_000
  );

  lanIt(
    "strips a client-supplied proof header and forwards nothing to a LAN peer",
    async (lan) => {
      const dashboard = await start(["server.mjs", "--hostname", "0.0.0.0"], {});
      const leaked = await credentialsLeaked(() =>
        hitAll(lan, dashboard.port, { [PROOF_HEADER]: "a-guess" })
      );
      expect(leaked).toEqual([]);
    },
    60_000
  );

  it(
    "strips a client-supplied proof header from a loopback peer of a non-loopback bind",
    async () => {
      const dashboard = await start(["server.mjs", "--hostname", "0.0.0.0"], {});
      const leaked = await credentialsLeaked(() =>
        hitAll("127.0.0.1", dashboard.port, { [PROOF_HEADER]: "a-guess" })
      );
      expect(leaked).toEqual([]);
    },
    60_000
  );
});
