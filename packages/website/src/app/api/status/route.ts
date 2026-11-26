import { NextResponse } from "next/server";

import { schedulerHeaders } from "@/lib/credentials.server";
import { refusalForNoSocketProof, refuseWithoutSocketProof } from "@/lib/socket-proof-gate";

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

export async function POST(request: Request) {
  // D18, second layer: the middleware already checked, and this route refuses
  // again here. The credential getters check the proof a third time themselves.
  const refused = refuseWithoutSocketProof(request);
  if (refused) return refused;
  try {
    const headers = schedulerHeaders(request, { operator: false, extra: { "Content-Type": "application/json" } });
    const payload = await request.json();
    const response = await fetch(`${schedulerUrl()}/infer`, {
      method: "POST",
      headers,
      body: JSON.stringify(payload),
      cache: "no-store",
      signal: AbortSignal.timeout(60000),
    });
    const body = await response.json();
    return NextResponse.json(body, { status: response.status });
  } catch (error: unknown) {
    const refusal = refusalForNoSocketProof(error, request);
    if (refusal) return refusal;
    return NextResponse.json(
      { error: error instanceof Error ? error.message : "Inference request failed" },
      { status: 502 },
    );
  }
}
