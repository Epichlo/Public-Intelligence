# Spec: install.ps1 says whether the node registered

ROADMAP N4 (and the Windows half of F5).

## What this does

`install.sh --start` ends with `scripts/launch_host_node.sh start`, whose
`report_registration` reads the node's own `/health/ready` once and prints one
`Registration:` line: registered, refused (with the node's reason and next step),
not registered yet, or unknown. `install.ps1` launches the node too and then said
only that the daemon answered `/health`, so a Windows host with a wrong fleet token
saw "launched successfully" over a 401 loop. After this, `install.ps1` prints the
same `Registration:` line, from the same endpoint, with the same wording.

## The mechanism being mirrored (read from the code, not assumed)

`scripts/launch_host_node.sh::report_registration`:

- One `GET http://127.0.0.1:<port>/health/ready`, `curl --noproxy "*" -sS -m 3`,
  **without** `-f`, because a node that has not registered answers **503** and that
  body is the one that says why. No poll: the node registers in the background.
- Body lacks `"scheduler_registered"` (or nothing answered) →
  `Registration: unknown (could not read <url>).`
- `scheduler_registered` is `true` → `Registration: registered with the Scheduler.`
- `registration_error` present → `Registration: NOT registered with the Scheduler (<kind>).`
  and the hint on the next line, indented two spaces.
- Otherwise → `Registration: not registered yet. The node registers in the background;`
  and a line naming the command to check again.
- **It reports and never changes an exit status.**

The node is the one that talks to the Scheduler; the installer never does. "The
Scheduler confirms the node" means the node's registration call succeeded, which is
what `scheduler_registered: true` on `/health/ready` reports.

## Done looks like

- [ ] `install.ps1` defines `Write-Registration` and calls it once, after the
      `[OK] Host Node daemon launched successfully` line, with
      `http://127.0.0.1:$NodePort/health/ready`.
- [ ] Against a node whose `/health/ready` says registered (200), it prints exactly
      `Registration: registered with the Scheduler.` and nothing else starting
      `Registration:`.
- [ ] Against the body and status (503) a **real** node answers after its real
      Scheduler client was refused (401, 403, 422, 500) or found nothing listening
      (`Scheduler unreachable`), it prints
      `Registration: NOT registered with the Scheduler (<kind>).` and the node's
      whole hint, and never the Scheduler's reply text. An unreachable Scheduler is
      never reported as registered.
- [ ] Not registered, no error yet → a line starting `Registration: not registered yet`
      and a command to check again.
- [ ] Nothing listening, a non-JSON body, a body without `scheduler_registered`, or
      a node that accepts and never answers → `Registration: unknown`, never
      "registered", and the call returns within a bounded time (3 s request
      timeout, as `curl -m 3`; the test allows 15 s).
- [ ] `scheduler_registered` is believed only when it is a JSON boolean `true`
      (a string `"true"` is not registered).
- [ ] No token appears in the output: a body carrying an extra token-shaped field
      does not have it echoed; the function reads nothing but the URL it is given.
- [ ] The request does not go through a proxy (`UseProxy = $false`, as
      `--noproxy "*"`; D21).
- [ ] Exit status unchanged: the function never calls `exit`/`throw` and swallows
      its own errors, so `install.ps1`'s exit code is what it was before in every
      case (the line reports, it does not gate).

Behaviour tests: `tests/test_install_ps1_reports_registration.py`. They extract
`Write-Registration` from `install.ps1` with PowerShell's own parser and run it
under `pwsh` against a small HTTP server standing in for the node. Running the whole
installer on Linux is not possible (`Get-NetTCPConnection`, `python.exe` paths,
pip), so the function is tested in isolation and a static test holds the call site.

## Out of scope

- **Gating the install on registration** (non-zero exit when not registered). The
  POSIX path does not do it (`specs/launcher-says-whether-the-node-registered.md`,
  "Failing `start` when registration is refused ... is the operator's call"), and
  the CI `install-windows` job runs the installer with no Scheduler and requires
  exit 0. See D27.
- **Waiting for registration.** Neither installer polls; a first install commonly
  reports "not registered yet". See D27.
- A Windows `status` command. There is no Windows launcher; the "check again" line
  names `curl.exe -s http://127.0.0.1:<port>/health/ready`, as docs/QUICKSTART.md does.

## Verification

```
PATH=<dir with pwsh>:$PATH .venv/bin/python -m pytest tests/test_install_ps1_reports_registration.py tests/test_launcher_reports_registration.py tests/test_installer_parity.py -q
./scripts/verify.sh
```

Without `pwsh` on PATH the behaviour tests **skip** (a skip is not a pass); only
the static call-site test runs. GitHub's ubuntu, macOS and Windows runner images
ship PowerShell 7, so the `verify` matrix in `.github/workflows/ci.yml` runs them
through `scripts/verify.sh` (root `tests/`) with no workflow change.

The `install-windows` CI job runs the real `install.ps1` on Windows with no
Scheduler. It exercises the call site under Windows PowerShell semantics: the line
must print without throwing, and the job's existing exit-code check fails the job if
it breaks the installer. It does not assert the line's wording; the job was not
edited (checks go through `scripts/verify.sh`). The call site on real Windows is
UNVERIFIED until that job runs on this commit.

## Notes / open questions

- `install.ps1` must also run under Windows PowerShell 5.1, which is not tested
  anywhere (CI uses `pwsh`). The function uses `System.Net.Http.HttpClient` (loaded
  with `Add-Type -AssemblyName System.Net.Http`), which exists on 5.1, rather than
  `-SkipHttpErrorCheck`, which does not. UNVERIFIED on 5.1.
