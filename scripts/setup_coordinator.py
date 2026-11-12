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

It prints no secret. The tokens are in the file it names, mode 0600.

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

    python = sys.executable
    key_note = "created" if created else "kept (already there)"
    print(f"Coordinator configured: {env_file} (mode 600). No secret is printed here.")
    print(f"Signing keypair {key_note}: {key_dir}")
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
    print("docs/QUICKSTART.md walks all of it. Keep SCHEDULER_OPERATOR_TOKEN off every host.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
