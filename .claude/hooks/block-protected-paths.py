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

import fnmatch
import itertools
import json
import os
import posixpath
import re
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


def _protected(path: str, cwd: str | None = None) -> bool:
    # The zone first: the `.env.example` exception is for the sample file, and it
    # used to wave through `<zone>/.env.example` as well.
    if _in_zone(path, _clean_cwd(cwd)):
        return True
    normalised = path.replace("\\", "/")
    if normalised.endswith(".env.example"):
        return False
    return any(marker in normalised for marker in PROTECTED)


# M-179969a1da: the zone used to be matched as a literal substring, so a doubled
# slash, a `/./`, a `..` detour or a `cd zones` first all walked past it. Paths are
# now resolved the way the shell would before they are judged. This is still a guard
# against mistakes (D14), not a parser of every shell construct: what it cannot
# resolve, in a command that mentions the zone, it denies.
_ZONE_PARTS = ("zones", "verified")
_GLOB = frozenset("*?[")
_SLASHES = re.compile(r"/{2,}")
_DOT_SEGMENTS = re.compile(r"/(\./)+")


def _flatten(text: str) -> str:
    """Lower-cased, backslashes as slashes, `//` and `/./` collapsed."""
    return _DOT_SEGMENTS.sub("/", _SLASHES.sub("/", text.replace("\\", "/").lower()))


def _clean_cwd(cwd: object) -> str:
    if isinstance(cwd, str) and cwd:
        return cwd.replace("\\", "/")
    return os.getcwd().replace("\\", "/")


def _resolve(token: str, cwd: str) -> str:
    """`token` as an absolute path with `//`, `/./` and `..` resolved."""
    path = token.replace("\\", "/")
    if not posixpath.isabs(path) and not re.match(r"^[A-Za-z]:/", path):
        path = posixpath.join(cwd, path)
    return posixpath.normpath(path)


def _component_matches(component: str, name: str) -> bool:
    component = component.lower()
    if _GLOB & set(component):
        return fnmatch.fnmatchcase(name, component)
    return component == name


def _parts_hit_zone(parts: list[str]) -> bool:
    """Do two consecutive components match the zone? Case-insensitive, because the
    default file systems on macOS and Windows are, and glob-aware, because the shell
    expands `zones/v*` before the command ever sees it."""
    return any(
        _component_matches(first, _ZONE_PARTS[0]) and _component_matches(second, _ZONE_PARTS[1])
        for first, second in itertools.pairwise(parts)
    )


def _in_zone(token: str, cwd: str | None) -> bool:
    """Does `token` name a path inside the verified zone, however it is spelled?"""
    candidates = [token]
    if "=" in token:  # --output=<zone>/x
        candidates.append(token.split("=", 1)[1])
    for candidate in candidates:
        if "/".join(_ZONE_PARTS) in _flatten(candidate):
            return True
        if not candidate or cwd is None:
            continue
        resolved = _resolve(candidate, cwd)
        if _parts_hit_zone(resolved.split("/")):
            return True
        real = os.path.realpath(resolved).replace("\\", "/")  # a symlink into the zone
        if real != resolved and _parts_hit_zone(real.split("/")):
            return True
    return False


def _is_zones_dir(token: str, cwd: str | None) -> bool:
    if cwd is None:
        return False
    return _component_matches(_resolve(token, cwd).split("/")[-1], _ZONE_PARTS[0])


def _ambiguous(token: str, cwd: str | None) -> bool:
    """A path argument whose target this hook cannot know: a variable, `~`, a brace
    expansion, or a relative path after a `cd` it could not follow."""
    if not token or any(c.isspace() for c in token):
        return False  # a message, not a path
    if "$" in token or token.startswith("~") or ("{" in token and "}" in token):
        return True
    return cwd is None and not token.startswith("-") and not posixpath.isabs(token)


def _after_cd(words: list[str], current: str | None) -> str | None:
    """The cwd after `cd`/`pushd`, or None when it cannot be known (`cd`, `cd -`,
    `cd ~`, `cd $X`, `popd`). An unknown cwd makes later relative paths ambiguous."""
    if current is None or words[0] == "popd":
        return None
    args = [w for w in words[1:] if not w.startswith("-") or w == "-"]
    if len(args) != 1:
        return None
    target = args[0]
    if target == "-" or target.startswith("~") or "$" in target or _GLOB & set(target):
        return None
    return _resolve(target, current)


def _writes_to_verified_zone(command: str, cwd: str | None = None) -> bool:
    """Judge each pipeline segment on its own, not the command as a whole.

    The first version asked "does this command mention zones/verified, and is any
    part of it not a read?" -- which denied
    `rm -f .verify-receipt.json && git check-ignore zones/verified/x`, where the
    only segment touching the zone was a read and the only write was elsewhere.
    Found by running into it, which is the argument for keeping the hook narrow:
    an over-broad guard trains people to route around the guard.

    Every command is lexed now, because `cd zones && cp x verified/y` never spells
    the zone out, and relative paths are resolved as each `cd` moves the cwd.
    """
    normalised = command.replace("\\", "/")
    names_zone = "/".join(_ZONE_PARTS) in _flatten(normalised)
    # Wider than names_zone, and used only to decide an argument the hook cannot
    # resolve. Messages say "verified" all the time; a token with spaces is not a path.
    mentions = _ZONE_PARTS[1] in normalised.lower()

    # Command substitution runs a second command this lexer cannot see into. Near the
    # verified zone, that is not worth judging: deny.
    if names_zone and ("$(" in normalised or "`" in normalised):
        return True

    try:
        segments = _segments(normalised)
    except ValueError:
        # Unbalanced quotes: no reliable parse. Near the verified zone a guard that
        # cannot read the command must not wave it through -- it used to.
        return names_zone

    current: str | None = _clean_cwd(cwd)
    for tokens in segments:
        words = [t for t in tokens if t not in ("(", ")", "{", "}")]
        inside = current is not None and _parts_hit_zone(current.split("/"))
        touched = inside or any(_in_zone(token, current) for token in tokens)
        if mentions and not touched:
            touched = any(_ambiguous(token, current) for token in words[1:])
        if (
            not touched
            and any(_is_zones_dir(t, current) for t in words[1:])
            and any(t.rstrip("/").split("/")[-1].lower() == _ZONE_PARTS[1] for t in words[1:])
        ):
            touched = True  # `cp -r /tmp/verified zones/` lands in the zone
        if words and words[0] in ("cd", "pushd", "popd"):
            current = _after_cd(words, current)
        if not touched:
            continue
        # Where a redirect POINTS, not merely that one exists. `cat zones/verified/x
        # 2>/dev/null` sends stderr to /dev/null and writes nothing.
        for index, token in enumerate(tokens):
            # Every output-redirect spelling shlex emits: >, >>, &>, &>>, >|, >&, 2>...
            redirects = ">" in token and set(token) <= set("0123456789&>|")
            if redirects and index + 1 < len(tokens):
                target = tokens[index + 1]
                if _in_zone(target, current) or (mentions and _ambiguous(target, current)):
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

        cwd = payload.get("cwd")
        path = tool_input.get("file_path")
        if isinstance(path, str) and _protected(path, cwd):
            print(
                f"BLOCKED: {path} is protected. Agents may not write secrets, keys, "
                "or zones/verified/ -- that zone records what the gate actually ran, "
                "so a hand-written entry is a forged result. Write your claim to "
                "zones/claimed/ and run ./scripts/verify.sh instead.",
                file=sys.stderr,
            )
            return DENY

        command = tool_input.get("command")
        if isinstance(command, str) and _writes_to_verified_zone(
            command, cwd if isinstance(cwd, str) else None
        ):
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
