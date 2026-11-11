"""Scheduling algorithm for compute node selection."""

from scheduler.core.canary import CanaryVerifier
from scheduler.models.heartbeat import Heartbeat
from scheduler.models.node import Node, NodeStatus
from scheduler.registry.node_registry import NodeRegistry


class Scheduler:
    """Deterministic scheduler for compute node selection.

    Selects the best eligible compute node for a requested model
    based on resource utilization and queue length.
    """

    def __init__(self, registry: NodeRegistry, canary: CanaryVerifier | None = None) -> None:
        """Initialize the scheduler with a node registry.

        Args:
            registry: The node registry to query.
            canary: Optional canary verifier (decision D1). When supplied, a
                quarantined node is never selected -- the same exclusion the
                CapabilityMatchmaker applies, and in the same order: before any
                capability consideration, because a node returning `token_556`
                satisfies every load metric perfectly.
        """
        self._registry = registry
        self._canary = canary

    async def select_node(self, model_name: str) -> Node:
        """Select the best compute node for the requested model.

        Filters nodes by registration status, active heartbeat, status (must
        not be OFFLINE), canary quarantine, and model availability. Scores
        remaining nodes and returns the one with the lowest score. Ties are
        broken by insertion order.

        Args:
            model_name: The name of the requested AI model.

        Returns:
            The selected Node object.

        Raises:
            ValueError: If no eligible node is found.
        """
        canary = self._canary

        def score(node: Node, heartbeat: Heartbeat, dampener: float) -> float | None:
            # 0. Canary quarantine (decision D1), before any capability check.
            if canary is not None and canary.is_quarantined(node.node_id):
                return None
            # 1. Must advertise the requested model. (2. A heartbeat is required:
            # reserve_lowest skips nodes without one.)
            if model_name not in node.available_models:
                return None
            # 3. Must not be OFFLINE
            if heartbeat.status == NodeStatus.OFFLINE:
                return None

            # Score = (queue_length * 0.4) + (gpu_utilization * 0.3)
            #         + (cpu_utilization * 0.1)
            #         + ((1.0 - (vram_available / vram_total)) * 0.2) + dampener
            gpu_util = heartbeat.gpu_utilization / 100.0
            cpu_util = heartbeat.cpu_utilization / 100.0
            vram_total = node.gpu.vram_total_gb
            vram_ratio = heartbeat.vram_available_gb / vram_total if vram_total > 0 else 0.0
            # A heartbeat is bounded by MAX_VRAM_GB, not by this card, so clamp:
            # a ratio above 1 made (1 - ratio) negative and won the pick (M-27fd365285).
            vram_ratio = min(vram_ratio, 1.0)

            return (
                (heartbeat.queue_length * 0.4)
                + (gpu_util * 0.3)
                + (cpu_util * 0.1)
                + ((1.0 - vram_ratio) * 0.2)
                + dampener
            )

        # One snapshot, one choice and the +0.1 dampener reservation, in one critical
        # section: read at separate awaits, two concurrent selections both read 0.0
        # and both took the same node (M-059619614c, M-4e544052eb, M-9ac8703896).
        # Ties go to the first node in insertion order.
        selected = await self._registry.reserve_lowest(score)
        if selected is None:
            msg = f"No eligible nodes found for model: {model_name}"
            raise ValueError(msg)
        return selected
