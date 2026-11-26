"""Scheduler client implementation."""

import logging
from http import HTTPStatus
from typing import Any

import httpx
from pi_shared.locality import trust_env_for

from node.core.configuration import Settings
from node.models import Heartbeat, ModelInfo, NodeInfo

logger = logging.getLogger(__name__)


class SchedulerError(Exception):
    """Exception raised for errors during Scheduler communication.

    `status_code` is the HTTP status the Scheduler answered with, or None when the
    request never got a response at all (connection refused, DNS failure, timeout).
    That distinction is load-bearing: None and 5xx mean "retry", 409 means "already
    registered", and 404 on a heartbeat means "the Scheduler has forgotten this
    node and it must register again". See specs/scheduler-outage-resilience.md.

    It is an attribute rather than something callers dig out of `str(e)`. The 409
    case used to be detected with `"409" in str(e)`, which would also have matched
    a node id containing "409" and would break on any rewording of the message.
    """

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


# These two build the exact bytes that go on the wire to the Scheduler. They are
# module-level rather than inlined into the request methods so the cross-package
# contract test (`tests/test_wire_contract.py`) can feed their real output to the
# Scheduler's real models. A test that rebuilt the payload itself would only prove
# the test and the Scheduler agree, which is not the thing that breaks.


def build_registration_payload(node_info: NodeInfo) -> dict[str, Any]:
    """Serialise a NodeInfo into the body of `POST /nodes/register`.

    The Scheduler's `Node` model differs from `NodeInfo` in one way: it takes
    `available_models` as a list of names, not a list of `ModelInfo` objects.
    """
    payload = node_info.model_dump(mode="json")
    payload["available_models"] = [m["name"] for m in payload.get("available_models", [])]
    # `gpu` rides along from NodeInfo.gpu -- it used to be overwritten here with a
    # hardcoded 16 GB "unknown" card for every node on the network, which is what
    # the Scheduler then filtered and scored against. See specs/real-hardware-advertisement.md.
    return payload


def build_model_catalogue_payload(models: list[ModelInfo]) -> dict[str, Any]:
    """Serialise a model catalogue into the body of `PUT /nodes/{id}/models`.

    Flattens to names for the same reason `build_registration_payload` does: the
    Scheduler's `available_models` is `list[str]`. The size/family/context-length
    metadata the node carries has never reached the Scheduler.
    """
    return {"available_models": [m.name for m in models]}


def build_heartbeat_payload(heartbeat: Heartbeat) -> dict[str, Any]:
    """Serialise a Heartbeat into the body of `POST /heartbeat`.

    The Scheduler's `Heartbeat` requires a `status` the Node's model has no field
    for, so it is injected here. See specs/real-heartbeat-metrics.md -- reporting a
    real status is a known gap, not something this function decides.
    """
    payload = heartbeat.model_dump(mode="json")
    payload["status"] = "online"
    return payload


class SchedulerClient:
    """Client responsible for all communication with the Scheduler."""

    def __init__(self, settings: Settings, client: httpx.AsyncClient | None = None) -> None:
        """Initialize the SchedulerClient.

        Args:
            settings: Loaded configuration settings.
            client: Optional pre-configured HTTPX async client to use.
        """
        self.base_url = settings.scheduler_url.rstrip("/")
        self.client = client
        self.timeout = 5.0
        self.network_auth_token = settings.network_auth_token
        # Decision D9. Two secrets, two meanings: `fleet_token` gets us admitted,
        # `network_auth_token` is who we are. Falling back to the latter keeps a
        # single-secret install working -- against a Scheduler with no fleet token
        # configured the admission header is not compared at all.
        self.fleet_token = settings.fleet_token or settings.network_auth_token
        self.invite_code = settings.invite_code

    async def _send_request(
        self,
        method: str,
        path: str,
        json_data: dict[str, Any] | None = None,
    ) -> httpx.Response:
        """Send an HTTP request to the Scheduler and return its 2xx response.

        Args:
            method: HTTP method (POST, DELETE, etc.).
            path: Target endpoint path (e.g. '/nodes/register').
            json_data: Optional JSON body payload.

        Raises:
            SchedulerError: If the request fails due to connection issues,
                timeouts, or non-2xx response status codes.
        """
        url = f"{self.base_url}{path}"
        headers = {}
        if self.fleet_token:
            headers["X-Network-Auth-Token"] = self.fleet_token
        # This node's own secret, which the Scheduler stores and never compares
        # (decision D9). Sent separately from the admission token above because one
        # header answering both questions made every node's credential the fleet
        # secret. Sent on every request rather than only on register, for the same
        # reason the invite code is: one request-builder that cannot drift.
        if self.network_auth_token:
            headers["X-Node-Credential"] = self.network_auth_token
        # Sent on every request rather than only on register: harmless elsewhere,
        # and the alternative is a second request-builder that can drift from this
        # one. The Scheduler reads it on `/nodes/register` and nowhere else.
        if self.invite_code:
            headers["X-Invite-Code"] = self.invite_code

        # Both branches raised the same two errors in the same two ways. Kept as one
        # handler so a change to how failures are reported -- such as attaching the
        # status code -- cannot be made to one branch and forgotten on the other.
        try:
            if self.client is not None:
                response = await self.client.request(
                    method, url, json=json_data, headers=headers, timeout=self.timeout
                )
                response.raise_for_status()
            else:
                # A local Scheduler is never reached through HTTP_PROXY; a remote
                # https one still is, so a host behind a corporate proxy works (D21).
                async with httpx.AsyncClient(
                    timeout=self.timeout, trust_env=trust_env_for(url)
                ) as client:
                    response = await client.request(method, url, json=json_data, headers=headers)
                    response.raise_for_status()
        except httpx.HTTPStatusError as e:
            raise SchedulerError(
                f"Scheduler request {method} {path} failed with status "
                f"{e.response.status_code}: {e.response.text}",
                status_code=e.response.status_code,
            ) from e
        except httpx.RequestError as e:
            # No status code: the request never reached a responding Scheduler.
            raise SchedulerError(f"Scheduler request {method} {path} failed: {e}") from e
        return response

    async def register(self, node_info: NodeInfo) -> bool:
        """Register the Node with the Scheduler.

        Args:
            node_info: Identity and capability specifications of the Node.

        Returns:
            True if the Scheduler created the record, False if it answered 409
            because a record for this node_id already existed. A False here means
            the Scheduler is holding registration data written by an *earlier*
            process -- including a model catalogue that may since have changed --
            so the caller must push the current catalogue rather than assume the
            Scheduler's view matches this process. See
            specs/truthful-model-catalogue.md.

        Raises:
            SchedulerError: If registration fails for any reason other than 409.
        """
        payload = build_registration_payload(node_info)
        try:
            await self._send_request("POST", "/nodes/register", payload)
        except SchedulerError as e:
            if e.status_code == HTTPStatus.CONFLICT:
                logger.info("Node already registered with Scheduler.")
                return False
            raise
        return True

    async def update_models(self, node_id: str, models: list[ModelInfo]) -> None:
        """Replace the model catalogue the Scheduler holds for this node.

        Args:
            node_id: This node's identifier.
            models: The models Ollama currently has pulled.

        Raises:
            SchedulerError: If the update request fails.
        """
        await self._send_request(
            "PUT", f"/nodes/{node_id}/models", build_model_catalogue_payload(models)
        )

    async def heartbeat(self, heartbeat: Heartbeat) -> None:
        """Send a periodic heartbeat update to the Scheduler.

        Args:
            heartbeat: Heartbeat metrics representing current utilization.

        Raises:
            SchedulerError: If the heartbeat request fails.
        """
        await self._send_request("POST", "/heartbeat", build_heartbeat_payload(heartbeat))

    async def unregister(self, node_id: str) -> None:
        """Unregister the Node from the Scheduler.

        Args:
            node_id: Unique identifier of the Node to unregister.

        Raises:
            SchedulerError: If unregistration fails.
        """
        await self._send_request("DELETE", f"/nodes/{node_id}")

    async def contribution(self, node_id: str) -> dict[str, Any]:
        """Fetch what this node served and contributed, as the Scheduler recorded it.

        Authorised by this node's own credential (decision D15), which
        `_send_request` already sends on every request. No operator secret is
        involved, so a host that is not the operator can read its own figures.

        Raises:
            SchedulerError: If the request fails or the reply is not a JSON object.
        """
        path = f"/nodes/{node_id}/contribution"
        response = await self._send_request("GET", path)
        try:
            figures = response.json()
        except ValueError as e:
            raise SchedulerError(f"Scheduler reply to GET {path} was not JSON: {e}") from e
        if not isinstance(figures, dict):
            raise SchedulerError(f"Scheduler reply to GET {path} was not a JSON object.")
        return figures
