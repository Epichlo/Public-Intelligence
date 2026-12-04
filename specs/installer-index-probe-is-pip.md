# Spec: the installer's index probe is pip itself

## What this does

The gate runs `install.sh` for real only when a package index is reachable; offline
the step is UNVERIFIED. The reachability probe was urllib code that differed from pip
(pip.conf sections, credentialed URLs, CA store), so a broken install could be
reported as UNVERIFIED. Now the probe runs `pip install --dry-run` with the same
interpreter (`python3`) and environment the installer uses, and only a connection
failure is UNVERIFIED. Everything else is FAIL.

## Done looks like

- [ ] `scripts/pip_index_reachable.py` exits 0 (reachable), 1 (every index fetch was a
      connection/proxy-connection error), 2 (anything else: TLS, 4xx/5xx, no index,
      no pip, unrecognised output).
- [ ] `verify.sh`: probe 0 runs the step; 1 records UNVERIFIED; any other exit is FAIL.
- [ ] The FAIL summary lists UNVERIFIED steps, as the PASS summary does.
- [ ] Tests against a real loopback index for: an index set in pip.conf (`[global]`
      and `[install]`), a credentialed `PIP_INDEX_URL` (good and bad credentials), a
      custom CA (with and without `PIP_CERT`), an unreachable index, an unreachable
      proxy, 403/404/500 answers, `PIP_NO_INDEX`, and a missing interpreter; plus the
      gate block with a reachable index and a failing install.

## Out of scope

- Whether the installer itself works; `scripts/verify_install.sh` decides that.
- An install that would succeed from pip's cache offline is reported UNVERIFIED (the
  probe uses `--no-cache-dir`). Weaker than possible, never dishonest.

## Verification

```
.venv/bin/python -m pytest tests/test_gate_installer_needs_an_index.py tests/test_gate_reports_vitest_skips.py -q
./scripts/verify.sh
```

## Notes / open questions

- The classifier reads pip's `-vv` line `Could not fetch URL <url>: <reason> - skipping`.
  If a future pip rewords it, the probe stops matching and answers 2 (FAIL): the
  failure mode is loud, not masking.
