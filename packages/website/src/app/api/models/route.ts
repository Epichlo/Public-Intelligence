import { NextResponse } from "next/server";

import { schedulerHeaders } from "@/lib/credentials.server";
import { refusalForNoSocketProof, refuseWithoutSocketProof } from "@/lib/socket-proof-gate";

export async function GET(request: Request) {
  // D18, second layer: the middleware already checked, and this route refuses
  // again here. The credential getters check the proof a third time themselves.
  const refused = refuseWithoutSocketProof(request);
  if (refused) return refused;
  try {
    const schedulerUrl = (process.env.SCHEDULER_URL ?? "http://localhost:8000").replace(/\/$/, "");
    const upstreamUrl = `${schedulerUrl}/v1/models`;

    // `/v1/models` sits behind the same Scheduler credential as every other read
    // this dashboard proxies, but this route forwarded no auth header -- the only
    // one that didn't. With the fleet token configured, telemetry,
    // usage and status all authenticated while models 401'd, and
    // model-selector.tsx swallowed the rejection and showed hardcoded guesses
    // instead of the fleet's real catalogue.
    const headers = schedulerHeaders(request, { operator: false });

    const response = await fetch(upstreamUrl, {
      cache: "no-store",
      headers,
      signal: AbortSignal.timeout(5000),
    });

    if (!response.ok) {
      const errText = await response.text();
      return NextResponse.json({ detail: errText }, { status: response.status });
    }

    const data = await response.json();
    return NextResponse.json(data);
  } catch (error: unknown) {
    const refusal = refusalForNoSocketProof(error, request);
    if (refusal) return refusal;
    return NextResponse.json(
      { detail: error instanceof Error ? error.message : "Models fetch error", data: [] },
      { status: 502 }
    );
  }
}
