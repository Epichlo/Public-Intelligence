"""The two installers must agree on what a host cannot install without.

On 2026-08-11 a node ran on a second machine for the first time. Four of the six
defects that stood in the way were the same defect: someone updated `install.sh` and
did not update `install.ps1`. The Windows installer could not pass an invite code
(D4 had made it mandatory), installed `packages/node` without `packages/shared`
(C8 had made it a local dependency), reported success over a failed pip, and printed
a run command that could not find the `.env` it had just written.

None of it was caught, and the reason is structural rather than careless:
`scripts/verify_install.sh` runs `install.sh` for real, and **nothing had ever
executed `install.ps1`**. The gate is bash; the Windows CI legs run the same bash
gate. So that file was outside "the only definition of does this pass" for its
entire life -- the fifth instance of that pattern here, after tests/ (2.9), the
website (C6), scripts/ (C7) and .claude/, and the first one found by a user.

**These are text-level checks and that is a real limitation, stated rather than
implied.** They read both installers and compare what they mention. They cannot
prove `install.ps1` works, because they cannot execute PowerShell on Linux.
Execution now exists -- `.github/workflows/ci.yml::install-windows` runs the
installer for real against a throwaway copy on a Windows runner and asserts the
installed venv imports the node package -- but CI runs between commits, while these
checks run on every gate invocation and fail on the exact drifts that broke real
hosts. One proves the thing works; the other says WHICH thing drifted. Both halves
are needed; neither substitutes for the other.

See specs/what-two-machines-found.md.
"""

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
POSIX = REPO_ROOT / "install.sh"
WINDOWS = REPO_ROOT / "install.ps1"


def _posix() -> str:
    return POSIX.read_text(encoding="utf-8")


def _windows() -> str:
    return WINDOWS.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# Feature parity: what a host cannot register without
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("posix_flag", "windows_param", "why"),
    [
        (
            "--invite-code",
            "InviteCode",
            "D4 makes an invite the admission mechanism; a Scheduler that has issued "
            "one refuses a node without it, so an installer that cannot pass it "
            "cannot onboard a host at all",
        ),
        (
            "--network-auth-token",
            "NetworkAuthToken",
            "/nodes/register is guarded by verify_auth_token, which compares against "
            "the Scheduler's fleet token. An installer that only GENERATES a random "
            "token produces a node that can never register -- observed as a 401 loop",
        ),
        (
            "--scheduler-url",
            "SchedulerUrl",
            "without it the node defaults to its own localhost and dials itself",
        ),
        (
            "--bootstrap-router",
            "BootstrapRouter",
            "D6/C1 made reaching another machine an explicit decision rather than a hidden default",
        ),
    ],
)
def test_both_installers_accept_the_same_essentials(
    posix_flag: str, windows_param: str, why: str
) -> None:
    assert posix_flag in _posix(), f"install.sh lost {posix_flag}: {why}"
    assert windows_param in _windows(), f"install.ps1 lost -{windows_param}: {why}"


@pytest.mark.parametrize(
    "env_key",
    [
        "NODE_INVITE_CODE",
        "NODE_NETWORK_AUTH_TOKEN",
        "NODE_FLEET_TOKEN",
        "NODE_SCHEDULER_URL",
        "NODE_BOOTSTRAP_ROUTERS",
    ],
)
def test_both_installers_write_the_same_env_keys(env_key: str) -> None:
    """Accepting a flag and writing it to .env are different things.

    install.ps1 accepted -SchedulerUrl and wrote it; the invite code had neither a
    parameter nor a line, so a host had to append it by hand.

    Matched as a `KEY=` line at the start of a line, which is the .env template both
    installers write. A mention in a comment, log message or help text is indented
    or prefixed and does not count (M-797cbbb385).
    """
    template_line = re.compile(rf"^{env_key}=", flags=re.MULTILINE)
    assert template_line.search(_posix()), f"install.sh no longer writes a {env_key}= line"
    assert template_line.search(_windows()), f"install.ps1 no longer writes a {env_key}= line"


# What may not appear in an AUTH_TOKEN_VAL assignment in install.sh: the fleet-token
# shell variable however it is read, or its `.env` key. Word boundaries, not a `$`
# prefix: `_` is a word character, so NODE_NETWORK_AUTH_TOKEN -- this host's own
# credential, which the upgrade path legitimately reads back -- does not match.
_FLEET_TOKEN_SOURCE = re.compile(r"\b(?:NETWORK_AUTH_TOKEN|NODE_FLEET_TOKEN)\b")


@pytest.mark.parametrize(
    ("value", "is_fleet_token"),
    [
        ("$NETWORK_AUTH_TOKEN", True),
        ('"${NETWORK_AUTH_TOKEN:-}"', True),
        ("$(printenv NETWORK_AUTH_TOKEN)", True),
        ('$(grep -m1 "^NODE_FLEET_TOKEN=" "$ENV_FILE" | cut -d= -f2-)', True),
        # The upgrade path reading this host's OWN credential back is the correct fix.
        ('$(grep -m1 "^NODE_NETWORK_AUTH_TOKEN=" "$ENV_FILE" | cut -d= -f2-)', False),
        ("$(python3 -c 'import secrets; print(secrets.token_hex(32))')", False),
    ],
)
def test_the_fleet_token_guard_matches_every_way_of_reading_it(
    value: str, is_fleet_token: bool
) -> None:
    """The D9 guard below is only as good as this pattern.

    It once matched only a `$NETWORK_AUTH_TOKEN` expansion, so `$(printenv ...)` of
    the same variable, or reading NODE_FLEET_TOKEN back out of `.env`, would have put
    the fleet secret in AUTH_TOKEN_VAL without failing it.
    """
    assert bool(_FLEET_TOKEN_SOURCE.search(value)) is is_fleet_token


def test_neither_installer_overwrites_the_per_install_credential() -> None:
    """Decision D9: the fleet token is written beside the node's own key, not over it.

    For one day both installers assigned the operator-supplied fleet token to the
    variable holding the generated per-install credential. That is the exact hole D9
    closes -- every host on the fleet ends up with the same key, so any of them can
    seal a mesh envelope as any other, and the Scheduler cannot tell.

    It leaked further than registration: install.sh copies that same variable into
    the dashboard's `.env.local` as NODE_AUTH_TOKEN, so the fleet secret was written
    to a second file as well.

    Matched on assignment, not mention -- both files necessarily name both variables
    in the comments explaining the split. And on the fleet token as a whole word
    (`_FLEET_TOKEN_SOURCE`), not on the substring: the upgrade path
    reads this host's own existing `NODE_NETWORK_AUTH_TOKEN=` line back out of
    `.env` into AUTH_TOKEN_VAL, which is the credential D9 says it must hold
    (M-2a2eb5d5f5).
    """
    fleet_token = _FLEET_TOKEN_SOURCE
    # `export`, `readonly`, `local` and `declare` assign too (M-57dc2e302f), and
    # `read` would take the value from wherever stdin points.
    posix_assignments = re.findall(
        r"^\s*(?:(?:export|readonly|local|declare(?:\s+-\w+)*)\s+)?AUTH_TOKEN_VAL=(.*)$",
        _posix(),
        flags=re.MULTILINE,
    )
    assert not re.search(r"^\s*read\b[^\n]*\bAUTH_TOKEN_VAL\b", _posix(), flags=re.MULTILINE), (
        "install.sh reads AUTH_TOKEN_VAL from input; it must be generated or read back "
        "from this host's own .env line (decision D9)"
    )
    assert posix_assignments, "install.sh no longer assigns AUTH_TOKEN_VAL at all"
    for value in posix_assignments:
        assert not fleet_token.search(value), (
            "install.sh assigns the operator's fleet token to AUTH_TOKEN_VAL, which is "
            "this host's own credential and is also copied to the dashboard env "
            f"(decision D9): AUTH_TOKEN_VAL={value.strip()}"
        )

    # PowerShell variable names are case-insensitive: `$authToken = $networkAuthToken`
    # is the same assignment (M-3d0f36295a).
    windows_assignments = re.findall(
        r"^\s*\$AuthToken\s*=\s*(.*)$", _windows(), flags=re.MULTILINE | re.IGNORECASE
    )
    assert windows_assignments, "install.ps1 no longer assigns $AuthToken at all"
    for value in windows_assignments:
        assert "$networkauthtoken" not in value.lower(), (
            "install.ps1 assigns the operator's fleet token to $AuthToken, which is "
            f"this host's own credential (decision D9): $AuthToken = {value.strip()}"
        )


def test_windows_installs_shared_before_node() -> None:
    """`public-intelligence-shared` is a local path dependency with no PyPI presence.

    Installing node first makes pip try to resolve the name from an index, find
    nothing, and fail: "No matching distribution found for public-intelligence-shared".
    install.sh has installed both in order since C8; the Windows copy did not.
    """
    text = _windows()
    assert "packages/shared" in text or "packages\\shared" in text or "$SharedDir" in text, (
        "install.ps1 never installs packages/shared, so installing packages/node "
        "cannot resolve public-intelligence-shared (ROADMAP C8)"
    )

    # Compare the INSTALL COMMANDS, not first mentions. The old version compared the
    # node install against the max of the FIRST appearance of "$SharedDir",
    # "packages/shared" or even a bare "shared" in a comment -- i.e. where $SharedDir
    # is assigned, not where it is installed. Swapping the two pip lines left that
    # comparison unchanged and the test green (M-e2eb36083f).
    installs = [ln for ln in text.splitlines() if re.match(r"\s*&\s*\$VenvPip\s+install\b", ln)]
    shared = [i for i, ln in enumerate(installs) if "$SharedDir" in ln]
    node = [i for i, ln in enumerate(installs) if "$NodeDir" in ln]
    assert shared and node, f"could not find both pip install commands: {installs}"
    assert shared[0] < node[0], (
        "install.ps1 installs packages/node before packages/shared; pip cannot "
        "resolve the local dependency in that order"
    )


# ---------------------------------------------------------------------------
# The worst of the six: claiming success over a failure
# ---------------------------------------------------------------------------


def test_windows_installer_checks_native_exit_codes() -> None:
    """PowerShell's $ErrorActionPreference='Stop' does NOT trap native exit codes.

    pip failed, and the script went on to print "Installation Complete! Host Node is
    Ready", launch a daemon that could not import its own package, report it as
    "launched successfully", and exit 0. A tool that fails loudly costs an afternoon;
    one that claims success while failing costs the afternoon plus the time spent
    looking in the wrong place.

    This repo has now shipped that defect three times in three languages -- the
    orchestrator returning verification_passed=True for a stub (2.10), /v1/batch
    fabricating completions (C9), and this.

    Asserted structurally, because the obvious version does not work: `"$LASTEXITCODE"
    in text` stays true when the guard is gutted, since the variable is still named in
    the failure message it prints. That version survived a mutation that removed every
    guard -- a test for "a check that cannot fail" which itself could not fail.

    So: every native invocation must be followed within three lines by a guard call,
    and the guard must actually compare and exit.
    """
    lines = _windows().splitlines()

    invocations = [
        (i, ln)
        for i, ln in enumerate(lines)
        if ln.strip().startswith("& $Venv") or ln.strip().startswith("& $PythonCmd")
    ]
    assert invocations, "expected install.ps1 to invoke pip or python natively"

    for index, line in invocations:
        window = " ".join(lines[index : index + 4])
        assert "Assert-LastExitCode" in window, (
            f"install.ps1 line {index + 1} runs a native command without checking its "
            f"exit code within the next three lines, so a failure there is silent:\n"
            f"  {line.strip()}"
        )

    # The guard itself, not the whole file: a comment quoting the comparison used to
    # satisfy this, and nothing tied it to Assert-LastExitCode (M-35dc939ff5).
    definition = re.search(
        r"^function Assert-LastExitCode \{\n(.*?)^\}", _windows(), flags=re.MULTILINE | re.DOTALL
    )
    assert definition, "install.ps1 no longer defines Assert-LastExitCode"
    guard = "\n".join(
        ln for ln in definition.group(1).splitlines() if not ln.lstrip().startswith("#")
    )
    assert "$LASTEXITCODE -ne 0" in guard, "the guard does not compare the exit code"
    assert re.search(
        r"\$LASTEXITCODE -ne 0[\s\S]{0,400}?^\s*exit 1\s*$", guard, flags=re.MULTILINE
    ), (
        "the guard compares the exit code but never exits non-zero, so a failed step "
        "still lets the installer run on and report success"
    )


def test_the_success_banner_cannot_print_before_the_exit_code_check() -> None:
    """Ordering, not merely presence. A check after the banner is decoration.

    Matched on the line that EMITS the banner, not on any mention of it. The comment
    explaining why the old banner was wrong necessarily quotes it, and a check that
    cannot tell a warning from the thing it warns about would fail on its own
    documentation -- the same use-vs-mention distinction
    `test_the_fleet_wide_secret_is_no_longer_used_anywhere` draws.
    """
    lines = _windows().splitlines()
    emits = [
        i for i, ln in enumerate(lines) if "Write-Host" in ln and "Installation Complete" in ln
    ]
    # Guard CALLS, every one of them. Any mention of $LASTEXITCODE used to count --
    # the guard's own definition at the top of the file satisfied it alone
    # (M-83753b5747, M-c1004183c5).
    checks = [i for i, ln in enumerate(lines) if re.match(r"\s*Assert-LastExitCode\s", ln)]

    assert emits, "expected install.ps1 to print a success banner"
    assert checks, "expected install.ps1 to call Assert-LastExitCode"
    assert max(checks) < min(emits), (
        "install.ps1 prints its success banner before one of its exit-code checks, so "
        "a failed install still announces itself as complete"
    )


def test_both_git_fetches_are_guarded_like_every_pip_call() -> None:
    """install.ps1 ran `git pull` and `git clone --depth 1` without checking exits.

    $ErrorActionPreference does not trap native exit codes, so an offline or partial
    fetch silently installed whatever stale tree already sat under
    %USERPROFILE%/PublicIntelligence and reported that as a fresh successful install
    -- the same defect class the pip guards above them were added for. Both native
    fetches get the identical guard.
    """
    lines = _windows().splitlines()
    fetches = [(i, ln) for i, ln in enumerate(lines) if re.match(r"^\s*git\s", ln)]
    assert len(fetches) >= 2, (
        "expected both the update pull and the fresh clone to still be native git calls"
    )
    unguarded = []
    for index, line in fetches:
        window = "\n".join(lines[index : index + 4])
        if "Assert-LastExitCode" not in window:
            unguarded.append(f"line {index + 1}: {line.strip()}")
    assert not unguarded, (
        "native git calls whose failure would silently keep a stale tree, without "
        f"an exit-code guard within four lines: {unguarded}"
    )


def test_the_env_file_writer_cannot_emit_a_bom() -> None:
    """install.ps1 wrote .env with Set-Content -Encoding UTF8, which under Windows
    PowerShell 5.1 emits a UTF-8 BOM. python-dotenv reads env files as utf-8 WITHOUT
    stripping one, so the first key arrived as \\ufeffNODE_ID, pydantic-settings never
    matched it, and every such host silently registered as the default id
    "node-local", colliding with any second host queryable through the mesh.

    The .env writer must be an API whose encoding cannot depend on which powershell
    hosts the script, and EVERY file writer in the script must avoid a BOM: a second
    env file (say the dashboard's) written with [System.Text.Encoding]::UTF8 breaks
    its first key the same way (M-e7c4937958 narrowed this to the .env writer alone,
    which let that through).
    """
    text = _windows()
    code = [ln for ln in text.splitlines() if not ln.lstrip().startswith("#")]

    env_writers = [
        ln.strip()
        for ln in code
        if re.match(r"^\s*\[System\.IO\.File\]::WriteAllText\(\s*\$EnvFile\b", ln)
    ]
    assert env_writers, ".env is written through no API whose encoding can be controlled"

    # Every .NET file writer, whatever it writes: the only accepted encoding argument
    # is a BOM-less UTF8Encoding. [System.Text.Encoding]::UTF8 carries a BOM. A
    # StreamWriter is a writer too, however it is constructed: `New-Object
    # System.IO.StreamWriter(..., [System.Text.Encoding]::UTF8)` used to pass.
    dotnet_writers = [
        ln.strip()
        for ln in code
        if re.search(
            r"\[(?:System\.)?IO\.File\]::(?:WriteAllText|WriteAllLines|AppendAllText"
            r"|AppendAllLines|Create|CreateText|AppendText|OpenWrite)\b"
            r"|\bNew-Object\s+(?:-TypeName\s+)?['\"]?(?:System\.)?IO\.StreamWriter\b"
            r"|\[(?:System\.)?IO\.StreamWriter\]::new\b",
            ln,
            flags=re.IGNORECASE,
        )
    ]
    assert len(dotnet_writers) >= len(env_writers)
    bom_dotnet = [w for w in dotnet_writers if "UTF8Encoding($false)" not in w]
    assert not bom_dotnet, f"a .NET file writer does not force BOM-less UTF-8: {bom_dotnet}"

    # Matched on the exact broken call shape, so a comment explaining the fix
    # cannot satisfy this and reverting cannot hide behind prose.
    reverted = re.search(
        r"^Set-Content\s+-Path\s+\$EnvFile\s+-Value\s+\$EnvContent\b",
        text,
        flags=re.MULTILINE,
    )
    assert reverted is None, (
        ".env is written with Set-Content again; under Windows PowerShell 5.1 that "
        "emits a UTF-8 BOM and the first key stops parsing (\\ufeffNODE_ID)"
    )

    # Cmdlet writers. Under 5.1, UTF8, Unicode, UTF32, BigEndianUnicode and utf8BOM
    # all write a BOM, and Out-File (and the > / >> operators, which are Out-File)
    # writes UTF-16 with a BOM when no encoding is named.
    # `-Encoding:UTF8` is the same parameter as `-Encoding UTF8`; it used to pass.
    bom_encoding = re.compile(
        r"-Encoding(?:\s+|\s*:\s*)['\"]?(?:UTF8|UTF8BOM|Unicode|UTF32|BigEndianUnicode"
        r"|BigEndianUTF32)['\"]?(?:\s|\)|$)",
        flags=re.IGNORECASE,
    )
    bom_cmdlets = [
        ln.strip()
        for ln in code
        if re.search(r"\b(?:Set-Content|Add-Content|Out-File)\b", ln, flags=re.IGNORECASE)
        and bom_encoding.search(ln)
    ]
    assert not bom_cmdlets, f"a cmdlet writes with a BOM under PowerShell 5.1: {bom_cmdlets}"
    out_file_default = [
        ln.strip()
        for ln in code
        if re.search(r"\bOut-File\b", ln, flags=re.IGNORECASE)
        and not re.search(
            r"-Encoding\s+['\"]?(?:ASCII|Default|OEM|UTF8NoBOM)\b", ln, flags=re.IGNORECASE
        )
    ]
    assert not out_file_default, (
        f"Out-File without a BOM-less -Encoding writes UTF-16 with a BOM: {out_file_default}"
    )
    # A redirect to anything but $null or another stream is an Out-File call.
    redirects = [
        ln.strip()
        for ln in code
        if re.search(r"(?<![-=<>\d&])\d?>>?\s*(?!\s*(?:\$null|&\d|NUL\b))[\"'$\w.\\/]", ln)
    ]
    assert not redirects, (
        f"a > or >> redirect writes UTF-16 with a BOM under PowerShell 5.1: {redirects}"
    )


def test_the_daemon_success_claim_follows_evidence_of_liveness() -> None:
    """install.ps1 printed "[OK] Host Node daemon launched successfully" right after
    Start-Process, unconditionally. A detached pythonw discards its output and
    $ErrorActionPreference traps nothing for it, so a late startup failure printed
    success -- and a re-run over a live old daemon could not bind its port, died
    quietly, and STILL printed success while traffic kept hitting the STALE
    pre-update node. scripts/launch_host_node.sh polls /health before claiming
    victory; the Windows installer has to meet the same bar.

    Asserted structurally, use-vs-mention: the success line is matched only where it
    is EMITTED, and between the launch and that emission there must live a captured
    process, an exited-process check, a bounded probe of the node's own /health, and
    a loud non-zero abort when none of it comes good.
    """
    lines = _windows().splitlines()

    launches = [i for i, ln in enumerate(lines) if re.search(r"\$Daemon\s*=\s*Start-Process\b", ln)]
    claims = [
        i
        for i, ln in enumerate(lines)
        if re.match(r"\s*Write-Host", ln) and "daemon launched successfully" in ln.lower()
    ]
    assert len(launches) == 1, f"expected exactly one daemon launch, found {len(launches)}"
    assert len(claims) == 1, f"expected exactly one daemon success claim, found {len(claims)}"
    launch_index, claim_index = launches[0], claims[0]
    assert launch_index < claim_index, "the success claim prints before the launch"

    # Code only: a comment naming HasExited or Invoke-WebRequest checks nothing
    # (M-ca00df6cbe).
    between = "\n".join(
        ln for ln in lines[launch_index:claim_index] if not ln.lstrip().startswith("#")
    )
    assert "-PassThru" in between, (
        "the launch does not capture the process, so nothing afterwards can check it"
    )
    assert "HasExited" in between, "nothing checks whether the daemon died during startup"
    assert re.search(r'\$HealthUrl\s*=\s*"http://127\.0\.0\.1:\$NodePort/health"', between), (
        "the liveness probe is not pointed at the node's own /health endpoint via the "
        "IPv4 loopback literal -- `localhost` resolves to ::1 first on Windows and the "
        "daemon binds IPv4-only, so every probe dialed a door that does not exist"
    )
    assert "Invoke-WebRequest" in between, "no health probe is issued at all"
    assert re.search(r"^(\s*)exit 1$", between, flags=re.MULTILINE), (
        "a failed liveness check must abort loudly instead of falling through to "
        "the success message"
    )


def test_the_daemon_launch_leaves_its_words_on_record() -> None:
    """The daemon must launch with both output streams captured to files.

    The first real execution of this installer (windows-latest CI, 2026-08-23)
    watched the daemon die with exit code 1 in its first seconds -- and could not
    say why, because the launcher used pythonw, under which sys.stdout and
    sys.stderr are None INSIDE the interpreter, so a traceback prints nowhere at
    all, and Start-Process without redirects discards whatever survived anyway.
    The POSIX launcher has always kept `nohup >> node.log`; the Windows launcher
    has to meet the same bar: venv python.exe (not pythonw), both streams
    redirected into files under packages\\node, and the failure path printing
    those files' contents before exiting.
    """
    text = _windows()

    launches = [ln for ln in text.splitlines() if re.search(r"\$Daemon\s*=\s*Start-Process\b", ln)]
    assert len(launches) == 1, f"expected exactly one daemon launch, found {len(launches)}"
    launch = launches[0]
    # Use-vs-mention (this file's convention): explaining WHY pythonw is banned in a
    # comment is fine; launching under it is not.
    assert not re.search(r"Start-Process[^`]*pythonw", text, flags=re.DOTALL), (
        "install.ps1 still launches the daemon under pythonw: its stdout/stderr are "
        "None inside Python, so crash tracebacks vanish and death is undiagnosable"
    )
    # Start-Process parameters continue across backtick continuations; the whole
    # launch block is what must carry the redirects, so search from the launch line.
    tail = text[text.index(launch) :]
    head = tail[:2000]
    assert "-RedirectStandardOutput" in head, (
        "the daemon's stdout is not redirected to a file, so its startup output is lost"
    )
    assert "-RedirectStandardError" in head, (
        "the daemon's stderr is not redirected to a file, so a traceback would be lost"
    )
    assert re.search(r"-FilePath\s+\$VenvPython\b", launch + tail[:200]), (
        "the daemon must run under the venv's python.exe, whose streams can be captured"
    )

    failure = text[text.index("if (-not $Serving)") :]
    assert "Get-Content" in failure[:2500], (
        "the liveness-failure abort does not print the daemon's own log lines, so a "
        "host operator sees the symptom but never the cause"
    )


def test_posix_installer_still_aborts_on_error() -> None:
    """The property install.sh already had, pinned so it is not lost."""
    assert re.search(r"^set -e", _posix(), flags=re.MULTILINE), (
        "install.sh lost `set -e`, so a failing step no longer aborts it"
    )


# ---------------------------------------------------------------------------
# The instruction that could not work
# ---------------------------------------------------------------------------


def test_the_printed_run_command_changes_directory_first() -> None:
    """Settings resolve env_file=".env" against the WORKING DIRECTORY.

    The backgrounded daemon is launched with -WorkingDirectory and is fine. The
    command printed for a human to copy had no `cd`, so following the installer's own
    instructions produced a node on pure defaults: wrong id, no credential, and
    scheduler_url pointing at the host's own localhost. The symptom was a retry loop
    of "All connection attempts failed" against a Scheduler that was up throughout.
    """
    lines = _windows().splitlines()
    markers = [i for i, ln in enumerate(lines) if "To manually check or restart" in ln]
    assert len(markers) == 1, "install.ps1 no longer prints a manual run command"
    # The printed lines, in order, up to the run command itself. "cd " anywhere after
    # the marker used to pass, prose included (M-332ea5363c).
    printed = [ln for ln in lines[markers[0] + 1 :] if ln.lstrip().startswith("Write-Host")]
    runs = [i for i, ln in enumerate(printed) if "-m node.main" in ln]
    assert runs, "install.ps1 no longer prints the command that starts the node"
    assert any(
        re.search(r"Write-Host\s+\"\s*(?:Set-Location|cd)\s+'\$NodeDir'", ln)
        for ln in printed[: runs[0]]
    ), (
        "the run command install.ps1 prints does not change into the node directory, "
        "so the node it starts cannot find the .env the installer just wrote"
    )


@pytest.mark.parametrize(
    "variable", ["NetworkAuthToken", "SchedulerUrl", "InviteCode", "BootstrapRoutersJson"]
)
def test_windows_rewrites_env_values_verbatim(variable: str) -> None:
    """install.ps1's twin of M-dd9fd4fdea (M-690927d327, M-5ab195d60c, M-1d6214276f).

    `-replace` hands its replacement string to .NET's Regex.Replace, which reads
    `$&`, `$0`, `$1` and `$$` in it as substitutions. A rotated fleet token, URL or
    invite code containing `$` was written to .env altered, and the node then
    presented a secret nobody issued. install.sh fixed its sed twin with
    set_env_line; this is the same check for the Windows copy.

    Static only: nothing on the gate's machines executes PowerShell, so this pins
    the text, not the behaviour.
    """
    text = _windows()
    as_replacement = re.compile(
        r"-replace\s+(\"[^\"]*\"|'[^']*')\s*,\s*\"[^\"]*\$" + variable + r"\b"
    )
    offending = [ln.strip() for ln in text.splitlines() if as_replacement.search(ln)]
    assert not offending, (
        f"install.ps1 passes ${variable} as a -replace replacement string, where '$' "
        f"sequences are regex substitutions: {offending}"
    )
    assert re.search(r"^\s*Set-EnvLine\b.*\$" + variable + r"\b", text, flags=re.MULTILINE), (
        f"install.ps1 no longer rewrites the existing .env line for ${variable} through Set-EnvLine"
    )


def _set_env_line_body() -> str:
    text = _windows()
    start = text.find("function Set-EnvLine")
    assert start != -1, "install.ps1 no longer defines Set-EnvLine"
    end = text.find("\n}\n", start)
    return text[start:end]


def test_windows_env_rewrite_appends_a_missing_key() -> None:
    """M-90013bf68d: re-running on a .env with no NODE_SCHEDULER_URL line.

    Set-EnvLine rewrote a matching line and did nothing otherwise, so the node kept
    its default localhost scheduler while the installer printed "[OK] Updated
    NODE_SCHEDULER_URL". install.sh appends in that case; Set-EnvLine must too, and
    must append KEY=VALUE as a plain string. Static only: no PowerShell here.
    """
    body = _set_env_line_body()
    assert re.search(r"if\s*\(\s*-not\s+\$Found\s*\)", body), (
        "Set-EnvLine does not append when no line starts with KEY=, so a missing key "
        "is reported as updated and never written"
    )
    assert re.search(r"StartsWith\([^)]*\)\)\s*\{\s*\$Found\s*=\s*\$true\b", body), (
        "Set-EnvLine does not record a rewritten line, so it would append a duplicate"
    )
    assert '"$Key=$Value"' in body.split("-not $Found", 1)[-1], (
        "Set-EnvLine's missing-key branch does not write KEY=VALUE"
    )


def test_windows_stops_its_daemon_when_the_health_probe_fails() -> None:
    """M-0672b8d525 / M-362295812c: the failure path exited and left its daemon running.

    A process that started but never served kept the port, so the next re-run met
    the very "stale process holds the port" failure the message describes. Static
    only: no PowerShell here.
    """
    text = _windows()
    start = text.find("if (-not $Serving) {")
    assert start != -1, "install.ps1 no longer has a health-probe failure branch"
    branch = text[start : text.find("\n}\n", start)]
    assert re.search(r"Stop-Process\s+-Id\s+\$Daemon\.Id", branch), (
        "install.ps1's health-probe failure path exits without stopping the daemon it started"
    )
    assert branch.find("Stop-Process") < branch.rfind("exit 1")


def test_windows_archive_download_has_a_timeout() -> None:
    """M-d921ca22b0: Invoke-WebRequest without -TimeoutSec can hang the install."""
    downloads = [
        ln for ln in _windows().splitlines() if "Invoke-WebRequest" in ln and "-OutFile" in ln
    ]
    assert downloads, "install.ps1 no longer downloads the archive"
    assert all("-TimeoutSec" in ln for ln in downloads), downloads


def test_windows_rerun_keeps_configured_bootstrap_routers() -> None:
    """M-3375f93430: every re-run without -BootstrapRouter reset the routers to [].

    install.sh never rewrites NODE_BOOTSTRAP_ROUTERS on the upgrade path; install.ps1
    rewrote it unconditionally, so re-running to rotate a token dropped a WAN host
    back to LAN scouting. It is rewritten only when routers were passed. Static only.
    """
    text = _windows()
    call = text.find('Set-EnvLine -Path $EnvFile -Key "NODE_BOOTSTRAP_ROUTERS"')
    assert call != -1, "install.ps1 no longer rewrites NODE_BOOTSTRAP_ROUTERS on re-run"
    guard = text.rfind("if (", 0, call)
    assert re.match(r"if \(\$BootstrapRouter\.Count -gt 0\) \{\s*$", text[guard:call]), (
        "install.ps1 rewrites NODE_BOOTSTRAP_ROUTERS on every re-run, resetting it to []"
    )


@pytest.mark.parametrize(
    ("param", "env_name"),
    [("NetworkAuthToken", "NETWORK_AUTH_TOKEN"), ("InviteCode", "INVITE_CODE")],
)
def test_the_windows_secrets_can_come_from_the_environment(param: str, env_name: str) -> None:
    """install.sh reads both secrets from the environment and warns when they arrive
    as arguments (M-79cdf85a40). install.ps1 took them only as parameters, which
    PSReadLine keeps in its history file and a process listing shows (M-0e0182bae2).
    Static, like the rest of this file: no PowerShell runs here.
    """
    declaration = re.search(rf"^\s*\[string\]\${param}\s*=\s*(.+)$", _windows(), flags=re.MULTILINE)
    assert declaration, f"install.ps1 no longer declares -{param}"
    assert f"$env:{env_name}" in declaration.group(1), (
        f"-{param} has no environment default, so the only way to pass it is the command line"
    )


def test_the_windows_installer_warns_when_a_secret_is_passed_as_a_parameter() -> None:
    """The parameter still works -- written-down command lines use it -- but says so."""
    code = "\n".join(ln for ln in _windows().splitlines() if not ln.lstrip().startswith("#"))
    for param in ("NetworkAuthToken", "InviteCode"):
        assert f"'{param}'" in code, f"the parameter warning does not cover -{param}"
    # In the script's own scope: inside a Where-Object/ForEach-Object script block
    # $PSBoundParameters is that block's empty dictionary, so the warning never fired.
    assert re.search(
        r"foreach \(\$Name in [^\n]*\)\s*\{\s*\n\s*if \(\$PSBoundParameters\.ContainsKey\(\$Name\)\)",
        code,
    ), "the warning must key on the parameter having been passed, read in the script's scope"
    assert "Where-Object { $PSBoundParameters" not in code
