import { NextResponse } from "next/server";

import { PLAYGROUND_MAX_TOKENS } from "@/app/api/chat/completions/route";
import { PLAYGROUND_SETUP_HINT, schedulerHeaders } from "@/lib/credentials.server";
import {
  PlaygroundIssuanceError,
  forgetPlaygroundCredential,
  playgroundCredential,
} from "@/lib/playground-credential";
import {
  refusalForNoSocketProof,
  refuseWithoutSocketProof,
  socketProofHolds,
} from "@/lib/socket-proof-gate";

const schedulerUrl = () => (process.env.SCHEDULER_URL ?? "http://localhost:8000").replace(/\/$/, "");
const nodeUrl = () => process.env.NODE_URL?.replace(/\/$/, "") ?? null;

async function fetchJson(url: string, headers: HeadersInit = {}) {
  const response = await fetch(url, {
    headers,
    cache: "no-store",
    signal: AbortSignal.timeout(5000),
  });

  if (!response.ok) {
    throw new Error(`Request failed with status ${response.status}`);
  }

  return response.json();
}

export async function GET(request: Request) {
  // D18, second layer: the middleware already checked, and this route refuses
  // again here. The credential getters check the proof a third time themselves.
  const refused = refuseWithoutSocketProof(request);
  if (refused) return refused;
  // Decision D11: `/status` needs the operator's token as well. Not sent on the
  // POST below, which is not a dashboard read. A getter that refuses (no proof)
  // is the same 403 as the early return, not an unhandled 500.
  let headers: Record<string, string>;
  try {
    headers = schedulerHeaders(request, { operator: true });
  } catch (error: unknown) {
    const refusal = refusalForNoSocketProof(error, request);
    if (refusal) return refusal;
    throw error;
  }

  const [scheduler, node] = await Promise.all([
    fetchJson(`${schedulerUrl()}/status`, headers).catch((error: unknown) => ({
      status: "unreachable",
      error: error instanceof Error ? error.message : "Scheduler unavailable",
    })),
    nodeUrl()
      ? fetchJson(`${nodeUrl()}/health/ready`).catch((error: unknown) => ({
          status: "unreachable",
          error: error instanceof Error ? error.message : "Node unavailable",
        }))
      : Promise.resolve({ status: "not_configured" }),
  ]);

  return NextResponse.json({
    checked_at: new Date().toISOString(),
    scheduler,
    node,
    node_configured: Boolean(nodeUrl()),
  });
}

/**
 * The inference probe. Decision D20: it goes through `/v1/chat/completions` as a
 * requester -- tenant-scoped, rate-limited and metered like any other request --
 * because the Scheduler's `/infer`, which took the fleet token, is gone. The
 * credential follows the chat proxy's rule: the caller's own Authorization header,
 * else the playground credential of D17 (only for a request with the socket proof
 * of D18), else 401. Never the fleet token.
 */
export async function POST(request: Request) {
  // D18, second layer: the middleware already checked, and this route refuses
  // again here. The credential getters check the proof a third time themselves.
  const refused = refuseWithoutSocketProof(request);
  if (refused) return refused;
  try {
    const { model, prompt } = await request.json();
    // The caller's own requester token wins, as in the chat proxy. Otherwise the
    // playground credential (D17): the operator's own JWT, else one minted with the
    // operator token -- all through credentials.server, whose getters check this
    // request's proof again and throw NoSocketProof without it. No fallback after
    // that: never the fleet token, which the gateway would not accept anyway.
    const authHeader = request.headers.get("authorization");
    let authorization = authHeader;
    let fallbackSent: string | null = null;
    if (!authorization) {
      let fallback: string | null;
      try {
        fallback = await playgroundCredential(request);
      } catch (error: unknown) {
        if (!(error instanceof PlaygroundIssuanceError)) throw error;
        return NextResponse.json(
          { detail: `Could not obtain the playground credential: ${error.message}.` },
          { status: 502 },
        );
      }
      if (!fallback) {
        return NextResponse.json(
          { detail: `The inference probe needs a requester credential. ${PLAYGROUND_SETUP_HINT}` },
          { status: 401 },
        );
      }
      authorization = `Bearer ${fallback}`;
      fallbackSent = fallback;
    }
    const response = await fetch(`${schedulerUrl()}/v1/chat/completions`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Authorization: authorization },
      // Under the server-side identity the probe is capped like the playground (D17).
      body: JSON.stringify({
        model,
        messages: [{ role: "user", content: prompt }],
        stream: false,
        ...(fallbackSent ? { max_tokens: PLAYGROUND_MAX_TOKENS } : {}),
      }),
      cache: "no-store",
      signal: AbortSignal.timeout(60000),
    });
    // A refused server-side credential is dropped so the next call mints afresh,
    // as the chat proxy does; asked again under the proof, like every use of it.
    if (fallbackSent && response.status === 401 && socketProofHolds(request)) {
      forgetPlaygroundCredential(fallbackSent);
    }
    const body = await response.json();
    if (!response.ok) return NextResponse.json(body, { status: response.status });
    return NextResponse.json({
      result: { model: body.model, response: body.choices?.[0]?.message?.content ?? "" },
    });
  } catch (error: unknown) {
    const refusal = refusalForNoSocketProof(error, request);
    if (refusal) return refusal;
    return NextResponse.json(
      { error: error instanceof Error ? error.message : "Inference request failed" },
      { status: 502 },
    );
  }
}
