# Spec: `max_tokens` reaches Ollama

## What this does

The gateway accepted `max_tokens` and forwarded it nowhere, so a developer's cap,
and the dashboard's 1024-token cap on the operator's playground identity (D17), bound
nothing. After this the Scheduler sends it to the node on both transports, streaming
and not, and the node passes it to Ollama as `options.num_predict`.

## Done looks like

- [ ] HTTP `/infer` bodies carry `max_tokens` when set and omit it when not, streaming
      and non-streaming. (`packages/scheduler/tests/test_max_tokens_reaches_the_node.py`)
- [ ] Mesh requests carry it inside the signed digest: PROTOCOL_VERSION 3; stripping,
      adding or raising it breaks the signature; malformed values are 400.
      (`tests/test_mesh_digest_is_unambiguous.py`)
- [ ] Over a real Zenoh router the node's Ollama call receives it, both modes.
      (`tests/test_mesh_inference_e2e.py`)
- [ ] The Ollama client sends `options={"num_predict": n}` only when set; the node's
      request model bounds it 1..131072 like the gateway; the `/infer` memo keys on it.
      (`packages/node/tests/test_max_tokens_reaches_ollama.py`)
- [ ] The OpenAI SDK, against real Scheduler and node processes, sees the stand-in
      Ollama echo `num_predict`. (`tests/test_openai_sdk.py`, over the mesh)
- [ ] The same, with the Scheduler's mesh inference off so every request takes the
      HTTP dial, and the Scheduler's log showing it did.
      (`tests/test_max_tokens_over_http_e2e.py`)
- [ ] `docs/OPERATING.md` records the version bump; D17's claim is corrected.

## Out of scope

- `temperature`, also accepted and not forwarded. Not part of the verifier's finding.
- A real Ollama honouring `num_predict`. UNVERIFIED here; the stand-in only echoes it.
- Mixed-version fleets: v2 and v3 peers refuse each other (502), as v1/v2 did.

## Verification

```
(cd packages/scheduler && ../../.venv/bin/python -m pytest tests/test_max_tokens_reaches_the_node.py -q)
(cd packages/node && ../../.venv/bin/python -m pytest tests/test_max_tokens_reaches_ollama.py -q)
.venv/bin/python -m pytest tests/test_openai_sdk.py tests/test_max_tokens_over_http_e2e.py tests/test_mesh_inference_e2e.py tests/test_mesh_digest_is_unambiguous.py -q
./scripts/verify.sh
```

## Notes / open questions

- D13 signs replies over their whole canonical JSON; the request side signs a digest
  of named fields, which did not include `max_tokens`. That is why the version moved.
