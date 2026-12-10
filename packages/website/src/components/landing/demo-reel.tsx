import { BENCHMARK } from "./benchmark-data";

/** Where the site is served from: "" locally, "/Public-Intelligence" on GitHub Pages. */
const BASE = process.env.NEXT_PUBLIC_BASE_PATH ?? "";

export function DemoReel() {
  return (
    <section id="demo" className="border-b hairline bg-iron text-lead">
      <div className="mx-auto max-w-6xl px-6 py-24">
        <div className="flex flex-col gap-4 border-b hairline pb-8 md:flex-row md:items-end md:justify-between">
          <div>
            <p className="font-terminal text-[0.7rem] uppercase tracking-[0.3em] text-amber">
              Watch &nbsp;/&nbsp; 2 min 28 s
            </p>
            <h2 className="mt-4 max-w-xl font-editorial text-4xl font-medium leading-tight sm:text-5xl">
              The real software, running.
            </h2>
          </div>
          <p className="max-w-xs font-terminal text-xs leading-relaxed text-concrete">
            Recorded from the running system on one machine. The NAT in it is simulated with
            Linux network namespaces; a consumer router has not been crossed yet. Captions were
            added. Nothing else was.
          </p>
        </div>

        <video
          className="mt-10 w-full border hairline"
          controls
          preload="metadata"
          playsInline
          poster={`${BASE}/media/poster.png`}
        >
          <source src={`${BASE}/media/demo.mp4`} type="video/mp4" />
          <a href={`${BASE}/media/demo.mp4`}>Download the demo video (MP4)</a>
        </video>

        <div className="mt-16 grid gap-10 md:grid-cols-[0.8fr_1.2fr]">
          <div>
            <h3 className="font-editorial text-3xl font-medium leading-snug">
              What the gateway costs a request
            </h3>
            <p className="mt-4 text-sm leading-relaxed text-concrete">
              The same streamed completion, sent {BENCHMARK.runsPerCell} times to Ollama directly
              and through the gateway, which dispatches it to a node over the mesh. Both ran on
              one machine, so this is the software&apos;s overhead, not a network&apos;s:
              about 15 ms on the first token, and nothing measurable on the decode rate.
            </p>
            <p className="mt-4 font-terminal text-[0.65rem] uppercase tracking-[0.18em] text-concrete">
              {BENCHMARK.hardware} &middot; medians &middot; {BENCHMARK.file}
            </p>
          </div>
          <table className="w-full border-collapse font-terminal text-xs">
            <thead>
              <tr className="border-b hairline text-left uppercase tracking-[0.16em] text-concrete">
                <th className="py-3 pr-4 font-normal">Model</th>
                <th className="py-3 pr-4 font-normal">Path</th>
                <th className="py-3 pr-4 text-right font-normal">First token</th>
                <th className="py-3 text-right font-normal">Decode</th>
              </tr>
            </thead>
            <tbody>
              {BENCHMARK.rows.map((row) => (
                <tr key={`${row.model}-${row.path}`} className="border-b hairline">
                  <td className="py-3 pr-4">{row.model}</td>
                  <td className={`py-3 pr-4 ${row.path.startsWith("through") ? "text-amber" : ""}`}>
                    {row.path}
                  </td>
                  <td className="py-3 pr-4 text-right tabular-nums">{row.ttftMs} ms</td>
                  <td className="py-3 text-right tabular-nums">{row.decodeTokS} tok/s</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </section>
  );
}
