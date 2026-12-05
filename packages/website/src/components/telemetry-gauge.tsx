"use client";

import { useEffect, useState } from "react";

/** "N frames" for what this page counted; absent or invalid is 0. */
export function frameCount(count: number | undefined): string {
  const n = typeof count === "number" && Number.isFinite(count) && count > 0 ? Math.floor(count) : 0;
  return `${n} ${n === 1 ? "frame" : "frames"}`;
}

export interface TelemetryData {
  node_id: string;
  cpu_utilization: number;
  ram_used_bytes: number;
  ram_total_bytes: number;
  gpu_utilization?: number;
  vram_used_bytes: number;
  vram_total_bytes: number;
  wan_connected: boolean;
  status: string;
  last_updated?: string | number;
  telemetry_count?: number;
}

interface TelemetryGaugesProps {
  telemetry: TelemetryData;
}

function formatBytesToGB(bytes: number): string {
  if (!bytes || bytes <= 0) return "0.00 GB";
  return (bytes / (1024 * 1024 * 1024)).toFixed(2) + " GB";
}

function getProgressColor(percentage: number): string {
  if (percentage >= 90) return "bg-red-500";
  if (percentage >= 70) return "bg-amber-400";
  return "bg-emerald-400";
}

export interface HeartbeatView {
  hasFrame: boolean;
  label: string;
  badgeClass: string;
  deltaLabel: string;
  aeadLabel: string;
  aeadVerified: boolean;
}

/**
 * Heartbeat and feed freshness, derived only from a frame that actually arrived.
 *
 * A missing (or unparseable) `last_updated` used to fall through as "arrived
 * just now", rendering an unreachable node as Healthy with its telemetry
 * claimed as signature-verified. No frame means no health and no verification:
 * both cards say so instead.
 *
 * `last_updated` is stamped by the dashboard when its poll of the local node's
 * plain-HTTP `/api/v1/node/telemetry` succeeds. Nothing here checks an AEAD
 * envelope or knows the Scheduler's eviction setting (default 90s), so the
 * labels name poll age only. `aeadVerified` / `aeadLabel` keep their names to
 * keep this edit line-local; they mean "last poll within 30s".
 */
export function heartbeatView(
  lastUpdated: string | number | undefined,
  now: number
): HeartbeatView {
  const parsed =
    typeof lastUpdated === "number" || typeof lastUpdated === "string"
      ? new Date(lastUpdated).getTime()
      : Number.NaN;

  if (!Number.isFinite(parsed)) {
    return {
      hasFrame: false,
      label: "Awaiting First Frame",
      badgeClass: "text-zinc-400 border-zinc-700 bg-zinc-900",
      deltaLabel: "—",
      aeadLabel: "No Frames Yet",
      aeadVerified: false,
    };
  }

  const deltaSec = Math.max(0, (now - parsed) / 1000);
  const aeadVerified = deltaSec <= 30;

  let label = "Healthy";
  let badgeClass = "text-emerald-400 border-emerald-500/30 bg-emerald-950/40";
  if (deltaSec > 15) {
    label = "Stale (>15s)";
    badgeClass = "text-red-400 border-red-500/30 bg-red-950/40";
  } else if (deltaSec > 5) {
    label = "Lagging (<15s)";
    badgeClass = "text-amber-400 border-amber-500/30 bg-amber-950/40";
  }

  return {
    hasFrame: true,
    label,
    badgeClass,
    deltaLabel: `${deltaSec.toFixed(1)} seconds`,
    aeadLabel: aeadVerified ? "Polled (<= 30.0s ago)" : "Stale (> 30.0s ago)",
    aeadVerified,
  };
}

export function TelemetryGauges({ telemetry }: TelemetryGaugesProps) {
  const [now, setNow] = useState(() => Date.now());

  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);

  const cpuPct = Math.min(100, Math.max(0, telemetry.cpu_utilization || 0));
  
  const ramTotal = telemetry.ram_total_bytes || 1;
  const ramUsed = telemetry.ram_used_bytes || 0;
  const ramPct = Math.min(100, Math.max(0, (ramUsed / ramTotal) * 100));

  const vramTotal = telemetry.vram_total_bytes || 1;
  const vramUsed = telemetry.vram_used_bytes || 0;
  const vramPct = Math.min(100, Math.max(0, (vramUsed / vramTotal) * 100));

  // Heartbeat status: derived from a real frame or honestly reported as absent.
  const heartbeat = heartbeatView(telemetry.last_updated, now);
  const aeadVerified = heartbeat.aeadVerified;

  return (
    <div className="space-y-6">
      {/* Primary Hardware Gauges */}
      <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
        {/* CPU Utilization */}
        <div className="rounded-xl border border-border/40 bg-card p-5 shadow-sm">
          <div className="flex items-center justify-between">
            <span className="text-xs font-medium uppercase tracking-wider text-muted-foreground">
              CPU Utilization
            </span>
            <span className="font-mono text-sm font-bold text-foreground">
              {cpuPct.toFixed(1)}%
            </span>
          </div>
          <div className="mt-3 h-2.5 w-full overflow-hidden rounded-full bg-zinc-900 border border-zinc-800">
            <div
              className={`h-full transition-all duration-500 ${getProgressColor(cpuPct)}`}
              style={{ width: `${cpuPct}%` }}
            />
          </div>
          <div className="mt-2 flex justify-between text-[11px] text-muted-foreground font-mono">
            <span>0%</span>
            <span>Host Load</span>
            <span>100%</span>
          </div>
        </div>

        {/* RAM Usage */}
        <div className="rounded-xl border border-border/40 bg-card p-5 shadow-sm">
          <div className="flex items-center justify-between">
            <span className="text-xs font-medium uppercase tracking-wider text-muted-foreground">
              RAM Memory
            </span>
            <span className="font-mono text-sm font-bold text-foreground">
              {formatBytesToGB(ramUsed)} / {formatBytesToGB(ramTotal)}
            </span>
          </div>
          <div className="mt-3 h-2.5 w-full overflow-hidden rounded-full bg-zinc-900 border border-zinc-800">
            <div
              className={`h-full transition-all duration-500 ${getProgressColor(ramPct)}`}
              style={{ width: `${ramPct}%` }}
            />
          </div>
          <div className="mt-2 flex justify-between text-[11px] text-muted-foreground font-mono">
            <span>{ramPct.toFixed(1)}% Used</span>
            <span>System Memory</span>
          </div>
        </div>

        {/* VRAM Usage */}
        <div className="rounded-xl border border-border/40 bg-card p-5 shadow-sm">
          <div className="flex items-center justify-between">
            <span className="text-xs font-medium uppercase tracking-wider text-muted-foreground">
              GPU VRAM Memory
            </span>
            <span className="font-mono text-sm font-bold text-foreground">
              {vramTotal > 1 ? formatBytesToGB(vramUsed) : "N/A"} /{" "}
              {vramTotal > 1 ? formatBytesToGB(vramTotal) : "N/A"}
            </span>
          </div>
          <div className="mt-3 h-2.5 w-full overflow-hidden rounded-full bg-zinc-900 border border-zinc-800">
            <div
              className={`h-full transition-all duration-500 ${getProgressColor(
                vramTotal > 1 ? vramPct : 0
              )}`}
              style={{ width: `${vramTotal > 1 ? vramPct : 0}%` }}
            />
          </div>
          <div className="mt-2 flex justify-between text-[11px] text-muted-foreground font-mono">
            <span>{vramTotal > 1 ? `${vramPct.toFixed(1)}% Used` : "Shared CPU RAM"}</span>
            <span>Accelerator Pool</span>
          </div>
        </div>
      </div>

      {/* Security, Health & Networking Cards */}
      <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
        {/* AEAD Encrypted Telemetry Card */}
        <div className="rounded-xl border border-border/40 bg-card p-5 shadow-sm">
          <div className="flex items-center justify-between">
            <span className="text-xs font-medium uppercase tracking-wider text-muted-foreground">
              Local Telemetry Feed
            </span>
          </div>
          <div className="mt-3 space-y-2 text-xs">
            <div className="flex justify-between font-mono">
              <span className="text-muted-foreground">Checked by this page:</span>
              <span className="text-foreground">no</span>
            </div>
            <div className="flex justify-between font-mono">
              <span className="text-muted-foreground">Last Poll:</span>
              <span className={aeadVerified ? "text-foreground" : "text-red-400"}>
                {heartbeat.aeadLabel}
              </span>
            </div>
            <div className="flex justify-between font-mono">
              <span className="text-muted-foreground">Payload Counter:</span>
              <span className="text-foreground">
                {/* Counted by this page; none counted is 0, never a made-up 1. */}
                {frameCount(telemetry.telemetry_count)}
              </span>
            </div>
          </div>
        </div>

        {/* Heartbeat Health Indicator */}
        <div className="rounded-xl border border-border/40 bg-card p-5 shadow-sm">
          <div className="flex items-center justify-between">
            <span className="text-xs font-medium uppercase tracking-wider text-muted-foreground">
              Heartbeat Vitality
            </span>
            <span className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-[11px] font-medium border ${heartbeat.badgeClass}`}>
              {heartbeat.label}
            </span>
          </div>
          <div className="mt-3 space-y-2 text-xs font-mono">
            <div className="flex justify-between">
              <span className="text-muted-foreground">Pulse Delta Δt:</span>
              <span className="text-foreground">{heartbeat.deltaLabel}</span>
            </div>
            <div className="flex justify-between">
              <span className="text-muted-foreground">Marked Stale After:</span>
              <span className="text-muted-foreground">15.0s without a poll</span>
            </div>
            <div className="flex justify-between">
              <span className="text-muted-foreground">Registered with Scheduler:</span>
              <span className="text-muted-foreground">not reported here</span>
            </div>
          </div>
        </div>

        {/* Global P2P WAN Connection State */}
        <div className="rounded-xl border border-border/40 bg-card p-5 shadow-sm">
          <div className="flex items-center justify-between">
            <span className="text-xs font-medium uppercase tracking-wider text-muted-foreground">
              Global P2P WAN Mesh
            </span>
            <span
              className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-[11px] font-medium border ${
                telemetry.wan_connected
                  ? "bg-emerald-950/60 text-emerald-400 border-emerald-500/30"
                  : "bg-zinc-900 text-zinc-400 border-zinc-700"
              }`}
            >
              {telemetry.wan_connected ? "Connected (P2P Mesh)" : "Disconnected / Direct"}
            </span>
          </div>
          <div className="mt-3 space-y-2 text-xs font-mono">
            <div className="flex justify-between">
              <span className="text-muted-foreground">Transport Protocol:</span>
              <span className="text-foreground">{telemetry.wan_connected ? "Zenoh" : "None"}</span>
            </div>
            <div className="flex justify-between">
              <span className="text-muted-foreground">Gossip Scouting:</span>
              <span className="text-muted-foreground">not reported here</span>
            </div>
            <div className="flex justify-between">
              <span className="text-muted-foreground">Flow Control:</span>
              <span className="text-muted-foreground">not reported here</span>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
