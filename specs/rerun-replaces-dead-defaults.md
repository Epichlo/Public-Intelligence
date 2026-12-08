# Spec: A re-install replaces a known-dead network default

## What this does

Before decision D6 the installers wrote a Scheduler URL and a bootstrap router that
point at nothing: `https://scheduler-publicintelligence.onrender.com` and
`tcp/bootstrap.public-intelligence.net:7447` (a domain that was never registered).
A re-run keeps an existing `NODE_SCHEDULER_URL` and `NODE_BOOTSTRAP_ROUTERS` unless a
flag replaces them, so an old host kept the dead values through every upgrade.
Now a re-run that finds one of those values replaces it -- with the operator's
explicit value if one was given, otherwise with today's default -- and says so.

## Done looks like

- [ ] install.sh, re-run on a `.env` whose `NODE_SCHEDULER_URL` is the old Render URL
      or names `public-intelligence.net`, writes `http://localhost:8000` (or the
      `--scheduler-url` value) and prints a warning naming the dead value.
      Executed in a throwaway copy:
      `tests/test_installer_reruns_do_what_they_say.py`.
- [ ] Same for `NODE_BOOTSTRAP_ROUTERS` naming `public-intelligence.net`: the dead
      entries are dropped and any other router in the list is kept (`[]` when none
      is left), or the list is replaced by the `--bootstrap-router` value. A value
      that is not a flat list of strings becomes `[]`. (2026-11-24: the whole list
      used to become `[]`, which dropped an operator's own router beside a dead one.)
- [ ] A live operator value (any other URL) is still kept (existing test).
- [ ] install.ps1 does the same; checked statically (no pwsh here).
- [ ] D6's sentence "check old hosts by hand" is corrected.

## Out of scope

- Probing whether a URL answers. Only values this project itself once shipped as
  defaults, and knows are dead, are replaced.

## Verification

```
./scripts/verify.sh
```

## Notes / open questions

- Decided by the owner 2026-11-22. The DEAD_HOSTS ratchet in tests/test_installer_defaults.py exempts exactly one line per installer, the denylist definition, and test_the_dead_host_denylist_is_only_ever_matched pins that the list is read only by its matcher.
