import { NextResponse } from "next/server";

import { refuseWithoutSocketProof } from "@/lib/socket-proof-gate";

import { nodeAuthHint, nodeHeaders, nodeUrl } from "@/lib/node-api";

export async function POST(request: Request) {
  // D18, second layer: the middleware already checked, and this route checks again
  // before it reads any credential. See @/lib/socket-proof-gate.
  const refused = refuseWithoutSocketProof(request);
  if (refused) return refused;
  try {
    const body = await request.json();
    const upstreamUrl = `${nodeUrl()}/api/v1/node/control`;

    const response = await fetch(upstreamUrl, {
      method: "POST",
      headers: nodeHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify(body),
      cache: "no-store",
    });

    const hint = nodeAuthHint(response.status);
    if (hint) {
      return NextResponse.json({ detail: hint }, { status: 401 });
    }

    const data = await response.json();
    return NextResponse.json(data, { status: response.status });
  } catch (error: unknown) {
    return NextResponse.json(
      { detail: error instanceof Error ? error.message : "Node control proxy error" },
      { status: 502 }
    );
  }
}
