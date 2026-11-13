# Spec: chat and model errors have the shape OpenAI clients read

## What this does

When a request to the gateway fails, the body carries `error.message`, `error.type`
and `error.code`, which is where every OpenAI client looks. Today it carries only
FastAPI's `detail`, so the official SDK reports `Error code: 503 - {'detail': ...}`
and tools that read `error.message` show nothing. `detail` stays, unchanged, for the
website and anything else already reading it.

## Done looks like

- [x] A failed `/v1/chat/completions`, `/v1/models` or `/v1/models/{id}` request
      answers with `{"error": {"message", "type", "code", "param"}, "detail": ...}`.
      `packages/scheduler/tests/test_openai_shaped_errors.py`.
- [x] `error.message` is the same text as a string `detail`. Nothing is added that
      `detail` did not already disclose.
- [x] Status codes are unchanged. `type` follows the status: 401 and 403
      `authentication_error`, 429 `rate_limit_error`, other 4xx
      `invalid_request_error`, 5xx `server_error`.
- [x] A validation failure (422) keeps FastAPI's `detail` list and gets a one-line
      `error.message` naming the field, with `param` set to it.
- [x] Response headers set by the route (such as `Retry-After`) survive.
- [x] Every other route answers exactly as before, `/v1/batch` and
      `/v1/credentials` included. Same file, and the existing batch tests, untouched.
- [x] Checked against real processes with `scripts/verify_walkthrough.py`: an
      unknown model is refused with `error.message` set.

## Out of scope

- Changing any status code. An unknown model stays 503, as today, although OpenAI
  answers 404; that is a behaviour change for a separate decision.
- Errors that happen after a stream has opened. They stay in-band, as today.
- `/api/v1/tasks/*`, which is not the OpenAI surface.
- `/v1/batch`. It answers 501 and two existing tests pin its refusals to carry
  `detail` and nothing else, so a refusal cannot be read as a batch. Left alone.

## Verification

```
.venv/bin/python -m pytest packages/scheduler/tests -q
.venv/bin/python scripts/verify_walkthrough.py
```

## Notes / open questions

- Run by hand on 2026-11-13 with `openai` 3.50.0 against real processes: a refused
  request raised `InternalServerError` (503) carrying the Scheduler's message, and a
  bad key raised `AuthenticationError`. No test runs the SDK.
