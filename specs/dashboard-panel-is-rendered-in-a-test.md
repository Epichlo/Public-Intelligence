# Spec: the host's "Contributed" panel is rendered in a test

## What this does

Walkthrough step 5 is "the host sees the request in their dashboard and their
credit balance increases". The panel's arithmetic and parsing were tested; what it
puts on the page was not. This renders the panel to HTML in a test and checks the
figures, the request list, the wording, and the "unavailable, not zero" state.

## Done looks like

- [ ] The panel's markup lives in `ContributionView`, a function of
      `{usage, error, now}` with no fetch and no state. `ContributionSummary`
      keeps the fetch and renders it.
- [ ] `packages/website/src/components/contribution-view.test.tsx` renders
      `ContributionView` with `react-dom/server` and asserts: credits, requests,
      tokens and failure rate; one row per recent request with model, tokens,
      duration and served/failed; at most ten rows; no currency symbol, "not
      redeemable", never "earned"; the window size; `—` rather than `0%` and
      "Nothing served yet" for an idle node; an error shows "not the same as
      zero" and no figure, even when figures are still held.
- [ ] `ContributionSummary` rendered before its first read says "Loading", with
      no figure.
- [ ] No new dependency: `react-dom` is already one. `npm test` runs it.

## Out of scope

- **A browser.** `react-dom/server` produces the markup a browser would be sent.
  It runs no effects, so the fetch, the ten-second refresh and the transition
  from loading to loaded are not exercised, and neither is layout, styling or
  anything a person would see. The dashboard in a real browser stays UNVERIFIED.
- The rest of the dashboard page (telemetry gauges, log viewer, node toggle).
- jsdom and React Testing Library. Still not installed; this did not need them.

## Verification

```
npm --prefix packages/website test
npm --prefix packages/website run typecheck
./scripts/verify.sh
```

## Notes / open questions

- One behaviour changes: an error now hides figures from an earlier successful
  read. Before, the error branch already won in the JSX, so this is the same
  rendering; the test pins it.
