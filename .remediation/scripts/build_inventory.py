"""Phase 0: build .remediation/inventory.jsonl and .remediation/graph.json.

Deterministic and re-runnable: a cold successor runs this and gets byte-identical
output for the same tree, which is what makes the inventory a contract rather than
a recollection.
"""

from __future__ import annotations

import ast
import hashlib
import json
import re
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / ".remediation"

# Excluded from the line-by-line READ contract. Every entry still gets an inventory
# record; `read_contract: false` marks it as audited by tool, not by eye.
EXCLUDE_READ = {
    "packages/website/.aider.chat.history.md",
    "packages/website/.aider.input.history",
    "packages/website/.aider.tags.cache.v4/cache.db",
    "packages/website/.aider.tags.cache.v4/cache.db-shm",
    "packages/website/.aider.tags.cache.v4/cache.db-wal",
    "packages/website/package-lock.json",
}

LANG = {
    ".py": "python",
    ".ts": "typescript",
    ".tsx": "typescript-react",
    ".mts": "typescript",
    ".mjs": "javascript",
    ".js": "javascript",
    ".sh": "shell",
    ".ps1": "powershell",
    ".md": "markdown",
    ".json": "json",
    ".yml": "yaml",
    ".yaml": "yaml",
    ".toml": "toml",
    ".css": "css",
    ".svg": "svg",
    ".service": "systemd",
    ".typed": "marker",
    ".example": "dotenv-example",
    ".db": "sqlite",
    ".db-shm": "sqlite",
    ".db-wal": "sqlite",
    ".gitkeep": "marker",
    ".gitignore": "gitignore",
    ".gitattributes": "gitattributes",
    ".history": "text",
    ".v4": "binary",
}


def git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout


def tracked_files() -> list[str]:
    return sorted(p for p in git("ls-files").splitlines() if p)


def last_modified_map(paths: set[str]) -> dict[str, dict[str, str]]:
    """One `git log` walk instead of one invocation per file."""
    out: dict[str, dict[str, str]] = {}
    raw = git("log", "--no-merges", "--format=%x00%H%x01%cI%x01%an", "--name-only")
    for chunk in raw.split("\x00"):
        if not chunk.strip():
            continue
        header, _, body = chunk.partition("\n")
        sha, iso, author = header.split("\x01")
        cur = {"commit": sha, "date": iso, "author": author}
        for line in body.splitlines():
            line = line.strip()
            if line and line in paths and line not in out:
                out[line] = cur
    return out


def language(path: str) -> str:
    p = Path(path)
    if p.name == "Dockerfile":
        return "dockerfile"
    if p.name in ("LICENSE", "NOTICE"):
        return "legal"
    if p.name.startswith(".env"):
        return "dotenv-example"
    return LANG.get(p.suffix, "other")


PY_SRC_ROOTS = ["packages/node/src", "packages/scheduler/src", "packages/shared/src"]


def py_module_index(paths: list[str]) -> dict[str, str]:
    """Dotted module name -> repo path, for first-party python only."""
    idx: dict[str, str] = {}
    for p in paths:
        if not p.endswith(".py"):
            continue
        rel = None
        for root in PY_SRC_ROOTS:
            if p.startswith(root + "/"):
                rel = p[len(root) + 1 :]
                break
        if rel is None:
            rel = p
        mod = rel[:-3].replace("/", ".").removesuffix(".__init__")
        idx.setdefault(mod, p)
        idx.setdefault("::" + Path(p).stem, p)
    return idx


def py_imports(path: str, text: str) -> list[str]:
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.extend(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                pkg = str(Path(path).parent).replace("/", ".")
                base = f"{pkg}.{node.module}" if node.module else pkg
                names.append(base)
                names.extend(f"{base}.{a.name}" for a in node.names)
            elif node.module:
                names.append(node.module)
                names.extend(f"{node.module}.{a.name}" for a in node.names)
    return names


TS_IMPORT = re.compile(
    r"""(?:^|\n)\s*(?:import|export)\s+(?:[^'"()]*?\sfrom\s+)?['"]([^'"]+)['"]"""
)
TS_REQUIRE = re.compile(r"""require\(\s*['"]([^'"]+)['"]\s*\)""")


def ts_resolve(spec: str, src: str, all_paths: set[str]) -> str | None:
    if spec.startswith("@/"):
        base = "packages/website/src/" + spec[2:]
    elif spec.startswith("."):
        try:
            base = str((Path(src).parent / spec).resolve().relative_to(ROOT))
        except ValueError:
            return None
    else:
        return None
    for cand in (
        base,
        base + ".ts",
        base + ".tsx",
        base + ".mts",
        base + ".js",
        base + "/index.ts",
        base + "/index.tsx",
    ):
        if cand in all_paths:
            return cand
    return None


def build_graph(paths: list[str], texts: dict[str, str]) -> dict:
    allp = set(paths)
    pyidx = py_module_index(paths)
    edges: dict[str, list[str]] = defaultdict(list)
    external: dict[str, list[str]] = defaultdict(list)

    for p in paths:
        text = texts.get(p)
        if text is None:
            continue
        seen: set[str] = set()
        if p.endswith(".py"):
            for name in py_imports(p, text):
                parts = name.split(".")
                tgt = None
                for i in range(len(parts), 0, -1):
                    cand = ".".join(parts[:i])
                    if cand in pyidx:
                        tgt = pyidx[cand]
                        break
                if tgt and tgt != p and tgt not in seen:
                    seen.add(tgt)
                    edges[p].append(tgt)
                elif tgt is None and parts[0] not in external[p]:
                    external[p].append(parts[0])
        elif p.endswith((".ts", ".tsx", ".mts", ".mjs")):
            for m in list(TS_IMPORT.finditer(text)) + list(TS_REQUIRE.finditer(text)):
                spec = m.group(1)
                tgt = ts_resolve(spec, p, allp)
                if tgt and tgt != p and tgt not in seen:
                    seen.add(tgt)
                    edges[p].append(tgt)
                elif not tgt and not spec.startswith((".", "@/")):
                    root = spec.split("/")[0]
                    if root not in external[p]:
                        external[p].append(root)

    reverse: dict[str, list[str]] = defaultdict(list)
    for src, dsts in edges.items():
        for d in dsts:
            reverse[d].append(src)

    return {
        "nodes": paths,
        "edges": {k: sorted(v) for k, v in sorted(edges.items())},
        "reverse_edges": {k: sorted(v) for k, v in sorted(reverse.items())},
        "external_imports": {k: sorted(v) for k, v in sorted(external.items())},
    }


def is_test(path: str) -> bool:
    n = Path(path).name
    return (
        n.startswith("test_")
        or n.endswith(("_test.py", ".test.ts", ".test.tsx", "_test.ts"))
        or "/tests/" in path
        or path.startswith("tests/")
    )


def transitive_test_reach(graph: dict, paths: list[str]) -> set[str]:
    """Files reachable from any test file by following import edges."""
    edges = graph["edges"]
    seen: set[str] = set()
    stack = [p for p in paths if is_test(p)]
    while stack:
        for nxt in edges.get(stack.pop(), []):
            if nxt not in seen:
                seen.add(nxt)
                stack.append(nxt)
    return seen


def main() -> int:
    paths = tracked_files()
    lm = last_modified_map(set(paths))

    texts: dict[str, str] = {}
    records = []
    for p in paths:
        data = (ROOT / p).read_bytes()
        try:
            text = data.decode("utf-8")
            loc = text.count("\n") + (0 if text.endswith("\n") or not text else 1)
            texts[p] = text
            binary = False
        except UnicodeDecodeError:
            loc, binary = 0, True
        records.append(
            {
                "path": p,
                "language": language(p),
                "loc": loc,
                "bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
                "binary": binary,
                "last_commit": lm.get(p, {}).get("commit"),
                "last_commit_date": lm.get(p, {}).get("date"),
                "is_test": is_test(p),
                "read_contract": p not in EXCLUDE_READ and not binary,
            }
        )

    graph = build_graph(paths, texts)
    reach = transitive_test_reach(graph, paths)

    for r in records:
        p = r["path"]
        r["test_covered"] = bool(r["is_test"] or p in reach)
        r["test_covered_basis"] = (
            "is-test" if r["is_test"] else ("import-reachable" if p in reach else "none")
        )
        r["dependents"] = graph["reverse_edges"].get(p, [])
        r["dependencies"] = graph["edges"].get(p, [])

    (OUT / "inventory.jsonl").write_text(
        "".join(json.dumps(r, sort_keys=True) + "\n" for r in records)
    )
    graph["meta"] = {
        "baseline_commit": git("rev-parse", "HEAD").strip(),
        "generated_by": ".remediation/scripts/build_inventory.py",
        "note": "edges are first-party only; third-party roots in external_imports",
    }
    (OUT / "graph.json").write_text(json.dumps(graph, indent=1, sort_keys=True))

    total = sum(r["loc"] for r in records)
    contract = sum(r["loc"] for r in records if r["read_contract"])
    print(f"files={len(records)} total_loc={total} read_contract_loc={contract}")
    print(f"excluded_from_read_loc={total - contract}")
    print(f"edges={sum(len(v) for v in graph['edges'].values())}")
    print(f"test_covered={sum(1 for r in records if r['test_covered'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
