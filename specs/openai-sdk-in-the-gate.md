# Spec: the gate runs the `openai` SDK against the gateway

## What this does

The gateway is described as OpenAI-compatible, and the client that means in
practice is the official `openai` Python SDK. Its results were run by hand once
and recorded in ROADMAP with no test behind them; the independent verifier
refused that as evidence. This puts the SDK, at a pinned version, in the dev
dependencies and runs it in the root suite against a real Scheduler process and a
real Node process.

## Done looks like

- [ ] `openai` is in `packages/scheduler`'s `dev` extra at an exact version, and a
      test fails if the installed SDK is not that version.
- [ ] `tests/test_openai_sdk.py` starts a Scheduler, a Node and the stand-in
      Ollama as processes and, through `openai.OpenAI(base_url=..., api_key=...)`:
      `models.list()` names the host's model; a chat completion returns the
      stand-in's deterministic text with `finish_reason == "stop"` and a usage
      block; a streamed one delivers the same text in more than one piece with no
      frame in it; a model nobody serves raises `APIStatusError` whose message
      names the model; a key that is not a credential raises
      `AuthenticationError`.
- [ ] A stream that fails after its first token raises `openai.APIError` in the
      SDK, and the token before it was delivered (specs/in-stream-errors.md).
- [ ] The suite runs inside `./scripts/verify.sh` (root e2e step), so CI runs it.
- [ ] ROADMAP's "run by hand, once" paragraph no longer lists the SDK.

## Out of scope

- Other SDKs (Node, Go), LangChain, or any tool built on the SDK. UNVERIFIED.
- Embeddings, tools/function calling, `n > 1`, logprobs, the Responses API. The
  gateway does not implement them and this does not test how it refuses them.
- A real Ollama. The gate uses the stand-in; `scripts/verify_walkthrough.py
  --ollama-url` remains the way to run against a real one, and it does not use
  the SDK.
- Windows: the process harness uses POSIX signals. Skipped there, so UNVERIFIED.

## Verification

```
.venv/bin/python -m pytest tests/test_openai_sdk.py -q
./scripts/verify.sh
```

## Notes / open questions

- The in-stream failure test is in process (the SDK's HTTP transport is pointed
  at the app), because the stand-in Ollama cannot be told to fail part-way and
  `scripts/spoof_ollama.py` is being edited on the audit branch.
- A new SDK major could change what it raises. The pin is exact for that reason;
  moving it is a deliberate change with this suite as its check.
