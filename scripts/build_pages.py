#!/usr/bin/env python3
"""Build the static copy of the website that GitHub Pages serves.

    python3 scripts/build_pages.py --out site/

The site is a Next.js server: its dashboard, playground and status pages reach a
Scheduler and a Node through same-origin API routes that hold their credentials
server-side (D17, D18). None of that can exist on a static host. So this builds a
throwaway copy of `packages/website` with the API routes and the middleware
removed, those three pages replaced by `components/runs-locally.tsx`, and Next set
to export static files under the Pages base path. The repository's own website is
never modified.

`node_modules` must already be installed in `packages/website`; the copy hard-links
it rather than symlinking, because Turbopack refuses a symlink that leaves the tree.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEBSITE = ROOT / "packages" / "website"
BASE_PATH = "/Public-Intelligence"

#: The pages that need the services, and what each becomes.
LOCAL_ONLY_PAGES = ("dashboard", "playground", "status")

NEXT_CONFIG = f"""\
import type {{ NextConfig }} from "next";

// Written by scripts/build_pages.py for the static GitHub Pages copy only.
const nextConfig: NextConfig = {{
  output: "export",
  basePath: "{BASE_PATH}",
  trailingSlash: true,
  images: {{ unoptimized: true }},
  poweredByHeader: false,
}};

export default nextConfig;
"""

PAGE = """\
import {{ RunsLocally }} from "@/components/runs-locally";

export default function Page() {{
  return <RunsLocally page="{name}" />;
}}
"""

SKIP = {"node_modules", ".next", "out", "coverage", "test-results"}


def prepare(copy: Path) -> None:
    """Make `copy` (a copy of the website) exportable: no server parts left in it."""
    shutil.rmtree(copy / "src" / "app" / "api")
    (copy / "src" / "middleware.ts").unlink()
    for test in [*copy.rglob("*.test.ts"), *copy.rglob("*.test.tsx")]:
        test.unlink()
    for name in LOCAL_ONLY_PAGES:
        page = copy / "src" / "app" / name / "page.tsx"
        for sibling in page.parent.iterdir():
            if sibling.is_file():
                sibling.unlink()
        page.write_text(PAGE.format(name=name), encoding="utf-8")
    for config in copy.glob("next.config.*"):
        config.unlink()
    (copy / "next.config.ts").write_text(NEXT_CONFIG, encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", type=Path, required=True, help="directory to write the site to")
    args = parser.parse_args(argv)
    if not (WEBSITE / "node_modules").is_dir():
        parser.error("run `npm ci` in packages/website first")

    with tempfile.TemporaryDirectory(prefix="pi-pages-") as scratch:
        copy = Path(scratch) / "website"
        shutil.copytree(WEBSITE, copy, ignore=lambda _dir, names: [n for n in names if n in SKIP])
        subprocess.run(
            ["cp", "-al", str(WEBSITE / "node_modules"), str(copy / "node_modules")], check=True
        )
        prepare(copy)
        env = {**os.environ, "NEXT_PUBLIC_BASE_PATH": BASE_PATH, "NEXT_TELEMETRY_DISABLED": "1"}
        subprocess.run(["npx", "next", "build"], cwd=copy, env=env, check=True)
        if args.out.exists():
            shutil.rmtree(args.out)
        shutil.copytree(copy / "out", args.out)
    (args.out / ".nojekyll").touch()
    pages = sorted(p.relative_to(args.out) for p in args.out.rglob("index.html"))
    print(f"{args.out}: {len(pages)} pages: {', '.join(str(p.parent) for p in pages)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
