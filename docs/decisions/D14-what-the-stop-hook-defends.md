# D14 — What does the Stop hook defend against?

*2026-11-11. Written after the independent verifier's fourth FAIL on
`.claude/hooks/require-proof-stop.py`. This was the last round of spoof fixes.*

## Question

Each verifier pass found another way to make the Stop hook read a dirty tree as
clean. There was a fake `git` on PATH, `status.showUntrackedFiles=no` in
`.git/config`, an fsmonitor that answered "nothing changed", and an entry in
`.git/info/exclude`. Each fix invited the next one. Nobody had written down what the
hook is for, so nobody could say when it was done.

The worker that hit these spoofs also edited `.claude/hooks/` directly, and nothing
stopped it. Any agent that can write `.git/config` or put something first on PATH
can also rewrite the hook. So no amount of hardening turns the hook into a boundary
against a hostile agent.

## Decision

**The Stop hook is a guard against honest mistakes. It is not a security
boundary.** Its job is to stop an honest or lazy session from ending on code that
the gate has not passed.

It defends against:

- **An honest or lazy agent** ending a session on code that `./scripts/verify.sh`
  has not passed, or writing "should pass" in place of running the gate.
- **A stale bundle**: a PASS recorded for a tree that has changed since. The hook
  recomputes the fingerprint itself and does not trust the bundle's copy.
- **Accidental environment differences** between the gate and the hook: a different
  `HOME` or global git config, a different `git` first on PATH, `GIT_*` variables,
  a different cwd, or local excludes. None of these may change what "dirty" means.

It does **not** defend against an agent that edits:

- `.git/` internals (index, config, hooks, objects),
- the hooks themselves, `scripts/state_fingerprint.py`, or `scripts/verify.sh`,
- `.claude/settings.json` or its local overrides.

An agent willing to do any of those is out of scope. Anyone hardening the hook
against that kind of agent should stop: the next spoof will just edit the hook.

**The hard backstops** are:

1. **CI on a fresh clone.** It runs the same `scripts/verify.sh` with no local
   `.git` state, no local excludes and no local hooks.
2. **The independent verifier.** It runs read-only in its own worktree and runs its
   own checks.
3. **Git history.** An edit to a hook, a test or the gate shows up in the diff.
4. **Human review** of that diff.

### Spoofs tested

Each one is pinned in `tests/test_stop_hook_fails_closed.py` or
`tests/test_state_fingerprint_sees_every_change.py`:

- `GIT_DIR`, `GIT_WORK_TREE` (a clean decoy), `GIT_CEILING_DIRECTORIES`,
  `GIT_INDEX_FILE` and `GIT_EXTERNAL_DIFF` in the caller's environment
- a cwd outside the repository, `.git` moved aside, and a mismatched
  `CLAUDE_PROJECT_DIR`
- a hung git, a failing git, a missing git, and a deadline spent across many calls
- a fake `git` first on PATH (git now comes only from fixed system directories)
- `status.showUntrackedFiles=no` in `.git/config`
- a hostile `~/.gitconfig` or `~/.config/git/ignore` under `HOME`
- `core.fsmonitor` pointing at a program that claims nothing changed
- `assume-unchanged` and `skip-worktree` on a modified tracked file
- a new file hidden by `.git/info/exclude` or `core.excludesFile`
- external diff drivers (`GIT_EXTERNAL_DIFF`, `diff.external`, a `.gitattributes`
  driver's `command`) and a `.gitattributes` textconv filter; binary and `-diff`
  files; quoted names, symlinks, nested repositories, and unreadable files
- a fake `git` first on PATH answering for the commit and dirtiness that
  `scripts/verify.sh` records (both now come from `state_fingerprint.py --receipt`)

## What it costs

- **Other gaps remain open, by decision.** A clean filter or `core.worktree` set in
  `.git/config` can still mislead git. So can an untracked `.gitignore` that also
  ignores itself. So can a submodule: edits inside one show in `git diff` only as
  `-dirty`, so two different edits there share a fingerprint (M-1ae9f74338; this repo
  has no submodules). And a file already ignored by a `.gitignore` when the gate ran can
  change afterwards without moving the fingerprint; that is by design, because
  ignored files are not source. (Editing a tracked `.gitignore` is not a gap: the
  edit is in `git diff HEAD`.) All of these are edits to local state or to ignore
  rules. The backstops above catch them:
  a fresh clone has none of that local state, and a hidden file was never committed.
- **git must be in a known place.** That is `/usr/bin`, `/opt/homebrew/bin`,
  `/usr/local/bin`, or Git for Windows under `C:\Program Files\Git`. A git installed
  anywhere else, for example by nix or in a home directory, makes the hook block.
  That is deliberate: a git we cannot find is a check we cannot run.
- **Local excludes no longer hide files from the fingerprint.** Large local trees
  must be listed in a committed `.gitignore`. Kilo's worktrees were added to it,
  because without that entry every Stop hashed them (M-9060e5ce8c). So were the
  harness's subagent worktrees under `.claude/worktrees/`, for the same reason.
- **A file marked `assume-unchanged` or `skip-worktree` always counts as a change**,
  even when it is unmodified. It is hashed from disk on every run.
- **The protected-path hook has the same scope.** `block-protected-paths.py`
  resolves `//`, `/./` and `..`, follows `cd` within a command and the caller's
  `cwd`, matches case-insensitively and expands globs (M-179969a1da). In a command
  that mentions `verified`, a path it cannot resolve (`$VAR`, `~`, a brace, a `cd`
  it could not follow) is denied. It does not evaluate variables in a command that
  never says `verified`, symlinks created by the same command, or a program that
  writes the zone from its own code. Those need intent, and the backstops catch them.

## What changes in the code

- `scripts/state_fingerprint.py` now does the following:
  - `git_executable()` resolves git from `TRUSTED_GIT_DIRS` only, and raises
    `GitError` if none is found.
  - Every git call runs with system and global config off, `HOME` and
    `XDG_CONFIG_HOME` pointed at an empty temporary directory, and
    `-c status.showUntrackedFiles=all -c core.fsmonitor=false -c core.untrackedCache=false`.
  - Untracked files are listed with `--exclude-per-directory=.gitignore`, so
    `.git/info/exclude` and `core.excludesFile` have no effect.
  - Files flagged `assume-unchanged` or `skip-worktree` are hashed from disk.
  - `CLEAN_FINGERPRINT` is the fingerprint of a tree with nothing to hash.
- `.claude/hooks/require-proof-stop.py` no longer runs `git status`. A tree is dirty
  when its fingerprint differs from `CLEAN_FINGERPRINT`, so the hook and the gate
  share one definition of "changed".
- `scripts/verify.sh` runs no git of its own. It takes `commit`, `state_fingerprint`
  and `working_tree_dirty` from one `state_fingerprint.py --receipt` call, so the
  bundle's every git answer comes from the trusted git.
- The spoof list above is pinned by tests. **Stop iterating here.** A new spoof that
  needs write access to `.git/`, the hooks or the settings goes in "What it costs",
  not into another round of hardening.
