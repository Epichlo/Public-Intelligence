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
