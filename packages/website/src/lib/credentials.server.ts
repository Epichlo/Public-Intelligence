/**
 * The website's only reader of secrets (D18 item 6, the capability design).
 *
 * Every server-side credential the dashboard holds -- the fleet token, the
 * operator token, the host node's control token, the playground JWT -- is read
 * here and nowhere else, and only through a getter that takes the `Request` it is
 * about to be spent on and checks that request's socket proof itself. There is no
 * way to get a secret out of this module without handing it a request server.mjs
 * proved (`socketProofHolds`): without one, every getter throws `NoSocketProof`.
 *
 * So the routes' own `refuseWithoutSocketProof` early return is the first line of
 * defence inside a handler, not the only one, and "did this route call the check
 * before it read a credential?" is no longer a question about syntax. It is a
 * question about which file names a secret, which `src/credential-boundary.test.ts`
 * answers: no file but this one names any variable in `SECRET_ENV_NAMES`, and no
 * file outside a short allowlist reaches the environment as a whole.
 *
 * Server-only. `assertServer` below refuses to run in a browser, and the boundary
 * test fails if any `"use client"` module can reach this one through its imports.
 * Next never inlines a non-`NEXT_PUBLIC_` variable into a client bundle anyway; the
 * guard is so that a mistake is an error, not an empty string.
 */
import { socketProofHolds } from "@/lib/socket-proof-gate";

function assertServer(): void {
  if (typeof window !== "undefined" || typeof document !== "undefined") {
    throw new Error("credentials.server is server-only and was loaded in a browser");
  }
}
assertServer();

/**
 * Every secret environment variable the website reads, by role. The boundary test
 * takes its list of forbidden names from here, so a secret added here is policed
 * everywhere else at once.
 */
export const SECRET_ENV_NAMES = Object.freeze({
  /** The fleet shared secret: `X-Network-Auth-Token` to the Scheduler. */
  fleet: "SCHEDULER_NETWORK_AUTH_TOKEN",
  /** The operator's token: `X-Operator-Token` to the Scheduler (D11). */
  operator: "SCHEDULER_OPERATOR_TOKEN",
  /** The host node's control token: `X-Network-Auth-Token` to the Node. */
  node: "NODE_AUTH_TOKEN",
  /** An operator-supplied playground RS256 JWT (D17). */
  playground: "SCHEDULER_PLAYGROUND_JWT",
} as const);

export type SecretRole = keyof typeof SECRET_ENV_NAMES;

/** A getter was called for a request without a valid socket proof. */
export class NoSocketProof extends Error {
  constructor() {
    super("refused: this request carries no socket proof, so no credential is read for it");
  }
}

/**
 * The secret for `role`, or null when it is not configured. Throws `NoSocketProof`
 * unless `request` holds a valid proof: fails closed, including when the check
 * itself throws (`socketProofHolds` returns false on any doubt).
 */
function secret(request: Pick<Request, "headers">, role: SecretRole): string | null {
  if (!socketProofHolds(request)) throw new NoSocketProof();
  const value = process.env[SECRET_ENV_NAMES[role]];
  return value ? value : null;
}

/** The fleet token for this proved request, or null if unset. */
export function getFleetToken(request: Pick<Request, "headers">): string | null {
  return secret(request, "fleet");
}

/** The operator token for this proved request, or null if unset. */
export function getOperatorToken(request: Pick<Request, "headers">): string | null {
  return secret(request, "operator");
}

/** The host node's control token for this proved request, or null if unset. */
export function getNodeToken(request: Pick<Request, "headers">): string | null {
  return secret(request, "node");
}

/** The operator's own playground JWT for this proved request, or null if unset. */
export function getPlaygroundJwt(request: Pick<Request, "headers">): string | null {
  return secret(request, "playground");
}

/**
 * Headers authenticating this proved request's proxy call to the Scheduler: the
 * fleet token, and the operator token too when `operator` is set (D11's dashboard
 * reads). Merged over `extra`.
 */
export function schedulerHeaders(
  request: Pick<Request, "headers">,
  { operator, extra = {} }: { operator: boolean; extra?: Record<string, string> }
): Record<string, string> {
  const headers: Record<string, string> = { ...extra };
  const fleet = getFleetToken(request);
  if (fleet) headers["X-Network-Auth-Token"] = fleet;
  if (operator) {
    const operatorToken = getOperatorToken(request);
    if (operatorToken) headers["X-Operator-Token"] = operatorToken;
  }
  return headers;
}

/** Headers for this proved request's call to the host Node, merged over `extra`. */
export function nodeHeaders(
  request: Pick<Request, "headers">,
  extra: Record<string, string> = {}
): Record<string, string> {
  const headers: Record<string, string> = { ...extra };
  const token = getNodeToken(request);
  if (token) headers["X-Network-Auth-Token"] = token;
  return headers;
}

/**
 * Explains a 401 from the Node in terms the operator can act on, or null for any
 * other status. Here because it names the variables.
 */
export function nodeAuthHint(request: Pick<Request, "headers">, status: number): string | null {
  if (status !== 401) return null;
  return getNodeToken(request)
    ? `Node rejected the dashboard's credential. Confirm ${SECRET_ENV_NAMES.node} matches NODE_NETWORK_AUTH_TOKEN in Node/.env.`
    : `Node requires a credential. Set ${SECRET_ENV_NAMES.node} for the dashboard to the NODE_NETWORK_AUTH_TOKEN value in Node/.env.`;
}

/** What the chat route tells a caller who brought no token, on the operator's machine. */
export const PLAYGROUND_SETUP_HINT =
  "Missing Authorization header. Supply a Bearer RS256 JWT in the playground's token field. " +
  `On the operator's own machine the dashboard obtains one itself when ${SECRET_ENV_NAMES.operator} ` +
  "is configured; it never does so for a visitor from another machine.";
