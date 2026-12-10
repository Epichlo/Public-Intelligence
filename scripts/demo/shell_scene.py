#!/usr/bin/env python3
"""Run a list of shell commands against the demo stack, for a recorded terminal scene.

    shell_scene.py --state stack.json sdk

Each command is announced with the 0x1E marker (`cast.py` turns that into a typed
prompt) and then run, for real, by bash, in a directory holding `pi.env`: the
gateway's address and a requester key from the stack's state, plus two small shell
functions named in the scene. What the viewer sees typed is what ran.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

MARK = "\x1e"

HELLO_PY = """\
from openai import OpenAI

# The stock OpenAI client. Only the base URL is Public Intelligence.
client = OpenAI()  # reads OPENAI_BASE_URL and OPENAI_API_KEY

stream = client.chat.completions.create(
    model="llama3.2:1b",
    messages=[{"role": "user", "content": "Explain a GPU to a 10-year-old in two sentences."}],
    stream=True,
)
for chunk in stream:
    print(chunk.choices[0].delta.content or "", end="", flush=True)
print()
"""

SCENES: dict[str, list[str]] = {
    "sdk": [
        "source pi.env   # OPENAI_BASE_URL=$PI_GATEWAY/v1, plus a requester key",
        'curl -s "$OPENAI_BASE_URL/models" -H "Authorization: Bearer $OPENAI_API_KEY" '
        "| jq -c '[.data[].id]'",
        "cat hello.py",
        "python hello.py",
    ],
    "restart": [
        "source pi.env",
        "admin_get /nodes/demo-host/usage | jq '{node_id, requests: .totals.requests, credits_contributed}'",
        "restart_scheduler   # stop the process; start it again on the same SQLite file",
        "admin_get /nodes/demo-host | jq -c '{node_id, reachability, available_models}'",
        "admin_get /nodes/demo-host/usage | jq '{node_id, requests: .totals.requests, credits_contributed}'",
        'curl -sN "$OPENAI_BASE_URL/chat/completions" -H "Authorization: Bearer $OPENAI_API_KEY" '
        "-H 'Content-Type: application/json' "
        '-d \'{"model":"llama3.2:1b","max_tokens":40,'
        '"messages":[{"role":"user","content":"Say hello in five words."}]}\' '
        "| jq -r '.choices[0].message.content'",
    ],
}

PI_ENV = """\
export PI_GATEWAY={scheduler_url}
export OPENAI_BASE_URL=$PI_GATEWAY/v1
export OPENAI_API_KEY={requester_token}
unset HTTP_PROXY HTTPS_PROXY ALL_PROXY http_proxy https_proxy all_proxy
admin_get() {{
  curl -s "$PI_GATEWAY$1" -H "X-Network-Auth-Token: {fleet_token}" \\
    -H "X-Operator-Token: {operator_token}"
}}
restart_scheduler() {{
  local old
  old=$(pgrep -f "scheduler.main .*--port {scheduler_port}( |$)" | head -1)
  kill -USR1 {stack_pid}
  while kill -0 "$old" 2>/dev/null; do sleep 0.1; done
  echo "Scheduler (pid $old) stopped"
  until curl -sf "$PI_GATEWAY/health" >/dev/null; do sleep 0.2; done
  echo "Scheduler (pid $(pgrep -f "scheduler.main .*--port {scheduler_port}( |$)" | head -1)) \
answering /health"
  until admin_get /nodes/demo-host | grep -q '"reachability":"mesh"'; do sleep 0.2; done
  echo "demo-host reconnected over the mesh"
}}
"""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("scene", choices=sorted(SCENES))
    args = parser.parse_args(argv)
    state = json.loads(args.state.read_text(encoding="utf-8"))

    workdir = Path(tempfile.mkdtemp(prefix="pi-scene-"))
    env_file = workdir / "pi.env"
    env_file.write_text(
        PI_ENV.format(scheduler_port=state["scheduler_url"].rsplit(":", 1)[1], **state),
        encoding="utf-8",
    )
    os.chmod(env_file, 0o600)
    (workdir / "hello.py").write_text(HELLO_PY, encoding="utf-8")

    venv_bin = Path(sys.executable).parent
    env = {k: v for k, v in os.environ.items() if not k.lower().endswith("_proxy")}
    env["PATH"] = f"{venv_bin}:{env['PATH']}"
    env["PYTHONUNBUFFERED"] = "1"
    shell = subprocess.Popen(
        ["bash", "--noprofile", "--norc"],
        cwd=workdir,
        env=env,
        stdin=subprocess.PIPE,
        text=True,
    )
    assert shell.stdin is not None
    done = workdir / "done"
    for index, command in enumerate(SCENES[args.scene]):
        sys.stdout.write(f"{MARK}{command}\n")
        sys.stdout.flush()
        # Run it in the same shell, so `source` carries; wait for it to finish.
        shell.stdin.write(f"{command}\necho $? > {done}.{index}\n")
        shell.stdin.flush()
        while not (workdir / f"done.{index}").exists():
            time.sleep(0.05)
        code = (workdir / f"done.{index}").read_text().strip()
        if code != "0":
            print(f"scene command failed ({code}): {command}", file=sys.stderr)
            shell.stdin.close()
            shell.wait()
            return 1
        time.sleep(1.4)
    shell.stdin.close()
    shell.wait()
    return 0


if __name__ == "__main__":
    sys.exit(main())
