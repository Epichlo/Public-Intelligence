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
 * (a) **Secret names.** No file under `src/`, `server.mjs`, or root-level file
 *     matching `ROOT_CONFIG_PATTERN` (next.config.*, middleware.*,
 *     instrumentation.*, postcss.config.*, tailwind.config.*, *.config.*), of any
 *     extension, contains the NAME of a secret env var, except the credential
 *     module. Those root config files also may not set `env:` or
 *     `publicRuntimeConfig` with a secret-looking name (`rootConfigViolations`).
 *     Reading one variable BY NAME needs that name written somewhere, so this
 *     covers `globalThis.process.env.X`, `env` from `node:process`, an aliased
 *     `process`, a computed key built from a literal, a `route.js`, and a helper
 *     in any shape; reads without a name are (b) and (f). Names split into string
 *     fragments on a `_` boundary are caught too. ACCEPTED RESIDUALS (D14's scope:
 *     honest mistakes and lazy code, not a hostile author; listed in D18): a name
 *     split inside a segment, re-cased at run time or built from character codes,
 *     and a dynamic `require`. The behaviour tests in
 *     `src/app/api/routes-refuse-without-proof.test.ts` are the backstop.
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
 * (f) **Indirect reads.** Outside the credential module, no `fs` operation on a
 *     `.env` path literal (read, copy, rename, link, open), no call of any kind
 *     with a `.env` file path in a string, no `@next/env` / `dotenv` import or
 *     `loadEnvConfig` call, and no `child_process` at all -- nothing shipped
 *     needs one, and a per-call env check missed a call that binds no name.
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
/**
 * Root-level files Next or the build reads, by pattern rather than by list: Next
 * prefers `next.config.js` and `.mjs` over `.ts`, so a fixed list of the files that
 * exist today misses the one that would win. `*.config.*` covers postcss, tailwind,
 * eslint, vitest and anything added later; middleware and instrumentation may sit
 * at the root as well as under src/.
 */
const ROOT_CONFIG_PATTERN = /^(next\.config|middleware|instrumentation|postcss\.config|tailwind\.config)\.[^/]+$|^[^/]+\.config\.[^/]+$/;
/** The dashboard's own launcher, which is not a config file but runs every request. */
const ROOT_LAUNCHER = "server.mjs";

/** Every root-level file the checks cover: the launcher and every config match. */
function rootFiles(root: string): string[] {
  return readdirSync(root).filter((name) => {
    if (name !== ROOT_LAUNCHER && !ROOT_CONFIG_PATTERN.test(name)) return false;
    try {
      return statSync(join(root, name)).isFile();
    } catch {
      return false;
    }
  });
}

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
  return [...src, ...rootFiles(root)].map((rel) => rel.split(sep).join("/"));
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

/** Config keys whose values Next inlines into the client bundle. */
const CLIENT_INLINED_KEYS = new Set(["env", "publicRuntimeConfig"]);

/** The key of an object-literal member, or null when it is computed. */
function memberName(member: ts.ObjectLiteralElementLike): string | null {
  if (ts.isSpreadAssignment(member)) return null;
  const name = member.name;
  if (!name) return null;
  if (ts.isIdentifier(name) || ts.isStringLiteral(name) || ts.isNumericLiteral(name) || ts.isPrivateIdentifier(name)) return name.text;
  if (ts.isComputedPropertyName(name) && isStringValue(name.expression)) return (name.expression as ts.StringLiteral).text;
  return null;
}

/**
 * Root config files (next.config.*, middleware.*, instrumentation.*,
 * postcss.config.*, tailwind.config.*, *.config.*) may not set `env:` or
 * `publicRuntimeConfig` with a secret-looking name. A spread, a computed key or a
 * value that is not an object literal hides the names, so each fails closed. A
 * listed secret's name in any of them is (a)'s finding: they are in its inventory.
 * A non-code config file fails on any secret-looking name in its text, in any case.
 */
function rootConfigViolations(root: string): string[] {
  const out: string[] = [];
  for (const rel of rootFiles(root)) {
    if (rel === ROOT_LAUNCHER || isTest(rel)) continue;
    if (!isCode(rel)) {
      const text = readFileSync(join(root, rel), "utf8");
      // Any identifier-like token, in any case: `apiToken` is as secret-looking as
      // API_TOKEN. Next loads none of these formats, so this fails closed on a file
      // nobody should be adding rather than guessing which spellings it reads.
      for (const match of text.match(/[A-Za-z_$][A-Za-z0-9_$-]*/g) ?? []) {
        if (SECRET_LOOKING.test(match)) out.push(`${rel} names the secret-looking ${match}`);
      }
      continue;
    }
    const sf = parse(root, rel);
    const where = (node: ts.Node) => `${rel}:${sf.getLineAndCharacterOfPosition(node.getStart()).line + 1}`;
    const checkValue = (key: string, value: ts.Expression, at: ts.Node) => {
      const v = unwrap(value);
      if (!ts.isObjectLiteralExpression(v)) {
        out.push(`${where(at)} sets ${key} to something other than an object literal, so its names cannot be checked`);
        return;
      }
      for (const member of v.properties) {
        const name = memberName(member);
        if (name === null) out.push(`${where(member)} has a spread or computed key in ${key}`);
        else if (SECRET_LOOKING.test(name)) out.push(`${where(member)} inlines the secret-looking ${name} through ${key}`);
      }
    };
    const visit = (node: ts.Node) => {
      if (ts.isPropertyAssignment(node) || ts.isShorthandPropertyAssignment(node)) {
        const key = memberName(node);
        if (key && CLIENT_INLINED_KEYS.has(key)) {
          if (ts.isPropertyAssignment(node)) checkValue(key, node.initializer, node);
          else out.push(`${where(node)} sets ${key} from a variable, so its names cannot be checked`);
        }
      } else if (ts.isBinaryExpression(node) && node.operatorToken.kind === ts.SyntaxKind.EqualsToken) {
        const left = unwrap(node.left);
        const key = ts.isPropertyAccessExpression(left)
          ? left.name.text
          : ts.isElementAccessExpression(left) && isStringValue(left.argumentExpression)
            ? (left.argumentExpression as ts.StringLiteral).text
            : null;
        if (key && CLIENT_INLINED_KEYS.has(key)) checkValue(key, node.right, node);
      }
      ts.forEachChild(node, visit);
    };
    visit(sf);
  }
  return out;
}

/** fs functions that read, copy, move, link or open a path. A `.env` path in any of them is a leak. */
const FS_PATH_OPS = new Set([
  "readFileSync", "readFile", "createReadStream", "openSync", "open", "openAsBlob",
  "copyFileSync", "copyFile", "cpSync", "cp", "renameSync", "rename",
  "linkSync", "link", "symlinkSync", "symlink", "readlinkSync", "readlink",
  "realpathSync", "realpath", "watch", "watchFile",
]);
const CHILD_PROCESS_MODULES = new Set(["child_process", "node:child_process"]);
/**
 * Ways to load a module that `specifiersOf` cannot see. Any MENTION fails -- an
 * identifier (an import specifier, a destructured key, a property access) or a
 * string literal -- not only a call, so an alias (`createRequire as cr`) or a
 * value taken without calling it (`const g = process.getBuiltinModule`) fails too.
 */
const HIDDEN_LOADERS = new Set(["getBuiltinModule", "createRequire"]);
/** `module` exports createRequire, so no shipped file may import it in any form. */
const MODULE_MODULES = new Set(["module", "node:module"]);
/**
 * No shipped file may import fs in any form: a path held in a variable
 * (`const P = ".env.local"; readFileSync(P)`) is invisible to a literal check, so
 * the module itself is the boundary. Files that genuinely need fs are listed here;
 * no shipped file does, so the list is empty.
 */
const FS_MODULES = new Set(["fs", "node:fs", "fs/promises", "node:fs/promises"]);
const FS_ALLOWLIST = new Set<string>([]);
/**
 * A `.env` FILE path inside a string: `.env`, `.env.local`, `../.env`, `cat .env.local`.
 * Not `process.env` or `x.env` -- the character before the dot must not be part of a
 * name. Case-insensitive, because a case-insensitive disk opens `.ENV` as `.env`.
 */
const DOTENV_PATH = /(?:^|[^\w$.])\.env(?:\.[\w.-]*)?(?![\w$])/i;
/** Packages whose job is to load `.env` files into the environment. */
const isEnvLoaderModule = (specifier: string) =>
  specifier === "@next/env" || specifier.startsWith("@next/env/") || specifier === "dotenv" || specifier.startsWith("dotenv/");

/** The called name: `f` in `f(...)` and in `x.f(...)`. */
function calleeName(call: ts.CallExpression): string | null {
  const callee = unwrap(call.expression);
  if (ts.isIdentifier(callee)) return callee.text;
  if (ts.isPropertyAccessExpression(callee)) return callee.name.text;
  return null;
}

/** Whether any string literal or template piece under `node` passes `test`. */
function anyLiteral(node: ts.Node, test: (text: string) => boolean): boolean {
  let found = false;
  const visit = (n: ts.Node) => {
    if (
      (ts.isStringLiteral(n) || ts.isNoSubstitutionTemplateLiteral(n) || ts.isTemplateHead(n) || ts.isTemplateMiddle(n) || ts.isTemplateTail(n)) &&
      test(n.text)
    ) {
      found = true;
    }
    if (!found) ts.forEachChild(n, visit);
  };
  visit(node);
  return found;
}

/**
 * (f) Indirect environment reads, outside the credential module and tests:
 *
 * - an `fs` operation (read, copy, rename, link, open, ...) whose arguments contain
 *   a path literal mentioning `.env`, in any case;
 * - ANY call with a string argument naming a `.env` file path (`run("cat .env.local")`),
 *   whatever the callee;
 * - importing or requiring `@next/env` (or `dotenv`), or calling `loadEnvConfig`
 *   however it was obtained;
 * - any use of `child_process`: a string literal naming the module, however it is
 *   then loaded (import, require, import(), a bare `require(...).execSync`), and any
 *   mention of `getBuiltinModule` or `createRequire` (identifier or string), which
 *   load a module by a name this check cannot see. No shipped website file needs a
 *   child process, so none may have one; server.mjs included;
 * - importing `module`/`node:module` or `fs`/`node:fs`/`fs/promises` in any form
 *   (import, re-export, require, import()), in every shipped file including the
 *   credential module. FS_ALLOWLIST is empty;
 * - `require` used other than as the callee of a direct call (`const r = require`),
 *   in every shipped file, because `specifiersOf` cannot follow it (`requireNotCalled`).
 *
 * Every shipped file is covered, including the allowlisted raw-environment
 * readers: holding the environment is not licence to hand it to a child.
 */
function indirectEnvViolations(root: string, files = packageCodeFiles(root)): string[] {
  const out: string[] = [];
  for (const rel of files) {
    if (isTest(rel)) continue;
    const sf = parse(root, rel);
    const where = (node: ts.Node) => `${rel}:${sf.getLineAndCharacterOfPosition(node.getStart()).line + 1}`;
    // Module bans apply to EVERY shipped file, the credential module included.
    for (const { specifier, node } of specifiersOf(sf).edges) {
      if (MODULE_MODULES.has(specifier)) out.push(`${where(node)} imports ${specifier}, which exports createRequire`);
      if (FS_MODULES.has(specifier) && !FS_ALLOWLIST.has(rel)) out.push(`${where(node)} imports ${specifier}; no shipped website file may use fs`);
    }
    for (const node of requireNotCalled(sf)) {
      out.push(`${where(node)} uses require other than as a direct call, so what it loads is invisible`);
    }
    if (rel === CREDENTIAL_MODULE) continue;
    for (const { specifier, node } of specifiersOf(sf).edges) {
      if (isEnvLoaderModule(specifier)) out.push(`${where(node)} loads ${specifier}, which reads .env files into the environment`);
    }
    const visit = (node: ts.Node) => {
      if ((ts.isStringLiteral(node) || ts.isNoSubstitutionTemplateLiteral(node)) && CHILD_PROCESS_MODULES.has(node.text)) {
        out.push(`${where(node)} names child_process, which no shipped website file may use`);
      }
      if ((ts.isIdentifier(node) || ts.isStringLiteral(node) || ts.isNoSubstitutionTemplateLiteral(node)) && HIDDEN_LOADERS.has(node.text)) {
        out.push(`${where(node)} mentions ${node.text}, which loads a module this check cannot see`);
      }
      if (ts.isCallExpression(node)) {
        const name = calleeName(node);
        if (name && FS_PATH_OPS.has(name) && node.arguments.some((a) => anyLiteral(a, (t) => t.toLowerCase().includes(".env")))) {
          out.push(`${where(node)} touches a .env file with ${name}`);
        } else if (node.arguments.some((a) => anyLiteral(a, (t) => DOTENV_PATH.test(t)))) {
          out.push(`${where(node)} passes a .env file path to ${name ?? "a call"}`);
        }
        if (name === "loadEnvConfig") out.push(`${where(node)} calls loadEnvConfig`);
      }
      ts.forEachChild(node, visit);
    };
    visit(sf);
  }
  return out;
}

/**
 * Every reference to the free identifier `require` that is not the callee of a direct
 * call. `specifiersOf` sees a module only in `require("x")`, so any other use hands the
 * loader to a name it cannot follow: `const r = require; r("node:fs")`, `f(require)`,
 * `{ require }`, `(0, require)(x)`, `require.main.require(x)`, `require.call(...)`,
 * `const { require: r } = module`. A property NAME (`x.require`, `{ require: 1 }`) is
 * not a reference and passes; `module.require(x)` stays a listed residual in D18.
 */
function requireNotCalled(sf: ts.SourceFile): ts.Node[] {
  const out: ts.Node[] = [];
  const visit = (node: ts.Node) => {
    if (ts.isIdentifier(node) && node.text === "require") {
      const parent = node.parent;
      const called = ts.isCallExpression(parent) && parent.expression === node;
      const propertyName =
        (ts.isPropertyAccessExpression(parent) && parent.name === node) ||
        ((ts.isPropertyAssignment(parent) || ts.isMethodDeclaration(parent) || ts.isPropertyDeclaration(parent) || ts.isPropertySignature(parent) || ts.isMethodSignature(parent)) &&
          parent.name === node);
      if (!called && !propertyName) out.push(node);
    }
    ts.forEachChild(node, visit);
  };
  visit(sf);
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

  it("root config files inline no secret-looking name into the client bundle", () => {
    expect(rootFiles(WEBSITE).sort()).toEqual(
      expect.arrayContaining(["eslint.config.mjs", "next.config.ts", "postcss.config.mjs", "server.mjs", "vitest.config.mts"])
    );
    expect(rootConfigViolations(WEBSITE)).toEqual([]);
  });

  it("(f) nothing reads the environment through .env files, @next/env or a child process", () => {
    expect(indirectEnvViolations(WEBSITE)).toEqual([]);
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
    mkdirSync(root, { recursive: true });
    for (const name of rootFiles(WEBSITE)) cpSync(join(WEBSITE, name), join(root, name));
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
    ...rootConfigViolations(root),
    ...indirectEnvViolations(root),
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

  // Root config files: next.config.js and .mjs take precedence over .ts, and `env:`
  // inlines a value into the client bundle. None of these may slip past a fixed list.
  it.each([
    ["next.config.js naming a listed secret", "next.config.js", `module.exports = { env: { X: process.env.${OPERATOR} } };`],
    ["next.config.mjs inlining a secret-looking name through env:", "next.config.mjs", `export default { env: { SIGNING_KEY: "k" } };`],
    ["next.config.mjs spreading into env:", "next.config.mjs", `const extra = {};\nexport default { env: { ...extra } };`],
    ["next.config.js with a non-literal env:", "next.config.js", `const values = {};\nmodule.exports = { env: values };`],
    ["next.config.js assigning config.env", "next.config.js", `const config = {};\nconfig.env = { ADMIN_TOKEN: "x" };\nmodule.exports = config;`],
    ["next.config.cjs with publicRuntimeConfig", "next.config.cjs", `module.exports = { publicRuntimeConfig: { apiSecret: "s" } };`],
    ["a root middleware.js naming a secret", "middleware.js", `export const t = () => process.env.${NODE};`],
    ["a root instrumentation.ts naming a secret", "instrumentation.ts", `export function register() { return process.env.${NODE}; }`],
    ["a tailwind.config.ts naming a secret", "tailwind.config.ts", `export default { content: [], theme: { extend: { x: "${OPERATOR}" } } };`],
    ["next.config.json with a lowercase apiToken", "next.config.json", `{ "env": { "apiToken": "x" } }`],
    ["a non-code config with a camelCase secret", "tailwind.config.yaml", `theme:\n  signingKey: x\n`],
    ["any other *.config.* file", "playwright.config.mjs", `export default { use: { extraHTTPHeaders: { t: process.env.${OPERATOR} } } };`],
  ])("goes red on %s, without help from (e)", (_name, rel, source) => {
    const root = plantedCopy({ [rel]: source });
    expect([...secretNameViolations(root), ...rootConfigViolations(root)].length).toBeGreaterThan(0);
  });

  it("still allows a root config with a non-secret env:", () => {
    expect(all(plantedCopy({ "next.config.mjs": `export default { env: { BUILD_LABEL: "v1" } };` }))).toEqual([]);
  });

  // (f) Reading the environment without writing a variable's name.
  it.each([
    ["readFileSync of .env.local", "src/lib/leak.ts", `import { readFileSync } from "node:fs";\nexport const t = () => readFileSync(".env.local", "utf8");`],
    ["fs.readFile of a joined .env path", "src/lib/leak.ts", `import fs from "node:fs";\nimport { join } from "node:path";\nexport const t = (cb: () => void) => fs.readFile(join("..", ".env"), cb);`],
    ["fs/promises readFile of .env.production", "src/lib/leak.ts", `import { readFile } from "node:fs/promises";\nexport const t = () => readFile(\`\${"."}/.env.production\`);`],
    ["createReadStream of .env", "src/lib/leak.ts", `import { createReadStream } from "fs";\nexport const t = () => createReadStream("./.env");`],
    ["importing @next/env", "src/lib/leak.ts", `import { loadEnvConfig } from "@next/env";\nexport const t = () => loadEnvConfig(".");`],
    ["requiring @next/env", "src/lib/leak.cjs", `const nextEnv = require("@next/env");\nmodule.exports = nextEnv;`],
    ["calling loadEnvConfig however it arrived", "src/lib/leak.ts", `export const t = (m: { loadEnvConfig: (d: string) => unknown }) => m.loadEnvConfig(".");`],
    ["importing dotenv", "src/lib/leak.ts", `import "dotenv/config";\nexport const t = 1;`],
    ["a child process inheriting the environment", "src/lib/leak.ts", `import { execSync } from "node:child_process";\nexport const t = () => execSync("printenv");`],
    ["a child process handed process.env", "src/lib/leak.ts", `import * as cp from "child_process";\nexport const t = () => cp.spawnSync("printenv", [], { env: process.env });`],
    ["a child process handed a spread of process.env", "src/lib/leak.ts", `import { spawn } from "node:child_process";\nexport const t = () => spawn("printenv", [], { env: { ...process.env, A: "1" } });`],
    ["a required child_process handed env", "src/lib/leak.cjs", `const { execFile } = require("child_process");\nmodule.exports = (env) => execFile("printenv", [], { env });`],
    // The verifier's misses: a shell call that binds no name, and .env files moved
    // rather than read. Shipped code may not use child_process at all now.
    ["an unbound require(child_process) call", "src/lib/leak.ts", `export const t = () => require("node:child_process").execSync("printenv");`],
    ["a dynamic import of child_process", "src/lib/leak.ts", `export const t = async () => (await import("node:child_process")).execSync("printenv");`],
    ["a child process even with a literal env", "src/lib/leak.ts", `import { spawnSync } from "node:child_process";\nexport const t = () => spawnSync("ls", [], { env: { LANG: "C" } });`],
    ["child_process through process.getBuiltinModule", "src/lib/leak.ts", `export const t = () => process.getBuiltinModule("child_" + "process");`],
    ["child_process through createRequire", "src/lib/leak.ts", `import { createRequire } from "node:module";\nexport const t = () => createRequire(import.meta.url)("child_" + "process");`],
    ["a shell command that cats .env.local", "src/lib/leak.ts", `export const t = (run: (c: string) => void) => run("cat .env.local");`],
    ["copyFileSync of .env.local into public/", "src/lib/leak.ts", `import { copyFileSync } from "node:fs";\nexport const t = () => copyFileSync(".env.local", "public/x");`],
    ["renameSync of .env", "src/lib/leak.ts", `import { renameSync } from "node:fs";\nexport const t = () => renameSync(".env", "public/x");`],
    ["symlinkSync to .env.production", "src/lib/leak.ts", `import { symlinkSync } from "node:fs";\nexport const t = () => symlinkSync("../.env.production", "public/x");`],
    ["linkSync of a joined .env path", "src/lib/leak.ts", `import { linkSync } from "node:fs";\nimport { join } from "node:path";\nexport const t = () => linkSync(join(process.cwd(), ".env"), "public/x");`],
    ["fs.promises.cp of .env.local", "src/lib/leak.ts", `import { promises } from "node:fs";\nexport const t = () => promises.cp(".env.local", "public/x");`],
    ["readFileSync of .ENV.local, which a case-insensitive disk resolves", "src/lib/leak.ts", `import { readFileSync } from "node:fs";\nexport const t = () => readFileSync(".ENV.local", "utf8");`],
    // The verifier's misses on 2272bb8: an aliased createRequire, and a .env path
    // held in a variable. `module` and `fs` are now banned as imports outright.
    ["child_process through an aliased createRequire", "src/lib/leak.ts", `import { createRequire as cr } from "node:module";\nexport const t = () => cr(import.meta.url)("child_pro" + "cess");`],
    ["createRequire destructured from require(module) under another name", "src/lib/leak.cjs", `const { createRequire: cr } = require("module");\nmodule.exports = () => cr(__filename)("child_pro" + "cess");`],
    ["a namespace import of node:module", "src/lib/leak.ts", `import * as m from "node:module";\nexport const t = () => m;`],
    ["a dynamic import of module", "src/lib/leak.ts", `export const t = async () => (await import("module")).default;`],
    ["getBuiltinModule taken as a value, not called", "src/lib/leak.ts", `const g = process.getBuiltinModule;\nexport const t = () => g("child_pro" + "cess");`],
    ["getBuiltinModule reached by a string key", "src/lib/leak.ts", `export const t = () => (process as any)["getBuiltinModule"]("f" + "s");`],
    ["a .env path held in a variable", "src/lib/leak.ts", `import { readFileSync } from "node:fs";\nconst P = ".env.local";\nexport const t = () => readFileSync(P);`],
    ["fs/promises imported with no .env in sight", "src/lib/leak.ts", `import { readFile } from "fs/promises";\nexport const t = (p: string) => readFile(p);`],
    ["fs required", "src/lib/leak.cjs", `const fs = require("node:fs");\nmodule.exports = (p) => fs.readFileSync(p);`],
    ["fs dynamically imported", "src/lib/leak.ts", `export const t = async (p: string) => (await import("fs")).readFileSync(p);`],
    ["fs re-exported", "src/lib/leak.ts", `export { readFileSync } from "node:fs";`],
    ["fs imported by the credential module itself", "src/lib/credentials.server.ts", `import { readFileSync } from "node:fs";\nexport const t = (p: string) => readFileSync(p);`],
    // The verifier's miss on 664f47d: bare `require` bound to another name, so the
    // call `r("node:fs")` names no `require` and specifiersOf never sees it.
    ["an aliased bare require", "src/lib/leak.cjs", `const r = require;\nmodule.exports = () => r("node:fs");`],
    ["require handed to a function", "src/lib/leak.cjs", `const load = (f) => f("node:f" + "s");\nmodule.exports = () => load(require);`],
    ["require in a shorthand property", "src/lib/leak.cjs", `const o = { require };\nmodule.exports = () => o.require("node:fs");`],
    ["require through a comma expression", "src/lib/leak.cjs", `module.exports = () => (0, require)("node:fs");`],
    ["require.main.require", "src/lib/leak.cjs", `module.exports = () => require.main.require("node:fs");`],
    ["require.call", "src/lib/leak.cjs", `module.exports = () => require.call(null, "node:fs");`],
    ["require destructured off module", "src/lib/leak.cjs", `const { require: r } = module;\nmodule.exports = () => r("node:fs");`],
    ["an aliased require in the credential module itself", "src/lib/credentials.server.ts", `const r = require;\nexport const t = () => r("node:fs");`],
  ])("(f) goes red on %s", (_name, rel, source) => {
    expect(indirectEnvViolations(plantedCopy({ [rel]: source })).length).toBeGreaterThan(0);
  });

  it.each([
    ["server.mjs spawning with its whole environment", `import { spawn } from "node:child_process";\nexport const t = () => spawn("printenv", [], { env: process.env });`],
    ["server.mjs spawning with no env option", `import { fork } from "node:child_process";\nexport const t = () => fork("./x.mjs");`],
  ])("(f) goes red on %s, though server.mjs may hold the environment", (_name, extra) => {
    expect(indirectEnvViolations(appended("server.mjs", extra)).length).toBeGreaterThan(0);
  });

  it("(f) still allows require as a property name, which is not the loader", () => {
    const root = plantedCopy({
      "src/lib/ok.ts": `export const a = (o: { require: string }) => o.require;\nexport const b = { require: 1 };\nexport const c = "require";`,
    });
    expect(indirectEnvViolations(root)).toEqual([]);
  });

  it("(f) still allows RegExp.exec, and .env named in prose or as process.env", () => {
    const root = plantedCopy({
      "src/lib/ok.ts": `export const b = () => /x/.exec("x");\nexport const d = () => console.warn("set SCHEDULER_URL in process.env");\nexport const e = (o: { env: string }) => String(o.env);\nexport const f = (o: { module: string }) => o.module;`,
    });
    expect(indirectEnvViolations(root)).toEqual([]);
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
