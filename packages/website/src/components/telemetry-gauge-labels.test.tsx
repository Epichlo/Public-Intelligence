/**
 * The status cards may only state what the telemetry carries.
 *
 * `heartbeatView` stopped claiming verification for a node with no frames, but the
 * card beside it kept rendering a constant "SHA-256 VERIFIED", and the mesh card
 * rendered "Gossip Scouting: ENABLED", "Zenoh / SharedMem IPC" and "Sliding Window
 * WAN" for every node. None of those comes from the telemetry: nothing in it says
 * whether gossip is on, and shared memory and the sliding-window transport are in
 * `experimental/`, cut from v1 (M-6e944eb999, M-89cc28d433). A constant dressed as a
 * reading is a claim the system has not checked.
 */
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { TelemetryGauges, type TelemetryData } from "./telemetry-gauge";

const DISCONNECTED: TelemetryData = {
  node_id: "n1",
  cpu_utilization: 0,
  ram_used_bytes: 0,
  ram_total_bytes: 0,
  vram_used_bytes: 0,
  vram_total_bytes: 0,
  wan_connected: false,
  status: "offline",
};

describe("TelemetryGauges", () => {
  it("renders no constant verification, transport or scouting claims", () => {
    const html = renderToStaticMarkup(<TelemetryGauges telemetry={DISCONNECTED} />);
    for (const constant of ["SHA-256 VERIFIED", "SharedMem", "ENABLED", "Sliding Window"]) {
      expect(html).not.toContain(constant);
    }
  });

  it("does not count a frame that never arrived", () => {
    // `telemetry_count || 1` showed "1 frames" for a node that had sent none.
    const html = renderToStaticMarkup(<TelemetryGauges telemetry={DISCONNECTED} />);
    expect(html).not.toContain("1 frames");
    expect(html).not.toContain("1<!-- --> frames");
  });

  it("still renders what the telemetry does carry", () => {
    const html = renderToStaticMarkup(<TelemetryGauges telemetry={DISCONNECTED} />);
    expect(html).toContain("Disconnected / Direct");
    expect(html).toContain("No Frames Yet");
  });
});
