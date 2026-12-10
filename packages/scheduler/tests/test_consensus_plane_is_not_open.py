"""The Scheduler must not run an unauthenticated Raft plane (ROADMAP C2 + 2.7).

`ZenohRouter.start()` constructed a `RaftConsensusEngine` and called `start()` on it
unconditionally, on every Scheduler boot. That opened a **second Zenoh session** and
declared a subscriber on `public-intelligence/net/consensus/*` — a wildcard key, with
**no authentication of any kind** — whose handler parses JSON from anyone and
dispatches on a `type` field.

Two of those branches reach registry state:

* **`AppendEntries` with a higher term** makes this Scheduler a FOLLOWER of the
  sender and appends the sender's entries to its log. `_apply_log_entries` then
  executes them: `action: "unregister_node"` calls `registry.local_unregister_node`,
  and `action: "register"` calls `Node(**data)` and `registry.local_register`.
* **Injection is worse than eviction.** An injected node is dispatched to, which
  means it receives other people's prompts.

ROADMAP 2.7 closed precisely this shape for the other three mesh inputs, and its
own summary named the worst one: *"liveliness, where a DELETE took the node id from
a key expression the publisher chose and called `unregister_node`, so anyone could
evict any host."* The consensus plane has the same hole plus a node-injection path,
and 2.7 did not touch it.

`docs/decisions/D5-decentralisation-claim.md` decided the deployment is a single
instance and Raft is out of v1, so there is nothing for an authenticated version of
this plane to do. The engine is no longer constructed or started, and the module
was deleted in v1.1.0 (it remains in git history at tag v1.0.1).
"""

from __future__ import annotations

import ast
import inspect
from pathlib import Path
from typing import cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from scheduler.core import zenoh_router
from scheduler.core.config import Settings
from scheduler.main import create_app


def _referenced_names(tree: ast.AST) -> set[str]:
    """Every name, attribute and import in `tree` -- code, never comments."""
    referenced = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)} | {
        node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)
    }
    for module in ast.walk(tree):
        if isinstance(module, ast.ImportFrom) and module.module:
            referenced.add(module.module)
        if isinstance(module, (ast.Import, ast.ImportFrom)):
            referenced.update(alias.name for alias in module.names)
            referenced.update(alias.asname for alias in module.names if alias.asname)
    return referenced


def test_no_shipping_module_constructs_a_consensus_engine() -> None:
    """The ban below parsed zenoh_router alone, so an engine built in main.py, the
    registry or any other shipped module went unchecked (M-b257036879)."""
    repo_root = Path(__file__).resolve().parents[3]
    offenders: dict[str, list[str]] = {}
    scanned = 0
    for src in sorted((repo_root / "packages").glob("*/src")):
        for path in src.rglob("*.py"):
            scanned += 1
            names = _referenced_names(ast.parse(path.read_text(encoding="utf-8")))
            hits = sorted(n for n in names if "raftconsensus" in n.lower())
            if hits:
                offenders[str(path.relative_to(repo_root))] = hits
    assert scanned, "no shipped source was scanned; the check would be vacuous"
    assert not offenders, f"shipped code references the Raft engine: {offenders}"


def test_the_router_does_not_construct_a_consensus_engine() -> None:
    """Not constructed, not started, no second Zenoh session.

    Asserted against the source rather than by booting a router, because starting
    one opens a real session -- and the property under test is precisely that it no
    longer does.
    """
    tree = ast.parse(inspect.getsource(zenoh_router))
    # Names and imports, NOT comments -- the comments in that module explain what
    # was removed and why, which is the fifth time in this session a check would
    # otherwise have fired on its own account of the bug.
    referenced = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)} | {
        node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)
    }
    for module in ast.walk(tree):
        if isinstance(module, ast.ImportFrom) and module.module:
            referenced.add(module.module)
            referenced.update(alias.name for alias in module.names)
        # Plain `import x as y` too (M-a8bdb1a356): an aliased module import binds
        # a name no ast.Name ever has to mention.
        if isinstance(module, (ast.Import, ast.ImportFrom)):
            referenced.update(alias.name for alias in module.names)
            referenced.update(alias.asname for alias in module.names if alias.asname)

    assert "RaftConsensusEngine" not in referenced, (
        "ZenohRouter constructs a Raft engine again. Starting it declares an "
        "UNAUTHENTICATED wildcard subscriber on public-intelligence/net/consensus/*, "
        "whose handler can evict any node and inject new ones."
    )
    assert not any("consensus" in name.lower() for name in referenced), (
        f"zenoh_router still references the consensus plane in code: "
        f"{sorted(n for n in referenced if 'consensus' in n.lower())}"
    )


def test_no_shipping_module_subscribes_to_the_consensus_plane() -> None:
    """The key expression itself must be gone from shipping code.

    An import ban would not catch this: the subscription is a STRING, and the hole
    was a wildcard key, not a symbol.
    """
    import ast
    from pathlib import Path

    repo_root = Path(__file__).resolve().parents[3]
    offenders = []
    scanned = 0
    for path in (repo_root / "packages").rglob("*.py"):
        # Repo-relative parts (M-f9bd67b232): a clone under any directory named
        # "tests" would otherwise skip every file and pass.
        parts = path.relative_to(repo_root).parts
        if "tests" in parts or "node_modules" in parts:
            continue
        scanned += 1
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and "net/consensus" in node.value
            ):
                offenders.append(str(path.relative_to(repo_root)))
    assert scanned, "no shipping Python files were scanned; the check would be vacuous"
    assert not offenders, f"the consensus key expression is back in shipping code: {offenders}"


def test_the_registry_no_longer_routes_writes_through_a_consensus_engine() -> None:
    """The `is_active()` branches were live, not dead.

    Because `start()` succeeded on every boot, `is_active()` returned True and
    registry mutations really did go through the Raft proposal path — on a
    single-node "cluster". Removing the engine without removing these would leave
    branches that can only ever be reached by re-introducing the hole.
    """
    from scheduler.registry import node_registry

    # Names in code, not a substring of the source: comments may explain the removal,
    # and `self._consensus` or `raft.propose` must not slip past an exact-identifier
    # match (M-b56a0814ab).
    names = _referenced_names(ast.parse(inspect.getsource(node_registry)))
    branching = sorted(n for n in names if "consensus" in n.lower() or "raft" in n.lower())
    assert not branching, (
        f"NodeRegistry still branches on a consensus engine that is no longer built: {branching}"
    )


def test_the_app_still_starts_and_serves_without_it(monkeypatch: pytest.MonkeyPatch) -> None:
    """The removal must not take the Scheduler with it.

    Started for real: building the app object never runs the lifespan, which is
    where the consensus engine used to be started (M-c0e6a143e0).
    """
    app = create_app()
    paths = {getattr(r, "path", None) for r in app.routes}
    assert paths, "the app has no routes at all"

    settings = Settings(
        network_auth_token="t", zenoh_multicast_scouting=False, canary_check_interval_seconds=3600.0
    )
    monkeypatch.setattr("scheduler.main.get_settings", lambda: settings)
    # Every settings read the lifespan makes must be the injected one: an ambient
    # read would let a CI-only or production-only variable decide this test
    # (M-4db89c517a). The lifespan's ZenohRouter read the global settings itself.
    monkeypatch.setattr("scheduler.core.config.get_settings", _ambient_settings_read)
    with TestClient(app) as client:
        assert (
            cast(FastAPI, client.app).state.canary_prober is not None
        )  # the lifespan ran to the end
        assert client.get("/health").status_code == 200


def _ambient_settings_read() -> Settings:
    raise AssertionError("the lifespan read the ambient settings, not the injected ones")
