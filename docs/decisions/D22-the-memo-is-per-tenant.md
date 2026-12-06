# D22 — Whose answers may the node's completion memo share?

*2026-12-05. Found by the repository audit (finding M-0b5158c955).*

## Question

The node memoises whole completions on its HTTP `/infer` route, keyed on model,
prompt, token cap and temperature. Every request the Scheduler relays there carries
the same credential, the node's own token, so the memo could not tell one requester
from another. When tenant B asked a question tenant A had already asked, B got A's
stored answer. The content showed that someone had asked it, and so did the speed:
a memo hit returns in microseconds and a generation takes seconds.

## Decision

The memo is scoped per requester. Its key includes a **cache scope**, and a request
without one is not memoised at all.

1. The Scheduler's gateway passes the tenant id from the requester's JWT to the HTTP
   dispatch. The `/infer` body carries `cache_scope = HMAC-SHA256(node token,
   "pi-cache-scope/v1\n" + tenant_id)` in hex. It is keyed on the node's own token, so
   the host never sees the tenant id, and the same tenant has unrelated scopes on two
   nodes.
2. The node keys the memo on `cache_scope`. A request with no `cache_scope` is
   neither looked up nor stored. That covers the canary, a caller using the node token
   directly, and a Scheduler from before this change. **Fail closed:** a caller that
   does not say whose request it is shares nothing with anyone.
3. Only the non-streaming HTTP path sends it, because that is the only path with a
   memo. Mesh traffic was never memoised (see `node/core/completion_cache.py`) and
   streaming is not either, so the mesh protocol is unchanged.

## What it costs

- **Hit rate.** A question asked by two tenants is generated twice. The memo now
  only saves a tenant from repeating itself.
- **Accepted residual: inside one tenant, a hit still tells.** The scope is per
  tenant, not per person. Say two credentials of the same tenant send the same prompt
  to the same node, with the same model, token cap and temperature (0 or absent),
  within the memo's TTL (`NODE_COMPLETION_CACHE_TTL_SECONDS`, 600 s by default). The
  second caller gets the first caller's stored answer. The content and the speed
  (microseconds against seconds) show that someone in their tenant asked exactly
  that. We accept this because the tenant is already the unit of trust everywhere
  else: rate limits, metering and batch ownership all key on it, and
  `POST /v1/credentials` tells the operator that two developers who should not see
  each other's usage need different tenant ids. (Credit is not one of them: it
  accrues to the node that did the work, keyed on `node_id`, in
  `scheduler/api/openai.py` `ledger.record_host_contribution(node_id=node.node_id, ...)`.) Scoping on the JWT's `sub` would not
  close it reliably either. The operator sets `sub` per credential, it defaults to
  `"requester"`, and many credentials may share it. An operator who needs two people
  kept apart gives them two tenants. A host can turn the memo off with a TTL of 0.
  Going narrower would need a per-credential scope and a lower hit rate again, and
  nothing asks for that today. It is the behaviour
  `test_one_tenants_repeat_is_still_memoised` pins, so it is tested, not assumed.
- **A node owner's own direct calls are not memoised**, because they carry no scope.
  The owner can pass a `cache_scope` of their own choosing to opt in.
- **Mixed versions.** A new node behind an old Scheduler memoises nothing. An old node
  behind a new Scheduler ignores the unknown field (pydantic's default) and keeps the
  shared memo. That is a cross-tenant disclosure, so upgrade nodes along with the
  Scheduler, just as the mesh protocol change already requires (docs/OPERATING.md).
- **This does not hide prompts from the host.** The node runs the prompt and sees it.
  D22 is about one requester learning what another asked, not about the host.

## What changes in the code

- `scheduler.core.node_dispatch.infer_once(requester=...)` and `_cache_scope`.
  `scheduler.api.openai` passes `tenant_id`.
- `node.models.InferenceRequest.cache_scope` (1..128 chars, strict str).
  `node.api.inference.infer` memoises only a scoped request.
  `CompletionCache.lookup/insert(scope=...)`.
- Tests: `packages/node/tests/test_completion_cache_is_per_requester.py` (tenant B
  never gets tenant A's answer; one tenant's repeat still hits; unscoped is never
  memoised) and `packages/scheduler/tests/test_cache_scope_is_per_tenant.py` (two
  tenants, two scopes; the scope is not the tenant id and differs per node; no
  requester or no token means no scope; the gateway sends it).
