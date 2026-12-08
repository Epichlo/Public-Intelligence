#!/usr/bin/env python3
"""Generate the RS256 keypair and mint tenant JWTs for the Scheduler gateway.

The Scheduler verifies bearer tokens with `jwt.decode(..., algorithms=["RS256"])`
against the public key in `app.state.jwt_public_key`, falling back to the
`JWT_PUBLIC_KEY` environment variable. This script produces a matching keypair
and signs tokens with the private half.

Replaces the removed `dev_*` bypass -- see specs/remove-dev-token-bypass.md.

Generate a keypair (once):

    python3 scripts/mint_token.py --generate-keypair

Mint a token for a tenant:

    python3 scripts/mint_token.py --tenant tenant-a --hours 24

Deploy: set JWT_PUBLIC_KEY on the Scheduler to the contents of the public key
file. Keep the private key off the server -- it only signs tokens.

Rotate (docs/OPERATING.md): the secondary slot holds the INCOMING key.

    python3 scripts/mint_token.py --generate-keypair --kid secondary
    # deploy it as SCHEDULER_JWT_PUBLIC_KEY_SECONDARY, then sign new tokens with:
    python3 scripts/mint_token.py --kid secondary --tenant tenant-a
    # once the last old token has expired, promote: move the secondary pair over
    # the primary files and the key into SCHEDULER_JWT_PUBLIC_KEY; clear _SECONDARY.
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

# The gateway refuses a token without exactly these claims (audit finding
# M-508fa74716). Imported, not copied: two definitions would drift silently.
from scheduler.api.ingress import JWT_AUDIENCE, JWT_ISSUER

ROOT = Path(__file__).resolve().parent.parent
KEY_DIR = ROOT / ".secrets"
PRIVATE_KEY = KEY_DIR / "jwt_private_key.pem"
PUBLIC_KEY = KEY_DIR / "jwt_public_key.pem"


def _write_private(path: Path, data: bytes) -> None:
    """Write `data` to `path` as a file that is 0600 from its first byte.

    `write_bytes` then `chmod` left the key at the umask's mode (commonly 0644) in
    between, and a --force rotation kept an existing file's mode (M-634d528c2a). A
    fresh O_EXCL file at 0600 is renamed over the old one instead.
    """
    staging = path.with_name(path.name + ".new")
    staging.unlink(missing_ok=True)
    fd = os.open(staging, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)
    os.replace(staging, path)


def key_pair(kid: str) -> tuple[Path, Path]:
    """(private, public) key files for `kid`.

    One file pair per kid, so a rotation can hold the old key and the new one at the
    same time. With a single pair, `--generate-keypair --force` replaced the only key,
    and `--kid secondary` changed a header label while signing with the primary key
    (M-0fa818d3f4, M-fa45a6f4a2).
    """
    if kid == "primary":
        return PRIVATE_KEY, PUBLIC_KEY
    if kid == "secondary":
        return KEY_DIR / "jwt_private_key_secondary.pem", KEY_DIR / "jwt_public_key_secondary.pem"
    raise ValueError(f"unknown kid {kid!r}")


def generate_keypair(force: bool = False, kid: str = "primary") -> None:
    """Create a 2048-bit RSA keypair for RS256 token signing under `kid`."""
    private_path, public_path = key_pair(kid)
    if private_path.exists() and not force:
        print(
            f"Refusing to overwrite existing key at {private_path.relative_to(ROOT)}.\n"
            "Re-run with --force if you really mean to rotate (this invalidates "
            "every token already issued).",
            file=sys.stderr,
        )
        raise SystemExit(1)

    KEY_DIR.mkdir(parents=True, exist_ok=True)

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    _write_private(
        private_path,
        key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        ),
    )

    public_pem = key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    public_path.write_bytes(public_pem)
    public_path.chmod(0o644)

    suffix = "" if kid == "primary" else "_SECONDARY"
    print(f"Private key -> {private_path.relative_to(ROOT)} (mode 600, keep secret)")
    print(f"Public key  -> {public_path.relative_to(ROOT)}")
    print(f"\nSet this as SCHEDULER_JWT_PUBLIC_KEY{suffix} on the Scheduler:\n")
    print(public_pem.decode("utf-8"))


def mint(tenant: str, subject: str, hours: int, kid: str = "primary") -> str:
    """Sign an RS256 JWT carrying the tenant claim the gateway requires, with `kid`'s key."""
    private_path, _ = key_pair(kid)
    if not private_path.exists():
        flag = "" if kid == "primary" else f" --kid {kid}"
        print(
            f"No private key at {private_path.relative_to(ROOT)}.\n"
            f"Run: python3 scripts/mint_token.py --generate-keypair{flag}",
            file=sys.stderr,
        )
        raise SystemExit(1)

    private_key = serialization.load_pem_private_key(private_path.read_bytes(), password=None)

    now = datetime.now(UTC)
    return jwt.encode(
        {
            "sub": subject,
            "tenant_id": tenant,  # required -- gateway 401s without it
            "iss": JWT_ISSUER,
            "aud": JWT_AUDIENCE,
            "iat": now,
            "exp": now + timedelta(hours=hours),
        },
        private_key,  # type: ignore[arg-type]
        algorithm="RS256",
        # `kid` tells the Scheduler which of its two active keys to try first
        # (ROADMAP C4). During a rotation the incoming key is "secondary": mint under
        # it while the outgoing primary still verifies old tokens, then promote it to
        # primary once they have expired. It is a HINT only:
        # the gateway verifies the signature against every active key regardless, so
        # a wrong or unknown kid costs a little work and grants nothing.
        headers={"kid": kid},
    )


def main() -> int:
    """Parse arguments and dispatch."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--generate-keypair", action="store_true", help="create a new RS256 keypair"
    )
    parser.add_argument("--force", action="store_true", help="overwrite an existing keypair")
    parser.add_argument("--tenant", default="tenant-a", help="tenant_id claim")
    parser.add_argument("--subject", default="playground-user", help="sub claim")
    parser.add_argument("--hours", type=int, default=24, help="token lifetime")
    parser.add_argument(
        "--kid",
        default="primary",
        choices=["primary", "secondary"],
        help=(
            "key slot to generate into or sign with. During a rotation 'secondary' "
            "holds the INCOMING key (docs/OPERATING.md)"
        ),
    )
    args = parser.parse_args()

    if args.generate_keypair:
        generate_keypair(force=args.force, kid=args.kid)
        return 0

    token = mint(args.tenant, args.subject, args.hours, args.kid)
    print(token)
    print(
        f"\n# tenant={args.tenant} expires in {args.hours}h\n"
        f'# curl -H "Authorization: Bearer {token[:24]}..." '
        "http://localhost:8000/v1/chat/completions",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
