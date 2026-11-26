import { NextResponse } from "next/server";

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

export async function GET() {
  const token = process.env.SCHEDULER_NETWORK_AUTH_TOKEN;
  const headers: Record<string, string> = {};
  if (token) headers["X-Network-Auth-Token"] = token;
  // Decision D11: `/status` needs the operator's token as well. Server-only env
  // (never NEXT_PUBLIC_*). Not sent on the POST below, which is not a dashboard read.
  const operatorToken = process.env.SCHEDULER_OPERATOR_TOKEN;
  if (operatorToken) headers["X-Operator-Token"] = operatorToken;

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
 * else SCHEDULER_PLAYGROUND_JWT, else 401. Never the fleet token.
 */
export async function POST(request: Request) {
  const authHeader = request.headers.get("authorization");
  const jwt = process.env.SCHEDULER_PLAYGROUND_JWT;
  const authorization = authHeader ?? (jwt ? `Bearer ${jwt}` : null);
  if (!authorization) {
    return NextResponse.json(
      {
        detail:
          "The inference probe needs a requester credential: configure " +
          "SCHEDULER_PLAYGROUND_JWT with a token from POST /v1/credentials.",
      },
      { status: 401 },
    );
  }

  try {
    const { model, prompt } = await request.json();
    const response = await fetch(`${schedulerUrl()}/v1/chat/completions`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Authorization: authorization },
      body: JSON.stringify({ model, messages: [{ role: "user", content: prompt }], stream: false }),
      cache: "no-store",
      signal: AbortSignal.timeout(60000),
    });
    const body = await response.json();
    if (!response.ok) return NextResponse.json(body, { status: response.status });
    return NextResponse.json({
      result: { model: body.model, response: body.choices?.[0]?.message?.content ?? "" },
    });
  } catch (error: unknown) {
    return NextResponse.json(
      { error: error instanceof Error ? error.message : "Inference request failed" },
      { status: 502 },
    );
  }
}
