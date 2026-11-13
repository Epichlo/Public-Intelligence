# Spec: a completion streamed over the mesh delivers text, not frames

## What this does

A developer who asks for `"stream": true` gets the model's words. Today, when the
request is dispatched over the mesh (the path a node behind NAT always takes), every
`delta.content` is a raw Ollama frame: `data: {"model":"llama3.2:1b","response":"Hi",
"done":false}`. The HTTP fallback unwraps those frames; the mesh path never did.

Found on 2026-11-13 by `scripts/verify_walkthrough.py` against a real Ollama: "Say
hello in five words" came back as 661 "tokens" of JSON. The mesh e2e test did not
catch it because its fake Ollama yields bare words, which the real client never does.

## Done looks like

- [x] `_iterate_mesh_stream` yields each frame's `response` text.
      `packages/scheduler/tests/test_mesh_stream_is_unframed.py` feeds it frames copied
      from what `node.clients.ollama.generate_stream` produces.
- [x] Whitespace inside a token survives (`" world"` keeps its leading space).
- [x] The final `done` frame, whose `response` is empty, adds no text.
- [x] A chunk that is not a `data:` frame passes through unchanged, so a node that
      sends bare text is still served.
- [x] The HTTP path's behaviour is unchanged: its existing tests pass untouched.
- [x] `scripts/verify_walkthrough.py` step 4 fails if the streamed text contains a
      frame, and passes against the stand-in and a real Ollama.

## Out of scope

- Changing what the node sends. Unwrapping on the Scheduler serves nodes already
  installed; a node-side change would need both ends upgraded together.
- Token accounting beyond what falls out of this: usage is estimated from generated
  characters, so it drops from frame length to text length. No formula changes.
- Non-streaming requests, which were never affected.

## Verification

```
.venv/bin/python -m pytest packages/scheduler/tests -q
.venv/bin/python scripts/verify_walkthrough.py
.venv/bin/python scripts/verify_walkthrough.py --ollama-url http://localhost:11434 --model llama3.2:1b
```

## Notes / open questions

- Credits already recorded for streamed requests were computed from duration, not
  tokens, so no balance is wrong. Recorded `completion_tokens` for past streamed mesh
  requests are inflated and are not rewritten.
