# D27 — Does install.ps1 wait for registration, or fail when it does not happen?

*2026-12-09. ROADMAP N4.*

## Question

N4 asks `install.ps1` to say whether the node registered, "as `install.sh` does".
The request that started it also asked for a failure exit when the node does not
register within a bounded timeout. What `install.sh` actually does is narrower:
`install.sh --start` ends with `scripts/launch_host_node.sh start`, whose
`report_registration` reads the node's `/health/ready` **once**, prints one
`Registration:` line, and **never changes the exit status**. Which should the
Windows installer match?

## Decision

1. **Match install.sh: report, do not gate.** `Write-Registration` in `install.ps1`
   prints the same four lines (registered / NOT registered (kind) + hint / not
   registered yet / unknown) and returns. `install.ps1`'s exit code is what it was
   before in every case.
2. **The node's own `/health/ready`, not the Scheduler.** The installer holds no
   credential the Scheduler would answer, and the node is the one that registers.
   `scheduler_registered: true` is the node reporting that the Scheduler accepted
   it; only a JSON boolean `true` is believed.
3. **One read, a 3-second request timeout, no proxy**, as `curl --noproxy "*" -m 3`.
   The body of a 503 is read, not discarded (the bug the launcher had until
   2026-11-16).
4. **"Check again" names `curl.exe -s http://127.0.0.1:8080/health/ready`**, which
   ships with Windows 10+ and is what docs/QUICKSTART.md already tells a host. There
   is no Windows `status` command to name.

## Why

- **Two installers that disagree is the defect class `tests/test_installer_parity.py`
  exists for.** A Windows install that fails where a POSIX one passes, on the same
  Scheduler, is a new parity gap, not a fix.
- **A refused node is still a running node.** It keeps retrying, and the fix
  (a token in `.env`, an invite) does not need a reinstall. The POSIX spec already
  made this call: whether that is a failed install is the operator's.
- **CI's `install-windows` job has no Scheduler and requires exit 0.** A gating
  installer would fail that job on every run, or force the job to fake a Scheduler,
  which would be a workflow change; checks go through `scripts/verify.sh`.
- **Waiting would change install.sh's behaviour too, or diverge from it.** The node
  registers in the background after start; a first install commonly says "not
  registered yet". If that is wrong, it is wrong for both installers and should be
  changed in both, in its own item.

## Not decided

- Whether either installer should wait (bounded) for registration before reporting.
- Windows PowerShell 5.1 is not run anywhere. `HttpClient` was chosen because it
  exists there and `-SkipHttpErrorCheck` does not; that it works on 5.1 is UNVERIFIED.
