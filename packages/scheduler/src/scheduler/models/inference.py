"""Bounds on requester-supplied inference text.

The `/infer` request and result models lived here until D20 removed the route;
`/v1/chat/completions` and `/v1/batch` import the bounds."""

# Bounds on requester-supplied text, which is relayed to a node verbatim. Generous
# against any real prompt (~50k tokens), far below a payload meant to exhaust memory.
MAX_PROMPT_CHARS = 200_000
MAX_MODEL_NAME_CHARS = 256
