/**
 * The playground's server-side requester credential (decision D17).
 *
 * Server-only. The token this returns is put in an Authorization header on a
 * request from this process to the Scheduler and nowhere else: never a
 * `NEXT_PUBLIC_*` variable, never a response body, never a log line.
 *
 * Where it comes from, in order:
 *
 * 1. The operator's own playground JWT, if they set one. Their choice wins.
 * 2. Otherwise the Scheduler's own issuance endpoint, `POST /v1/credentials`,
 *    called with the fleet token and the operator token that coordinator setup
 *    already wrote to `.env.local`. The body is fixed in
 *    `playground-credential-request.json` -- tenant `playground`, one hour -- and
 *    a root test posts that same file to the Scheduler's real app. The token is
 *    held in this module's memory only and fetched again ten minutes before it
 *    expires. Nothing is written to disk, so there is nothing to renew by hand
 *    and a leaked token is dead within the hour.
 * 3. Otherwise null: no fallback. A host's dashboard has no operator token (D10),
 *    so on a host this is always the answer.
 *
 * Every secret comes from `@/lib/credentials.server`, whose getters check the
 * request's socket proof themselves (D18 item 6). `playgroundCredential(request)`
 * asks them first, before it looks at its cache, so not even a token this module
 * already holds is handed out for a request without a proof: it throws
 * `NoSocketProof`.
 */
import { getFleetToken, getOperatorToken, getPlaygroundJwt } from "@/lib/credentials.server";

import REQUEST_BODY from "./playground-credential-request.json";

/** Renew this long before expiry, so a request never leaves with a dying token. */
export const REFRESH_MARGIN_MS = 10 * 60_000;
const ISSUE_TIMEOUT_MS = 5000;

/** Issuance failed. The message names a status, never a credential. */
export class PlaygroundIssuanceError extends Error {}

let cached: { token: string; renewAt: number } | null = null;
let inFlight: Promise<string> | null = null;

async function issue(operatorToken: string, fleetToken: string): Promise<string> {
  const schedulerUrl = (process.env.SCHEDULER_URL ?? "http://localhost:8000").replace(/\/$/, "");
  let response: Response;
  try {
    response = await fetch(`${schedulerUrl}/v1/credentials`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Network-Auth-Token": fleetToken,
        "X-Operator-Token": operatorToken,
      },
      body: JSON.stringify(REQUEST_BODY),
      cache: "no-store",
      signal: AbortSignal.timeout(ISSUE_TIMEOUT_MS),
    });
  } catch {
    throw new PlaygroundIssuanceError("the Scheduler could not be reached");
  }
  if (!response.ok) {
    // The status only. The Scheduler's detail is for its own log, and relaying
    // bodies verbatim is how secrets end up in a browser.
    throw new PlaygroundIssuanceError(`the Scheduler answered ${response.status}`);
  }
  const data = (await response.json().catch(() => null)) as {
    token?: unknown;
    expires_at?: unknown;
  } | null;
  const expiresAt = typeof data?.expires_at === "string" ? Date.parse(data.expires_at) : NaN;
  if (typeof data?.token !== "string" || !data.token || Number.isNaN(expiresAt)) {
    throw new PlaygroundIssuanceError("the Scheduler's answer was not a credential");
  }
  cached = { token: data.token, renewAt: expiresAt - REFRESH_MARGIN_MS };
  return data.token;
}

/**
 * The token to send for a playground request that brought none, or null if this
 * dashboard has no fallback. Throws `PlaygroundIssuanceError` when issuance fails;
 * a failure is not cached.
 */
export async function playgroundCredential(request: Pick<Request, "headers">): Promise<string | null> {
  // First, before the cache: these throw NoSocketProof for an unproved request.
  const explicit = getPlaygroundJwt(request);
  if (explicit) return explicit;

  const operatorToken = getOperatorToken(request);
  const fleetToken = getFleetToken(request);
  if (!operatorToken || !fleetToken) return null;

  if (cached && Date.now() < cached.renewAt) return cached.token;
  // One issuance at a time: concurrent first requests share it.
  inFlight ??= issue(operatorToken, fleetToken).finally(() => {
    inFlight = null;
  });
  return inFlight;
}

/**
 * Forget `token` if it is the cached one. The route calls this when the Scheduler
 * answers 401 to it: after a signing-key rotation the token is worthless, and
 * keeping it would turn the rest of its hour into 401s. Matching on the token
 * means a stale 401 cannot evict a newer token another request already fetched.
 * An explicit operator-supplied JWT is never cached, so there is nothing to drop.
 */
export function forgetPlaygroundCredential(token: string): void {
  if (cached?.token === token) cached = null;
}
