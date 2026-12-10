/**
 * The footer states the licence and the version, and both are claims.
 *
 * It said "Released under the MIT License" while LICENSE was Apache-2.0, and
 * "VER_0.1.0" two releases after 0.1.0. Both now come from the files that decide
 * them, so they cannot drift again without this test failing.
 */
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { SiteFooter } from "./site-footer";

const read = (relative: string) =>
  readFileSync(fileURLToPath(new URL(relative, import.meta.url)), "utf8");

const footer = renderToStaticMarkup(<SiteFooter />);

describe("SiteFooter", () => {
  it("names the licence the repository is actually under", () => {
    expect(read("../../../../LICENSE")).toContain("Apache License");
    expect(footer).toContain("Apache-2.0");
    expect(footer).not.toContain("MIT");
  });

  it("shows the version package.json carries", () => {
    const { version } = JSON.parse(read("../../package.json")) as { version: string };
    expect(footer).toContain(`v${version}`);
    expect(footer).not.toContain("VER_0.1.0");
  });
});
