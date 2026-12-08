"""Ingress gateway API endpoint for client task submissions."""

from typing import Annotated, Any

import jwt
import structlog
from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field

logger = structlog.stdlib.get_logger()

router = APIRouter(prefix="/api/v1/tasks")

# There was a hardcoded RSA public key here, used whenever nothing else was
# configured. It is gone (ROADMAP C4), and the reason is worth stating because the
# risk was previously judged low on the wrong grounds.
#
# The argument for keeping it was that the matching PRIVATE key is not in this
# repository, so nobody could mint a token it accepts. That is true and beside the
# point: the key came from somewhere. It was a "standard dummy" PEM of the kind that
# circulates in tutorials and sample projects, and whoever generated it may still
# hold the private half. Trusting a key of unknown provenance is not "probably
# fine" -- it is an authentication decision nobody made.
#
# An unconfigured gateway now refuses everyone. See test_jwt_key_rotation.py.

# Key identifiers carried in the `kid` JWT header. Two keys are accepted at once so
# that rotation is a sequence rather than an outage: add the new key as secondary,
# start signing with it, and once the last token minted under the old one has expired,
# promote the new key to primary and clear the secondary (docs/OPERATING.md). Before
# this, replacing the key invalidated every live token at once.
KID_PRIMARY = "primary"
KID_SECONDARY = "secondary"

# Every gateway token is minted by the Scheduler (POST /v1/credentials) for the
# gateway. Requiring both claims means a token signed with the same key for some
# other purpose is not a gateway credential (audit finding M-508fa74716).
JWT_ISSUER = "public-intelligence-scheduler"
JWT_AUDIENCE = "public-intelligence-gateway"


class TaskSubmission(BaseModel):
    """Pydantic model representing the task structure for client submission."""

    task_id: str = Field(..., description="Unique identifier for the task.")
    action: str = Field(..., description="State machine action/instruction payload.")
    data: dict[str, Any] = Field(
        default_factory=dict, description="Arbitrary task execution arguments."
    )


def _verification_keys(request: Request) -> dict[str, str]:
    """Active public keys by `kid`, most likely first.

    Read from `app.state` rather than from settings, matching how `store` and
    `rate_limiter` are injected: settings are resolved once where the deployed app is
    built, so an ambient `.env` cannot change what the test suite verifies against.
    """
    keys: dict[str, str] = {}
    primary = getattr(request.app.state, "jwt_public_key", None)
    secondary = getattr(request.app.state, "jwt_public_key_secondary", None)
    if primary:
        keys[KID_PRIMARY] = primary
    if secondary:
        keys[KID_SECONDARY] = secondary
    return keys


def _decode_with_any(token: str, candidates: dict[str, str]) -> dict[str, Any] | None:
    """Verify against the `kid`-named key, then against the rest. None means invalid.

    `kid` is a HINT for key selection and never an assertion of validity: an
    unrecognised one falls through to trying every active key, and a token that
    verifies under none of them is refused. It is not treated as "no key matched, so
    skip the check" -- that is the standard way a kid-aware verifier becomes a
    bypass, and `test_an_unknown_kid_does_not_bypass_verification` pins it.

    `algorithms=["RS256"]` is passed on every call, so an `alg: none` token has no
    path through here regardless of which key is tried.
    """
    try:
        named = jwt.get_unverified_header(token).get("kid")
    except jwt.PyJWTError:
        named = None

    ordered = list(candidates.items())
    if named in candidates:
        ordered.sort(key=lambda item: item[0] != named)

    last_error: Exception | None = None
    for kid, key in ordered:
        try:
            payload: dict[str, Any] = jwt.decode(
                token,
                key,
                algorithms=["RS256"],
                audience=JWT_AUDIENCE,
                issuer=JWT_ISSUER,
                options={"require": ["aud", "iss"]},
            )
        except jwt.PyJWTError as e:
            last_error = e
            continue
        else:
            logger.debug("ingress_jwt_verified", kid=kid)
            return payload

    logger.warning("ingress_jwt_verification_failed", error=str(last_error))
    return None


def verify_jwt(request: Request, authorization: str | None = Header(None)) -> dict[str, Any]:
    """Dependency injection validator to check asymmetric JWT signature.

    Args:
        request: FastAPI Request instance to pull app state configuration.
        authorization: HTTP Authorization header containing Bearer token.

    Returns:
        The decoded JWT payload claims.

    Raises:
        HTTPException (401) on validation error.

    The header is optional *to FastAPI* and required by this function. With
    `Header(...)` FastAPI rejected a request carrying no `Authorization` before this
    ran, answering **422 Unprocessable Entity** -- a validation error -- for what is
    plainly an authentication failure. Every route depending on this was affected,
    including `/v1/chat/completions`. See specs/close-the-open-http-surface.md.
    """
    if authorization is None:
        raise HTTPException(
            status_code=401, detail="Missing Authorization header. Must be Bearer <JWT>."
        )

    if not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=401, detail="Invalid Authorization header format. Must be Bearer <JWT>."
        )

    token = authorization.split(" ")[1]

    candidates = _verification_keys(request)
    if not candidates:
        # Fail closed. Previously this fell back to a key literal in this file, so an
        # unconfigured gateway trusted whoever held that key's private half.
        logger.error("ingress_jwt_no_key_configured")
        raise HTTPException(
            status_code=401,
            detail="Gateway has no JWT verification key configured; refusing all requests.",
        )

    payload = _decode_with_any(token, candidates)
    if payload is None:
        raise HTTPException(status_code=401, detail="JWT signature verification failed.")

    if "exp" not in payload:
        # Required, not merely honoured. JWTs are stateless and there is no
        # revocation: the ONLY bound on an issued credential is its exp claim
        # (see `credential_max_ttl_hours` in config). PyJWT validates exp when it
        # is present and says nothing when it is absent, so a token minted
        # without one was valid until the signing key was rotated.
        raise HTTPException(
            status_code=401, detail="Invalid claims: Missing 'exp' in token payload."
        )

    if "tenant_id" not in payload:
        raise HTTPException(
            status_code=401, detail="Invalid claims: Missing 'tenant_id' in token payload."
        )

    return payload


@router.post("/submit")
async def submit_task(
    request: Request,
    task: TaskSubmission,
    payload: Annotated[dict[str, Any], Depends(verify_jwt)],
) -> dict[str, str]:
    """Refuse task submissions honestly: nothing executes them.

    This endpoint used to answer `{"status": "scheduled", "node_id", "tx_hash"}`
    after selecting a node -- and nothing ever executed the task. There is no
    store, queue or consumer behind the selection; the "scheduled" answer was a
    placeholder dressed as a result, which is the one failure this project treats
    as cardinal (ROADMAP N1).

    Authentication and rate limiting are real and stay in front of the refusal:
    the endpoint is a live edge surface, not dead code, and abuse shaping applies
    even to requests it must decline.

    Args:
        request: FastAPI Request context.
        task: Deserialized client task details.
        payload: Decoded JWT claims dict (via verify_jwt dependency).

    Raises:
        HTTPException: 401 on bad credentials, 429 over quota, and **501 Not
            Implemented** for every authenticated request, because there is
            genuinely nothing this endpoint can do with a submission. Inference
            goes through `POST /infer` or `POST /v1/chat/completions`, which
            select a node AND run the request.
    """
    tenant_id = payload["tenant_id"]

    # Rate-Limiter Guard. Consumed before the refusal on purpose: this is an
    # internet-facing edge route, so junk traffic pays for its own bucket.
    rate_limiter = getattr(request.app.state, "rate_limiter", None)
    if rate_limiter is not None:
        allowed = await rate_limiter.acquire(tenant_id)
        if not allowed:
            logger.warning("ingress_rate_limit_tripped", tenant_id=tenant_id)
            raise HTTPException(
                status_code=429,
                detail="Rate limit exceeded. Multi-tenant quota exhausted.",
            )

    # No execution machinery exists behind the old scheduling call: no queue, no
    # consumer, no way to run `task.action`. Building one is out of scope, so the
    # honest response is the refusal itself.
    logger.warning(
        "ingress_submit_refused_unimplemented",
        tenant_id=tenant_id,
        task_id=task.task_id,
    )
    raise HTTPException(
        status_code=501,
        detail=(
            "Task execution is not implemented. Nothing consumes submitted tasks, "
            "so the Scheduler refuses rather than answering 'scheduled' for work "
            "that would never run. Inference is served by POST /infer and "
            "POST /v1/chat/completions."
        ),
    )
