/**
 * Who can reach this dashboard, decided from facts the client cannot set (D18).
 *
 * Plain JavaScript on purpose: `server.mjs` runs under bare `node` before Next has
 * compiled anything, and the middleware and the chat route import the same file,
 * so the launcher and the gate cannot disagree about what "loopback" means.
 *
 * The rule: **a header can never prove where a request came from**, and neither
 * can the environment. `Host`, `Origin` and `Referer` are written by the client;
 * an environment variable is written by whoever started the process, or inherited
 * from a shell or `.env.local`. The verifier ran `next start` directly with
 * `PI_DASHBOARD_BIND=127.0.0.1` inherited and was handed every credential from the
 * LAN. What neither can write is the socket's peer address, and only `server.mjs`
 * sees it. So:
 *
 * - `server.mjs` binds 127.0.0.1 unless told otherwise. A dashboard bound to
 *   loopback is unreachable from the network, which is the actual control.
 * - At start it generates a random secret (`installSocketProof`) that lives in this
 *   process's memory only: never the environment, never disk, never a log.
 * - For every request it strips any client copy of `PROOF_HEADER`, and adds the
 *   secret only when the bind is loopback, remote mode is off and the socket peer
 *   is loopback (`stampSocketProof`).
 * - The middleware, and every credentialed route for itself (`socket-proof-gate.ts`),
 *   serve credentials only to a request carrying that secret, compared in constant
 *   time (`requestExposure`). Under a plain
 *   `next start` or `next dev` no secret exists, so nothing is served, whatever the
 *   environment says.
 * - `server.mjs` also refuses credentialed paths to any non-loopback peer outright.
 *
 * `PI_DASHBOARD_BIND` is still written by server.mjs, as information for whoever
 * reads the process's environment. Nothing reads it to decide anything.
 */
import { randomBytes, timingSafeEqual } from "node:crypto";

/** Set by server.mjs to the address it listens on. Information only: never a security input. */
export const BIND_ENV = "PI_DASHBOARD_BIND";

/** The header server.mjs stamps on a request whose socket it checked. */
export const PROOF_HEADER = "x-pi-dashboard-socket-proof";

export const DEFAULT_HOST = "127.0.0.1";
export const DEFAULT_PORT = 3000;

/**
 * The /api paths that forward no server-side credential, and so may answer in
 * remote mode and to a non-loopback peer. The chat proxy forwards the caller's own
 * Authorization header; its server-side fallback is refused off loopback by the
 * route itself (`playgroundFallbackPermitted`). Every other /api route attaches
 * the fleet token, the operator token or the node's control token.
 */
export const REMOTE_SAFE_API_PATHS = Object.freeze(["/api/chat/completions"]);

const IPV4_LOOPBACK = /^127\.\d{1,3}\.\d{1,3}\.\d{1,3}$/;

/**
 * Whether a hostname or socket address means this machine.
 *
 * @param {string | null | undefined} value
 * @returns {boolean}
 */
export function isLoopbackAddress(value) {
  if (!value) return false;
  let address = String(value).trim().toLowerCase().replace(/^\[|\]$/g, "");
  // An IPv4 peer on a dual-stack socket arrives as ::ffff:a.b.c.d.
  if (address.startsWith("::ffff:")) address = address.slice("::ffff:".length);
  return (
    address === "localhost" ||
    address === "::1" ||
    address === "0:0:0:0:0:0:0:1" ||
    IPV4_LOOPBACK.test(address)
  );
}

/**
 * Whether the operator asked for remote mode. Any value but empty or "0" counts:
 * remote mode only ever takes capability away, so a misspelt "yes" fails closed.
 *
 * @param {Record<string, string | undefined>} env
 * @returns {boolean}
 */
export function allowRemoteRequested(env = process.env) {
  const value = (env.DASHBOARD_ALLOW_REMOTE ?? "").trim();
  return value !== "" && value !== "0";
}

/**
 * Where server.mjs keeps the proof secret: a registered symbol on globalThis, so
 * the launcher and the copy of this module that Next bundles into the middleware
 * find the same slot. Not enumerable, and not in the environment, so a child
 * process inherits nothing and `env` dumps print nothing.
 */
export const PROOF_SLOT = Symbol.for("public-intelligence.dashboard.socket-proof");

/**
 * Generate this process's proof secret (256 bits) and install it, replacing any
 * earlier one. Called once by server.mjs before it listens.
 *
 * @param {object} scope
 * @returns {string}
 */
export function installSocketProof(scope = globalThis) {
  const secret = randomBytes(32).toString("base64url");
  Object.defineProperty(scope, PROOF_SLOT, {
    value: secret,
    enumerable: false,
    writable: false,
    configurable: true,
  });
  return secret;
}

/**
 * Whether a proof header value is this process's secret. False when no secret was
 * installed, which is what a bare `next start` or `next dev` looks like.
 *
 * @param {string | null | undefined} value
 * @param {object} scope
 * @returns {boolean}
 */
export function socketProofValid(value, scope = globalThis) {
  const secret = /** @type {Record<symbol, unknown>} */ (scope)[PROOF_SLOT];
  if (typeof secret !== "string" || secret === "" || typeof value !== "string") return false;
  const given = Buffer.from(value);
  const expected = Buffer.from(secret);
  return given.length === expected.length && timingSafeEqual(given, expected);
}

/**
 * The launcher's half: strip any client copy of the proof header, then stamp the
 * secret only when the bind is loopback, remote mode is off and the socket's peer
 * is loopback. Mutates `req` before Next sees it.
 *
 * @param {{ headers: Record<string, unknown>, rawHeaders?: string[], socket?: { remoteAddress?: string } }} req
 * @param {{ secret: string | null | undefined, bindHost: string, env?: Record<string, string | undefined> }} options
 */
export function stampSocketProof(req, { secret, bindHost, env = process.env }) {
  delete req.headers[PROOF_HEADER];
  const raw = req.rawHeaders;
  if (Array.isArray(raw)) {
    for (let i = raw.length - 2; i >= 0; i -= 2) {
      if (String(raw[i]).toLowerCase() === PROOF_HEADER) raw.splice(i, 2);
    }
  }
  if (
    secret &&
    isLoopbackAddress(bindHost) &&
    !allowRemoteRequested(env) &&
    isLoopbackAddress(req.socket?.remoteAddress)
  ) {
    req.headers[PROOF_HEADER] = secret;
  }
}

/**
 * "local": server.mjs checked this request's socket and stamped it, and remote mode
 * is not requested. The only state in which credentialed routes are served.
 * "remote": remote mode requested, or server.mjs is running and did not stamp this
 * request (bound off loopback, or the peer was not loopback).
 * "unknown": no proof secret in this process, so not started by server.mjs.
 *
 * @param {string | null | undefined} proof the request's PROOF_HEADER value
 * @param {Record<string, string | undefined>} env
 * @param {object} scope
 * @returns {"local" | "remote" | "unknown"}
 */
export function requestExposure(proof, env = process.env, scope = globalThis) {
  if (allowRemoteRequested(env)) return "remote";
  if (typeof (/** @type {Record<symbol, unknown>} */ (scope)[PROOF_SLOT]) !== "string") return "unknown";
  return socketProofValid(proof, scope) ? "local" : "remote";
}

/**
 * What server.mjs announces at start, from the address it actually bound.
 *
 * @param {string} bindHost
 * @param {Record<string, string | undefined>} env
 * @returns {"local" | "remote"}
 */
export function bindExposure(bindHost, env = process.env) {
  return isLoopbackAddress(bindHost) && !allowRemoteRequested(env) ? "local" : "remote";
}

/**
 * The refusal a credentialed route gives when the exposure is not "local".
 *
 * @param {"remote" | "unknown"} exposure
 * @returns {string}
 */
export function exposureRefusal(exposure) {
  if (exposure === "unknown") {
    return (
      "The dashboard's API forwards host and operator credentials, and serves them only " +
      "to requests whose connection server.mjs has checked. Start it with `npm start` or " +
      "`npm run dev` (server.mjs, which binds 127.0.0.1), not `next start` or `next dev` " +
      "directly. No environment variable changes this. See D18."
    );
  }
  return (
    "This dashboard is in remote mode (bound off loopback, or DASHBOARD_ALLOW_REMOTE is " +
    "set), so every route that forwards a host or operator credential is disabled. Open " +
    "the dashboard on the machine it runs on, bound to 127.0.0.1. See D18."
  );
}

/**
 * The request path as Next will route it: decoded once, dot segments resolved,
 * repeated and back slashes collapsed, lower-cased for comparison. Null when it
 * cannot be decoded, which callers treat as credentialed.
 *
 * @param {string | null | undefined} rawUrl
 * @returns {string | null}
 */
export function normalisedPath(rawUrl) {
  let path = String(rawUrl ?? "/");
  if (/^[a-z][a-z0-9+.-]*:\/\//i.test(path)) {
    try {
      path = new URL(path).pathname;
    } catch {
      return null;
    }
  }
  path = path.split("?")[0].split("#")[0];
  try {
    path = decodeURIComponent(path);
  } catch {
    return null;
  }
  const segments = [];
  for (const segment of path.replace(/\\/g, "/").split("/")) {
    if (segment === "" || segment === ".") continue;
    if (segment === "..") {
      segments.pop();
      continue;
    }
    segments.push(segment);
  }
  return `/${segments.join("/")}`.toLowerCase();
}

/**
 * Whether a path forwards no server-side credential.
 *
 * @param {string | null | undefined} rawUrl
 * @returns {boolean}
 */
export function isRemoteSafePath(rawUrl) {
  const path = normalisedPath(rawUrl);
  if (path === null) return false;
  if (path !== "/api" && !path.startsWith("/api/")) return true;
  return REMOTE_SAFE_API_PATHS.includes(path);
}

/**
 * The socket-level check in server.mjs: a non-loopback peer reaches only paths
 * that forward no credential, whatever its headers claim.
 *
 * @param {string | null | undefined} rawUrl
 * @param {string | null | undefined} peerAddress
 * @returns {boolean}
 */
export function peerMayReach(rawUrl, peerAddress) {
  return isLoopbackAddress(peerAddress) || isRemoteSafePath(rawUrl);
}
