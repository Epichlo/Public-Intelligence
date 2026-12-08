/**
 * The credential module's getters fail closed (D18 item 6, the capability design).
 *
 * A route that dropped its `refuseWithoutSocketProof` early return would still get
 * nothing: every getter checks the request's proof itself and throws without one.
 */
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { PROOF_HEADER, installSocketProof } from "@/lib/dashboard-exposure.mjs";
import { provedRequest, withdrawProof } from "@/testing/proved-request";

import {
  NoSocketProof,
  SECRET_ENV_NAMES,
  getFleetToken,
  getNodeToken,
  getOperatorToken,
  getPlaygroundJwt,
  nodeAuthHint,
  nodeHeaders,
  schedulerHeaders,
} from "./credentials.server";

const VALUES: Record<keyof typeof SECRET_ENV_NAMES, string> = {
  fleet: "FLEET-SECRET-cap",
  operator: "OPERATOR-SECRET-cap",
  node: "NODE-SECRET-cap",
  playground: "PLAYGROUND-SECRET-cap",
};

type Getter = (request: Request) => unknown;

const GETTERS: Array<[string, Getter]> = [
  ["getFleetToken", getFleetToken],
  ["getOperatorToken", getOperatorToken],
  ["getNodeToken", getNodeToken],
  ["getPlaygroundJwt", getPlaygroundJwt],
  ["schedulerHeaders", (r) => schedulerHeaders(r, { operator: true })],
  ["nodeHeaders", (r) => nodeHeaders(r)],
  ["nodeAuthHint", (r) => nodeAuthHint(r, 401)],
];

beforeEach(() => {
  for (const [role, name] of Object.entries(SECRET_ENV_NAMES)) {
    process.env[name] = VALUES[role as keyof typeof VALUES];
  }
});

afterEach(() => {
  withdrawProof();
  for (const name of Object.values(SECRET_ENV_NAMES)) delete process.env[name];
  delete process.env.DASHBOARD_ALLOW_REMOTE;
});

const UNPROVED: Array<[string, () => Request]> = [
  ["no server.mjs, no header", () => new Request("http://localhost:3000/api", { headers: { host: "localhost:3000" } })],
  [
    "a guessed proof",
    () => {
      installSocketProof();
      return new Request("http://localhost:3000/api", { headers: { host: "localhost:3000", [PROOF_HEADER]: "guess" } });
    },
  ],
  [
    "a valid proof in remote mode",
    () => {
      const request = provedRequest();
      process.env.DASHBOARD_ALLOW_REMOTE = "1";
      return request;
    },
  ],
  [
    "a valid proof from a cross-site page",
    () => {
      const proof = installSocketProof();
      return new Request("http://localhost:3000/api", {
        headers: { host: "localhost:3000", origin: "https://evil.example", [PROOF_HEADER]: proof },
      });
    },
  ],
];

describe.each(GETTERS)("%s", (_name, getter) => {
  it.each(UNPROVED)("throws NoSocketProof for %s, and the error names no secret", (_case, arrange) => {
    let caught: unknown;
    try {
      getter(arrange());
    } catch (error) {
      caught = error;
    }
    expect(caught).toBeInstanceOf(NoSocketProof);
    expect(String((caught as Error).message)).not.toMatch(/SECRET-cap/);
  });
});

describe("with a valid proof", () => {
  it("each getter returns its own secret", () => {
    const request = provedRequest();
    expect(getFleetToken(request)).toBe(VALUES.fleet);
    expect(getOperatorToken(request)).toBe(VALUES.operator);
    expect(getNodeToken(request)).toBe(VALUES.node);
    expect(getPlaygroundJwt(request)).toBe(VALUES.playground);
  });

  it("builds the proxies' headers", () => {
    const request = provedRequest();
    expect(schedulerHeaders(request, { operator: true })).toEqual({
      "X-Network-Auth-Token": VALUES.fleet,
      "X-Operator-Token": VALUES.operator,
    });
    expect(schedulerHeaders(request, { operator: false, extra: { "Content-Type": "application/json" } })).toEqual({
      "Content-Type": "application/json",
      "X-Network-Auth-Token": VALUES.fleet,
    });
    expect(nodeHeaders(request, { a: "b" })).toEqual({ a: "b", "X-Network-Auth-Token": VALUES.node });
  });

  it("an unset secret is null and adds no header", () => {
    delete process.env[SECRET_ENV_NAMES.operator];
    const request = provedRequest();
    expect(getOperatorToken(request)).toBeNull();
    expect(schedulerHeaders(request, { operator: true })).toEqual({ "X-Network-Auth-Token": VALUES.fleet });
  });

  it("the 401 hint names the variable to set, never its value", () => {
    const request = provedRequest();
    expect(nodeAuthHint(request, 401)).toContain(SECRET_ENV_NAMES.node);
    expect(nodeAuthHint(request, 401)).not.toContain(VALUES.node);
    expect(nodeAuthHint(request, 500)).toBeNull();
  });
});
