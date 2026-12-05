# Spec: the walkthrough is a check the gate runs

## What this does

`scripts/verify_walkthrough.py` starts a real Scheduler process and a real Node
process on loopback and walks steps 2 to 6 of ROADMAP's Definition of Done: the node
registers, a developer gets a credential and streams a completion, the host reads its
request and credits, and the Scheduler restarts without losing either. The root test
suite runs it, so the gate fails when the walkthrough does.

Before this nothing ran the steps together. Its first runs found three defects no
existing test saw: the Scheduler's run command did nothing, `/v1/models` refused the
developer's credential, and streamed completions over the mesh delivered JSON frames.

## Done looks like

- [x] `scripts/verify_walkthrough.py` exits 0 and prints PASS for steps 2-6 with the
      stand-in Ollama. Run by `tests/test_v1_walkthrough.py`.
- [x] It uses only ephemeral loopback ports, a temporary directory, and its own
      freshly generated secrets; it reads no `.env`.
- [x] `--ollama-url` and `--model` run the same steps against a real Ollama.
- [x] Step 4's judgement refuses empty text, a missing `[DONE]`, a JSON frame, an
      in-band error and a wrong stand-in answer. `tests/test_v1_walkthrough.py`.
- [x] It says in its output what it does not prove.

## Out of scope

- Step 1, the installer. `scripts/verify_install.sh` runs it.
- Two machines, NAT, TLS, a real GPU, Windows. All UNVERIFIED; the script says so.
- The website. The host's view is read at the node's control API, which is what
  the dashboard's proxy calls; the browser page itself is not driven.

## Verification

```
.venv/bin/python -m pytest tests/test_v1_walkthrough.py -q
.venv/bin/python scripts/verify_walkthrough.py --ollama-url http://localhost:11434 --model llama3.2:1b
```

## Notes / open questions

- It runs inside `pytest (root e2e)` rather than as its own `verify.sh` step, so the
  gate script is untouched while the audit branch is editing it.
- The test is skipped on Windows, where process signalling differs. UNVERIFIED there.
