import { NextResponse } from "next/server";

import { PROOF_HEADER, exposureRefusal, requestExposure } from "@/lib/dashboard-exposure.mjs";

/**
 * The one check every credentialed route makes for itself (D18, second layer).
 *
 * The middleware already refuses an unproved request before any route runs. This
 * is the same decision made again inside each handler, so a credential is never
 * forwarded on the middleware's word alone: a matcher that misses a path, a
 * normalisation Next does differently from ours, or a framework change that skips
 * middleware would otherwise hand out the fleet, operator and node tokens.
 *
 * Both layers of D18, in order:
 *
 * 1. **The socket proof.** The request carries the secret server.mjs stamped on it
 *    after checking its socket peer, compared in constant time
 *    (`socketProofValid`, `timingSafeEqual`), and remote mode is off.
 * 2. **Same origin.** Host is loopback, and Origin/Referer, when present, are too:
 *    the CSRF and DNS-rebinding check for a socket that is already local.
 *
 * Fails closed: anything unexpected, including an exception while deciding, is a
 * refusal. And it is not the only line of defence inside a handler: the one module
 * that reads secrets, `@/lib/credentials.server`, calls `socketProofHolds` again in
 * every getter, and `src/credential-boundary.test.ts` fails if any other file names
 * a secret or reaches the environment as a whole.
 */

/** Hostnames that mean this machine. Compared after lower-casing and unbracketing IPv6. */
const LOOPBACK_HOSTNAMES = new Set(["localhost", "127.0.0.1", "::1"]);

/**
 * The hostname of a Host/Origin/Referer value if it is loopback, else null.
 * Unparseable means "not loopback".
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
 * present, are loopback too. NOT an access control on its own: the client writes
 * every header it reads.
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

/** This request's exposure, from the proof server.mjs stamped on it. */
export function exposureOf(request: Pick<Request, "headers">): "local" | "remote" | "unknown" {
  try {
    return requestExposure(request.headers.get(PROOF_HEADER));
  } catch {
    return "unknown";
  }
}

/**
 * Whether this request may have a server-side credential spent on it: proved by
 * server.mjs, remote mode off, and same-origin. False on any doubt.
 */
export function socketProofHolds(request: Pick<Request, "headers">): boolean {
  try {
    return exposureOf(request) === "local" && isSameOriginLoopbackRequest(request);
  } catch {
    return false;
  }
}

/**
 * The 403 to return when `socketProofHolds` is false, or null when the handler may
 * go on. Call it first and return what it gives:
 *
 *     const refused = refuseWithoutSocketProof(request);
 *     if (refused) return refused;
 */
export function refuseWithoutSocketProof(request: Pick<Request, "headers">): NextResponse | null {
  if (socketProofHolds(request)) return null;
  const exposure = exposureOf(request);
  const detail =
    exposure === "local"
      ? "The dashboard's API is a credentialed proxy and answers same-origin loopback " +
        "requests only: open it as http://localhost, 127.0.0.1 or [::1], from a page " +
        "this dashboard served."
      : exposureRefusal(exposure);
  return NextResponse.json({ detail }, { status: 403 });
}

/**
 * A credential getter was called for a request without a valid socket proof.
 * Defined here, not in `@/lib/credentials.server` (which re-exports it), so the
 * helper below can recognise it without importing the module that holds secrets.
 */
export class NoSocketProof extends Error {
  constructor() {
    super("refused: this request carries no socket proof, so no credential is read for it");
  }
}

/**
 * The 403 for an `error` that is `NoSocketProof`, or null for any other error.
 * Every credentialed route calls this first in its `catch`, so a route that lost
 * its early return still answers exactly as the early return would: the same
 * status and the same detail, never a 502 that reads like an upstream failure.
 */
export function refusalForNoSocketProof(error: unknown, request: Pick<Request, "headers">): NextResponse | null {
  if (!(error instanceof NoSocketProof)) return null;
  return (
    refuseWithoutSocketProof(request) ??
    // The proof holds now but did not when the getter ran: still a refusal.
    NextResponse.json({ detail: error.message }, { status: 403 })
  );
}
