"""Node registration and discovery endpoints."""

import hmac
from typing import Annotated

import structlog
from fastapi import APIRouter, Depends, Header, HTTPException, Request, status

from scheduler.api.auth import _matches, verify_auth_token, verify_operator_read
from scheduler.core.config import Settings, get_settings
from scheduler.core.mesh_inference_client import MeshInferenceClient
from scheduler.models.node import ModelCatalogueUpdate, Node, NodeView
from scheduler.registry.node_registry import NodeRegistry

logger = structlog.stdlib.get_logger()

router = APIRouter(tags=["nodes"])


def get_registry(request: Request) -> NodeRegistry:
    """Retrieve the NodeRegistry from application state."""
    registry: NodeRegistry = request.app.state.registry
    return registry


def get_mesh_client(
    request: Request, settings: Annotated[Settings, Depends(get_settings)]
) -> MeshInferenceClient | None:
    """Build a mesh inference client over the Scheduler's Zenoh session.

    Returns None when the Scheduler has no session -- `ZenohRouter.start` swallows a
    failed `zenoh.open`, so this is a normal state, and dispatch falls back to HTTP.

    `app.state.mesh_client`, if set, wins. That is the seam tests use to drive dispatch
    without standing up a router.

    A dependency, with `settings` injected: it read the global `get_settings()` for
    the mesh timeouts while the routes using it read the injected Settings.
    """
    override = getattr(request.app.state, "mesh_client", None)
    if override is not None:
        return override  # type: ignore[no-any-return]

    zenoh_router = getattr(request.app.state, "zenoh_router", None)
    session = getattr(zenoh_router, "session", None) if zenoh_router is not None else None
    if session is None:
        return None

    return MeshInferenceClient(
        session,
        timeout=settings.mesh_inference_timeout_seconds,
        first_reply_timeout=settings.mesh_inference_first_reply_timeout_seconds,
    )


RegistryDep = Annotated[NodeRegistry, Depends(get_registry)]


@router.post(
    "/nodes/register",
    response_model=Node,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(verify_auth_token)],
)
async def register_node(
    node: Node,
    registry: RegistryDep,
    request: Request,
    x_network_auth_token: Annotated[str | None, Header(alias="X-Network-Auth-Token")] = None,
    x_node_credential: Annotated[str | None, Header(alias="X-Node-Credential")] = None,
    x_invite_code: Annotated[str | None, Header(alias="X-Invite-Code")] = None,
) -> Node:
    """Register a compute node with the scheduler.

    The credential the node presents here is retained so the Scheduler can
    authenticate to that node's control API when dispatching work to it, and so it
    can verify that node's mesh envelopes. The node's `/infer` fails closed, so
    without this the Scheduler cannot reach it.

    It is stored outside the `Node` model and so is never echoed back in this
    response or listed by `GET /nodes`.

    **A credential is recorded only for a node that proved identity.** On a first
    registration that proof is the successful admission itself: the id was free,
    this caller claimed it, what they present is what gets stored. On
    re-registration (the 409 path) the record already belongs to someone, so the
    presented credential must match the one on file (`hmac.compare_digest` --
    possession of the stored secret is the only identity proof this protocol has)
    before anything is refreshed. A record with NO credential on file (written
    before credentials were persisted, or a crash between the two rows) has nothing
    to prove against, so it is refused the same way: it used to take whatever the
    re-registering caller presented, which let any fleet-token holder claim that
    node's credential and seal mesh envelopes as it (M-7777c2f041, M-ea9b0143ad).
    Writing the credential BEFORE registration was
    attempted -- the old behaviour, which existed so a rotated token would refresh
    on the 409 path -- let any fleet-token holder replace or clear another host's
    dispatch credential by re-registering its id and eating the conflict.

    The cost, stated: a node whose credential rotated while its record survived
    cannot install the new one by re-registering. It presents no proof the
    Scheduler can distinguish from an attacker. Recovery is deliberate: the operator
    removes the record (`DELETE /nodes/{id}` with `X-Operator-Token`, which needs
    SCHEDULER_OPERATOR_TOKEN -- decision D10) and the node registers fresh, or the node
    proves its current credential.

    **Two headers, because admission and identity are different questions**
    (decision D9). `X-Network-Auth-Token` is the fleet's shared admission secret --
    `verify_auth_token` compares it and it is never retained. `X-Node-Credential`
    is *this* host's own secret, and that is what gets stored. Reading one header
    for both meant every node's "per-node" credential was the fleet secret whenever
    an operator configured one, which is every real deployment, so ROADMAP 2.7's
    per-node mesh isolation silently did not hold.

    A node that sends no `X-Node-Credential` still has its admission token stored,
    exactly as before. That fallback keeps the old weakness alive for un-upgraded
    hosts and is kept on purpose: removing it strands every node registered before
    this change. See D9's "cost, stated".
    """
    # Decision D4. The fleet token proves the caller knows a shared secret; it says
    # nothing about WHICH host this is or who vouched for it, and it cannot be
    # revoked for one node without being rotated for all of them.
    #
    # Enforced only when a usable code exists, so upgrading a running deployment
    # does not lock its operator out of their own fleet. `InviteRegistry.warn_if_open`
    # shouts at startup when that fallback is active, because an admission check
    # that is off by default is only acceptable if being in that state is
    # impossible to miss.
    #
    # The check-and-consume is ONE atomic step (`reserve`), not verify-here and
    # redeem-later: those were separated by the awaits below, and two concurrent
    # registrations could both pass on one single-use code. A failed registration
    # refunds the use, so a 409 retry loop still does not spend the invite.
    invites = getattr(request.app.state, "invites", None)
    if invites is None:
        # Fail closed: an app wired without the invite registry used to skip
        # admission entirely (M-368a9ea45a). create_app always attaches one.
        logger.error("registration_refused_no_invite_registry", node_id=node.node_id)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Node admission is not configured on this Scheduler.",
        )
    reserved = None
    # Invites can be minted or revoked by scripts/mint_invite.py while this
    # process runs; `enforcing` must reflect the database, not startup state.
    await invites.refresh()
    if invites.enforcing:
        reserved = await invites.reserve(x_invite_code, node.node_id)
        if reserved is None:
            logger.warning("registration_refused_no_invite", node_id=node.node_id)
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    "A valid X-Invite-Code header is required to register a node. "
                    "Ask the operator to issue one with scripts/mint_invite.py."
                ),
            )

    candidate = x_node_credential or x_network_auth_token
    admitted = False

    try:
        try:
            await registry.register(node)
        except ValueError:
            stored = registry.get_node_token(node.node_id)
            proven = (
                stored is not None
                and candidate is not None
                and hmac.compare_digest(candidate.encode("utf-8"), stored.encode("utf-8"))
            )
            if not proven:
                logger.warning("registration_credential_rejected", node_id=node.node_id)
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=(
                        "This node is already registered. Re-registration requires "
                        "presenting its current X-Node-Credential; the credential on "
                        "file is not replaced or cleared without that proof."
                    ),
                ) from None
            # Proven: the presented credential IS the stored one, so there is
            # nothing to write.
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Node already registered: {node.node_id}",
            ) from None

        # Recorded only AFTER admission succeeded, so a credential on file always
        # belonged to a node that actually registered.
        try:
            await registry.set_node_token(node.node_id, candidate)
        except BaseException:
            # Undo the registration, so the refund below is true: a node left
            # registered with no credential could not be dispatched to, and its
            # invite came back as if it had never joined (M-bd1fbeb555).
            try:
                await registry.unregister(node.node_id)
            except Exception:
                logger.exception("registration_rollback_failed", node_id=node.node_id)
            raise
        admitted = True
    finally:
        if reserved is not None and not admitted:
            await invites.refund(reserved, node.node_id)

    return node


@router.get(
    "/nodes",
    response_model=list[NodeView],
    # Hostnames, addresses, GPU models, RAM and per-node catalogues. Its siblings
    # in this router (register, update-models, unregister) were already guarded;
    # three protected routes and two open ones is an oversight, not a policy.
    # The operator's token too (decision D11): every node holds the fleet token, and
    # no node, gateway path or installer reads the inventory -- only the operator.
    dependencies=[Depends(verify_auth_token), Depends(verify_operator_read)],
)
async def list_nodes(
    registry: RegistryDep,
) -> list[NodeView]:
    """List all registered compute nodes and how each is reachable."""
    return [
        NodeView.from_node(node, mesh_reachable=registry.is_mesh_reachable(node.node_id))
        for node in await registry.list()
    ]


@router.get(
    "/nodes/{node_id}",
    response_model=NodeView,
    dependencies=[Depends(verify_auth_token), Depends(verify_operator_read)],
)
async def get_node(
    node_id: str,
    registry: RegistryDep,
) -> NodeView:
    """Get a specific node by ID, with how it is reachable."""
    node = await registry.get(node_id)
    if node is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Node not found: {node_id}",
        )
    return NodeView.from_node(node, mesh_reachable=registry.is_mesh_reachable(node_id))


@router.put(
    "/nodes/{node_id}/models",
    response_model=NodeView,
    dependencies=[Depends(verify_auth_token)],
)
async def update_node_models(
    node_id: str,
    update: ModelCatalogueUpdate,
    registry: RegistryDep,
    x_network_auth_token: Annotated[str | None, Header(alias="X-Network-Auth-Token")] = None,
    x_node_credential: Annotated[str | None, Header(alias="X-Node-Credential")] = None,
) -> NodeView:
    """Replace what a node advertises it can serve.

    Registration captures the catalogue once, at node startup. Without this a host
    that runs `ollama pull` stays unroutable for the new model, and a host that
    runs `ollama rm` keeps being sent requests for a model it no longer has --
    neither of which a node restart fixes, because re-registration answers 409 and
    heartbeats carry no model list. See specs/truthful-model-catalogue.md.

    Separate from registration rather than an upsert on it so that `POST
    /nodes/register` keeps meaning "create", and so the only thing a node can
    restate at runtime is the one thing that actually varies at runtime.
    """
    # Only the node itself may restate what it serves. The fleet token alone is held by
    # every admitted node (D9), so it let any node unadvertise or misadvertise another
    # (audit finding M-b9bdbb4ba7). Proof is what registration recorded: the node's
    # X-Node-Credential, or the token it registered with if it sent none.
    if not await registry.exists(node_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"Node not found: {node_id}"
        )
    if not _matches(x_node_credential or x_network_auth_token, registry.get_node_token(node_id)):
        logger.warning("catalogue_update_refused_no_identity", node_id=node_id)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Updating a node's models needs that node's X-Node-Credential.",
        )
    try:
        await registry.set_available_models(node_id, update.available_models)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Node not found: {node_id}",
        ) from None

    node = await registry.get(node_id)
    if node is None:  # pragma: no cover - unregistered between the write and the read
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Node not found: {node_id}",
        )
    return NodeView.from_node(node, mesh_reachable=registry.is_mesh_reachable(node_id))


@router.delete(
    "/nodes/{node_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(verify_auth_token)],
)
async def unregister_node(
    node_id: str,
    registry: RegistryDep,
    settings: Annotated[Settings, Depends(get_settings)],
    x_node_credential: Annotated[str | None, Header(alias="X-Node-Credential")] = None,
    x_operator_token: Annotated[str | None, Header(alias="X-Operator-Token")] = None,
) -> None:
    """Unregister a node: the node itself, or the operator. Nobody else.

    The fleet token (checked by the route dependency) proves only admission, and every
    admitted node holds it (decision D9), so on its own it let any node evict any
    other. Removal now also needs either the node's own credential -- what a node
    presents on graceful shutdown -- or the operator's token (decision D10). An unset
    operator token disables operator eviction rather than waving it through.
    """
    if not (
        _matches(x_node_credential, registry.get_node_token(node_id))
        or _matches(x_operator_token, settings.operator_token)
    ):
        logger.warning("unregister_refused_no_identity", node_id=node_id)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "Removing a node needs that node's X-Node-Credential, or the operator's "
                "X-Operator-Token. The fleet token alone is held by every node."
            ),
        )
    try:
        await registry.unregister(node_id)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Node not found: {node_id}",
        ) from None
