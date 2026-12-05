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
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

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

/**
 * The verifier's FAIL on 78a2d7f: four more constants survived that commit.
 *
 * The dashboard reads the LOCAL node's `/api/v1/node/telemetry` over plain HTTP
 * JSON and stamps `last_updated` itself at fetch time. It verifies no AEAD
 * envelope, it never sees the Scheduler's eviction setting (90s by default,
 * `node_stale_after_seconds`, not 15s), it receives nothing about a herd
 * dampener, and `wan_connected: false` means there is no Zenoh session. So
 * "AES-256-GCM", "15.0s Max Idle", "Dampener Active", "Stale Evicted" and a
 * bare "Zenoh" beside "Disconnected / Direct" were all claims the page had not
 * measured.
 */
describe("TelemetryGauges claims only what it receives", () => {
  const NOW = Date.now();

  it("claims no encryption, eviction, dampener or transport when disconnected", () => {
    const html = renderToStaticMarkup(<TelemetryGauges telemetry={DISCONNECTED} />);
    for (const claim of [
      "AES-256-GCM",
      "AEAD",
      "Max Idle",
      "Evict",
      "Dampener",
      "Zenoh",
      "Valid",
      "Replay",
    ]) {
      expect(html).not.toContain(claim);
    }
  });

  it("does not call a stale local poll an eviction or an AEAD verdict", () => {
    const stale = { ...DISCONNECTED, last_updated: NOW - 40_000 };
    const html = renderToStaticMarkup(<TelemetryGauges telemetry={stale} />);
    for (const claim of ["Evict", "AEAD", "Replay", "AES-256-GCM"]) {
      expect(html).not.toContain(claim);
    }
    expect(html).toContain("Stale");
  });

  it("keeps no AEAD claim in the source either, where a render test cannot see it", () => {
    // A JSX comment never renders, so the tests above passed while the card was still
    // labelled "AEAD Encrypted Telemetry Card" in the source, beside markup that no
    // longer said so. The next edit to that card would have started from the claim.
    const source = readFileSync(fileURLToPath(new URL("./telemetry-gauge.tsx", import.meta.url)), "utf8");
    // The module docstring may say what is NOT checked ("Nothing here checks an AEAD
    // ..."); what it may not do is name the card as encrypted.
    expect(source).not.toMatch(/AEAD[- ]Encrypted|AES-256-GCM/i);
  });

  it("names the transport only when the node reports a live Zenoh session", () => {
    const connected = { ...DISCONNECTED, wan_connected: true, last_updated: NOW };
    const html = renderToStaticMarkup(<TelemetryGauges telemetry={connected} />);
    expect(html).toContain("Zenoh");
  });
});
