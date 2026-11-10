# Spec: nodes sign mesh replies (D13)

## What this does

Every mesh reply a node sends for a request it verified is signed with its own token
and bound to the request's nonce. The Scheduler rejects unsigned, forged, tampered,
cross-request or repeated replies as a node failure (502), so another mesh peer can
no longer answer in a node's name.

## Done looks like

- [ ] `packages/scheduler/tests/test_mesh_replies_are_signed.py` — unsigned completion,
      unsigned error, unsigned mid-stream chunk, wrong token, wrong node, replayed
      nonce, tampered body and repeated chunk are all `MeshNodeError(502)`; correctly
      signed replies and streams are returned. Red before.
- [ ] `packages/node/tests/test_mesh_inference_server.py` — replies to verified
      requests verify; the refusal of an unverified request carries no signature.
- [ ] `tests/test_wire_contract.py` — the node's real `ZenohInferenceServer` output is
      accepted by the Scheduler's real `MeshInferenceClient`, and refused under a
      token the Scheduler does not hold.
- [ ] `tests/test_mesh_inference_e2e.py` — an impostor queryable over a real router
      yields 502, never its forged text.
- [ ] Decision record `docs/decisions/D13-signed-mesh-replies.md`.

## Out of scope

- Confidentiality of prompts and completions on the mesh (Zenoh TLS / access control).
- Waiting past an invalid reply for a valid one (would trade DoS for timeouts).
- Strict in-order delivery of stream chunks (reordering stays logged, not refused).

## Verification

```
./scripts/verify.sh
```

## Notes / open questions

- Requests the node refuses now surface as 502, not 401; see D13 "What it costs".
