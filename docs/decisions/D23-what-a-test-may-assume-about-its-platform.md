# D23 — What may a test assume about the platform it runs on?

*2026-12-08. Found when PR #4's first CI run failed on every Windows and macOS leg
and on the compose job, while all three Ubuntu legs passed.*

## Question

The gate passed locally on Linux, but CI failed on 6 of 9 matrix legs and on
the compose job. About 60 tests failed. Most of them did not catch a defect.
They assumed a POSIX machine, a quick reverse-DNS lookup, or a package the job
had not installed. Two of the failures were real Windows bugs. The question is
which kind each failure is, and what a test may assume from now on.

## Decision

**1. Real defects get fixed in the code, not in the test.**

- **The tree fingerprint reads line endings the way Git for Windows does.**
  `scripts/state_fingerprint.py` drops system and global git config on purpose,
  so the caller cannot choose what counts as dirty. But Git for Windows sets
  `core.autocrlf=true` in exactly that system config. Without it, a CRLF
  checkout looks modified in every text file that git rehashes. The Stop hook
  then blocked a session that had changed nothing. On `win32` the fingerprint
  now passes `-c core.autocrlf=true` itself. That is Git for Windows' default,
  it only normalises CRLF to LF when comparing, and a blob stored with CRLF is
  left alone. Repository `.gitattributes` still applies, so `*.sh eol=lf`
  stays enforced. Linux and macOS are unchanged.
- **The audit ledger builds the same ledger from a checkout on Windows.**
  `.remediation/scripts/build_ledger.py` took the common prefix of the POSIX
  paths that ruff had recorded using `os.path.commonpath`. On Windows that
  returns a backslash path, so no path matched and every tool-row ID changed.
  It now uses `posixpath`, because the recorded paths are POSIX whatever
  machine reads them.
- **`packages/scheduler/examples/demo.py` runs on a cp1252 console.** It
  printed `✓`, which a Windows console cannot encode, and crashed on its first
  line of output.
- **A node opens its mesh session on an IPv4-only host.** With no router or
  peer configured, which is the D6 LAN default, the heartbeat client opens a
  Zenoh session in peer mode. Zenoh's default listener there is `tcp/[::]:0`.
  On a host where IPv6 is disabled (an IPv6-less container, some VPSes), that
  bind fails, and the node never joins the mesh. It only logs "deferred".
  The client now listens on `tcp/0.0.0.0:0` when the host cannot open an IPv6
  socket, and keeps Zenoh's default otherwise. This was found because the
  container that ran the gate has no IPv6. The experimental Zenoh tests had
  the same assumption, and now name `tcp/127.0.0.1:0` as their listener.
  ROADMAP already records that fix for the earlier tests.
- **The compose job installs what `scripts/mint_token.py` imports.**
  `mint_token.py` imports the JWT issuer and audience from `scheduler` (audit
  finding M-508fa74716), but the job only installed `pyjwt`. It now installs
  `packages/shared` and `packages/scheduler` the way the matrix job does. This
  changes which packages the job installs, not which checks it runs.
  `scripts/verify.sh` is still the only list of checks.

**2. A test calls `bash` by its resolved path, never by the bare name.**
On Windows, `subprocess` asks `CreateProcess` to find `bash`, and
`CreateProcess` searches `System32` before `PATH`. It finds the WSL launcher,
which fails on a runner with no Linux distribution installed. `shutil.which`
searches `PATH` and finds Git Bash, which is what `scripts/verify.sh` itself
runs under on Windows CI. `tests/posix_shell.py` holds the one helper.
`tests/test_installer_node_id.py` already did this and was green on Windows.
`tests/test_posix_shell.py` fails on a bare `"bash"` argv. It scans whole
files, not single lines: the first version scanned line by line, and two argv
lists with `"bash",` on the line after `[` got past it. Both tests were
skipped on Windows, so CI stayed green. The independent verifier found them.

**3. A test's stand-in HTTP server never does a reverse-DNS lookup.**
`http.server.HTTPServer.server_bind` calls `socket.getfqdn` before the server
listens. On macOS runners that call took longer than the 4 to 8 second windows
the launcher tests allow. So a stand-in "node" was not listening yet, and the
launcher correctly reported it as not ready. The stand-ins now use a server
that skips the lookup. No timeout was raised.

**4. A fake program is portable, so the check runs on Windows too.** The fake
git (in the Stop-hook and fingerprint tests) and the fake nvidia-smi were
`#!/bin/sh` scripts. Windows cannot run those, and its `which` only finds names
with a `PATHEXT` extension. So on Windows a test that asserted a git error's text
failed, and a test that asserted "this blocks" passed vacuously, because no git
was found at all. The fakes are now written so they run on Windows:

- **Fake git** (`tests/fake_exe.py`): the fake is Python, run by this
  interpreter. On POSIX it is a shebang script. On Windows it is `NAME.py`
  behind `NAME.cmd`.
- **Fake nvidia-smi** (`packages/node/tests/conftest.py`): on POSIX it is a
  `#!/bin/sh` script. On Windows it is a `.cmd` that uses only cmd built-ins, so
  it stays one process, as the real nvidia-smi is.
- **Process checks**: the leftover-process and dead-child checks use `psutil`.
  `pgrep` does not exist on Windows. And on Windows, `os.kill(pid, 0)`
  *terminates* the process, which would have made a "the child is dead" check
  pass by doing the killing itself.

This exposed a real defect, which is now fixed: **on Windows, a git timeout
left git's children running.** `_kill_tree` used `os.killpg` and fell back to
`Popen.kill`. Windows has no `killpg`, and `Popen.kill` ends only the direct
child. On `win32` it now runs `taskkill /F /T` from its fixed System32 path. It
does not look taskkill up on `PATH`, for the same reason as `TRUSTED_GIT_DIRS`:
`PATH` is the caller's.

**5. Where Windows does not have the thing being tested, the test is skipped
there, says why, and is listed here.** "Never weaken a check" means a check may
not be changed until it passes. It does not mean a check must run where the
thing it checks does not exist. These are the only Windows skips this decision
adds:

| Test | Why it cannot run on Windows |
|---|---|
| `test_sqlite_file_mode.py` (both) | POSIX permission bits. On Windows, `chmod(0o600)` only toggles the read-only flag, and the database is protected by the ACL of the profile directory it lives in. |
| `test_sandbox_hardening.py::test_a_directory_owned_by_someone_else_is_refused` | `os.getuid` does not exist on Windows. The production check is already guarded with `sys.platform != "win32"`. |
| `test_state_fingerprint_sees_every_change.py`, the quoted-name cases `"`, `\`, tab | Windows forbids those characters in file names. The `é.txt` case still runs. |
| `test_bootstrap_behaviour.py` | `bootstrap.sh` is the POSIX on-ramp. Windows hosts use `install.ps1`, which CI's `install.ps1` job runs for real. This is the same stance `test_installer_defaults.py` already takes. |
| `test_state_fingerprint_sees_every_change.py::test_a_crlf_checkout_elsewhere_is_still_a_change` | A new test, and the non-Windows half of section 1's line-ending rule: off Windows, CRLF over LF blobs is an edit. The Windows half, `test_a_crlf_checkout_on_windows_fingerprints_as_clean`, runs everywhere by patching `IS_WINDOWS`. This row was missing until the independent verifier found it. |

**6. The gate type-checks every tree as Windows too.** It checked `src` as
`win32` but not the test suites, and Windows CI runs mypy as `win32` by default.
So 12 POSIX-only calls in tests (`signal.SIGKILL`, `os.killpg`, `os.getuid`)
passed every local gate and failed only on the Windows legs. `verify.sh` now has
win32 steps for `packages/shared/src`, `tests/` and both package test suites.
`tests/test_mypy_checks_every_test_suite.py` fails if a tree checked natively is
not also checked as win32. The fixes:

- A cleanup that only kills a pid uses `tests/process_kill.kill_hard`, which is
  psutil's `kill()`: SIGKILL on POSIX, TerminateProcess on Windows.
- The two tests that need a POSIX feature, process groups and `getuid`, open with
  `if sys.platform == "win32": pytest.skip(...)`. They were already skipped there.
  The branch says the same thing to mypy. mypy 2.3 does not narrow on an `assert`
  about `sys.platform` inside a function, but it does narrow on this branch.

**7. Windows environment names are case-insensitive.** A process there has one
of `NO_PROXY`/`no_proxy`, never both. So the loopback test could not hand the
gate two disagreeing spellings through the process environment. It now sets
them with `export` in the bash script. Bash variables are case-sensitive on
every platform, and the gate's block reads bash variables. The check runs on
Windows unchanged. Mutation check: when the gate stops reading `no_proxy`, the
two disagreeing cases fail.

## What it costs

- **Windows CI does not check POSIX file modes, `getuid` ownership or
  `bootstrap.sh`.** The table above lists each one.
- **Line-ending-only edits do not change the fingerprint on Windows** where
  `.gitattributes` does not pin the line endings. That matches what
  `git status` reports there.
- **The macOS and Windows diagnoses come from CI logs.** Neither machine was
  available. The reverse-DNS cause was reproduced on Linux by making `getfqdn`
  slow. The `autocrlf` cause was reproduced on Linux with a CRLF checkout. CI
  is the confirmation.

## What changes in the code

`scripts/state_fingerprint.py`, `.remediation/scripts/build_ledger.py`,
`packages/scheduler/examples/demo.py`,
`packages/node/src/node/clients/zenoh_heartbeat.py`, `.github/workflows/ci.yml` (compose
job install step only), `scripts/verify.sh` (four win32 mypy steps),
`tests/posix_shell.py`, `tests/fake_exe.py` and `tests/process_kill.py` (new), the
node tests' `conftest.py`, and the tests named above.
Spec: `specs/ci-green-on-every-platform.md`.
