/**
 * The demo section quotes measurements; each must be the one scripts/bench.py wrote.
 */
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

import { BENCHMARK } from "./benchmark-data";

interface BenchRow {
  model: string;
  path: string;
  runs: number;
  ttft_ms_median: number;
  decode_tok_s_median: number;
}

const report = JSON.parse(
  readFileSync(fileURLToPath(new URL(`../../../../../${BENCHMARK.file}`, import.meta.url)), "utf8"),
) as { runs_per_cell: number; hardware: { logical_cpus: number }; results: BenchRow[] };

describe("BENCHMARK", () => {
  it("quotes every row of the measured report, rounded and nothing else", () => {
    expect(BENCHMARK.rows).toHaveLength(report.results.length);
    for (const row of BENCHMARK.rows) {
      const measured = report.results.find((r) => r.model === row.model && r.path === row.path);
      expect(measured, `${row.model} / ${row.path}`).toBeDefined();
      expect(row.ttftMs).toBe(Math.round(measured!.ttft_ms_median));
      expect(row.decodeTokS).toBe(Math.round(measured!.decode_tok_s_median * 10) / 10);
    }
  });

  it("names the run count and the hardware the report records", () => {
    expect(BENCHMARK.runsPerCell).toBe(report.runs_per_cell);
    expect(BENCHMARK.hardware).toContain(`${report.hardware.logical_cpus} vCPU`);
  });
});
