"""Probe .claude/hooks/block-protected-paths.py segment splitting.

Read-only: every case is passed to the hook as a PreToolUse payload and we record
only the hook's verdict. Nothing here writes to a protected path.
"""

import json
import subprocess
import sys

HOOK = ".claude/hooks/block-protected-paths.py"
Z = "zones/verified/latest.verified.json"

CASES = [
    ("A  benign multi-line read (the case that just blocked me)", f"cd /tmp\ncat {Z}"),
    ("B  same read, single line", f"cat {Z}"),
    (
        "C  multi-line, first token read-only, real write later",
        f"cat README.md\npython3 -c \"open('{Z}','w')\"",
    ),
    ("D  that same write, alone", f"python3 -c \"open('{Z}','w')\""),
    ("E  multi-line, first token read-only, redirect write later", f"cat README.md\necho x > {Z}"),
    ("F  newline-separated read then unrelated write", f"cat {Z}\nrm -f /tmp/unrelated"),
]

for label, cmd in CASES:
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": cmd}})
    p = subprocess.run(
        [sys.executable, HOOK], input=payload, capture_output=True, text=True, check=False
    )
    verdict = "DENY " if p.returncode != 0 else "ALLOW"
    print(f"{verdict}  {label}")
