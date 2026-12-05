# Merge notes: `dev/v1-completion` and `claude/autonomous-architecture-decision-sqtiuy`

Written on `dev/v1-completion` before the two branches merge. Merge base
`3cd117f`. "dev" is this branch; "audit" is
`claude/autonomous-architecture-decision-sqtiuy`.

## 1. `packages/shared/src/pi_shared/locality.py` (add/add conflict)

Both branches add the file. **Resolution: take dev's file.**

- `host_is_local`, `_LOCAL_NETWORKS` and `_NUMERIC_HOST` are identical on both
  branches. Checked by comparing their ASTs with docstrings stripped; only the
  prose differs.
- dev also has `url_is_local`, `trust_env_for` and `LocalDirectProxyHandler`
  (D21). audit has none of them.
- audit's only addition is `__all__ = ["host_is_local"]`. dev now declares
  `__all__` with every public name, `host_is_local` included, so dev's file is a
  superset and audit loses nothing. `tests/test_locality_exports.py` keeps
  `__all__` equal to the module's public names.

## 2. `packages/scheduler/src/scheduler/core/node_dispatch.py` (import conflict)

- dev imports `from pi_shared.locality import trust_env_for` (D21: the
  Scheduler-to-node client never goes through a proxy for a local node).
- audit imports `host_is_local` from the same module (around line 27). It also adds a
  locality gate at the top of `node_infer_url` (around line 95): a node address off the local
  network raises `NodeDispatchError(status=502)` instead of being dialled over
  plain HTTP (D19, audit finding M-f55f76a706). audit's typing tweaks in
  `_resolve_token`, `_use_mesh` and `infer_once` are separate hunks.

**Resolution: keep both.** Use one import line,
`from pi_shared.locality import host_is_local, trust_env_for`, keep audit's gate
in `node_infer_url` and its typing hunks, and keep dev's `trust_env_for` client
construction. The two do not overlap: audit decides *whether* to dial over HTTP,
and dev decides *how* the dial avoids a proxy. After resolving, run both test
suites, dev's `tests/test_loopback_never_proxied.py` and audit's D19 tests.

## 3. Decision numbers

| Number | Owner | Title |
|---|---|---|
| D15 | dev | A host reads its own contribution |
| D16 | dev | Unknown model is 404 |
| D17 | dev | The playground's credential |
| D18 | dev | The dashboard trusts its socket, not its headers |
| D19 | audit | No plaintext dial off the LAN (audit numbered it D15 until 2026-11-24) |
| D20 | audit | `/infer` needs a requester (410 Gone) |
| D21 | dev | Local traffic is never proxied |

`docs/decisions/README.md` conflicts in its table. **Resolution: keep every row
from both branches, sorted D15–D21.** audit also edits the D5 row text; keep
audit's wording. No number is used twice, so no file needs renumbering.

## 4. Dashboard edits on both branches

`packages/website/src/app/dashboard/page.tsx`:

- audit changes only the subtitle: it drops "verify AEAD encryption status".
- dev rewrites the same subtitle: "Monitor host hardware telemetry, start and
  stop the runtime, see what this machine contributed, and view Docker sandbox
  container logs." dev also moves telemetry parsing into
  `readTelemetry` (`src/lib/dashboard-effects.ts`).

**Resolution: take dev's subtitle.** It also drops the AEAD claim, which was the
point of audit's edit. Keep dev's `readTelemetry` change. audit also edits
`packages/scheduler/tests/test_dashboard_reads_need_operator.py`, which dev does
not touch, so it merges cleanly. dev's dashboard tests (`dashboard-page.test.tsx`
and others) then have to pass against the merged file.

## 5. The installer deadline in `scripts/verify.sh`

dev ported `VERIFY_INSTALL_DEADLINE` and `with_deadline` from audit
(M-262c7c1bf6). It should resolve to the same code. **Resolution: keep one copy.**
The function body and the variable line are byte-identical to audit's. dev's differences
are: the `# >>> installer deadline` markers, which `tests/test_gate_installer_fails_closed.py`
uses to cut the block out; the block sits before dev's `if`, not audit's `INSTALL_SKIP`
`if`; and dev's fail-closed `installer_step` calls `with_deadline` inside its `tee` pipeline
and prints a "timed out" diagnostic on 124. dev's `tests/test_gate_installer_deadline.py`
duplicates audit's two deadline tests in `tests/test_verify_gate_records_what_it_ran.py`.
After merging, keep audit's and drop dev's copies of those two tests. Keep dev's timeout-diagnostic
test and its dry-run case.

## After merging

Run `./scripts/verify.sh` on the merge commit. Neither branch's receipt covers the
merged tree.

## Merge resolution (2026-12-05, `merge/v1-audit-and-dev`)

`git merge --no-ff dev/v1-completion` (b93e563) onto audit 82ae882 conflicted in 20
files. Merge commit `423e033`; behaviour fixes in `fe71826`.

| File | Resolution |
|---|---|
| `packages/shared/src/pi_shared/locality.py` | dev (section 1) |
| `packages/scheduler/src/scheduler/core/node_dispatch.py` | one import `host_is_local, trust_env_for`; audit's D19 gate; dev's `max_tokens=` with audit's `dict[str, str]` annotation |
| `packages/scheduler/src/scheduler/main.py` | dev's `resolve_public_key(...)` for both keys plus audit's `api_docs=` |
| `packages/node/src/node/api/control.py` | both imports |
| `packages/node/src/node/core/configuration.py` | dev's comment (names D21) |
| `packages/node/tests/test_worktree_manager.py` | audit's (full uuid) |
| `packages/node/src/node/core/completion_cache.py` | `lookup` keys `(_tag(model), prompt, max_tokens)`, as `insert` already did; new test `test_lookup_and_insert_share_one_key_of_tag_prompt_and_cap`, seen failing with dev's lookup |
| `packages/scheduler/Dockerfile`, `docker-compose.test.yml` | `build_opener(ProxyHandler({})).open('http://localhost:8000/health/ready')` |
| `tests/test_compose_env_matches_settings.py` | asserts that whole string. Also `tests/test_loopback_bypasses_proxy.py` now requires `/health/ready`, and `tests/test_deploy_artifacts.py` requires `ProxyHandler({})` and no `urlopen(` |
| `packages/scheduler/README.md` | dev |
| `scripts/launch_host_node.sh` | audit's `have_curl`/`answered`/exit 3, dev's `--noproxy "*"`, and `report_registration` after the success line |
| `docs/decisions/README.md` | every row, D15 to D21 |
| `ROADMAP.md` | dev's v1-completion section; the status line keeps audit's "except 1.5" |
| `STATUS.md` | regenerated |
| `packages/website/src/app/api/status/route.ts` | GET is dev's. POST keeps dev's `refuseWithoutSocketProof` and probes `/v1/chat/completions` (D20). The credential is the caller's own Authorization header; failing that, `playgroundCredential(request)` (D17: the operator's JWT, or one minted with the operator token, both read only through `credentials.server.ts`); failing that, 401. It is never the fleet token. The probe is capped at `PLAYGROUND_MAX_TOKENS` under the server identity, and a 401 drops the cached token. Tests use `provedRequest` and add the mint path and an unproved caller (403) |
| `packages/website/src/app/dashboard/page.tsx` | dev's subtitle |
| `packages/website/src/components/telemetry-gauge.tsx` | dev's rows minus the `AES-256-GCM` badge and the "Eviction Threshold / 15.0s Max Idle" row; card title "Local Telemetry Feed", "Last Poll:", "Marked Stale After", and `Zenoh` only when `wan_connected` (audit). Keeps dev's "Checked by this page: no", `frameCount` and the "not reported here" rows |
| `packages/website/src/components/sandbox-log-viewer.tsx` | dev's footer, which states the design and not a live status |
| `scripts/verify.sh` | audit's `read_receipt` (before and after) plus dev's summary helpers; audit's `INSTALL_SKIP` plus dev's deadline markers and fail-closed `installer_step`. One `with_deadline`. 38 `run_step` sites, a superset of both parents' step names |

Package docs (eight files) merged cleanly: each has audit's historical header and dev's corrections.

**Fixed after the merge (`fe71826`).** Each problem came from the two sides meeting:

- `GATE_CLEARS` also clears `JWT_PUBLIC_KEY_PATH{,_SECONDARY}`. Dev added those settings, and audit's every-setting test caught them.
- Audit's strict mypy steps now cover dev's code, which dev's gate had never held to the package configs. The fixes are type fixes, plus one narrow `attr-defined` ignore for FastAPI's unlisted `StarletteHTTPException` re-export.
- The node auth positive control (audit) lists the contribution route (dev), using a stub Scheduler client.
- The Scheduler client test asserts both `timeout=5.0` (audit) and `trust_env=False` (D21).
- Dev's two `/infer` cases in `test_node_text_is_not_relayed.py` now assert 410, no node text, and nothing dispatched, because D20 removed the route.
- Dev's installer-deadline harness gained the compat-venv stubs. Its duplicates of audit's two deadline tests were dropped (section 5). The dry-run case and the timeout diagnostic stay.

`--quick` was checked on the fake gate tree. It prints `PASS with 6 UNVERIFIED` and lists the root e2e runs, the website and both installer steps.
