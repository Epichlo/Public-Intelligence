/**
 * What the host dashboard decides from an answer, outside React so it is tested.
 *
 * The telemetry poll (`app/dashboard/page.tsx`) and the start/stop button
 * (`components/node-control-toggle.tsx`) call these. Effects and click handlers
 * do not run under the render tests (F16); these do, against real Responses.
 * See specs/dashboard-effects-decide-in-tested-code.md.
 */

export type NodeStatus = "running" | "stopped" | "unreachable";

async function jsonOrNull(response: Response): Promise<unknown> {
  try {
    return await response.json();
  } catch {
    return null;
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** One poll of `/api/node/telemetry`: the frame to show, and the node's state. */
export async function readTelemetry(
  response: Response
): Promise<{ frame: Record<string, unknown> | null; status: NodeStatus }> {
  const data = response.ok ? await jsonOrNull(response) : null;
  if (!isRecord(data)) return { frame: null, status: "unreachable" };
  const status =
    data.status === "ready" || data.status === "running"
      ? "running"
      : data.status === "stopped"
        ? "stopped"
        : "unreachable";
  return { frame: data, status };
}

/** The answer to a start/stop POST: the state the node reported, or why there is none. */
export async function readControlResult(
  response: Response
): Promise<{ status: "running" | "stopped" } | { error: string }> {
  const data = await jsonOrNull(response);
  if (!response.ok) {
    const detail = isRecord(data) && typeof data.detail === "string" ? data.detail : null;
    return { error: detail || `Node control call failed (${response.status})` };
  }
  if (!isRecord(data) || typeof data.runtime_running !== "boolean") {
    // It used to read a missing field as "stopped": a claim nothing made.
    return { error: "The node's answer did not say whether its runtime is running." };
  }
  return { status: data.runtime_running ? "running" : "stopped" };
}
