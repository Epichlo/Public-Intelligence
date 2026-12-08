# Spec: CI green on every platform (PR #4)

## What this does

PR #4's first CI run, at `178efb5`, failed on all three Windows legs, all three
macOS legs and the compose job. Ubuntu passed. The local gate also failed in this
container, which has no IPv6. This change fixes each failure at its real cause.
It fixes code where the code was wrong. It fixes tests where a test assumed a
POSIX machine, a quick reverse-DNS lookup or IPv6. And where a test cannot apply
on a platform, it skips the test there and says why. Decision record:
[D23](../docs/decisions/D23-what-a-test-may-assume-about-its-platform.md).

## Done looks like

- [ ] **Compose job.** The `compose-e2e` job installs `packages/shared` and
      `packages/scheduler` before running `scripts/mint_token.py`, which imports
      `scheduler.api.ingress`. Seen as the job going green on CI.
- [ ] **Fingerprint on Windows.** On `win32`, `scripts/state_fingerprint.py`
      compares with `core.autocrlf=true`. A CRLF working tree committed under
      autocrlf counts as clean. A test reproduces this on Linux by patching
      `sys.platform`, and was seen red first.
- [ ] **Ledger on Windows.** `build_ledger._scan_root` uses `posixpath.commonpath`.
      A test calls it with `os.path` swapped for `ntpath`, and was seen red first.
- [ ] **`demo.py` on a cp1252 stdout.** `tests/test_examples_work.py` runs it with
      `PYTHONIOENCODING=cp1252`, and that test was seen red first.
- [ ] **Bare `bash`.** No test spawns the bare name `bash`. They use
      `tests/posix_shell.bash()`, which is `shutil.which`. A ratchet in
      `tests/test_posix_shell.py` fails on a new `["bash"` in `tests/`.
- [ ] **Reverse DNS.** The stand-in HTTP servers in the launcher and verify_install
      tests do not call `socket.getfqdn`. Those tests pass on Linux with a
      `sitecustomize` that makes `getfqdn` sleep 30 s, and they failed that way
      before the change.
- [ ] **IPv4-only hosts.** A node with no Zenoh endpoints opens its peer session
      on an IPv4-only host. It listens on `tcp/0.0.0.0:0` when the host cannot
      open an IPv6 socket. Seen green in this container, where it was red.
      Experimental Zenoh tests name `tcp/127.0.0.1:0`.
- [ ] **Portable fakes.** The fake git (`tests/fake_exe.py`) and the fake
      nvidia-smi (node `conftest.py`) run on Windows. Process checks use psutil,
      not `pgrep` or `os.kill(pid, 0)`. The children-kill and cancelled-probe
      tests were mutation-checked: each fails when the kill it guards is removed.
- [ ] **Windows tree kill.** On `win32`, a git timeout runs
      `C:\Windows\System32\taskkill.exe /F /T /PID`. A unit test pins this, and
      was seen red first.
- [ ] **Windows skips.** Only the four in D23's table, each naming its reason.
- [ ] **Tests type-check as Windows.** The gate runs mypy with `--platform win32`
      on every tree it checks natively, which is enforced by
      `tests/test_mypy_checks_every_test_suite.py` (seen red first). The 12
      errors Windows CI found reproduce locally and are fixed.
- [ ] **One NO_PROXY on Windows.** The loopback test sets both spellings in bash,
      not in the process environment. Mutation: dropping `no_proxy` from the
      gate fails it.
- [ ] `./scripts/verify.sh` passes locally.
- [ ] CI is green on all 9 matrix legs, the fresh-clone job, the `install.ps1` job
      and the compose job.

## Out of scope

- File mode bits, `getuid` ownership and `bootstrap.sh` on Windows. D23 lists
  them as unverified there.
- The ROADMAP 1.5 real-NAT test.
- Anything in `../website-PublicIntelligence`.

## Verification

```
./scripts/verify.sh
gh api repos/Epichlo/Public-Intelligence/commits/<sha>/check-runs
```

## Notes / open questions

- The macOS diagnosis comes from CI logs. No Mac was available. CI is the
  confirmation.
