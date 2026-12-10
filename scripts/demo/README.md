# The demo video, recorded from the running system

Everything in `docs/media/demo.gif` and the release's `demo.mp4` was produced by the
files here, from the real software. Nothing is mocked. The NAT scene's NAT is
simulated with Linux network namespaces, and it says so on screen.

| File | What it does |
|---|---|
| `stack.py` | Starts the real Scheduler, Node and dashboard against a real Ollama, warms the model, writes the run's addresses and tokens to a state file (mode 600). SIGUSR1 restarts the Scheduler on the same database. |
| `nat_scene.py` | `verify_nat.py`'s namespaces and NAT with a real `ollama serve` behind it; prints a viewer-friendly account and fails where the check would. Needs root. |
| `shell_scene.py` | Runs a scene's shell commands for real (`sdk`, `restart`); what is typed on screen is what ran. |
| `cast.py` | Records a command's output as timed events, like `asciinema rec`. |
| `player.html`, `card.html` | Replay a recording, or draw a title card, at any point in time. |
| `record.mjs` | Steps the player through time at 30 fps into frames; records the live dashboard and playground with Chrome's screencast. |
| `make_video.py` | Assembles the frames into `demo.mp4` (H.264, 1080p30), `demo.gif` and a poster. |

Timing is kept honest: streamed tokens play at the speed the model produced them, and
only idle waits longer than two seconds are shortened, which the video states in its
corner. Pauses between steps are real pauses the scene took (`DEMO_PACE`).

```bash
# Ollama running with llama3.2:1b pulled; run from the repository root.
.venv/bin/python scripts/demo/stack.py --state /tmp/stack.json &          # wait for "ready"
DEMO_PACE=1.6 .venv/bin/python scripts/demo/cast.py --idle-limit 2 --out nat.json \
  --title "Serving from behind a NAT" -- .venv/bin/python scripts/demo/nat_scene.py
.venv/bin/python scripts/demo/cast.py --idle-limit 2 --out sdk.json --title "The stock OpenAI SDK" \
  -- .venv/bin/python scripts/demo/shell_scene.py --state /tmp/stack.json sdk
node scripts/demo/record.mjs browser video/f_browser4 --state /tmp/stack.json
.venv/bin/python scripts/demo/cast.py --idle-limit 2 --out restart.json --title "Restart the Scheduler" \
  -- .venv/bin/python scripts/demo/shell_scene.py --state /tmp/stack.json restart
node scripts/demo/record.mjs frames video/s_nat --cast nat.json --meta '{"step":"01"}'
# ...likewise s_sdk, s_restart, and c_title / c_problem / c_end with --card
python3 scripts/demo/make_video.py video video/out
```
