/**
 * The sandbox footer rendered "Docker Worktree Isolation: Active" and
 * "Privileges: Non-Root User" before the page had heard from the node at all.
 * Neither is a reading: the viewer receives log lines, not the sandbox's state,
 * and the node runs the container as the host's uid, which is root when the node
 * runs as root (packages/node/src/node/core/runtime.py, `run_sandbox` docstring).
 * The 512 MB and 60s limits are the sandbox's fixed design and may stay.
 */
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { SandboxLogViewer } from "./sandbox-log-viewer";

describe("SandboxLogViewer footer", () => {
  it("states design limits, not a live isolation or privilege status", () => {
    const html = renderToStaticMarkup(<SandboxLogViewer />);
    expect(html).not.toContain("Isolation: Active");
    expect(html).not.toContain("Privileges: Non-Root User");
    expect(html).toContain("512 MB");
  });
});
