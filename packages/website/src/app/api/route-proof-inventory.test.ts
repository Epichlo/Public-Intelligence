/**
 * Route inventory ratchet: no credentialed handler skips the socket proof (D18).
 *
 * Modelled on the Scheduler's route inventory (packages/scheduler/tests/
 * test_read_surface_auth.py), which fails when an unguarded route appears. Here the
 * question is narrower and the answer is read from the source, not from a running
 * server: for every `route.ts` under `src/app/api/`, does each exported handler call
 * the shared proof helper BEFORE it touches a credential?
 *
 * "Touches a credential" is decided by parsing, with the TypeScript compiler:
 *
 * - reading a secret-looking env var (`process.env.X` where X names a token, secret,
 *   key, JWT, password or credential), or using `process.env` any other way than a
 *   literal non-secret property (a computed key or the whole object could be anything);
 * - using any name imported from a module that does either of those, directly or
 *   through its own imports. The import graph is walked, so a credential read moved
 *   into a new helper still counts.
 *
 * And "calls the proof helper first" means exactly one of two shapes, with the
 * handler's own request as the argument:
 *
 * - `const r = refuseWithoutSocketProof(request); if (r) return r;` as top-level
 *   statements of the handler, with every credential use after them; or
 * - every credential use inside the then-branch of an `if` whose condition is
 *   `socketProofHolds(request)`, alone or as a conjunct of `&&` (the chat route,
 *   which must still answer a caller who brings their own token).
 *
 * A credential used outside any exported handler is a failure too: a module-level
 * helper would run without the check.
 */
import { readFileSync, readdirSync, statSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import ts from "typescript";
import { describe, expect, it } from "vitest";

const SRC = fileURLToPath(new URL("../..", import.meta.url));
const API = join(SRC, "app", "api");
const GATE = join(SRC, "lib", "socket-proof-gate.ts");
/**
 * The proof machinery itself. Exempt from the credential scan (it reads
 * DASHBOARD_ALLOW_REMOTE and is passed `process.env` whole) -- and the exemption is
 * kept honest by a test below that it reads no secret-looking variable.
 */
const PROOF_MODULES = new Set([GATE, join(SRC, "lib", "dashboard-exposure.mjs")]);
const PROOF_CALLS = new Set(["refuseWithoutSocketProof", "socketProofHolds"]);
const HTTP_METHODS = new Set(["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"]);
const SECRET_NAME = /TOKEN|SECRET|JWT|KEY|PASSWORD|CREDENTIAL/i;

function walk(dir: string): string[] {
  return readdirSync(dir).flatMap((entry) => {
    const path = join(dir, entry);
    return statSync(path).isDirectory() ? walk(path) : [path];
  });
}

function parse(file: string, source = readFileSync(file, "utf8")): ts.SourceFile {
  return ts.createSourceFile(file, source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TS);
}

/** A module specifier as a file under src/, or null for a package (next, node:*). */
function resolveImport(from: string, specifier: string): string | null {
  let base: string;
  if (specifier.startsWith("@/")) base = join(SRC, specifier.slice(2));
  else if (specifier.startsWith(".")) base = resolve(dirname(from), specifier);
  else return null;
  for (const candidate of [base, `${base}.ts`, `${base}.tsx`, `${base}.mjs`, `${base}.js`, join(base, "index.ts")]) {
    try {
      if (statSync(candidate).isFile()) return candidate;
    } catch {
      // try the next extension
    }
  }
  throw new Error(`${relative(SRC, from)} imports ${specifier}, which does not resolve; the ratchet fails closed`);
}

function isProcessEnv(node: ts.Node): boolean {
  return (
    ts.isPropertyAccessExpression(node) &&
    ts.isIdentifier(node.expression) &&
    node.expression.text === "process" &&
    node.name.text === "env"
  );
}

/** Nodes that read a secret from the environment, per the rule in the header. */
function secretEnvReads(sf: ts.SourceFile): ts.Node[] {
  const found: ts.Node[] = [];
  const visit = (node: ts.Node) => {
    if (isProcessEnv(node)) {
      const parent = node.parent;
      const literalName =
        ts.isPropertyAccessExpression(parent) && parent.expression === node
          ? parent.name.text
          : ts.isElementAccessExpression(parent) &&
              parent.expression === node &&
              ts.isStringLiteral(parent.argumentExpression)
            ? parent.argumentExpression.text
            : null;
      if (literalName === null || SECRET_NAME.test(literalName)) found.push(node);
    }
    ts.forEachChild(node, visit);
  };
  visit(sf);
  return found;
}

type Import = { local: string; file: string };

function importsOf(file: string, sf: ts.SourceFile): Import[] {
  const out: Import[] = [];
  for (const statement of sf.statements) {
    if (!ts.isImportDeclaration(statement) || !ts.isStringLiteral(statement.moduleSpecifier)) continue;
    const clause = statement.importClause;
    if (!clause || clause.isTypeOnly) continue;
    const target = resolveImport(file, statement.moduleSpecifier.text);
    if (target === null) continue;
    if (clause.name) out.push({ local: clause.name.text, file: target });
    const bindings = clause.namedBindings;
    if (bindings && ts.isNamespaceImport(bindings)) out.push({ local: bindings.name.text, file: target });
    if (bindings && ts.isNamedImports(bindings)) {
      for (const element of bindings.elements) {
        if (!element.isTypeOnly) out.push({ local: element.name.text, file: target });
      }
    }
  }
  // A dynamic import() could pull anything in out of sight of this walk.
  const visit = (node: ts.Node) => {
    if (ts.isCallExpression(node) && node.expression.kind === ts.SyntaxKind.ImportKeyword) {
      throw new Error(`${relative(SRC, file)} uses dynamic import(); the ratchet cannot follow it`);
    }
    ts.forEachChild(node, visit);
  };
  visit(sf);
  return out;
}

const credentialCache = new Map<string, boolean>();

/** Whether a module reads a secret, itself or through anything it imports. */
function isCredentialModule(file: string, seen = new Set<string>()): boolean {
  if (PROOF_MODULES.has(file)) return false;
  const cached = credentialCache.get(file);
  if (cached !== undefined) return cached;
  if (seen.has(file)) return false; // a cycle: the module that started it decides
  seen.add(file);
  const sf = parse(file);
  const result =
    secretEnvReads(sf).length > 0 || importsOf(file, sf).some((imp) => isCredentialModule(imp.file, seen));
  credentialCache.set(file, result);
  return result;
}

type Handler = { name: string; body: ts.Block; param: string | null };

function exportedHandlers(sf: ts.SourceFile): Handler[] {
  const handlers: Handler[] = [];
  const exported = (node: ts.Node) =>
    ts.canHaveModifiers(node) && (ts.getModifiers(node) ?? []).some((m) => m.kind === ts.SyntaxKind.ExportKeyword);
  const firstParam = (params: ts.NodeArray<ts.ParameterDeclaration>) =>
    params[0] && ts.isIdentifier(params[0].name) ? params[0].name.text : null;
  for (const statement of sf.statements) {
    if (ts.isFunctionDeclaration(statement) && exported(statement) && statement.name && statement.body) {
      if (HTTP_METHODS.has(statement.name.text)) {
        handlers.push({ name: statement.name.text, body: statement.body, param: firstParam(statement.parameters) });
      }
    }
    if (ts.isVariableStatement(statement) && exported(statement)) {
      for (const decl of statement.declarationList.declarations) {
        if (!ts.isIdentifier(decl.name) || !HTTP_METHODS.has(decl.name.text)) continue;
        const init = decl.initializer;
        if (init && (ts.isArrowFunction(init) || ts.isFunctionExpression(init)) && ts.isBlock(init.body)) {
          handlers.push({ name: decl.name.text, body: init.body, param: firstParam(init.parameters) });
        } else {
          throw new Error(`export const ${decl.name.text} is not a function with a block body; cannot check it`);
        }
      }
    }
    if (ts.isExportDeclaration(statement)) {
      throw new Error("a route re-exports a handler; the ratchet cannot see its body");
    }
  }
  return handlers;
}

/** Whether `node` is `<helper>(<param>)` with `helper` imported from the gate module. */
function isProofCall(node: ts.Node, helper: string, param: string | null, gateLocals: Map<string, string>): boolean {
  return (
    param !== null &&
    ts.isCallExpression(node) &&
    ts.isIdentifier(node.expression) &&
    gateLocals.get(node.expression.text) === helper &&
    node.arguments.length === 1 &&
    ts.isIdentifier(node.arguments[0]) &&
    node.arguments[0].text === param
  );
}

function conjuncts(node: ts.Expression): ts.Expression[] {
  if (ts.isParenthesizedExpression(node)) return conjuncts(node.expression);
  if (ts.isBinaryExpression(node) && node.operatorToken.kind === ts.SyntaxKind.AmpersandAmpersandToken) {
    return [...conjuncts(node.left), ...conjuncts(node.right)];
  }
  return [node];
}

/** End position of the `const r = refuseWithoutSocketProof(req); if (r) return r;` pair, or null. */
function refusalGuardEnd(handler: Handler, gateLocals: Map<string, string>): number | null {
  const statements = handler.body.statements;
  for (let i = 0; i + 1 < statements.length; i += 1) {
    const first = statements[i];
    if (!ts.isVariableStatement(first) || first.declarationList.declarations.length !== 1) continue;
    const decl = first.declarationList.declarations[0];
    if (!ts.isIdentifier(decl.name) || !decl.initializer) continue;
    if (!isProofCall(decl.initializer, "refuseWithoutSocketProof", handler.param, gateLocals)) continue;
    const second = statements[i + 1];
    if (!ts.isIfStatement(second) || second.elseStatement) return null;
    if (!ts.isIdentifier(second.expression) || second.expression.text !== decl.name.text) return null;
    const then = ts.isBlock(second.thenStatement) ? second.thenStatement.statements[0] : second.thenStatement;
    if (!then || !ts.isReturnStatement(then) || !then.expression) return null;
    if (!ts.isIdentifier(then.expression) || then.expression.text !== decl.name.text) return null;
    return second.getEnd();
  }
  return null;
}

/** Whether `node` sits in the then-branch of `if (... && socketProofHolds(req) && ...)`. */
function insideProofBranch(node: ts.Node, handler: Handler, gateLocals: Map<string, string>): boolean {
  for (let child = node, parent = node.parent; parent && child !== handler.body; child = parent, parent = parent.parent) {
    if (
      ts.isIfStatement(parent) &&
      parent.thenStatement === child &&
      conjuncts(parent.expression).some((c) => isProofCall(c, "socketProofHolds", handler.param, gateLocals))
    ) {
      return true;
    }
  }
  return false;
}

type RouteReport = { credentialed: boolean; handlers: string[]; violations: string[] };

/** Check one route's source. Exported shape so the self-tests below can feed it fakes. */
function analyseRoute(file: string, source?: string): RouteReport {
  const sf = parse(file, source);
  const imports = importsOf(file, sf);
  const credentialLocals = new Set(imports.filter((imp) => isCredentialModule(imp.file)).map((imp) => imp.local));
  const gateLocals = new Map<string, string>();
  for (const statement of sf.statements) {
    if (!ts.isImportDeclaration(statement) || !ts.isStringLiteral(statement.moduleSpecifier)) continue;
    if (resolveImport(file, statement.moduleSpecifier.text) !== GATE) continue;
    const bindings = statement.importClause?.namedBindings;
    if (bindings && ts.isNamedImports(bindings)) {
      for (const element of bindings.elements) {
        const imported = (element.propertyName ?? element.name).text;
        if (PROOF_CALLS.has(imported)) gateLocals.set(element.name.text, imported);
      }
    }
  }

  // Every place this route touches a credential.
  const uses: ts.Node[] = [...secretEnvReads(sf)];
  const visit = (node: ts.Node) => {
    if (ts.isIdentifier(node) && credentialLocals.has(node.text) && !ts.isImportSpecifier(node.parent) && !ts.isImportClause(node.parent) && !ts.isNamespaceImport(node.parent)) {
      uses.push(node);
    }
    ts.forEachChild(node, visit);
  };
  visit(sf);

  const handlers = exportedHandlers(sf);
  const violations: string[] = [];
  const guardEnds = new Map(handlers.map((h) => [h, refusalGuardEnd(h, gateLocals)]));
  for (const use of uses) {
    const where = `${relative(SRC, file)}:${sf.getLineAndCharacterOfPosition(use.getStart()).line + 1}`;
    const handler = handlers.find((h) => use.getStart() >= h.body.getStart() && use.getEnd() <= h.body.getEnd());
    if (!handler) {
      violations.push(`${where} touches a credential (${use.getText()}) outside an exported handler`);
      continue;
    }
    const guardEnd = guardEnds.get(handler);
    if (guardEnd !== null && guardEnd !== undefined && use.getStart() >= guardEnd) continue;
    if (insideProofBranch(use, handler, gateLocals)) continue;
    violations.push(
      `${where} ${handler.name} touches a credential (${use.getText()}) before calling ` +
        `refuseWithoutSocketProof(${handler.param ?? "<no request parameter>"}) or inside ` +
        `if (socketProofHolds(...))`
    );
  }
  return { credentialed: uses.length > 0, handlers: handlers.map((h) => h.name), violations };
}

const ROUTES = walk(API).filter((file) => file.endsWith(`${"/"}route.ts`) || file.endsWith(`${"\\"}route.ts`));

describe("route inventory: the socket proof (D18, second layer)", () => {
  it("actually finds the routes, and sees every credentialed one as credentialed", () => {
    // An inventory that inventories nothing passes; this is the guard against that.
    const credentialed = ROUTES.filter((file) => analyseRoute(file).credentialed).map((file) =>
      relative(API, dirname(file)).split("\\").join("/")
    );
    expect(credentialed).toEqual(
      expect.arrayContaining([
        "chat/completions",
        "models",
        "node/contribution",
        "node/control",
        "node/telemetry",
        "sandbox/logs/stream",
        "status",
        "telemetry/all",
        "usage",
      ])
    );
  });

  it.each(ROUTES.map((file) => [relative(API, file), file]))(
    "%s calls the proof helper before every credential it touches",
    (_name, file) => {
      expect(analyseRoute(file).violations).toEqual([]);
    }
  );

  it("exempts only proof modules that read no secret themselves", () => {
    for (const file of PROOF_MODULES) {
      const names = [...readFileSync(file, "utf8").matchAll(/process\.env\.([A-Z0-9_]+)/g)].map((m) => m[1]);
      expect(names.filter((name) => SECRET_NAME.test(name))).toEqual([]);
    }
  });
});

describe("the ratchet itself catches what it exists to catch", () => {
  // A fake route that lives where real routes live, so `@/lib/...` resolves for real.
  const FAKE = join(API, "fake", "route.ts");
  const check = (source: string) => analyseRoute(FAKE, source).violations;

  it("flags a handler that forwards a node token with no proof call", () => {
    expect(
      check(`import { nodeHeaders } from "@/lib/node-api";
export async function GET(request: Request) { return fetch("x", { headers: nodeHeaders() }); }`)
    ).toHaveLength(1);
  });

  it("flags a direct secret env read, and a computed one", () => {
    expect(check(`export async function GET(request: Request) { return process.env.SCHEDULER_OPERATOR_TOKEN; }`)).toHaveLength(1);
    expect(check(`export async function GET(request: Request) { const k = "X"; return process.env[k]; }`)).toHaveLength(1);
  });

  it("flags the proof call when it comes after the credential, or its result is ignored", () => {
    expect(
      check(`import { refuseWithoutSocketProof } from "@/lib/socket-proof-gate";
export async function GET(request: Request) { const t = process.env.NODE_AUTH_TOKEN;
  const refused = refuseWithoutSocketProof(request); if (refused) return refused; return t; }`)
    ).toHaveLength(1);
    expect(
      check(`import { refuseWithoutSocketProof } from "@/lib/socket-proof-gate";
export async function GET(request: Request) { const refused = refuseWithoutSocketProof(request);
  return process.env.NODE_AUTH_TOKEN; }`)
    ).toHaveLength(1);
  });

  it("flags a lookalike helper that is not the gate's", () => {
    expect(
      check(`const refuseWithoutSocketProof = (_r: Request) => null;
export async function GET(request: Request) { const refused = refuseWithoutSocketProof(request);
  if (refused) return refused; return process.env.NODE_AUTH_TOKEN; }`)
    ).toHaveLength(1);
  });

  it("flags a credential used outside the then-branch of socketProofHolds", () => {
    expect(
      check(`import { socketProofHolds } from "@/lib/socket-proof-gate";
import { playgroundCredential } from "@/lib/playground-credential";
export async function POST(request: Request) { if (socketProofHolds(request)) {} else { await playgroundCredential(); } }`)
    ).toHaveLength(1);
  });

  it("flags a credential in a module-level helper", () => {
    expect(check(`const token = () => process.env.SCHEDULER_NETWORK_AUTH_TOKEN;
export async function GET(request: Request) { return token(); }`)).toHaveLength(1);
  });

  it("accepts both correct shapes", () => {
    expect(
      check(`import { refuseWithoutSocketProof } from "@/lib/socket-proof-gate";
import { nodeHeaders } from "@/lib/node-api";
export async function GET(request: Request) { const refused = refuseWithoutSocketProof(request);
  if (refused) return refused; return fetch("x", { headers: nodeHeaders() }); }`)
    ).toEqual([]);
    expect(
      check(`import { socketProofHolds } from "@/lib/socket-proof-gate";
import { playgroundCredential } from "@/lib/playground-credential";
export async function POST(request: Request) { if (ok && socketProofHolds(request)) { await playgroundCredential(); } }`)
    ).toEqual([]);
  });
});
