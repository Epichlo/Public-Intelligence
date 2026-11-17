# Spec: the dashboard's effects decide through tested functions

## What this does

The host dashboard's telemetry poll and its start/stop control decided what to
show inside React effects and click handlers, which no test runs (F16: no jsdom).
The decisions now live in two plain functions, `readTelemetry` and
`readControlResult` in `packages/website/src/lib/dashboard-effects.ts`, which the
components call and vitest feeds real `Response` objects. Doing so fixed two
things the page said without knowing.

## Done looks like

- [ ] `readTelemetry`: a 200 frame with `status` ready/running is `running`,
      `stopped` is `stopped`, anything else `unreachable`; a non-2xx answer or a
      body that is not JSON is `unreachable` with no frame.
- [ ] `readControlResult`: `runtime_running: true/false` is running/stopped.
      **A 2xx answer without a boolean `runtime_running` is an error, not
      "stopped"** (it used to be shown as stopped).
- [ ] A failed control call shows the proxy's `detail`; **a failed call whose
      body is not JSON says `Node control call failed (<status>)`**, not a JSON
      parser's message (it used to show `Unexpected token ...`).
- [ ] `page.tsx` and `node-control-toggle.tsx` call these functions; the F16
      render test still passes.

All in `packages/website/src/lib/dashboard-effects.test.ts`.

## Out of scope

- Running the effects themselves (the 2.5 s interval, the click). Still needs a
  DOM; no jsdom is added. The wiring is two call sites, read in review.
- The log viewer's `EventSource`. Unchanged and untested.
- A browser. UNVERIFIED.

## Verification

```
npm --prefix packages/website test
./scripts/verify.sh
```

## Notes / open questions

- None.
