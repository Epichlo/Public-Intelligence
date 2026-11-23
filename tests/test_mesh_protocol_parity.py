"""`mesh_protocol.py` exists twice and must stay one contract.

CLAUDE.md lists four modules already duplicated across Node and Scheduler, and records that
`autonomous_orchestrator.py` drifted because a fix landed on one copy only. `mesh_protocol.py`
is a fifth duplicate -- unavoidable, because the request envelope has to be identical in both
packages and there is no shared installable package to hold it (`src/shared/` is an unimported
third copy of the artifact store, not a dependency of either service; the monorepo
migration makes `packages/shared/` possible, which is the follow-up that removes
this duplication entirely).

The difference is that this pair is guarded. This module is in the root suite because that is
the only interpreter where both `node` and `scheduler` import, so it is the only place the two
copies can be compared at all.

Byte equality alone would be satisfied by two files that are identical and both broken, so
this also round-trips a real request signed by one copy against the other.
"""

import ast
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
NODE_COPY = REPO_ROOT / "packages" / "node" / "src" / "node" / "core" / "mesh_protocol.py"
SCHEDULER_COPY = (
    REPO_ROOT / "packages" / "scheduler" / "src" / "scheduler" / "core" / "mesh_protocol.py"
)

NODE_ID = "node-parity"


def test_there_is_exactly_one_copy_of_each_shared_module() -> None:
    """ROADMAP C8. The byte-identity ratchets are gone because the duplication is.

    These used to assert that two copies matched. Asserting there is only one is a
    strictly stronger claim and needs no budget: a pair held at zero drift is one
    forgetful commit away from drifting, and the failure mode was SILENT -- the
    Scheduler simply stops accepting envelopes from real nodes, with nothing raised.

    The shims left behind at `node/core/` and `scheduler/core/` re-export
    `pi_shared` and must stay thin, or the duplication comes back inside them.
    """
    for module in ("mesh_auth", "mesh_protocol"):
        canonical = REPO_ROOT / "packages/shared/src/pi_shared" / f"{module}.py"
        assert canonical.exists(), f"{module} is missing from packages/shared"

        for package in ("node", "scheduler"):
            shim = REPO_ROOT / f"packages/{package}/src/{package}/core/{module}.py"
            assert shim.exists(), f"{package}'s {module} re-export shim is missing"

            # Exactly a docstring and the two re-export imports, read from the AST.
            # A 12-line budget let ~9 lines of logic back in (M-bad3cec82a), and a
            # substring test for `pi_shared` passed on the docstring alone
            # (M-ff19b52cba).
            statements = ast.parse(shim.read_text(encoding="utf-8")).body
            shape = [
                (
                    type(s).__name__,
                    getattr(s, "module", None),
                    [a.name for a in getattr(s, "names", [])],
                )
                for s in statements
                if not (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant))
            ]
            assert shape == [
                ("ImportFrom", f"pi_shared.{module}", ["*"]),
                ("ImportFrom", f"pi_shared.{module}", ["__all__"]),
            ], f"{package}/core/{module}.py is no longer a thin re-export of pi_shared: {shape}"


TOKEN = "parity-token"


def test_a_request_signed_by_the_scheduler_verifies_on_the_node() -> None:
    """The direction that matters in production."""
    from node.core.mesh_protocol import verify_request as node_verify
    from scheduler.core.mesh_protocol import encode_request as scheduler_encode

    payload = scheduler_encode(
        node_id=NODE_ID,
        model="llama3",
        prompt="cross-package",
        stream=False,
        token=TOKEN,
    )
    verified = node_verify(payload, node_id=NODE_ID, token=TOKEN)

    assert verified.model == "llama3"
    assert verified.prompt == "cross-package"


def test_a_request_signed_by_the_node_verifies_on_the_scheduler() -> None:
    """The reverse direction, so the signature function is pinned symmetric."""
    from node.core.mesh_protocol import encode_request as node_encode
    from scheduler.core.mesh_protocol import verify_request as scheduler_verify

    payload = node_encode(
        node_id=NODE_ID, model="llama3", prompt="other way", stream=True, token=TOKEN
    )
    verified = scheduler_verify(payload, node_id=NODE_ID, token=TOKEN)

    assert verified.prompt == "other way"
    assert verified.stream is True


def test_a_wrong_token_is_rejected_across_packages() -> None:
    """Guards against both copies degrading into an accept-everything check."""
    from node.core.mesh_protocol import MeshRequestError
    from node.core.mesh_protocol import verify_request as node_verify
    from scheduler.core.mesh_protocol import encode_request as scheduler_encode

    payload = scheduler_encode(
        node_id=NODE_ID,
        model="llama3",
        prompt="p",
        stream=False,
        token="a-different-token",
    )

    with pytest.raises(MeshRequestError):
        node_verify(payload, node_id=NODE_ID, token=TOKEN)


def test_reply_encoders_agree_across_packages() -> None:
    """The node signs replies; the Scheduler verifies them (decision D13)."""
    from node.core.mesh_protocol import (
        encode_chunk,
        encode_done,
        encode_error,
        encode_result,
    )
    from scheduler.core.mesh_protocol import verify_reply

    keys = {"node_id": "node-parity", "nonce": "n-1", "token": "parity-token"}

    def opened(raw: bytes) -> dict[str, object]:
        return verify_reply(raw, **keys)

    assert opened(encode_result("llama3", "hi", **keys))["response"] == "hi"
    assert opened(encode_chunk(2, "tok", **keys)) == {"ok": True, "i": 2, "chunk": "tok"}
    assert opened(encode_done(**keys))["done"] is True
    assert opened(encode_error("nope", status=404, **keys))["status"] == 404


def _shadowed(shim: object, shared: object) -> list[str]:
    """Names in `shared.__all__` the shim does not re-export as the same object.

    Both shims re-export `pi_shared`, so comparing one shim's value with the other's
    compares a module with itself and cannot fail (M-88e182845b, M-c29d0e2423,
    M-c1db3d4f04). What can still go wrong is a shim growing its own definition of a
    name, which shadows the shared one on one side only. Identity catches that.
    """
    names: list[str] = list(getattr(shared, "__all__", []))
    assert names, f"{shared!r} exports nothing; the check would be vacuous"
    return [n for n in names if getattr(shim, n, None) is not getattr(shared, n)]


def test_key_expressions_agree_across_packages() -> None:
    """A mismatch here means the Scheduler queries a key nothing is serving."""
    import pi_shared.mesh_protocol as shared
    from node.core.mesh_protocol import infer_key_expr as node_key
    from scheduler.core.mesh_protocol import infer_key_expr as scheduler_key

    assert node_key is shared.infer_key_expr
    assert scheduler_key is shared.infer_key_expr
    assert node_key(NODE_ID) == scheduler_key(NODE_ID)


def test_protocol_constants_agree_across_packages() -> None:
    """Version and freshness window must match, or one side rejects everything."""
    import pi_shared.mesh_protocol as shared
    from node.core import mesh_protocol as node_proto
    from scheduler.core import mesh_protocol as scheduler_proto

    assert _shadowed(node_proto, shared) == []
    assert _shadowed(scheduler_proto, shared) == []


# --- mesh_auth.py: the second byte-identical pair (ROADMAP 2.7) ---------------
#
# Same argument as `mesh_protocol.py`, and a sharper one: this pair decides whether
# a message is authentic. If the two copies drift, the Scheduler silently stops
# accepting real nodes -- a failure that looks like a network problem, not a bug.

NODE_AUTH_COPY = REPO_ROOT / "packages" / "node" / "src" / "node" / "core" / "mesh_auth.py"
SCHEDULER_AUTH_COPY = (
    REPO_ROOT / "packages" / "scheduler" / "src" / "scheduler" / "core" / "mesh_auth.py"
)


def test_an_envelope_sealed_by_the_node_opens_on_the_scheduler() -> None:
    """Byte equality would be satisfied by two identical, broken files.

    This is the direction that matters in production: the node seals, the Scheduler
    opens.
    """
    from node.core.mesh_auth import PURPOSE_TELEMETRY, seal
    from scheduler.core.mesh_auth import open_envelope

    raw = seal({"cpu": 12.5}, node_id=NODE_ID, token=TOKEN, purpose=PURPOSE_TELEMETRY)

    assert open_envelope(raw, node_id=NODE_ID, token=TOKEN, purpose=PURPOSE_TELEMETRY) == {
        "cpu": 12.5
    }


def test_the_scheduler_rejects_an_envelope_sealed_with_another_nodes_token() -> None:
    """The property the whole change rests on, checked across the real pair."""
    from node.core.mesh_auth import PURPOSE_HEARTBEAT, seal
    from scheduler.core.mesh_auth import MeshAuthError, open_envelope

    raw = seal(
        {"x": 1},
        node_id=NODE_ID,
        token="someone-elses-token",
        purpose=PURPOSE_HEARTBEAT,
    )

    with pytest.raises(MeshAuthError):
        open_envelope(raw, node_id=NODE_ID, token=TOKEN, purpose=PURPOSE_HEARTBEAT)


def test_mesh_auth_constants_agree_across_packages() -> None:
    """A version or purpose-string skew makes one side reject everything."""
    import pi_shared.mesh_auth as shared
    from node.core import mesh_auth as node_auth
    from scheduler.core import mesh_auth as scheduler_auth

    assert _shadowed(node_auth, shared) == []
    assert _shadowed(scheduler_auth, shared) == []
