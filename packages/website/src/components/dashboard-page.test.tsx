/**
 * The rest of the host dashboard, rendered (walkthrough step 5, ROADMAP 4.1).
 *
 * The "Contributed" panel had a render test and nothing else on the page did: the
 * gauges, the start/stop control and the log viewer were unrendered by any test.
 * Rendering them found cards that stated things no code had measured, in the
 * colour of a passing check: "SHA-256 VERIFIED", "Dampener Active", gossip
 * scouting "ENABLED", "Zenoh / SharedMem IPC", isolation "Active". Every one was
 * a string literal. This file renders each part with `react-dom/server` and holds
 * both halves: what was measured is shown, and nothing unmeasured is asserted.
 *
 * It does not run effects, so polling, the control POST and the log stream are
 * not exercised, and nothing here is a browser.
 * See specs/dashboard-page-is-rendered-in-a-test.md.
 */
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({ usePathname: () => "/dashboard" }));

import DashboardPage from "@/app/dashboard/page";
import { NodeControlToggle } from "./node-control-toggle";
import { SandboxLogViewer } from "./sandbox-log-viewer";
import { TelemetryGauges, type TelemetryData } from "./telemetry-gauge";

const GB = 1024 * 1024 * 1024;

const frame = (over: Partial<TelemetryData> = {}): TelemetryData => ({
  node_id: "node-1",
  cpu_utilization: 42,
  ram_used_bytes: 8 * GB,
  ram_total_bytes: 32 * GB,
  vram_used_bytes: 6 * GB,
  vram_total_bytes: 24 * GB,
  wan_connected: true,
  status: "ready",
  last_updated: new Date().toISOString(),
  telemetry_count: 3,
  ...over,
});

const gauges = (over: Partial<TelemetryData> = {}) =>
  renderToStaticMarkup(createElement(TelemetryGauges, { telemetry: frame(over) }));

/** Text only, tags and React's comment separators removed. */
const text = (html: string) =>
  html
    .replace(/<!-- -->/g, "")
    .replace(/<[^>]+>/g, " ")
    .replace(/\s+/g, " ");

// Each of these was on the page as a literal, whatever the node was doing.
const UNMEASURED = [
  /VERIFIED/,
  /Dampener Active/,
  /ENABLED/,
  /SharedMem/,
  /Sliding Window/,
  /Isolation: Active/,
];

describe("TelemetryGauges", () => {
  it("shows the figures the frame carried", () => {
    const shown = text(gauges());

    expect(shown).toContain("42.0%");
    expect(shown).toContain("8.00 GB / 32.00 GB");
    expect(shown).toContain("25.0% Used");
    expect(shown).toContain("6.00 GB / 24.00 GB");
    expect(shown).toContain("Connected (P2P Mesh)");
    expect(shown).toContain("3 frames");
  });

  it("counts the frames it received, and says none when it has none", () => {
    // It read `telemetry_count || 1`: a page that had counted nothing said "1 frames".
    expect(text(gauges({ telemetry_count: undefined }))).toContain("0 frames");
    expect(text(gauges({ telemetry_count: 0 }))).toContain("0 frames");
    expect(text(gauges({ telemetry_count: 1 }))).toContain("1 frame ");
    expect(text(gauges({ telemetry_count: 1 }))).not.toContain("1 frames");
  });

  it("shows a node with no GPU as having none, not as an empty one", () => {
    const shown = text(gauges({ vram_total_bytes: 0, vram_used_bytes: 0 }));

    expect(shown).toContain("N/A / N/A");
    expect(shown).toContain("Shared CPU RAM");
    expect(shown).not.toContain("0.00 GB / 0.00 GB");
  });

  it("reports a node that is off the mesh as off it", () => {
    expect(text(gauges({ wan_connected: false }))).toContain("Disconnected / Direct");
  });

  it("clamps a utilisation outside 0-100 instead of drawing it", () => {
    expect(text(gauges({ cpu_utilization: 250 }))).toContain("100.0%");
    expect(text(gauges({ cpu_utilization: -5 }))).toContain("0.0%");
  });

  it.each(UNMEASURED)("does not assert %s, which nothing measured", (claim) => {
    expect(text(gauges())).not.toMatch(claim);
    expect(text(gauges({ last_updated: undefined, wan_connected: false }))).not.toMatch(claim);
  });

  it("says this page verified nothing about the telemetry envelope", () => {
    expect(text(gauges())).toContain("Checked by this page: no");
  });

  it("with no frame time, claims neither health nor a fresh envelope", () => {
    const shown = text(gauges({ last_updated: undefined }));

    expect(shown).toContain("Awaiting First Frame");
    expect(shown).toContain("No Frames Yet");
    expect(shown).not.toMatch(/Healthy/);
  });
});

describe("NodeControlToggle", () => {
  const toggle = (status: "running" | "stopped" | "unreachable", nodeId?: string) =>
    renderToStaticMarkup(createElement(NodeControlToggle, { status, nodeId }));

  it("offers to stop a running node and names it", () => {
    const html = toggle("running", "node-1");

    expect(text(html)).toContain("ACTIVE RUNTIME");
    expect(text(html)).toContain("Stop Host Node");
    expect(text(html)).toContain("Node ID: node-1");
    expect(html).not.toMatch(/<button[^>]*\sdisabled=""/);
  });

  it("offers to start a stopped node", () => {
    const html = toggle("stopped");

    expect(text(html)).toContain("STOPPED");
    expect(text(html)).toContain("Start Host Node");
    expect(text(html)).not.toContain("Node ID");
  });

  it("disables the control when the node cannot be reached, and does not call it stopped", () => {
    const html = toggle("unreachable");

    expect(text(html)).toContain("UNREACHABLE");
    expect(text(html)).not.toContain("STOPPED");
    expect(html).toMatch(/<button[^>]*\sdisabled=""/);
  });
});

describe("SandboxLogViewer", () => {
  const html = renderToStaticMarkup(createElement(SandboxLogViewer));

  it("starts with no log lines and does not call the stream live", () => {
    expect(text(html)).toContain("Waiting for sandbox container execution events...");
    expect(text(html)).not.toContain("LIVE STREAM");
  });

  it.each(UNMEASURED)("does not assert %s", (claim) => {
    expect(text(html)).not.toMatch(claim);
  });
});

describe("DashboardPage, before anything has been read", () => {
  const html = renderToStaticMarkup(createElement(DashboardPage));
  const shown = text(html);

  it("shows no gauge and no hardware figure", () => {
    expect(shown).toContain("No telemetry received yet.");
    expect(shown).toContain("Waiting for the first telemetry frame");
    expect(shown).not.toContain("CPU Utilization");
    expect(shown).not.toMatch(/\d GB/);
  });

  it("shows the node as stopped with no id, and the contribution as loading", () => {
    expect(shown).toContain("STOPPED");
    expect(shown).not.toContain("Node ID");
    expect(shown).toContain("Loading");
    expect(shown).toContain("Fetching metrics...");
  });

  it.each(UNMEASURED)("does not assert %s", (claim) => {
    expect(shown).not.toMatch(claim);
  });

  it("does not promise to verify encryption", () => {
    expect(shown).not.toMatch(/verify AEAD/i);
  });
});
