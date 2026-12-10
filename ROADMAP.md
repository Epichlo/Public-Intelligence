# ROADMAP — v1

> ## Status — finishing at v1.1.0
>
> The plan of record is **"Finish line — v1.1.0"** below: no new features, a demo,
> documentation and a release, then the repository is archived. "Toward the vision"
> (N1–N4) is the engineering that preceded it. Two open
> risks sit underneath it and are not answered by any engineering row: the economics
> ([D2](docs/decisions/D2-economics.md): ~15× commodity pricing for a consumer host)
> and demand for cross-party pooling (`docs/PREMISES.md` P1/P2). D7 — a second human
> reviewer — is still open.
>
> **Two findings recorded on 2026-08-21, both from reading the code rather than a failing
> test:**
>
> - **The `v1.0.1` tag names a tree that declares itself `1.0.0`.** All four packages
>   agree with each other at `25fe60c`, so `test_every_package_declares_the_same_version`
>   passes — it compares the packages to *each other*, never to the tag. V3 below fixed
>   "the release shipped two version numbers" by converging them on the *previous* one.
>   Deliberately not bumped now: a tree claiming `v1.0.1` that is not the released
>   `v1.0.1` is the same confusion in a different hat.
> - **A whole node execution path is dead code.** `Runtime._worker_loop` →
>   `InferenceBackend` → `ArtifactStore` is never fed: nothing in `src` enqueues onto
>   `task_queue`, `inference_backend` is only ever `EchoBackend`
>   (`packages/node/src/node/runtime.py:282`), and `OllamaBackend` is never constructed
>   outside a test. The live path is `api/inference.py` → `clients/ollama.py`, a
>   different class. `test_end_to_end_pipeline` feeds the queue by hand — an end-to-end
>   test of a path production never takes. (Deleted after this note, on 2026-08-23 in
>   059358c, with its tests; the live path is the only one left.)

## Finish line — v1.1.0 (2026-12-10 onward)

The project stops at v1.1.0, finished rather than abandoned. No new features are built;
what remains is presenting what exists, honestly:

| # | What | Status |
|---|------|--------|
| E1 | Consolidate: N1, N2 and N4 merged to `main`; `experimental/` deleted (git history keeps it at tag `v1.0.1`); the audit in `.remediation/` frozen as a record; every package at 1.1.0 | **done** (merged in PR #5) |
| E2 | A demo video recorded from the real running software, with a real model; anything simulated is labelled on screen | **done**: 2 min 28 s, 1080p, recorded by `scripts/demo/` |
| E3 | README rewritten for a first-time reader; the post-mortem moved to its own document | **done**: `README.md`, `docs/LESSONS.md` |
| E4 | A benchmark of time-to-first-token and tokens per second through the gateway, on named hardware | **done**: `scripts/bench.py`, `docs/benchmarks/` |
| E5 | Website landing pages refreshed and published | **built**: demo and benchmark on the landing page, static copy by `scripts/build_pages.py` and `.github/workflows/pages.yml`; publishing waits on Pages being switched on in the repository's settings |
| E6 | Release `v1.1.0`, then archive the repository | not started |

N3 (TLS in front of the Scheduler) is not built and moves to future work. So does
crossing a consumer router or an ISP's NAT, which N1's namespace NAT does not replace.

## Toward the vision — 2026-12-09 onward

The vision is v1's own sentence (below, "What v1 is"): a host behind NAT, with no
port forwarding, serves an OpenAI-compatible request, and the host sees what it
contributed. Every v1 row is built except 1.5, and five rows say a browser never
saw the dashboard. These items finish that sentence, in this order. The audit is
frozen as a record (`.remediation/`). The "deliberately not in v1" list stays cut: the
decisions that cut those features have not changed.

Each item gets a spec, test-first code, the gate, CI, and the independent verifier.
"Built" means the gate passed on the session that wrote it; "verified" means the
independent verifier passed it.

| # | What | Spec | Status |
|---|------|------|--------|
| N1 | **A node behind a NAT serves a request** (1.5). Real processes, a kernel NAT, a negative control. | `specs/a-node-behind-nat-serves-a-request.md` | **built** |
| N2 | **The dashboard in a real browser.** `scripts/verify_browser.py`: the walkthrough's real processes behind the built site and its real launcher, driven by Chromium (or the system's Chrome). It checks the telemetry poll, the playground, Contributed's refresh, start/stop against the node's own API, no secret in any response, and remote mode refusing. Two of three website mutants fail it; the third is equivalent. It found the playground calling a deliberate 403 "could not be reached", now fixed. [D25](docs/decisions/D25-what-a-browser-check-proves.md). | `specs/the-dashboard-in-a-real-browser.md` | **built** |
| N3 | **TLS in front of the Scheduler**, end to end. N1's harness with a public upstream address and HTTPS, as D12 requires. | — | not started |
| N4 | **`install.ps1` says whether the node registered**, as `install.sh` does (F5b). `Write-Registration` reads the node's `/health/ready` once and prints the launcher's `Registration:` line; it reports and does not gate ([D27](docs/decisions/D27-the-windows-installer-reports-it-does-not-gate.md)). Run under `pwsh` against a stand-in node, including the real node's refused answers; those tests skip without `pwsh`. On real Windows only CI's `install-windows` job runs the call site, and nothing checks its wording there. | `specs/install-ps1-reports-registration.md` | **built** |

## v1 completion work — 2026-11-12 onward (branch `dev/v1-completion`)

Work resumed at the owner's direction, aimed only at the Definition of Done
walkthrough at the bottom of this file. Nothing here answers D2 or D7. The plan and gap list are
[`specs/v1-completion-plan.md`](specs/v1-completion-plan.md), and
[`docs/QUICKSTART.md`](docs/QUICKSTART.md) is the walkthrough as commands.

**None of this is independently verified.** The gate passed on these commits, run by
the session that wrote them, which `.claude/rules/verification.md` says is not
verification. Status below is "built", not "done".

| # | What was wrong | Status |
|---|----------------|--------|
| F1 | **The Scheduler's documented run command did nothing.** `python -m scheduler.main` imported the app and exited 0; nothing read `SCHEDULER_HOST`/`SCHEDULER_PORT`. Standing one up meant generating two tokens and a keypair by hand and exporting a PEM's contents. Now `scripts/setup_coordinator.py` writes the configuration, `SCHEDULER_JWT_PUBLIC_KEY_PATH` takes the key by path, and the command serves. | **built** |
| F2 | **A host could not see its own requests or credits** (walkthrough step 5). The panel read an operator-only route (D11) and no host holds that token (D10). [D15](docs/decisions/D15-a-host-reads-its-own-contribution.md): a node reads its own figures with its own credential, relayed by its control API. The panel now lists recent requests. The rendered page is untested (no jsdom); its route and parsing are. | **built** |
| F8 | **`/v1/models` refused the developer's credential** (step 3). It took only the fleet token, so an OpenAI client could chat and could not list models. It now takes a valid requester JWT or the fleet token. | **built** |
| F9 | **Streamed completions over the mesh delivered JSON frames, not text** (step 4). The HTTP path unwrapped Ollama's frames; the mesh path, which is the one a node behind NAT uses, passed each to the requester as `delta.content`. No test saw it because the mesh e2e test's fake Ollama yields bare words. Found by running the walkthrough against a real Ollama. | **built** |
| F3 | **Nothing ran the walkthrough.** `scripts/verify_walkthrough.py` starts a real Scheduler and a real Node on loopback and walks steps 2–6, with a stand-in or a real Ollama; `tests/test_v1_walkthrough.py` runs it in the root suite. It found F1, F8 and F9. | **built** |
| F5 | **A refused node did not say why** (step 2). A wrong fleet token was logged as "Scheduler unreachable" and `/health/ready` gave no reason. It now reports `registration_error` and `registration_hint`, and `scripts/launch_host_node.sh start` and `status` print them, so `install.sh --start` ends by saying whether the node registered. `install.ps1` did not; since N4 (2026-12-09) it prints the same line ([D27](docs/decisions/D27-the-windows-installer-reports-it-does-not-gate.md)), run under PowerShell 7 on Linux. Real Windows: UNVERIFIED until CI's `install-windows` job runs it. | **built** |
| F6 | **Gateway errors had no `error.message`** (step 3). Chat and model routes answered with FastAPI's `detail` only, which OpenAI clients do not read. They now carry `error.{message,type,code,param}` as well; `detail`, status codes and headers are unchanged, and `/v1/batch` is untouched. An unknown model answered 503 where OpenAI answers 404; [D16](docs/decisions/D16-unknown-model-is-404.md) makes it 404 `model_not_found` when nodes are registered and none lists it, and keeps 503 for an empty fleet and for a listed model nobody can serve now. | **built** |
| F4 | **No document walked the path.** `docs/QUICKSTART.md`, with a test that every script, flag, route and field it names exists. | **built** |
| F7 | **The operator's dashboard needed two tokens copied by hand.** `setup_coordinator.py` generated the fleet and operator tokens and the website read them from a file nothing wrote. It now writes `packages/website/.env.local`, additively: a file `install.sh` left keeps every line. Not handled, and written in the quickstart: a host installed afterwards on the same machine does not get `NODE_AUTH_TOKEN` added, and `install.sh --force` drops the Scheduler lines; both wait for the merge with the audit branch, which is editing `install.sh`. | **built** |
| F11 | **Nothing rendered the host's panel.** Its arithmetic was tested and its markup was not. The markup is now `ContributionView`, a function of what was read, and a vitest file renders it with `react-dom/server`: figures, the request list, "not redeemable", `—` for an idle node, "unavailable, not zero". No jsdom and no browser: effects do not run, so the fetch and refresh are not exercised and **the dashboard in a real browser is still UNVERIFIED**. **In a real browser since 2026-12-09 (N2):** a dashboard tab opened before a request goes from Requests 0 to 1 by its own refresh, with no reload. | **built** |
| F12 | **Streamed mesh requests metered before `dbce566` have overstated `completion_tokens`.** Marked, not corrected: the rows cannot be told from unaffected ones, so `docs/OPERATING.md` names the period and the stored history is left alone. Credits never used the token count, which a test now holds, so no balance changes. | **documented** |
| F10 | **A stream that failed part-way told the developer in the model's voice, or not at all.** The gateway sent a mid-stream failure as `delta.content` (`[Error: ...]`). Worse, a failure the node or Ollama reported as a frame inside the stream (`{"error": ...}`) was not recognised: the JSON went to the developer as content, the stream ended with `[DONE]`, and the node was credited. The Scheduler now reads such a frame as a failure over both transports, and the gateway ends the stream with an OpenAI-style `error` event and no `[DONE]`. The playground shows it as an error. `specs/in-stream-errors.md`. | **built** |
| V-e6eb4b3 | **The independent verifier failed `e6eb4b3` on four points.** (1) The Contribute page and the quickstart said "nothing needs forwarding" with no qualifier; they, both package READMEs, the root README and `docs/OPERATING.md` now say it is untested across a real NAT, and `tests/test_nat_claims_are_qualified.py` holds that per paragraph. Two website pages still said "realized distributed infrastructure" and the architecture page drew split inference and latency routing as if built; reworded and tested. (2) A D15 test asserted no status and passed with no route; it now asserts 403. (3) The Ollama error frame: F10. (4) The hand-run SDK claim: see below. | **built** |
| V-92302ee | **The independent verifier failed `92302ee` on four points.** (1) The website's Roadmap page listed consensus and model-layer sharding under Completed Milestones, and the per-package status files said split inference, FP8, speculative execution and KV-cache checkpointing were supported; corrected, and `tests/test_cut_features_are_not_claimed.py` now finds every website source file and every tracked Markdown file that is not a record of history, instead of a hand-written list. (2) **A node's mesh error text reached requesters.** A signed `{"ok": false, "error": ...}` reply went verbatim into the requester's `detail` or `error` event; a node sends its exception text there. `node_dispatch._mesh_node_failed` now logs it and returns a fixed detail with the status, as the HTTP path already did (`test_node_text_is_not_relayed.py`, every path). (3) **The launcher's registration line never worked against a real refused node**: `/health/ready` answers 503 then, and `curl -f` discarded the body, so it printed `unknown`. The earlier test served a made-up body with a 200. Fixed, with a test fed by the node's real answer. (4) The spec box about `install.sh` after setup had no test; it has one. | **built**; awaits re-verification |
| F14 | **A mid-stream failure had only ever been produced by a mock.** `scripts/spoof_ollama.py` can now break a reply half-way the way a real Ollama does (text, then an `{"error"}` line), and the walkthrough sends one such request through a real Scheduler, a real Node and the mesh: text arrives, then one `error` event, no `[DONE]`, none of the model daemon's error text, the request is metered as failed and the host's credits do not move. With the fix in (2) above removed, this step fails. Spec: `specs/stand-in-ollama-fails-midway.md`. Not built: a dropped connection (the stand-in speaks HTTP/1.0, where that is a clean end). | **built** |
| F15 | **The overstated token counts of F12 were labelled only in a document.** Each database now records when a Scheduler that counts exactly first opened it (`schema_meta.token_counts_exact_from`, written once, no row changed). The four usage reads report it and how many requests in their window are older, and the host's panel shows a note while any are. It counts rows that *may* be affected; which ones were is still not recorded. Spec: `specs/token-count-marker.md`. | **built** |
| F16 | **The host dashboard stated things nothing measured.** Only the Contributed panel was rendered by a test. Rendering the gauges, the start/stop control and the log viewer found six string literals shown as live status: `SHA-256 VERIFIED` (the page reads the local node API and verifies nothing), `Dampener Active`, gossip scouting `ENABLED`, `Zenoh / SharedMem IPC` (no shared-memory transport ships), `Sliding Window WAN`, and isolation `Active`. Each now says what is true or that it is not reported, and `dashboard-page.test.tsx` renders every part of the page and refuses those strings. First render only: effects and a browser are UNVERIFIED. Spec: `specs/dashboard-page-is-rendered-in-a-test.md`. **In a real browser since 2026-12-09 (N2):** the poll shows the running node's ID and ACTIVE RUNTIME, and none of the six literals appears after every effect ran. | **built** |
| F17 | **The playground answered 401 on a freshly set-up coordinator** until the operator minted a token and pasted it into a file. The dashboard's server now asks the Scheduler for a one-hour `playground` credential with the operator token setup already wrote, keeps it in memory, renews it ten minutes early, spends it only on loopback callers (also under `DASHBOARD_ALLOW_REMOTE=1`) and caps `max_tokens` at 1024. The browser never receives it. [D17](docs/decisions/D17-the-playgrounds-credential.md) states the threat model and the cost; a root test posts the website's exact request body to the Scheduler's real app. A real browser is UNVERIFIED. `specs/playground-credential.md`. **In a real browser since 2026-12-09 (N2):** on a coordinator nobody minted a token for, a typed prompt gets the stand-in's streamed reply, and no response the browser received contains a token or anything JWT-shaped. | **built** |
| F18 | **A reply Ollama never finished was delivered as an answer and credited.** The node did not look for Ollama's final `done: true` line, so a stream that stopped cleanly half-way ended with `[DONE]`. It now raises `OllamaError`, which F10 already turns into an in-stream error and no credit. Found while writing the test: a socket closed right *after* `done` was reported as a failure; the node now stops reading at `done`. Tested with the real `ollama` client against a loopback server that misbehaves on purpose; a real Ollama killed mid-reply is UNVERIFIED. `specs/unfinished-reply-is-a-failure.md`. | **built** |
| F19 | **The dashboard's start/stop button could say "stopped" without knowing, and showed parser errors.** A control answer with no `runtime_running` was read as stopped, and a failed call whose body was not JSON showed `Unexpected token ...`. Both decisions, and the telemetry poll's, now live in `lib/dashboard-effects.ts`, tested against real `Response` objects; the components call them. The effects themselves (interval, click, log stream) still need a DOM and are UNVERIFIED. `specs/dashboard-effects-decide-in-tested-code.md`. **In a real browser since 2026-12-09 (N2):** each start/stop click changes the badge, and the node's own API agrees. The log stream connects and shows no parser error. A button that ignored the node's answer would still pass, because the 2.5-second poll corrects the badge (D25). | **built** |
| F20 | **The independent verifier failed F17.** (1) The dashboard decided "loopback visitor" from Host/Origin/Referer, which the client writes; a LAN peer sending `Host: localhost` received the playground token, and the same check guarded every credentialed `/api` route. `server.mjs` now binds 127.0.0.1, credentials flow only on a loopback bind, remote mode disables them, and the launcher refuses credentialed paths to non-loopback socket peers ([D18](docs/decisions/D18-the-dashboard-trusts-its-socket-not-its-headers.md)). (2) `max_tokens` stopped at the gateway; it now reaches Ollama as `num_predict` on both transports, signed into mesh requests (PROTOCOL_VERSION 3). (3) The cut-features check read each website element on its own. (4) A 401 drops the cached playground token; the frame counter no longer invents a frame. Real Next on 0.0.0.0 was driven by hand once; no committed test runs it. `specs/dashboard-trusts-its-socket.md`, `specs/max-tokens-reaches-ollama.md`. **In a real browser since 2026-12-09 (N2):** the same build on 0.0.0.0 answers 403 on every credentialed path and 4xx (not 5xx) to chat, and the page says it was refused. | **built** |

**What the walkthrough run does and does not show.** Steps 2–6 passed on one
machine over loopback, with the stand-in Ollama and with a real Ollama
(`llama3.2:1b` on an Apple M5). Step 1 is `scripts/verify_install.sh`, unchanged.
**UNVERIFIED, because nothing here can run them:** a second machine; a NAT boundary
(1.5 is still partial and is still the differentiator D8 names); TLS in front of the
Scheduler; `install.ps1` or anything on Windows; GitHub CI for this branch, which is
not pushed; a discrete GPU; the dashboard's pages in a browser.

**The `openai` SDK is now in the gate.** `tests/test_openai_sdk.py` runs the pinned
SDK (3.50.0, in the dev extras) against a real Scheduler process, a real Node process
and the stand-in Ollama: `models.list()`, streamed and non-streamed chat, an unknown
model (`NotFoundError`), a bad key (`AuthenticationError`), and a stream that fails
part-way (`APIError`; that one in process). The earlier claim here rested on a hand
run, which the verifier refused. **Still by hand only, once, and so UNVERIFIED as a
standing claim:** the SDK against a *real* Ollama; the built website's
`/api/node/contribution` proxy against a real node; a node started with a wrong fleet
token reporting `Scheduler HTTP 401`.

Status: **Stages 0–4, C and D are complete except 1.5, which is half earned (below). Released as `v1.0.1` on 2026-08-17, with
CI green on all ten jobs (Linux/macOS/Windows × Python 3.11, 3.12 and 3.14, plus a
fresh-clone job) at `25fe60c` — 3.13 is not in the matrix, and the range notation used
here previously implied four interpreters where `.github/workflows/ci.yml` names three.
1.5 is half earned — a second machine served a real request over the mesh on
2026-08-11, but not across a real NAT. D7 is open. W1–W10 are done; W7 is done in
code and unexercised on real hardware. V1–V3 closed the Windows CI failure that had
been red since 2026-08-09, including across the `v1.0.0` release commit.**

**`v1.0.0` was released on 2026-08-15 over a red CI run, and the tag is deliberately
left where it is.** Moving it would have silently changed the bytes its published
release hands out. `v1.0.1` is the first release whose commit CI has ever passed on
every supported platform. Both tags stand: `v1.0.0` → `39f0227`, `v1.0.1` → `25fe60c`.

What is NOT done, and why, so this line does not have to be re-derived:

- **1.5 — half earned on 2026-08-11, and the half that is left is the one D8 needs.**
  A node ran on a second physical machine, registered, held a Zenoh session, and
  served a real completion dispatched over the mesh (`node_dispatch_mesh` in the
  Scheduler log, `reachability: mesh` in the registry). Its `ip_address` was
  `127.0.0.1` throughout — a useless address — which is exactly what 1.1 predicted
  and had never been demonstrated against a machine the Scheduler could not dial.
  **What is still unearned: a real NAT.** Both machines were on adjacent private
  subnets of one network (`172.20.162.94` and `172.20.163.67`); no NAT boundary was
  crossed. [D8](docs/decisions/D8-the-wedge.md) makes traversal *the* differentiator,
  so until a host on a genuinely separate network serves a request — a phone hotspot
  is the cheapest such test — the load-bearing claim of the product remains
  unproven. `docker-compose.test.yml` has still never run.
- **D7 — a second pair of eyes.** Open on purpose; it cannot be closed by the party
  asking. See [`docs/PREMISES.md`](docs/PREMISES.md). The agent governance layer
  added on 2026-08-10 raises the cost of a false completion claim; it does not
  supply a reviewer who can say "this premise is wrong", and it is built and checked
  by the same party as everything else.

### What the second machine found (2026-08-11)

Getting one node onto one other computer took six manual workarounds. Every one was
a real defect, none was visible to 850 passing tests and a green gate, and five were
Windows-only — because `scripts/verify_install.sh` runs `install.sh` for real and
**nothing has ever executed `install.ps1`**. That file sat outside "the only
definition of does this pass" for its entire life: the fifth instance of that
pattern after `tests/` (2.9), the website (C6), `scripts/` (C7) and `.claude/`, and
the first found by a user rather than a ratchet.

| # | Defect | Status |
|---|--------|--------|
| W1 | `install.ps1` installed `packages/node` without `packages/shared`, so pip could not resolve the local dependency C8 introduced. | **done** |
| W2 | `install.ps1` could not pass an invite code — no parameter, no `.env` line — so D4 refused every Windows host. | **done** |
| W3 | **`install.ps1` reported success over a failed install.** `$ErrorActionPreference` does not trap native exit codes, so after pip failed it printed *"Installation Complete! Host Node is Ready"*, launched a daemon that could not import its package, called it *"launched successfully"*, and exited 0. Third time this repo has shipped that defect, in a third language, after 2.10 and C9. Now guarded by `Assert-LastExitCode` after every native call, ratcheted structurally by `tests/test_installer_parity.py` — the first version of that test passed against a gutted guard, because it only checked the string was present. | **done** |
| W4 | The run command `install.ps1` printed had no `cd`, and settings resolve `env_file=".env"` against the working directory — so following the installer's own instructions produced a node on pure defaults, dialling its own localhost. | **done** |
| W5 | **No installer could supply the credential registration requires.** `/nodes/register` is guarded by `verify_auth_token`, which compares against the Scheduler's fleet token; both installers instead *generated* a random one, which by construction never matches. Both now accept it (`--network-auth-token` / `-NetworkAuthToken`). | **done** |
| W6 | **A CPU-only host could never accrue credit.** `earned = vram_gb * hours * rate`, and such a node reports `0.0` VRAM — so the machine that closed half of 1.5 was recorded as having contributed exactly nothing. 1.2 made these nodes dispatchable; 3.3 measured them in a unit they cannot have. Now falls back to RAM-hours at one tenth the rate, additively, so no GPU host is repriced. | **done** |
| W8 | **Every node either installer produced was called `node-local`, so two of them collided.** `env_prefix = "NODE_"` resolves the field `node_id` to `NODE_NODE_ID`, and both installers wrote `NODE_ID` — which bound to nothing. pydantic-settings cannot warn about that: an unmatched variable is indistinguishable from an unrelated one, so a typo'd setting is not an error, it is a default. Invisible with one node; with two it is a collision on the registry key *and* on the mesh queryable `public-intelligence/net/{node_id}/infer`. Fixed with `AliasChoices("NODE_ID", "NODE_NODE_ID")` so already-installed nodes start working without anyone editing a file. | **done** |
| W9 | **The ratchet that was supposed to catch W8 could not have.** `test_compose_env_matches_settings.py` says in its own docstring that it "would have caught the original bug" of `NODE_ID` where `NODE_NODE_ID` was meant. Its helper added the bare field name as an accepted alias — which for the field `node_id` is literally `NODE_ID` — so it blessed the broken variable. The compose file was fixed by hand and the test took the credit. The helper now adds the bare name only when the model sets no `env_prefix`, lives in one place (`tests/env_binding.py`) rather than two copies, and is ratcheted over the installers as well as the compose file. Worth recording: with the old helper restored **and** W8 reintroduced, four of the five new tests still pass — only the one that constructs two `Settings` objects and compares them catches it. Reading files proves less than exercising behaviour. | **done** |
| W10 | **Hosting a node took three steps you had to know in order** — clone, `install.sh`, then `launch_host_node.sh start` — and there was no `curl \| bash` on-ramp, which is friction on exactly the path the two-machine test found painful ("six manual workarounds"). Now one line: `scripts/bootstrap.sh` clones or updates the repo and runs `install.sh --start`, forwarding its flags, so the command ends with a *running* node. `--start` is opt-in and launches only after a successful install — a plain `./install.sh` is unchanged, and a failed install never leaves a "started" dead daemon (the D-3 lesson). `scripts/verify_install.sh` proves both for real: a node answering `/health`, and the one-liner cloning and forwarding flags hermetically against a local origin. See `specs/single-command-node-hosting.md`. | **done** |
| W7 | **One header carried two meanings, so every node's "per-node" credential was the fleet secret.** `register_node` stored `X-Network-Auth-Token` as the node's own credential while `verify_auth_token` had already required that same header to equal the fleet secret — so the key 2.7 seals mesh envelopes with could only ever *be* the shared one, and 2.7's central claim ("closing the insider case a fleet-wide secret never could") was false in the only configuration anyone deploys. Split by [D9](docs/decisions/D9-admission-is-not-identity.md) into `X-Network-Auth-Token` (compared, never stored) and `X-Node-Credential` (stored, never compared). A node sending no credential still registers, so no running host is stranded — which means **the weakness persists for un-upgraded nodes by design**, not by omission. W5's fix also had to be undone: it assigned the operator's fleet token to the variable holding the per-install credential, in both installers and thence into the dashboard's env. | **done** |

See `specs/what-two-machines-found.md`.

### What the v1.0.0 wrap-up found (2026-08-17)

**CI was red on `main` for eight days, across the release commit itself, and this
file said nothing because nothing here could see it.** The last green run was
`e7b0634` on 2026-08-07; every run after it failed, including `39f0227`
("v1.0.0: version bump, honest READMEs for the release") and `b31fce3`. The
failure was **Windows-only** — Ubuntu, macOS and the fresh-clone job were green
on all of them, which is why a local gate reporting `PASS 25 checks` was not
lying and not sufficient.

`STATUS.md` reported CI as `UNVERIFIABLE` (no `gh` CLI in the generating
environment) for that entire window. That is the honest word for "I did not
look", and it is also the word that reads like "probably fine" — the actual
state was *failing*, and one API call away. P8 in `docs/PREMISES.md` says the
gate's falsifications come by **absence rather than failure**; this is the sixth
instance, after `tests/` (2.9), the website (C6), `scripts/` (C7), `.claude/`,
and `install.ps1` (W3). It is the first where the check *did* run and *did*
fail, and the missing piece was that nobody read the result.

| # | Defect | Status |
|---|--------|--------|
| V1 | **`shellcheck` could not parse `install.sh` on Windows.** `SC1017 (Literal carriage return)` at lines 395–397 and 608, cascading into `SC1073`/`SC1041`/`SC1042`/`SC1072` — a here-document terminator with a trailing CR does not match its opener. Nothing was wrong with the committed file: it is LF in the index on every platform. There was **no `.gitattributes`**, so `actions/checkout` applied the runner's `core.autocrlf=true` and rewrote every `.sh` to CRLF on checkout. Fixed by pinning `*.sh text eol=lf` — **surgically**, not with a repo-wide `* text=auto eol=lf`, because every other file type is currently converted by autocrlf on Windows and the suite is green over that; a blanket rule would change line endings for `.py`, `.md` and `.ps1` on the one platform that was failing. Ratcheted by `tests/test_line_endings.py`, which reads the **git index** (`git ls-files --eol`), because a working-tree check passes vacuously on Linux and would have stayed green throughout. | **done** |
| V2 | **A host that served a request fast enough was credited exactly nothing.** Two tests failed `assert 0.0 > 0.0`. Credit accrues as `vram_gb * (duration/3600) * rate` and duration was measured with `time.time()` — a **wall** clock, which is coarse (~15ms on Windows, so a request completing inside one tick measures exactly `0.0`, and one zero factor zeroes the product) and **non-monotonic** (an NTP correction mid-request yields a negative difference, which the existing `max(0.0, ...)` then floors to zero, silently). This is a defect in shipped code, not a test artefact: Windows is merely the only leg whose clock is coarse enough to reveal it, and a fast host was under-credited on every platform. Now `time.perf_counter()` at both the producer and the consumer — the only two places the value is touched. Rate and formula untouched, so no host is repriced (the D2 concern). Reproduced deterministically on Linux by freezing **only** `time.time()` in the module under test, so `perf_counter` still works and the test cannot pass by accident. | **done** |
| V3 | **The release shipped two version numbers.** The three Python packages were bumped to `1.0.0`; `packages/website/package.json` was still on the Next.js scaffold default `0.1.0`. No runtime symptom, nothing to fail — which is why it is now ratcheted by `test_every_package_declares_the_same_version` rather than left to a reader. | **done** |

See `specs/ci-green-on-windows.md`.

**The 7 Zenoh tests that used to fail in a sandbox now pass, and the paragraph that
stood here was wrong.** It said they bound `tcp/[::]:0` because "the container has no
IPv6", i.e. that the environment was at fault and nothing could be done. `tcp/[::]:0`
is not something a container fails to provide — it is zenoh's **default** listener,
chosen because no test named one. They now name `tcp/127.0.0.1:0` explicitly and run
anywhere, IPv6 or not. No assertion changed.

Worth keeping as a warning rather than deleting: that explanation survived two
commits because "the sandbox is missing something" is comfortable and ends the
investigation. One command falsified it.

This supersedes `docs/ROADMAP.md`, which describes phases 4.6–4.9 as "Realized"
based on code that does not do what the labels claim. Where the two disagree,
this file is correct. Those documents were moved to `docs/historical/` behind a
header tabulating each false claim against reality (N2, done).

**A full audit on 2026-08-07 found that the engineering was ahead of the product
definition.** Ten items had shipped across Stages 0–2; meanwhile the production network
did not exist, the API could return fabricated text as a successful completion, and
the central question a compute marketplace has to answer — how a requester knows a
node really ran the model — was not on this roadmap at all. Stage D was added in
front of everything as a result.

**Stage D was then answered, and it changed this document.** Seven of the eight
decisions are recorded in [`docs/decisions/`](docs/decisions/README.md). Two of them
cut scope from this page: the economics do not close, so v1 is a donation network and
the payout machinery is gone (D2); and there is no network and one will not be
operated, so this is a self-hosted product (D6). D7 — a second pair of eyes — is
deliberately still open, because it cannot be closed by the party asking.

---

## What v1 is

> **An OpenAI-compatible control plane for hardware you already own.** A person
> runs one command on a machine with a GPU and it starts serving requests. A
> developer points an OpenAI-compatible client at one URL and gets completions back,
> served by a machine they or someone they trust controls — including one behind
> NAT, with no port forwarding. The host can see what their machine did and what it
> contributed.

**This wording changed on 2026-08-07.** It used to read "a decentralised inference
marketplace ... and what it earned". Three words in that sentence were load-bearing
and all three failed: *decentralised* (the coordinator is a single point of trust —
D5), *marketplace* (a host loses ~15x against commodity pricing — D2), and *earned*
(credits are non-redeemable, by decision, not by omission — D2). See
[D8](docs/decisions/D8-the-wedge.md).

Each request is served **by a single node**, running a model that fits on that
node's own hardware. The network's job is matchmaking, delivery, and accounting —
not splitting a model across machines.

## What v1 is not

**No layer sharding, no split-inference, no FP8 compression, no speculative
decoding, no KV-cache checkpointing.** These are cut from v1 deliberately.

### Why cutting them is the right call

I considered whether the distributed-inference layer *is* the product, such that
cutting it means this isn't v1. I concluded it is not, for four reasons:

1. **The value loop closes without it.** Host donates idle GPU → requester gets
   inference → host earns credit. Every part of that works with one model on one
   machine. Sharding lets you run models *larger than any single node*, which
   expands the catalogue; it is not what makes the exchange work.

2. **What exists today is a simulation, not an implementation.** `LocalBoundaryEngine`
   is a 120-token vocabulary (116 words plus 4 special tokens, against a declared
   `vocab_size` of 32,000) and two seeded `random.gauss` matrices; "speculative
   candidates" are `(prev * 7 + 13) % vocab_size`. Real sharding needs real weights,
   real tensor ops, and a real runtime. The distance from here to there is a
   rewrite, not a fix. Betting v1 on it means v1 does not ship.

3. **The hard part is unsolved by anyone at this scale.** Splitting a model across
   residential links at 50–150ms RTT is an open research problem. Petals does it
   with a lot of tolerance for latency. Making it the gate on v1 converts a
   product launch into a research project.

4. **The unglamorous blockers are what's actually stopping users.** No remote node
   can receive a request at all today (see below). That is worth more than any
   amount of FP8.

### What cutting them costs — stated plainly

The pitch narrows. "Frontier models sharded across homes" is not v1. **"Open models
that fit on one consumer GPU, served over a network of donated machines, behind an
OpenAI-compatible API"** is. That means roughly 7B–70B class models depending on the
host, not 400B+.

That is a real product, but **the parenthetical in the original version of this
paragraph was wrong.** It said "the economics of idle consumer hardware stand on their
own". They do not: `scripts/economics.py` puts a realistic host at $2.256 per 1M
tokens against a $0.150 commodity price, and break-even utilisation is unreachable.
That sentence was an assumption stated as a fact for eight roadmap items. See
[D2](docs/decisions/D2-economics.md).

Sharding becomes **v2**, attempted only once v1 has real hosts and real traffic to
justify it.

---

## The honest starting position

Verified in this session, not inferred:

**Working:** Node service and Ollama-backed `/infer`; node registration and
heartbeat; Zenoh telemetry mesh (AEAD encrypted); Scheduler registry, matchmaker,
and OpenAI-shaped gateway; RS256 JWT auth on the gateway; authenticated node
control API; POSIX and Windows installers; dashboard and playground UI; CI green
on six legs.

**The blocker that defined this roadmap:** every node installed by `install.sh` registers
`ip_address = 127.0.0.1` (`Node/src/node/runtime.py:252`, `install.sh:277`). The
Scheduler built `http://127.0.0.1:8080/infer` and dialled itself. **No remote node
had ever served a request.** Every green test exercised one process talking to itself.

That single fact is why v1 is defined around delivery and reachability rather than
around inference performance.

**Where that stands now (1.1 done).** Inference no longer depends on dialling
`ip_address`: it is routed over the Zenoh session the node dials out and holds, and the
mesh path is exercised against a real Zenoh router rather than a mock
(`tests/test_mesh_inference_e2e.py`). Stated precisely, because the distinction matters:
that router runs in one process on TCP loopback. **A node on a genuinely separate machine,
behind a real NAT, still has not served a request.** The transport that should make it
possible is built and tested; the claim that it works on real hardware is not yet earned,
and 1.5 is what would earn it.

`ip_address` is still `127.0.0.1` — it stopped being load-bearing for dispatch rather than
becoming correct. **1.2 addressed the misleading part rather than the value:** `GET /nodes`
now returns a `reachability` field (`mesh` / `http`) derived from the registry's own mesh
observations, so a reader is no longer left inferring reachability from an address that does
not support the inference. The field itself is still the HTTP-fallback dial target, which is
correct for same-host and containerised deployments and is the only thing that path serves.

---

## Features in dependency order

Each item lists what must exist before it. Status is one of
**done** / **partial** / **not started**.

### Stage D — Decide what this is (blocks everything below)

Not code. These are the questions the code has been assuming answers to. Each one
is cheap to answer on paper and expensive to answer wrong after another month of
building. **Nothing in Stages 0–4 should be started until D1–D3 are settled**, because
each of them can change what the right system looks like.

**Answered 2026-08-07.** Seven of the eight are decided; the records are in
[`docs/decisions/`](docs/decisions/README.md) and each one states what it costs and
what changes in the code. Two of them cut scope that was already on this page: **D2
found the economics do not close**, so Stage 3's payout machinery is gone and credits
are an accounting unit; **D6 found there is no network and decided not to build one**,
which unblocks C1 in the opposite direction from the one it assumed. **D7 stays open
on purpose** — it asks for a second party, and an answer from the party asking is the
failure mode rather than the fix.

The original question text is kept inline below each decision rather than replaced,
because a decision record without the question it answered rots faster than the code.

| # | Decision | Why it blocks | Status |
|---|---------|---------------|--------|
| D1 | **DECIDED: invite-only trusted hosts, plus sampled canary verification.** See `docs/decisions/D1-execution-integrity.md`. Original question: **How does a requester know a node actually ran the model?** In a network of untrusted hosts this is the core problem, and there is no answer today: no redundant execution, no canary prompts, no attestation, no reputation grounded in anything checkable. The `token_556` bug (N1) is the accidental version of this; the adversarial version is a host returning cheap garbage to earn credits, which is rational for them and undetectable by us. Petals survives without this because participants are semi-altruistic researchers — **attaching payment invites cheating.** Acceptable answers include "trusted/invite-only hosts for v1", sampled redundant execution, or canary prompts. Having no answer is not one. | Determines whether v1 is a marketplace or a trusted-host network, which changes matchmaking, the ledger, and the pitch. | **decided + implemented 2026-08-09** |
| D2 | **DECIDED: no — the economics do not close.** A consumer-GPU host loses 15x against commodity pricing once hardware amortisation is counted, and break-even utilisation is unreachable at any load. v1 is a **donation network**: credits are an accounting unit, payouts are cut. Model in `scripts/economics.py`, conclusion pinned by `tests/test_economics.py`. See `docs/decisions/D2-economics.md`. Original question: **Do the economics close?** One spreadsheet: a host's electricity cost per 1M tokens on consumer hardware, versus current commodity API pricing. Inference prices have collapsed; if a host loses money per token, this is a donation network rather than a marketplace — a legitimate thing to be, but a different product with a different design and a different pitch. | If hosts cannot profit, Stage 3 (credentials, metering, ledger, payouts) is building the wrong thing. | **decided** |
| D3 | **DECIDED for the self-hosted scope, and NOT reviewed by counsel.** Exposure collapsed by narrowing the product (D6 removes the operated service), then documented: Apache-2.0 disclaimer, `docs/OPERATING.md`, `docs/ACCEPTABLE_USE.md`, and metering that records no prompt text. **Operating this for other people is still gated on real legal advice.** See `docs/decisions/D3-terms-and-liability.md`. Original question: **Terms of service, acceptable use, and operator liability.** Hosts run arbitrary prompts from strangers on home machines, egressing from a residential IP. There is no ToS, no AUP, no abuse pipeline, no content policy. Separately, prompts are personal data routed to unvetted third parties worldwide with no DPA and no real residency control (`region` is self-asserted). | Existential and much cheaper to settle on paper than in court. Needs actual legal advice, not a guess. | **decided (partial — legal review outstanding)** |
| D4 | **DECIDED: invite codes at registration**, hashed at rest, single-use by default, revocable, with the admitting code recorded per node. Open registration remains possible but logs a loud startup warning rather than being a silent fallback. See `docs/decisions/D4-sybil-resistance.md`. Original question: **Sybil resistance.** Registration costs nothing and anyone can register N nodes and receive dispatch. 1.2 made *honest* nodes report real hardware; a malicious host patches their own copy. Invite-only onboarding is the cheap v1 answer. | Determines whether node identity needs stake, vetting, or attestation. | **decided + implemented 2026-08-09** |
| D5 | **DECIDED: narrow the claim** to "community-hosted compute, coordinated by one control plane you run yourself". The word *decentralised* is dropped, because the coordinator is a single point of trust. Raft stays in the tree, quarantined to `experimental/` (C2). See `docs/decisions/D5-decentralisation-claim.md`. Original question: **"Decentralised" versus one instance.** The pitch is community-owned decentralised infrastructure. The architecture is a single control plane holding all state in memory on a free tier. The Raft code exists and is explicitly out of v1. Either the claim narrows or the architecture changes. | Same failure mode as the docs: a story the system does not implement. | **decided** |
| D6 | **DECIDED: there is no network, and one will not be operated.** Ship a self-hosted product; the installer defaults to `localhost` and a remote Scheduler becomes an explicit act. No domain is registered. See `docs/decisions/D6-is-there-a-network.md`. Original question: **Is there a network at all, and who runs it?** `bootstrap.public-intelligence.net` and `public-intelligence.net` are **NXDOMAIN**; the hosted Scheduler did not respond in 120s. Every installer-provisioned node points at all three. Decide: register and operate a real network, or ship a self-hosted product and change the installer defaults. The current state is the worst of both. | C1 cannot be executed until this is decided. | **decided** |
| D7 | **OPEN, and not closable from inside — deliberately left open.** An answer produced by the party asking is the failure mode, not the fix. Substitutes shipped instead: `docs/PREMISES.md`, a register of every load-bearing assumption with its falsifier and confidence, so a reviewer can attack the premises directly. See `docs/decisions/D7-second-pair-of-eyes.md`. Original question: **A second pair of eyes.** The process here — `VERIFY.md`, the drift ratchets, red-green with mutation testing — is stronger than most production teams have. It catches regressions and is structurally incapable of catching a wrong premise: it did not notice the dead DNS, the reachable simulation path, or the missing licence, because it was not looking. Every judgement to date has been made by one party. | Determines whether D1–D6 get reviewed by anyone who can say "this premise is wrong". | **OPEN** |
| D8 | **DECIDED: an OpenAI-compatible control plane for hardware you already own.** The marketplace framing lost on every axis to an incumbent and was ruled out arithmetically by D2. The differentiator is NAT traversal for GPU hosts — which is also the least substantiated claim in the project (1.5 is partial), so 1.5 is promoted. See `docs/decisions/D8-the-wedge.md`. Original question: **The wedge.** Petals, Together, Akash, io.net, Prime Intellect, Hyperbolic, Bittensor. Write the one paragraph explaining why someone picks this instead. If it is hard to write, that is the finding. | Everything in Stage 3 is go-to-market machinery for a position not yet articulated. | **decided** |

### No-regret fixes (do not wait for Stage D)

These are wrong under **every** possible answer to D, so sequencing them behind it
would be false discipline.

| # | Fix | Status |
|---|-----|--------|
| N1 | **The API returned fabricated text as a successful completion.** A valid JWT plus `x-split-inference: true` asking "What is the capital of France?" returned **HTTP 200** with `content: 'token_556'` in the standard OpenAI response shape, so every compatible client would show it to a user as the model's answer. It routed to `LocalBoundaryEngine`, seeded `random.gauss` matrices over a toy vocabulary. Now **501 Not Implemented** — the server understands the request and has no implementation; a 400 would blame the caller and silently serving a non-split completion would tell them they got what they asked for. The ~250-line execution block was **deleted**, not left behind the guard, because dead code behind a disabled flag is exactly how this happened. Also found while fixing it: `enable_split_inference`, one of the three triggers, **is not a field on `Settings` and never was** — that branch could never fire, so an operator setting it got nothing, silently. See `specs/stop-returning-fabricated-completions.md`. | **done** |
| N2 | **`docs/` advertised the cut features as shipped.** `ARCHITECTURE_OVERVIEW.md:60` claimed FP8 E4M3 "integrated", `:94` said "realized through Phase 4.5", `docs/ROADMAP.md` said "v0.1 (Realized)" and "v0.2 (Realized)", `PROJECT_CONTEXT.md` promised layer sharding. A visitor read those, enabled the flag from N1, and got noise. Moved to `docs/historical/` behind a header that tabulates each false claim against reality — kept rather than deleted, because the reasoning is worth having and the history should not pretend they never existed. **Also found: there was no `README.md` at all**, so `docs/` was the only thing describing the project. A minimal one now states what is verified, what does not work and is not claimed to, and defers the product definition to Stage D rather than inventing an answer. | **done** |
| N3 | **No LICENSE, CONTRIBUTING, or SECURITY policy.** Default copyright is all-rights-reserved, so nobody may legally fork, contribute to, or run this — which contradicts the community-owned positioning outright. No disclosure path for security reports either. Fixed: **Apache-2.0** with `NOTICE`, plus `SECURITY.md` (honest response times for a one-person pre-alpha project, and it scopes the known-unfixed list in `VERIFY.md` step 3 explicitly *out* of what needs reporting) and `CONTRIBUTING.md`. Note what this unblocks that is not obvious: **until now nobody could legally fork this to critique it**, which is a precondition for D7. | **done** |

### Stage C — Correctness debt found in the 2026-08-07 audit

Real defects, none of them blocking D, all of them worth fixing once D says what
this is. Sequenced after D deliberately: several change shape depending on the
answers.

| # | Item | Depends on |
|---|------|-----------|
| C1 | **DONE — `localhost`, per D6.** Both installers now default to `http://localhost:8000` and **no** bootstrap router (empty means scout the local network, which does not dial a host that does not exist), with `--scheduler-url` / `--bootstrap-router` to reach another machine explicitly. Two things fell out that the line did not anticipate: the node's own default `scheduler_url` was `localhost:8080`, which is the **node's** port, so an unconfigured node pointed at itself; and **`install.sh --dry-run` printed values the real run did not write** — `localhost:8080` versus the Render URL — which matters because the dry-run is a gate step, so the gate was verifying a lie. Values are now computed once, above the branch. Ratcheted by `tests/test_installer_defaults.py`. | D6 |
| C2 | **DONE — and the last piece was a live security hole, not tidiness.** `consensus.py` was described here (and by me, in `experimental/README.md`) as inert because the deployment is a single instance. **It was not inert.** `ZenohRouter.start()` constructed and started a `RaftConsensusEngine` on every boot, which opened a second Zenoh session and declared a subscriber on `public-intelligence/net/consensus/*` — **a wildcard key with no authentication** — whose handler took JSON from anyone. `AppendEntries` with a higher term made the Scheduler a follower of the sender and applied the sender's entries: `unregister_node` **evicts any host**, `register` **injects one**, and an injected node is dispatched to, so it receives other people's prompts. 2.7 closed this exact shape for telemetry, heartbeats and liveliness — its summary even says *"anyone could evict any host"* — and never touched the consensus plane. Engine and its `is_active()` branches removed; module and tests quarantined. Earlier: `local_boundary`, `transport`, `boundary_engine`, `kv_cache`, `quantization` moved, each of which also had live defects. | N1 |
| C3 | **DONE — on by default.** 2.1's reasoning was right about the deployment it had: a default path on an ephemeral filesystem survives a restart and is wiped by every redeploy, which is durability that looks like it works. D6 removed that deployment, and the measured consequence of opt-in was that **nothing set it, so nothing persisted anywhere** — losing every credit balance on every restart, the one piece of state nothing can reconstruct. Off is now an explicit empty string that logs a warning naming what is lost. Turning it on exposed a second defect: `SQLiteStore` connected in `__init__` and `main.py` builds the ASGI `app` at module scope, so **importing the module created a database file** wherever the process was running. Connection is now lazy and construction is side-effect-free. | D6 |
| C4 | **DONE.** Issued JWTs carry a `kid` and the Scheduler accepts **two** active keys, so rotation is a sequence rather than an outage: add the new key as secondary, sign with it, retire the old one once the last token under it expires. `kid` is a **hint for key selection, never an assertion of validity** — an unknown one falls through to trying every active key and a token verifying under none is refused, which is the standard way a kid-aware verifier turns into a bypass. **The hardcoded fallback key is gone, and its risk had been misjudged:** the argument for tolerating it was that the matching *private* key is not in this repo, so nobody could mint a token it accepts. True, and beside the point — the key came from somewhere, it is a "standard dummy" PEM of the kind that circulates in tutorials, and whoever generated it may hold the private half. An unconfigured gateway now **fails closed** rather than trusting a key of unknown provenance. | — |
| C5 | **DONE — kept, bounded, and described honestly.** D5 settled that the deployment *is* a single instance, so a per-instance limiter is adequate; the field descriptions now say **per-instance** and "abuse dampener", because calling it a quota would claim a guarantee it cannot make. Two real fixes: the limits were constructor defaults **no operator could reach** (now `SCHEDULER_RATE_LIMIT_CAPACITY` / `_REFILL`), and `buckets` grew one entry per tenant and never shrank. Eviction drops only buckets that have **refilled to capacity** — dropping a depleted one would let a tenant reset their own limit by waiting, which is a rate-limit bypass wearing a cleanup costume, and there is a test for exactly that. | D5 |
| C6 | **DONE — and this row was stale, which is the thing this file exists not to be.** `packages/website` has 36 vitest tests across five files (4.1), `package.json` carries `test` and `typecheck` scripts, and `scripts/verify.sh` runs both. `vitest.config.mts` sets `passWithNoTests: false`, so the step cannot go green on zero test files. Pinned by `test_the_gate_checks_the_website`. Original finding: **`packages/website` has zero tests** — `package.json` has `lint` and no `test`. | **done** |
| C7 | **DONE — and this row was stale too.** The gate runs `mypy tests` (which only checks anything because both packages ship a PEP 561 `py.typed` marker — without it mypy answers "missing library stubs" for every import and the step verifies nothing), plus `website lint`, `website types` and `website tests`. Pinned by `test_the_gate_type_checks_the_root_tests` and `test_the_gate_checks_the_website`. Original finding: **The gate does not type-check `tests/` and does not touch the website at all.** | **done** |
| C8 | **DONE.** `packages/shared/` exists and holds `mesh_protocol` and `mesh_auth` as `pi_shared`, with thin re-export shims at the old import paths so ~30 call sites did not have to move in the same change as the code. The byte-identity ratchets are **replaced by a stronger claim** — exactly one copy exists, and the shims stay thin — which needs no drift budget: a pair held at zero is one forgetful commit from drifting, and mesh divergence fails *silently* (the Scheduler simply stops accepting real nodes). Found while doing it: `EXPERIMENTAL_PAIRS` had been declared by C2 and **parametrized over nothing**, so the four quarantined pairs were unratcheted while a commit message said they were. Now merged into one `ALL_PAIRS` parametrisation. Earlier halves: the artifact store's copies went 4 → 1. | C2 |
| C9 | **SUPERSEDED — the persistence gap was not the problem.** `submit_batch_job` **fabricated its results**: every item returned `status_code: 200` with `"[Batch Response for '<your prompt>...'] Completed asynchronously via WAN pipeline"` and `completed_items == total_items`, having contacted no node and run no model. That is ROADMAP N1's defect in a second endpoint, and N1's resolution applies unchanged — **501, and the block deleted rather than guarded.** Persisting this would have made a fabrication durable, not true. 2.4's authentication and tenant scoping are preserved, because they were real fixes to a real hole and are the part that must not be rebuilt from scratch when batch is actually implemented. | C3 |
| C10 | **DONE — now authenticated.** 2.6's argument was that "a marketplace should let a developer see what is servable before obtaining a credential", and its own test closed with *if that judgement is ever reversed, this test is what has to be changed on purpose*. Stage D removed the premise rather than the reasoning: D1 made this invite-only and D8 made it a self-hosted control plane, so the anonymous developer the exception existed for does not exist — anyone who should see the catalogue already holds a credential. Note what did **not** change: the disclosure is still model names only, never which node has what. The exception was reasonable when made; its benefit went away and its cost did not. | D1 |

### Stage 0 — Stop the bleeding

| # | Feature | Status | Depends on |
|---|---------|--------|-----------|
| 0.1 | **Scheduler authenticates to nodes.** The node's `/infer` requires `X-Network-Auth-Token` and fails closed; the Scheduler proxied with no headers, so every real request 401d. Resolved as **per-node** tokens, captured from the registration request and stored outside the `Node` model so they cannot be serialised into an API response. A fleet-wide token remains as a fallback. Both proxy call sites fixed — `openai.py` and `schedule.py`. | **done** | — |

### Stage 1 — Make the core loop work across two machines

| # | Feature | Status | Depends on |
|---|---------|--------|-----------|
| 1.1 | **Node reachability.** Resolved by routing inference over the Zenoh session the node already dials out and holds: the node declares a queryable on `public-intelligence/net/{node_id}/infer`, the Scheduler queries it, replies return over the node's own outbound connection. No inbound port, no relay to operate. Preferred whenever the registry has *observed* that node on the mesh, with HTTP kept as the fallback for same-host and containerised deployments. Authenticated by HMAC proof of possession rather than by sending the node's token, since Zenoh links are plaintext by default. Covered by a real-router end-to-end test, not mocks. See `specs/node-reachability.md`. | **done** | 0.1 |
| 1.2 | **Real hardware advertisement.** Registration hardcoded `{"name": "unknown", "vram_total_gb": 16.0, "vram_available_gb": 16.0}` for every node, so matchmaking filtered and scored against fiction. Now measured on the host by `node/core/hardware.py`: NVIDIA via `nvidia-smi`, else Apple Silicon unified memory (Metal genuinely allocates from it), else `cpu-only` at 0 GB. `NodeInfo` carries a real `gpu`; `ram_total_gb` comes from psutil. Scheduler `GPUInfo.vram_total_gb` relaxed `gt=0` → `ge=0`, since that invariant held only because every node lied to satisfy it — a CPU-only node is now representable and is filtered out of any task with a VRAM floor. Every probe degrades to `cpu-only` rather than blocking startup. `GET /nodes` also gained `reachability` (`mesh`/`http`), derived from the registry, so a `127.0.0.1` `ip_address` no longer implies dialability. See `specs/real-hardware-advertisement.md`. | **done** | 1.1 |
| 1.3 | **Real heartbeat metrics.** Heartbeats returned five constants marked "(placeholders)". Two live consequences, both now covered by tests that pin the old behaviour: every node was excluded from any task carrying `min_vram_gb` (the matchmaker prefers the heartbeat's `vram_available_gb`, always `0.0`), and every node scored identically at `0.215`, so selection was really "first registered" and a saturated node was as likely to be picked as an idle one. Now measured via `detect_host_metrics`, sharing `_probe_gpu` with registration so the static and live figures cannot disagree. Apple Silicon GPU utilisation comes from `ioreg` (no sudo needed); `queue_length` is the real queue depth. **The Scheduler needed no change** — it was always correct and was being fed constants. See `specs/real-heartbeat-metrics.md`. | **done** | 1.2 |
| 1.4 | **Model catalogue is truthful.** `list_models()` had exactly one caller — `Runtime.start()` — so the catalogue froze at node startup. An `ollama pull` was unroutable and an `ollama rm` left the Scheduler advertising a model whose weights were gone, then dispatching to it; restarting the node fixed neither, because re-registration is a create that answers 409 and heartbeats carry no model list. The node now re-reads Ollama on `model_refresh_interval_seconds` (default 60) and pushes to a new `PUT /nodes/{id}/models` **only when the names changed** — a reorder or a size change is not a change. An unreachable Ollama keeps the previous catalogue rather than unadvertising the node, and a failed push is retried rather than assumed. A 409 at registration now triggers an immediate push, which is what makes a restart corrective. Also removed `Settings.hosted_models`: a config-declared model list, documented in `.env.example`, that did not control what the node advertised. See `specs/truthful-model-catalogue.md`. | **done** | 1.2 |
| 1.5 | **MECHANISM EARNED 2026-12-09, in kernel network namespaces; an ISP's NAT is still unearned.** `scripts/verify_nat.py` ([D24](docs/decisions/D24-what-counts-as-crossing-a-nat.md)) puts a real Scheduler on one side of an `iptables` MASQUERADE NAT and a real Node behind it. It first measures the boundary: the home side's connections arrive from the NAT's address, and the public side cannot connect in even with a route. Then the node registers and serves a non-streamed and a streamed completion over its own outbound mesh session, and the Scheduler's log shows no HTTP dial. A negative control turns mesh inference off. The Scheduler's HTTP dial to the node's real address then fails, and the run fails if it does not. Three mutants were each caught by the step meant to catch them: no MASQUERADE, no DROP, and a NAT that lets inbound through with the boundary step disabled. The gate runs it as root, and in CI through `sudo -n`; elsewhere it is UNVERIFIED. Running it found a real defect: a Zenoh close that timed out on the unreachable peer aborted the Scheduler's shutdown before the store was closed (fixed; `test_shutdown_survives_a_stuck_mesh.py`). **Still unearned:** carrier-grade or symmetric NAT, UDP, real latency and loss, and a public upstream with TLS (N3). A host on a genuinely separate network (a phone hotspot) is still the definitive test. `docker-compose.test.yml` now runs in CI (the compose job), on one Docker network with no NAT. |
| 1.6 | **Node survives a Scheduler outage.** `runtime.start()` let `SchedulerError` propagate out of the FastAPI lifespan, so uvicorn reported "Application startup failed. Exiting." and a host booting during a Render cold start got no process at all. Registration failure is now non-fatal: the node starts, serves its own API, and a background task retries with exponential backoff and **full jitter** (the fleet all retries the moment a Scheduler returns, so plain backoff would land a synchronised herd on it), capped at `registration_retry_max_seconds`. **Widened past "at boot" deliberately**: `/heartbeat` 404s for a node the registry has lost, and the registry is an in-memory dict, so *every* Scheduler restart made *every* node heartbeat into a 404 forever with no recovery but a manual restart. A 404 heartbeat now re-arms the same retry path. Only `SchedulerError` is survivable — a bug in the node still aborts startup. `SchedulerError` gained `status_code`, replacing a `"409" in str(e)` check that also mistook any 500 whose body mentioned 409 for "already registered". See `specs/scheduler-outage-resilience.md`. | **done** | 0.1 |

### Stage 2 — Survive contact with reality

| # | Feature | Status | Depends on |
|---|---------|--------|-----------|
| 2.1 | **Persistence.** `NodeRegistry` and `CreditLedger` were in-memory dicts; every restart lost the fleet and every balance. Both now write through to a `SchedulerStore` (`Protocol`, SQLite implementation, stdlib only) and reload at startup. **The framing in this line was stale and is corrected in the spec:** since 1.6 a node re-registers itself when its heartbeat 404s, so the registry is *reconstructible* and losing it is a recovery window — the **ledger is the unrecoverable half**, because nothing but the Scheduler ever knew a balance. Persisted: nodes, and the per-node credentials without which a restored fleet only 401s. Deliberately **not** persisted: heartbeats, telemetry, `_mesh_nodes`, dampeners. The rule is *persist facts, not observations* — mesh reachability is evidence of a Zenoh session that died with the process, and restoring it would make dispatch prefer a queryable that no longer exists, paying the 5s first-reply timeout on every request. Off by default: a default path on an ephemeral filesystem (Render free tier) survives a process restart and is wiped by every redeploy, which is durability that looks like it works. `create_app()` never reads the setting, so no ambient `.env` can point the test suite at one shared database. See `specs/scheduler-persistence.md`. | **done** | 1.1 |
| 2.2 | ~~**Rotate `TELEMETRY_SECRET_KEY`.**~~ **Superseded by 2.7, which is now done.** The default is a constant published in this repo, in both services, so anyone can forge telemetry for any node and steer matchmaking. But rotating it closes nothing: the mesh heartbeat path next to it takes no authentication at all and reaches the same registry state, and the key is fleet-wide symmetric so any participant can forge for any other node regardless. See 2.7. | **superseded** | — |
| 2.3 | **Fix CORS.** **This line's own premise was wrong, and the truth was worse.** It said `allow_origins=["*"]` with `allow_credentials=True` is "rejected by browsers" — i.e. that it failed *safe*. Measured against the real middleware: Starlette does not send a wildcard when credentials are enabled, it **reflects the caller's own `Origin`** and sets `allow-credentials: true`. So it worked perfectly, for every origin that asked, in both services — and with `allow_headers=["*"]` any page could preflight an `Authorization` header and read the reply. The cost is not session riding (these APIs use header tokens, not cookies) but the *unauthenticated* surface: a Scheduler on localhost or a private network was readable by any page an operator visited. Now an explicit allowlist, and with none configured the middleware is **not installed at all** — correct for every current deployment, since every browser fetch in `packages/website` goes to a same-origin Next.js route that reaches these services server-side. `*` in the list is a startup error naming the reflection behaviour, so the trap cannot be walked back into. See `specs/close-the-open-http-surface.md`. | **done** | — |
| 2.4 | **Authenticate `/v1/batch`.** Both routes had no auth dependency while their sibling `/v1/chat/completions` required an RS256 JWT. Now both take `Depends(verify_jwt)`. Authentication alone would have meant "any valid token reads every batch", because a batch carried no owner — so a batch now records the submitting `tenant_id` (outside the response model, like the registry's per-node tokens) and another tenant gets **404, not 403**, with an identical body template: 403 would confirm the id exists and make the endpoint an enumeration oracle. Also fixed here because 2.4's own rejection test depended on it: `verify_jwt` used `Header(...)`, so a request with no `Authorization` was rejected by FastAPI as a **422 validation error** rather than a 401 — on every route depending on it, including the gateway's main one. `_BATCH_TASKS` moved from module scope to `app.state`, **which unblocks the batch persistence 2.1 deferred**. Note: `submit_batch_job` still fabricates its results and dispatches nothing — this secured a stub, it did not implement it. | **done** | — |
| 2.5 | **Node eviction is trustworthy.** **This line carried two wrong claims over its life, both corrected rather than inherited.** It first said stale-eviction "now applies correctly" when nothing aged nodes out at all — 2.7 built that mechanism. What survived was the original complaint in its final form: `unregister_node` returned `None`, so the router logged `zenoh_node_evicted_stale` on the strength of having *asked*, and on the consensus path asking does not touch the registry at all. The removal methods now report whether the node is actually gone — and on the consensus path, where a dropped or election-lost proposal is indistinguishable from an applied one, they report whether the node is absent *afterwards* rather than claiming to have removed it. A removal that changed nothing logs a warning instead of a success. The graceful `DELETE /nodes/{id}` path, which said nothing at all, now logs too, so "where did node X go" is one grep rather than an inference from absence. See `specs/eviction-reports-what-it-did.md`. | **done** | 2.1 |
| 2.6 | **Authenticate the read surface.** `GET /nodes`, `/nodes/{id}`, `/nodes/telemetry`, `/nodes/{id}/telemetry` and `/status` took no auth dependency at all, so anyone who could reach the Scheduler got every hostname, IP, region, GPU model, model catalogue and **live decrypted per-node metric**. **This line named five routes and missed the two that mattered most:** `/nodes/telemetry` returns the whole `_telemetry` dict — the data 2.7 had just spent a protocol change protecting *in transit*. Authenticating the mesh while serving the same metrics to anyone over HTTP was half a fix. All now carry `verify_auth_token`, the dependency their siblings in the same routers already had. `/health` and `/health/ready` stay public (probes; one that needs a secret reports unhealthy when the secret is wrong) and `/v1/models` stays public as a stated judgement — a marketplace should let a developer see what is servable before obtaining a credential, and it discloses names only, not which node has what. The durable part is a **route-inventory ratchet** that fails when any new unguarded route appears off an explicit allowlist, so the next one is caught when it is added rather than two roadmap items later. See `specs/authenticate-the-read-surface.md`. | **done** | — |
| 2.9 | **Lint the cross-package tests, and catch implicit text encodings.** Both gaps found the hard way: 2.7 passed the local gate and the pre-push hook, then failed CI on all three Windows legs, because `Path.read_text()` with no encoding resolves to the platform default — UTF-8 here, cp1252 there — and one non-ASCII byte in a scanned file broke it. (a) `scripts/verify.sh` linted `./packages` and **never looked at the root `tests/` directory at all** — the wire contract, every ratchet, the installer checks — so a whole directory sat outside "the only definition of does this pass" while appearing to be inside it. Now linted and format-checked using the scheduler package's config rather than a third copy of it. (b) Ruff's `PLW1514` is enabled via `explicit-preview-rules`, so exactly one preview rule activates rather than every preview rule in the selected categories. It found **2** violations, one of them production code (`open("/proc/meminfo")` on the Linux telemetry path). `tests/` had 7 real lint errors, not the 22 I first reported — that count came from running ruff at its default line length instead of this repo's, and is corrected here. Gate is 15 checks, up from 13. See `specs/lint-the-tests-and-the-encodings.md`. | **done** | — |
| 2.10 | **DONE — deleted, not made honest.** The prior question this line raised answered itself: the autonomous orchestrator is on this file's own "deliberately not in v1" list, so making the claim truthful would have left ~170 lines of unreachable code serving a feature the product has decided not to have. Both copies and `api/webhooks.py` are gone, with a ratchet in `test_read_surface_auth.py` that fails if either module returns. Original finding: **The orchestrator claims verification it never ran.** `AutonomousOrchestrator.execute_mission` returns `verification_passed=True` and a body reading "Closed-loop tri-factor verification (pytest, ruff, mypy) passed cleanly" — for a pure stub that formats strings and runs none of them. Found while doing 2.6. It is currently unreachable (`create_app` does not mount the webhooks router), which bounds the harm but not the dishonesty: this is precisely the class of claim `docs/ROADMAP.md` was superseded for making. The prior question is whether the orchestrator and its webhook belong in v1 at all, given the autonomous orchestrator sits on this file's own "deliberately not in v1" list — deleting them may be the right fix rather than making the stub honest. | **done** | — |
| 2.8 | **The installer actually installs.** `install.sh` exited 1 on its first write — the monorepo migration renamed `Node/` to `packages/node/` and left `install.sh`, `scripts/launch_host_node.sh` and both `install.ps1` copies pointing at the old layout. **Nobody could install a node on macOS or Linux, and CI was green over it for two days**, because the only installer check was `install.sh --dry-run` and every step of that script returns early in dry-run mode *after printing what it would do*. Windows was worse than broken: `install.ps1` found no `pyproject.toml` at the repo root, fell through to its clone branch, and installed the **archived pre-monorepo repo** — no error, just a node frozen before 1.4, 1.6, 2.1, 2.3 and 2.4. A second `install.ps1` under `packages/node/` had drifted into never generating `NODE_NETWORK_AUTH_TOKEN`, which the control API fails closed without (0.1), so that copy produced a node serving nothing; deleted. The fix that matters is not the paths but `scripts/verify_install.sh`, a gate step that runs the installer for real against a throwaway copy and asserts the result imports — **its first run immediately found a third bug** the dry-run never could: `packages/node` imported `structlog` and `httpx` without declaring them, resolving only because the shared dev venv has both. See `specs/installer-actually-installs.md`. | **done** | — |
| 2.7 | **Authenticate the Zenoh mesh ingress.** Supersedes 2.2 ("rotate `TELEMETRY_SECRET_KEY`"), which closes nothing. All three mesh inputs were forgeable by anyone who could reach the public bootstrap router: telemetry signed with a key whose default is a constant published here; heartbeats accepted as **plain unsigned JSON**; and — the worst — liveliness, where a DELETE took the node id from a key expression *the publisher chose* and called `unregister_node`, so **anyone could evict any host**. Now every message that changes registry state is an AES-256-GCM envelope keyed on that node's own `NODE_NETWORK_AUTH_TOKEN`, which the installer already generates per install and the Scheduler already stores at registration — closing the insider case a fleet-wide secret never could. Liveliness stops mutating state entirely: an unauthenticated signal may accelerate a check, never perform a write. **Absorbed the core of 2.5**, because removing the deathrattle's write without a time-based replacement would have traded an eviction hole for dead hosts advertised forever. See `specs/authenticated-mesh-ingress.md`. | **done** | 0.1 |

### Stage 3 — A stranger can actually use it

| # | Feature | Status | Depends on |
|---|---------|--------|-----------|
| 3.1 | **DONE.** `POST /v1/credentials` issues an RS256 JWT carrying the `tenant_id` claim the gateway requires and a `kid` so C4's rotation applies. Guarded by the **fleet credential, not by a JWT** — a JWT-guarded issuance endpoint lets any holder mint tokens for any tenant, which is privilege escalation dressed as a feature, and there is a test asserting a valid requester token cannot mint another. Deliberately **not self-service**: under D1/D4 this is invite-only, and issuing a credential is the human decision admission control exists to be. **There is no revocation**, because JWTs are stateless and adding one would mean a lookup on every request; the mitigations are a server-enforced TTL cap (asking for a decade gets 30 days) and key rotation as the blunt instrument. Said plainly in `docs/ACCEPTABLE_USE.md` rather than implying a revoke button exists. | **done** | 2.1 |
| 3.2 | **DONE, and the framing in this line is now wrong.** D2 cut payouts, so metering is *not* a prerequisite for billing — it exists for the three things that survived that decision: a host seeing what their machine did, an operator investigating abuse, and fair quota. **`UsageRecord` cannot hold prompt or completion text**, enforced by `extra="forbid"` on a closed model with no free-text field plus `tests/test_metering_privacy.py`, which also inverts the check (every string field must be a known identifier) so a future field named `note` fails too. That is the one part of D3's data-protection position that is a property of the code rather than of the deployment. Failed dispatches are recorded with `succeeded=False` and credit nobody. | **done** | 3.1 |
| 3.3 | **DONE.** The ledger was instantiated but **had no caller** — `record_host_contribution` was unit-tested and never invoked by the running application, which is why hosts accrued nothing. Now called on every successful completion, streaming and non-streaming. Streaming needed a `finally` around the generator, because the response has already started and there is no return statement to hang accounting on; without it the default path for any chat UI would have been invisible to both the meter and the ledger. Metering failure is non-fatal — a broken accounting system must not turn a completion the requester already received into a 500. **Credits are contributed, not earned** (D2). | **done** | 3.2 |
| 3.4 | **DONE.** The dashboard now shows what the host's machine served and what it **contributed**, reading `GET /api/usage?node=`. The word is *contributed*, never *earned* — D2 cut redemption, and `formatCredits` is a named export with a test asserting no currency symbol, because the language IS the product decision. Two other things the panel refuses to blur: an unreachable Scheduler renders as "unavailable", **not** as zero contributed, and a node that has served nothing shows `—` for its failure rate rather than a healthy-looking 0%. Totals are labelled as a window, since they come from a bounded tail. | **done** | 3.3 |
| 3.5 | **DONE.** `install.sh` now writes `packages/website/.env.local` with the **same** `NODE_AUTH_TOKEN` it just generated for the node, so the dashboard credential is never hand-copied between two files. Proved by running the real installer against a throwaway copy and comparing the two files — a dry-run cannot show that two files agree (2.8). Also fixed the requester half: the playground called its JWT field *"Optional custom RS256 Bearer JWT"*, which is false — the gateway has always required one and since C4 an unconfigured Scheduler refuses everyone. It now says **Required** and names where to get one. Found on the way: `public-intelligence-node` was a **tracked, dangling** symlink to `Node/.venv/`, broken in every fresh clone since the monorepo migration; it is a build artifact and is now ignored. | **done** | 1.1 |
| 3.6 | **DONE.** The `docs/` half was N2; this is the **website**, which was still the loudest source of the claim. Its landing page said *"The core distributed infrastructure is realized"* — the exact sentence pattern this project audits itself for — and led with "decentralized AI infrastructure", which D5 retired because the coordinator is a single point of trust. Both replaced, and the milestone block now names what is **not** true: no node on a separate machine has ever served a request. `docs/OPERATING.md` and `docs/ACCEPTABLE_USE.md` ship the operator-facing half, including the gaps — invite codes and D1's canary are decided and unimplemented, and the node writes generated completions to disk with no retention policy (no longer true: that store was deleted with the task queue on 2026-08-23; completions are memoized in memory only, `packages/node/src/node/core/completion_cache.py`). | **done** | — |

### Stage 4 — Confidence to leave it running

| # | Feature | Status | Depends on |
|---|---------|--------|-----------|
| 4.1 | **DONE.** 36 vitest tests across the three proxy routes, the contribution panel and the SSE parser. The parser was the point: it lived inline in `playground/page.tsx` tangled with React state setters, and it is the one place on the website where being subtly wrong is **invisible** — a dropped delta reads as the model not saying that word. Extracted to `lib/sse.ts` and tested against the cases that produce a plausible-but-wrong transcript: a chunk boundary mid-line, `data:` with no space, a whitespace-only delta dropped as falsy. Fixed while extracting: the old `catch` appended the **raw malformed line** to the transcript, so a bad frame showed `{"choices":[{"delta":` to the user as model output. Earlier: the chat proxy was sending the fleet secret as a Bearer JWT. | **done** | — |
| 4.2 | **DONE — the alerting half is now `scripts/watch_scheduler.py`, and it is a separate process for the reason this line already gave.** A background task inside the Scheduler cannot report that the Scheduler is down, which is the failure an operator most needs to hear about; it would be silent in exactly the case it exists for. The watcher polls `/metrics`, applies rules, prints one JSON object per poll, and exits 0/1/2 so a cron line is a health check. Two things it refuses to do: an **empty window is `idle`, never `ok`** — `/metrics` reports `failure_ratio 0.0` when it holds no requests, because 0/0 renders as 0, so the naive check calls a network that has served nothing flawless — and a **ratio rule fires only after consecutive breaches over a minimum sample**, because a one-poll blip that pages someone is the concrete mechanism by which an alerter becomes noise. A rejected token reports `unauthorised`, not `unreachable`, so a wrong credential does not send someone to restart a healthy service. **Delivery is out of scope**: it prints, and something else decides what that means. See `specs/something-outside-the-process-notices.md`. Original line: **PARTIAL — aggregation done, alerting deliberately not.** `GET /metrics` reports request counts, token totals, per-node distribution and the **failure ratio** an operator actually watches, so something other than CI can notice breakage. JSON rather than Prometheus text format on purpose: an exposition endpoint implies a scrape contract (naming, label cardinality, HELP/TYPE) and getting that subtly wrong is harder to notice than not having it; adopting it later is a serialiser change. **Alerting is not here and is not pretended** — something outside the process has to poll and decide. Every counter is labelled as windowed, because a figure read as all-time that silently resets when the buffer wraps is worse than no figure. | **done** | 2.1 |
| 4.3 | **DONE — tested end-to-end, and the behaviour was already right.** Seven tests covering an empty fleet, a model nobody hosts, a node refusing, Ollama unreachable, a node dying mid-stream, and the rate limit. Every one passed on first run, which is the honest outcome to report: 4.3 said "partly handled, never tested", and the gap was the verification, not the code. Mutation-checked so they are not vacuous — substituting a different model when the requested one is absent, and swallowing a mid-stream failure into a clean `[DONE]`, both fail. Those two are the ones that matter: they are the failure modes that would return something **plausible** rather than something wrong. | **done** | 1.5 |

---

## Definition of done for v1

**Stage D answered, N1–N3 fixed, and all of Stages 0–3 at done** — plus this
specific walkthrough passing on real hardware, unassisted.

Stage D is listed first on purpose. Step 3 below assumes a developer *wants* to
send this request (D8), step 5 assumes a credit is worth something (D2), and the
whole walkthrough assumes the answer arriving in step 4 was really produced by
that node rather than fabricated (D1). Those assumptions were load-bearing and
unexamined for the first eight roadmap items; they are now explicit.

Note also that steps 1–4 currently cannot happen at all: the installer points at a
Scheduler and a bootstrap router that do not resolve (D6/C1).

The walkthrough:

1. A person on a home connection runs the installer on a machine with a GPU.
2. Their node appears in the Scheduler registry with its **real** GPU, VRAM, and
   model list.
3. A developer on a different network, with a credential they obtained
   themselves, sends an OpenAI-compatible request naming a model that host serves.
4. The request reaches that node, Ollama runs it, tokens stream back.
5. The host sees the request in their dashboard and their credit balance increases.
6. The Scheduler is restarted; hosts and balances survive.

Stage 4 is not a gate for v1, but 4.1 should land before anyone else depends on
the dashboard.

---

## Deliberately not in v1

Layer sharding and split-inference · FP8 activation compression · speculative
decoding · KV-cache checkpointing and pipeline restitching · Raft multi-node
consensus (single instance is the deployment; the code stays, unexercised) ·
Apple Silicon-specific scheduling · fiat payment rails (credits accrue; cashing
out is v2) · the autonomous agent orchestrator.
