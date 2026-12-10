/**
 * Following a streamed reply must scroll the conversation, not the page.
 *
 * `ChatMessages` called `bottomRef.scrollIntoView()` on every message change.
 * `scrollIntoView` scrolls every scrollable ancestor, the window included, so on
 * load and on each streamed token the page jumped to the bottom and the reply being
 * streamed slid out of view above the prompt box. Only the thread's own container
 * may move.
 */
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

import { scrollToLatest } from "./chat-messages";

describe("scrollToLatest", () => {
  it("moves the thread container to its end", () => {
    const thread = { scrollTop: 0, scrollHeight: 900 };
    scrollToLatest(thread);
    expect(thread.scrollTop).toBe(900);
  });

  it("does nothing without a container", () => {
    expect(() => scrollToLatest(null)).not.toThrow();
  });
});

describe("ChatMessages", () => {
  it("never scrolls the page to follow the thread", () => {
    const source = readFileSync(
      fileURLToPath(new URL("./chat-messages.tsx", import.meta.url)),
      "utf8",
    );
    expect(source).not.toMatch(/\.scrollIntoView\(/);
  });
});
