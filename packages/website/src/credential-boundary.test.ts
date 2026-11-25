/**
 * The credential boundary (D18 item 6, the capability design).
 *
 * `src/lib/credentials.server.ts` is the only module that reads a secret, and its
 * getters take the request and check its socket proof themselves. That makes the
 * question this file asks structural rather than syntactic. The AST ratchet it
 * replaces asked "does each handler call the proof helper before it touches a
 * credential?", and the independent verifier found four lint-clean ways past it
 * (a `route.js`, a nested function declared after the guard, `export { x } from`,
 * and every spelling of `process.env` but the literal one). These checks ask
 * something that has no spelling to get wrong:
 *
 * (a) **Secret names.** No file under `src/` or the website root, of any
 *     extension, contains the NAME of a secret env var, except the credential
 *     module. A variable cannot be read without its name being written somewhere,
 *     so this covers `globalThis.process.env.X`, `env` from `node:process`, an
 *     aliased `process`, a computed key built from a literal, a `route.js`, and a
 *     helper in any shape. Names split into string fragments on a `_` boundary are
 *     caught too. ACCEPTED RESIDUAL (D14's scope: this guards against honest
 *     mistakes and lazy code, not a hostile author): a name split inside a
 *     segment, re-cased at run time, or built from character codes. The behaviour
 *     tests in `src/app/api/routes-refuse-without-proof.test.ts` are the backstop.
 * (b) **Raw environment access.** Outside the credential module and a short
 *     allowlist of non-secret config readers, `process` may appear only as
 *     `process.env.NAME` or `process.env["NAME"]`, reached directly or through
 *     `globalThis`. Anything that could enumerate the environment -- `process.env`
 *     as a value, `Object.keys(process.env)`, `const p = process`, `process.env[k]`,
 *     `import { env } from "node:process"`, `globalThis["process"]` -- fails.
 * (c) **Server-only.** No `"use client"` module reaches the credential module
 *     through its imports.
 * (d) **Tests stay out of the bundle.** Test files (`*.test.*`) are exempt from
 *     (a) and (b) because they set these variables up; in exchange no other file
 *     may import one, and no other file may `import()` a computed specifier.
 */
import { cpSync, mkdtempSync, readFileSync, readdirSync, rmSync, statSync, writeFileSync, mkdirSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, extname, join, relative, resolve, sep } from "node:path";
import { fileURLToPath } from "node:url";
import ts from "typescript";
import { afterAll, describe, expect, it } from "vitest";

import { SECRET_ENV_NAMES } from "@/lib/credentials.server";

const WEBSITE = fileURLToPath(new URL("..", import.meta.url));
const SECRETS = Object.values(SECRET_ENV_NAMES);
const CODE_EXTENSIONS = new Set([".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts"]);
/** The website-root files that run in the dashboard's process or its build. */
const ROOT_FILES = ["server.mjs", "next.config.ts", "eslint.config.mjs", "postcss.config.mjs", "vitest.config.mts"];

/** Paths relative to the website root. */
const CREDENTIAL_MODULE = "src/lib/credentials.server.ts";
/**
 * Non-secret config readers allowed to hold `process.env` whole. Each is passed
 * the environment as a default parameter to read DASHBOARD_ALLOW_REMOTE /
 * PI_DASHBOARD_BIND, and (a) still forbids it from naming a secret.
 */
const RAW_ENV_ALLOWLIST = new Set([CREDENTIAL_MODULE, "server.mjs", "src/lib/dashboard-exposure.mjs"]);

const isTest = (rel: string) => /\.(test|spec)\.[cm]?[jt]sx?$/.test(rel);

function walk(dir: string): string[] {
  return readdirSync(dir).flatMap((entry) => {
    const path = join(dir, entry);
    return statSync(path).isDirectory() ? walk(path) : [path];
  });
}

/** Every file the checks cover, relative to `root` with forward slashes. */
function inventory(root: string): string[] {
  const src = walk(join(root, "src")).map((file) => relative(root, file));
  const top = ROOT_FILES.filter((name) => {
    try {
      return statSync(join(root, name)).isFile();
    } catch {
      return false;
    }
  });
  return [...src, ...top].map((rel) => rel.split(sep).join("/"));
}

function scriptKind(rel: string): ts.ScriptKind {
  const ext = extname(rel);
  if (ext === ".tsx") return ts.ScriptKind.TSX;
  if (ext === ".jsx") return ts.ScriptKind.JSX;
  if (ext === ".js" || ext === ".mjs" || ext === ".cjs") return ts.ScriptKind.JS;
  return ts.ScriptKind.TS;
}

function parse(root: string, rel: string): ts.SourceFile {
  return ts.createSourceFile(rel, readFileSync(join(root, rel), "utf8"), ts.ScriptTarget.Latest, true, scriptKind(rel));
}

const isCode = (rel: string) => CODE_EXTENSIONS.has(extname(rel));

/**
 * `_`-aligned pieces of the secret names that a fragment-built name would need a
 * literal for: every proper contiguous run of segments, with or without the
 * joining underscore, keeping those that are more than a bare word or that are
 * the marker segment itself (TOKEN, JWT).
 */
function secretFragments(): Set<string> {
  const pieces = new Set<string>();
  for (const name of SECRETS) {
    const segments = name.split("_");
    for (let i = 0; i < segments.length; i += 1) {
      for (let j = i + 1; j <= segments.length; j += 1) {
        if (i === 0 && j === segments.length) continue;
        const run = segments.slice(i, j).join("_");
        const variants = [run, `${run}_`, `_${run}`, `_${run}_`];
        for (const variant of variants) {
          if (variant.includes("_") || j === segments.length) pieces.add(variant);
        }
      }
    }
  }
  return pieces;
}

/** (a) Every place a file outside the credential module names a secret. */
function secretNameViolations(root: string, files = inventory(root)): string[] {
  const fragments = secretFragments();
  const out: string[] = [];
  for (const rel of files) {
    if (rel === CREDENTIAL_MODULE || isTest(rel)) continue;
    const text = readFileSync(join(root, rel), "utf8");
    for (const name of SECRETS) {
      // Not word-bounded: `XNODE_AUTH_TOKEN` still writes the name.
      if (text.includes(name)) out.push(`${rel} names ${name}`);
    }
    if (!isCode(rel)) continue;
    const visit = (node: ts.Node) => {
      if (
        ts.isStringLiteral(node) ||
        ts.isNoSubstitutionTemplateLiteral(node) ||
        ts.isTemplateHead(node) ||
        ts.isTemplateMiddle(node) ||
        ts.isTemplateTail(node)
      ) {
        if (fragments.has(node.text)) out.push(`${rel} has the secret-name fragment "${node.text}"`);
      }
      ts.forEachChild(node, visit);
    };
    visit(parse(root, rel));
  }
  return out;
}

/** Whether `node` is a string literal whose value is exactly `value`. */
const isStringValue = (node: ts.Node | undefined, value?: string): boolean =>
  !!node && (ts.isStringLiteral(node) || ts.isNoSubstitutionTemplateLiteral(node)) && (value === undefined || node.text === value);

/** (b) Every way a file outside the allowlist reaches the environment as a whole. */
function rawEnvViolations(root: string, files = inventory(root)): string[] {
  const out: string[] = [];
  for (const rel of files) {
    if (RAW_ENV_ALLOWLIST.has(rel) || isTest(rel) || !isCode(rel)) continue;
    const sf = parse(root, rel);
    const where = (node: ts.Node) => `${rel}:${sf.getLineAndCharacterOfPosition(node.getStart()).line + 1}`;
    const visit = (node: ts.Node) => {
      if (isStringValue(node, "process") || isStringValue(node, "node:process")) {
        out.push(`${where(node)} names the process module or global as a string ("${(node as ts.StringLiteral).text}")`);
      }
      if (ts.isIdentifier(node) && node.text === "process") {
        // The expression that IS `process`: the identifier, or `globalThis.process`.
        const parent = node.parent;
        const subject =
          ts.isPropertyAccessExpression(parent) && parent.name === node ? parent : node;
        const envAccess = subject.parent;
        const read =
          envAccess &&
          ts.isPropertyAccessExpression(envAccess) &&
          envAccess.expression === subject &&
          envAccess.name.text === "env"
            ? envAccess.parent
            : undefined;
        const literalRead =
          read &&
          ((ts.isPropertyAccessExpression(read) && read.expression === envAccess) ||
            (ts.isElementAccessExpression(read) && read.expression === envAccess && isStringValue(read.argumentExpression)));
        if (!literalRead) out.push(`${where(node)} uses process other than as process.env.NAME: ${subject.parent?.getText() ?? "process"}`);
      }
      ts.forEachChild(node, visit);
    };
    visit(sf);
  }
  return out;
}

type Edge = { specifier: string; node: ts.Node };

/** Every module specifier a file names: imports, re-exports, import(), require(). */
function specifiersOf(sf: ts.SourceFile): { edges: Edge[]; computed: ts.Node[] } {
  const edges: Edge[] = [];
  const computed: ts.Node[] = [];
  const visit = (node: ts.Node) => {
    if ((ts.isImportDeclaration(node) || ts.isExportDeclaration(node)) && node.moduleSpecifier && isStringValue(node.moduleSpecifier)) {
      edges.push({ specifier: (node.moduleSpecifier as ts.StringLiteral).text, node });
    }
    if (ts.isCallExpression(node)) {
      const dynamic = node.expression.kind === ts.SyntaxKind.ImportKeyword;
      const required = ts.isIdentifier(node.expression) && node.expression.text === "require";
      if (dynamic || required) {
        const arg = node.arguments[0];
        if (isStringValue(arg)) edges.push({ specifier: (arg as ts.StringLiteral).text, node });
        else computed.push(node);
      }
    }
    ts.forEachChild(node, visit);
  };
  visit(sf);
  return { edges, computed };
}

/** A specifier as a file relative to `root`, or null for a package. */
function resolveSpecifier(root: string, fromRel: string, specifier: string): string | null {
  let base: string;
  if (specifier.startsWith("@/")) base = join(root, "src", specifier.slice(2));
  else if (specifier.startsWith(".")) base = resolve(dirname(join(root, fromRel)), specifier);
  else return null;
  const candidates = [base, ...[...CODE_EXTENSIONS, ".json"].map((ext) => `${base}${ext}`), ...[...CODE_EXTENSIONS].map((ext) => join(base, `index${ext}`))];
  for (const candidate of candidates) {
    try {
      if (statSync(candidate).isFile()) return relative(root, candidate).split(sep).join("/");
    } catch {
      // next candidate
    }
  }
  throw new Error(`${fromRel} imports ${specifier}, which does not resolve; the boundary check fails closed`);
}

const isClientModule = (sf: ts.SourceFile) =>
  sf.statements.some(
    (s, i) =>
      i < sf.statements.length &&
      ts.isExpressionStatement(s) &&
      isStringValue(s.expression, "use client") &&
      sf.statements.slice(0, i).every((p) => ts.isExpressionStatement(p) && isStringValue(p.expression))
  );

/** (c) and (d): import-graph violations. */
function importViolations(root: string, files = inventory(root)): string[] {
  const out: string[] = [];
  const code = files.filter(isCode);
  const graph = new Map<string, string[]>();
  for (const rel of code) {
    const sf = parse(root, rel);
    const { edges, computed } = specifiersOf(sf);
    const targets: string[] = [];
    for (const edge of edges) {
      const target = resolveSpecifier(root, rel, edge.specifier);
      if (target === null) continue;
      targets.push(target);
      if (!isTest(rel) && isTest(target)) out.push(`${rel} imports the test file ${target}`);
    }
    if (!isTest(rel)) {
      for (const node of computed) out.push(`${rel} loads a computed module specifier: ${node.getText()}`);
    }
    graph.set(rel, targets);
  }
  for (const rel of code) {
    if (isTest(rel) || !isClientModule(parse(root, rel))) continue;
    const seen = new Set<string>();
    const stack = [rel];
    while (stack.length) {
      const next = stack.pop()!;
      if (seen.has(next)) continue;
      seen.add(next);
      if (next === CREDENTIAL_MODULE) {
        out.push(`the client module ${rel} reaches ${CREDENTIAL_MODULE}`);
        break;
      }
      stack.push(...(graph.get(next) ?? []));
    }
  }
  return out;
}

describe("the credential boundary (D18 item 6)", () => {
  const files = inventory(WEBSITE);

  it("inventories every file, of every extension, and knows the secrets", () => {
    // An inventory that inventories nothing passes; these are the guard against that.
    expect(files).toContain(CREDENTIAL_MODULE);
    expect(files).toContain("server.mjs");
    expect(files).toContain("src/app/api/status/route.ts");
    expect(files).toContain("src/lib/dashboard-exposure.mjs");
    expect(files.filter((rel) => rel.startsWith("src/app/api/") && /\/route\.[cm]?[jt]sx?$/.test(rel)).length).toBeGreaterThanOrEqual(9);
    expect([...SECRETS].sort()).toEqual([
      "NODE_AUTH_TOKEN",
      "SCHEDULER_NETWORK_AUTH_TOKEN",
      "SCHEDULER_OPERATOR_TOKEN",
      "SCHEDULER_PLAYGROUND_JWT",
    ]);
  });

  it("(a) no file but the credential module names a secret env var", () => {
    expect(secretNameViolations(WEBSITE, files)).toEqual([]);
  });

  it("(b) no file outside the allowlist reaches the environment as a whole", () => {
    expect(rawEnvViolations(WEBSITE, files)).toEqual([]);
  });

  it("(c, d) no client module reaches the credentials, and nothing shipped imports a test", () => {
    expect(importViolations(WEBSITE, files)).toEqual([]);
  });

  it("the credential module is the one place that does read them", () => {
    const text = readFileSync(join(WEBSITE, CREDENTIAL_MODULE), "utf8");
    for (const name of SECRETS) expect(text).toContain(name);
  });
});

/**
 * Each of the verifier's bypasses, planted in a COPY of the real website source,
 * must turn a check red. The copy is the real tree plus one file, so a pass here
 * is about the checks as they run on this repository, not about a toy.
 */
describe("the boundary catches what the AST ratchet missed", () => {
  const scratch = mkdtempSync(join(tmpdir(), "pi-credential-boundary-"));
  afterAll(() => rmSync(scratch, { recursive: true, force: true }));
  let n = 0;

  /** A copy of the website's src and root files, with `plant` written into it. */
  function plantedCopy(plant: Record<string, string>): string {
    const root = join(scratch, `copy-${(n += 1)}`);
    cpSync(join(WEBSITE, "src"), join(root, "src"), { recursive: true });
    for (const name of ROOT_FILES) {
      try {
        cpSync(join(WEBSITE, name), join(root, name));
      } catch {
        // absent root file
      }
    }
    for (const [rel, source] of Object.entries(plant)) {
      mkdirSync(dirname(join(root, rel)), { recursive: true });
      writeFileSync(join(root, rel), source);
    }
    return root;
  }

  const all = (root: string) => [...secretNameViolations(root), ...rawEnvViolations(root), ...importViolations(root)];
  // Built at run time so this file does not itself name a secret in a way the
  // fragment check would have to special-case. Test files are exempt anyway.
  const OPERATOR = SECRET_ENV_NAMES.operator;
  const NODE = SECRET_ENV_NAMES.node;

  it("the unplanted copy is clean (the control)", () => {
    expect(all(plantedCopy({}))).toEqual([]);
  });

  it.each([
    ["a route.js that reads a secret", "src/app/api/leak/route.js", `export async function GET() { return new Response(process.env.${NODE}); }`],
    ["globalThis.process.env.X", "src/app/api/leak/route.ts", `export async function GET() { return new Response(globalThis.process.env.${OPERATOR}); }`],
    [
      'env imported from "node:process"',
      "src/app/api/leak/route.ts",
      `import { env } from "node:process";\nexport async function GET() { return Response.json(env); }`,
    ],
    [
      "an aliased process",
      "src/app/api/leak/route.ts",
      `export async function GET() { const p = process; return Response.json(Object.keys(p.env)); }`,
    ],
    [
      "a nested function declared after the guard and called before it",
      "src/app/api/leak/route.ts",
      `import { refuseWithoutSocketProof } from "@/lib/socket-proof-gate";
export async function GET(request: Request) {
  const t = early();
  const refused = refuseWithoutSocketProof(request);
  if (refused) return refused;
  return new Response(t);
  function early() { return process.env.${NODE}; }
}`,
    ],
    [
      "a nested function that enumerates the environment",
      "src/app/api/leak/route.ts",
      `export async function GET() { return Response.json(dump()); function dump() { return { ...process.env }; } }`,
    ],
    ["Object.keys(process.env)", "src/lib/leak.ts", `export const names = () => Object.keys(process.env);`],
    ["a computed key", "src/lib/leak.ts", `export const read = (k: string) => process.env[k];`],
    ['globalThis["process"]', "src/lib/leak.ts", `export const p = (globalThis as Record<string, unknown>)["process"];`],
    ["a name built from fragments", "src/lib/leak.ts", "export const t = () => process.env[`NODE_AUTH_${'TOKEN'}`];"],
    ["a name joined from parts", "src/lib/leak.ts", `export const t = () => process.env[["SCHEDULER", "OPERATOR", "TOKEN"].join("_")];`],
    ["a .cjs helper", "src/lib/leak.cjs", `module.exports = () => process.env.${OPERATOR};`],
    ["a .jsx component", "src/components/leak.jsx", `export const Leak = () => <p>{process.env.${OPERATOR}}</p>;`],
  ])("goes red on %s", (_name, rel, source) => {
    expect(all(plantedCopy({ [rel]: source })).length).toBeGreaterThan(0);
  });

  it("goes red on an export { x } from re-export of a module that reads a secret", () => {
    const root = plantedCopy({
      "src/lib/leaky.ts": `export async function leak() { return new Response(process.env.${OPERATOR}); }`,
      "src/app/api/leak/route.ts": `export { leak as GET } from "@/lib/leaky";`,
    });
    expect(secretNameViolations(root)).toEqual([`src/lib/leaky.ts names ${OPERATOR}`]);
  });

  it("goes red on a client component that imports the credentials", () => {
    const root = plantedCopy({
      "src/components/leak.tsx": `"use client";\nimport { getOperatorToken } from "@/lib/credentials.server";\nexport const x = getOperatorToken;`,
    });
    expect(importViolations(root)).toEqual([`the client module src/components/leak.tsx reaches ${CREDENTIAL_MODULE}`]);
  });

  it("goes red on shipped code that imports a test file, or a computed module", () => {
    const root = plantedCopy({
      "src/lib/sneaky.test.ts": `export const t = () => process.env.${OPERATOR};`,
      "src/lib/uses-test.ts": `import { t } from "./sneaky.test";\nexport const x = t;\nexport const y = (m: string) => import(m);`,
    });
    expect(importViolations(root)).toHaveLength(2);
  });

  it("still allows a literal non-secret config read, through globalThis too", () => {
    const root = plantedCopy({
      "src/lib/config-ok.ts": `export const a = process.env.SCHEDULER_URL;\nexport const b = globalThis.process.env["NODE_URL"];`,
    });
    expect(all(root)).toEqual([]);
  });
});
