# Spec: HTTPS for a non-local Scheduler URL (D12)

## What this does

A node refuses to start if `NODE_SCHEDULER_URL` is plain `http://` to a host that is
not on this machine or the local network, because the node sends its credential to
that URL. HTTPS, or a local host, is required; there is no opt-out.

## Done looks like

- [ ] `Settings(scheduler_url=...)` raises a `ValidationError` mentioning https for
      `http://` to public names and public / CGNAT / documentation addresses, and accepts
      `localhost`, loopback, RFC1918, ULA, link-local, single-label, `.local` and any
      `https://` URL — `packages/node/tests/test_scheduler_url_needs_https.py`, red before.
- [ ] The default (`http://localhost:8000`), the compose URL (`http://scheduler:8000`)
      and the installer defaults validate — `tests/test_shipped_scheduler_urls_validate.py`.
- [ ] `docs/OPERATING.md` and `docs/decisions/D12-https-off-the-local-network.md`.

## Out of scope

- `NODE_OLLAMA_HOST` (no credential is sent there).
- The Scheduler dialling nodes over HTTP at their registered address (not a configured
  URL; a separate question).
- Zenoh link encryption (see D13).

## Verification

```
./scripts/verify.sh
```

## Notes / open questions

- Single-label / `.local` names are trusted by name; see D12 "What it costs".
