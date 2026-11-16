# Spec: a failure after a stream has opened is an error event, not model text

## What this does

When a streamed chat completion fails part-way, the developer is told with an
`error` event, the way OpenAI does it, so a client raises instead of rendering the
failure as something the model said. Two things were wrong. The gateway sent the
failure as `delta.content` (`"\n[Error: ...]"`). And when the node or Ollama reported
a failure as a frame inside the stream (`{"error": ...}` from Ollama, or the node's
own `{"ok": false, "status": ..., "error": ...}`), the Scheduler did not recognise
it and passed the raw JSON to the developer as content, then finished with `[DONE]`
and credited the node.

## Done looks like

- [ ] A frame from a node that carries `error` and no `response`/`text` raises
      `NodeDispatchError` (502) from the token stream, over HTTP and over the mesh.
      The node's text goes to the log, never into the error's `detail` —
      `packages/scheduler/tests/test_in_stream_errors.py`.
- [ ] `POST /v1/chat/completions` with `stream: true`, when the node fails after the
      first token, ends with one `data: {"error": {"message", "type", "code",
      "param"}}` event. No chunk's `delta.content` mentions the error, there is no
      `[DONE]`, and tokens sent before the failure are still delivered — same file.
- [ ] An unexpected exception gives the same event with a fixed message; its text
      is not in the body — same file, and the existing M-16f2614909 test still holds.
- [ ] Such a request is metered `succeeded=False` and credits nobody — same file.
- [x] A node's failure text never reaches the requester, on any path: mesh and
      HTTP, streamed (before and after the first token) and not, the gateway and
      `/infer`. Each case sends a marker through the real route —
      `packages/scheduler/tests/test_node_text_is_not_relayed.py`. Red first on the
      five mesh cases; red again with the fix removed.
- [ ] The website's `parseSseLine` returns the error message for an error event and
      the playground shows it as an error, not in the transcript —
      `packages/website/src/lib/sse.test.ts`.
- [ ] The `openai` SDK raises `APIError` on it — `tests/test_openai_sdk.py`
      (specs/openai-sdk-in-the-gate.md).

## Out of scope

- The HTTP status. Headers are sent before the first token; a mid-stream failure
  cannot change them. It stays 200.
- Failures before the first token. Those already answer with a real status and an
  `error` object (specs/openai-shaped-errors.md).
- Changing what the node emits. Nodes already installed keep working; the
  Scheduler recognises what they send today.
- A model whose own output is a line of JSON with an `error` key, sent by a node
  that streams bare text over HTTP. That is read as a failure. No node in this tree
  streams bare text over HTTP; the mesh path only parses chunks that start `data: `.

## Verification

```
(cd packages/scheduler && ../../.venv/bin/python -m pytest tests/test_in_stream_errors.py tests/test_graceful_degradation.py -q)
npm --prefix packages/website test
./scripts/verify.sh
```

## Notes / open questions

- The event carries `detail` from `NodeDispatchError`, which this module already
  treats as safe to return.
- **"Nothing the node said is relayed" was written here and was false** (independent
  verifier, 92302ee). It held for an error *frame inside a chunk*. It did not hold for
  the node's own signed mesh reply `{"ok": false, "error": ...}`: that string became
  `MeshNodeError(str(error))`, then `NodeDispatchError(str(e))`, then the requester's
  `detail` or `error` event, before the first token and after it, on
  `/v1/chat/completions` and on `/infer`. A node sends
  `f"Node inference failed: {e}"`, so a host's exception text reached requesters.
  Fixed 2026-11-16: `node_dispatch._mesh_node_failed` logs the text and returns
  `The compute node failed (status N).` The HTTP path already did this.
- The mesh path keeps the status the node signed (a 404 for an unpulled model stays
  404); the HTTP path turns every node status into 502 (M-83f6e7c911). That
  difference is older than this spec and is not changed here. A node that signs a
  401 or a 429 over the mesh is still reported with that status.
- A client that ignored `finish_reason: "error"` and looked for `[Error:` in the
  text will no longer find it. `scripts/verify_walkthrough.py` checks for both.
