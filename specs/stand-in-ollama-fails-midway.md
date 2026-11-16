# Spec: a stand-in Ollama that can fail part-way through a reply

## What this does

`scripts/spoof_ollama.py` can now break a reply half-way, the way a real Ollama
does when its runner dies: it sends the first part of the answer and then an
`{"error": ...}` line instead of the rest. The walkthrough uses that to send one
request that fails mid-stream through a real Scheduler process, a real Node
process and the mesh, and checks what the developer, the meter and the host each
see. Until now a mid-stream failure was only ever produced inside one process by a
mock.

## Done looks like

- [x] A prompt containing `[spoof-ollama:fail-midway]` makes `/api/generate`
      (streaming) send at least one `response` line and then one line
      `{"error": ...}` with no `done` line; with `"stream": false` it answers 500
      with `{"error": ...}`. Any other prompt is answered exactly as before —
      `tests/test_spoof_ollama.py`.
- [x] The node's real Ollama client, pointed at the stand-in, yields the first
      part and then raises `OllamaError` — `tests/test_spoof_ollama.py`.
- [x] `scripts/verify_walkthrough.py` has a step that sends that prompt as a
      streamed chat completion and requires: HTTP 200; at least one content chunk;
      a final `error` event; no `[DONE]`; none of the stand-in's error text (which
      carries a marker) anywhere in what the developer received; the newest usage
      record is this node's with `succeeded: false`; and the host's credit balance
      is what it was before the request.
- [x] The step's judgement is a separate function with tests showing it refuses
      each of: a `[DONE]`, no error event, no content before the error, the
      marker in the body — `tests/test_v1_walkthrough.py`.
- [x] With `--ollama-url` (a real Ollama) the step is reported as skipped, not
      passed.
- [x] `./scripts/verify.sh` runs it (the walkthrough is already a root test).

## Out of scope

- **A dropped connection.** Real Ollama can also just vanish mid-reply. The
  stand-in speaks HTTP/1.0, where a closed connection is how a complete body
  ends, so a drop would look like a clean finish to the node's client and would
  test nothing true. Doing it properly needs chunked encoding in the stand-in.
  Not built. Known gap: the node does not require a final `done: true` line, so
  whether a real truncated reply is reported as a failure is UNVERIFIED.
- Failing before the first token. That is an ordinary 5xx and already covered.
- The HTTP transport between Scheduler and Node. The walkthrough's node is on
  the mesh, so this step goes over the mesh. The HTTP path's handling of the
  same failure is tested in process (`test_in_stream_errors.py`,
  `test_node_text_is_not_relayed.py`).
- A real Ollama failing. Nothing here kills a real runner.

## Verification

```
.venv/bin/python -m pytest tests/test_spoof_ollama.py tests/test_v1_walkthrough.py -q
.venv/bin/python scripts/verify_walkthrough.py
./scripts/verify.sh
```

## Notes / open questions

- The trigger is in the prompt, not a second model name, so `/api/tags` and
  `/v1/models` are unchanged and no other test sees a different catalogue.
- The audit branch edits `scripts/spoof_ollama.py` (five lines). The change here
  is one new constant, one helper and one branch in `do_POST`.
