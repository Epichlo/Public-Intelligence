# D25 — What does a browser check of the dashboard prove?

*2026-12-09. ROADMAP N2.*

## Question

Five ROADMAP rows (F11, F16, F17, F19, F20) end with the same sentence: the
dashboard in a real browser is UNVERIFIED. Vitest renders the markup with
`react-dom/server`, so no effect has ever run in a test: not the telemetry
poll, not the Contributed panel's refresh, not the start/stop click, not the
log stream, and not the playground's streamed reply. What should a browser check
drive, what should it judge, and how does the gate run it on machines that may
have no browser?

## Decision

1. **Real processes behind the real launcher.** `scripts/verify_browser.py`
   starts the walkthrough's real Scheduler, Node and stand-in Ollama, runs
   `next build` on this tree, and starts the site twice with `server.mjs`. One
   copy is on 127.0.0.1. The other is on 0.0.0.0, which is remote mode, and the
   browser still reaches it from loopback. Nothing is mocked between the browser
   and the stand-in Ollama.
2. **The browser half observes; Python judges.**
   `packages/website/e2e/browser-walkthrough.mjs` drives Chromium through
   `playwright-core` and prints one JSON object of what it saw. Waiting is not
   deciding: a wait that times out records what was there. Every verdict is in
   `judge()`, and each one is shown failing on a broken page in
   `tests/test_verify_browser.py`, with no browser.
3. **What is judged.** Each check names the row it covers:
   - **Telemetry poll (F16, F19).** The running node's ID and "ACTIVE RUNTIME"
     appear on `/dashboard` without a reload.
   - **Unmeasured literals (F16).** None of F16's six appears, checked both
     before and after every effect ran.
   - **Playground (F17).** On a coordinator nobody minted a playground token
     for, a typed prompt gets the stand-in's streamed reply and no error.
   - **No secret reaches the browser (F17, D17, D18).** No response the browser
     received, header or body, contains the fleet, operator or node token, or
     anything shaped like a JWT. Every response is scanned: 214 in a typical
     run. A scan of zero responses fails.
   - **Contributed refresh (F11).** A dashboard tab opened before the request
     goes from Requests 0 to 1 without a reload.
   - **Start/stop (F19).** After each click, the badge and the node's own API,
     asked directly with its token, agree.
   - **Log stream and page errors (F19).** The log stream connected, the page
     shows no parser error, and no uncaught exception happened on any page.
   - **Remote mode (F20, D18).** Every credentialed `/api` path answers 403. A
     chat request the page sends itself answers 4xx, not 5xx. No reply and no
     node ID appear, and the page **says** it was refused.
4. **Which browser.** Playwright's own Chromium, else the system's Chrome
   (`channel: "chrome"`). GitHub's runners ship Chrome, so CI downloads nothing.
   `playwright-core` is pinned exactly (1.63.0), so a Chromium already
   installed for that version is found. Neither browser means exit 3: the gate
   records UNVERIFIED with the reason, never a pass. A pass receipt records which
   browser ran it.
5. **The gate step** runs after the website tests, inside the block that needs
   `node_modules`, and `--quick` skips it. CI gets it on every leg through
   `verify.sh`, with no new workflow step.

## Negative controls (run 2026-12-09, not committed)

Each mutant was applied to the website, and the real run was repeated:

| Mutant | Result |
|---|---|
| Contributed's 10-second refresh removed | **FAIL**: "Contributed went from 0 to 0 requests" |
| `/api/node/telemetry` echoes the node's headers into its body | **FAIL**: "the browser received the node's control token from …/api/node/telemetry" |
| The start/stop button ignores the node's answer and reports "running" | PASS: an **equivalent mutant**. The 2.5-second telemetry poll sets the badge from the node itself, so the badge reads STOPPED within the 20-second wait either way. What a person sees is right. The check cannot tell the click's answer from the poll's, and does not claim to. |

The build before the catalogue fix below is the fourth control. Its remote run
fails "did not say it was refused".

## A defect it found

In remote mode the playground's model picker said **"The Scheduler could not be
reached or returned an unreadable response. Verify the connection."** In fact the
dashboard had refused on purpose (403, D18). That sent a visitor to debug a
connection that was fine. A 403 now resolves to a `refused` state that shows the
server's own reason, and never invents one. Covered in
`src/components/playground/model-selector.test.ts` (seen failing first).

## What it costs

- One more `next build` per gate run. This one is warm, since vitest's
  `dashboard-processes.test.ts` has just built. Plus about 60 to 90 seconds of
  browser time, on every CI leg.
- A dev dependency, `playwright-core`. It ships no browser and runs no install
  script.

## What it does not prove

- Layout, styling, accessibility, Firefox and WebKit.
- Docker sandbox logs with real containers. The viewer is checked for honest
  failure only.
- A browser on a LAN address. `src/dashboard-processes.test.ts` sends real
  requests from a LAN peer to the real launcher. That check is skipped, and
  recorded UNVERIFIED, on machines with no LAN address.
- A real Ollama.
