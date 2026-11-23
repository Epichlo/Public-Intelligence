/**
 * Who can reach this dashboard, decided from facts the client cannot set (D18).
 *
 * Plain JavaScript on purpose: `server.mjs` runs under bare `node` before Next has
 * compiled anything, and the middleware and the chat route import the same file,
 * so the launcher and the gate cannot disagree about what "loopback" means.
 *
 * The rule: **a header can never prove where a request came from.** `Host`,
 * `Origin` and `Referer` are written by the client. The verifier connected from
 * the LAN with `Host: localhost:<port>` and was handed the operator's playground
 * credential. What the client cannot write is the address the server is bound to
 * and the socket's peer address. So:
 *
 * - `server.mjs` binds 127.0.0.1 unless told otherwise and records what it bound
 *   in `PI_DASHBOARD_BIND`. A dashboard bound to loopback is unreachable from the
 *   network, which is the actual control.
 * - Every credentialed route is served only when that record says loopback and
 *   `DASHBOARD_ALLOW_REMOTE` is not set. No record (someone ran `next start`
 *   directly) is not loopback: nothing is assumed.
 * - `server.mjs` also refuses credentialed paths to any non-loopback socket peer,
 *   so the two checks are independent: a wrong bind record still meets the socket.
 */

/** Set by server.mjs to the address it listens on. Operators do not set it. */
export const BIND_ENV = "PI_DASHBOARD_BIND";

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
 * "local": bound to loopback by server.mjs, remote mode not requested. The only
 * state in which credentialed routes are served.
 * "remote": bound elsewhere, or DASHBOARD_ALLOW_REMOTE set.
 * "unknown": no bind record, so not started by server.mjs.
 *
 * @param {Record<string, string | undefined>} env
 * @returns {"local" | "remote" | "unknown"}
 */
export function dashboardExposure(env = process.env) {
  const bind = env[BIND_ENV];
  if (!bind) return "unknown";
  if (!isLoopbackAddress(bind) || allowRemoteRequested(env)) return "remote";
  return "local";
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
      "when it knows it is bound to loopback. Start it with `npm start` or `npm run dev` " +
      "(server.mjs, which binds 127.0.0.1), not `next start` directly. See D18."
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
