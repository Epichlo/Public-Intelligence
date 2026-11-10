# D13 — Does the Scheduler believe whatever answers a mesh query?

*2026-11-10. Delegated by the owner; found by the repository audit (findings
M-3afdc606b9, M-365255e071, M-4d69734489, M-8e03a8befd).*

## Question

Mesh inference requests were signed (an HMAC keyed on the node's token, bound to a
nonce), but replies were plain JSON. Any mesh peer could declare a queryable on
another node's key and answer for it, and a router operator could rewrite replies in
flight. The Scheduler returned whatever came back as the node's completion — or its
error, with the status the forger chose.

## Decision

**Nodes sign every reply to a request they have verified; the Scheduler rejects
anything else.** Each result, stream chunk, terminator and error carries the
request's nonce and an HMAC-SHA256, keyed on the node's own token (the per-node
credential the Scheduler already holds), over a domain-separated message of node id,
nonce and the canonical JSON of the reply. This reuses the request-signing machinery
in `pi_shared.mesh_protocol`, so there is still exactly one copy.

The Scheduler verifies each reply against the nonce it generated and the token it
holds for that node. An unsigned, forged, tampered, cross-request or repeated reply is
a **node failure (502)**, never data, and never a reason to fall back to HTTP.

The node does **not** sign its refusal of a request that failed verification. Signing
for a nonce a stranger chose would make the node a signing oracle.

**A zenoh `reply_err` is an unauthenticated reply too** (independent verifier,
2026-11-10). The first cut still read one as "node unavailable" and fell back to HTTP.
Nothing signs a `reply_err`, any peer that can answer the query can send one, and our
node never does — so that rule let an attacker choose the transport: force a
downgrade to HTTP on demand, and steer traffic to whatever `ip_address` the node
registered. A narrower rule was considered (fall back only on a `reply_err` from the
Zenoh runtime itself) and rejected, because the Scheduler cannot tell who produced
one. It is now a node failure (502) like every other unsigned reply. **Only the
absence of any reply** — no queryable, the iterator ending, the first-reply deadline
— still means "unavailable" and permits the fallback, because silence is the one
outcome a peer cannot manufacture without also answering.

**A reply that is present but cannot be decoded is unauthenticated as well**
(independent verifier, second pass, 2026-11-10). `verify_reply` caught only
`JSONDecodeError`, but `json.loads` raises a plain `ValueError` for an integer past
the 4300-digit int/str conversion limit and `RecursionError` for deep nesting. Either
escaped to the drain's catch-all, read as "unavailable", and fell back to HTTP — the
same downgrade by another payload. The node's request decoder had the same narrow
catch — an escaped error sent no reply at all, which the Scheduler reads as silence.

**Every mesh decode boundary is total** (independent verifier, third pass,
2026-11-10). The second fix listed `ValueError`, `RecursionError` and `TypeError`,
and the next check found what the list missed: `"timestamp": 10**400` is an
`OverflowError` in `float()`, and a lone surrogate (`\ud800`) in `signature`, `nonce`,
`model` or `prompt` — or in a reply's `nonce` or `sig` — is a `UnicodeEncodeError`
when the field is encoded for the HMAC. The request one again meant no reply at all.
Listing types lost twice, so the rule is no longer a list:

- `verify_request`, `verify_reply` and `pi_shared.mesh_auth.open_envelope` each wrap
  their whole body in one `except Exception` that re-raises as their single
  documented error (`MeshRequestError` 400 / `MeshReplyError` / `MeshAuthError`)
  `from` the cause. `BaseException` (`KeyboardInterrupt`, `CancelledError`) still
  propagates. The 8 MiB size bound is still checked before parsing.
- Fields are validated before use rather than left to fail: a request timestamp is a
  finite int or float in `[0, 2**40]` (NaN previously *passed* the freshness window,
  since `abs(now - nan) > 30` is false — the signature still stopped it); `nonce`
  and reply `sig` are printable-ASCII tokens of 1–256 characters; `model` and
  `prompt` are `str` that UTF-8 can encode. A request `signature` that is not such a
  token is a wrong signature (401), as M-32c19b8cb6 settled; every other malformed
  field is a 400.
- The node answers every query it cannot verify. Its handler catches the documented
  error (unsigned reply with its status) and, separately, any other exception raised
  before verification completes (unsigned 500), because reading the payload is not
  inside `verify_request`.
- The client's drain still treats *any* exception from verifying a present reply as a
  502. That is now defence in depth, not the thing holding the rule.

A seeded fuzz test (`tests/test_mesh_decode_is_total.py`, 3,000 cases per decoder)
asserts the contract directly. Before the fix it found `OverflowError` and
`UnicodeEncodeError` escaping `verify_request` and `UnicodeEncodeError` escaping
`verify_reply`; with only the catch-alls removed it also finds `UnicodeDecodeError`
and `JSONDecodeError` escaping all three, so the wrappers are load-bearing.

## What it costs

- **The Scheduler no longer sees the node's 401.** A request the node refuses (wrong
  token, node with no token) comes back unsigned, so the requester gets 502 rather
  than 401. The Scheduler cannot tell a genuine refusal from a forged one, so it
  reports the one thing it knows: the node did not give a valid answer.
- **A peer that can answer first can still deny service.** An impostor's unsigned
  reply — or `reply_err` — now fails the request instead of being believed. It cannot inject data; it
  can make a request fail. Waiting past bad replies for a good one would trade that
  for timeouts and is not done.
- **Prompts are still readable on the mesh.** A rogue queryable on a node's key still
  *receives* the request, prompt included (M-4d69734489), and so does anyone reading
  a plaintext Zenoh link. Signing gives integrity, not confidentiality. Zenoh access
  control and TLS are their own piece of work. The token itself never crosses the
  wire in either direction (M-8e03a8befd), which was already true of requests.
- **Old nodes stop working over the mesh.** A node running a pre-D13 build answers
  unsigned, so mesh dispatch to it now fails. Both packages ship from this repository
  and change together.
- **Reordering is still tolerated, duplicates are not.** Zenoh gives no ordering
  guarantee, so an out-of-order chunk is still logged and delivered; a repeated chunk
  index can only be a replay and fails the stream.

## What changes in the code

- `pi_shared.mesh_protocol`: `encode_result`, `encode_chunk`, `encode_done` and
  `encode_error` take `node_id`, `nonce`, `token` and sign; `encode_unsigned_error`
  is the pre-verification refusal; `verify_reply` and `MeshReplyError` replace
  `decode_reply`; `MeshInferenceRequest` carries the verified nonce.
- `node.clients.mesh_inference_server` signs every reply to a verified request.
- `scheduler.core.mesh_inference_client` verifies every reply, maps failures to
  `MeshNodeError(status=502)`, and refuses a repeated chunk index. A `reply_err` is
  `MeshNodeError(502)` too, not `MeshUnavailableError`.
- Tests: `packages/scheduler/tests/test_mesh_replies_are_signed.py` (red first),
  node protocol and server tests, `tests/test_wire_contract.py` (the node's real
  server into the Scheduler's real client), and an impostor queryable over a real
  router in `tests/test_mesh_inference_e2e.py`. `tests/test_wire_contract.py` also
  has the node accept and sign a real reply that is then tampered with or re-signed
  under another key, so the signature comparison itself is exercised (the wrong-token
  case is refused by the node before anything is signed). `reply_err`:
  `test_mesh_replies_are_signed.py` (infer and stream) and
  `test_mesh_dispatch_routing.py::test_an_injected_reply_err_cannot_force_the_http_fallback`
  (the real client through the gateway: 502, HTTP never dialled).
  Undecodable replies: `test_mesh_dispatch_routing.py::test_an_undecodable_reply_cannot_force_the_http_fallback`
  and `..._first_chunk_cannot_force_the_http_stream_fallback` (4301-digit integer,
  1,000,000-deep nesting, and a reply over the size bound that is validly signed for
  the query, so only the bound refuses it), `tests/test_mesh_protocol_malformed.py`
  (request, reply and envelope decoders), and
  `test_mesh_inference_client.py::test_any_failure_verifying_a_present_reply_is_a_502_not_unavailable`
  (the drain's layer alone).
