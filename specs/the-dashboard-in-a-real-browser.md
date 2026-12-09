# Spec: the dashboard in a real browser (ROADMAP N2)

## What this does

The dashboard's markup is rendered in vitest with `react-dom/server`, so its
effects (the telemetry poll, the Contributed panel's refresh, the start/stop
click, the log stream, the playground's streamed reply) have never run in a
test. Five ROADMAP rows say so: F11, F16, F17, F19, F20. This adds
`scripts/verify_browser.py`. It starts the walkthrough's real Scheduler, Node and
stand-in Ollama, builds the website, starts it with its real launcher
(`server.mjs`), and drives it with a real Chromium through Playwright. It
answers one question: does a person at the dashboard see what the processes
behind it actually did? Decision:
[D25](../docs/decisions/D25-what-a-browser-check-proves.md).

## Done looks like

- [ ] **One harness, two halves.** `scripts/verify_browser.py` owns the
  processes and the verdict. `packages/website/e2e/browser-walkthrough.mjs`
  drives the browser and prints what it saw as one JSON object. It judges
  nothing. The Python side judges, so every judgement has a unit test in
  `tests/test_verify_browser.py` that runs without a browser.
- [ ] **Telemetry poll (F16, F19).** On `/dashboard`, the Node ID the real node
  reports appears without a reload, and so does the "ACTIVE RUNTIME" badge.
  None of F16's six unmeasured literals (`SHA-256 VERIFIED`, `Dampener Active`,
  and the rest) is in the page after the effects ran.
- [ ] **Playground (F17).** On `/playground`, on a coordinator nobody minted a
  playground token for, the model list holds the stand-in's model. A typed
  prompt gets a streamed reply that begins with the stand-in's marker, and no
  error banner appears.
- [ ] **The credential stays on the server (F17, D17, D18).** No response the
  browser received, in a header or a body, contains the fleet token, the
  operator token, the node's control token, or anything shaped like a JWT.
- [ ] **Contributed refreshes (F11).** A dashboard tab opened **before** the
  playground request shows Requests 0. Without a reload it then shows
  Requests 1, from its own 10-second refresh.
- [ ] **Start/stop (F19).** Clicking "Stop Host Node" changes the badge to
  STOPPED, and the node's own API, asked directly with its token, says the
  runtime is not running. Clicking "Start Host Node" brings both back.
- [ ] **Log viewer (F19).** After the stream connected, the log panel shows no
  parser error (`Unexpected token`, `SyntaxError`). No uncaught exception
  (`pageerror`) happened on any page during the run.
- [ ] **Remote mode in a browser (F20, D18).** A second launcher bound to
  `0.0.0.0` serves the same build, reached from loopback. Every credentialed
  `/api` path the browser called answers 403. A chat request the page sends
  itself answers 4xx, not 5xx. No reply and no Node ID appear. The playground
  **says** it was refused, and does not blame the connection. Credentials are
  disabled in remote mode, even for a loopback visitor.
- [ ] **A negative control.** Each judgement is shown failing on a broken page
  in a unit test. Before the commit, the real run is shown failing on at least
  two mutants of the website (the panel's refresh removed; a route echoing a
  secret). Those are recorded in D25, not committed.
- [ ] **The gate runs it.** It is a step in `scripts/verify.sh` after the
  website tests, skipped by `--quick`. It is skipped when `node_modules` is
  absent, like the other website steps. Exit 3 means it could not run (no
  Chromium and no Chrome) and is recorded UNVERIFIED with the reason. A pass
  receipt names the browser it used.
- [ ] `ROADMAP.md` N2 and rows F11, F16, F17, F19, F20 say what a browser now
  shows and what it still does not.

## Out of scope

- Visual layout, styling, responsiveness, accessibility. This checks what the
  page *says*, not how it looks.
- A LAN peer in a browser. `src/dashboard-processes.test.ts` already sends real
  requests from a LAN address to the real launcher. A browser adds nothing
  there that a socket does not.
- Docker sandbox logs with real containers. The viewer is checked for honest
  failure, not for content.
- Firefox and WebKit. Chromium only.
- A real Ollama. The stand-in is the walkthrough's.

## Verification

```
.venv/bin/python -m pytest tests/test_verify_browser.py -q
.venv/bin/python scripts/verify_browser.py      # the real run, prints BROWSER: PASS/FAIL
./scripts/verify.sh                             # the step "dashboard in a real browser"
```

## Notes / open questions

- **Found while building it:** in remote mode the model picker called the
  dashboard's deliberate 403 "the Scheduler could not be reached". A 403 is
  now its own `refused` state, showing the server's reason
  (`model-selector.test.ts`).

- **Which browser.** Playwright's own Chromium when it is installed, otherwise
  the system's Chrome (`channel: "chrome"`). GitHub's runners ship Chrome, so CI
  downloads nothing. Neither means exit 3 and UNVERIFIED, never a pass.
- **`playwright-core` is pinned exactly** in the website's devDependencies, so
  a Playwright Chromium already on the machine is found. A range could resolve to
  a version whose browser build is not installed.
