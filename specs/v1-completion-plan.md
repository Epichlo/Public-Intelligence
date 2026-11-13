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
| F7 | Coordinator setup configures the operator's dashboard | — | **next** |

## Next, in order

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
