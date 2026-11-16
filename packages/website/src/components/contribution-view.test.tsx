/**
 * What the host's "Contributed" panel renders (walkthrough step 5, ROADMAP 4.1).
 *
 * The helpers were tested and the markup was not: nothing checked that the panel
 * shows the credits, lists the request, or says "unavailable" instead of zero. This
 * renders the panel's view to a string with `react-dom/server`, which needs no
 * browser and no jsdom. It does not run effects, so the fetch and the ten-second
 * refresh are not exercised here, and nothing here is a browser.
 * See specs/dashboard-panel-is-rendered-in-a-test.md.
 */
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { ContributionSummary, ContributionView, type NodeUsage } from "./contribution-summary";

const NOW = 1_800_000_000_000;

const usage = (over: Partial<NodeUsage> = {}): NodeUsage => ({
  node_id: "node-1",
  credits_contributed: 0.42,
  credits_are_redeemable: false,
  totals_window: "recent",
  totals_window_size: 500,
  totals: { requests: 4, prompt_tokens: 40, completion_tokens: 123, failed_requests: 1 },
  recent: [
    {
      request_id: "chatcmpl-a",
      model: "llama3.2:1b",
      prompt_tokens: 7,
      completion_tokens: 31,
      duration_seconds: 1.26,
      succeeded: true,
      recorded_at: NOW / 1000 - 30,
    },
    {
      request_id: "chatcmpl-b",
      model: "llama3.2:1b",
      prompt_tokens: 7,
      completion_tokens: 0,
      duration_seconds: 0.4,
      succeeded: false,
      recorded_at: NOW / 1000 - 90,
    },
  ],
  ...over,
});

const render = (props: { usage: NodeUsage | null; error: string | null }) =>
  renderToStaticMarkup(createElement(ContributionView, { ...props, now: NOW }));

/** The text of the `<dd>` that follows a `<dt>` with this label. */
const figure = (html: string, label: string): string | undefined =>
  new RegExp(`<dt[^>]*>${label}</dt><dd[^>]*>([^<]*)</dd>`).exec(html)?.[1];

describe("ContributionView", () => {
  it("shows the credits, the request count and the tokens the node produced", () => {
    const html = render({ usage: usage(), error: null });

    expect(figure(html, "Credits")).toBe("0.42");
    expect(figure(html, "Requests")).toBe("4");
    expect(figure(html, "Tokens out")).toBe("123");
    expect(figure(html, "Failed")).toBe("25%");
  });

  it("lists each recent request with its model, size, time and result", () => {
    const html = render({ usage: usage(), error: null });
    const rows = html.split("<tr").slice(2); // [0] is before the table, [1] the header

    expect(rows).toHaveLength(2);
    expect(rows[0]).toContain("llama3.2:1b");
    expect(rows[0]).toContain(">31<");
    expect(rows[0]).toContain(">1.3s<");
    expect(rows[0]).toContain(">served<");
    expect(rows[1]).toContain(">failed<");
  });

  it("never shows a currency symbol and says credits are not redeemable", () => {
    const html = render({ usage: usage({ credits_contributed: 1500 }), error: null });

    expect(html).not.toMatch(/[$£€]/);
    expect(html).toContain("<strong>not redeemable</strong>");
    expect(html).toContain("Contributed");
    expect(html).not.toMatch(/earned/i);
  });

  it("labels the totals as a window, with its size", () => {
    const html = render({ usage: usage({ totals_window_size: 500 }), error: null });

    expect(html).toMatch(/most recent\s*(<!-- -->)?500(<!-- -->)?\s*requests, not\s+all time/);
  });

  it("shows a dash, not 0%, for a node that has served nothing", () => {
    const html = render({
      usage: usage({
        credits_contributed: 0,
        totals: { requests: 0, prompt_tokens: 0, completion_tokens: 0, failed_requests: 0 },
        recent: [],
      }),
      error: null,
    });

    expect(figure(html, "Failed")).toBe("—");
    expect(html).toContain("Nothing served yet");
    expect(html).not.toContain("<table");
  });

  it("says unavailable, and shows no figure at all, when the read failed", () => {
    const html = render({ usage: null, error: "unavailable (502)" });

    expect(html).toContain("Usage unavailable (502).");
    expect(html).toContain("not the same as zero");
    expect(html).not.toContain("<dd");
  });

  it("prefers the error to figures it may still be holding", () => {
    // A read that fails after one that worked: stale figures must not stay on
    // screen under a heading that says nothing is wrong.
    const html = render({ usage: usage(), error: "unavailable" });

    expect(html).not.toContain("<dd");
    expect(html).toContain("not the same as zero");
  });

  it("says how many requests predate exact token counts, and that credits are unaffected", () => {
    // specs/token-count-marker.md: an older Scheduler overstated streamed counts.
    const html = render({
      usage: usage({ requests_before_exact_token_counts: 3 }),
      error: null,
    });

    expect(html).toMatch(/>3(<!-- -->)? of these requests were recorded before/);
    expect(html).toContain("may be overstated");
    expect(html).toContain("Credits are unaffected");
  });

  it.each([[undefined], [0]])("says nothing about old token counts when none predate (%s)", (n) => {
    const html = render({
      usage: usage({ requests_before_exact_token_counts: n }),
      error: null,
    });

    expect(html).not.toContain("overstated");
  });

  it("shows at most ten requests", () => {
    const many = Array.from({ length: 25 }, (_, i) => ({
      ...usage().recent[0],
      request_id: `chatcmpl-${i}`,
    }));

    const html = render({ usage: usage({ recent: many }), error: null });

    expect(html.split("<tr").length - 2).toBe(10);
  });
});

describe("ContributionSummary", () => {
  it("renders as loading, not as zero, before the first read", () => {
    const html = renderToStaticMarkup(createElement(ContributionSummary, { nodeId: "node-1" }));

    expect(html).toContain("Loading");
    expect(html).not.toContain("<dd");
  });
});
