import { NextResponse } from "next/server";

import { refusalForNoSocketProof, refuseWithoutSocketProof } from "@/lib/socket-proof-gate";

import { nodeAuthHint, nodeHeaders } from "@/lib/credentials.server";
import { nodeUrl } from "@/lib/node-api";

export async function GET(request: Request) {
  // D18, second layer: the middleware already checked, and this route refuses
  // again here. The credential getters check the proof a third time themselves.
  const refused = refuseWithoutSocketProof(request);
  if (refused) return refused;
  try {
    const upstreamUrl = `${nodeUrl()}/api/v1/node/telemetry`;

    const response = await fetch(upstreamUrl, {
      headers: nodeHeaders(request),
      cache: "no-store",
      signal: AbortSignal.timeout(5000),
    });

    if (!response.ok) {
      const hint = nodeAuthHint(request, response.status);
      const errText = hint ?? (await response.text());
      return NextResponse.json({ detail: errText }, { status: response.status });
    }

    const data = await response.json();
    return NextResponse.json(data);
  } catch (error: unknown) {
    const refusal = refusalForNoSocketProof(error, request);
    if (refusal) return refusal;
    return NextResponse.json(
      {
        node_id: "unknown",
        cpu_utilization: 0,
        ram_used_bytes: 0,
        ram_total_bytes: 0,
        gpu_utilization: 0,
        vram_used_bytes: 0,
        vram_total_bytes: 0,
        wan_connected: false,
        status: "unreachable",
        error: error instanceof Error ? error.message : "Node telemetry proxy error",
      },
      { status: 502 }
    );
  }
}
