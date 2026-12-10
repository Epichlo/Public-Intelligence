/**
 * The landing page's benchmark, copied from docs/benchmarks/cpu-2026-12-10.json,
 * which scripts/bench.py wrote. `demo-reel.test.ts` fails if a figure here stops
 * matching that file, so the page cannot quote a number nobody measured.
 */
export const BENCHMARK = {
  file: "docs/benchmarks/cpu-2026-12-10.json",
  hardware: "4 vCPU Intel Xeon @ 2.30 GHz, 15.7 GB RAM, no GPU",
  runsPerCell: 7,
  rows: [
    { model: "llama3.2:1b", path: "direct Ollama", ttftMs: 112, decodeTokS: 30.3 },
    { model: "llama3.2:1b", path: "through the gateway", ttftMs: 126, decodeTokS: 29.4 },
    { model: "qwen2.5:0.5b", path: "direct Ollama", ttftMs: 76, decodeTokS: 44.2 },
    { model: "qwen2.5:0.5b", path: "through the gateway", ttftMs: 91, decodeTokS: 45.9 },
  ],
} as const;
