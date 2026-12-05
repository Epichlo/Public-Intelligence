"""Chooses how to reach a node, and reaches it.

Two transports exist and they are not interchangeable:

- **Mesh (Zenoh query).** The only one that works for a node behind residential NAT. Used
  when the registry has *observed* that node on the mesh.
- **HTTP (dial `ip_address`).** Works for same-host and containerised deployments. For an
  installer-provisioned node `ip_address` is `127.0.0.1`, so this dials the Scheduler
  itself -- which is why it cannot be the only option. Kept as the fallback.

Both `openai.py` and `schedule.py` proxy to nodes, and ROADMAP 0.1 shipped half-fixed
because only one of them was updated. Routing lives here so there is one place to change
and one place to test.

See `specs/node-reachability.md`.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import AsyncExitStack
from typing import Any

import httpx
import structlog
from pi_shared.locality import host_is_local, trust_env_for

from scheduler.core.mesh_inference_client import MeshNodeError, MeshUnavailableError

logger = structlog.stdlib.get_logger()


class NodeDispatchError(Exception):
    """A node failed to serve a request, with the status the caller should report.

    Attributes:
        status: HTTP status for the response.
        detail: Message safe to return to the caller.
    """

    def __init__(self, detail: str, status: int = 502) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


class TokenStream:
    """Token strings from a node, whose `aclose()` releases the transport.

    A bare async generator runs its `finally` only once it has started, so an open
    mesh query or HTTP response handed back as one leaked when the caller closed it
    before the first token (M-bde89299ce). This closes the transport either way.
    `aclose()` is idempotent.
    """

    def __init__(
        self, tokens: AsyncGenerator[str, None], release: Callable[[], Awaitable[None]]
    ) -> None:
        self._tokens = tokens
        self._release = release
        self._closed = False

    def __aiter__(self) -> TokenStream:
        return self

    async def __anext__(self) -> str:
        return await self._tokens.__anext__()

    async def aclose(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            await self._tokens.aclose()
        finally:
            await self._release()


def node_infer_url(ip_address: str, node_api_port: int) -> str:
    """Build the HTTP `/infer` URL for a node from its address and the configured port.

    The address is never used as a URL. It used to be, whenever it began with
    http(s)://, which let a registering node choose the scheme, host, port and path of
    an authenticated request the Scheduler would send (audit finding M-c44962ddfb).
    `Node.ip_address` is validated as an IP or hostname at registration.

    Raises:
        NodeDispatchError: 502 when the address is off the local network. The dial
            is plain http:// and carries the node's credential and the prompt, so a
            public address would hand both to anyone on the path -- the Scheduler
            side of decision D12 (docs/decisions/D19-no-plaintext-dial-off-the-lan.md,
            audit finding M-f55f76a706). A node off the LAN is reached over the mesh.
    """
    if not host_is_local(ip_address):
        logger.warning("node_http_dial_refused_not_local", ip_address=ip_address)
        raise NodeDispatchError(
            "The compute node is not reachable over the mesh, and its address is off "
            "the local network, where plain HTTP would expose its credential.",
            status=502,
        )
    host = f"[{ip_address}]" if ":" in ip_address else ip_address  # IPv6 literal
    return f"http://{host}:{node_api_port}/infer"


def _payload(
    model: str,
    prompt: str,
    *,
    stream: bool,
    max_tokens: int | None,
    temperature: float | None = None,
) -> dict[str, Any]:
    """The node's `/infer` body. `max_tokens` and `temperature` only when set: absent is
    the node's default."""
    payload: dict[str, Any] = {"model": model, "prompt": prompt, "stream": stream}
    if max_tokens is not None:
        payload["max_tokens"] = max_tokens
    if temperature is not None:
        payload["temperature"] = temperature
    return payload


def _cache_scope(token: str | None, requester: str | None) -> str | None:
    """The node's memo scope for `requester`: a per-node pseudonym, never the id (D22).

    Keyed on the node's own token, so the host cannot read the tenant id out of it and
    cannot tell that two nodes served one tenant. None without both halves, and the
    node then memoises nothing for the request.
    """
    if not token or not requester:
        return None
    message = f"pi-cache-scope/v1\n{requester}".encode()
    return hmac.new(token.encode("utf-8"), message, hashlib.sha256).hexdigest()


def _node_failed(node_status: int, body: str) -> NodeDispatchError:
    """The error a requester sees when a node answers with a failure.

    The node is an untrusted party, so its body is logged, never relayed, and its
    status becomes 502: passing it through made a node answering 401 look like the
    gateway rejecting the caller's own credentials (audit finding M-83f6e7c911).
    """
    logger.warning("node_infer_failed", node_status=node_status, body=body[:2000])
    return NodeDispatchError(f"The compute node failed (HTTP {node_status}).", status=502)


def _mesh_node_failed(error: MeshNodeError) -> NodeDispatchError:
    """The error a requester sees when a node fails over the mesh.

    As with `_node_failed`: the text is the node's -- its `error` field, which is
    `f"Node inference failed: {e}"` on a real node -- so it is logged and never
    relayed. The status is kept: it is signed by the node (D13) and bounded to
    400-599 by the mesh client, and an unpulled model is the node's 404.
    """
    logger.warning("node_mesh_infer_failed", node_status=error.status, error=str(error)[:2000])
    return NodeDispatchError(f"The compute node failed (status {error.status}).", error.status)


def _raise_if_error_frame(parsed: dict[str, Any]) -> None:
    """Refuse a frame in which the node reports a failure instead of text.

    Ollama ends a stream that broke with `{"error": ...}`, and the node's HTTP
    `/infer` ends one with `{"ok": false, "status": ..., "error": ...}`. Neither
    carries `response`, so both fell through to "pass the frame along as text":
    the requester received the JSON as the model's words, then `[DONE]`, and the
    node was credited. See specs/in-stream-errors.md.

    A frame that has text is never read this way, whatever the text says.
    """
    if not parsed.get("error") or "response" in parsed or "text" in parsed:
        return
    # As with `_node_failed`: the node is untrusted, so what it said is logged and
    # not relayed.
    logger.warning("node_infer_stream_error_frame", error=str(parsed["error"])[:2000])
    raise NodeDispatchError("The compute node reported a failure while generating.", status=502)


def _resolve_token(registry: Any, node_id: str, settings: Any) -> str | None:
    """Return the credential to present to a node.

    Prefers the per-node token captured at registration (ROADMAP 0.1), falling back to a
    fleet-wide token for deployments configured that way.
    """
    token: str | None = registry.get_node_token(node_id) or settings.network_auth_token
    return token


def _use_mesh(registry: Any, node_id: str, settings: Any, mesh_client: Any) -> bool:
    """Decide whether to try the mesh for this node."""
    if mesh_client is None:
        return False
    if not getattr(settings, "mesh_inference_enabled", True):
        return False
    return bool(registry.is_mesh_reachable(node_id))


async def infer_once(
    *,
    registry: Any,
    settings: Any,
    mesh_client: Any,
    node_id: str,
    ip_address: str,
    model: str,
    prompt: str,
    max_tokens: int | None = None,
    temperature: float | None = None,
    requester: str | None = None,
) -> dict[str, str]:
    """Run one non-streaming inference on a node, over whichever transport works.

    `requester` is the tenant the answer is for. Over HTTP it scopes the node's
    completion memo, so one tenant is never served another's stored answer (D22).

    Returns:
        `{"model": ..., "response": ...}`.

    Raises:
        NodeDispatchError: The node could not serve the request. `status` carries the
            node's own status where it reported one.
    """
    token = _resolve_token(registry, node_id, settings)
    if not token:
        logger.warning("node_infer_no_credential", node_id=node_id)

    if _use_mesh(registry, node_id, settings, mesh_client):
        try:
            result: dict[str, str] = await mesh_client.infer(
                node_id=node_id,
                token=token or "",
                model=model,
                prompt=prompt,
                max_tokens=max_tokens,
                temperature=temperature,
            )
            logger.info("node_dispatch_mesh", node_id=node_id, model=model)
            return result
        except MeshNodeError as e:
            # The node answered. Retrying over HTTP would fail the same way and would
            # replace a precise status with a vague one.
            raise _mesh_node_failed(e) from e
        except MeshUnavailableError as e:
            logger.info("node_dispatch_mesh_unavailable", node_id=node_id, error=str(e))

    return await _http_infer_once(
        settings=settings,
        node_id=node_id,
        ip_address=ip_address,
        model=model,
        prompt=prompt,
        token=token,
        max_tokens=max_tokens,
        temperature=temperature,
        cache_scope=_cache_scope(token, requester),
    )


async def _http_infer_once(
    *,
    settings: Any,
    node_id: str,
    ip_address: str,
    model: str,
    prompt: str,
    token: str | None,
    max_tokens: int | None = None,
    temperature: float | None = None,
    cache_scope: str | None = None,
) -> dict[str, str]:
    """Dial the node's HTTP `/infer`."""
    url = node_infer_url(ip_address, settings.node_api_port)
    headers = {"X-Network-Auth-Token": token} if token else {}
    payload = _payload(model, prompt, stream=False, max_tokens=max_tokens, temperature=temperature)
    if cache_scope is not None:
        payload["cache_scope"] = cache_scope

    # A node on the local network is never dialled through HTTP_PROXY: the payload
    # is the requester's prompt (D21).
    async with httpx.AsyncClient(timeout=60.0, trust_env=trust_env_for(url)) as client:
        try:
            response = await client.post(url, json=payload, headers=headers)
        except httpx.RequestError as e:
            logger.error("node_infer_request_failed", url=url, error=str(e))
            # The exception names the node's internal URL; that stays in the log.
            raise NodeDispatchError("Could not reach the compute node.", status=502) from e

        if response.status_code != 200:
            raise _node_failed(response.status_code, response.text)

        # A 200 is still the node's word: a proxy page or a JSON list raised
        # JSONDecodeError / AttributeError here instead of a NodeDispatchError
        # (M-256d3090f5).
        try:
            data = response.json()
        except ValueError:
            data = None
        if not isinstance(data, dict):
            raise _node_failed(200, response.text)

    logger.info("node_dispatch_http", node_id=node_id, model=model)
    return {
        "model": str(data.get("model", model)),
        "response": str(data.get("response", "")),
    }


async def open_inference_stream(
    *,
    registry: Any,
    settings: Any,
    mesh_client: Any,
    node_id: str,
    ip_address: str,
    model: str,
    prompt: str,
    max_tokens: int | None = None,
    temperature: float | None = None,
) -> TokenStream:
    """Start a streaming inference and return an iterator of token text.

    The transport decision is made before this returns, so a caller that has not yet sent
    anything to the requester can still be handed a clean failure. Once iteration starts
    there is no falling back -- bytes may already be on their way out.

    Returns:
        A `TokenStream` of token strings, already stripped of any SSE framing. The
        caller must `aclose()` it, iterated or not.

    Raises:
        NodeDispatchError: The node reported a failure before producing any output,
            over either transport.
    """
    token = _resolve_token(registry, node_id, settings)
    if not token:
        logger.warning("node_infer_no_credential", node_id=node_id)

    if _use_mesh(registry, node_id, settings, mesh_client):
        try:
            stream = await mesh_client.open_stream(
                node_id=node_id,
                token=token or "",
                model=model,
                prompt=prompt,
                max_tokens=max_tokens,
                temperature=temperature,
            )
            logger.info("node_dispatch_mesh_stream", node_id=node_id, model=model)
            return TokenStream(_iterate_mesh_stream(stream), stream.aclose)
        except MeshNodeError as e:
            raise _mesh_node_failed(e) from e
        except MeshUnavailableError as e:
            logger.info("node_dispatch_mesh_unavailable", node_id=node_id, error=str(e))

    logger.info("node_dispatch_http_stream", node_id=node_id, model=model)
    return await _open_http_stream(
        settings=settings,
        ip_address=ip_address,
        model=model,
        prompt=prompt,
        token=token,
        max_tokens=max_tokens,
        temperature=temperature,
    )


def _mesh_chunk_tokens(chunk: str) -> list[str]:
    """The text carried by one mesh reply chunk.

    The node's mesh server forwards `OllamaClient.generate_stream` chunks as they
    are, and those are SSE frames: `data: {"model": ..., "response": "Hi", ...}`.
    The HTTP path has always unwrapped them (`_unframe`); this path did not, so over
    the mesh every `delta.content` a requester received was a frame of JSON rather
    than the model's words. See specs/mesh-streams-deliver-tokens.md.

    Unwrapped here, not on the node, so nodes already installed are served
    correctly without both ends upgrading together. A chunk that is not a `data:`
    frame is passed through untouched: it is already text, and guessing at JSON
    inside it would mangle a model that happens to be writing JSON.
    """
    if not chunk.startswith("data: "):
        return [chunk]

    tokens: list[str] = []
    for line in chunk.split("\n"):
        if not line.strip():
            continue
        clean = line[6:] if line.startswith("data: ") else line
        if clean.strip() == "[DONE]":
            continue
        try:
            parsed = json.loads(clean)
        except json.JSONDecodeError:
            tokens.append(clean)
            continue
        if isinstance(parsed, dict):
            _raise_if_error_frame(parsed)
            value = parsed.get("response", parsed.get("text", clean))
            if value:  # the closing `done` frame carries an empty response
                tokens.append(str(value))
        else:
            tokens.append(clean)
    return tokens


async def _iterate_mesh_stream(stream: Any) -> AsyncGenerator[str, None]:
    """Adapt a `MeshStream` to a plain token iterator.

    A `MeshNodeError` raised part-way through becomes a `NodeDispatchError` so callers
    have one exception type to handle regardless of transport.

    The `finally` is the leak guard: however this generator ends -- completed,
    node error, or the requester disconnecting and finalising it mid-stream --
    the underlying mesh query is abandoned, so its drain worker stops consuming
    the blocking reply iterator instead of stranding until the query timeout.
    """
    try:
        async for chunk in stream:
            for token in _mesh_chunk_tokens(chunk):
                yield token
    except MeshNodeError as e:
        raise _mesh_node_failed(e) from e
    finally:
        await stream.aclose()


async def _open_http_stream(
    *,
    settings: Any,
    ip_address: str,
    model: str,
    prompt: str,
    token: str | None,
    max_tokens: int | None = None,
    temperature: float | None = None,
) -> TokenStream:
    """Open the node's streaming HTTP `/infer` and check its status before returning.

    The request used to be sent lazily, on first iteration, so a node's 404 or an
    unreachable node surfaced as an error chunk inside a 200 rather than as the
    NodeDispatchError this module promises (M-5cd5093e3e).
    """
    url = node_infer_url(ip_address, settings.node_api_port)
    headers = {"X-Network-Auth-Token": token} if token else {}
    payload = _payload(model, prompt, stream=True, max_tokens=max_tokens, temperature=temperature)

    # Entered by hand rather than with `async with`, because the response must
    # outlive this function: the TokenStream's aclose() exits the stack.
    stack = AsyncExitStack()
    try:
        client = await stack.enter_async_context(
            httpx.AsyncClient(timeout=60.0, trust_env=trust_env_for(url))
        )
        response = await stack.enter_async_context(
            client.stream("POST", url, json=payload, headers=headers)
        )
    except httpx.RequestError as e:
        await stack.aclose()
        logger.error("node_infer_request_failed", url=url, error=str(e))
        # The exception names the node's internal URL; that stays in the log.
        raise NodeDispatchError("Could not reach the compute node.", status=502) from e
    except BaseException:
        await stack.aclose()
        raise

    if response.status_code != 200:
        try:
            error_text = await response.aread()
        finally:
            await stack.aclose()
        raise _node_failed(response.status_code, error_text.decode("utf-8", errors="ignore"))

    return TokenStream(_http_tokens(response), stack.aclose)


async def _http_tokens(response: httpx.Response) -> AsyncGenerator[str, None]:
    """Unwrap the node's HTTP `/infer` line framing into token strings.

    The node emits raw lines, optionally SSE-prefixed, optionally JSON, and prefixes the
    stream with a `session_id:` line when its Zenoh transport router is active. That
    unwrapping used to live in the gateway's SSE generator; it belongs with the transport
    that produces it, so the gateway sees the same clean token strings either way.
    """
    tokens = _unframe(response)
    try:
        async for token in tokens:
            yield token
    except httpx.RequestError as e:
        # A reset or read timeout part-way through escaped as a raw httpx exception,
        # which no caller handles (M-8910db62c0).
        logger.error("node_infer_stream_failed", error=str(e))
        raise NodeDispatchError("The compute node's stream broke off.", status=502) from e
    finally:
        await tokens.aclose()  # however this one ends, the inner one is closed too


async def _unframe(response: httpx.Response) -> AsyncGenerator[str, None]:
    async for line in response.aiter_lines():
        if not line.strip():
            continue

        clean = line[6:].strip() if line.startswith("data: ") else line
        if clean.startswith("session_id:"):
            continue
        # The SSE terminator is framing, not a token (M-93d0ad57f2).
        if clean == "[DONE]":
            continue

        try:
            parsed = json.loads(clean)
        except json.JSONDecodeError:
            yield clean
            continue

        if isinstance(parsed, dict):
            _raise_if_error_frame(parsed)
            value = parsed.get("response", parsed.get("text", clean))
            yield "" if value is None else str(value)
        else:
            yield clean
