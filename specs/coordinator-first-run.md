# Spec: the coordinator starts with one command

## What this does

An operator can set up and start a Scheduler without knowing its settings by heart.
`scripts/setup_coordinator.py` generates the fleet token, the operator token and the
JWT keypair, and writes them to an environment file the Scheduler reads.
`python -m scheduler.main` then actually serves; today it imports the app and exits 0.

## Done looks like

- [x] `python -m scheduler.main --host 127.0.0.1 --port <p>` serves `/health` on that
      port. Covered by `tests/test_setup_coordinator.py`, which starts the process.
- [x] With no flags it binds `SCHEDULER_HOST` / `SCHEDULER_PORT`. Covered by a
      Scheduler unit test of the argument defaults.
- [x] `SCHEDULER_JWT_PUBLIC_KEY_PATH` (and `_SECONDARY`) name a PEM file; the gateway
      verifies tokens against it. Covered in `packages/scheduler/tests`.
- [x] A path that is set but unreadable stops the Scheduler at startup with a message
      naming the variable and the path. It does not start with the gateway closed.
- [x] Setting both the value and the path form of one key is a startup error.
- [x] `scripts/setup_coordinator.py --dir <d>` writes `<d>/.env` at mode 0600 with the
      five settings, creates the keypair if missing, and prints no secret. A second run
      changes nothing and exits 1 saying the file exists.
- [x] A Scheduler started from that directory issues a credential on
      `POST /v1/credentials` and honours it on `/v1/chat/completions`, and refuses a
      bad one. Covered by `tests/test_setup_coordinator.py`. (Signing with
      `scripts/mint_token.py` against the same key files is not run by a test.)

## Out of scope

- A daemon manager for the Scheduler (start/stop/status). The run command is printed.
- TLS. D12 requires it off the local network; a reverse proxy supplies it.
- Rotating the tokens the script generated. Re-running never overwrites.
- Windows. The script is plain Python and should run there; that is UNVERIFIED.

## Verification

```
.venv/bin/python -m pytest packages/scheduler/tests -q
.venv/bin/python -m pytest tests/test_coordinator_first_run.py -q
./scripts/verify.sh
```

## Notes / open questions

- The value form `SCHEDULER_JWT_PUBLIC_KEY` stays. A public key in an environment
  variable is not a leak, and existing deployments and the compose file use it.
- The environment file holds the fleet and operator tokens by value. That is what the
  Scheduler reads today; the file is 0600 and `.env` is git-ignored.
