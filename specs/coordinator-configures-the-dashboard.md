# Spec: coordinator setup configures the operator's dashboard

## What this does

After `scripts/setup_coordinator.py`, the operator's website pages that read the
Scheduler (`/status`, the model list, the fleet figures) work without anyone
copying tokens by hand. The script already generates the fleet token and the
operator token; it now also puts them, and the Scheduler's address, in
`packages/website/.env.local`, which is where the website reads them from.

## Done looks like

- [ ] A run with no `packages/website/.env.local` creates it, mode 0600, holding
      `SCHEDULER_URL`, `SCHEDULER_NETWORK_AUTH_TOKEN` and
      `SCHEDULER_OPERATOR_TOKEN`, the two tokens equal to the ones in the
      Scheduler's `.env`.
- [ ] A run where that file already exists (written by `install.sh` for a host on
      the same machine) changes no line already in it and appends only the keys
      it lacks. `NODE_URL` and `NODE_AUTH_TOKEN` survive byte for byte.
- [ ] A key already present with a different value is left alone and the script
      says so by name, without printing either value.
- [ ] The script still prints no secret, and a second run still changes nothing
      (the Scheduler `.env` exists, so it stops before touching the website).
- [ ] `--no-website` skips it; a missing website directory skips it with a note.
- [ ] With `--dir` given and no `--website-dir`, the website is not touched and the
      output says how to ask for it: a custom Scheduler directory is a custom
      layout, and this checkout's website is not assumed to belong to it.
- [ ] Every name it writes is one the website reads (`process.env.<NAME>` in
      `packages/website/src`).
- [ ] `install.sh`, run afterwards on the same machine, leaves the file's
      Scheduler lines alone (it already leaves an existing file alone unless
      `--force`). Recorded in `docs/QUICKSTART.md`; not changed here. This box had
      no test until 2026-11-16 (independent verifier, 92302ee). Now
      `test_install_sh_run_afterwards_keeps_the_scheduler_settings` runs the real
      setup and then the real `install.sh` twice in a copy of the tree. It fails
      when `install.sh` is made to rewrite an existing file.

All in `tests/test_setup_coordinator_configures_dashboard.py`.

## Out of scope

- `SCHEDULER_PLAYGROUND_JWT`. Setup still does not write one. Since D17 the
  dashboard obtains a one-hour playground credential itself with the operator
  token this writes; see `specs/playground-credential.md`.
- `NODE_AUTH_TOKEN` for a host installed *after* setup on the same machine.
  `install.sh` adds it to an existing `.env.local` only when the node's `.env`
  gained a credential on that run; a first install onto an existing `.env.local`
  does not. `install.sh` is being edited on the audit branch, so that is left for
  after the merge and written down in the plan.
- `install.sh --force`, which rewrites `.env.local` from scratch and drops the
  Scheduler lines. Documented, not changed, for the same reason.
- A browser. Whether `/status` renders is UNVERIFIED; the proxy routes that read
  these variables have their own tests.

## Verification

```
.venv/bin/python -m pytest tests/test_setup_coordinator.py tests/test_setup_coordinator_configures_dashboard.py -q
./scripts/verify.sh
```

## Notes / open questions

- D10 keeps the operator token off every *host*. The coordinator's own machine is
  where the operator is, and D11 already has the website read
  `SCHEDULER_OPERATOR_TOKEN` server-side. The file is 0600 and the dashboard
  refuses non-local callers. (Since D18: the dashboard binds 127.0.0.1, and
  `DASHBOARD_ALLOW_REMOTE` disables the credentialed routes rather than opening them.)
