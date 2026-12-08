# Spec: Scheduler API docs routes are off by default

## What this does

The Scheduler stops serving FastAPI's interactive documentation (`/docs`,
`/docs/oauth2-redirect`, `/redoc`) and its schema (`/openapi.json`) unless the
operator turns them on with `SCHEDULER_API_DOCS=true`. They answered anyone with no
credential, and nobody had decided they should. Turning them on logs a warning at
startup, the same way open registration does.

## Done looks like

- [ ] `create_app()` serves none of the four routes: each answers 404 with no
      credential (`packages/scheduler/tests/test_api_docs_off_by_default.py`).
- [ ] `create_app(api_docs=True)` serves `/openapi.json`, `/docs` and `/redoc`, and
      a startup with it on logs `api_docs_enabled` at warning level (same file).
- [ ] `Settings().api_docs` is `False` by default and `True` with
      `SCHEDULER_API_DOCS=true` (same file); the deployed `app` passes it through.
- [ ] `UNDECIDED_FRAMEWORK_ROUTES` is gone from
      `packages/scheduler/tests/test_read_surface_auth.py`; the stale-entry ratchet
      would fail if it were left with entries the app no longer serves.
- [ ] `docs/OPERATING.md` says the routes are off, how to turn them on, and that
      they are unauthenticated when on.

## Out of scope

- Authenticating the docs routes when they are on. On means local development; the
  warning says they are public.
- The website, which does not read `/openapi.json`.

## Verification

```
./scripts/verify.sh
```

## Notes / open questions

- Decided by the owner 2026-11-22 (off by default, opt-in flag, warning when on).
