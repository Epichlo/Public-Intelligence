# Spec: finish-line presentation (ROADMAP E2–E5)

## What this does

Presents what exists at v1.1.0 without building anything new: a demo video recorded
from the running software, a benchmark of the gateway's overhead, a README for a
first-time reader, and a static copy of the website on GitHub Pages. Two defects
found while recording are fixed: the site footer claimed the MIT licence and version
0.1.0, and the playground scrolled the whole page to the bottom on load and on every
streamed token, pushing the reply out of view.

## Done looks like

- [x] The footer says Apache-2.0 and the version in `package.json`:
      `src/components/site-footer.test.tsx`.
- [x] The playground follows a streamed reply by scrolling its own thread, never the
      page: `src/components/playground/chat-messages.test.ts`.
- [x] `scripts/bench.py` times TTFT and the decode rate through the gateway and
      directly, refuses a sample it cannot time, and records the hardware:
      `tests/test_bench.py`; results in `docs/benchmarks/cpu-2026-12-10.json`.
- [x] The landing page quotes exactly those results:
      `src/components/landing/demo-reel.test.ts`.
- [x] `scripts/build_pages.py` exports the site with the API routes and middleware
      removed and the dashboard, playground and status pages replaced; run locally,
      it produced 11 static pages that load under `/Public-Intelligence/`.
- [x] `scripts/demo/` reproduces the video; README, `docs/LESSONS.md` and ROADMAP E1–E5
      say what was done.

## Out of scope

- No product features. N3 (TLS) and crossing a real router stay future work.
- Switching GitHub Pages on: it is a repository setting, which this session's GitHub
  access cannot change. The workflow fails its deploy job until it is on.
- The demo scripts have no unit tests. They are a recording rig, and each run is
  checked by looking at its output; `nat_scene.py` reuses `verify_nat.py`'s checks.

## Verification

```
./scripts/verify.sh
.venv/bin/python -m pytest tests/test_bench.py -q
(cd packages/website && npx vitest run)
.venv/bin/python scripts/build_pages.py --out /tmp/site
```

## Notes / open questions

- The benchmark ran on one machine, so it measures the software's overhead, not a
  network's. The README and the landing page both say so.
