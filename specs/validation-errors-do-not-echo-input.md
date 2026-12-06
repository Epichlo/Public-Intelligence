# Spec: a refused request is a 422 that does not repeat what was sent

## What this does

A request whose body fails validation gets a 422 naming the field and the reason,
on every route of both services. FastAPI's default 422 body repeats the client's
value back as `detail[].input`. Python's JSON parser accepts `NaN`, `Infinity` and
`-Infinity`, and reads `1e999` as infinity. A non-finite number in that echo cannot
be encoded, so the client got a 500 instead of a 422 (independent verifier,
2026-12-06). This held for any field the value landed in, numeric or not. The error
body now carries each error's `type`, `loc` and `msg` and nothing else.

## Done looks like

- [x] Every leaf of every body route on the Scheduler (`/v1/chat/completions`,
      `/v1/batch`, `/v1/credentials`, `/api/v1/tasks/submit`, `/schedule`,
      `/heartbeat`, `/nodes/register`, `PUT /nodes/{id}/models`) and on the node
      (`/infer`, `/api/v1/node/control`), and the whole body, given a raw `NaN`,
      `Infinity`, `-Infinity`, `1e999` or `-1e999`, answers 422 with no traceback.
      The one exception is a declared free-form value (`TaskSubmission.data`), which
      answers as the route does without it (501). Tests:
      `packages/scheduler/tests/test_non_finite_numbers_are_a_422.py` and
      `packages/node/tests/test_non_finite_numbers_are_a_422.py`. They post to the
      real apps and assert on the HTTP response.
- [x] Each template reaches its handler unmutated, so a 422 at a leaf is that
      leaf's validation and not some earlier refusal.
- [x] A wrongly typed value is not repeated in the 422 body. Each `detail` entry
      has exactly `type`, `loc` and `msg`. Same tests.
- [x] Numeric query parameters (`/usage?limit=`, the node's sandbox log `limit` and
      `max_events`) given the same tokens answer 422.
- [x] The gateway still adds the OpenAI `error` object (specs/openai-shaped-errors.md).
      Every other route keeps FastAPI's `{"detail": [...]}` shape, without `input`,
      `ctx` and `url`.

## Out of scope

- The sanitiser is not shared through `packages/shared`. That package holds code
  whose divergence fails silently (its README). A broken error body fails loudly,
  so each service keeps its own few lines.
- Rejecting non-finite tokens at JSON parse time. Where a model declares a value
  free-form, a non-finite one is valid there. No route echoes or stores it today.
- `msg` text written by our own validators may quote the value as a string (for
  example the node's branch-name check). A string always encodes, and those
  messages are ours.

## Verification

```
(cd packages/scheduler && ../../.venv/bin/python -m pytest tests -q)
(cd packages/node && ../../.venv/bin/python -m pytest tests -q)
./scripts/verify.sh
```
