# v1 completion plan

Branch `dev/v1-completion`, started 2026-11-12 from `3cd117f`. The target is the
Definition of Done walkthrough in `ROADMAP.md`. This file lists every gap found
between the code and that walkthrough, in the order they are being closed, and is
updated as each one lands.

How the gaps were found: by trying to run the walkthrough by hand on one machine
with a real Ollama, and by reading what each actor (operator, host, developer) has
to do at each step.

## Gaps, by walkthrough step

| # | Step | Gap | Feature |
|---|------|-----|---------|
| G1 | 3, 6 | **The documented way to start the Scheduler does nothing.** `packages/scheduler/README.md` says `python -m scheduler.main`. There is no `__main__` block, so it imports the app and exits 0. `SCHEDULER_HOST` and `SCHEDULER_PORT` are read by nothing. | F1 |
| G2 | 3 | **Standing up a coordinator is six undocumented manual steps.** Generate a fleet token, an operator token, a keypair; export the public key's *contents* into an environment variable (the only form accepted, against the repo's own "keys by path" rule); point at the private key; pick a database path. Nothing writes that configuration. | F1 |
| G3 | 5 | **A host cannot see its own requests or credits.** The dashboard's "Contributed" panel reads `/nodes/{id}/usage`, which needs the operator token (D11). A host is not the operator and must not hold that token (D10), and the installer does not write it. So on every installed host the panel says "not authorised". D11 considered a per-node read and left it out because nothing would call it. | F2 |
| G4 | 5 | The panel shows a request *count*. The walkthrough says the host "sees the request". There is no list. | F2 |
| G5 | 2–6 | **Nothing runs the walkthrough.** Unit suites mock the transport, the mesh e2e test is one process, `verify_install.sh` stops at `/health`. No check starts a Scheduler process and a Node process and sends a request through both, or restarts the Scheduler. | F3 |
| G6 | 1–3 | **No document says how to do the walkthrough.** `README.md` describes an archived project; `docs/OPERATING.md` is reference, not a path. The website's Contribute page is one sentence. | F4 |
| G7 | 2 | After `install.sh --start` the host is told the daemon is running, not whether it registered. A wrong fleet token is a 401 loop visible only in the log. | F5 |
| G8 | 3 | A developer who sends a model no node serves, or sends a request while no node is registered, should get an OpenAI-shaped error that says so. Not yet checked end to end. | F6 |
| G9 | 5 | The website's Scheduler-side pages (`/status`) need `SCHEDULER_NETWORK_AUTH_TOKEN` and `SCHEDULER_OPERATOR_TOKEN` in `.env.local`; the coordinator setup does not write them. | F7 |

## Features, in build order

| # | Feature | Spec | Status |
|---|---------|------|--------|
| F1 | The coordinator starts with one command | `specs/coordinator-first-run.md` | built; quick gate passed; awaits independent verification |
| F2 | A host reads its own requests and credits (D15) | `specs/host-reads-its-own-contribution.md` | built; awaits independent verification |
| F8 | An OpenAI client can list models with its own credential | `specs/openai-clients-can-list-models.md` | built; awaits independent verification |
| F9 | A completion streamed over the mesh delivers text, not frames | `specs/mesh-streams-deliver-tokens.md` | built; awaits independent verification |
| F3 | The walkthrough is a check the gate runs | `specs/walkthrough-is-a-check.md` | built; awaits independent verification |
| F4 | Quickstart for operator, host and developer | `specs/quickstart.md` | built; awaits independent verification |
| F5 | The host is told whether it registered, and why not | `specs/host-is-told-whether-it-registered.md` | built (node side); launcher and installers do not print it yet |
| F6 | Chat and model errors have the shape OpenAI clients read | `specs/openai-shaped-errors.md` | built; awaits independent verification. An unknown model still answers 503 where OpenAI answers 404; changing a status is a separate decision |
| F7 | Coordinator setup configures the operator's dashboard | `specs/coordinator-configures-the-dashboard.md` | built; awaits independent verification |
| F5b | The launcher prints whether the node registered | `specs/launcher-says-whether-the-node-registered.md` | built (POSIX); `install.ps1` not changed, UNVERIFIED |
| D16 | A model no node lists is 404 `model_not_found` | `specs/unknown-model-is-404.md` | built; awaits independent verification |
| F13 | The gate runs the pinned `openai` SDK | `specs/openai-sdk-in-the-gate.md` | built; awaits independent verification |
| F11 | The host's panel is rendered in a test | `specs/dashboard-panel-is-rendered-in-a-test.md` | built; a browser is still UNVERIFIED |
| F10 | A failure after a stream opens is an error event | `specs/in-stream-errors.md` | built; awaits independent verification |
| F12 | Past streamed token counts | `specs/past-streamed-token-counts.md` | marked in `docs/OPERATING.md`, not corrected; credits unaffected |
| F14 | A stand-in Ollama that can fail part-way | `specs/stand-in-ollama-fails-midway.md` | built; the walkthrough runs it through real processes |
| F15 | Each database says from when its token counts are exact | `specs/token-count-marker.md` | built; the panel's note is rendered in a test, not in a browser |
| F16 | The rest of the host dashboard is rendered in a test | `specs/dashboard-page-is-rendered-in-a-test.md` | built; six unmeasured claims removed from the page; effects and a browser UNVERIFIED |
| F17 | The playground obtains its own short-lived credential (D17) | `specs/playground-credential.md` | built; awaits independent verification; a browser UNVERIFIED |
| F18 | A reply Ollama never finished is a failure | `specs/unfinished-reply-is-a-failure.md` | built; awaits independent verification; a real Ollama killed mid-reply UNVERIFIED |
| F19 | The dashboard's effects decide through tested functions | `specs/dashboard-effects-decide-in-tested-code.md` | built; the effects themselves still need a DOM, UNVERIFIED |

## Verifier FAIL on `e6eb4b3`, closed 2026-11-15

1. Unqualified NAT claims: qualified in the Contribute page, the quickstart, three
   READMEs and `docs/OPERATING.md`; `tests/test_nat_claims_are_qualified.py`.
2. The D15 test that passed with no route now asserts 403.
3. The Ollama error frame: F10. The node's own `{"ok": false}` frame had the same hole.
4. The hand-run SDK claim: F13.

## Verifier FAIL on `92302ee`, closed 2026-11-16

1. Split inference described as done: the website Roadmap page, the architecture
   diagram's title, the Research page, the per-package `docs/STATUS.md` and
   `docs/ROADMAP.md`, and a notice on the three `AGENTS.md` logs.
   `tests/test_cut_features_are_not_claimed.py` discovers its documents.
2. Node text relayed on the mesh path: `node_dispatch._mesh_node_failed`;
   `packages/scheduler/tests/test_node_text_is_not_relayed.py`. The mesh path
   still keeps the status the node signed, where HTTP makes every one a 502. Not
   decided here; written in `specs/in-stream-errors.md`.
3. The launcher test fed a made-up body. Feeding it the node's real answer found
   that the launcher had never reported a real refusal (`curl -f` on a 503). Fixed.
4. The untested spec box has a test.

## Next, in order (as of 2026-11-16)

1. **After the merge with the audit branch**, which edits `install.sh`,
   `install.ps1`, the launcher, `scripts/spoof_ollama.py` and several root tests:
   re-check `ls docs/decisions` for a second D16; make `install.sh` add
   `NODE_URL`/`NODE_AUTH_TOKEN` to a `.env.local` that setup wrote first, and stop
   `--force` dropping the Scheduler lines; print the registration line from
   `install.ps1` (cannot be run here).
2. ~~A stand-in Ollama that can fail part-way.~~ Done: F14. Left over then: the
   node did not require a final `done: true` line. Done: F18, against a loopback
   server that ends or drops a reply early. The stand-in itself still cannot drop
   a connection (after the merge), and a real Ollama killed mid-reply is UNVERIFIED.
3. ~~A token-count marker per database.~~ Done: F15.
4. ~~The playground credential.~~ Done: F17 (D17). The dashboard's server
   obtains a one-hour `playground` token itself; a browser is UNVERIFIED.
5. ~~The rest of the dashboard page.~~ Done as a first render: F16. What the poll
   and the control POST decide from an answer: F19. The effects running (the
   interval, the click, the log stream) still need a DOM, and nothing here is a
   browser.
6. **ROADMAP 1.5.** A host on a second network. Cannot be done from this machine.

## The list as it stood on 2026-11-13 (items 1-7 are done or decided above)

1. **F7.** `setup_coordinator.py` should also write `packages/website/.env.local`
   (`SCHEDULER_URL`, the fleet token, the operator token) when none exists, so the
   operator's `/status` page works without hand-editing. Spec first; check it does not
   fight `install.sh`, which writes the same file for a host on the same machine.
2. **F5, second half.** `scripts/launch_host_node.sh status` and the end of
   `install.sh --start` should print `registration_error` / `registration_hint` from
   `/health/ready`. Held back because the audit branch is editing both files; do it
   after the merge. `install.ps1` needs the same and cannot be run here.
3. **Unknown model: 503 or 404?** OpenAI answers 404 `model_not_found`. Today a model
   no node advertises answers 503, the same as "nodes exist but none is free". Needs a
   decision record, then the matchmaker has to tell the two apart.
4. **A test that runs the `openai` SDK.** It was run by hand only. Adding it means a
   dev dependency; decide whether the gate should carry it.
5. **A dashboard page test.** The panel's parsing is tested; its rendering is not
   (no jsdom). ROADMAP 4.1 already names this.
6. **In-stream errors.** A failure after the stream opens is sent as text content
   (`[Error: ...]`), which a client renders as the model's words. OpenAI sends an
   `error` event. Not touched here.
7. **Past `completion_tokens` for streamed mesh requests are inflated** (F9). Not
   rewritten. Decide whether to mark or correct them.
8. **ROADMAP 1.5.** A host on a second network. Cannot be done from this machine.

F8 and F9 were not in the first version of this plan. The walkthrough script found
them: G10, `/v1/models` accepted only the fleet token, so an OpenAI client's
`models.list()` answered 401 with a key that could chat; G11, over the mesh every
streamed `delta.content` was a raw Ollama frame.

## What cannot be closed from here

These stay UNVERIFIED whatever lands, because this environment cannot run them:

- A second machine, a real NAT boundary, TLS in front of the Scheduler (ROADMAP 1.5).
- `install.ps1` and anything on Windows (no PowerShell here).
- GitHub CI for this branch (nothing is pushed).
- A real GPU: this machine reports no discrete GPU.

Not built, by ROADMAP's own cut list: split inference, sharding, FP8, Raft, payouts.
