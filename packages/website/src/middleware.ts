import { NextResponse, type NextRequest } from "next/server";

import {
  PROOF_HEADER,
  exposureRefusal,
  isRemoteSafePath,
  requestExposure,
} from "@/lib/dashboard-exposure.mjs";

/**
 * The gate for every `/api` route.
 *
 * Each route under `app/api` is a proxy that attaches a server-side credential to
 * what it forwards -- SCHEDULER_NETWORK_AUTH_TOKEN, SCHEDULER_OPERATOR_TOKEN and
 * the playground credential to the Scheduler, NODE_AUTH_TOKEN to the host Node
 * (which can start and stop the local runtime). None of them authenticates the
 * visitor, so whoever can reach them is the operator.
 *
 * **The gate is proof that server.mjs checked this request's socket, not what the
 * request or the environment says (D18).**
 * This used to decide "loopback visitor" from Host, Origin and Referer. The client
 * writes all three: the verifier ran the dashboard on 0.0.0.0, connected from the
 * LAN with `Host: localhost:<port>` and no Origin, and the Scheduler received the
 * minted playground token. A header can never prove where a request came from.
 *
 * So, in order:
 *
 * 1. **Exposure** (`requestExposure`). `server.mjs` binds 127.0.0.1 by default,
 *    which makes the port unreachable from the network, and stamps each request
 *    whose socket peer it found to be loopback with a secret generated at start
 *    and held only in process memory (`PROOF_HEADER`, client copies stripped).
 *    Credentialed routes answer only to a request carrying that exact secret, and
 *    only while DASHBOARD_ALLOW_REMOTE is unset. Anything else -- bound elsewhere,
 *    remote mode, or a bare `next start` / `next dev` with no secret at all,
 *    whatever PI_DASHBOARD_BIND claims -- is 403, and only paths that forward no
 *    server credential (`REMOTE_SAFE_API_PATHS`) pass. The verifier inherited
 *    PI_DASHBOARD_BIND=127.0.0.1 into a bare `next start` and was served from the
 *    LAN; an environment variable is not evidence about a socket.
 * 2. **Same origin** (`isSameOriginLoopbackRequest`), on top of a loopback bind.
 *    A loopback-only port is still reachable from the operator's own browser, so
 *    Host still catches DNS rebinding and Origin/Referer still catch a cross-site
 *    page's `fetch("http://localhost:3000/api/node/control")`. These are CSRF
 *    defences for a socket that is already local. They never admit anyone.
 *
 * `server.mjs` additionally refuses credentialed paths to non-loopback socket
 * peers, which is the one place the peer address is actually visible.
 *
 * X-Forwarded-* headers are deliberately not consulted: they are client-written.
 */

/** Hostnames that mean this machine. Compared after lower-casing and unbracketing IPv6. */
const LOOPBACK_HOSTNAMES = new Set(["localhost", "127.0.0.1", "::1"]);

/**
 * The hostname of a Host/Origin/Referer value, normalised for the loopback set.
 *
 * Handles bare hosts ("localhost"), host:port ("localhost:3000") and bracketed
 * IPv6 ("[::1]:3000"). Returns null for anything unparseable, which callers must
 * treat as "not loopback" -- failing closed here is the whole point of the gate.
 */
function loopbackHostname(value: string | null): string | null {
  if (!value) return null;
  try {
    // A bare `Host` header is not a URL, so give it a scheme; a full Origin or
    // Referer URL parses as-is.
    const url = new URL(value.includes("://") ? value : `http://${value}`);
    const hostname = url.hostname.toLowerCase().replace(/^\[|\]$/g, "");
    return LOOPBACK_HOSTNAMES.has(hostname) ? hostname : null;
  } catch {
    return null;
  }
}

/**
 * The CSRF / DNS-rebinding check: Host is loopback, and Origin and Referer, when
 * present, are loopback too.
 *
 * NOT an access control. It is only consulted once the bind address has already
 * made the request local (D18); on its own it proves nothing, because the client
 * writes every header it reads.
 */
export function isSameOriginLoopbackRequest(request: Pick<Request, "headers">): boolean {
  // Host is mandatory: HTTP/1.1 requires it and Next derives it from :authority on
  // HTTP/2, so a request without one is malformed and gets no benefit of the doubt.
  if (!loopbackHostname(request.headers.get("host"))) return false;

  for (const header of ["origin", "referer"]) {
    const value = request.headers.get(header);
    if (!value) continue; // Absent means non-browser or same-origin navigation; Host still applies.
    if (!loopbackHostname(value)) return false;
  }
  return true;
}

/**
 * Whether the chat route may spend the operator's playground credential (D17, D18).
 * Both layers, checked in the route as well as here, because the chat path is the
 * one /api path the middleware lets through in remote mode.
 */
export function playgroundFallbackPermitted(request: Pick<Request, "headers">): boolean {
  return exposureOf(request) === "local" && isSameOriginLoopbackRequest(request);
}

/** This request's exposure, from the proof server.mjs stamped on it (D18). */
export function exposureOf(request: Pick<Request, "headers">): "local" | "remote" | "unknown" {
  return requestExposure(request.headers.get(PROOF_HEADER));
}

export function middleware(request: NextRequest) {
  const exposure = exposureOf(request);
  if (exposure !== "local") {
    if (isRemoteSafePath(new URL(request.url).pathname)) {
      return NextResponse.next();
    }
    return NextResponse.json({ detail: exposureRefusal(exposure) }, { status: 403 });
  }

  if (isSameOriginLoopbackRequest(request)) {
    return NextResponse.next();
  }

  return NextResponse.json(
    {
      detail:
        "The dashboard's API is a credentialed proxy and answers same-origin loopback " +
        "requests only: open it as http://localhost, 127.0.0.1 or [::1], from a page " +
        "this dashboard served.",
    },
    { status: 403 }
  );
}

export const config = {
  // Every /api route carries credentials; nothing outside /api does (the pages are
  // public static content), so the matcher stays exactly this narrow.
  matcher: ["/api/:path*"],
  // Node runtime, deliberately: it runs in server.mjs's own process, so it can see
  // the proof secret server.mjs holds in memory (an Edge sandbox could not), and it
  // reads DASHBOARD_ALLOW_REMOTE at start rather than inlining it at BUILD time.
  // dashboard-processes.test.ts proves the secret is visible under a real build.
  runtime: "nodejs",
};
