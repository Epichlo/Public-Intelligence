# Spec: `temperature` reaches Ollama

## What this does

The gateway accepted `temperature` and sent it nowhere (audit M-cfea309e1b). So a
caller who asked for `temperature: 0` got Ollama's default sampling. After this the
Scheduler sends `temperature` to the node on both transports, streaming and not. The
node passes it to Ollama as `options.temperature`. The gateway refuses values that
OpenAI refuses.

## Done looks like

- [ ] `ChatCompletionRequest.temperature` defaults to `None` (absent means Ollama's
      default, the same rule as `max_tokens`). Values outside 0..2, NaN and inf are
      422. (`packages/scheduler/tests/test_temperature_reaches_the_node.py`)
- [ ] HTTP `/infer` bodies carry `temperature` when it is set and leave it out when
      it is not, streaming and non-streaming. (same file)
- [ ] Mesh requests carry it inside the signed digest, so the wire format changes and
      PROTOCOL_VERSION goes to 4. Stripping, adding or changing it breaks the
      signature. Malformed values are 400. (`tests/test_mesh_digest_is_unambiguous.py`)
- [ ] Over a real Zenoh router, the node's Ollama call receives it in both modes.
      (`tests/test_mesh_inference_e2e.py`)
- [ ] The Ollama client sends `options.temperature` only when it is set. The node's
      request model bounds it to 0..2 and refuses NaN/inf.
      (`packages/node/tests/test_temperature_reaches_ollama.py`)
- [ ] The `/infer` memo keys on temperature and does not memoise a request whose
      temperature is above 0. (same file)
- [ ] The stand-in Ollama echoes `[temperature=X]`. The OpenAI SDK sees it over the
      mesh (`tests/test_openai_sdk.py`) and over the HTTP dial
      (`tests/test_max_tokens_over_http_e2e.py`).
- [ ] `docs/OPERATING.md` records the bump from 3 to 4.

## Out of scope

- `top_p`, `seed`, `stop` and the other OpenAI sampling fields. Nobody reported them.
- A real Ollama honouring `temperature`. UNVERIFIED here: the stand-in only echoes it.
- Mixed-version fleets. v3 and v4 peers refuse each other (502), just as v2 and v3 did.

## Decision: the cache key and when to memoise

The memo key includes `temperature`. A request with `temperature > 0` is not memoised
at all, because sampled output is meant to differ between asks, and serving a stored
sample would quietly turn a sampling request into a deterministic one. Only `0` and
"absent" can be memoised, and they are separate entries. "Absent" stays memoised as
before, even though Ollama's own default samples too. Whether to memoise default
sampling at all is a separate policy question that this change does not decide.

## Verification

```
(cd packages/scheduler && ../../.venv/bin/python -m pytest tests/test_temperature_reaches_the_node.py -q)
(cd packages/node && ../../.venv/bin/python -m pytest tests/test_temperature_reaches_ollama.py -q)
.venv/bin/python -m pytest tests/test_mesh_digest_is_unambiguous.py tests/test_mesh_inference_e2e.py tests/test_openai_sdk.py tests/test_max_tokens_over_http_e2e.py -q
./scripts/verify.sh
```

## Notes / open questions

- The digest encodes temperature as one presence byte (0 = absent, 1 = present). When
  present, it is followed by the IEEE-754 binary64 big-endian value. Both sides convert
  to float before digesting, so a JSON `1` and `1.0` sign the same way.
