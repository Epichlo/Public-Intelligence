/**
 * The dashboard's launcher: `npm start` and `npm run dev` run this, not `next`.
 *
 * Decision D18. The dashboard's /api routes forward the fleet token, the operator
 * token, the playground credential and the node's control token. `next start` and
 * `next dev` listen on every interface, and the gate in front of the routes used to
 * decide "local visitor" from headers the visitor writes. So this file does the two
 * things only a server can:
 *
 * 1. **Binds 127.0.0.1 unless told otherwise** (`--hostname`, or DASHBOARD_HOST).
 *    A loopback-bound port cannot be reached from the network at all. That is the
 *    control; everything else is defence in depth.
 * 2. **Reads the socket's peer address**, which the client cannot forge, and
 *    refuses a non-loopback peer every path that forwards a server credential,
 *    before Next sees the request.
 *
 * It records the bound address in PI_DASHBOARD_BIND, overwriting anything
 * inherited, and the middleware serves credentialed routes only when that record
 * is loopback and DASHBOARD_ALLOW_REMOTE is unset. Bind it elsewhere and the
 * credentialed routes are disabled, not opened: remote mode is read-nothing mode
 * for operator data, by design.
 *
 * Next's own HOSTNAME variable is deliberately ignored: shells and container
 * runtimes set it to the machine's name for reasons unrelated to this server.
 */
import http from "node:http";
import { pathToFileURL } from "node:url";

import {
  BIND_ENV,
  DEFAULT_HOST,
  DEFAULT_PORT,
  dashboardExposure,
  exposureRefusal,
  peerMayReach,
} from "./src/lib/dashboard-exposure.mjs";

/**
 * Where to listen, from argv then environment then the loopback default.
 *
 * @param {string[]} argv
 * @param {Record<string, string | undefined>} env
 * @returns {{ host: string, port: number, dev: boolean }}
 */
export function resolveBind(argv, env) {
  let host = env.DASHBOARD_HOST || DEFAULT_HOST;
  let port = Number.parseInt(env.PORT ?? "", 10);
  let dev = false;
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === "--dev") dev = true;
    else if (arg === "--hostname" || arg === "-H") host = argv[++i] ?? host;
    else if (arg === "--port" || arg === "-p") port = Number.parseInt(argv[++i] ?? "", 10);
  }
  if (!Number.isInteger(port) || port < 0 || port > 65535) port = DEFAULT_PORT;
  return { host, port, dev };
}

/**
 * Tell the middleware what was bound. Overwrites: an inherited value describes
 * some other process.
 *
 * @param {Record<string, string | undefined>} env
 * @param {string} host
 */
export function recordBind(env, host) {
  env[BIND_ENV] = host;
}

/**
 * An HTTP server that applies the peer check, then hands the request to Next.
 *
 * @param {(req: http.IncomingMessage, res: http.ServerResponse) => unknown} handle
 * @returns {http.Server}
 */
export function createDashboardServer(handle) {
  return http.createServer((req, res) => {
    if (!peerMayReach(req.url, req.socket.remoteAddress)) {
      res.writeHead(403, { "content-type": "application/json" });
      res.end(
        JSON.stringify({
          detail:
            "This path forwards a host or operator credential and answers only on the " +
            "machine the dashboard runs on. The decision is made from the connection's " +
            "address, not from any header. See D18.",
        })
      );
      return;
    }
    Promise.resolve(handle(req, res)).catch((error) => {
      console.error(error);
      if (!res.headersSent) res.writeHead(500);
      res.end();
    });
  });
}

async function main() {
  const { host, port, dev } = resolveBind(process.argv.slice(2), process.env);
  recordBind(process.env, host);

  const { default: next } = await import("next");
  const app = next({ dev, hostname: host, port, ...(dev ? { turbopack: true } : {}) });
  await app.prepare();

  const server = createDashboardServer(app.getRequestHandler());
  server.listen(port, host, () => {
    const exposure = dashboardExposure();
    console.log(`Dashboard on http://${host.includes(":") ? `[${host}]` : host}:${port}`);
    if (exposure !== "local") {
      console.warn(`Remote mode. ${exposureRefusal(exposure)}`);
    }
  });
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  main().catch((error) => {
    console.error(error);
    process.exit(1);
  });
}
