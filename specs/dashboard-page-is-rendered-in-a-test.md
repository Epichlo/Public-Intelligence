# Spec: the rest of the host dashboard is rendered in a test, and asserts only what was measured

## What this does

The host dashboard's gauges, its start/stop control and its log viewer are now
rendered in a test, as the "Contributed" panel already was. Rendering them showed
that several cards stated things as fact that no code measures. Those lines now
say what is true, so a host looking at the page is not told a signature was
verified or a safeguard is active when the page never checked.

## Done looks like

- [x] `TelemetryGauges` rendered from a frame shows that frame's CPU, RAM, VRAM,
      mesh state and frame count; a node with no GPU shows `N/A`; out-of-range
      utilisation is clamped.
- [x] No part of the page contains `VERIFIED`, `Dampener Active`, `ENABLED`,
      `SharedMem`, `Sliding Window` or `Isolation: Active`. Each was a string
      literal shown whatever the node was doing. The envelope card says the page
      itself checked nothing.
- [x] `NodeControlToggle` rendered as running, stopped and unreachable shows the
      right label and action; unreachable disables the button and is not called
      stopped.
- [x] `SandboxLogViewer` first renders with no lines and not as a live stream.
- [x] `DashboardPage` first renders with no gauge and no hardware figure, the
      node as stopped, and the contribution as loading; its introduction no
      longer says it verifies encryption.

All in `packages/website/src/components/dashboard-page.test.tsx`.

## Out of scope

- **Effects.** `react-dom/server` does not run them, so the 2.5 s telemetry poll,
  the control POST, the log `EventSource`, and every state after the first render
  are not exercised. No jsdom is added.
- **A browser.** Layout, colour, and whether the page works when clicked are
  UNVERIFIED.
- `heartbeatView`'s `aeadVerified` field. It means "the last frame this page
  fetched is under 30 s old" and is still shown as the "Staleness Boundary" row.
  The name overstates it; renaming it is not done here.
- Reporting the real values (whether gossip scouting is on, the sandbox state).
  The node's telemetry frame does not carry them. The rows now say so.

## Verification

```
npm --prefix packages/website test
./scripts/verify.sh
```

## Notes / open questions

- What the removed lines claimed, and why each was false or unmeasured:
  `HMAC Signature: SHA-256 VERIFIED` (the page reads the local node API over
  HTTP and verifies nothing); `Dynamic Herd: Dampener Active` (a Scheduler-side
  mechanism the node does not report); `Gossip Scouting: ENABLED` (a setting,
  which can be off); `Zenoh / SharedMem IPC` (no shared-memory transport exists
  in the shipped packages); `Flow Control: Sliding Window WAN` (the ACK-based
  flow control was removed after it deadlocked streams);
  `Docker Worktree Isolation: Active` (the viewer does not know).
