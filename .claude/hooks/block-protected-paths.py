#!/usr/bin/env python3
"""PreToolUse: deny writes to secrets and to the machine-verified zone.

Exit 2 is the only "deny" signal a PreToolUse hook has; stderr is fed back to the
model so it learns why. Any other non-zero is read as a crashed hook and does not
block, which is why every unexpected error here exits 0 deliberately -- a broken
enforcer must degrade to the status quo, never brick every tool call in the repo.

Two departures from `docs/CLAUDE_CODE_ARCHITECTURE.md`:

* **Python, not bash+jq.** `tests/test_agent_governance.py` runs these hooks on all
  three CI platforms, and jq is not a given on the Windows legs. One interpreter is
  already a hard dependency of this repo.
* **Bash commands are inspected too.** The blueprint reads `tool_input.file_path`,
  which guards Edit and Write and leaves `echo > zones/verified/x.json` wide open --
  a guard bypassed by the one tool every agent already has is decoration.

What is deliberately NOT blocked: ordinary source edits. Anthropic's guidance is
explicit that interrupting Edit/Write mid-plan breaks multi-step reasoning. Quality
enforcement lives at the Stop hook and in CI.
"""

import json
import shlex
import sys

# Substrings that make a path protected. `.env.example` is the documented sample and
# is excluded below -- .gitignore already carries the same exception.
PROTECTED = ("zones/verified/", ".env", "secrets/", ".pem", ".key")

# Commands that cannot modify their arguments. If `zones/verified` is mentioned and
# every pipeline segment starts with one of these -- and nothing is redirected -- the
# call is a read. Anything else near that path is denied.
#
# A whitelist rather than a blocklist of write verbs, because the blocklist has an
# unbounded tail (`python -c`, `sed -i`, heredocs, `install`, `dd`) and each miss is
# a silent hole.
READ_ONLY = frozenset(
    [
        "cat",
        "ls",
        "head",
        "tail",
        "grep",
        "rg",
        "find",
        "stat",
        "wc",
        "jq",
        "diff",
        "file",
        "less",
        "more",
        "git",
        "test",
        "echo",
    ]
)

# Read-only only with these: `find -delete`/`-exec` and `git checkout`/`restore`/`rm`
# modify files, so the verb alone was a hole in the whitelist.
FIND_WRITES = frozenset(
    ["-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fprint0", "-fprintf", "-fls"]
)
GIT_READS = frozenset(
    [
        "status",
        "log",
        "diff",
        "show",
        "check-ignore",
        "ls-files",
        "ls-tree",
        "rev-parse",
        "cat-file",
        "grep",
        "blame",
    ]
)
# Global options that take a separate value, skipped to find the real subcommand:
# `git -C . log` is a read, and `git -C . checkout` is still a write.
GIT_OPTS_WITH_VALUE = frozenset(["-C", "-c", "--git-dir", "--work-tree", "--namespace"])

DENY = 2
ALLOW = 0


def _protected(path: str) -> bool:
    normalised = path.replace("\\", "/")
    if normalised.endswith(".env.example"):
        return False
    return any(marker in normalised for marker in PROTECTED)


def _writes_to_verified_zone(command: str) -> bool:
    """Judge each pipeline segment on its own, not the command as a whole.

    The first version asked "does this command mention zones/verified, and is any
    part of it not a read?" -- which denied
    `rm -f .verify-receipt.json && git check-ignore zones/verified/x`, where the
    only segment touching the zone was a read and the only write was elsewhere.
    Found by running into it, which is the argument for keeping the hook narrow:
    an over-broad guard trains people to route around the guard.
    """
    normalised = command.replace("\\", "/")
    if "zones/verified" not in normalised:
        return False

    # Command substitution runs a second command this lexer cannot see into. Near the
    # verified zone, that is not worth judging: deny.
    if "$(" in normalised or "`" in normalised:
        return True

    try:
        segments = _segments(normalised)
    except ValueError:
        # Unbalanced quotes: no reliable parse. Near the verified zone a guard that
        # cannot read the command must not wave it through -- it used to.
        return True

    for tokens in segments:
        if not any("zones/verified" in token for token in tokens):
            continue
        # Where a redirect POINTS, not merely that one exists. `cat zones/verified/x
        # 2>/dev/null` sends stderr to /dev/null and writes nothing.
        for index, token in enumerate(tokens):
            # Every output-redirect spelling shlex emits: >, >>, &>, &>>, >|, >&, 2>...
            redirects = ">" in token and set(token) <= set("0123456789&>|")
            if redirects and index + 1 < len(tokens) and "zones/verified" in tokens[index + 1]:
                return True
        verb = tokens[0]
        if verb not in READ_ONLY:
            return True
        if verb == "find" and any(t in FIND_WRITES for t in tokens):
            return True
        if verb == "git" and _git_subcommand(tokens) not in GIT_READS:
            return True
    return False


def _git_subcommand(tokens: list[str]) -> str | None:
    """The subcommand after git's global options, or None if there is none."""
    i = 1
    while i < len(tokens):
        token = tokens[i]
        if token in GIT_OPTS_WITH_VALUE:
            i += 2
        elif token.startswith("-"):
            i += 1  # --no-pager, --git-dir=x, -P and other flag forms
        else:
            return token
    return None


def _segments(command: str) -> list[list[str]]:
    """Split a command into pipeline segments of shell tokens, respecting quotes.

    `str.split()` on `|` and `;` is wrong in a way that matters: it breaks
    `jq '.a|join(",")' file` into fragments whose first token is `join(","))"'`,
    which is in no whitelist, so a read gets denied. Three legitimate commands were
    refused that way before this used a real lexer.

    `punctuation_chars=True` makes shlex emit `|`, `;`, `&&`, `>` as their own
    tokens while leaving quoted strings intact.
    """
    # A newline separates commands exactly as `;` does, so each line is lexed on its
    # own. Treated as whitespace it merged `cat README.md` and a write on the next line
    # into one segment judged by `cat` (M-458001ad00). The first fix made newline
    # non-whitespace instead, which shlex then glued INTO a word, so the break never
    # fired -- an independent verifier found that. A quote spanning lines now fails to
    # parse, and near the verified zone an unparseable command is denied.
    segments: list[list[str]] = []
    for line in command.split("\n"):
        lexer = shlex.shlex(line, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        current: list[str] = []
        for token in lexer:
            if token in (";", "|", "||", "&&", "&"):
                segments.append(current)
                current = []
            else:
                current.append(token)
        segments.append(current)
    return [segment for segment in segments if segment]


def main() -> int:
    try:
        payload = json.load(sys.stdin)
        tool_input = payload.get("tool_input") or {}

        path = tool_input.get("file_path")
        if isinstance(path, str) and _protected(path):
            print(
                f"BLOCKED: {path} is protected. Agents may not write secrets, keys, "
                "or zones/verified/ -- that zone records what the gate actually ran, "
                "so a hand-written entry is a forged result. Write your claim to "
                "zones/claimed/ and run ./scripts/verify.sh instead.",
                file=sys.stderr,
            )
            return DENY

        command = tool_input.get("command")
        if isinstance(command, str) and _writes_to_verified_zone(command):
            print(
                "BLOCKED: that command writes into zones/verified/, which only "
                "./scripts/verify.sh may populate -- writing it requires having run "
                "the checks. Reading it is fine.",
                file=sys.stderr,
            )
            return DENY

    # A guard that crashed has no basis to deny, and bricking every tool call in
    # the repo is far worse than the gap it was closing. Fail open, always.
    except Exception:
        return ALLOW

    return ALLOW


if __name__ == "__main__":
    sys.exit(main())
