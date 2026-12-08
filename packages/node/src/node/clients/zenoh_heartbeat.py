"""Zenoh client for publishing Node heartbeats."""

import json
import logging
import socket
import time
from typing import Any

import zenoh

from node.core.configuration import Settings
from node.core.mesh_auth import PURPOSE_HEARTBEAT, seal
from node.models import Heartbeat

logger = logging.getLogger(__name__)

# What a peer session listens on when the host cannot open an IPv6 socket. zenoh's
# peer-mode default is tcp/[::]:0, and on an IPv4-only host (IPv6 disabled in the
# kernel, an IPv6-less container) that bind fails, so the session never opened and
# the node never joined the mesh (D23).
IPV4_PEER_LISTEN = ["tcp/0.0.0.0:0"]


def _ipv6_listen_available() -> bool:
    """Whether this host can bind an IPv6 TCP socket, which zenoh's default needs."""
    if not socket.has_ipv6:
        return False
    try:
        with socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as probe:
            probe.bind(("::", 0))
    except OSError:
        return False
    return True


class ZenohHeartbeatClient:
    """Manages publishing node heartbeats to the Scheduler over Zenoh."""

    def __init__(self, settings: Settings) -> None:
        """Initialize the ZenohHeartbeatClient.

        Args:
            settings: Loaded configuration settings.
        """
        self.settings = settings
        self.session: zenoh.Session | None = None
        self.publisher: zenoh.Publisher | None = None
        self.liveliness_token: Any = None
        self._key_expr = f"public-intelligence/net/{self.settings.node_id}/heartbeat"
        # Liveness is measured, not assumed. A Zenoh session object does not
        # tell you the transport is alive: a mid-life drop leaves it non-None
        # forever while nothing moves on the wire, which is how /health/ready
        # kept reporting wan_connected:true over a dead link. The evidence is
        # the last confirmed publish; a successful open seeds it, and silence
        # longer than the window below counts as disconnected.
        self._last_publish_ok_monotonic: float | None = None
        # Only a confirmed put sets this. The open-time seed above is liveness
        # evidence for is_connected(), not a publish, and must not surface as a
        # heartbeat age in readiness payloads (M-3a06c4c911).
        self._last_put_ok_monotonic: float | None = None
        self.staleness_window_seconds = 2.0 * settings.heartbeat_interval_seconds

    def start(self) -> None:
        """Open the Zenoh session and declare the publisher."""
        if self.session is not None:
            return

        logger.info("Opening Zenoh session for heartbeat publication...")
        try:
            config = zenoh.Config()
            resolved_endpoints: list[str] = []
            candidates: list[str] = []
            if self.settings.zenoh_router_url:
                candidates.append(self.settings.zenoh_router_url)
            candidates.extend(self.settings.zenoh_peer_endpoints)
            candidates.extend(self.settings.bootstrap_routers)

            for ep in candidates:
                if ep and ep not in resolved_endpoints:
                    resolved_endpoints.append(ep)

            if resolved_endpoints:
                config.insert_json5("connect/endpoints", json.dumps(resolved_endpoints))
                config.insert_json5("mode", '"client"')
            elif not _ipv6_listen_available():
                # Peer mode, which listens. Keep zenoh's default wherever it can bind.
                config.insert_json5("listen/endpoints", json.dumps(IPV4_PEER_LISTEN))

            if not self.settings.zenoh_multicast_scouting:
                config.insert_json5("scouting/multicast/enabled", "false")

            gossip_enabled = "true" if self.settings.zenoh_gossip_scouting else "false"
            config.insert_json5("scouting/gossip/enabled", gossip_enabled)

            self.session = zenoh.open(config)
            self.publisher = self.session.declare_publisher(self._key_expr)
            # Opening is evidence only when it reached someone. In client mode open
            # fails fast against endpoints that are not there; with no endpoints the
            # session opens in peer mode and succeeds alone (M-4ac954b684).
            if self._reaches_anyone():
                self._last_publish_ok_monotonic = time.monotonic()

            # Declare liveliness token
            token_path = f"public-intelligence/net/liveliness/{self.settings.node_id}"
            self.liveliness_token = self.session.liveliness().declare_token(token_path)

            logger.info(
                "Zenoh session opened and publisher/liveliness declared on key: %s",
                self._key_expr,
            )
        except Exception as e:
            logger.warning("Zenoh WAN connection deferred: %s", e)
            # Close what opened before the failure; dropping the reference left the
            # session and its publisher open (M-53e55d02e4).
            self._release()

    def _reaches_anyone(self) -> bool:
        """Whether the session currently has a router or peer to deliver to."""
        if self.session is None:
            return False
        try:
            info = self.session.info
            return bool(list(info.routers_zid()) or list(info.peers_zid()))
        except Exception as e:
            logger.debug("Zenoh session info unavailable: %s", e)
            return False

    def is_connected(self) -> bool:
        """Whether the Zenoh path has shown life within the staleness window.

        Evidence is a confirmed publish (or the session open that seeded it).
        A session object alone proves nothing: after a mid-life transport drop
        it stays non-None forever, which is exactly when this must report
        False. Silence beyond `staleness_window_seconds` counts as disconnected
        even though no local teardown happened.
        """
        if self.session is None:
            return False
        if self._last_publish_ok_monotonic is None:
            return False
        age = time.monotonic() - self._last_publish_ok_monotonic
        return age <= self.staleness_window_seconds

    def seconds_since_last_publish(self) -> float | None:
        """Age of the newest confirmed publish, for honest readiness payloads.

        None until a heartbeat has actually been put. Opening a session seeds the
        liveness clock `is_connected` reads, but that is not a publish, so a
        session that only just opened reports None here (M-3a06c4c911).
        """
        if self._last_put_ok_monotonic is None:
            return None
        return time.monotonic() - self._last_put_ok_monotonic

    def stop(self) -> None:
        """Close the Zenoh session and clean up."""
        if self.session is None:
            return

        logger.info("Closing Zenoh session...")
        self._release()
        logger.info("Zenoh session closed.")

    def _release(self) -> None:
        """Undeclare the token and publisher and close the session, each on its own.

        One try around all three meant a token undeclare that raised skipped the
        publisher's undeclare and the session close (M-1d8aca3b17).
        """
        token, publisher, session = self.liveliness_token, self.publisher, self.session
        self.liveliness_token = None
        self.publisher = None
        self.session = None
        for what, resource, method in (
            ("liveliness token", token, "undeclare"),
            ("publisher", publisher, "undeclare"),
            ("session", session, "close"),
        ):
            if resource is None:
                continue
            try:
                getattr(resource, method)()
            except Exception as e:
                logger.error("Error closing Zenoh %s: %s", what, e)

    def publish(self, heartbeat: Heartbeat) -> None:
        """Publish a heartbeat message to the Zenoh network.

        Args:
            heartbeat: Heartbeat metrics representing current utilization.

        Raises:
            RuntimeError: If Zenoh session is not active.
        """
        if self.session is None or self.publisher is None:
            raise RuntimeError("Zenoh session is not active. Call start() first.")

        if not self.settings.network_auth_token:
            # The Scheduler drops unsigned heartbeats, so publishing one would only
            # look like it worked. install.sh generates this per install.
            raise RuntimeError(
                "No NODE_NETWORK_AUTH_TOKEN configured; heartbeats cannot be signed."
            )

        payload_dict = heartbeat.model_dump(mode="json")
        # Ensure status field is included and online (to match scheduler requirements)
        payload_dict["status"] = "online"

        # Sealed with a key derived from this node's own credential. Heartbeats used
        # to go out as plain JSON and the Scheduler accepted them unverified, so
        # anyone on the mesh could move any node in or out of every dispatch by
        # forging its `vram_available_gb`. See specs/authenticated-mesh-ingress.md.
        payload_str = seal(
            payload_dict,
            node_id=self.settings.node_id,
            token=self.settings.network_auth_token,
            purpose=PURPOSE_HEARTBEAT,
        )
        logger.debug("Publishing sealed heartbeat via Zenoh for %s", self.settings.node_id)
        self.publisher.put(payload_str)
        # Recorded only after the put returns: a failed publish must leave the
        # evidence stale so silence ages into is_connected() == False. A put also
        # returns without error into a dead transport, so it counts only while the
        # session can see a router or peer to deliver to (M-9ecc5cca70).
        if not self._reaches_anyone():
            return
        now = time.monotonic()
        self._last_publish_ok_monotonic = now
        self._last_put_ok_monotonic = now
