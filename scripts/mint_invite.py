#!/usr/bin/env python3
"""Issue, list and revoke node invite codes (decision D4).

An invite code is what a host presents at `POST /nodes/register`. Registration used
to be gated by the fleet-wide `SCHEDULER_NETWORK_AUTH_TOKEN` alone, which admits but
records nothing: "who vouched for this host" was unanswerable, and removing one host
meant rotating the secret for all of them.

    scripts/mint_invite.py --issue --label "alice's workstation"
    scripts/mint_invite.py --issue --label "the lab" --max-uses 4
    scripts/mint_invite.py --list
    scripts/mint_invite.py --revoke <code>

**The code is shown once.** Only its SHA-256 is stored, for the same reason a
password hash is: the database should not leak admission.

This talks to the store directly rather than to a running Scheduler, so it works
before the service is up and does not need an HTTP surface that could itself be
attacked. It therefore needs the same `SCHEDULER_DATABASE_PATH` the Scheduler uses.
"""

from __future__ import annotations

import argparse
import asyncio
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "packages/scheduler/src"))

from scheduler.core.config import get_settings
from scheduler.core.invites import InviteRegistry
from scheduler.persistence import SQLiteStore


def _made_by_a_scheduler(path: Path) -> bool:
    """True if `path` holds the schema_version row a Scheduler records on first start.

    Opened read-only, so a refused file is left exactly as it was: SQLiteStore would
    otherwise add its tables to any SQLite file it was pointed at.
    """
    try:
        with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as conn:
            row = conn.execute(
                "SELECT value FROM schema_meta WHERE key = 'schema_version'"
            ).fetchone()
    except sqlite3.Error:  # not SQLite, no schema_meta table, or unreadable
        return False
    return row is not None


async def _registry() -> InviteRegistry:
    settings = get_settings()
    if not settings.database_path:
        print(
            "SCHEDULER_DATABASE_PATH is empty, so invites cannot be persisted.\n"
            "An invite that does not survive a restart is not admission control.",
            file=sys.stderr,
        )
        raise SystemExit(1)
    # Resolved, and required to be a database a Scheduler made. The path is read from
    # this process's working directory and environment, which need not be the
    # Scheduler's, and SQLiteStore creates a missing file: a code written there was
    # never seen by any Scheduler, and the script said nothing (M-ba4bb20303). The
    # Scheduler creates its database on startup, so a missing file means this is not
    # the Scheduler's database. Existing is not enough: see _made_by_a_scheduler.
    path = Path(settings.database_path).expanduser().resolve()
    if not path.is_file():
        print(
            f"No Scheduler database at {path}.\n"
            "Run this with the SCHEDULER_DATABASE_PATH (and working directory, if the path "
            "is relative) the Scheduler uses, after it has started once.",
            file=sys.stderr,
        )
        raise SystemExit(1)
    if not _made_by_a_scheduler(path):
        print(
            f"{path} is not a Scheduler database (no schema_meta.schema_version row).\n"
            "Point SCHEDULER_DATABASE_PATH at the file the Scheduler uses.",
            file=sys.stderr,
        )
        raise SystemExit(1)
    print(f"Using Scheduler database {path}", file=sys.stderr)
    registry = InviteRegistry(store=SQLiteStore(path))
    await registry.load()
    return registry


async def _run(args: argparse.Namespace) -> int:
    registry = await _registry()

    if args.issue:
        code, invite = await registry.issue(label=args.label, max_uses=args.max_uses)
        print("Invite code (shown once -- only its hash is stored):\n")
        print(f"    {code}\n")
        print(f"  label:    {invite.label or '(none)'}")
        print(f"  max uses: {invite.max_uses}")
        print("\nThe host sets this in packages/node/.env:")
        print(f"    NODE_INVITE_CODE={code}")
        return 0

    if args.revoke is not None:
        changed = await registry.revoke(args.revoke)
        # Reports whether anything CHANGED, matching how ROADMAP 2.5 made eviction
        # report: "already revoked" and "revoked just now" are different facts.
        print("revoked" if changed else "no change -- unknown or already revoked")
        return 0 if changed else 1

    rows = registry.summary()
    if not rows:
        print("No invites issued. Registration is OPEN to anyone holding the fleet token.")
        return 0
    print(f"{'LABEL':30} {'USES':>8}  {'STATE':10}")
    for row in rows:
        state = "revoked" if row["revoked"] else ("usable" if row["usable"] else "spent")
        uses = f"{row['uses']}/{row['max_uses']}"
        print(f"{row['label'] or '(none)'!s:30} {uses:>8}  {state:10}")
    return 0


def main() -> int:
    """Parse arguments and dispatch."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    # One action per run: given --issue and --revoke together, the issue ran and the
    # revoke was silently dropped (M-06030fb85b).
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--issue", action="store_true", help="create a new invite code")
    action.add_argument("--revoke", metavar="CODE", help="stop future use of a code")
    action.add_argument("--list", action="store_true", help="show issued invites (default)")
    parser.add_argument("--label", default="", help="operator note: who this is for")
    parser.add_argument("--max-uses", type=int, default=1, help="nodes this code may admit")
    args = parser.parse_args()
    # `--revoke ""` (an empty shell variable) fell through to the listing and
    # exited 0, as if the revoke had been done (M-e55b6566c0).
    if args.revoke is not None and not args.revoke.strip():
        parser.error("--revoke needs a code")
    return asyncio.run(_run(args))


if __name__ == "__main__":
    sys.exit(main())
