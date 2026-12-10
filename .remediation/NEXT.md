# NEXT

> **Frozen on 2026-12-10.** The audit ended with the v1.1.0 finish line (`ROADMAP.md`).
> No further rounds will run; this file and the ledgers are kept as a record.

## End of every round: re-check the tool rows and the model citations (required)

After the **last code commit** of a round, and before the final docs commit and gate:

```bash
.venv/bin/python .remediation/scripts/build_ledger.py
.venv/bin/python .remediation/scripts/recheck_tool_rows.py
.venv/bin/python .remediation/scripts/recheck_model_citations.py
```

Both must print `0 mismatch(es)`. `recheck_model_citations.py` (added 2026-11-25,
after M-cc24ce0056 cited install.ps1 :450 and :529-536 for code at :466 and :545-552)
checks every `path:N` / `path:N-M` in a closed model row's evidence: the file exists,
the lines are in bounds, and a snippet recorded with the citation is within 10 lines
of it. Bounds alone cannot catch a moved line, so **write the snippet**:
``install.ps1:466 `-WorkingDirectory $NodeDir` `` (a backtick span right after the
citation, or right before a parenthesised one). Grammar in the script's docstring.

**Since 2026-11-26 a snippet is required, not optional, on new rows.** Every
fixes.jsonl row from line 2659 (`STRICT_FROM_LINE` in the script) fails if any
citation has no snippet, or if its snippet is not within 3 lines of the cited line.
Older rows stay bounds-checked. **Since 2026-12-05 each strict row is checked at the
commit that appended it** (`git blame` on fixes.jsonl) **and the latest row per id also
at the working tree**: a re-cite appended after a move fixes the move, and a later row
cannot hide an earlier wrong citation. Prose that mentions an old line must use the history
grammar (`was path:N`), or it is read as a citation. A path that normalises out of the
repo (`../website-PublicIntelligence/...`) prints as `EXTERNAL ... not checkable` and
is skipped, the same in a worktree as in the main checkout.

It re-runs ruff, bandit or mypy --strict for every closed tool row (`wont_fix`,
`not_reproduced`, `fixed`) on the current tree. It fails when a `wont_fix` is no
longer reported, when a `fixed` or `not_reproduced` row is still reported in its
function, or when a cited line is not a current hit in the same function. Fix every
mismatch by appending a row to `fixes.jsonl`, rebuild, and re-run until it prints
`0 mismatch(es)`. Then commit and gate. Three verifier rounds in a row failed on
evidence that a later commit had made stale. Each time the evidence was right when
it was written.

It is **not** in `scripts/verify.sh` on purpose. Tool versions differ between
machines, so the same tree can give different hits, and the gate must mean the same
thing everywhere. Cite lines as `path/file.py:N in func()` so the checker can read
them; see the script's docstring for the grammar.

## Counting what remains: paste `remaining.py`, never hand-count (required, 2026-12-06)

```bash
.venv/bin/python .remediation/scripts/build_ledger.py
.venv/bin/python .remediation/scripts/remaining.py
```

Every "remaining" / "open" figure in this file from now on is **pasted output of
`.remediation/scripts/remaining.py`**, never computed by hand or by a one-off script.
Earlier rounds each used their own classifier (`/tmp/pi_tools/count.py` and others),
the numbers differed from round to round, and open rows fell between them; the
verifier on 98bd04a found that. The areas (shipped, tests, docs, experimental,
agent-notes, other) and their rule order are in the script's docstring and pinned by
`tests/test_audit_remaining.py`.

## Merge notes

**D15–D18 belong to dev/v1-completion; this branch's former D15 is D19.** Renumbered
2026-11-24 (`docs/decisions/D19-no-plaintext-dial-off-the-lan.md`). Ledger rows written
before then that say "D15" about the plaintext dial have corrected rows appended in
`fixes.jsonl`; the old rows are left as written.

**Package docs stay historical; keep the dev branch's corrections too (decision,
2026-11-19).** The eight files `packages/{node,scheduler}/docs/{DECISIONS,ROADMAP,
STATUS,VISION}.md` carry a "Historical, not maintained" header on this branch. They
duplicate the root `ROADMAP.md`, `STATUS.md` and `docs/decisions/`, and nothing
user-facing links to them. The dev branch edited 6 of them in place to remove false
claims. **At merge, keep both:** this branch's historical header and the dev
branch's in-place corrections. Do not resolve the conflict by taking either side
whole. This branch makes no further edits to those eight files.

**Dashboard files changed on both branches (2026-12-04).** This branch edits, line-local:
`packages/website/src/components/telemetry-gauge.tsx` (card title, two labels, the
cipher badge, the eviction and dampener rows, the transport row),
`telemetry-gauge.test.ts` (one comment), `sandbox-log-viewer.tsx` (two footer spans)
and `src/app/dashboard/page.tsx` (one sentence), plus two new test files
(`telemetry-gauge-labels.test.tsx` additions, `sandbox-log-viewer-labels.test.tsx`).
dev/v1-completion also changed dashboard files. At merge, keep the dev side's
structure and re-apply these as the rule "no constant shown as a live reading": the
new tests say exactly what must not render.

**scripts/verify.sh changed on this branch (2026-12-05), line-local.** dev/v1-completion
also edits it. This branch adds one block right after the `compile under $other` loop
(the `for v in 3.11 3.12` loop: `venv under`, `pytest (node|scheduler|root e2e) under`
each older interpreter, via the new `scripts/compat_venv.sh`) and appends
`scripts/compat_venv.sh` to the shellcheck file list. At merge, keep both sides and
re-apply those two hunks; `tests/test_gate_runs_suites_under_older_pythons.py` says
what they must do. The fake gate tree in `tests/test_verify_gate_records_what_it_ran.py`
gained stubs for them (`_tree`).

## Decided 2026-11-22/23 (were open questions)

- **API docs routes: off by default** (52698cc). `create_app(api_docs=False)` mounts no
  `/openapi.json`, `/docs`, `/docs/oauth2-redirect` or `/redoc`; `SCHEDULER_API_DOCS=true`
  turns them on and logs `api_docs_enabled` at startup. `UNDECIDED_FRAMEWORK_ROUTES` is
  gone. Spec: `specs/scheduler-api-docs-off-by-default.md`; docs/OPERATING.md says so.
- **A re-install replaces a known-dead pre-D6 default** (a544378): install.sh and
  install.ps1 replace a `NODE_SCHEDULER_URL` / `NODE_BOOTSTRAP_ROUTERS` naming
  `public-intelligence.net` or the old Render URL with the explicit value or today's
  default, and warn. install.ps1 is checked statically only. Spec:
  `specs/rerun-replaces-dead-defaults.md`; D6 updated.
- **Stale text corrected** (b71fdd3): the CreditLedger docstring and a main.py comment;
  the EchoBackend sentence in CLAUDE.md and `.claude/rules/node.md`.

**Still open, needs a decision:** `.claude/settings.json` denies `Read(./.env)` and
`Read(./.env.*)` at the root only, so `packages/node/.env` is not denied to the Read
tool. Widening it is a permission change (M-08f4450cef recorded it).
README.md:148-155 still describes `Runtime._worker_loop` and `inference_backend` in the
present tense (deleted in 059358c); ROADMAP.md:24-30 quotes the same finding. No ledger
row; not edited.

## State

**Audit phases 0, 1 and adjudication are complete (2026-10-31). Phase 2 — fixing —
is under way (spec: `specs/audit-phase2-fixes.md`).**

Phase 2 progress, 2026-11-03: of the 69 open HIGH findings in shipped non-document
files, 68 have an outcome in `fixes.jsonl` -- 58 fixed (each with a test seen
failing first), 5 not reproduced, 5 won't fix (with reasons; mostly the unbuilt
split-inference path). One is open and needs a human: M-c6791e8e03 is in
`packages/scheduler/.env.example`, which agent sessions are not permitted to read.

Medium tranche, security first (2026-11-03, later session): `fixes.jsonl` now holds
119 outcomes, 29 of them new in 22fbaeb..1237de5 (16 fixed, 11 wont_fix, 2
not_reproduced; counted with `git diff 22fbaeb..1237de5 -- .remediation/fixes.jsonl`,
correcting a session report that said 36 / 21 / 13). Batches done, one commit each, gated: node-id key-expression injection;
request size bounds; SQLite file mode (node tokens stay recoverable -- the Scheduler
presents them -- `wont_fix`); JWT `iss`/`aud` (tokens minted before this must be
re-issued, see docs/OPERATING.md); canary release-on-one-pass and first-model-only
probing; split-inference dead code `wont_fix`; Docker sandbox hardening.

Measured before the 2026-11-04 session: open medium 696 (98 `security`); in
`packages/*/src`, 19 open medium security model findings plus 14 bandit ids.

2026-11-04 session, 4 commits (29f987a, 7ce5679, 3a71cdf, 534596f), each gated
PASS: 23 new outcomes -- 11 fixed, 2 not_reproduced, 10 wont_fix.
- Bandit (all 14 ids closed): probes resolve sysctl/vm_stat with `shutil.which`, no
  shell, `timeout=5`; three `except: pass` probes now log. B404 and B311 `wont_fix`
  (import advisory / jitter, not crypto); hardware.py B603 not reproduced.
  Corrected after verifier FAIL: the B603 rows of T-b078a0a901, T-9b0ccb9495 and
  T-42b0c3d1a9 are `wont_fix`, not fixed -- bandit still reports B603 at the helpers
  the calls moved into (apple_silicon.py:18, telemetry.py:23); argv is a resolved
  absolute path plus constants, no shell. Their B607 rows, and T-2332afa428's B605
  and B607, are fixed. So of the 23 outcomes above, 3 rows moved fixed -> wont_fix.
- M-7e5cb7210c fixed: a liveliness DELETE now honours registration grace.
- M-05a7f138c8, M-48d5958547, M-5157b94003 fixed at the Scheduler: hostname is a
  name; IPv6 scope ids are refused (`::1%x@evil.example` reshaped the dial URL);
  `_HOSTNAME` used `match`+`$` and accepted a trailing newline.
- `wont_fix`: M-a1137a5cf7 (D4), M-8e5f72a6ee (D2, no payout), M-d27c3d531d (env
  access is already a superset; unset token fails closed), M-99c399aa67 (no
  attestation in v1, figures bounded). M-8493d0b047 not reproduced.
- Also: `test_quarantine_survives_reregistration.py` (seen red under a
  `canary.forget()` mutation); install.ps1 sanitises COMPUTERNAME like install.sh
  (static test, no pwsh available); `build_ledger.apply_fixes` applied an outcome
  to only one row of an id shared by two tool codes -- 4 rows had stayed open.
  The first repair applied it to every row of the id, which closed B603 rows bandit
  still reports. Now a fix for an id spanning several `tool_code`s must name one
  (`"tool_code"` in fixes.jsonl) or the build raises; 16 ids span >1 row, 15 of
  them more than one code (T-9828ee0d58: 46 ruff aggregates; T-c1731c087d: 13 npm).

Measured after: open high 1, open medium 687 (89 `security`). In `packages/*/src`:
**10 open medium security model findings, 0 bandit rows.** All 10 need a decision:
- Fleet-token-only reads with no caller identity: M-642ca0b9d6 (telemetry),
  M-e46b9782dd + M-b410ca7d39 (usage per node), M-9522e4072b (canary summary),
  M-414fefde62 (/status inventory). The dashboard reads these with the fleet token
  (packages/website/src/app/api/{telemetry/all,usage,status}), and the live deploy
  repo is outside this one, so requiring X-Operator-Token breaks it. Needs a human
  call extending D10 to reads, then a coordinated website change.
- Mesh replies unauthenticated / unbound to the request: M-3afdc606b9, M-365255e071,
  M-4d69734489, M-8e03a8befd. A sealed, nonce-bound reply envelope in `pi_shared`,
  produced by the node's mesh server and checked by the Scheduler's client.
- M-70bfa11d56 (node accepts plain-http scheduler_url): requiring https breaks the
  self-hosted LAN default (D6) and docker-compose.test.yml (`http://scheduler:8000`).
  Needs a decision on what counts as a trusted transport.

Then the remaining open medium in shipped code, then `disputed`.

2026-11-05..09 session, non-security medium in shipped code: 5 commits, each gated
PASS (60cc3b2, 3bc3e1c, f4a5e3d, 51a38bc, 81f619b). 40 new outcomes -- 36 fixed
(each with a test seen red first), 2 not_reproduced, 2 wont_fix:
- 60cc3b2 figures: NaN/inf refused in node models; GPUInfo free <= total (both
  services); VRAM ratio clamped in scoring; non-finite duration accrues nothing;
  degenerate rate limits refused; non-list list settings raise. M-0129b1402e not
  reproduced (pydantic-settings reads SCHEDULER_<field> too).
- 3bc3e1c node probes: cancelled nvidia-smi is reaped; all GPUs counted; '[N/A]'
  keeps the card; memsize fallback; Apple probe off the loop; Ollama context-length
  key and streamed 404. M-0af2900997 wont_fix (documented cpu_percent trade-off).
- f4a5e3d gateway streaming: release on every exit; closing response cleans up a
  body that never started; inner generator closed; metering shielded from a
  disconnect (it was losing the record); TokenStream closes an unread mesh query;
  HTTP non-200 is a 502 before headers; [DONE] skipped.
- 51a38bc node runtime: telemetry stop/start race; stop during start; registration
  retry survives unexpected errors; digests seeded and merged. M-facd5d768c not
  reproduced; M-20ced82e55 wont_fix (max_events is test-only).
- 81f619b installer/scripts: unknown flag exits 2; env rewrites literal (awk, not
  sed); dashboard gets the kept credential; mint_invite actions exclusive; status
  generator: exit 5, '|' in subjects, in-progress CI UNVERIFIED.

Known follow-ups found on the way, not done:
- (Done 13ed62a/083fceb) install.ps1's `-replace` writes -- every .env rewrite now
  goes through Set-EnvLine. Static tests only; no pwsh here.
- M-d7f923f450 (mesh server in-flight snapshot gap) left open: shutdown-only, and a
  deterministic test needs a thread-interleaving harness.
- scripts/verify.sh stamps the fingerprint after the checks (M-7e00c6d3c0) -- do not
  edit the tree while a gate runs. Left open; it changes the gate itself.

Measured after (same definition as above: model findings, shipped non-document
files): open high 1, open medium 647 (89 `security`, unchanged). Non-security open
medium in `packages/*/src`, `scripts/` and installers, all sources: 367 (298 model,
69 tool; mostly BLE001/TRY400 ruff rows -- style, good wont_fix candidates).

2026-11-09..10 session, open medium in shipped code: 7 fix commits, each gated
PASS (083fceb, aaf9bde, 0adf3e2, 861726f, e4eac30, e4ee732, 390a023). 51 new
outcomes, counted with `git diff 13ed62a..390a023 -- .remediation/fixes.jsonl`:
43 fixed (each test seen red first and red under a mutation of its fix), 8
not_reproduced, 0 wont_fix.
- 083fceb installers: install.ps1 Set-EnvLine appends a missing key (the "[OK]
  Updated" over nothing, M-90013bf68d), NODE_BOOTSTRAP_ROUTERS written verbatim and
  only when -BootstrapRouter is passed, health-failure path stops its daemon,
  download has -TimeoutSec -- all STATIC tests, no pwsh here. bootstrap.sh: relative
  PI_REPO absolutised; a changed PI_BRANCH refuses instead of merging (executed
  against a local origin).
- aaf9bde scripts: watcher and status generator survive IncompleteRead and
  non-object bodies; economics label; spoof Ollama streams by default.
- 0adf3e2 mesh/gateway: every ending of a mesh query abandons its drain (success,
  reply_err first, cancelled wait, stream error/done); role chunk inside the
  close; open_envelope maps UnicodeDecodeError/RecursionError to MeshAuthError.
  M-e0ab0732f2, M-5a37aba02f, M-ab0093ba8c not reproduced (fixed earlier).
- 861726f scheduler state: invite reserve/issue roll back on a failed save; usage
  GET creates no account (peek_account); tracebacks logged (format_exc_info).
  M-033545816d, M-4b0cb0d144, M-abfa5dcbd4 not reproduced.
- e4eac30 registry/router: store-first register; departure listeners fire even
  when the store write fails; load drops orphan tokens; mesh-reachable only for
  registered ids; router holds its callback tasks.
- e4ee732 node clients: cache bytes counted once; Zenoh releases each resource on
  its own; Ollama stream closed early; one docstring corrected.
- 390a023 node runtime: sandbox-log subscriber queues bounded; a failed start tears
  down what it started. M-d228a4327c, M-bd7865e232 not reproduced.

Method note: mutation runs must not reuse bytecode. Two mutations of one file can
share size and mtime-second, and Python then loads the previous mutant's .pyc --
one "passed under mutation" result this session was exactly that. Run mutants with
PYTHONDONTWRITEBYTECODE=1 and `python -B`, after clearing __pycache__.

Not done, found on the way:
- install.sh/install.ps1 reset NODE_SCHEDULER_URL to the default on a re-run without
  --scheduler-url (M-85e357fd15 is the ps1 row); changing it needs both twins and an
  executed install.sh test.
- install.sh leaves an existing dashboard .env.local alone when the upgrade path
  appends a new node token, so the two disagree (M-c4c0520062).
- watch_scheduler: non-numeric metric fields still raise in evaluate (the mypy
  call-overload rows T-3716825331/T-0224697bd9/T-0258c1f60e), and the watch loop
  has no per-iteration guard (M-d7300b06a9).
- 4 `mypy --strict` no-any-return rows in scheduler src reproduce under --strict
  only; the gate's mypy config passes. Undecided between casting and wont_fix.
- Commit ee70fd6 (`.claude/settings.json`, "stop prompting for commits and
  installs") landed on this branch mid-session from another session; this session
  did not author or review it.

Measured after (definitions as above): open high 1; open medium model findings in
shipped non-document files 596 (was 646 at 13ed62a). Open medium of any source in
`packages/*/src`, `scripts/` and the two installers: 314, of which 284 non-security
(same filter gave 364 / 334 at 13ed62a; the "367" above used a different filter).

2026-11-10 session (verifier FAIL closure + decisions D11-D13): commits a1da847,
ba4898f, 192208e, e0984ba, f37d2c0, plus this docs commit. 18 fixes.jsonl rows
touched, counted with `git diff c4e01e5..HEAD -- .remediation/fixes.jsonl`: 8 revised
and 10 new; across the 18, 13 fixed, 4 not_reproduced, 1 wont_fix. Gates:
a1da847 PASS 31 but stamped "dirty tree" (edits made during the run, M-7e00c6d3c0);
ba4898f PASS 31; 192208e PASS 31; e0984ba FAIL (mypy tests), fixed in f37d2c0.
- Verifier FAIL closed: M-3a06c4c911 is a behaviour fix now (no publish age before
  the first put). M-5aa91ea4da's origin half is enforced in bootstrap.sh, with
  https/SSH/ssh:// normalisation. Registry deletes write the store first; a failed
  delete keeps the node in memory (M-20baab6605, M-11f82f250a, M-9de377655d
  evidence rewritten). M-abfa5dcbd4 and M-033545816d cite tests run this session.
  M-d228a4327c line numbers corrected.
- D11 (docs/decisions/D11-...): dashboard reads need X-Operator-Token. Fixed
  M-642ca0b9d6, M-e46b9782dd, M-b410ca7d39, M-9522e4072b, M-414fefde62. The in-repo
  website proxy sends SCHEDULER_OPERATOR_TOKEN. **The live deploy repo
  (website-PublicIntelligence, outside this repo) was NOT changed**: until it sends
  the header and has the env var, its status, telemetry and usage pages get 403.
- D12: a non-local NODE_SCHEDULER_URL must be https. Fixed M-70bfa11d56.
- D13: nodes sign every mesh reply over the request nonce; the Scheduler rejects
  unsigned or invalid replies with 502. Fixed M-3afdc606b9, M-365255e071;
  M-8e03a8befd not_reproduced (token never on the wire, tested); M-4d69734489
  wont_fix for its unfixed half (a rogue queryable still reads prompts; needs Zenoh
  TLS/ACL).

Not done, found on the way:
- The live deploy website repo needs the D11 header (see above).
- No website env-docs file exists; the variable is documented in docs/OPERATING.md
  only. `.env.example` files were not read or edited.
- M-80a1919154 / M-a04d0990d9 (set_node_token unlocked vs unregister) are still open.
  The store-first delete changes the interleaving but does not close them.
- Mesh prompt confidentiality (Zenoh TLS) is still not done; see D13.

2026-11-10 session (second verifier FAIL on c4e01e5..9a2515b): commits 18ecc2d,
6d075ff, 4561dc5, 3487fb7, plus this docs commit. 6 fixes.jsonl rows appended (1
revised, 5 new; all fixed).
- D12 bypass: dot-less numeric hosts (http://134744072, http://0x08080808 ->
  8.8.8.8) passed the single-label rule. Hosts inet_aton parses are judged as that
  address; other numeric-looking hosts are refused. M-70bfa11d56 evidence revised.
  The node is the only copy of the check.
- D11 extended: GET /nodes, GET /nodes/{id} and /metrics need X-Operator-Token. No
  node, gateway path, installer or website calls them; callers updated:
  scripts/watch_scheduler.py ($SCHEDULER_OPERATOR_TOKEN or --operator-token),
  packages/node/examples/demo.py, CI compose-e2e (per-run random token through
  docker-compose.test.yml), scheduler tests. **Anyone running the watcher must now
  set SCHEDULER_OPERATOR_TOKEN**, or every poll reports `unauthorised`. Fixed
  M-4bc3cbde45, M-d3d4d8b8d6, M-3a5ccf7c1e (tests that would have passed on a 403),
  M-621fe313a9, M-8771f83363 (docs).
- Route ratchet: test_operator_routes_keep_the_operator_guard pins the exact set of
  operator-guarded routes (red when /status is downgraded to the fleet token).
- D13: a wire-contract case now reaches the reply signature check (red with
  compare_digest removed, while the old wrong-token case stayed green). An
  unauthenticated zenoh reply_err is a 502, not an HTTP fallback.

Not done, found on the way:
- DELETE /nodes/{id} accepts node credential OR operator token inline, so it is not
  in the operator-guard pin; test_unregister_needs_identity.py covers it.
- M-6990a0c7d5 / M-f55f76a706 (the HTTP fallback itself dials 127.0.0.1 / plain
  http) are still open; only the attacker-triggered path to it was closed.
- The CI compose-e2e change is not exercised locally (needs Docker + Actions).

2026-11-10 session (third verifier FAIL on 9a2515b..674be05): 3 fixes.jsonl rows
appended (all evidence revisions of fixed rows).
- D13 bypass: an unsigned ok-reply with a 4301-digit integer (ValueError) or deep
  nesting (RecursionError) fell back to HTTP. Decoders in pi_shared now catch
  ValueError/RecursionError/TypeError and bound payloads at 8 MiB before parsing;
  the client drain maps any verification exception on a present reply to 502. The
  node's request decoder and mesh_auth's decrypted-payload decode were fixed the same
  way. M-3afdc606b9 evidence revised; D13 amended.
- M-2588951942: the abandon-on-drain-failure branch has a test again.
- D12: non-ASCII hosts are refused for plain http:// (fullwidth digits resolve to
  8.8.8.8). M-70bfa11d56 evidence revised.

Not done, found on the way:
- The Scheduler does not bound a prompt before sending it over the mesh; one over
  8 MiB is refused by the node (unsigned 400) and surfaces as a 502, not a 413.
- node_dispatch's HTTP stream line parser and the pipeline/sharding tensor decoders
  still catch only JSONDecodeError. Neither decodes a mesh payload, so neither can
  choose the transport; left out of scope.

2026-11-10 session (fourth verifier FAIL, on D13 decode again): 1 fixes.jsonl row
appended (evidence revision of M-3afdc606b9).
- 10**400 timestamps (OverflowError) and lone surrogates (UnicodeEncodeError) escaped
  the request and reply decoders. The decoders are now total: one outer
  `except Exception` per public decode boundary (verify_request, verify_reply,
  open_envelope) re-raising the documented error, plus explicit field validation.
  The node answers any other pre-verification failure with an unsigned 500.
- tests/test_mesh_decode_is_total.py: seeded fuzz, 3,000 cases per decoder.
- The routing `oversized` case is validly signed, so it sees the size bound.

Not done, found on the way:
- open_envelope (telemetry/heartbeat) has no size bound before parsing; none was
  added, since it was not one of the reported defects and Zenoh bounds samples.
- A malformed request `signature` is still a 401, not a 400, to keep the existing
  M-32c19b8cb6 test's assertion; the Scheduler sees 502 either way.

2026-11-11 session (verifier low + high/medium round): commits 38d8565, 61c3ee9,
8d657ea, 19378a8, c4a02c9, 2dc5490, plus this docs commit; each gated PASS 31.
fixes.jsonl: 65 rows over 64 ids, counted with `git diff abd404b..HEAD --
.remediation/fixes.jsonl`: 24 fixed (each test red first and red under a mutation),
13 ids not_reproduced (14 rows; T-46dc28a47a has one per tool_code), 27 wont_fix.
- 38d8565 (verifier low): tests/test_mesh_decode_is_total.py is now reproducible --
  seeded nonce and IV, a hash-twice determinism test, and BaseException propagation
  over all three decoders x CancelledError/KeyboardInterrupt/SystemExit/GeneratorExit.
- 61c3ee9: the open HIGH rows in shipped code were 37, not ~90 (the larger number
  counts package tests/examples/docs). All tool rows. 33 triaged with ruff 0.16.1
  re-run on the tree: S110/S607/S605/ASYNC119/some ASYNC240 not reproduced; S404,
  S603, S104, S311, ASYNC109/110 wont_fix with reasons.
- 8d657ea watcher: redirects carried both tokens cross-origin (seen with two real
  servers); file:/scheme-less URLs; token from env; non-numeric/missing figures are
  `malformed` (new state, exit 2); one failed poll no longer ends --watch.
- 19378a8 state_fingerprint: -z listing, symlinks/dirs/unreadable files hashed,
  git errors and timeout are NotAGitRepositoryError, empty-tree base before the first
  commit, runs on python 3.9. The fingerprint value changed for every tree.
- c4a02c9 secrets: STATUS.md slug reasons and Repo facts table redacted; '@' in a
  password; mint_token key and install.sh env files created 0600.
- 2dc5490 launcher: stop/status ignore a reused PID that is not the node.

Measured after (caller's filter: packages/*/src, scripts/, install*, bootstrap.sh,
Dockerfiles, compose files, workflows): open high 0; open medium 296 rows (286
excluding tests/test_compose_env_matches_settings.py, which the "compose" filename
filter catches), 8 of them model:security.

Not done, found on the way:
- M-9060e5ce8c: `--exclude-standard` honours .git/info/exclude, which here hides
  .kilo/worktrees/; switching to .gitignore-only would fingerprint those worktrees.
  Needs a decision. M-1ae9f74338 (diff user config) also left open.
- watch_scheduler's remaining S310 row (T-4b346cd9dc) is wont_fix only because the
  syntactic rule still fires; the behaviour is fixed. install.ps1 was not given the 0600 treatment.
- docker-compose.test.yml (M-666fd38c40) not touched: CI-only, needs Docker.
- Remaining medium security in shipped code: argv secrets in install.sh/bootstrap.sh
  (M-79cdf85a40, M-fc7ff2b4c2, M-f1c4ebc262), node Dockerfile runs as root
  (M-4dd6549c00; the sandbox needs the Docker socket, so a USER needs care),
  M-cf6053311a (verify.sh; out of scope for agents).

2026-11-11 session (verifier FAIL on abd404b..a2c8e85): commits 449341b, 37f06c7,
ed438c0, 6a0329b, plus this docs commit. Each fix: test red first, red again with the
fix removed (PYTHONDONTWRITEBYTECODE=1).
- 449341b Stop hook fails closed: only "not a git repository" (and malformed stdin)
  allows. A git timeout, git error, uncomputable fingerprint, a bundle recording
  `unknown`, or any exception blocks with the reason; the hook's own git calls have
  a timeout. state_fingerprint: GitError / GitTimeoutError / NotAGitRepositoryError
  (supersedes 19378a8's "timeout is NotAGitRepositoryError"). An unlistable dir in
  an untracked nested repo hashes path + error class + size:mtime instead of raising.
  Spec decision 7 amended.
- 37f06c7 launcher: identity is `ps lstart + command`, recorded by `start` in
  packages/node/node.identity, matched exactly; re-checked right before SIGKILL. A
  pid file from the previous launcher (no identity file) read as not running, so
  `stop` deleted it and orphaned a live daemon; fixed in the next session below.
- ed438c0 generate_status: GH_TOKEN no longer follows redirects (no-redirect opener).
- 6a0329b build_ledger: rel() strips the scan root recorded in ruff's output, not
  the current checkout, so a copy at another path builds the same ledger (all ids kept).
- fixes.jsonl, 27 rows touched (4 outcome changes, 23 evidence-only; counted by
  parsing both revisions of the file): the 23 rows cited "on 38d8565" (not 24, as
  the 71572a6 message says) re-run on 6a0329b with explicit paths, stale lines refreshed (collector :140-143, generate_status :251,
  state_fingerprint :64/:65, scheduler config :54-58, mesh_inference_server :115-129).
  Relabelled wont_fix -> not_reproduced because the tool no longer reports them:
  T-b2e8638d56 (ASYNC109), T-331380033c (S310; ruff flags only Request() at
  watch_scheduler.py:186, which is T-4b346cd9dc), T-93270b34b8 and T-2256109303
  (generate_status urlopen, gone in ed438c0). T-efcc12e323 stays wont_fix at :384.

2026-11-11 session (verifier FAIL on a2c8e85..71572a6):
- Stop hook: root is the repository holding the hook (cross-checked with
  CLAUDE_PROJECT_DIR), every git call runs in it with GIT_* scrubbed, and a missing
  `.git` there blocks. GIT_DIR, GIT_CEILING_DIRECTORIES, GIT_WORK_TREE, an outside cwd
  and `.git` moved aside each used to allow. state_fingerprint.py takes an explicit
  root (verify.sh passes it) and scrubs GIT_* too.
- Hang: the 60s timeout was per call, and a timeout killed only git itself, so a
  wrapper's child (`sleep 1000`) outlived the hook. Now one 30s deadline covers every
  git call, git runs in its own process group and the whole group is killed; the
  Stop hook entry in .claude/settings.json has `"timeout": 60`.
- Launcher: a live pid without node.identity counts as the node only if its whole
  command line is one the launcher uses; otherwise start/stop/status leave the
  process and node.pid alone and say what to do (docs/OPERATING.md).

2026-11-11 session (verifier FAIL on 0d4eb5b, last Stop hook round -- D14): each fix
seen red first, and red again with the fix removed.
- git comes from TRUSTED_GIT_DIRS only (/usr/bin, /opt/homebrew/bin, /usr/local/bin,
  Git for Windows), never PATH; none found blocks. One helper, git_executable().
- Every git call: GIT_* scrubbed, GIT_CONFIG_NOSYSTEM=1, GIT_CONFIG_GLOBAL=devnull,
  HOME/XDG_CONFIG_HOME an empty temp dir, -c status.showUntrackedFiles=all
  -c core.fsmonitor=false -c core.untrackedCache=false. Closes M-1ae9f74338.
- The hook no longer runs `git status`: dirty == fingerprint != CLEAN_FINGERPRINT.
  assume-unchanged/skip-worktree files are hashed from disk (git diff skipped them).
- Untracked listing uses --exclude-per-directory=.gitignore: info/exclude and
  core.excludesFile no longer hide files. M-9060e5ce8c: Kilo worktrees moved into
  the committed .gitignore.
- Launcher: an identity-less PID counts as an older launcher's node only if its cwd
  (/proc or lsof) is inside this checkout.
- D14 records the threat model. Further spoofs that need write access to .git/, the
  hooks or settings go in its "What it costs", not into another hardening round.
- Untested: the Windows git paths (no Windows host here).

2026-11-11 session (D14 accuracy FAIL + open-medium round): commits cd209b7, d84a488,
3ff565e, af6b46f, f1f088a, 68fe12c, 42a0efc, plus this docs commit. Each fix: test red
first, red again with the fix removed (PYTHONDONTWRITEBYTECODE=1, `python -B`).
- cd209b7 (verifier FAIL): D14's "pinned" list is now true -- textconv, a driver
  `command` and `diff.external` in repo config each have a test that goes red with its
  diff flag removed. verify.sh runs no git of its own: commit, fingerprint and
  dirtiness come from `state_fingerprint.py --receipt` (trusted git). D14's open gap
  is now the real one (an already-ignored file can change), plus submodule content.
- d84a488 security: bootstrap.sh moves secret flags into the environment install.sh
  reads and its one-liner uses `read -rs`; install.sh warns on argv secrets (still
  accepted). docker-compose.test.yml needs PI_FLEET_TOKEN and binds 127.0.0.1; CI
  mints one per run (not exercised locally). M-4dd6549c00 not reproduced (image runs
  as uid 999). M-9060e5ce8c recorded fixed (d774b43, mutation-checked).
- 3ff565e dispatch: node failure status must be 4xx/5xx int, else 502; HTTP 200
  that is not a JSON object and mid-stream transport errors are NodeDispatchError.
  Mesh body digest is length-prefixed, PROTOCOL_VERSION 2 -- **nodes and Scheduler
  must be upgraded together.**
- af6b46f node: RAM usage is psutil total - available everywhere, 0 + warning on
  failure (the vm_stat parser and its 8 GiB fallback are gone); NodeInfo refuses
  NaN/inf RAM.
- f1f088a scheduler: ledger accrue/deduct and invite revoke roll back on a failed
  save; recent(limit<=0) is empty; in-flight assignments keyed by tx hash;
  non-numeric telemetry scores worst.
- 68fe12c: 32 wont_fix as dead code with grep evidence -- sharding.py, pipeline.py,
  the uncalled engine pipeline/split/restitch methods, and node core/runtime.py's
  WorktreeManager (no caller; only sandbox_log_buffer is imported).
- 42a0efc: the 71 open tool rows (70 ids) re-run with ruff --isolated, bandit and
  mypy --strict: 69 wont_fix (still reported; style or deliberate), 2 not_reproduced
  (apple_silicon BLE001, state_fingerprint B607).

Not done, found on the way:
- M-8ca4aa7f5a (security, tests/test_compose_env_matches_settings.py) is outside the
  shipped-code filter and still open.
- install.ps1 still takes -FleetToken/-InviteCode as parameters; no pwsh here.
- docker-compose.test.yml still carries literal per-worker own credentials
  (worker-1-own-credential); only the fleet token moved to the environment.
- /schedule's dampener read-modify-write (M-059619614c, M-4e544052eb, M-9ac8703896)
  is live code and still open.
- M-d7f923f450, M-80a1919154/M-a04d0990d9 still open (see earlier sessions).

fixes.jsonl, counted against ca8594d: 137 rows over 136 ids -- 19 fixed, 104 rows
wont_fix (32 dead code, 69 tool rows, 3 security/stop-hook), 14 rows not_reproduced.
T-1e3b832c59 has one row of each kind by tool_code (B603 wont_fix, B607 not_reproduced).
Gates: PASS 31 on cd209b7, d84a488, 3ff565e, af6b46f, f1f088a, 68fe12c, 42a0efc.

Measured after (caller's filter: packages/*/src, scripts/, install*, bootstrap.sh,
Dockerfiles, compose files, workflows; excluding tests/test_compose_env_matches_settings.py):
open medium 149 rows, was 286; 0 of them model:security. With that test file counted:
159, 1 security (M-8ca4aa7f5a) and 2 tool rows (PT018, both in that test file).

2026-11-11 session (verifier FAIL on 2a07f16 + open-medium round): commits f5a6a41,
2304604, 1ac557a, 89695ba, b1d6205, a5c5ef6, 0969675, plus this docs commit; each
gated PASS 31. Each fix: test red first, red again with its source file reverted
(PYTHONDONTWRITEBYTECODE=1, `python -B`).
- f5a6a41 (verifier FAIL): docs/OPERATING.md "Upgrading" -- mesh PROTOCOL_VERSION 2
  needs nodes and Scheduler upgraded together; a mixed pair is 502 with no HTTP
  fallback. verify_reply's unsigned error is a fixed hint (version or token
  mismatch), never the unsigned text. tests/test_mesh_mixed_versions.py runs a real
  v1 peer both ways through MeshInferenceClient. Compose worker credentials are
  required PI_WORKER_1_TOKEN / PI_WORKER_2_TOKEN, drawn per run in CI (not exercised
  locally). T-3040d8e780, T-2ea791d6c6 not_reproduced (deleted in af6b46f); 56 other
  42a0efc tool rows re-evidenced per site (scanned function at 677bc94 -> current
  flagged line), all still wont_fix.
- 2304604: NodeRegistry.reserve_lowest -- select_node scores one snapshot and takes
  the +0.1 reservation in one critical section; set_node_token locked, store first;
  mesh server schedules and tracks a query under one lock.
  **The registry races need a store whose writes yield.** The shipped SQLiteStore
  never yields; HEAD's select_node against it alternated 10/10. Labelled fixed with
  that stated in the evidence; relabel if you read "reproduced" more strictly.
- 1ac557a node: prompt passed on unchanged; constant GPU figures no longer in
  telemetry; mid-stream failures logged.
- 89695ba scheduler: no invite registry = 503; failed credential save undoes the
  registration; encrypted signing key = 503; usage and credit attempted separately;
  every SQLiteStore write is one transaction.
- b1d6205: zenoh 1.9's reply Handler has no close/cancel, so abandon() did nothing;
  queries now carry a zenoh.CancellationToken (seen over a real router). Eviction
  re-judged under the registry lock (unregister_node(only_if=...)); one failed
  eviction no longer ends the sweep; node stops a stream whose replies fail.
- a5c5ef6: the Scheduler's default bootstrap router (an unregistered domain) is
  gone; PUT /nodes/{id}/models requires available_models; derive_key refuses an
  empty token.
- 0969675: per-node canary rotation; honest sentences are not echoes; runtime
  refresh loop and stop() survive failed tasks.

fixes.jsonl, counted with `git diff 2a07f16..HEAD -- .remediation/fixes.jsonl`: 129
rows over 129 ids. 56 are per-site evidence revisions of wont_fix tool rows (outcome
unchanged). The other 73: 40 fixed (39 medium + M-cc146c6e0e, low), 26
not_reproduced (24 findings + the 2 telemetry tool rows), 7 wont_fix.

Measured after (caller's filter, excluding tests/test_compose_env_matches_settings.py):
open medium 81 rows, was 149; 0 model:security. With that test file: 89.

Not done, found on the way:
- M-152da858a7: Scheduler /infer accepts stream=True and ignores it. The website
  status route forwards arbitrary bodies to /infer, so refusing it needs a website
  check first.
- verify.sh rows (M-fe697e59f6, M-caa57b01f0, M-1525dbb846, M-262c7c1bf6,
  M-08ba5ac7cc, M-9f99567d36) left open: they change the gate itself, like
  M-7e00c6d3c0, which was skipped by instruction.
- Remaining open medium in shipped code is mostly scripts/ (generate_status,
  install-hooks, verify_install, economics), install.sh/install.ps1, ci.yml, and a
  tail of node/scheduler config rows. M-c6791e8e03 and M-7e00c6d3c0 still skipped.
- A set_node_token for an id unregistered moments earlier is still recorded (tests
  set tokens before registering); load drops the orphan row on restart.
- The line numbers in the 56 re-evidenced rows are as of f5a6a41; later commits in
  this session moved some (mesh_inference_server.py, runtime.py, zenoh_router.py).

2026-11-12 session (stale-evidence FAIL + open-medium round): commits 054e3b4,
be30feb, c913d26, ac8222e, 38d8f28, f32d966, 5732654, 87837bc, plus this docs commit; each gated PASS 31.
Each fix: test red first, red again with its source file reverted
(PYTHONDONTWRITEBYTECODE=1, `python -B`).
- 054e3b4 (verifier FAIL, third stale-evidence round): **`.remediation/scripts/
  recheck_tool_rows.py`** re-runs ruff/bandit/mypy --strict for every closed tool row
  and checks its claim and cited lines (same function). First run: 53 mismatches over
  129 rows; 49 appended rows bring it to 0. Relabelled wont_fix -> not_reproduced:
  T-2bf0979b05, T-f00df3c2fc, T-03199ebbbb, T-c5079ec0f1, T-42b0c3d1a9 (B603),
  T-8beb1c9708. not_reproduced -> wont_fix: T-63586736d5 (bandit still reports B603),
  T-3040d8e780 (psutil fallback BLE001 in the same function). 41 line/function
  corrections. It is NOT in verify.sh (tool versions differ by machine); the rule is
  at the top of this file. Also: tests for credentials.py's UnsupportedAlgorithm
  catch, zenoh_router's freshened-before-eviction branch and nodes.py's rollback log;
  canary advances once per pass over a node's models (4 models used to pin model i to
  canary i); docs/OPERATING.md "Upgrading" covers the removed bootstrap default and
  the 503 for an unloadable signing key; mesh tests use ephemeral ports (both the
  root harness and packages/scheduler/tests/test_zenoh_integration.py, which also
  held 7453).
- be30feb scheduler: /infer refuses stream=true (both website trees send
  stream:false -- checked in packages/website and ../website-PublicIntelligence);
  OpenAI null/text-part content; uvicorn logs go through the JSON formatter.
- c913d26 node: liveness evidence needs a router or peer in session.info (a zenoh put
  into a dead transport returns without error, seen over a real router); completion
  memo has per-model generations; bracketed non-JSON list settings raise (node and
  Scheduler); ollama>=0.4.0.
- ac8222e shared: NonceCache never evicts a live nonce (503 instead); node and
  Scheduler pin public-intelligence-shared==1.0.0.
- 38d8f28 scripts: status verdict weighs every run for HEAD, gh --repo, signals
  sampled before the suites, exit 2 when a suite did not run; economics says
  single-stream (a saturated batched node DOES break even) and tests its 2x claim per
  input.
- f32d966 scripts: mint_token key pair per kid; mint_invite refuses a database no
  Scheduler made; spoof_ollama 404s unknown models; install-hooks (worktrees, nested
  hooksPath, foreign hook kept, tag-onto-branch gated); launcher watches the start
  and rotates node.log at start.
- 5732654 installers/CI: install.sh value flags, bounded probes, re-run keeps the URL
  and writes invite/routers, honest dry-run, dashboard token sync (executed);
  install.ps1 3.10+, .env survives a zip re-download, URL kept (STATIC only, no pwsh);
  ci.yml concurrency per event and PR number, non-empty .env values, launcher
  children stopped, curl retry under bash -e (STATIC only, Actions not run here).
- 87837bc verify_install.sh: mktemp guard (executed, with rsync/tar stubbed), leak check
  needs the file and greps every key, repeated after upgrade, free port, port silent
  before start and after stop, stop result checked, --start under a 300 s deadline.
  Those last checks are static tests plus the gate's own green run.

Step 2 outcomes, 74 ids, each one row: 55 fixed, 8 not_reproduced, 11 wont_fix.
fixes.jsonl: 127 rows appended, counted with `git diff 69ea7fb..HEAD --
.remediation/fixes.jsonl`: 49 Step 1 tool-row revisions, 74 Step 2 outcomes, and 4
end-of-round revisions. recheck_tool_rows.py found 5 mismatches after 87837bc
(zenoh_heartbeat.py and generate_status.py lines moved by this round's own commits:
T-4a73260457, T-37931e4f02, T-011d3acddf, T-efcc12e323, T-93270b34b8). 4 rows
appended; the final run printed `checked 129 closed tool rows: 0 mismatch(es)`.

Measured after (caller's filter: packages/*/src, scripts/, install*, bootstrap.sh,
Dockerfiles, compose files, workflows; excluding tests/test_compose_env_matches_settings.py):
open medium 7 rows (was 81).

**Needs owner review -- they change the gate itself, so agents were told to leave
them:** M-7e00c6d3c0 (fingerprint stamped after the checks), M-fe697e59f6 (only five
SCHEDULER_* vars unset), M-caa57b01f0 (--quick omits the root E2E without a SKIPPED
entry), M-1525dbb846 (installer steps skipped without SKIPPED), M-262c7c1bf6 (real
installer run has no timeout; verify_install.sh now bounds --start, not the first
install), M-08ba5ac7cc (HEAD read after the tests), M-9f99567d36 (fingerprint
failure becomes "unknown"). M-c6791e8e03 (.env.example) still skipped.

Not done, found on the way:
- packages/scheduler/Dockerfile CANNOT BUILD: `docker build packages/scheduler`
  fails at `pip install .` -- "No matching distribution found for
  public-intelligence-shared ... (from versions: none)". It never copies
  packages/shared; packages/node/Dockerfile was fixed to build from the repo root,
  this one was not. packages/node/docker-compose.yml and
  packages/scheduler/docker-compose.yml still use `context: .`, which the node
  Dockerfile's root-relative COPY cannot use either. Not fixed (outside the rows).
- verify_install.sh's first (non --start) install and verify.sh's installer step
  still have no deadline (M-262c7c1bf6 is a verify.sh row).
- The launcher's log cap applies at start only; one long run's output is unbounded.
- NonceCache: a request captured in the 30 s before a node restart can be replayed
  once after it (memory-only nonces), documented in NonceCache.claim.
- Mesh replies/heartbeats carry no sequence number (M-52f5c12c04 wont_fix): replays
  inside the 30 s window are idempotent re-assertions.

2026-11-12 session (verifier FAIL on 3b2b210): commits 1eae98f and f3e3d2f, plus this
docs commit. Each code fix was red first and red again with the fix removed
(PYTHONDONTWRITEBYTECODE=1, `python -B`). The pinning tests were red under a
mutation of the line they pin.
- mint_token: a CLI-level `--generate-keypair --kid secondary` test. Red with
  `kid=args.kid` dropped from main().
- generate_status: the two ruff guards had masked each other. Each now has its own
  test. A real interpreter that prints an error is red without `ruff_code == 0`. A
  missing interpreter is red without `node_py.exists()`.
- Key rotation: **the secondary slot holds the INCOMING key.** config.py said
  OUTGOING and was wrong. The verifier accepts either key, so it does not decide this.
  The signing side does: `--kid secondary`, `..._PRIVATE_KEY_PATH_SECONDARY` and
  /v1/credentials' kid only have a use for the incoming key. The docs, the comments
  and mint_token's help text now agree. tests/test_jwt_rotation_walk.py walks
  generate -> overlap -> promote: the old token verifies during the overlap and gets
  401 after promotion.
- mint_invite opens the database read-only and needs `schema_meta.schema_version`.
  Before this, any SQLite file was accepted and written into.
- docs/OPERATING.md "Upgrading" covers /infer's 422, the mint_invite refusal,
  installer re-runs, the nonce-cache 503 (a 502 at the Scheduler) and the shared pin.
- verify_install.sh is 755 again. Its tests run the real script in a fake tree; one
  text check remains (`with_deadline 300` wraps --start). The ci.yml tests parse the
  YAML, evaluate the concurrency group per event and run the retry step under
  `bash -eo pipefail`. The two pwsh steps stay text checks because pwsh is absent.
- pyyaml==6.0.3 is in both dev extras. It used to arrive only through bandit.
- fixes.jsonl: 13 evidence revisions (outcomes unchanged). recheck_tool_rows.py
  after f3e3d2f printed `checked 129 closed tool rows: 0 mismatch(es)`.

Measured after (ledger.jsonl, state open, packages/*/src, scripts/, install.sh,
install.ps1, bootstrap.sh, Dockerfiles, compose files, workflows; test files
excluded): **open high 0, open medium 7**. All 7 are scripts/verify.sh rows that need
owner review (M-7e00c6d3c0, M-fe697e59f6, M-caa57b01f0, M-1525dbb846, M-262c7c1bf6,
M-08ba5ac7cc, M-9f99567d36). M-c6791e8e03 (packages/scheduler/.env.example) is outside
that filter and still skipped.

Not done, found on the way:
- The Scheduler Dockerfile still cannot build (see the previous session).
- install.ps1 is still checked only by reading it; there is no pwsh here.

2026-11-12..13 session (owner-delegated round: mint_invite gaps, the verify.sh rows,
the unresolved medium rows in shipped code). Commits 31df3e5, 34d78f7, 516e02f,
b45f5be, 452ad88, 16050a7, 9d6e892, plus this docs commit; gates listed below.
Each fix: test red first, red again with the fix removed (PYTHONDONTWRITEBYTECODE=1,
`python -B`).
- 31df3e5 mint_invite: tests for the read-only probe (a refused WAL file keeps its
  -wal; red with mode=rw) and the schema_version row (red with `return True`).
- **The gate itself (owner decision: stricter or more correct only).**
  tests/test_verify_gate_records_what_it_ran.py runs the real verify.sh in a fake
  tree with a stub interpreter.
  - 34d78f7: the receipt is read before the first check and after the last; a
    failed/malformed helper or a tree that moved mid-run FAILs (step "state
    fingerprint"). Fixed M-9f99567d36, M-7e00c6d3c0, M-08ba5ac7cc, M-015fd33f11.
    **Editing the tree during a gate run now fails the gate** instead of stamping
    "(dirty tree)".
  - 516e02f: --quick / Windows / no install.sh list the checks they leave out
    (M-caa57b01f0, M-1525dbb846); installer steps run under VERIFY_INSTALL_DEADLINE
    (default 1800 s, process group killed; M-262c7c1bf6); every env name either
    Settings class reads, every SCHEDULER_*, and the installer's overrides are
    cleared (M-fe697e59f6, M-1e180432b3).
  - b45f5be: **mypy had never run strict here** -- from the root it found no config
    ("Config File: Default"). verify.sh now passes each package's pyproject.toml
    (shared: --strict); 6 Scheduler errors fixed; node python_version 3.10 -> 3.11
    (M-9f554f3fc5). M-5bcd749cdf not_reproduced.
- 452ad88: 127 unresolved medium rows settled: 125 not_reproduced (facts from
  .remediation/scripts/probe_unresolved_contracts.py, output committed in
  .remediation/evidence/unresolved-medium-probe.txt, plus file:line, greps and gate
  tests), 2 wont_fix (M-82364445cf Zenoh TLS, D13's open half; M-9187abab14 /health
  is liveness by design). apply_fixes needed no change.
- 16050a7 node: streamed unknown model is 404 again, primed stream closed however
  the response ends (M-cc161b8fcb, M-89da34fc5e); /infer bounds (model 256, prompt
  1,000,000; M-ab2a0f01bb); `mistral` == `mistral:latest` in the memo
  (M-e4cf10bf52); a test reaching the log stream's live loop (M-1cd5f8dc5e).
- 9d6e892 scheduler declares pyjwt>=2.8,<3 (M-fab53a6d8e).

The 7 verify.sh rows: all 7 fixed, none wont_fix (none would have weakened the gate).
The 137 unresolved medium rows in shipped code: 9 fixed, 126 not_reproduced,
2 wont_fix (= 137). recheck_tool_rows.py after 9d6e892 found 7 mismatches (3 lines
moved by b45f5be; 4 mypy no-any-return wont_fix rows that b45f5be fixed); 7 rows
appended; the re-run printed `checked 129 closed tool rows: 0 mismatch(es)`.

Gates: PASS 31 on 31df3e5, 34d78f7, 516e02f, b45f5be, 16050a7. 452ad88 (evidence
only) and 9d6e892 were not gated on their own; the final gate covers them.

Measured after (ledger.jsonl; shipped = packages/*/src, scripts/, install.sh,
install.ps1, bootstrap.sh, Dockerfiles, compose files, workflows, test files
excluded; tests = test files anywhere; docs = .md):
- shipped: high 0 open (22 fixed, 21 not_reproduced, 20 wont_fix); medium **0 open,
  0 unresolved**, 32 disputed (286 fixed, 193 not_reproduced, 149 wont_fix);
  low 1,040 open, 70 disputed, 3 fixed.
- tests: high 89 open; medium 651 open, 149 unresolved, 27 disputed; low 1,013 open,
  81 disputed.
- docs: high 63 open; medium 433 open, 168 unresolved, 38 disputed; low 1,084 open,
  139 disputed.
- everything else (experimental/, .agents/, notes, config): high 55 open, 10
  deferred; medium 288 open, 39 unresolved, 8 disputed, 3 deferred; low 389 open,
  27 disputed.

Not done, found on the way:
- `mypy (tests)` still runs with the default config: 58 errors in 15 files under
  packages/scheduler/pyproject.toml. Making it strict is the next gate change.
- The Scheduler Dockerfile still cannot build; install.ps1 is still static-only.
- M-c6791e8e03 still skipped (.env.example).

2026-11-15 session (verifier FAIL on the 452ad88 labels: about 10% of the sampled
not_reproduced rows were wrong). Commits dcae944, 7f85d57, 2fe8b8b, 49b3a8a, 6c209b9,
084af08, plus this docs commit. Each fix had a test that was red first. Mutation runs
used PYTHONDONTWRITEBYTECODE=1 and `python -B`.
- dcae944 **readiness**: `/health` is liveness. `/health/ready` is 503 `not_ready`
  when the Zenoh router has no session or SQLite fails a one-row read. The body
  carries `mesh` and `store`. A failed zenoh.open was only logged, so both probes
  answered 200 with no mesh listener. The Scheduler image HEALTHCHECK and the compose
  healthcheck now probe `/health/ready`. docs/OPERATING.md "Health and readiness".
  Rows fixed: M-b855b27c8b and M-0d89839013 (their evidence was wrong), M-9187abab14
  (its wont_fix reason was false), M-685aa2a62d and M-723842c2e4 (decision reversed).
  The tests went red under three mutations (mesh forced up, store read removed, 503
  removed). Compose and the image were not run here.
- 7f85d57: the worktree tests use a uuid branch name. Before: 15 runs in groups of 3
  concurrent gave 10 failures ("branch already exists"). After: 15/15 passed, and the
  file with its Docker sandbox test passed 3x concurrently. This is independent of
  dev/v1-completion's 7311117.
- 2fe8b8b **gate**: verify.sh unsets PYTHONPATH (red test first). `mypy (tests)` runs
  with tests/mypy.ini: full strict, with scripts/ on mypy_path. 53 strict errors were
  fixed. T-bdab33faf8 and T-873e0291b1 are fixed as a side effect.
- 49b3a8a: M-30734c0000 was real. A mint_invite revoke committed between the
  Scheduler's reserve reload and its save was overwritten. Now
  `revoked=MAX(stored, new)`.
- 6c209b9: M-00b868778b was real. packages/node/docker-compose.yml had no
  NODE_OLLAMA_HOST.
- 084af08 **re-audit of all 126 not_reproduced rows** (125 from 452ad88 plus
  M-5bcd749cdf from b45f5be): 119 kept, 3 relabelled wont_fix (M-e17920bfaa,
  M-4f7cb7ffc7, M-38fbf37b5f), 4 fixed (above). 45 kept rows got tightened evidence
  (lines, this-session runs, AST scan of the shim imports). fixes.jsonl: 57 rows
  appended (`git diff e00a519..HEAD --numstat`): 5 readiness, 1 invite, 1 compose,
  48 re-audit (3 wont_fix + 45 evidence-only), 2 tool rows.
  recheck_tool_rows.py after the last code commit: 2 mismatches (the spoof_ollama
  rows above), 2 rows appended, re-run `checked 129 closed tool rows: 0
  mismatch(es)`.

Not done, found on the way:
- The completion cache returns `model=request.model` on a hit, while a live answer
  carries Ollama's resolved name. Not a reported row; not changed.
- `/health/ready` does not probe a store write, only a read. A read-only or full
  disk shows as ready.
- M-80480f9339 stays not_reproduced: the bind address is never advertised. But
  compose nodes advertise 127.0.0.1 (NODE_HOSTNAME unset). That is the open
  M-6990a0c7d5 HTTP-fallback row.
- test_installer_paths::test_there_is_exactly_one_windows_installer fails while
  another agent's checkout sits in .claude/worktrees/ (it holds a second
  install.ps1). The test excludes only .kilo/.

2026-11-15 session (next tier: high docs, high tests, disputed medium shipped, user
docs). Commits 1ef6859, b6ee95e, b36d0a3, de1ca76, plus this docs commit.
fixes.jsonl: 211 rows appended (`git diff d303f07..de1ca76 --numstat`), one per id:
37 fixed, 40 not_reproduced, 134 wont_fix.
- 1ef6859 STEP 0 + high docs (63 = 25 fixed + 38 wont_fix). OPERATING no longer says
  a restart policy uses /health; M-275b87947d cites api/health.py:35/80/126. Fixed
  stale or false docs against the code: SECURITY.md, scheduler docs/API.md and
  ARCHITECTURE.md, node docs/API.md (auth exists), D9, AUTOMATION_WORKFLOW.md (unbuilt,
  unsafe as written), CLAUDE_CODE_ARCHITECTURE.md (sketch defects named under the
  header), independent-verifier.md (a diff touching the gate is reviewed as code),
  and 11 spec rows ("closed later" notes). New `.agents/README.md` marks the
  transcripts historical; their 37 rows are wont_fix with current-code evidence.
- b6ee95e high tests (89 = 1 fixed + 88 wont_fix). M-0179bcfb24: an experimental test
  passed with the check it guards replaced by `pass`; now red under that mutation.
  83 ruff/bandit rows cite the current hit as `file:N in func()`.
- b36d0a3 the 32 disputed medium rows in shipped code: 2 fixed, 28 not_reproduced,
  2 wont_fix. **Fixed M-7777c2f041 / M-ea9b0143ad:** a node record with no credential
  on file took the re-registering caller's credential, so any fleet-token holder could
  claim it. The 409 path is now 403 unless the stored credential is proven. Test red
  first, red again with nodes.py reverted.
- de1ca76 medium rows in README, OPERATING and the package READMEs (26 = 9 fixed,
  11 not_reproduced, 6 wont_fix). OPERATING said the node writes completions to disk
  (that store was deleted 2026-08-23); the scheduler README's `python -m
  scheduler.main` starts nothing.

Gates: PASS 31 on 1ef6859, b6ee95e, b36d0a3. de1ca76 was not gated on its own; the
final gate covers it. **b6ee95e's gate is weaker than it looks:** a test file was
edited during that run and restored to identical content within seconds. The
end-of-run fingerprint matched, but the scheduler suite may have read the edited copy.
b36d0a3's gate re-ran everything on a tree that contains b6ee95e.
recheck_tool_rows.py after de1ca76: `checked 212 closed tool rows: 0 mismatch(es)`.

Measured after (ledger.jsonl; shipped = packages/*/src, scripts/, install.sh,
install.ps1, bootstrap.sh, Dockerfiles, compose files, workflows, test files
excluded; tests = test files anywhere, experimental/ tests included; docs = .md and
docs/, .agents/ notes included):
- shipped: high 0 open; medium **0 open, 0 unresolved, 0 disputed** (297 fixed,
  214 not_reproduced, 149 wont_fix); low 1,040 open, 70 disputed, 3 fixed.
- tests: high **0 open** (24 fixed, 3 not_reproduced, 88 wont_fix); medium 651 open,
  149 unresolved, 27 disputed, 3 fixed; low 1,013 open, 81 disputed, 3 fixed.
- docs: high **0 open** (25 fixed, 38 wont_fix); medium 419 open, 158 unresolved,
  36 disputed (10 fixed, 11 not_reproduced, 6 wont_fix); low 1,084 open, 139
  disputed, 1 fixed.
- everything else (experimental/ source, .agents/ code, config): high 55 open, 10
  deferred; medium 288 open, 39 unresolved, 8 disputed, 3 deferred; low 389 open,
  27 disputed.

Not done, found on the way:
- `CLAUDE.md` and `.claude/rules/node.md` still say runtime.py "never assigns
  `self.inference_backend` anything but `EchoBackend`". `inference_backend` no longer
  exists in packages/node/src (deleted with the worker loop in 059358c). Not edited:
  agent config, outside this round's permission.
- Root `AGENTS.md:110` still describes telemetry signed with `TELEMETRY_SECRET_KEY`.
- README.md:166-170 repeats the gh-only CI point in the present tense (only :81 was
  in a row).
- M-c6791e8e03 still skipped (.env.example).

2026-11-16..17 session (STEP 0 worktrees; medium test rows). Commits 6148e40,
b049276, 1a5d5dd, a587462, 8672d52, 03b7e89, plus this docs commit. fixes.jsonl: 451
rows appended (`git diff e602235..HEAD --numstat`).
- 6148e40 **gate**: `.claude/worktrees/` (harness subagent checkouts) is in the
  committed .gitignore; verify.sh's hooks lint excludes only that path;
  test_installer_paths skips it. tests/test_agent_worktrees_are_not_source.py builds a
  nested fake checkout in a temp tree and runs verify.sh's own lint lines (4 red
  before). D14 lists the path. M-36f5e32a8f evidence refreshed; M-1823d0816f fixed
  (historical header).
- b049276 the 324 medium tool rows in test files: 294 wont_fix (per-site citations),
  28 fixed (mypy-strict rows cleared by 2fe8b8b), 2 not_reproduced.
- 1a5d5dd, a587462, 8672d52, 03b7e89: 34 open model rows closed (30 fixed, 4
  not_reproduced) and 26 unresolved settled (18 not_reproduced, 8 wont_fix for
  .agents/ tests the gate never runs). Every fixed test was seen passing under a
  mutation of the code it guards and failing after the change
  (PYTHONDONTWRITEBYTECODE=1). No product code defect was found; one test defect was:
  test_launcher_script_status_stopped unlinked a dead `Node/node.pid`, and now runs in
  a tmp tree.
- 65 tool rows re-cited after this round's test edits moved their lines (2 PT018
  rows became fixed because the composite assert was rewritten).

Gates: PASS 31 on 6148e40, a587462 (covers b049276, 1a5d5dd), 8672d52, 03b7e89.
recheck_tool_rows.py after the last code commit: 66 mismatches (line moves), 65
rows appended, re-run `checked 536 closed tool rows: 0 mismatch(es)`.

Measured after (ledger.jsonl, same area rules as above, counted by a throwaway
classifier; its shipped figures read 294 fixed / 206 not_reproduced, which differ
from the 297 / 214 above by classification, not by any change this round):
- tests: medium **293 open, 123 unresolved, 27 disputed** (66 fixed, 32
  not_reproduced, 300 wont_fix); high 0 open; low 1,023 open, 82 disputed, 3 fixed.
- docs: medium 419 open, 158 unresolved, 36 disputed (unchanged; STEP 2 not
  started); high 0 open; low 1,084 open, 139 disputed.
- shipped: medium 0 open, 0 unresolved; high 0 open; low 1,030 open, 69 disputed.
- everything else: high 55 open, 10 deferred; medium 288 open, 39 unresolved, 8
  disputed, 3 deferred; low 389 open, 27 disputed.

Not done: the remaining 293 open / 123 unresolved medium test rows; the medium doc
rows (STEP 2); M-c6791e8e03 still skipped (.env.example). Node control-API positive
controls (M-d81e238790, M-e77e1240be) left open: other modules leak mocks onto
app.state, so an exact post-auth status is fixture-dependent.

2026-11-19 session (verifier FAIL follow-up: wont_fix re-scan; tracked-ignored gate
check; medium test rows). Commits be12790, 46fbcf0, 4aafacc, plus this docs commit.
fixes.jsonl: 90 rows appended in the three code commits (`git diff b017122..4aafacc
--numstat`): 35 re-scan rows, 21 medium test outcomes, 34 line re-citations.
- be12790 **re-scan of every `wont_fix` tool row in test files whose code can hide a
  weak test** (PT011, PT012, BLE001, B110, S110, TRY300, PT018; no wont_fix rows of
  PT017, SIM105, TRY203, B017, PT015, B011 or PLR2004 exist in test files): **35
  re-examined, 6 relabelled `fixed`, 29 kept `wont_fix`**. Each of the 29 had
  boilerplate evidence that misdescribed its site, rewritten per site. Fixed (old test
  passed the mutation, new one fails): T-034b5b9936 (split-boundary raises without
  `match=`; a length-mismatch ValueError stood in), T-f0a2d6ce03 / T-2f49c1a6c3 /
  T-fff464edb5 (annotation test swallowed non-NameError; planted
  `-> "_os_probe.NoSuchThing"` passed), T-61d48e7ac9 (`--port 18000` passed),
  T-1517c8970e (deleting the website lint run_step passed). The 3 found by the
  verifier were among them; 3 more were not.
  **Gate:** step `tracked ignored files` (scripts/check_tracked_ignored.py, trusted git
  from state_fingerprint.py) fails if `git ls-files -ci --exclude-standard` lists
  anything or git cannot answer. tests/test_no_tracked_file_is_ignored.py: red with a
  planted `git add -f .claude/worktrees/...` file (3 failed before the step existed).
- 46fbcf0 root tests/: 11 fixed (M-4c629b22f1, M-15bfdc0b53, M-146b21227a,
  M-ca67e962d1, M-11a34821e3, M-9574ecb57e, M-f1b4a58dc4, M-07d90582d6, M-ed26368b0f,
  M-02d58b7005, M-b6c0fe3a2b), 1 not_reproduced (M-8ab7b0dc3b). Mutations touching
  .claude/settings.json or the index ran in a throwaway clone.
- 4aafacc scheduler/node tests: 9 fixed (M-42e0e3566f, M-c946be2816, M-5e078e090c,
  M-ff1f510845, M-1d09714616, M-9eea421fab, M-5773430fa6, M-f7b05f9c2d,
  M-0341349a81). No product defect found; every one was a test weaker than its name.

Gates: PASS 32 on be12790 and 46fbcf0 (32 = the previous 31 + the new step).
PASS 32 on 4aafacc. This docs commit is covered by the final gate.
recheck_tool_rows.py after the last code commit: `checked 536 closed tool rows: 0
mismatch(es)` (34 re-citations were needed across the round).

Measured after (ledger.jsonl, same classifier as 2026-11-17; like-for-like against
b017122's ledger): tests medium **272 open, 123 unresolved, 27 disputed** (was 293 /
123 / 27); 21 open closed (20 fixed, 1 not_reproduced); 6 `wont_fix` -> `fixed` (5
medium, 1 high). Docs, shipped and everything else: unchanged.

Not done: the remaining 272 open / 123 unresolved / 27 disputed medium test rows; the
medium doc rows (not started this round); M-c6791e8e03 still skipped (.env.example).
Seen and left open: M-e7c692e58d (test_auth 401s without detail; the positive
control already separates "rejects everything"), M-280d56a4df (canary exclusion
depends on tie-break; needs a code mutation of the tie rule to show red),
M-3f8790619b (the removed hardcoded PEM's private half is not available to sign with).

2026-11-19 later session (STEP 0; medium test rows; medium doc rows).
- **Decision: experimental/ tests now RUN in the gate (option a), not "documented as
  unprotected" (option b).** They were collected and never run, so a strengthened
  experimental test (M-0179bcfb24) protected nothing. Measured: 36 passed in 8.2s.
  Added step `pytest (experimental, unshipped)` after the collect-only step, which
  stays -- the gate only got stricter (33 steps). Its own step, so the node,
  scheduler and root suites' counts never include it (C2's actual goal);
  tests/test_source_parity.py pins both halves and goes red with the run step
  commented out or with `./experimental` added to the node suite line.
- The website step test now strips comment lines before matching `run_step`, as the
  lint ratchet does; red with each of the three website steps commented out.

Commits 6010527 (STEP 0), 292f465, 19d5e55 (tests), 942d8cd, ebaba74, c281352 (docs),
6e1d078 (re-citations), plus this docs commit. fixes.jsonl: 118 rows appended
(`git diff 4b93222..6e1d078 --numstat`): 89 model outcomes, one per id, and 29 tool
re-citations.
- Medium test rows, 30: **21 fixed** (M-e7c692e58d, M-280d56a4df, M-3f8790619b,
  M-db30a20c1c, M-98c194505d, M-033fda7ba1, M-85a00ff1de, M-7026caf35d, M-66329d6d6d,
  M-52e5ef3c96, M-bbc208a0c9, M-f6734e7861, M-40b10991e2, M-c96196afb2, M-447da889fa,
  M-0d80fac8af, M-cdccbf8e12, M-50ae38f348, M-e4e353155d, M-c0e6a143e0, M-bba127f258),
  **6 not_reproduced** (M-3d6ac6b99e, M-f17ebb99c0, M-44f1fec5f9, M-1e3d4c936c,
  M-5e9d5780db, M-d4ab142843; the first four already went red under the mutation the
  row describes), **3 wont_fix** (M-a6c810e6ac, M-68273d72d0, M-72fd235cd8: the
  pipeline schedulers in core/engine.py have no caller in shipped source). Every fix
  was seen passing under a mutation of the guarded code and failing after
  (PYTHONDONTWRITEBYTECODE=1). No product defect found. The three rows left open last
  round (M-e7c692e58d, M-280d56a4df, M-3f8790619b) are among the fixed; the PEM one
  needed no private half -- a fresh fallback key reproduces it.
- Medium doc rows, 59: **20 fixed, 8 not_reproduced, 31 wont_fix.** Line-local fixes
  in zones/README.md (what D14 says the hooks do not defend; the Stop hook's commit and
  skip-list behaviour), experimental/README.md (10 test files), the D5 index row, and
  the scheduler's docs/API.md and docs/ARCHITECTURE.md (fleet token required, not
  optional; heartbeat and DELETE identity; /infer contract; coroutine-safe, not
  thread-safe; matchmaker fields; no credential in ScheduleResponse).
  **Decision:** nine docs unedited since the 2026-08-04 graft (packages/{node,scheduler}/
  docs/{STATUS,ROADMAP,DECISIONS,VISION}.md) and PROJECT.md (2026-07-29) now carry a
  "Historical, not maintained" header; they claimed "Production-Ready" and "100%
  realized" for code that is in experimental/ or deleted. Their 27 rows are wont_fix,
  each citing what the code does at that site now.
- T-aca17f1202 (SLF001) wont_fix -> fixed: the ingress test now reads the dampener
  through NodeRegistry.get_dampener().

Gates: PASS 33 on 6010527, 292f465, 19d5e55, 942d8cd, ebaba74. c281352 and 6e1d078
were not gated on their own; the final gate covers them.
recheck_tool_rows.py after the last code commit: 30 mismatches (29 rows; 28 line moves,
3 of them now at the recording dict that replaced a vacuous assertion, evidence
rewritten; 1 hit removed), 29 rows appended, re-run `checked 536 closed tool rows: 0
mismatch(es)`. Historical citations inside re-cited evidence must read `path line N`,
not `path:N`, or the checker treats them as current.

Measured after (ledger.jsonl, same classifier as 2026-11-17):
- tests: medium **244 open, 122 unresolved, 26 disputed** (was 272 / 123 / 27);
  110 fixed, 31 not_reproduced, 297 wont_fix.
- docs: medium **391 open, 132 unresolved, 31 disputed** (was 419 / 158 / 36);
  30 fixed, 19 not_reproduced, 37 wont_fix.
- shipped and everything else: unchanged.

Not done: the remaining 244 open / 122 unresolved / 26 disputed medium test rows
and 391 / 132 / 31 medium doc rows; M-c6791e8e03 still skipped (.env.example).
Left open on purpose: rows in AGENTS.md, packages/*/AGENTS.md and .claude/ (agent
configuration; outside this round's permission), and node docs/API.md,
ARCHITECTURE.md, AUTOMATION_WORKFLOW.md, examples/demo.md (not reached).
packages/scheduler/docs/ARCHITECTURE.md:165-169 still quotes July test counts (no row).


2026-11-19..22 session (STEP 0; medium test rows; medium doc rows, including node
docs and agent configuration). Commits 2fcc07b (STEP 0), 3669329, 6692fe3, 25811a3,
c2aa64c (tests), 98d780c, 43824ea, 4ee4d41, c0ea522 (docs), plus this docs commit.
fixes.jsonl: 266 rows appended (`git diff 58f763a..c0ea522 --numstat`): 243 model
outcomes, one per id, and 23 tool re-citations.
- STEP 0: scheduler docs/API.md says the fleet token alone passes the heartbeat of a
  node registered without X-Node-Credential (api/heartbeat.py:35, nodes.py:154/187);
  the new private access in test_heartbeat_metrics.py is gone (bound once,
  T-5af1be2173 re-cited to :218); the experimental kv_cache latest-snapshot test goes
  red under `max` -> `min` (M-4b78bf6ee6). Merge notes added above.
- Medium test rows, 88: **42 fixed, 42 not_reproduced, 4 wont_fix.** Every fix was
  seen passing under a mutation of the guarded code (or a probe of shared state) on
  the HEAD copy and failing on the new test (PYTHONDONTWRITEBYTECODE=1). Files:
  experimental kv_cache (both), tests/test_phase4_5_e2e.py (fixture restored the
  shared app's key, limiter and registry: probe red on the old file),
  test_auth_bypass_regression, test_jwt_key_rotation (kid order, HS256-with-PEM),
  test_read_surface_auth (wrong tokens; the route walk now carries include prefixes
  and guards and reports websocket and bare routes), tests/test_installer_parity.py,
  tests/test_source_parity.py, test_m2_adversarial, test_ollama_client. One
  (M-43aae0c365) was a false alarm rather than a hole. No product defect found.
- Medium doc rows, 155: **90 fixed, 36 not_reproduced, 29 wont_fix.** Line-local:
  node docs/API.md, ARCHITECTURE.md, AUTOMATION_WORKFLOW.md, examples/demo.md;
  VERIFY.md step 3-5 greps widened (EC/OPENSSH keys, more file types, shared and
  experimental, -i) with hit lists that match what they return now (20, 4, 6, 8);
  ROADMAP, TEST_READY, PREMISES, D1, D2, D4, D6, D9, the desk review. No doc was
  newly marked historical. Agent configuration (AGENTS.md, packages/*/AGENTS.md,
  .claude/): false facts corrected, permissions and hooks unchanged.
- Found and recorded, not changed: the public docs routes (above), the root-only
  `.env` Read deny, old `.env` domain names kept on re-install, a stale
  CreditLedger docstring, the EchoBackend sentence in CLAUDE.md and rules/node.md.

Gates: PASS 33 on 2fcc07b, 3669329, 6692fe3, 98d780c, 43824ea, 25811a3, c2aa64c,
4ee4d41, c0ea522. This docs commit is covered by the final gate.
recheck_tool_rows.py after the last commit: `checked 536 closed tool rows: 0
mismatch(es)` (23 re-citations were needed across the round).

Measured after (ledger.jsonl, same classifier as 2026-11-17):
- tests: medium **195 open, 89 unresolved, 20 disputed** (was 244 / 122 / 26);
  155 fixed, 81 not_reproduced, 301 wont_fix.
- docs: medium **289 open, 87 unresolved, 23 disputed** (was 391 / 132 / 31);
  120 fixed, 55 not_reproduced, 66 wont_fix.
- shipped and everything else: unchanged.

Not done: the remaining 195 / 89 / 20 medium test rows and 289 / 87 / 23 medium doc
rows (most of the doc remainder is .agents/ notes and specs/); M-c6791e8e03 still
skipped (.env.example).

2026-11-22..23 session (STEP 0 verifier FAIL; three owner decisions; medium test and
doc rows). Commits 074507a (STEP 0), 52698cc, a544378, b71fdd3 (decisions),
4d1f62e, 8e0cfb1 (tests), 2df8717 (docs), plus this commit (23 doc rows, the tool
re-citations, NEXT.md, STATUS.md).
fixes.jsonl: 136 rows appended (`git diff 54d024d -- .remediation/fixes.jsonl --numstat`):
6 STEP 0 corrections, 108 model outcomes (one per id), 21 tool re-citations, and 1
citation spelled out in full (M-4a8aa93af2).
- STEP 0: the install.ps1 BOM test covers every .NET writer, cmdlet encoding, Out-File
  and redirect again (red with a planted `WriteAllText($WebEnvFile, ...,
  [System.Text.Encoding]::UTF8)`); M-cc6520d87f and M-45e8bfe29a re-cited (:267,
  lines 95-96); HS256 is refused by the allow-list itself (plain-string key PyJWT
  accepts for HMAC, plus a recorded `algorithms` argument); the log buffer must wait
  for its lock (red under `acquire(blocking=False)` and `timeout=0.05`); the route
  ratchet fails on an allowlist entry for a route no longer served unguarded.
- Decisions: see "Decided" above. The dead-host ratchet in
  tests/test_installer_defaults.py exempts only each installer's denylist line, and a
  test pins that the list is read by its matcher alone.
- Medium test rows, 55: **32 fixed, 13 not_reproduced, 10 wont_fix.** Every fix was
  seen passing under a mutation of the guarded code on the HEAD test and failing on
  the new one (PYTHONDONTWRITEBYTECODE=1, in a throwaway clone with PYTHONPATH at its
  packages). No product defect found.
- Medium doc rows, 53: **0 fixed, 23 not_reproduced, 30 wont_fix**, each against the
  code at its site: .agents/explorer_survey_3 (20), .agents/explorer_2 (23, split
  inference transport, no shipped caller), specs/the-agent-cannot-certify-itself.md
  (10, against the hooks and D14). No doc text changed for these rows.

Gates: PASS 33 on 074507a, 52698cc, a544378, b71fdd3, 4d1f62e, 8e0cfb1, 2df8717.
This commit is covered by the final gate.
recheck_tool_rows.py after the last code commit (8e0cfb1): 21 mismatches (20 rows,
all line moves from this round's test edits), 21 rows appended, re-run `checked 536 closed tool rows: 0 mismatch(es)`.

Measured after (ledger.jsonl, same classifier as 2026-11-17):
- tests: medium **141 open, 89 unresolved, 19 disputed** (was 195 / 89 / 20).
- docs: medium **244 open, 81 unresolved, 21 disputed** (was 289 / 87 / 23).
- shipped and everything else: unchanged.

Not done: the remaining 141 / 89 / 19 medium test rows and 244 / 81 / 21 medium doc
rows; M-c6791e8e03 still skipped (.env.example). Left open on purpose:
M-1db40179b1 / M-6051621146 (experimental backpressure window never fills; needs a
Zenoh harness), M-32a814470b (metering log check reads source text).

2026-11-23..24 session (STEP 0 verifier follow-ups; medium test and doc rows). Commits
2f49861, dcbaaa5, 92c8a9d, dd6bad6 (STEP 0: 4 model outcomes), 8f623b1, 07b9c98, 18e5825, 70ba7ef (tests),
1a863bd (D15, since renumbered D19, and two specs), fc73ea5 (three auth specs), plus this commit (58
re-citations, NEXT.md, STATUS.md). fixes.jsonl: 149 rows appended
(`git diff e69c2c6 --numstat -- .remediation/fixes.jsonl`): 91 model outcomes (one per
id) and 58 tool re-citations.
- STEP 0: the protected-path hook resolves paths before matching (`//`, `/./`, `..`,
  `cd` within the command, the payload cwd, case, globs, existing symlinks; an argument
  it cannot resolve in a command mentioning the zone is denied). Only stricter: every
  old case still passes; 25 new cases red on the HEAD hook; 8 mutants killed; D14
  records the scope. M-179969a1da relabelled fixed. The launcher claims success only
  once /health answers (default wait 30 s; alive-but-silent is exit 3 and left
  running); M-955ef6a121 relabelled fixed, M-f3568e2b0c fixed. The BOM test catches a
  StreamWriter and `-Encoding:UTF8` (5 planted forms red). A mixed router list keeps
  the operator's routers (install.sh `without_dead_routers`, install.ps1
  `Remove-DeadRouters`; executed and static tests red first). The harness let the
  hook be edited.
- Product defects found and fixed: `create_app(cors_origins=["*"])` in both services
  installed reflected-origin credentials (only Settings refused it); the Scheduler's
  HTTP fallback sent a node's credential and the prompt over plain http:// to any
  registered address. Decision **D19** (numbered D15 until 2026-11-24): no plaintext dial off the local network, with
  D12's locality rule moved to `pi_shared.locality`.
- Medium test rows, 54: **32 fixed, 20 not_reproduced, 2 wont_fix.** Every fix was seen
  passing under a mutation of the guarded code on the HEAD test and failing on the new
  one (PYTHONDONTWRITEBYTECODE=1, python -B, in a throwaway clone with PYTHONPATH at its
  packages; one race fix, M-ca1326830f, shown stable x25 instead). Two shared-app
  fixtures were seen leaking state by a probe test.
- Medium doc rows, 33: **24 fixed, 2 not_reproduced, 7 wont_fix**, each against the
  code (plus STEP 0's three doc rows, all fixed): specs/node-reachability.md, specs/scheduler-persistence.md,
  specs/authenticated-mesh-ingress.md, specs/scheduler-node-auth.md,
  specs/node-control-api-auth.md. Stale statements get dated corrections in place.
  Two of these rows were real test gaps, fixed in tests (telemetry not restored,
  per-node token with two nodes), and one a code defect (M-f55f76a706, D19).
- Method note: the throwaway clone runs only with `PYTHONPATH` at its own packages; one
  mutation run without it imported the main tree and "passed" for the wrong reason, and
  was redone.

Gates: PASS 33 on 2f49861 (first run failed on mypy (tests), fixed by amend), dcbaaa5,
92c8a9d, dd6bad6, 8f623b1, 07b9c98, 18e5825; 70ba7ef, 1a863bd, fc73ea5 and this commit
are gated after this text was written (see the final report).
recheck_tool_rows.py after the last code commit (fc73ea5): 58 mismatches, all line
moves from this round's edits; 58 rows appended; re-run `checked 536 closed tool rows:
0 mismatch(es)`.

Measured after (ledger.jsonl, same classifier as 2026-11-17):
- tests: medium **101 open, 89 unresolved, 5 disputed** (was 141 / 89 / 19).
- docs: medium **210 open, 81 unresolved, 21 disputed** (was 244 / 81 / 21).
- shipped and everything else: unchanged.

Not done: the remaining 101 / 89 / 5 medium test rows and 210 / 81 / 21 medium doc
rows; M-c6791e8e03 still skipped (.env.example). Left open on purpose: M-d3bfd9f043,
M-e77e1240be, M-d81e238790 (node control-API tests use raise_server_exceptions=False
because other modules leak mocks onto app.state), M-1db40179b1 / M-6051621146 (Zenoh
backpressure harness), M-32a814470b. The `.env` Read deny is still root-only.

2026-11-24 session (STEP 0: decision renumbering; medium test and doc rows). Commits
459495b (STEP 0), 4624d2a, cda7061, 850bca0, fb87636, c76044b, plus this commit (52
re-citations, NEXT.md, STATUS.md). fixes.jsonl: 130 rows appended
(`git diff 5d52da1 --numstat -- .remediation/fixes.jsonl`): 4 STEP 0 corrections,
74 model outcomes (one per id) and 52 tool re-citations.
- STEP 0: this branch's D15 is now **D19** (`docs/decisions/D19-no-plaintext-dial-off-the-lan.md`,
  index row, node_dispatch docstring, test, spec, this file); the 4 fixes rows that
  cited D15 have corrected rows appended (old rows untouched). D19 names Tailscale /
  CGNAT (100.64/10) as refused and says such a node is reached over the mesh; the
  Scheduler dial test pins 100.64.0.1 and 100.101.102.103 (red with 100.64/10 added
  to the local list). `create_app(cors_origins="...")` in both services is refused by
  type: a bare string reached Starlette, whose allowlist check is then a substring
  match (`https://app.ex` admitted under `"https://app.example"`, measured).
- Product defects found and fixed: the bare-string CORS case above;
  `POST /v1/chat/completions` read the global `get_settings()` for dispatch while its
  dependencies read the injected Settings (now a `Depends`; M-7763bcc197,
  M-5077768252); install.ps1 took the fleet token and invite code only as parameters
  (now `$env:` defaults plus a warning; M-0e0182bae2; static tests only, pwsh absent,
  so the PowerShell runtime is UNVERIFIED).
- The node `app.state` leak is fixed at its source: `packages/node/tests/conftest.py`
  `restore_app_state` restores `app.state` and `app.dependency_overrides` after every
  test. Shown: the strict auth test fails 4 times in suite order without it.
  `test_control_api_auth.py` now raises server exceptions and pins each route's exact
  answer; M-d3bfd9f043, M-e77e1240be, M-d81e238790 closed.
- Medium test rows, 60: **43 fixed, 13 not_reproduced, 4 wont_fix.** Every fix but
  two was seen passing under a mutation on the HEAD test and failing on the new one
  (PYTHONDONTWRITEBYTECODE=1, python -B, throwaway clone, PYTHONPATH at its
  packages); the two route rows (M-7763bcc197, M-5077768252) were red first against
  the old route itself. Void first attempts were redone and are recorded in the claim
  (incomplete nonce mutant, a shell-split selector, a scan seeing the other test copy,
  a refresh-task test that the instant sleep made pass).
- Medium doc rows, 14: **11 fixed, 0 not_reproduced, 3 wont_fix**:
  specs/something-outside-the-process-notices.md (4 fixed),
  specs/close-the-open-http-surface.md (3 fixed, 1 wont_fix),
  specs/what-two-machines-found.md (3 fixed, 2 wont_fix), specs/node-control-api-auth.md
  (1 fixed). Dated corrections in place, each against the code.

Gates: PASS 33 on 459495b, 4624d2a, cda7061, 850bca0, fb87636, c76044b. This commit
is covered by the final gate.
recheck_tool_rows.py after the last code commit (c76044b): 56 mismatches (52 rows; all
line moves from this round's edits), 52 rows appended, re-run `checked 536 closed
tool rows: 0 mismatch(es)`.

Measured after (ledger.jsonl, same classifier as 2026-11-17):
- tests: medium **43 open, 89 unresolved, 3 disputed** (was 101 / 89 / 5).
- docs: medium **196 open, 81 unresolved, 21 disputed** (was 210 / 81 / 21).
- shipped and everything else: unchanged.

Not done: the remaining 43 / 89 / 3 medium test rows and 196 / 81 / 21 medium doc
rows; M-c6791e8e03 still skipped (.env.example). Left open on purpose: M-4db89c517a
(environment isolation with no code mutant to prove it), M-9f0ce6c371 (the router
treats a graceful undeclare and an abrupt drop as one DELETE, so no router mutant
separates them), M-1db40179b1 / M-6051621146 (Zenoh backpressure harness),
M-32a814470b. The `.env` Read deny is still root-only.

2026-11-25 session (STEP 0 verifier FAIL: model-row citations, request paths reading the
global Settings; medium test and doc rows). Commits e4c575b (STEP 0), 9907e2f, 3a379e6 (tests), 66bdb3b, 8ddd71a, dae691e, 6a3eeb3 (docs; dae691e also widens the bandit step), plus this commit (35 tool re-citations, NEXT.md, STATUS.md). fixes.jsonl: 168 rows
appended (`git diff a0abac5 --numstat -- .remediation/fixes.jsonl`): 39 STEP 0
re-citations (37 ids), 94 model outcomes (one per id) and 35 tool re-citations.
- STEP 0: `.remediation/scripts/recheck_model_citations.py` re-checks every
  `path:N` / `path:N-M` in closed model rows (file exists, in bounds, a snippet written
  with the citation within 10 lines; the row's own snippet for wont_fix/not_reproduced
  rows near their own line). First run 131 mismatches; after grammar fixes 36; 39 rows
  appended; 0. tests/test_audit_recheck_model_citations.py (11 tests; six script mutants
  killed; the first run found a real gap: a bare `:N.` ending a sentence was skipped).
  M-cc24ce0056 now cites install.ps1:466 and :545-552. **Run it with recheck_tool_rows
  at the end of every round** (top of this file). Bounds alone cannot see a moved line:
  older evidence without a backtick snippet is only bounds-checked.
- Request paths read the injected Settings (verifier finding): `get_mesh_client` is a
  dependency taking Settings (mesh timeouts), `/v1/chat/completions` takes it by
  Depends, `POST /v1/credentials` reads the key path and the TTL cap from the injected
  Settings, and the node's telemetry/control routes read node_id and build Runtime from
  it. Grep of both services: the remaining `get_settings()` calls are startup only
  (lifespan, build_store, build_rate_limiter, module-level app, ZenohRouter init).
  Red on HEAD src: scheduler 4, node 2; single-site mutants killed.
- Medium test rows, 33: **22 fixed, 7 not_reproduced, 4 wont_fix** (node and
  scheduler 17, experimental 16). Every fix but the two comment-only corrections
  (M-56104d9a98, M-88322a5716) was seen passing under a mutation on the HEAD test and
  failing on the new one (/tmp/pi_work/mut.py: mutant in place, HEAD copy of the test
  vs the new one, source restored byte-identical). Defects found in tests: the node
  settings tests left a patched Settings cached for the rest of the session
  (`node-test-123`); the experimental bytes test packed big-endian with no PITP header,
  which the engine decodes as native order, so it was decoding garbage.
- Medium doc rows, 61: **10 fixed, 29 not_reproduced, 22 wont_fix**:
  .agents/explorer_survey_1 (12), .agents/explorer_1 (9), .agents/explorer_3 (9),
  docs/historical (8), specs (23). Dated notes in place; docs/historical/README.md's
  false-claims table gained three rows. One real gate gap found from a doc row: the
  bandit step never scanned packages/shared/src (M-c7877ecd8d; verify.sh now does,
  tests/test_bandit_scans_every_package.py red first on the HEAD script).
- Left open on purpose, new this round: M-c1343d1cbd (Scheduler `POST /infer` serves
  any fleet-token holder, i.e. any node, with no tenant or metering -- needs a decision
  like D10/D11 did for reads); M-eae49d1a6a, M-3da2ebb4a9, M-0ecb4acca9, M-933cdb0bda
  (experimental Raft test: a mutant gave HEAD failed / new passed, timing-dependent, so
  no assertion was kept without a reliable red); M-ef7c9132b5, M-9d3fffc63a,
  M-1b5d637d18 (experimental transport, same Zenoh harness as M-1db40179b1).
- Local only: `pip check` in .venv reports public-intelligence-shared 0.1.0 installed
  against the ==1.0.0 pin -- stale editable metadata on this machine; re-run the
  install line in CLAUDE.md to refresh it.

Gates: PASS 33 on e4c575b, 9907e2f, 3a379e6, 66bdb3b, 8ddd71a, dae691e, 6a3eeb3. This commit is covered by the final gate.
recheck_tool_rows.py after the last code commit: 35 mismatches (all line moves from this
round's edits), 35 rows appended, re-run `checked 536 closed tool rows: 0 mismatch(es)`.
recheck_model_citations.py: `checked 1431 citations in 1516 closed model rows: 0 mismatch(es)`.

Measured after (ledger.jsonl, same classifier as 2026-11-17):
- tests: medium **13 open, 89 unresolved, 0 disputed** (was 43 / 89 / 3).
- docs: medium **135 open, 81 unresolved, 21 disputed** (was 196 / 81 / 21).
- shipped and everything else: unchanged.

Not done: the remaining 13 / 89 / 0 medium test rows and 135 / 81 / 21 medium doc rows (the
89 unresolved test rows were not started); M-c6791e8e03 still skipped (.env.example).
Still open from earlier: M-4db89c517a, M-9f0ce6c371, M-1db40179b1 / M-6051621146,
M-32a814470b. The `.env` Read deny is still root-only.

## Round 2026-11-26 / 12-04 (verifier FAIL on line citations, D20, medium rows)

- **STEP 0, citations made checkable** (b3b23cf). `recheck_model_citations.py` now
  requires a snippet on every citation in fixes.jsonl rows from line 2659
  (`STRICT_FROM_LINE`), matched within 3 lines; older rows stay bounds-checked. A path
  that normalises out of the repo prints `EXTERNAL ... not checkable` and is skipped,
  so a worktree agrees with the main checkout. Four tests red first; three script
  mutants killed. Corrected rows: M-9aab1095b9, M-abcc1023d8, M-d288ac4a41
  (control.py:20), M-11848efafa (:188-189), M-2675e7f340 re-cited; M-e73a0268cc
  relabelled **fixed** (the spec now says where the private key lives; .gitignore:13).
  The TTL-cap test gives the global Settings a valid key path too, so it fails on the
  cap alone (pre-fix src, cap read globally, cap removed: all red on the cap).
  **Known limit:** a 3-line window would not have caught control.py:19 vs :20 by
  itself; the snippet catches moved code, not an off-by-one inside the window.
- **STEP 1, D20** (2df4984). The Scheduler's `POST /infer` takes the gateway's JWT and
  answers 410 Gone with a pointer; the fleet token alone is 401. The website's status
  probe uses `/v1/chat/completions` as a requester (SCHEDULER_PLAYGROUND_JWT). The
  live deploy repo still posts to `/infer` and will read the 410; it is not edited
  from here.
- **Found from doc rows, partly fixed in shipped code** (78a2d7f): the dashboard's
  status cards rendered constants as readings ("SHA-256 VERIFIED", "Gossip Scouting:
  ENABLED", "Zenoh / SharedMem IPC", "Sliding Window WAN", and `telemetry_count || 1`).
  **Correction (verifier FAIL, 2026-12-04):** 78a2d7f removed those but left four more
  and called M-6e944eb999 fixed: a constant "AES-256-GCM" badge, "15.0s Max Idle"
  (the Scheduler evicts at 90s by default), "Dampener Active", and a bare "Zenoh"
  beside "Disconnected / Direct". Those are fixed in the next round's STEP 0;
  M-6e944eb999 and M-89cc28d433 have corrected rows appended.
- **Correction (verifier FAIL, 2026-12-04):** `test_infer_needs_a_requester_and_is_gone.py`
  said its fixture node "could serve the request", but it had no heartbeat, so on the
  pre-D20 route selection found no candidate and answered 404 before dispatching: the
  "nothing dispatched" assertions were vacuous. The fixture now gives it a live
  heartbeat; on 2df4984~1 the fleet-token test fails on `assert 1 == 0` (the old route
  really dispatched), 3 failed / 1 passed; 4 pass on the current route.
- **Known limit of `recheck_model_citations.py`:** strict rows are checked even after a
  later row supersedes them, and fixes.jsonl is append-only, so a moved strict citation
  cannot be repaired by appending a re-cite. Keep edits to strict-cited files inside the
  3-line window (the infer test's helper went to the end of the file for this reason),
  or decide to have the checker skip superseded strict rows.
- Gates: PASS 33 on b3b23cf, 2df4984, 8afbe75, 78a2d7f, 2e4d85b, b8bcd43; this
  commit is covered by the final gate. After the last row:
  `checked 1690 citations in 1601 closed model rows, and 94 strict fixes.jsonl rows from
  line 2659: 0 external, 0 mismatch(es)`; recheck_tool_rows `checked 536 closed tool
  rows: 0 mismatch(es)`.
- Rows this round (fixes.jsonl lines 2659-2752, b3b23cf..15e1144, counted from the
  file): **94 rows: 55 wont_fix, 31 not_reproduced, 8 fixed.** The round's report said
  57 / 33 / 9; that was wrong. Per-commit detail: the commit messages of 8afbe75,
  78a2d7f, 2e4d85b, b8bcd43 and 15e1144. A drafted batch of 16 agent-note rows (m2_explorer_remediation_1,
  m2/m3 reviewer dispatches, m3_auditor_1, m2_worker_remediation, m3_reviewer_1/2)
  was lost with /tmp during a pause and is NOT applied; those ids are still open.

Measured after (ledger.jsonl, same classifier as 2026-11-17):
- tests: medium **12 open, 88 unresolved, 0 disputed** (was 13 / 89 / 0).
- docs: medium **53 open, 81 unresolved, 20 disputed** (was 135 / 81 / 21).

Not done: the remaining open / unresolved / disputed medium test and doc rows above
(the 88 unresolved test rows were not started); M-c6791e8e03 still skipped. Still open
from earlier: M-4db89c517a, M-9f0ce6c371, M-1db40179b1 / M-6051621146, M-32a814470b,
the experimental Raft/transport test rows. The `.env` Read deny is still root-only.

- Phase 1: all 4,167 dispatches read; escalations answered; clean-unit resampling
  found a hole, answered by re-reading all 571 empty code/test pairs. 802 empty pairs
  over agent notes / historical docs were NOT re-read: a recorded known gap.
- Adjudication: judge calibrated 20/20; every candidate has a terminal verdict;
  every rejection was re-judged by a second judge. Full record: `adjudication.md`,
  design: `specs/audit-adjudication.md`.
- `ledger.jsonl`: 6,643 rows (920 tool, 6 observed, 5,717 adjudicated). Model rows:
  open 4,799 · disputed 424 · unresolved 494.

## Round 2026-12-04/05 (verifier FAIL on b3b23cf..15e1144; package tests under mypy)

- **STEP 0** (24f899a): dashboard constants removed (see the corrections in the round
  above), the D20 test's node given a live heartbeat, NEXT.md counts corrected.
- **STEP 1, the gate type-checks both package test suites** (next commit).
  `scripts/verify.sh` ran mypy on each package's src and on root tests/, never on
  packages/node/tests or packages/scheduler/tests. Now `mypy (node tests)` and
  `mypy (scheduler tests)` run under each package's own config, and the scheduler
  config's `tests.*` override (disallow_untyped_defs = false) is removed, so both are
  full strict like root tests/ (node keeps its `ignore_missing_imports`, which changed
  no count). Errors fixed: **scheduler 216 in 34 files** (181 with the override, 35 more
  without it), **node 74 in 25 files**, all to 0. **No allowlist.** Kinds of fix:
  return/param annotations; `cast(FastAPI, client.app)` for TestClient's ASGI-typed
  `.app`; monkeypatch / patch by dotted string instead of reaching through a module's
  implicit re-export (`collector.psutil` -> `"node.telemetry.collector.psutil.X"`, the
  same object); typed locals for TestClient's Any-typed responses; fixture generators
  typed `Iterator[...]`; casts of mocks the tests built (`cast(AsyncMock,
  runtime.ollama_client)`). Eight narrow, coded ignores were added, each with its reason
  on the line: NodeStatus str-mixin equality (4, the property under test), a
  parametrized kwarg name (1), pydantic-settings' `_env_file` (2), zenoh's unannotated
  `undeclare` (1). Seven existing ignores were removed (stale, wrong code, or replaced
  by a typed rewrite). One new `Any`: a local in a function already returning
  `list[Any]`. Test counts unchanged: node
  519, scheduler 831, on HEAD and after. `tests/test_mypy_checks_every_test_suite.py`
  (red first: 2 failed on the HEAD script and config) fails if a package suite leaves
  the gate, is checked with `--exclude`, or a package config loosens mypy for tests.
  The gate goes from 33 to 35 checks.
- recheck_tool_rows after STEP 1: 52 line-move mismatches, 47 re-cite rows appended
  (one id printed twice; T-6fbc9bcf51, T-5a0990212d, T-4882e49201 snippets follow the
  cast), then 0.
- **Gate FAIL on 889336e, twice, not caused by it** (e361497): the real installer step's
  fresh resolve got fastapi 0.165.1 + opentelemetry-api 1.46.0, and every request
  500'd (`get_logger()` TypeError), so `install.sh --start` never saw /health. Reproduced
  in a throwaway install; fastapi 0.164.0 fails the same way; opentelemetry-api 1.45.3
  fixes it. `opentelemetry-api<1.46` added to both packages, lines byte-identical to
  dev's 5be0d76. The root .venv still has fastapi 0.141.1, which is why only the
  fresh-install step saw it. Lift the cap when fastapi passes the arguments by keyword.
- **STEP 2, 15 medium doc rows** (final commit): **2 fixed, 3 not_reproduced, 10
  wont_fix.** Found from a doc row and fixed in shipped code: install.sh and
  install.ps1 accepted Python 3.10 while the node declares `requires-python >=3.11`
  (M-2b652be0c2, M-696f42532e); `tests/test_installers_require_the_python_the_node_does.py`
  red first (2 failed: `assert 10 == 11`), reads the floor from the package metadata.
  install.ps1 is checked statically only (no pwsh here). An older test pinned the
  stale floor (`test_windows_python_candidates_must_be_3_10_or_newer` asserted
  `-ge 10`; it failed after the fix, caught by STATUS.md's root run): renamed
  `..._must_meet_the_package_floor`, asserts `-ge 11`. not_reproduced: M-4847369307
  (no non-container sandbox path), M-ea2a91ec3f, M-9325ed03b9 (launcher checks
  identity; automated tests exist). wont_fix: M-1e6b3b9f23, M-00c4a0abf7, M-6e593139a0
  (spec-disclosed probe limits; the last needs an optional gpu_utilization on the wire),
  M-b5c8bc45eb, M-88bc83cc57, M-a512d71bc2, M-6e8b0e6ac9, M-fa563b0bb7, M-f7513574eb,
  M-581de439a8 (historical notes).

Gates: PASS 33 on 24f899a; FAIL 34/35 twice on 889336e (installer step, above); PASS 35
on e361497. This commit is covered by the final gate.
Rechecks after the last row: `checked 1742 citations in 1616 closed model rows, and
158 strict fixes.jsonl rows from line 2659: 0 external, 0 mismatch(es)`;
`checked 536 closed tool rows: 0 mismatch(es)`.

Measured after (ledger.jsonl, same classifier as 2026-11-17, rebuilt as
/tmp/pi_tools/count.py and checked to reproduce 12/88/0 and 53/81/20 on 15e1144):
- tests: medium **12 open, 88 unresolved, 0 disputed** (unchanged; the 12 open are the
  ones left open on purpose in earlier rounds, reasons recorded above).
- docs: medium **38 open, 81 unresolved, 20 disputed** (was 53 / 81 / 20).

Not done: the 12 / 88 / 0 test rows and 38 / 81 / 20 doc rows above; M-c6791e8e03
still skipped; the strict citation checker's superseded-row limit (above) is a
decision, not made. The `.env` Read deny is still root-only.

## Round 2026-12-05 (verifier FAIL: 3.11/3.12 regression; citation checker)

- **STEP 0** (be1409e): 889336e's `cast(AsyncGenerator[... memoryview[int] ...], ...)`
  in packages/node/tests/test_sandbox_log_stream_reaches_live_events.py is evaluated at
  runtime, and `memoryview` is subscriptable only from 3.14: 2 node tests failed on
  3.11.15 (`TypeError: type 'memoryview' is not subscriptable`), reproduced here in a
  3.11 venv. Quoted. Grep of src/tests/scripts/hooks for other 3.12+/3.14-only typing
  (subscripted memoryview, PEP 695 `type`/generic syntax, TypeIs/ReadOnly/override,
  newer stdlib APIs) found nothing else. **Gate gap closed:** the gate now runs the
  node, scheduler and root suites under python3.11 and python3.12 (both installed
  here) in cached venvs under `.venv/compat/` (`scripts/compat_venv.sh`); absent ->
  `skipped` "(not installed)", on GitHub Actions -> `skipped` "(CI matrix leg)",
  `--quick` skips only their root runs. `tests/test_gate_runs_suites_under_older_pythons.py`
  (8 red on the old gate) includes planting the exact cast and running the 3.11 step
  under a real python3.11: red, and green with it quoted. Cost: ~5 min per interpreter
  on a full run (root suite), ~25 s on --quick. Gate 35 -> 43 checks.
- **STEP 1** (5528a2c): recheck_model_citations.py checks each strict row at the
  commit that appended it and the latest per id at the working tree (above).
  `tests/test_audit_recheck_model_citations.py`: 3 new tests, all red on the old
  checker. Two rows re-cited (M-99b81a9b2f, M-c7877ecd8d) for verify.sh lines STEP 0
  moved.
- **STEP 2**: medium test rows 49 settled (773c89ee 1 fixed + 20 not_reproduced;
  daed5aa 17 not_reproduced; 4ca781c 11 not_reproduced). M-7cf4160789 fixed: both
  registration-payload tests assert one request (a tightening; it passed on first
  run because the code was right, so there was no red run to see). Medium doc rows 37
  settled (ced3057 2 not_reproduced + 16 wont_fix; ae1a068 1 not_reproduced + 18
  wont_fix), all historical .agents notes.

Gates: PASS 43 on be1409e and on 5528a2c (full); PASS 38 --quick on 773c89e, daed5aa,
4ca781c, ced3057, ae1a068 (root suites and installer skipped, recorded). This commit is
covered by the final full gate.
Rechecks after the last row: `checked 1929 citations in 1702 closed model rows, and 246
strict fixes.jsonl rows from line 2659 (each at the commit that appended it, the latest
of each of 244 ids also at the working tree): 0 external, 0 mismatch(es)`;
`checked 536 closed tool rows: 0 mismatch(es)`.

Measured after (/tmp/pi_tools/count.py on ledger.jsonl, same classifier):
- tests: medium **12 open, 39 unresolved, 0 disputed** (was 12 / 88 / 0).
- docs: medium **1 open, 81 unresolved, 20 disputed** (was 38 / 81 / 20).

Not done: the 39 unresolved test rows (among them M-0b5158c955, the node completion
cache shared across tenants, and M-c33a8e2dfe / the dependency-override rows, which
need a decision or a repro, not a citation); the one open doc row M-cfea309e1b, which
is real in shipped code (`ChatCompletionRequest.temperature` / `max_tokens` are
accepted and never forwarded to the node) and needs a spec; 81 / 20 doc rows;
M-c6791e8e03 still skipped. The `.env` Read deny is still root-only.

## Round 2026-12-05 (post-merge: audit + dev/v1-completion)

- **STEP 1**, one commit each, each test red first and red again with its fix removed
  (PYTHONDONTWRITEBYTECODE=1, python -B):
  - 3e28011 **M-cfea309e1b fixed**: `temperature` reaches Ollama as `options.temperature`
    over HTTP and mesh, streaming and not. The gateway bounds it to 0..2 (strict; NaN/inf
    fail the bounds) and defaults to None, not an invented 1.0. It is signed into the
    D13 digest (presence byte + binary64), so **PROTOCOL_VERSION 3 -> 4** (OPERATING.md
    Upgrading). Memo: the key includes temperature, and temperature > 0 is never
    memoised (specs/temperature-reaches-ollama.md). The stand-in Ollama echoes
    `[temperature=X]`.
  - b6af375 **M-0b5158c955 fixed, decision D22**: the node memo is per requester. The
    gateway sends `cache_scope = HMAC-SHA256(node token, "pi-cache-scope/v1\n" + tenant)`
    on the HTTP dial, and an unscoped request is never memoised (fail closed). Red run:
    tenant B got tenant A's `answer #1`. Mixed versions: an old node behind a new
    Scheduler keeps the shared memo (D22 says so).
  - b242709 recheck_model_citations.py refuses a shallow clone (exit 2) instead of a
    silent HEAD-only check; tested with a real `--depth 1` clone.
  - d9db278 TestClient helpers return a Protocol (status_code/text/headers/json()), not
    Any: four helpers (three from fe71826, one from 89695ba). A misspelt
    `.stauts_code` now fails strict mypy in each file.
  - 0815e2b a scheduler test pins `trust_env=False` on both node dials (the old suite
    passed 966 with it forced True); 7d742a2 the "AEAD Encrypted" JSX comment is gone,
    with a source-level test; b3c484f an interrupted gate (INT/TERM to its process
    group) kills the installer's group. The first attempt failed in the `| tee` case:
    bash's "Terminated" report SIGPIPEd the subshell before its trap ran. PIPE is
    ignored while waiting, and it exits 130/143 (bash 3.2 has no $BASHPID). **Only bash
    3.2 was run here; bash 5 is CI's to show.**
- **The merged HEAD carried 147 citation and 47 tool-row mismatches** (measured on a
  clean 018c6a3 worktree; neither recheck is in the gate, and the merge was never
  rechecked). b8abe94 re-cites them: 46 tool rows (today's line as the snippet), 62 model
  rows automatically (every derived snippet reviewed, three redone by hand), and 16 by
  hand where the code changed. Three package-doc rows go wont_fix -> fixed, because the
  dev branch corrected the claims in place.
- **STEP 2**: 8c3bc71 **M-8fe4c55d6c fixed in code**: advertised model names are printable
  ASCII without whitespace, 1..256 chars, at most 1024 per node (they all land in
  /v1/models). Plus 34 test rows (30 not_reproduced, 4 wont_fix); a probe showed
  create_app builds fresh state per test, ASGITransport never runs the lifespan, and
  route auth sees the override. 0cc23da settles the last 3 unresolved test rows.
  4d70469: 9 of 20 disputed doc rows (4 fixed, 3 not_reproduced, 2 wont_fix).
- fixes.jsonl this round (`git diff 018c6a3..HEAD`): 177 rows over 176 ids, of which 119
  are re-cites. Outcomes across all rows: 34 fixed, 63 wont_fix, 80 not_reproduced.

Gates: PASS 43 on b3c484f (full, after STEP 1). The commits after it touch only
`packages/scheduler/src/scheduler/models/node.py` + its test (8c3bc71) and the ledger;
the scheduler suite (989 passed), the root wire contract and walkthrough, and both
packages' lint/mypy were run on 8c3bc71. This commit is covered by the final full gate.
Rechecks after the last row: `checked 2052 citations in 1751 closed model rows, and 423
strict fixes.jsonl rows from line 2659 (each at the commit that appended it, the latest of
each of 373 ids also at the working tree): 0 external, 0 mismatch(es)`; `checked 536
closed tool rows: 0 mismatch(es)`.

Measured after (/tmp/pi_tools/count.py on ledger.jsonl, same classifier):
- tests: medium **12 open, 0 unresolved, 0 disputed** (was 12 / 39 / 0; the 12 open are
  the ones left open on purpose in earlier rounds).
- docs: medium **0 open, 81 unresolved, 11 disputed** (was 1 / 81 / 20).

Not done: the 81 unresolved and 11 disputed medium doc rows; the 12 open test rows;
M-c6791e8e03 still skipped. The interrupt trap is unrun under bash 5. Neither recheck is in
the gate, by design, so **a merge must be followed by both rechecks**: this one was not,
and carried 194 stale citations. The `.env` Read deny is still root-only.

## Round 2026-12-06 (verifier FAIL on 6b8bb81: non-finite 500, D22 residual, untyped helpers)

- **STEP 0**, one commit each:
  - 522a5ba **a non-finite number is a 422, not a 500.** Both services' 422 handlers
    echoed the client's value as `detail[].input`; Python's JSON parser accepts
    `NaN`/`Infinity` and reads `1e999` as inf, and `JSONResponse` cannot encode a
    non-finite float, so any validation error carrying one was a 500, on any field.
    Each error is now `type`/`loc`/`msg` only, on gateway and non-gateway routes and
    on the node. New tests post every leaf of every body route (and the whole body)
    with `NaN`, `Infinity`, `-Infinity`, `1e999`, `-1e999` to the real apps: red on
    the old handlers (scheduler 42 failed, node 11 failed), green after (47, 21).
    Probe before the fix: scheduler 245 of 270 requests 500, node 50 of 50. Spec:
    specs/validation-errors-do-not-echo-input.md. The sanitiser is not in
    packages/shared: its README keeps that for code whose divergence fails silently.
  - 6e170f8 **D22 states its residual**: inside one tenant a hit still shows, by
    content and timing, that someone in the tenant asked that prompt; accepted
    because the tenant is the unit of trust (rate limit, metering, credit, batch),
    `sub` defaults to "requester", and separate tenants or a TTL of 0 are the levers.
  - bffc202 **no package test helper returns Any**: 66 returns in 29 files.
    Red: a misspelt read appended to each of the seven response/result helper
    files passed strict mypy ("Success: no issues found in 7 source files"); after,
    each is an attr-defined error. Left as Any on purpose: the Protocol's `json()`
    (twice) and `_FrozenWallClock.__getattr__`. Root tests/ still has 24 functions
    returning Any (module loaders, fakes); not in this round's scope.
- **STEP 1, all 12 parked test rows closed** (they needed a Zenoh harness, and an
  in-process `zenoh.open()` plus a child process were enough):
  - c721436 **M-9d3fffc63a was a real bug** in the experimental transport:
    `_on_ack` runs on Zenoh's thread and `asyncio.Event.set()` from there never woke
    a sender held by a full window. Fixed in both copies (parity drift stays 22).
    The window test now uses the real receiver, fills the window and asserts the
    router's ACK count (M-1db40179b1, M-6051621146, M-1b5d637d18, M-ef7c9132b5):
    red 2 failed (TimeoutError), green 10/10; window-ignoring mutant killed.
  - c9d0928 M-32a814470b (a real metered request, every log record read;
    prompt-logging mutant: new 2 failed, old source check 20 passed), M-9f0ce6c371
    (node process killed, evicted in ~0.05 s; DELETE-ignoring mutant fails both;
    no mutant can separate graceful from abrupt, the router has one DELETE path),
    M-4db89c517a (the lifespan's ZenohRouter read the ambient settings; now passed
    in; red AssertionError, green).
  - d66ed1f the four experimental Raft rows: the test stops the leader,
    polls instead of sleeping, requires the lone leader's TimeoutError and an
    unapplied entry. Mutants (old | new, 3 runs): no re-election 2/3 passed | 3/3
    failed; apply-on-timeout 3/3 passed | 3/3 failed. No fair mutant for the
    sleep-to-poll change (a slow apply stalls heartbeats under the engine lock).
    Found, not fixed (cut from v1): the engine prunes a peer 5 s after last
    contact, so a lone survivor later counts as its own majority.
- **STEP 1, docs**: 08649ff settles all 92 remaining medium doc rows: 2 fixed (two
  spec sentences that were wrong), 45 not_reproduced, 45 wont_fix. Plus 29
  re-cites for lines this round moved.

How this round ran: STEP 1 and item 3 were written and tested in a throwaway worktree
(`/tmp/pi_wt`, branch `wip/step0-item3`, `PYTHONPATH` set to its own `src` so the
worktree's code was what ran) while the gate ran on the main tree, then cherry-picked.
**Do not run heavy work beside the gate:** the gate on 6e170f8 failed one website test
on a timeout (10.4 s against 5 s) while the worktree's root suite ran alongside it. The
file passed alone (98/98), and the next gate, run alone, passed.

Gates: PASS 43 on 522a5ba; FAIL 42/43 on 6e170f8 (that timeout; the commit is a doc);
PASS 43 on bffc202 (its tree includes 6e170f8); PASS 43 on 08649ff (all STEP 1 commits). This commit is covered
by the final gate.
Rechecks after the last row: `checked 2336 citations in 1855 closed model rows, and 556
strict fixes.jsonl rows from line 2659 (each at the commit that appended it, the latest of
each of 499 ids also at the working tree): 0 external, 0 mismatch(es)`; `checked 536
closed tool rows: 0 mismatch(es)`.

Measured after (/tmp/pi_tools/count.py on ledger.jsonl, same classifier):
- tests: medium **0 open, 0 unresolved, 0 disputed** (was 12 / 0 / 0).
- docs: medium **0 open, 0 unresolved, 0 disputed** (was 0 / 81 / 11).

Not done: M-c6791e8e03 still skipped (.env.example). Root tests/ helpers returning
Any. The interrupt trap is still unrun under bash 5. The experimental Raft engine's
liveness-based quorum is recorded, not fixed. The `.env` Read deny is still
root-only.

## Round 2026-12-06 (verifier FAIL on 98bd04a: D22 credit, shm token check, M-ddf751a39a)

Stopped early on the owner's instruction, after STEP 0 and STEP 1. STEP 2 was not started
in the repo.

- **STEP 0** (one commit each):
  - 5127fcf D22 said credit is keyed on the tenant. It is keyed on `node_id`
    (`ledger.record_host_contribution(node_id=node.node_id, ...)` in api/openai.py).
    Corrected. The round note above that lists "credit" among tenant keys repeats the
    same error and is left as it was written.
  - 7128780 the experimental shm window test asserts each token is `shm://pi_shm_...`
    again. Mutation (both copies, `if is_local:` -> `if False:`,
    PYTHONDONTWRITEBYTECODE=1): old test 2 passed; new test 2 failed; real code 5 passed.
  - 3aeaa14 M-ddf751a39a relabelled `wont_fix`: the claim is true. The token is 25 bytes
    (b'shm://pi_shm_e08b9cd1f675' 25, measured), not the 20 the note says.
    M-ced2db5220 is also `wont_fix`, not `not_reproduced`: at 060f3c7 the root suite
    patched `httpx.AsyncClient.post` and ran the node on a MagicMock. Both are historical
    notes and were not edited. 8 rows re-cited for lines that 7128780 moved.
- **STEP 1**: `.remediation/scripts/remaining.py` and `tests/test_audit_remaining.py`
  (43 cases). Red: collection error, because the script did not exist. Mutation: moving
  the tests rule ahead of the experimental rule fails
  `experimental/node/tests/test_transport.py -> experimental`.

**Reconciliation with the verifier's counts.** Everything matches. Medium is 288 open,
39 unresolved and 8 disputed. High is 55 open: 7 shipped, 10 other and 38 experimental,
so 17 are outside experimental. By package (all areas): `packages/node` 37/23/1,
`packages/scheduler` 7/0/5, `packages/shared` 1/0/0. The only movement since the
verifier counted is the two STEP 0 relabels: medium not_reproduced went from 606 to 604
and wont_fix from 746 to 748. Most package rows are in area `other` (examples/demo.py,
.gitignore, deploy/, pyproject.toml, .env.example), not in `src/`.

Gate: PASS 43 checks on 3aeaa14 (STEP 0). The final gate covers this commit.
Rechecks: `checked 2337 citations in 1855 closed model rows, and 566 strict fixes.jsonl rows from line 2659 (each at the commit that appended it, the latest of each of 499 ids also at the working tree): 0 external, 0 mismatch(es)`; `checked 536 closed tool rows: 0 mismatch(es)`.

Counts (pasted `remaining.py` output, after the last row of this round):

```
ledger: 6643 rows (ledger.jsonl)

severity state                  shipped        tests         docs experimental  agent-notes        other   total
----------------------------------------------------------------------------------------------------------------
high     open                         7            0            0           38            0           10      55
high     deferred                     0            0            0            0            0           10      10
high     fixed                       29           24           26            1            0            9      89
high     fixed-2026-09-21             0            0            0            0            0            1       1
high     not_reproduced              21            3            0            0            0            0      24
high     wont_fix                    21           79            4            8           33            1     146
medium   open                        35            0            0          167           29           57     288
medium   unresolved                   3            0            0            2           12           22      39
medium   disputed                     1            0            0            2            0            5       8
medium   deferred                     0            0            0            0            0            3       3
medium   fixed                      297          264          175           34            8            0     778
medium   not_reproduced             214          193           94           13           90            0     604
medium   wont_fix                   149          284           97           22          196            0     748
low      open                      1097          911          583          197          582          156    3526
low      disputed                    77           68           79            6           78            9     317
low      fixed                        3            3            1            0            0            0       7
----------------------------------------------------------------------------------------------------------------
all                                1954         1829         1059          490         1028          283    6643

open / unresolved / disputed under packages/:

package              severity area                open unresolved   disputed
----------------------------------------------------------------------------
packages/node        high     other                  8          0          0
packages/node        medium   shipped                2          1          1
packages/node        medium   other                 35         22          0
packages/node        low      shipped              325          0         20
packages/node        low      tests                278          0         19
packages/node        low      docs                  58          0          5
packages/node        low      other                 45          0          4
packages/scheduler   high     other                  1          0          0
packages/scheduler   medium   shipped                1          0          0
packages/scheduler   medium   other                  6          0          5
packages/scheduler   low      shipped              409          0         33
packages/scheduler   low      tests                367          0         30
packages/scheduler   low      docs                  39          0          0
packages/scheduler   low      other                 34          0          0
packages/shared      medium   other                  1          0          0
packages/shared      low      shipped               24          0          1
packages/shared      low      docs                   1          0          0
packages/shared      low      other                  3          0          0
packages/node        high     (all areas)            8          0          0
packages/node        medium   (all areas)           37         23          1
packages/node        low      (all areas)          706          0         48
packages/scheduler   high     (all areas)            1          0          0
packages/scheduler   medium   (all areas)            7          0          5
packages/scheduler   low      (all areas)          849          0         63
packages/shared      medium   (all areas)            1          0          0
packages/shared      low      (all areas)           28          0          1
```

Not done, in priority order. STEP 2 is untouched in the repo. 16 of the 17 HIGH rows
outside experimental are still open; the 17th, M-c6791e8e03, is skipped by instruction.
Findings from this round that are not yet acted on:
- sessionstart-context.py runs `git` from PATH with no timeout, finds its repo from the
  cwd (the Stop hook uses its own path), and prints "clean" when `git status` fails.
- require-proof-stop.py crashes on a bundle that is not a JSON object. It then blocks
  with a traceback summary, not a reason.
- block-protected-paths.py matches markers case-sensitively, and exempts
  `secrets/x.env.example`.
- examples/demo.py starts the node on 8000, the Scheduler's default port, so the
  Scheduler can answer the readiness check. It also waits for the Scheduler forever,
  prints "Heartbeats received" unconditionally, and posts to `/infer`, which is 410
  since D20.
- The experimental receivers read and unlink any shm name that arrives off the network.
- T-7620e0bb66 was already fixed under M-458001ad00 (22fbaeb) but is not labelled.
Drafts with tests for each are in /tmp/pi_r8 (not committed and not durable).
The 16 `.env.example` rows cannot be read under the rules.

## Round 2026-12-08 (PR #4 CI: Windows, macOS, compose; IPv4-only hosts)

PR #4's first CI run, at 178efb5, failed on all three Windows legs, all three macOS
legs and the compose job. The local gate also failed in a container with no IPv6.
Spec: specs/ci-green-on-every-platform.md. Decision: D23. One commit, 52f2925.

- **Real defects, fixed in code:**
  - `scripts/state_fingerprint.py` drops system git config, where Git for Windows
    sets `core.autocrlf=true`, so a CRLF checkout fingerprinted as dirty and the
    gate could never match its own tree. It now passes `core.autocrlf=true` on
    win32. On a git timeout it ran `os.killpg`, which Windows lacks; it now runs
    `taskkill.exe /F /T /PID` by absolute path.
  - `build_ledger._scan_root` used `os.path.commonpath`, so ids depended on the OS.
    Now `posixpath`.
  - `examples/demo.py` printed check marks that a cp1252 stdout cannot encode.
  - A node with no Zenoh endpoints opened its peer session on `tcp/[::]:0`, which
    fails on an IPv4-only host. It now listens on `tcp/0.0.0.0:0` when an IPv6
    socket cannot bind.
  - The compose job ran `scripts/mint_token.py` without `packages/scheduler`
    installed. Its install step installs shared + scheduler; verify.sh is still the
    only check list.
- **Tests that assumed a POSIX machine:** bash by resolved path (`tests/posix_shell.py`,
  ratchet in `tests/test_posix_shell.py`); stand-in HTTP servers skip
  `socket.getfqdn`, which took minutes on the macOS runners (reproduced on Linux
  with a `sitecustomize` that makes it sleep 30 s: red before, 33 passed after);
  fake git and fake nvidia-smi run on Windows; process checks use psutil. Four
  POSIX-only tests skip on Windows, each listed in D23.
- **Ledger:** T-b2ab1b36d9 (S607) and T-8d3492a01f (B607) are `not_reproduced`: no
  test spawns bare `bash` any more. Plus re-cites for lines this round moved.

Gate: PASS with 1 UNVERIFIED, 43 checks, on the full change set before commit
(the UNVERIFIED check is compile under python3.14, not installed here). The final
gate covers this commit. Windows and macOS are confirmed only by CI.
Rechecks after the last row: `checked 2327 citations in 1855 closed model rows, and 602
strict fixes.jsonl rows from line 2659 (each at the commit that appended it, the latest of
each of 521 ids also at the working tree): 0 external, 0 mismatch(es)`; `checked 536
closed tool rows: 0 mismatch(es)`.

Counts (pasted `remaining.py` output, after the last row of this round):

```
ledger: 6643 rows (ledger.jsonl)

severity state                  shipped        tests         docs experimental  agent-notes        other   total
----------------------------------------------------------------------------------------------------------------
high     open                         7            0            0           38            0           10      55
high     deferred                     0            0            0            0            0           10      10
high     fixed                       29           24           26            1            0            9      89
high     fixed-2026-09-21             0            0            0            0            0            1       1
high     not_reproduced              21            4            0            0            0            0      25
high     wont_fix                    21           78            4            8           33            1     145
medium   open                        35            0            0          167           29           57     288
medium   unresolved                   3            0            0            2           12           22      39
medium   disputed                     1            0            0            2            0            5       8
medium   deferred                     0            0            0            0            0            3       3
medium   fixed                      297          264          175           34            8            0     778
medium   not_reproduced             214          194           94           13           90            0     605
medium   wont_fix                   149          283           97           22          196            0     747
low      open                      1097          911          583          197          582          156    3526
low      disputed                    77           68           79            6           78            9     317
low      fixed                        3            3            1            0            0            0       7
----------------------------------------------------------------------------------------------------------------
all                                1954         1829         1059          490         1028          283    6643

open / unresolved / disputed under packages/:

package              severity area                open unresolved   disputed
----------------------------------------------------------------------------
packages/node        high     other                  8          0          0
packages/node        medium   shipped                2          1          1
packages/node        medium   other                 35         22          0
packages/node        low      shipped              325          0         20
packages/node        low      tests                278          0         19
packages/node        low      docs                  58          0          5
packages/node        low      other                 45          0          4
packages/scheduler   high     other                  1          0          0
packages/scheduler   medium   shipped                1          0          0
packages/scheduler   medium   other                  6          0          5
packages/scheduler   low      shipped              409          0         33
packages/scheduler   low      tests                367          0         30
packages/scheduler   low      docs                  39          0          0
packages/scheduler   low      other                 34          0          0
packages/shared      medium   other                  1          0          0
packages/shared      low      shipped               24          0          1
packages/shared      low      docs                   1          0          0
packages/shared      low      other                  3          0          0
packages/node        high     (all areas)            8          0          0
packages/node        medium   (all areas)           37         23          1
packages/node        low      (all areas)          706          0         48
packages/scheduler   high     (all areas)            1          0          0
packages/scheduler   medium   (all areas)            7          0          5
packages/scheduler   low      (all areas)          849          0         63
packages/shared      medium   (all areas)            1          0          0
packages/shared      low      (all areas)           28          0          1
```

Not done: everything listed as not done in the round above. Mode bits, `getuid`
ownership and `bootstrap.sh` remain unverified on Windows (D23).

**Second CI pass (e8f6ebb).** Compose, fresh clone, install.ps1, Ubuntu ×3 and macOS ×3
went green. Windows ×3 still failed on two things, both now fixed (D23 sections 6 and 7):
- mypy checks as win32 on Windows. The gate checked only `src` that way, so 12
  POSIX-only calls in tests failed only on CI. The gate now type-checks
  `packages/shared/src`, `tests/` and both package test suites as win32 too.
  `test_mypy_checks_every_test_suite.py` enforces it (seen red first).
- Windows environment names are case-insensitive, so the loopback test's two
  disagreeing NO_PROXY spellings collapsed into one. They are now set in bash.
  Mutation: dropping `no_proxy` from the gate fails it (3 failed).
Two rows re-cited for the moved verify.sh lines. Counts unchanged (`remaining.py`
output identical to the block above). Rechecks: `604 strict fixes.jsonl rows ... 0
external, 0 mismatch(es)`; `checked 536 closed tool rows: 0 mismatch(es)`.

**Independent verifier on 5127fcf..6242352: FAIL**, on two spec boxes. CI was green on
all 24 runs. Its own gate passed (47 checks, 1 UNVERIFIED: python3.14 compile). Both
findings were correct, and both are fixed:
- "No test spawns the bare name `bash`" was false. Two argv lists split across lines
  (`tests/test_installer_env_is_born_private.py`, `tests/test_launcher_reports_registration.py`)
  got past the line-at-a-time ratchet. Both skip on Windows, so CI never saw them. The
  ratchet now scans whole files. It was red on exactly those two, and is green after.
  T-b2ab1b36d9 and T-8d3492a01f had said "every such call". Their wording is corrected
  in new rows; the outcome is unchanged.
- D23's skip table missed a fifth Windows skip,
  `test_a_crlf_checkout_elsewhere_is_still_a_change`. It is a new test, the POSIX half
  of the line-ending rule. Now listed.
Counts unchanged (`remaining.py` identical). Rechecks: `606 strict fixes.jsonl rows ...
0 external, 0 mismatch(es)`; `checked 536 closed tool rows: 0 mismatch(es)`.

## Next: Phase 2 — fix

Work from `ledger.jsonl`, never from candidates. Suggested order:

1. `state: open`, `severity: high`, in shipped non-document files (not
   `experimental/`, not `.md`, not `.agents/`): 69 rows, code and tests together.
2. Open medium in shipped code (744).
3. `disputed` (424): two judges disagreed; a human or a repro decides.
4. `unresolved` (494): the judge could not decide from what it was shown; settle by
   running the code.
5. `experimental/` and docs/notes last; experimental is cut from v1 (CLAUDE.md).

Every model finding is `repro: static-only`: confirm it dynamically when fixing, and
a finding that does not reproduce is closed with that evidence, not silently.

## How phase 1 runs

The shell renders, dispatches and files. **No packet or reply passes through an
orchestrator's context** — at ~3k tokens a packet, 4,167 of them cannot. The
orchestrator starts a run and reads a count.

```bash
.remediation/scripts/phase1_run.sh          # dispatch every pending (unit, lens)
.venv/bin/python .remediation/scripts/phase1_ingest.py   # replies -> candidates.jsonl
```

`PI_AUDIT_PARALLEL` sets concurrency (default 4). Both steps are **restartable and
idempotent**: a dispatch with a reply on disk is never redone, and a reply whose lens
is no longer pending is never recorded twice. If a run stops early — a session limit
is the usual reason — just run it again; it costs only what is genuinely missing.

`runner.sh` is the **previous** design: one Opus agent per unit, driven by this file,
committing as it goes. It is superseded by the two commands above and should not be
used. It predates the 2026-09-05 redesign and still assumes A/B/C bundles.

## Standing facts (do not re-derive)

- Packets: `.remediation/packets/`, prefix + one lens block, concatenated by
  `dispatch.py`. Never hand-copy the prefix — a varying prefix costs every
  prompt-cache hit in the run.
- Readers never explore. `--allowed-tools ""`, one file, one lens, `--max-turns 1`.
- Readers run from a neutral temp directory, because `claude -p` inside the repo
  inherits `.claude/settings.json`, the hooks and `CLAUDE.md`, and answers with prose
  about a stale gate bundle instead of JSON.
- Phase 1 is **read-only** against the repo. The only writes are under
  `.remediation/`.
- `packages/website/**` is descoped by instruction and is not in `plan.json`.
- `ledger.jsonl` is regenerated from scratch by `build_ledger.py`. Never append to it
  directly; findings that no analyser produced go in `observed.jsonl`.
- Do not read `plan.json`, `ledger.jsonl`, `graph.json` or `inventory.jsonl` into
  context. The scripts read them for you.

## Still to do

1. **Adjudication has not started.** Candidates land in `candidates.jsonl`
   unadjudicated. Promote to `ledger.jsonl` in batches of 20, with Opus, feeding each
   candidate its claim, its snippet and ±10 lines — never a file, never the repo.
   Keep rejections with a one-line reason; they are calibration data.
2. **Clean-audit sampling.** Every 50 units, re-audit 3 units that came back clean.
   Two consecutive clean-audit failures means the net has a hole: stop and revise the
   lens examples.
3. **`escalated.jsonl` is a work queue**, not an archive. A malformed reply consumes
   its lens so the run cannot loop on it forever; re-dispatching those units is a
   deliberate later pass.
