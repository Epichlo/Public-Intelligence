"""Requesters must not receive internal error text or a node's raw response.

- The SSE stream put the text of ANY unexpected exception into the chunk sent to
  the requester (audit finding M-16f2614909).
- HTTP dispatch passed a node's raw response body and its status code, and the
  connection error with the node's internal URL, to the requester as "safe" detail
  (audit findings M-83f6e7c911, M-391e7c75b0). The node is an untrusted party; its
  status code also became the requester's (a node answering 401 made the gateway
  look like it rejected the caller's credentials).
"""

from unittest.mock import AsyncMock, patch

import httpx
import pytest

from scheduler.core.node_dispatch import NodeDispatchError, _http_infer_once

SECRET = "TRACEBACK /srv/internal token=s3cr3t"


class _Settings:
    node_api_port = 8080


async def _call() -> None:
    await _http_infer_once(
        settings=_Settings(),
        node_id="n1",
        ip_address="10.9.8.7",
        model="m",
        prompt="p",
        token="t",
    )


@pytest.mark.anyio
async def test_a_node_error_body_is_not_relayed_and_becomes_502() -> None:
    reply = httpx.Response(401, text=SECRET, request=httpx.Request("POST", "http://x"))
    with (
        patch.object(httpx.AsyncClient, "post", new=AsyncMock(return_value=reply)),
        pytest.raises(NodeDispatchError) as info,
    ):
        await _call()
    assert "s3cr3t" not in info.value.detail and "TRACEBACK" not in info.value.detail
    assert info.value.status == 502


@pytest.mark.anyio
async def test_a_connection_error_does_not_reveal_the_node_address() -> None:
    err = httpx.ConnectError("All connection attempts failed for http://10.9.8.7:8080/infer")
    with (
        patch.object(httpx.AsyncClient, "post", new=AsyncMock(side_effect=err)),
        pytest.raises(NodeDispatchError) as info,
    ):
        await _call()
    assert "10.9.8.7" not in info.value.detail
    assert info.value.status == 502
