/**
 * What the static copy of the site (GitHub Pages) shows in place of the pages that
 * need a running Scheduler and Node: the dashboard, the playground and the status
 * page. Only `scripts/build_pages.py` uses it. Saying plainly that the page runs
 * on your own machine beats an empty dashboard that reads like an outage.
 */
const BASE = process.env.NEXT_PUBLIC_BASE_PATH ?? "";
const REPO = "https://github.com/Epichlo/Public-Intelligence";

const NAMES = {
  dashboard: "The host dashboard",
  playground: "The playground",
  status: "System status",
} as const;

export function RunsLocally({ page }: { page: keyof typeof NAMES }) {
  return (
    <main className="mx-auto max-w-5xl px-6 py-24 text-lead">
      <p className="font-terminal text-[0.7rem] uppercase tracking-[0.3em] text-amber">
        Runs on your machine
      </p>
      <h1 className="mt-4 font-editorial text-5xl font-medium leading-tight">{NAMES[page]}</h1>
      <p className="mt-6 max-w-2xl text-base leading-relaxed text-concrete">
        This page talks to a Scheduler and a Node that you run, through same-origin routes
        that hold their credentials server-side. A static copy of the site has neither, so
        here it is in the demo instead, recorded from the running system.
      </p>
      <video
        className="mt-10 w-full border hairline"
        controls
        preload="metadata"
        playsInline
        poster={`${BASE}/media/poster.png`}
      >
        <source src={`${BASE}/media/demo.mp4`} type="video/mp4" />
      </video>
      <p className="mt-8 text-sm text-concrete">
        To run it yourself, follow{" "}
        <a className="underline hover:text-lead" href={`${REPO}/blob/main/docs/QUICKSTART.md`}>
          the quickstart
        </a>
        .
      </p>
    </main>
  );
}
