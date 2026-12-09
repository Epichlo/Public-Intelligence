#!/usr/bin/env python3
"""The dashboard in a real browser (ROADMAP N2, decision D25).

Starts the walkthrough's real Scheduler, Node and stand-in Ollama, builds the
website, starts it with its real launcher (`server.mjs`) twice -- once on loopback,
once bound to 0.0.0.0 -- and drives both with a real Chromium through Playwright.

The browser half, `packages/website/e2e/browser-walkthrough.mjs`, reports what it
saw as one JSON object and decides nothing. Every verdict is made here, in
`judge`, so each one is shown failing on a broken page in
`tests/test_verify_browser.py` without a browser.

Exit 0 is a pass, 1 a failure, 3 "could not run" (no website dependencies, no
`node`, or neither Playwright's Chromium nor Chrome). The gate records 3 as
UNVERIFIED, never as a pass.

    .venv/bin/python scripts/verify_browser.py [--keep]
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from verify_walkthrough import (  # noqa: E402
    NODE_ID,
    SPOOF_MODEL,
    StepFailedError,
    Walkthrough,
    free_port,
    http,
    wait_for,
)

__all__ = ["NODE_ID", "SPOOF_MODEL", "StepFailedError"]

EXIT_CANNOT_RUN = 3
ROOT = Path(__file__).resolve().parents[1]
WEBSITE = ROOT / "packages" / "website"
BROWSER_SCRIPT = WEBSITE / "e2e" / "browser-walkthrough.mjs"

#: A signed token as it travels: three base64url parts, the first two JSON objects.
#: The browser half is handed this pattern's source and reports every response
#: that matches it; the playground's credential must never be one of them (D17).
JWT_SHAPE = re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")

#: F16's six string literals, which the page once showed as live status while
#: measuring nothing. The same patterns as `src/components/dashboard-page.test.tsx`,
#: applied here to the page after its effects ran, which that test cannot do.
UNMEASURED = (
    re.compile(r"VERIFIED"),
    re.compile(r"Dampener Active"),
    re.compile(r"ENABLED"),
    re.compile(r"SharedMem"),
    re.compile(r"Sliding Window"),
    re.compile(r"Isolation: Active"),
)

#: The one /api path remote mode serves (`REMOTE_SAFE_API_PATHS` in
#: `src/lib/dashboard-exposure.mjs`): it forwards a caller's own JWT and never the
#: dashboard's credential, so it answers 401 without one rather than 403.
REMOTE_SAFE_PATH = "/api/chat/completions"

#: What a log panel shows when it fed a non-JSON body to a JSON parser (F19).
PARSER_ERROR = re.compile(r"Unexpected token|SyntaxError|is not valid JSON")

SECTIONS = (
    "dashboard",
    "playground",
    "contribution",
    "control",
    "logs",
    "page_errors",
    "scan",
    "remote",
)


# -- the verdict -------------------------------------------------------------------


def judge(observed: dict[str, Any]) -> list[str]:
    """Every way `observed` falls short of a working dashboard; empty when none."""
    if "error" in observed:
        return [f"the browser half failed before it finished: {observed['error']}"]
    missing = [name for name in SECTIONS if name not in observed]
    if missing:
        return [f"the browser half reported no {', '.join(missing)} section"]
    problems: list[str] = []
    problems += _judge_dashboard(observed["dashboard"])
    problems += _judge_playground(observed["playground"])
    problems += _judge_scan(observed["scan"])
    problems += _judge_contribution(
        observed["dashboard"].get("requests_before"),
        observed["contribution"].get("requests_after"),
    )
    problems += _judge_control(observed["control"])
    problems += _judge_logs(observed["logs"], observed["page_errors"])
    problems += _judge_remote(observed["remote"])
    return problems


def _judge_dashboard(seen: dict[str, Any]) -> list[str]:
    problems = []
    if seen.get("node_id") != NODE_ID:
        problems.append(
            f"the dashboard's Node ID is {seen.get('node_id')!r}, not the running node's "
            f"{NODE_ID!r}: the telemetry poll did not show the real node"
        )
    if seen.get("badge") != "ACTIVE RUNTIME":
        problems.append(
            f"the runtime badge says {seen.get('badge')!r}, not 'ACTIVE RUNTIME', "
            "for a node that is running"
        )
    text = seen.get("text") or ""
    for pattern in UNMEASURED:
        found = pattern.search(text)
        if found:
            problems.append(
                f"the live dashboard shows {found.group(0)!r}, an unmeasured literal (F16)"
            )
    return problems


def _judge_playground(seen: dict[str, Any]) -> list[str]:
    problems = []
    if SPOOF_MODEL not in (seen.get("models") or []):
        problems.append(f"the playground's model list {seen.get('models')!r} lacks {SPOOF_MODEL!r}")
    reply = seen.get("reply") or ""
    if not reply.startswith(f"[spoof-ollama:{SPOOF_MODEL}:"):
        problems.append(f"the playground's reply is not the stand-in's: {reply[:120]!r}")
    if seen.get("error"):
        problems.append(f"the playground showed an error: {seen['error'][:200]!r}")
    return problems


def _judge_scan(seen: dict[str, Any]) -> list[str]:
    problems = []
    if not seen.get("responses"):
        problems.append("no response was scanned for secrets, so their absence proves nothing")
    # A polled route repeats a leak on every poll; one line per route and secret.
    for needle, url in dict.fromkeys(
        (leak.get("needle"), leak.get("url")) for leak in seen.get("leaks") or []
    ):
        problems.append(f"the browser received the {needle} from {url}")
    return problems


def _judge_contribution(before: Any, after: Any) -> list[str]:
    if before == 0 and after == 1:
        return []
    return [
        f"Contributed went from {before!r} to {after!r} requests, not 0 to 1 without a "
        "reload: the panel's refresh did not show the request (F11)"
    ]


def _judge_control(seen: dict[str, Any]) -> list[str]:
    problems = []
    if seen.get("error"):
        problems.append(f"start/stop showed an error: {seen['error'][:200]!r}")
    if seen.get("stopped_badge") != "STOPPED" or seen.get("stopped_node_running") is not False:
        problems.append(
            "start/stop: after 'Stop Host Node' the badge said "
            f"{seen.get('stopped_badge')!r} and the node said running="
            f"{seen.get('stopped_node_running')!r}; both must say stopped"
        )
    if (
        seen.get("started_badge") != "ACTIVE RUNTIME"
        or seen.get("started_node_running") is not True
    ):
        problems.append(
            "start/stop: after 'Start Host Node' the badge said "
            f"{seen.get('started_badge')!r} and the node said running="
            f"{seen.get('started_node_running')!r}; both must say running"
        )
    return problems


def _judge_logs(seen: dict[str, Any], page_errors: list[str]) -> list[str]:
    problems = []
    if not seen.get("connected"):
        problems.append("the log viewer's stream never connected")
    text = seen.get("text") or ""
    found = PARSER_ERROR.search(text)
    if found:
        problems.append(f"the log panel shows a parser error: {found.group(0)!r}")
    for pattern in UNMEASURED:
        late = pattern.search(text)
        if late:
            problems.append(
                f"after every effect ran the page shows {late.group(0)!r}, an unmeasured "
                "literal (F16)"
            )
    for error in page_errors:
        problems.append(f"an uncaught exception on the page: {error[:200]}")
    return problems


def _judge_remote(seen: dict[str, Any]) -> list[str]:
    problems = []
    if seen.get("reply"):
        problems.append(f"remote mode answered the playground: {seen['reply'][:120]!r}")
    shown = seen.get("error") or ""
    if not shown:
        problems.append("remote mode's playground showed no refusal")
    elif "refused" not in shown.lower():
        problems.append(
            f"remote mode's playground did not say it was refused: {shown[:160]!r}; a "
            "deliberate refusal shown as an outage sends the visitor to the wrong fix"
        )
    if seen.get("node_id"):
        problems.append(f"remote mode's dashboard showed the node {seen['node_id']!r}")
    # A 5xx would be a broken Scheduler, which also shows no reply; only a 4xx is
    # the launcher declining to spend a credential (D17, D18).
    chat = seen.get("chat_status")
    if not isinstance(chat, int) or not 400 <= chat < 500:
        problems.append(f"remote mode's chat answered {chat!r}, not a 4xx refusal")
    api = seen.get("api") or []
    if not api:
        problems.append("remote mode: the browser made no /api request, so nothing was refused")
    for entry in api:
        path, status = entry.get("path"), entry.get("status")
        if path != REMOTE_SAFE_PATH and status != 403:
            problems.append(f"remote mode: {path} answered {status}, not 403 (D18)")
    return problems


# -- could it run --------------------------------------------------------------------


def missing_dependencies(website: Path) -> str | None:
    """Why the website cannot be built and driven here, or None."""
    for package in ("next", "playwright-core"):
        if not (website / "node_modules" / package).is_dir():
            return f"packages/website/node_modules/{package} is absent (run: npm ci)"
    return None


def report_cannot_run(reason: str) -> int:
    print(f"CANNOT RUN: {reason}")
    print("BROWSER: UNVERIFIED")
    return EXIT_CANNOT_RUN


# -- the processes -------------------------------------------------------------------


class BrowserWalkthrough(Walkthrough):
    """The walkthrough's processes, plus the website built and launched twice."""

    def __init__(self, workdir: Path) -> None:
        super().__init__(workdir, None, SPOOF_MODEL)
        self.local_port = free_port()
        self.remote_port = free_port()

    def build_website(self) -> str:
        log = self.workdir / "next-build.log"
        env = {k: v for k, v in os.environ.items() if k != "NODE_ENV"}
        with log.open("wb") as out:
            result = subprocess.run(
                ["node", "node_modules/next/dist/bin/next", "build"],
                cwd=WEBSITE,
                env=env,
                stdout=out,
                stderr=subprocess.STDOUT,
                timeout=900,
                check=False,
            )
        if result.returncode != 0:
            tail = log.read_text(errors="replace")[-2000:]
            raise StepFailedError(f"next build exited {result.returncode}:\n{tail}")
        return "built from this tree"

    def start_dashboard(self, name: str, host: str, port: int) -> str:
        log = (self.workdir / f"{name}.log").open("ab")
        base = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith(("SCHEDULER_", "NODE_", "DASHBOARD_"))
        }
        self.processes[name] = subprocess.Popen(
            ["node", "server.mjs", "--hostname", host, "--port", str(port)],
            cwd=WEBSITE,
            env={
                **base,
                "NODE_ENV": "production",
                "SCHEDULER_URL": self.scheduler_url,
                "NODE_URL": self.node_url,
                "SCHEDULER_NETWORK_AUTH_TOKEN": self.fleet_token,
                "SCHEDULER_OPERATOR_TOKEN": self.operator_token,
                "NODE_AUTH_TOKEN": self.node_credential,
            },
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        url = f"http://127.0.0.1:{port}"

        def serving() -> bool:
            self._alive(name)
            return http("GET", f"{url}/", timeout=5)[0] == 200

        wait_for(f"the dashboard ({name}) to serve", serving, timeout=90)
        return url

    def drive(self, local_url: str, remote_url: str) -> tuple[int, dict[str, Any] | str]:
        """Run the browser half; its exit code and its report (or its last words)."""
        brief = {
            "local": local_url,
            "remote": remote_url,
            "node_url": self.node_url,
            "node_token": self.node_credential,
            "model": SPOOF_MODEL,
            "jwt_shape": JWT_SHAPE.pattern,
            "needles": {
                "fleet token": self.fleet_token,
                "operator token": self.operator_token,
                "node's control token": self.node_credential,
            },
        }
        log = self.workdir / "browser.log"
        with log.open("wb") as err:
            result = subprocess.run(
                ["node", str(BROWSER_SCRIPT)],
                cwd=WEBSITE,
                input=json.dumps(brief).encode(),
                stdout=subprocess.PIPE,
                stderr=err,
                timeout=600,
                check=False,
            )
        out = result.stdout.decode(errors="replace").strip()
        last = out.splitlines()[-1] if out else ""
        try:
            return result.returncode, json.loads(last)
        except json.JSONDecodeError:
            stderr_tail = log.read_text(errors="replace")[-1500:]
            return result.returncode, f"{out[-800:]}\n{stderr_tail}".strip()


def _raise_on_term(signum: int, _frame: Any) -> None:
    raise SystemExit(128 + signum)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--keep", action="store_true", help="keep the scratch directory and logs")
    args = parser.parse_args(argv)

    if shutil.which("node") is None:
        return report_cannot_run("no `node` on PATH")
    problem = missing_dependencies(WEBSITE)
    if problem is not None:
        return report_cannot_run(problem)

    signal.signal(signal.SIGTERM, _raise_on_term)
    workdir = Path(tempfile.mkdtemp(prefix="pi-browser-"))
    print(f"The dashboard in a real browser. Scratch: {workdir}", flush=True)
    walk = BrowserWalkthrough(workdir)
    failed = False
    code = 0
    try:
        walk.make_signing_key()
        walk.start_spoof_ollama()
        walk.start_scheduler()
        walk.start_node()
        print(f"PASS  setup\n      {walk.step_2_registers_with_real_hardware()}", flush=True)
        print(f"PASS  next build\n      {walk.build_website()}", flush=True)
        local = walk.start_dashboard("dashboard-local", "127.0.0.1", walk.local_port)
        remote = walk.start_dashboard("dashboard-remote", "0.0.0.0", walk.remote_port)
        print(f"PASS  launch\n      loopback {local}; remote mode {remote}", flush=True)
        code, report = walk.drive(local, remote)
        if code == EXIT_CANNOT_RUN and isinstance(report, dict) and "cannot_run" in report:
            return report_cannot_run(str(report["cannot_run"]))
        if not isinstance(report, dict):
            failed = True
            print(f"FAIL  browser: no report (exit {code})\n      {report}")
        else:
            print(f"      browser: {report.get('browser')}")
            problems = judge(report)
            for line in problems:
                print(f"FAIL  {line}")
            failed = bool(problems) or code != 0
            if code != 0 and not problems:
                print(f"FAIL  the browser half exited {code}")
            if not failed:
                print(
                    "PASS  telemetry poll, playground, Contributed refresh, start/stop, "
                    "log stream, no secret in the browser, remote mode refuses"
                )
            if failed or args.keep:
                (workdir / "observed.json").write_text(json.dumps(report, indent=2))
    except StepFailedError as error:
        failed = True
        print(f"FAIL  {error}")
    finally:
        walk.stop_all()
        if failed or args.keep:
            print(f"Logs kept in {workdir}")
        else:
            shutil.rmtree(workdir, ignore_errors=True)

    print("NOT PROVEN HERE: layout, Firefox/WebKit, real sandbox logs, a LAN browser (D25).")
    print("BROWSER: FAIL" if failed else "BROWSER: PASS")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
