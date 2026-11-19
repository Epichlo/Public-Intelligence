"""One command must actually host a node: fetch, install, and leave it running.

Before this, hosting a node was three steps a person had to know in order -- clone the
repo, run install.sh, then run launch_host_node.sh start. This pins the contract that
makes it one pasteable line (see specs/single-command-node-hosting.md):

    curl -fsSL .../scripts/bootstrap.sh | bash -s -- --fleet-token X ...

These are text-level checks on the two scripts -- fast, and they document the wiring.
The *behavioural* proof that `install.sh --start` leaves a live node, and that the
bootstrap clones + forwards args, lives in scripts/verify_install.sh, which runs both
for real. A green check here with a red one there would mean the scripts say the right
words but do the wrong thing, which is why both exist.
"""

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
BOOTSTRAP = REPO_ROOT / "scripts" / "bootstrap.sh"
INSTALL = REPO_ROOT / "install.sh"
LAUNCH = REPO_ROOT / "scripts" / "launch_host_node.sh"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_the_bootstrap_script_exists() -> None:
    """The `curl | bash` target. Without it there is no one-liner to paste."""
    assert BOOTSTRAP.exists(), (
        "scripts/bootstrap.sh is missing -- it is the curl|bash entry point that makes "
        "node hosting a single command"
    )


def test_bootstrap_clones_the_project() -> None:
    """A first-time host has no checkout, so the one-liner must fetch one itself."""
    text = _read(BOOTSTRAP)
    assert "git clone" in text, (
        "bootstrap.sh never clones the repo, so `curl | bash` on a bare machine has "
        "nothing to install"
    )


def test_bootstrap_updates_an_existing_checkout_instead_of_failing() -> None:
    """Re-running the one-liner must update, not abort on 'directory exists'."""
    text = _read(BOOTSTRAP)
    # The pull into the existing checkout. `git -C` alone also matched the
    # `rev-parse` / `config` reads that precede it.
    assert re.search(r'git -C "\$\{PI_DIR\}" pull\b', text), (
        "bootstrap.sh does not handle an existing checkout; re-running the one-liner "
        "would fail on a non-empty target directory instead of updating it"
    )


def test_bootstrap_runs_the_installer_with_start() -> None:
    """The whole point: the one-liner ends with a *running* node, not just files."""
    text = _read(BOOTSTRAP)
    assert re.search(r"install\.sh['\"]?\s", text), "bootstrap.sh never runs install.sh"
    assert "--start" in text, (
        "bootstrap.sh runs the installer without --start, so the one-liner installs a "
        "node and leaves it stopped -- which is the three-step problem it exists to fix"
    )


def test_bootstrap_forwards_its_arguments_to_the_installer() -> None:
    """Flags after `bash -s --` must reach install.sh, or admission is impossible.

    Secret flags reach it through the environment (M-f1c4ebc262); that path is
    executed in tests/test_installer_secrets_stay_off_argv.py.
    """
    text = _read(BOOTSTRAP)
    assert 'exec bash "${INSTALL}" --start ${FORWARD[@]+"${FORWARD[@]}"}' in text, (
        "bootstrap.sh does not forward its arguments to install.sh, so flags like "
        "--scheduler-url passed through `curl | bash -s --` are dropped and the node "
        "cannot register against any real Scheduler"
    )


def test_install_accepts_a_start_flag() -> None:
    """--start is the opt-in that turns install into install-and-run."""
    text = _read(INSTALL)
    assert "--start" in text, "install.sh has no --start flag"


def test_start_flag_launches_the_daemon() -> None:
    """--start must actually invoke the launcher, not merely print instructions."""
    text = _read(INSTALL)
    # The launch is gated on the flag and calls the real launcher's `start`.
    assert re.search(r"launch_host_node\.sh['\"]?\s+start", text), (
        "install.sh --start does not call `launch_host_node.sh start`; it would parse "
        "the flag and still leave the node stopped"
    )


def test_start_is_opt_in_so_a_plain_install_does_not_spawn_a_daemon() -> None:
    """Backwards compatibility and the D-3 lesson: no surprise daemon, no daemon on a
    failed install. The launch must be guarded by the flag being set."""
    # The old check was a regex ending in `START_NODE\b`, which any mention of the
    # variable satisfies -- an unconditional launch next to `START_NODE=false` passed
    # (audit finding M-96dd30ee6b). This finds every line that RUNS the launcher (not
    # one that echoes it) and requires its enclosing if/elif to test START_NODE.
    lines = _read(INSTALL).splitlines()
    launches = [i for i, ln in enumerate(lines) if re.match(r'\s*"\$LAUNCHER"\s+start\b', ln)]
    assert launches, "install.sh never runs the launcher; --start would do nothing"
    for i in launches:
        indent = len(lines[i]) - len(lines[i].lstrip())
        opener = next(
            (
                lines[j]
                for j in range(i - 1, -1, -1)
                if lines[j].strip()
                and len(lines[j]) - len(lines[j].lstrip()) < indent
                and re.match(r"\s*(if|elif)\b", lines[j])
            ),
            "",
        )
        assert "START_NODE" in opener, (
            f"install.sh line {i + 1} launches the daemon outside a --start guard; a "
            "plain `./install.sh` would spawn a daemon it never used to"
        )


def test_the_launcher_start_command_still_exists() -> None:
    """The thing --start leans on. If the launcher loses `start`, --start is a no-op."""
    text = _read(LAUNCH)
    # A `start)` case arm that calls start_node -- not `restart)`, and not the name
    # merely appearing somewhere (M-21506b8112).
    assert re.search(r"^\s*start\)\s*\n\s*start_node\b", text, re.MULTILINE), (
        "launch_host_node.sh no longer implements `start`, so install.sh --start has "
        "nothing to call"
    )
