import { NextResponse, type NextRequest } from "next/server";

import { exposureRefusal, isRemoteSafePath } from "@/lib/dashboard-exposure.mjs";
import { exposureOf, isSameOriginLoopbackRequest, socketProofHolds } from "@/lib/socket-proof-gate";

/**
 * The gate for every `/api` route.
 *
 * Each route under `app/api` is a proxy that attaches a server-side credential to
 * what it forwards -- the fleet token, the operator token and the playground
 * credential to the Scheduler, the node's control token to the host Node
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
 * And every credentialed route makes the same decision again for itself, through
 * the same helper (`@/lib/socket-proof-gate`, D18 item 6), and the only module
 * that reads a secret (`@/lib/credentials.server`) checks it again in every getter,
 * so this gate is the first layer and not the only one.
 *
 * X-Forwarded-* headers are deliberately not consulted: they are client-written.
 */

/**
 * The decision itself lives in `@/lib/socket-proof-gate`, which every credentialed
 * route also calls for itself (D18, second layer). Re-exported for callers that
 * imported it from here.
 */
export { exposureOf, isSameOriginLoopbackRequest, socketProofHolds as playgroundFallbackPermitted };

export function middleware(request: NextRequest) {
  const exposure = exposureOf(request);
  if (exposure !== "local") {
    if (isRemoteSafePath(new URL(request.url).pathname)) {
      return NextResponse.next();
    }
    return NextResponse.json({ detail: exposureRefusal(exposure) }, { status: 403 });
  }

  if (socketProofHolds(request)) {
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
