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
    const upstreamUrl = `${nodeUrl()}/api/v1/sandbox/logs/stream`;

    const upstreamRes = await fetch(upstreamUrl, {
      headers: nodeHeaders(request),
      cache: "no-store",
    });

    if (!upstreamRes.ok || !upstreamRes.body) {
      const hint = nodeAuthHint(request, upstreamRes.status);
      const errText = hint ?? (await upstreamRes.text());
      return NextResponse.json(
        { detail: errText || "Sandbox log stream failed" },
        { status: upstreamRes.status }
      );
    }

    return new Response(upstreamRes.body, {
      headers: {
        "Content-Type": "text/event-stream",
        "Cache-Control": "no-cache",
        "Connection": "keep-alive",
      },
    });
  } catch (error: unknown) {
    const refusal = refusalForNoSocketProof(error, request);
    if (refusal) return refusal;
    return NextResponse.json(
      { detail: error instanceof Error ? error.message : "Sandbox log stream proxy error" },
      { status: 502 }
    );
  }
}
