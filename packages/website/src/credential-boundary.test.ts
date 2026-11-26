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
 * (e) **Secret-looking names.** (a) knows only the names in `SECRET_ENV_NAMES`, so
 *     a new secret nobody listed passed it. No code file anywhere in the package,
 *     outside the credential module, reads an env var whose name matches
 *     `SECRET_LOOKING` unless `NON_SECRET_ENV_NAMES` lists it; and the credential
 *     module's own reads must all be in `SECRET_ENV_NAMES`, so the list cannot drift.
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

/** What a secret's name looks like. A name matching this is a secret unless listed below. */
const SECRET_LOOKING = /(TOKEN|SECRET|KEY|JWT|PASSWORD|CREDENTIAL|PRIVATE)/i;
/**
 * Env vars whose names look secret but are not, each with its reason. Empty today:
 * nothing the website reads outside the credential module matches the pattern.
 * Adding a name here is a claim reviewed in the diff, not a way to quiet the check.
 */
const NON_SECRET_ENV_NAMES = new Set<string>([]);
/** Directories under the website that are not its source. */
const NOT_SOURCE = new Set(["node_modules", ".next", ".git"]);

/** Every code file anywhere under the website package, relative, forward slashes. */
function packageCodeFiles(root: string): string[] {
  const visit = (dir: string): string[] =>
    readdirSync(dir).flatMap((entry) => {
      const path = join(dir, entry);
      if (statSync(path).isDirectory()) return NOT_SOURCE.has(entry) ? [] : visit(path);
      return [relative(root, path).split(sep).join("/")];
    });
  return visit(root).filter(isCode);
}

/** `x` with parentheses, `as` casts and `!` peeled off. */
function unwrap(node: ts.Expression): ts.Expression {
  let current = node;
  while (ts.isParenthesizedExpression(current) || ts.isAsExpression(current) || ts.isNonNullExpression(current) || ts.isSatisfiesExpression(current)) {
    current = current.expression;
  }
  return current;
}

/** Whether `node` is an environment object: `<anything>.env`, `<anything>["env"]`, or a bare `env`. */
function isEnvObject(node: ts.Expression): boolean {
  const e = unwrap(node);
  if (ts.isIdentifier(e)) return e.text === "env";
  if (ts.isPropertyAccessExpression(e)) return e.name.text === "env";
  if (ts.isElementAccessExpression(e)) return isStringValue(e.argumentExpression, "env");
  return false;
}

type EnvRead = { name: string | null; node: ts.Node };

/**
 * Every environment read in a file: `env.NAME`, `env["NAME"]`, and names
 * destructured from an environment object. `name` is null for a computed key.
 */
function envReads(sf: ts.SourceFile): EnvRead[] {
  const reads: EnvRead[] = [];
  const fromPattern = (pattern: ts.BindingName, init: ts.Expression | undefined) => {
    if (!init || !ts.isObjectBindingPattern(pattern) || !isEnvObject(init)) return;
    for (const element of pattern.elements) {
      const key = element.propertyName ?? element.name;
      if (ts.isIdentifier(key) || ts.isStringLiteral(key)) reads.push({ name: key.text, node: element });
      else reads.push({ name: null, node: element });
    }
  };
  const visit = (node: ts.Node) => {
    if (ts.isPropertyAccessExpression(node) && isEnvObject(node.expression)) {
      reads.push({ name: node.name.text, node });
    } else if (ts.isElementAccessExpression(node) && isEnvObject(node.expression)) {
      const arg = node.argumentExpression;
      reads.push({ name: isStringValue(arg) ? (arg as ts.StringLiteral).text : null, node });
    } else if (ts.isVariableDeclaration(node) || ts.isParameter(node)) {
      fromPattern(node.name, node.initializer);
    } else if (ts.isBinaryExpression(node) && node.operatorToken.kind === ts.SyntaxKind.EqualsToken && ts.isObjectLiteralExpression(node.left)) {
      // `({ X } = process.env)`
      if (isEnvObject(node.right)) {
        for (const p of node.left.properties) {
          const key = ts.isShorthandPropertyAssignment(p) || ts.isPropertyAssignment(p) ? p.name : undefined;
          reads.push({ name: key && (ts.isIdentifier(key) || ts.isStringLiteral(key)) ? key.text : null, node: p });
        }
      }
    }
    ts.forEachChild(node, visit);
  };
  visit(sf);
  return reads;
}

/** `SECRET_ENV_NAMES[...]`: the one computed key the credential module may use. */
const isSecretNamesLookup = (node: ts.Expression) => {
  const e = unwrap(node);
  return ts.isElementAccessExpression(e) && ts.isIdentifier(e.expression) && e.expression.text === "SECRET_ENV_NAMES";
};

/**
 * (e) Secret-looking names. Outside the credential module, anywhere in the website
 * package, no code reads an env var whose name looks secret unless it is listed in
 * NON_SECRET_ENV_NAMES. Inside it, every secret-looking literal read is in
 * SECRET_ENV_NAMES and the only computed read is `process.env[SECRET_ENV_NAMES[...]]`,
 * so the list (a) polices cannot drift from what is actually read.
 */
function secretLookingEnvViolations(root: string, files = packageCodeFiles(root)): string[] {
  const out: string[] = [];
  const listed = new Set<string>(SECRETS);
  for (const rel of files) {
    if (isTest(rel)) continue;
    const sf = parse(root, rel);
    const where = (node: ts.Node) => `${rel}:${sf.getLineAndCharacterOfPosition(node.getStart()).line + 1}`;
    const inModule = rel === CREDENTIAL_MODULE;
    for (const read of envReads(sf)) {
      if (read.name === null) {
        const arg = ts.isElementAccessExpression(read.node) ? read.node.argumentExpression : undefined;
        if (inModule && !(arg && isSecretNamesLookup(arg))) {
          out.push(`${where(read.node)} reads the environment with a computed key other than SECRET_ENV_NAMES[...]`);
        }
        // Outside the module, (b) already fails a computed key where it can occur.
        continue;
      }
      if (!SECRET_LOOKING.test(read.name)) continue;
      if (inModule) {
        if (!listed.has(read.name)) out.push(`${where(read.node)} reads ${read.name}, which is not in SECRET_ENV_NAMES`);
      } else if (!NON_SECRET_ENV_NAMES.has(read.name)) {
        out.push(`${where(read.node)} reads the secret-looking ${read.name} outside ${CREDENTIAL_MODULE}`);
      }
    }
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

  it("(e) nothing reads a secret-looking env var it should not, and the credential module reads only its list", () => {
    expect(secretLookingEnvViolations(WEBSITE)).toEqual([]);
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

  const all = (root: string) => [
    ...secretNameViolations(root),
    ...rawEnvViolations(root),
    ...importViolations(root),
    ...secretLookingEnvViolations(root),
  ];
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
    // (e) A secret nobody has listed yet: the regression the verifier found.
    [
      "an unlisted secret-looking variable in a route",
      "src/app/api/leak/route.ts",
      `export async function GET() { return new Response(process.env.SCHEDULER_ADMIN_TOKEN); }`,
    ],
    ["an unlisted secret-looking variable, bracketed", "src/lib/leak.ts", `export const t = () => process.env["DB_PASSWORD"];`],
    ["an unlisted secret-looking variable via globalThis", "src/lib/leak.ts", `export const t = () => globalThis.process.env.SIGNING_KEY;`],
    ["an unlisted secret-looking variable outside src/", "scripts/leak.mjs", `export const t = () => process.env.SCHEDULER_ADMIN_TOKEN;`],
    ["a NEXT_PUBLIC_ secret, which Next inlines into the client", "src/components/leak.tsx", `export const k = process.env.NEXT_PUBLIC_API_KEY;`],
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

  /** The real file at `rel` with `extra` appended, planted in a copy. */
  const appended = (rel: string, extra: string) =>
    plantedCopy({ [rel]: `${readFileSync(join(WEBSITE, rel), "utf8")}\n${extra}\n` });

  it.each([
    ["server.mjs reading a secret-looking name off its env parameter", "server.mjs", `export const t = (env = process.env) => env.ADMIN_PASSWORD;`],
    ["server.mjs destructuring one from process.env", "server.mjs", `export const { SCHEDULER_ADMIN_TOKEN } = process.env;`],
    [
      "dashboard-exposure.mjs reading one bracketed",
      "src/lib/dashboard-exposure.mjs",
      `export const t = (env = process.env) => env["SESSION_SECRET"];`,
    ],
  ])("(e) goes red on %s, an allowlisted raw-environment reader", (_name, rel, extra) => {
    expect(secretLookingEnvViolations(appended(rel, extra)).length).toBeGreaterThan(0);
  });

  it.each([
    ["a literal secret-looking read missing from SECRET_ENV_NAMES", `export const admin = () => process.env.SCHEDULER_ADMIN_TOKEN;`],
    ["a computed read other than SECRET_ENV_NAMES[role]", `export const any = (k: string) => process.env[k];`],
  ])("(e) goes red when the credential module drifts: %s", (_name, extra) => {
    expect(secretLookingEnvViolations(appended(CREDENTIAL_MODULE, extra)).length).toBeGreaterThan(0);
  });

  it("(e) the credential module as committed reads only SECRET_ENV_NAMES (the control)", () => {
    expect(secretLookingEnvViolations(plantedCopy({}))).toEqual([]);
  });

  it("still allows a literal non-secret config read, through globalThis too", () => {
    const root = plantedCopy({
      "src/lib/config-ok.ts": `export const a = process.env.SCHEDULER_URL;\nexport const b = globalThis.process.env["NODE_URL"];`,
    });
    expect(all(root)).toEqual([]);
  });
});
