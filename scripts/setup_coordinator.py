#!/usr/bin/env python3
"""Configure a Scheduler (the coordinator) so that one command starts it.

Run once, on the machine that will coordinate:

    .venv/bin/python scripts/setup_coordinator.py

It generates what a Scheduler refuses to run usefully without -- the fleet token
hosts are admitted with, the operator token that guards the dashboard reads,
eviction and credential issuance, and the RS256 keypair requester credentials are
signed with -- and writes them to `packages/scheduler/.env`, which the Scheduler
reads when started from that directory. Then it prints the commands for the next
three things an operator does: start it, add a host, issue a developer credential.

It never overwrites. The tokens it wrote are held by every admitted host and every
issued credential depends on the key, so a second run that regenerated them would
strand the fleet. To start over, delete the file yourself.

It also gives the operator's dashboard what it needs to read this Scheduler: the
address and the two tokens, in `packages/website/.env.local`. A file already there
(install.sh writes one for a host on the same machine) keeps every line it has and
gains only the settings it lacks.

It prints no secret. The tokens are in the files it names, mode 0600.

See specs/coordinator-first-run.md.
"""

from __future__ import annotations

import argparse
import os
import secrets
import sys
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DIR = ROOT / "packages" / "scheduler"
DEFAULT_WEBSITE_DIR = ROOT / "packages" / "website"
# The same files scripts/mint_token.py signs with, so a credential minted there
# verifies against the Scheduler configured here.
DEFAULT_KEY_DIR = ROOT / ".secrets"
PRIVATE_KEY_NAME = "jwt_private_key.pem"
PUBLIC_KEY_NAME = "jwt_public_key.pem"


def write_private(path: Path, data: bytes) -> None:
    """Create `path` at mode 0600 from its first byte; refuse if it already exists."""
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(data)


def ensure_keypair(key_dir: Path) -> tuple[Path, Path, bool]:
    """(private, public, created). Reuses an existing pair; never replaces one."""
    private, public = key_dir / PRIVATE_KEY_NAME, key_dir / PUBLIC_KEY_NAME
    if private.exists() and public.exists():
        return private, public, False
    if private.exists() or public.exists():
        present = private if private.exists() else public
        raise SystemExit(
            f"{key_dir} holds {present.name} but not its other half. "
            "Remove it, or restore the missing file, then run this again."
        )
    key_dir.mkdir(parents=True, exist_ok=True)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    write_private(
        private,
        key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        ),
    )
    public.write_bytes(
        key.public_key().public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
    )
    return private, public, True


def existing_keys(path: Path) -> set[str]:
    """The setting names an env file already assigns."""
    keys = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            keys.add(stripped.split("=", 1)[0].strip())
    return keys


def configure_dashboard(website_dir: Path, settings: dict[str, str], source: Path) -> list[str]:
    """Put `settings` in the website's `.env.local`. Returns lines to print; no values.

    Additive only. install.sh writes this file for a host on the same machine, with
    the node's credential in it, so a line already there is never changed or
    repeated: a second `SCHEDULER_URL=` would win or lose by parse order. A setting
    that is already present is left as it is and named, because the dashboard is
    then reading something other than what this run generated.
    """
    target = website_dir / ".env.local"
    if not website_dir.is_dir():
        return [f"Dashboard not configured: {website_dir} is not a directory."]

    if not target.exists():
        body = "# Written by scripts/setup_coordinator.py. Holds secrets: keep it mode 600.\n"
        body += "".join(f"{key}={value}\n" for key, value in settings.items())
        write_private(target, body.encode("utf-8"))
        return [f"Dashboard configured: {target} (mode 600)."]

    present = existing_keys(target)
    missing = {key: value for key, value in settings.items() if key not in present}
    kept = [key for key in settings if key in present]
    if missing:
        current = target.read_text(encoding="utf-8")
        addition = "" if current.endswith("\n") or not current else "\n"
        addition += "# Added by scripts/setup_coordinator.py.\n"
        addition += "".join(f"{key}={value}\n" for key, value in missing.items())
        # It is about to hold the operator token, whatever mode it had.
        target.chmod(0o600)
        with target.open("a", encoding="utf-8") as handle:
            handle.write(addition)
    lines = [f"Dashboard: {target} already existed; added {', '.join(missing) or 'nothing'}."]
    if kept:
        lines.append(
            f"   Left as they were: {', '.join(kept)}. If the dashboard should read this\n"
            f"   Scheduler, make them match {source} by hand."
        )
    return lines


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--dir",
        type=Path,
        default=DEFAULT_DIR,
        help="directory the Scheduler will be started from; gets .env and the state file",
    )
    parser.add_argument(
        "--key-dir",
        type=Path,
        default=DEFAULT_KEY_DIR,
        help="where the JWT keypair lives (default: .secrets/, shared with mint_token.py)",
    )
    parser.add_argument(
        "--website-dir",
        type=Path,
        default=None,
        help=(
            "the website checkout whose .env.local the dashboard reads "
            "(default: packages/website, unless --dir is given)"
        ),
    )
    parser.add_argument("--no-website", action="store_true", help="do not configure the dashboard")
    parser.add_argument(
        "--scheduler-url",
        default="http://localhost:8000",
        help="the address the dashboard reaches this Scheduler at (default: %(default)s)",
    )
    args = parser.parse_args()

    directory: Path = args.dir.resolve()
    key_dir: Path = args.key_dir.resolve()
    env_file = directory / ".env"

    if env_file.exists():
        print(
            f"{env_file} already exists; nothing was changed.\n"
            "It holds the tokens your hosts were admitted with. To start over, stop the\n"
            "Scheduler and delete that file yourself -- every host then needs the new\n"
            "fleet token.",
            file=sys.stderr,
        )
        return 1

    directory.mkdir(parents=True, exist_ok=True)
    private, public, created = ensure_keypair(key_dir)

    settings = {
        "SCHEDULER_NETWORK_AUTH_TOKEN": secrets.token_hex(32),
        "SCHEDULER_OPERATOR_TOKEN": secrets.token_hex(32),
        "SCHEDULER_JWT_PUBLIC_KEY_PATH": str(public),
        "SCHEDULER_JWT_PRIVATE_KEY_PATH": str(private),
        # Absolute, so scripts/mint_invite.py finds the same file from any directory.
        "SCHEDULER_DATABASE_PATH": str(directory / "scheduler-state.db"),
    }
    body = "# Written by scripts/setup_coordinator.py. Holds secrets: keep it mode 600.\n"
    body += "".join(f"{key}={value}\n" for key, value in settings.items())
    write_private(env_file, body.encode("utf-8"))

    # A custom --dir is a custom layout: this checkout's website is not assumed to
    # belong to it, so it is configured only when asked for by path.
    website_dir: Path | None = args.website_dir
    if website_dir is None and directory == DEFAULT_DIR.resolve():
        website_dir = DEFAULT_WEBSITE_DIR
    if args.no_website:
        dashboard_notes = ["Dashboard not configured (--no-website)."]
    elif website_dir is None:
        dashboard_notes = [
            "Dashboard not configured: with --dir, pass --website-dir <path> to configure one."
        ]
    else:
        dashboard_notes = configure_dashboard(
            website_dir.resolve(),
            {
                "SCHEDULER_URL": args.scheduler_url,
                "SCHEDULER_NETWORK_AUTH_TOKEN": settings["SCHEDULER_NETWORK_AUTH_TOKEN"],
                "SCHEDULER_OPERATOR_TOKEN": settings["SCHEDULER_OPERATOR_TOKEN"],
            },
            env_file,
        )

    python = sys.executable
    key_note = "created" if created else "kept (already there)"
    print(f"Coordinator configured: {env_file} (mode 600). No secret is printed here.")
    print(f"Signing keypair {key_note}: {key_dir}")
    for note in dashboard_notes:
        print(note)
    print()
    print("1. Start it (binds 0.0.0.0:8000; nodes dial its Zenoh router on 7447):")
    print(f"     cd {directory} && {python} -m scheduler.main")
    print()
    print("2. Add a host. On the host's machine, with Ollama running and a model pulled:")
    print("     NETWORK_AUTH_TOKEN=<fleet token> ./install.sh \\")
    print("       --scheduler-url https://<this machine> \\")
    print("       --bootstrap-router tcp/<this machine>:7447 --start")
    print(f"   The fleet token is SCHEDULER_NETWORK_AUTH_TOKEN in {env_file}.")
    print("   Plain http:// is accepted only for localhost and private addresses (D12).")
    print()
    print("3. Issue a developer credential (prints a bearer token for /v1/chat/completions):")
    print(f"     {python} {ROOT / 'scripts' / 'mint_token.py'} --tenant <name> --hours 24")
    print()
    if website_dir is not None and not args.no_website:
        # server.mjs binds 127.0.0.1; its API refuses credentials off loopback (D18).
        print("4. Open the dashboard (binds 127.0.0.1 only; tunnel to reach it remotely, D18):")
        print(f"     cd {website_dir.resolve()} && npm ci && npm run build && npm start")
        print()
    print("docs/QUICKSTART.md walks all of it. Keep SCHEDULER_OPERATOR_TOKEN off every host.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
