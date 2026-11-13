# Spec: the host is told whether its node registered, and why not

## What this does

A host whose node is running but was refused by the Scheduler can find out why
without reading a log. `GET /health/ready` on the node now reports the kind of
registration failure and one sentence on what to change. Today it says
`scheduler_registered: false` and nothing else, and the log calls a wrong fleet
token "Scheduler unreachable".

## Done looks like

- [x] `Runtime.last_registration_error` holds the last failure and is cleared when
      registration succeeds. `packages/node/tests/test_registration_failure_is_explained.py`.
- [x] `/health/ready` carries `registration_error` (`Scheduler HTTP 401`,
      `Scheduler unreachable`, ...) and `registration_hint`; both are null once
      registered. Same file.
- [x] Neither field contains the Scheduler's reply text or its address: the route is
      unauthenticated. Same file.
- [x] The startup log line says "refused" with the status when the Scheduler
      answered, and "unreachable" only when it did not.
- [x] `docs/QUICKSTART.md` tells the host to read these fields.

## Out of scope

- Changing `scripts/launch_host_node.sh status` or the installers to print this.
  The audit branch is editing those files; a follow-up after the merge.
- Showing it on the dashboard page.

## Verification

```
.venv/bin/python -m pytest packages/node/tests -q
```

## Notes / open questions

- Checked by hand as well: a node started with a wrong fleet token against a real
  Scheduler process. The result is recorded in the commit message.
