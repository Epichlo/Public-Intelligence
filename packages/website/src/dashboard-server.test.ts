/**
 * The dashboard's own launcher, `server.mjs`, over real sockets (D18).
 *
 * The middleware can read only what the client wrote. This file pins the two
 * things the client cannot write: the address the server listens on, and the
 * socket's peer address. Next is replaced by a recording handler, so what is under
 * test is exactly the launcher's decision, on a real listening socket reached
 * through a real non-loopback interface where this machine has one.
 */
import http from "node:http";
import { networkInterfaces } from "node:os";
import { readFileSync } from "node:fs";
import { afterEach, describe, expect, it } from "vitest";

import { createDashboardServer, recordBind, resolveBind } from "../server.mjs";
import { BIND_ENV, PROOF_HEADER, peerMayReach } from "./lib/dashboard-exposure.mjs";

/** The secret these servers stamp, as server.mjs would generate at start. */
const SECRET = "test-secret-held-in-memory";

/** A non-loopback IPv4 address of this machine, or null when it has none. */
function lanAddress(): string | null {
  for (const entries of Object.values(networkInterfaces())) {
    for (const entry of entries ?? []) {
      if (entry.family === "IPv4" && !entry.internal) return entry.address;
    }
  }
  return null;
}

const LAN = lanAddress();

type Seen = { url: string | undefined; proof?: unknown; rawProof?: boolean };

function recordingHandler(seen: Seen[]) {
  return async (req: http.IncomingMessage, res: http.ServerResponse) => {
    seen.push({
      url: req.url,
      proof: req.headers[PROOF_HEADER],
      rawProof: req.rawHeaders.some((name) => name.toLowerCase() === PROOF_HEADER),
    });
    res.writeHead(200, { "content-type": "text/plain" });
    res.end("handled by next");
  };
}

const open: http.Server[] = [];

async function listen(host: string, seen: Seen[]): Promise<number> {
  const server = createDashboardServer(recordingHandler(seen), { bindHost: host, secret: SECRET, env: {} });
  open.push(server);
  await new Promise<void>((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, host, () => resolve());
  });
  const address = server.address();
  if (typeof address !== "object" || address === null) throw new Error("no address");
  return address.port;
}

function get(
  address: string,
  port: number,
  path: string,
  headers: Record<string, string> = {}
): Promise<{ status: number; body: string }> {
  return new Promise((resolve, reject) => {
    const request = http.request(
      // `path` is sent verbatim, which is how a hostile client sends it.
      { host: address, port, path, method: "GET", headers, agent: false },
      (response) => {
        let body = "";
        response.on("data", (chunk) => (body += chunk));
        response.on("end", () => resolve({ status: response.statusCode ?? 0, body }));
      }
    );
    request.on("error", reject);
    request.end();
  });
}

afterEach(async () => {
  await Promise.all(
    open.splice(0).map((server) => new Promise<void>((resolve) => server.close(() => resolve())))
  );
});

describe("the default bind", () => {
  it("is 127.0.0.1:3000 with nothing configured", () => {
    expect(resolveBind([], {})).toEqual({ host: "127.0.0.1", port: 3000, dev: false });
  });

  it("is moved only by an explicit flag or DASHBOARD_HOST", () => {
    expect(resolveBind(["--hostname", "0.0.0.0", "--port", "4100"], {})).toMatchObject({
      host: "0.0.0.0",
      port: 4100,
    });
    expect(resolveBind([], { DASHBOARD_HOST: "192.168.1.5", PORT: "4200" })).toMatchObject({
      host: "192.168.1.5",
      port: 4200,
    });
    expect(resolveBind(["--dev"], {})).toMatchObject({ host: "127.0.0.1", dev: true });
  });

  it("does not take Next's HOSTNAME variable, which shells and containers set for other reasons", () => {
    expect(resolveBind([], { HOSTNAME: "0.0.0.0" }).host).toBe("127.0.0.1");
  });

  it("is recorded as information, overwriting anything inherited", () => {
    const env: Record<string, string | undefined> = { [BIND_ENV]: "127.0.0.1" };
    recordBind(env, "0.0.0.0");
    expect(env[BIND_ENV]).toBe("0.0.0.0");
  });

  it("is what `npm start` and `npm run dev` run; nothing calls `next start` or `next dev` bare", () => {
    const pkg = JSON.parse(readFileSync(new URL("../package.json", import.meta.url), "utf8"));
    expect(pkg.scripts.start).toBe("node server.mjs");
    expect(pkg.scripts.dev).toBe("node server.mjs --dev");
    for (const command of Object.values(pkg.scripts) as string[]) {
      expect(command).not.toMatch(/next\s+(start|dev)\b/);
    }
  });

  it.skipIf(LAN === null)("is unreachable from this machine's non-loopback address", async () => {
    const seen: Seen[] = [];
    const port = await listen(resolveBind([], {}).host, seen);

    await expect(get(LAN as string, port, "/api/status", { host: "localhost" })).rejects.toThrow(
      /ECONNREFUSED/
    );
    expect((await get("127.0.0.1", port, "/api/status")).status).toBe(200);
    expect(seen).toHaveLength(1);
  });
});

describe("the socket proof on a loopback bind", () => {
  it("is stamped for a loopback peer, replacing whatever the client sent", async () => {
    const seen: Seen[] = [];
    const port = await listen("127.0.0.1", seen);

    await get("127.0.0.1", port, "/api/status", { [PROOF_HEADER]: "a-guess" });
    await get("127.0.0.1", port, "/api/status");
    expect(seen.map((entry) => entry.proof)).toEqual([SECRET, SECRET]);
  });

  it("is not stamped under DASHBOARD_ALLOW_REMOTE", async () => {
    const seen: Seen[] = [];
    const server = createDashboardServer(recordingHandler(seen), {
      bindHost: "127.0.0.1",
      secret: SECRET,
      env: { DASHBOARD_ALLOW_REMOTE: "1" },
    });
    open.push(server);
    await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", () => resolve()));
    const address = server.address();
    if (typeof address !== "object" || address === null) throw new Error("no address");

    await get("127.0.0.1", address.port, "/api/status", { [PROOF_HEADER]: SECRET });
    expect(seen.map((entry) => entry.proof)).toEqual([undefined]);
  });

  it("is not stamped when no secret was generated", async () => {
    const seen: Seen[] = [];
    const server = createDashboardServer(recordingHandler(seen), {
      bindHost: "127.0.0.1",
      secret: null,
      env: {},
    });
    open.push(server);
    await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", () => resolve()));
    const address = server.address();
    if (typeof address !== "object" || address === null) throw new Error("no address");

    await get("127.0.0.1", address.port, "/api/status", { [PROOF_HEADER]: "a-guess" });
    expect(seen.map((entry) => entry.proof)).toEqual([undefined]);
  });
});

describe("a dashboard deliberately bound to every interface", () => {
  const credentialed = [
    "/api/status",
    "/api/telemetry/all",
    "/api/usage?node=x",
    "/api/node/control",
    "/api/node/contribution",
    "/api/models",
    "/API/status",
    "//api/status",
    "/api%2Fstatus",
    "/%61pi/status",
    "/api/chat/completions/../../status",
    "/api/%E0%A4%A",
  ];

  it.skipIf(LAN === null).each(credentialed)(
    "refuses %s to a LAN peer that forges Host and Origin",
    async (path) => {
      const seen: Seen[] = [];
      const port = await listen("0.0.0.0", seen);

      const response = await get(LAN as string, port, path, {
        host: `localhost:${port}`,
        origin: `http://localhost:${port}`,
        referer: `http://localhost:${port}/dashboard`,
      });

      expect(response.status).toBe(403);
      expect(response.body).toContain("D18");
      expect(seen).toEqual([]);
    }
  );

  it.skipIf(LAN === null)("passes a LAN peer only what forwards no server credential", async () => {
    const seen: Seen[] = [];
    const port = await listen("0.0.0.0", seen);

    for (const path of ["/api/chat/completions", "/dashboard", "/"]) {
      expect((await get(LAN as string, port, path)).status).toBe(200);
    }
    expect(seen.map((entry) => entry.url)).toEqual(["/api/chat/completions", "/dashboard", "/"]);
  });

  it.skipIf(LAN === null)("strips a proof header a LAN peer sends, and stamps none", async () => {
    const seen: Seen[] = [];
    const port = await listen("0.0.0.0", seen);

    await get(LAN as string, port, "/api/chat/completions", { [PROOF_HEADER]: SECRET });
    expect(seen).toEqual([{ url: "/api/chat/completions", proof: undefined, rawProof: false }]);
  });

  it("stamps nothing for a loopback peer either: the bind is not loopback", async () => {
    const seen: Seen[] = [];
    const port = await listen("0.0.0.0", seen);

    await get("127.0.0.1", port, "/api/status", { [PROOF_HEADER]: "a-guess" });
    expect(seen).toEqual([{ url: "/api/status", proof: undefined, rawProof: false }]);
  });

  it("decides by peer address alone (pure check, every platform)", () => {
    expect(peerMayReach("/api/status", "172.20.1.9")).toBe(false);
    expect(peerMayReach("/api/status", "::ffff:10.0.0.4")).toBe(false);
    expect(peerMayReach("/api/status", undefined)).toBe(false);
    expect(peerMayReach("/api/status", "127.0.0.1")).toBe(true);
    expect(peerMayReach("/api/status", "::ffff:127.0.0.1")).toBe(true);
    expect(peerMayReach("/api/status", "::1")).toBe(true);
    expect(peerMayReach("/api/chat/completions", "172.20.1.9")).toBe(true);
  });
});
