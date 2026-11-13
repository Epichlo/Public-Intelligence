import { NextResponse } from "next/server";

import { nodeAuthHint, nodeHeaders, nodeUrl } from "@/lib/node-api";

/**
 * What this host's machine served and contributed (decision D15).
 *
 * Asks the local node, which asks the Scheduler with the node's own credential.
 * The Scheduler's usage routes need the operator token (D11), which a host does
 * not hold, so the panel that read them said "not authorised" on every host. This
 * route sends the node's control token and nothing else: no Scheduler secret is
 * read here, on purpose.
 */
export async function GET() {
  try {
    const response = await fetch(`${nodeUrl()}/api/v1/node/contribution`, {
      headers: nodeHeaders(),
      cache: "no-store",
      signal: AbortSignal.timeout(8000),
    });

    if (!response.ok) {
      const hint = nodeAuthHint(response.status);
      let detail = hint;
      if (!detail) {
        const text = await response.text();
        try {
          const parsed: unknown = JSON.parse(text);
          const inner = (parsed as { detail?: unknown } | null)?.detail;
          detail = typeof inner === "string" ? inner : text;
        } catch {
          detail = text;
        }
      }
      return NextResponse.json({ detail }, { status: response.status });
    }

    return NextResponse.json(await response.json());
  } catch (error: unknown) {
    return NextResponse.json(
      { detail: error instanceof Error ? error.message : "Node contribution fetch error" },
      { status: 502 }
    );
  }
}
