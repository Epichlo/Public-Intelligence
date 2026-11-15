# Spec: the launcher says whether the node registered, and why not

## What this does

After `scripts/launch_host_node.sh start` (which is what `install.sh --start`
ends with) and on `status`, the host is told whether the node is registered with
the Scheduler, and if it was refused, the reason and what to change. Before this
the launcher said only that the daemon was running; a wrong fleet token was a 401
loop visible in the log. The node already reports the reason on `/health/ready`
(specs/host-is-told-whether-it-registered.md); this prints it.

## Done looks like

- [ ] `start` and `status`, against a node whose `/health/ready` says it is
      registered, print `Registration: registered with the Scheduler.`
- [ ] Against one that reports `registration_error` and `registration_hint`, they
      print both, in a line starting `Registration: NOT registered`.
- [ ] Against one that is not registered and reports no error yet, they say so
      and name the command to check again.
- [ ] When `/health/ready` cannot be read, they say the state is unknown. The
      exit status of `start` and `status` is what it was before in every case:
      this reports, it does not gate.
- [ ] `install.sh` is not edited; it gets the line through the launcher.

All in `tests/test_launcher_reports_registration.py`, run against a copy of the
launcher and a small HTTP server standing in for the node.

## Out of scope

- `install.ps1` and `scripts/launch_host_node.ps1` if any. No PowerShell here, so
  a change could not be run. A Windows host reads `/health/ready` by hand, as the
  quickstart says. UNVERIFIED and not built.
- Waiting for registration. The node registers in the background after start; a
  first `start` usually reports "not registered yet".
- Failing `start` when registration is refused. The daemon is up and retrying;
  whether that is a failed start is the operator's call.

## Verification

```
.venv/bin/python -m pytest tests/test_launcher_reports_registration.py tests/test_launcher_start_is_watched.py -q
./scripts/verify.sh
```

## Notes / open questions

- The audit branch edits this launcher. The change is one new function and two
  calls to it, so it should merge by hand without trouble.
- Needs `curl`, as the launcher's existing `/health` wait does. Without it the
  line says the state is unknown.
