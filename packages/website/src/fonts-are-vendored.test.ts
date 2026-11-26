/**
 * The build needs no network for fonts.
 *
 * `next/font/google` downloads every font during `next build`, and the gate runs a
 * real `next build` (`src/dashboard-processes.test.ts`). Offline, the build failed
 * with "Failed to fetch `JetBrains Mono` from Google Fonts", so the gate needed the
 * network. The fonts are now vendored under `src/app/fonts/` with their SIL OFL
 * licences and loaded with `next/font/local`. This fails if a Google font import
 * comes back, or if a font file the layout names, or its licence, goes missing.
 */
import { existsSync, readFileSync, readdirSync, statSync } from "node:fs";
import { dirname, extname, join, relative, resolve, sep } from "node:path";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

const WEBSITE = fileURLToPath(new URL("..", import.meta.url));
const FONTS = join(WEBSITE, "src", "app", "fonts");
const LAYOUT = join(WEBSITE, "src", "app", "layout.tsx");
const CODE = new Set([".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts"]);
const NOT_SOURCE = new Set(["node_modules", ".next", ".git"]);

function codeFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((entry) => {
    const path = join(dir, entry);
    if (statSync(path).isDirectory()) return NOT_SOURCE.has(entry) ? [] : codeFiles(path);
    return CODE.has(extname(entry)) ? [path] : [];
  });
}

/** One licence file per vendored family, each the SIL Open Font License. */
const LICENCES: Record<string, string> = {
  "geist-latin.woff2": "OFL-Geist.txt",
  "cormorant-latin.woff2": "OFL-Cormorant.txt",
  "cormorant-italic-latin.woff2": "OFL-Cormorant.txt",
  "jetbrains-mono-latin.woff2": "OFL-JetBrainsMono.txt",
};

describe("fonts are vendored, not fetched at build time", () => {
  it("no shipped file imports next/font/google", () => {
    const offenders = codeFiles(WEBSITE)
      .filter((file) => !/\.(test|spec)\.[cm]?[jt]sx?$/.test(file))
      .filter((file) => readFileSync(file, "utf8").includes("next/font/google"))
      .map((file) => relative(WEBSITE, file).split(sep).join("/"));
    expect(offenders).toEqual([]);
  });

  it("the layout loads its fonts with next/font/local, from files that exist", () => {
    const layout = readFileSync(LAYOUT, "utf8");
    expect(layout).toContain('from "next/font/local"');
    const referenced = [...layout.matchAll(/["'](\.\/fonts\/[^"']+\.woff2)["']/g)].map((m) => m[1]);
    expect(referenced.length).toBeGreaterThanOrEqual(4);
    for (const rel of referenced) expect(existsSync(resolve(dirname(LAYOUT), rel)), rel).toBe(true);
  });

  it("every vendored font ships with its OFL licence", () => {
    const vendored = readdirSync(FONTS).filter((name) => name.endsWith(".woff2")).sort();
    expect(vendored).toEqual(Object.keys(LICENCES).sort());
    for (const font of vendored) {
      const licence = join(FONTS, LICENCES[font]);
      expect(existsSync(licence), licence).toBe(true);
      expect(readFileSync(licence, "utf8")).toContain("SIL Open Font License, Version 1.1");
    }
  });
});
