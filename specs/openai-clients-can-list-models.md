# Spec: an OpenAI client can list models with its own credential

## What this does

A developer holding a requester credential can call `GET /v1/models`, which is the
first thing most OpenAI clients and tools do. Today that route accepts only the fleet
token, which a developer does not and must not hold, so `client.models.list()` answers
401 while `chat.completions.create()` with the same key works.

## Done looks like

- [x] `GET /v1/models` and `GET /v1/models/{id}` answer 200 to a valid requester JWT
      in `Authorization: Bearer`. `packages/scheduler/tests/test_models_accept_requester_credential.py`.
- [x] They still answer 200 to the fleet token (the website's proxy uses it).
- [x] No credential, a bad JWT, an expired JWT, and a bad JWT sent alongside a valid
      fleet token are all 401. A presented bearer token is never ignored.
- [x] With no verification key configured, a bearer token is 401 (fail closed).
- [x] The route-inventory ratchet recognises the new guard by name and stays green.
- [x] `scripts/verify_walkthrough.py` step 3 lists the node's model with the
      developer's credential, against real processes.

## Out of scope

- Per-tenant model visibility. Every credential sees the same model names.
- Any other fleet-token route. Only the two model reads change.

## Verification

```
.venv/bin/python -m pytest packages/scheduler/tests -q
.venv/bin/python scripts/verify_walkthrough.py
```

## Notes / open questions

- This does not reopen ROADMAP C10. C10 closed anonymous discovery on the grounds
  that anyone who should see the catalogue holds a credential from the operator. The
  credential a developer holds is the JWT; the route checked a different one.
