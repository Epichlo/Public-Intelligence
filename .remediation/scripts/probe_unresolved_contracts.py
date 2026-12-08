#!/usr/bin/env python3
"""Print the cross-file facts that settle the 2026-11-12 batch of `unresolved` rows.

Phase 1 left a row `unresolved` when the judge needed a file it was not shown: whether
a field is Optional, whether a method is async, what an env name resolves to. Those
are questions about the code as it runs, so this script asks them of the live objects
(pydantic models, Settings, signatures) rather than of their text. Its output is
committed beside it in `.remediation/evidence/unresolved-medium-probe.txt`, and the
`not_reproduced` rows in fixes.jsonl that say "probe:" cite a line of it.

    PYTHONDONTWRITEBYTECODE=1 .venv/bin/python .remediation/scripts/probe_unresolved_contracts.py
"""

from __future__ import annotations

import inspect
from typing import Any


def _field(model: Any, name: str) -> str:
    info = model.model_fields[name]
    alias = info.validation_alias
    default = info.default_factory() if info.default_factory else info.default
    meta = [repr(m) for m in info.metadata]
    return f"{name}: {info.annotation} alias={alias} default={default!r} meta={meta}"


def main() -> None:
    """Print one line per fact."""
    from node.clients.scheduler import SchedulerClient, SchedulerError
    from node.core.configuration import Settings as NodeSettings
    from node.models.heartbeat import Heartbeat as NodeHeartbeat
    from node.models.inference import InferenceRequest, InferenceResponse
    from node.models.model_info import ModelInfo
    from node.models.node_info import NodeInfo
    from scheduler.core.config import Settings as SchedulerSettings
    from scheduler.core.engine import SchedulingEngine
    from scheduler.models.heartbeat import Heartbeat as SchedulerHeartbeat
    from scheduler.models.node import GPUInfo, Node
    from scheduler.persistence import SQLiteStore
    from scheduler.persistence.store import SchedulerStore
    from scheduler.registry.node_registry import NodeRegistry

    print("node Settings env_prefix:", NodeSettings.model_config.get("env_prefix"))
    for name in (
        "ollama_host",
        "invite_code",
        "host",
        "port",
        "fleet_token",
        "log_level",
        "heartbeat_interval_seconds",
        "zenoh_router_url",
    ):
        print("node Settings", _field(NodeSettings, name))
    print(
        "node Settings(fleet_token='').fleet_token =",
        repr(NodeSettings(fleet_token="").fleet_token),
    )
    for name in (
        "zenoh_listen_endpoints",
        "log_level",
        "jwt_public_key",
        "environment",
        "node_stale_after_seconds",
    ):
        print("scheduler Settings", _field(SchedulerSettings, name))
    print(
        "scheduler Settings(log_level='debug') ->", SchedulerSettings(log_level="debug").log_level
    )
    print(
        "scheduler Settings(jwt_public_key='') ->",
        repr(SchedulerSettings(jwt_public_key="").jwt_public_key),
    )
    print("node InferenceRequest fields:", list(InferenceRequest.model_fields))
    for name in InferenceResponse.model_fields:
        print("node InferenceResponse", _field(InferenceResponse, name))
    print("node ModelInfo", _field(ModelInfo, "digest"))
    print("node ModelInfo", _field(ModelInfo, "name"))
    print("node NodeInfo", _field(NodeInfo, "available_models"))
    print("node Heartbeat fields:", list(NodeHeartbeat.model_fields))
    print("node SchedulerClient.register", inspect.signature(SchedulerClient.register))
    print("node SchedulerError.__init__", inspect.signature(SchedulerError.__init__))
    for name in SchedulerHeartbeat.model_fields:
        print("scheduler Heartbeat", _field(SchedulerHeartbeat, name))
    for name in ("hostname", "ip_address", "region"):
        print("scheduler Node", _field(Node, name))
    print("scheduler GPUInfo", _field(GPUInfo, "vram_total_gb"))
    print("SchedulerStore.close is async:", inspect.iscoroutinefunction(SchedulerStore.close))
    print("SQLiteStore.__init__", inspect.signature(SQLiteStore.__init__))
    print(
        "SchedulingEngine.release_assignment is async:",
        inspect.iscoroutinefunction(SchedulingEngine.release_assignment),
    )
    print("SchedulingEngine.schedule_task", inspect.signature(SchedulingEngine.schedule_task))
    print("NodeRegistry.list is async:", inspect.iscoroutinefunction(NodeRegistry.list))


if __name__ == "__main__":
    main()
