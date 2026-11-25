/**
 * Where the dashboard's server-side proxies find the host Node.
 *
 * Non-secret config only. The Node's control token, and the headers and 401 hint
 * that use it, live in `@/lib/credentials.server` with every other secret: a getter
 * there takes the request and checks its socket proof before it reads anything
 * (D18 item 6).
 */

/** Base URL of the local host node, without a trailing slash. */
export function nodeUrl(): string {
  return (process.env.NODE_URL ?? "http://localhost:8080").replace(/\/$/, "");
}
