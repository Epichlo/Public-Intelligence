# D16 — What does the gateway answer for a model no node serves?

*2026-11-15. Decided during the v1 completion work.*

## Question

`POST /v1/chat/completions` naming a model nobody hosts answered 503, the same
status as "nodes host it and none can take the request right now". OpenAI answers
404 with `code: "model_not_found"`. The two situations want different things from
the caller: a mistyped model name will never work, however often it is retried;
a busy fleet will.

The official `openai` SDK acts on the difference. It retries a 5xx (twice by
default) and does not retry a 404. So a typo cost three round trips and came back
as "service unavailable", which sends the developer to look at the network instead
of at the name.

## Decision

**A model that no registered node advertises is a 404 `model_not_found`. A model
that is advertised but cannot be served right now is a 503. An empty fleet is a
503.**

- 404, `error.code = "model_not_found"`, `error.param = "model"`,
  `error.type = "invalid_request_error"`: at least one node is registered and
  none of them lists the model. This is the same set `/v1/models` returns, so the
  rule a developer can check is "if it is not in `/v1/models`, it is a 404".
- 503: some registered node lists the model, and the matchmaker still found
  nobody (quarantined, stale, or filtered on capacity). Retrying is reasonable.
- 503: no node is registered at all. Every name is unknown then, and the fact
  worth reporting is that the fleet is down, not that the caller's name is wrong.
  An operator's alert on 5xx should fire for this; a 404 would hide an outage as
  the caller's mistake.

The refusal still never names a substitute model (ROADMAP 4.3).

## What it costs

- **A status code changes.** A client that matched 503 to detect "wrong model"
  now sees 404. Nothing in this repository did; `docs/OPERATING.md` records the
  change for anyone else.
- **A host going offline turns its models into 404s.** A model that worked a
  minute ago is "not found" once the only node listing it is evicted, and the SDK
  will not retry. That is what `/v1/models` says at that moment too, so the two
  agree; it is still a transient condition reported with a permanent-looking
  status. Accepted: the alternative is remembering models no node offers.
- **The empty-fleet case is not the `/v1/models` rule.** `GET /v1/models/{id}`
  answers 404 on an empty fleet, because it is a lookup and the thing is not
  there. A completion on an empty fleet answers 503. One sentence of
  inconsistency, chosen so that an outage is a 5xx.
- **It tells a credential holder whether a name is hosted.** `/v1/models` already
  lists every name to the same caller, so nothing new is disclosed.

## What in the code changes

- `packages/scheduler/src/scheduler/api/openai.py`: when matchmaking finds no
  node, the gateway asks the registry whether any node advertises the model and
  raises 404 or 503 accordingly. The fallback registry scan does the same.
- `packages/scheduler/src/scheduler/api/errors.py`: an error can carry
  `code` and `param`; the envelope reports them.
- `packages/scheduler/tests/test_unknown_model_is_404.py`, and the 4.3 test that
  pinned 503 for this case now pins 404 and still asserts no substitute is named.
- `scripts/verify_walkthrough.py` step 3 and `tests/test_openai_sdk.py` expect
  404 / `openai.NotFoundError`.
