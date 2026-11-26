# D20 — Who may call the Scheduler's `POST /infer`?

*2026-11-26. Decided by the owner (finding M-c1343d1cbd), recorded in an agent
session. D15–D18 are taken on the parallel `dev/v1-completion` branch and this branch
has D19, so this is D20.*

## Question

`POST /infer` selected a node and forwarded one prompt to it. It took the fleet token
(`X-Network-Auth-Token`), and every admitted node holds the fleet token (D9). So any
node could spend any other host's GPU, with no tenant, no rate limit and no usage
record. `/v1/chat/completions` does the same selection and dispatch
(`core/node_dispatch.py`, shared by both) behind a requester JWT, scoped to a tenant,
rate-limited and metered.

## Decision

`/infer` requires a requester credential: the same RS256 JWT and tenant check as
`/v1/chat/completions` (`verify_jwt`). Because it was redundant with the gateway, it is
removed rather than metered a second way: with that credential it answers **410 Gone**
with a pointer to `/v1/chat/completions`, reads no body, and dispatches nothing. The
fleet token alone, or no credential, is **401**.

Callers, grepped on 2026-11-26 before deciding:

- **The node** never calls the Scheduler's `/infer`. Its own `/infer` (port 8080, and
  the mesh queryable) is a different route on a different service and is unchanged;
  `packages/node/examples/demo.py` calls the node's.
- **The website's inference probe** (`/status`, via `app/api/status/route.ts`) did,
  with the fleet token. It now posts to `/v1/chat/completions` with a requester
  credential, by the chat proxy's rule: the caller's `Authorization` header, else
  `SCHEDULER_PLAYGROUND_JWT`, else 401. It is metered like any request.
- **Scheduler tests** that drove dispatch through `/infer` were removed; the same
  dispatch is covered through `/v1/chat/completions` in `test_mesh_dispatch_routing.py`.
- **Scripts and docs**: no script called it. The docs that described it now say it is
  gone.

## What it costs

- **The live deploy repo's probe breaks until it is changed the same way.**
  `../website-PublicIntelligence` is a separate repository and is not edited from
  here; its `/status` probe will read the 410's message.
- **A probe now needs a requester JWT.** A dashboard with no
  `SCHEDULER_PLAYGROUND_JWT` gets a 401 explaining what to configure, rather than a
  probe that ran as every node at once.
- **The probe no longer shows which node answered.** The gateway's response does not
  name the node, and adding that is not part of this decision.

## What changes in the code

- `packages/scheduler/src/scheduler/api/schedule.py`: `/infer` is `infer_is_gone`,
  `Depends(verify_jwt)`, always 410. `InferenceRequest` and `InferenceResponse` were
  only its models and are deleted; `models/inference.py` keeps the text bounds.
- `packages/website/src/app/api/status/route.ts`: the POST goes to
  `/v1/chat/completions`; the status page shows the model instead of a node id.
- Pinned by `packages/scheduler/tests/test_infer_needs_a_requester_and_is_gone.py`
  (fleet token 401, no credential 401, JWT 410 with the pointer, nothing dispatched)
  and `packages/website/src/app/api/status/route.test.ts`. The route-inventory
  ratchet (`test_read_surface_auth.py`) sees `/infer` as guarded by `verify_jwt`.
