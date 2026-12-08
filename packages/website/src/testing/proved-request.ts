/**
 * Test support: a request as server.mjs hands it on from the operator's own
 * loopback browser -- stamped with this process's socket proof, Host loopback.
 *
 * Every credentialed route checks the proof itself (D18, second layer), so a test
 * that calls a handler directly must arrive the way a real request would. Tests
 * about the refusal build their request without this; see
 * src/app/api/routes-refuse-without-proof.test.ts.
 */
import { PROOF_HEADER, PROOF_SLOT, installSocketProof } from "@/lib/dashboard-exposure.mjs";

export function provedRequest(url = "http://localhost:3000/api", init: RequestInit = {}): Request {
  const proof = installSocketProof();
  const headers = new Headers(init.headers);
  headers.set("host", "localhost:3000");
  headers.set(PROOF_HEADER, proof);
  return new Request(url, { ...init, headers });
}

/** Withdraw the secret, as if server.mjs were not running. Call from afterEach. */
export function withdrawProof(): void {
  delete (globalThis as Record<symbol, unknown>)[PROOF_SLOT];
}
