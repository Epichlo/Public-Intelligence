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

## What it costs

- **The Scheduler no longer sees the node's 401.** A request the node refuses (wrong
  token, node with no token) comes back unsigned, so the requester gets 502 rather
  than 401. The Scheduler cannot tell a genuine refusal from a forged one, so it
  reports the one thing it knows: the node did not give a valid answer.
- **A peer that can answer first can still deny service.** An impostor's unsigned
  reply now fails the request instead of being believed. It cannot inject data; it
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
  `MeshNodeError(status=502)`, and refuses a repeated chunk index.
- Tests: `packages/scheduler/tests/test_mesh_replies_are_signed.py` (red first),
  node protocol and server tests, `tests/test_wire_contract.py` (the node's real
  server into the Scheduler's real client), and an impostor queryable over a real
  router in `tests/test_mesh_inference_e2e.py`.
