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
    const upstreamUrl = `${schedulerUrl}/nodes/telemetry`;

    // `/nodes/telemetry` requires the network token as of ROADMAP 2.6 -- it returns
    // live decrypted metrics for every node, and answered anyone who asked. This
    // proxy is server-side, so the token never reaches the browser. `api/status`
    // already did this; this route is the one that never got it.
    // See specs/authenticate-the-read-surface.md.
    // Decision D11: dashboard reads need the operator's token as well. Both come
    // from @/lib/credentials.server, for this proved request only.
    const headers = schedulerHeaders(request, { operator: true });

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
      { detail: error instanceof Error ? error.message : "All telemetry fetch error" },
      { status: 502 }
    );
  }
}
