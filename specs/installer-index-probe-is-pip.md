# Spec: the installer step fails closed

(File name kept from the design it replaces, so links to it still resolve.)

## What this does

The gate's real-installer step (`scripts/verify_install.sh`, which runs `install.sh`
for real) is PASS or FAIL. There is no UNVERIFIED outcome for it, and no probe in
front of it. If the step fails for any reason, no network included, the gate is FAIL.

On failure the gate prints a diagnostic: whether pip appeared unable to reach a
package index (with the matching lines), the last 20 lines of the installer's output,
and the fact that this step needs index access. The diagnostic is information only;
it never changes the verdict.

## Decision, and why (2026-12-05)

The previous design ran a probe first and recorded the step UNVERIFIED when the probe
decided no index was reachable. Three rounds of that design each masked a real
install failure as UNVERIFIED:

1. A urllib probe that read config, credentials and CAs differently from pip.
2. A `pip install --dry-run` probe whose classifier (`classify()`) returned
   UNVERIFIED when any index fetch had a connection error and none had another kind.
   The independent verifier found it on 664f47d: a reachable index answering 200
   without the package beside a dead `PIP_EXTRA_INDEX_URL` (the gate said UNVERIFIED,
   `verify_install.sh` exited 1); a server that accepts TCP then closes, or answers
   non-HTTP bytes; a 302 to a dead port.

Telling "offline" from "broken" from the outside is the defect, not any one
classifier. A gate that can call a broken install "not checked" will, eventually,
on a machine that matters. So the step fails closed, and the cost lands where it
belongs: the full gate needs package-index access, and running it offline makes
that one step FAIL. The honest fix is to run online, or with `PIP_INDEX_URL` set to
a reachable mirror. `--quick` still skips the installer, and says so.

`scripts/pip_index_reachable.py` is deleted rather than kept as information: the
diagnostic reads the installer's own output, which is the thing that failed.

## Done looks like

- [ ] `scripts/pip_index_reachable.py` is gone, and `verify.sh` does not mention it.
- [ ] The gate's installer block (`# >>> installer step`) records only PASS or FAIL;
      it never adds to `SKIPPED` or writes UNVERIFIED.
- [ ] On failure it prints the diagnostic described above.
- [ ] `tests/test_gate_installer_fails_closed.py` runs the real block, with real pip
      against loopback servers, and asserts the step outcome, the receipt entry and
      the diagnostic for: a reachable index without the package beside a dead extra
      index, the same without the extra index, a TCP-close server, a non-HTTP server,
      a redirect to a dead port, an unreachable index and a dead proxy (all FAIL), and
      a working install (PASS). Each FAIL case is red against 664f47d's block because
      that block records UNVERIFIED, not because of a harness error.
- [ ] `VERIFY.md` and `docs/OPERATING.md` say the full gate needs index access.

## Out of scope

- Whether the installer itself works; `scripts/verify_install.sh` decides that.
- An install that succeeds offline from pip's cache is a PASS: it really installed.
  Checked: with a dead proxy and a warm cache the step passed; with
  `PIP_NO_CACHE_DIR=1` added it FAILED, and the diagnostic named the refused
  connection.

## Verification

```
.venv/bin/python -m pytest tests/test_gate_installer_fails_closed.py -q
./scripts/verify.sh
```
