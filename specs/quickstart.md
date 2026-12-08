# Spec: a quickstart for the operator, the host and the developer

## What this does

`docs/QUICKSTART.md` gives the commands for the Definition of Done walkthrough, in
order, for each of the three people involved. Before it, the steps were spread over
`OPERATING.md`, script docstrings and installer help, and the root README describes
an archived project. The website's Contribute page gets the host's steps in place of
one sentence.

## Done looks like

- [x] `docs/QUICKSTART.md` exists and covers: coordinator setup and start, host
      install and the registration check, credential issue and an OpenAI client call,
      the host's dashboard, and the restart.
- [x] Every script, flag, route, setting and response field it names exists.
      `tests/test_quickstart_names_real_things.py` checks each against the code.
- [x] It states what was run (one machine, loopback) and what was not (second
      machine, NAT, TLS, `install.ps1`, the browser pages), and that the `openai`
      snippet was run by hand only.
- [x] `README.md` and `docs/OPERATING.md` link to it.
- [x] The Contribute page shows the host's steps and says credits are not redeemable.

## Out of scope

- Rewriting `README.md`. It records why the project was archived; that stays.
- A deployment guide for TLS or a reverse proxy.
- Screenshots.

## Verification

```
.venv/bin/python -m pytest tests/test_quickstart_names_real_things.py -q
(cd packages/website && npm test && npm run typecheck && npm run lint)
```

## Notes / open questions

- The test checks that names exist, not that the prose is right. The commands
  themselves are exercised by `scripts/verify_walkthrough.py` and
  `scripts/verify_install.sh`, except the `openai` snippet, which no test runs.
