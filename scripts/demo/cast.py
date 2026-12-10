#!/usr/bin/env python3
"""Record a real terminal session as timed events, for the video's terminal scenes.

    cast.py --out nat.json --title "Behind a NAT" --caption "..." -- python scene.py

It runs the command, reads its output as it arrives and stores each chunk with the
time it arrived, the way `asciinema rec` does. `player.html` replays the chunks
with the same timing, so streamed tokens appear at the speed the model produced
them. Only idle gaps longer than `--idle-limit` seconds are shortened, as
`asciinema --idle-time-limit` does; the player says so on screen.

A line that starts with the byte 0x1E is a command the scene is about to run. The
player types it at a prompt instead of printing it, so the viewer sees the exact
command whose output follows.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

COMMAND_MARK = "\x1e"


def record(argv: list[str], env: dict[str, str]) -> tuple[list[list[object]], int]:
    """Run argv; its output as [seconds, kind, text] events, and its exit code."""
    started = time.monotonic()
    process = subprocess.Popen(
        argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env, bufsize=0
    )
    assert process.stdout is not None
    events: list[list[object]] = []
    pending = ""
    while True:
        chunk = os.read(process.stdout.fileno(), 4096)
        if not chunk:
            break
        now = round(time.monotonic() - started, 3)
        pending += chunk.decode("utf-8", errors="replace")
        # Commands are whole lines; output is passed through as it comes.
        while COMMAND_MARK in pending:
            before, _, rest = pending.partition(COMMAND_MARK)
            if "\n" not in rest:
                break
            command, _, after = rest.partition("\n")
            if before:
                events.append([now, "o", before])
            events.append([now, "c", command])
            pending = after
        if pending and COMMAND_MARK not in pending:
            events.append([now, "o", pending])
            pending = ""
    if pending:
        events.append([round(time.monotonic() - started, 3), "o", pending])
    return events, process.wait()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--title", required=True)
    parser.add_argument("--caption", default="")
    parser.add_argument("--idle-limit", type=float, default=1.2)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        parser.error("no command to record")

    env = {**os.environ, "PYTHONUNBUFFERED": "1"}
    events, code = record(command, env)
    args.out.write_text(
        json.dumps(
            {
                "title": args.title,
                "caption": args.caption,
                "idle_limit": args.idle_limit,
                "exit_code": code,
                "events": events,
            },
            indent=1,
        ),
        encoding="utf-8",
    )
    print(f"{args.out}: {len(events)} events, exit {code}", file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
