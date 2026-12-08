# Spec: a model no node advertises is a 404, not a 503

## What this does

A developer who names a model nobody hosts is told so with 404 `model_not_found`,
as OpenAI does, instead of 503. A model that is hosted but cannot be served right
now, and an empty fleet, stay 503. Decision record:
`docs/decisions/D16-unknown-model-is-404.md`.

## Done looks like

- [ ] With a node registered that does not list the model, `POST
      /v1/chat/completions` answers 404 with `error.code == "model_not_found"`,
      `error.param == "model"`, `error.type == "invalid_request_error"`, a message
      naming the model, and no other model's name —
      `packages/scheduler/tests/test_unknown_model_is_404.py`.
- [ ] With a node that lists the model but is not eligible, it answers 503 — same.
- [ ] With no node registered, it answers 503 — same, and the 4.3 test.
- [ ] Streamed requests get the same statuses — same.
- [ ] Both selection paths (scheduling engine, registry scan) agree — same.
- [ ] `openai` raises `NotFoundError` with `code == "model_not_found"` —
      `tests/test_openai_sdk.py`.
- [ ] `scripts/verify_walkthrough.py` step 3 expects 404.

## Out of scope

- `/v1/models/{id}`, already 404. `/v1/batch`, 501.
- Remembering models that used to be hosted. A model whose only host has gone is
  not in `/v1/models` and is a 404.
- `Retry-After` on the 503.

## Verification

```
(cd packages/scheduler && ../../.venv/bin/python -m pytest tests/test_unknown_model_is_404.py tests/test_graceful_degradation.py -q)
./scripts/verify.sh
```

## Notes / open questions

- "Not eligible" in the test is a quarantined node, the one filter that is a
  fact about the node rather than about telemetry.
