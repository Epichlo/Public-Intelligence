# Spec: a reply Ollama never finished is a failure

## What this does

Ollama ends every complete streamed reply with a line carrying `"done": true`.
The node did not look for it: a stream that simply stopped -- Ollama killed, the
connection closed half-way -- ended the node's stream normally, so the developer
got a cut-off answer followed by `[DONE]` and the host was credited for it. Now a
stream that ends without `done: true` raises `OllamaError`, which the node and the
Scheduler already turn into an in-stream error and no credit (F10).

## Done looks like

- [ ] `OllamaClient.generate_stream` against a real HTTP server on loopback that
      sends two `done: false` lines and then ends the response cleanly raises
      `OllamaError` after yielding them. (`packages/node/tests/test_unfinished_reply_is_a_failure.py`)
- [ ] The same when the server closes the socket mid-response (no chunked
      terminator).
- [ ] A reply that ends with `done: true` still yields every line and raises
      nothing.
- [ ] Nothing after the `done: true` line is required: a server that closes right
      after it is a success.

## Out of scope

- `scripts/spoof_ollama.py` learning to drop a connection. The audit branch edits
  that file; the test here uses its own loopback server instead. After the merge.
- The non-streaming `generate` path: Ollama returns one JSON object there, and a
  truncated body already fails to parse.
- A real Ollama being killed mid-reply. Not run here; the loopback server stands in.

## Verification

```
(cd packages/node && ../../.venv/bin/python -m pytest tests/test_unfinished_reply_is_a_failure.py -q)
./scripts/verify.sh
```

## Notes / open questions

- Whether a mesh reply that ends without the node's own terminal frame is also
  caught is the Scheduler's half; F10's tests cover the node's error frame, not
  silence. Not changed here.
