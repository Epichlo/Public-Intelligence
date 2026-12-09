/**
 * The browser half of `scripts/verify_browser.py` (ROADMAP N2, decision D25).
 *
 * Reads a brief as JSON on stdin, drives the built dashboard in a real Chromium
 * through Playwright, and prints ONE line of JSON on stdout: what it saw. It
 * decides nothing. Every verdict is made in Python, where each one is shown failing
 * on a broken page without a browser (`tests/test_verify_browser.py`). Waiting is
 * not deciding: a wait that times out records what was there instead.
 *
 * Exit 3 with `{ "cannot_run": reason }` when no browser can be launched: neither
 * Playwright's own Chromium nor the system's Chrome. That is UNVERIFIED, not a pass.
 *
 * Diagnostics go to stderr; the Python side keeps them in browser.log.
 */
const EXIT_CANNOT_RUN = 3;

/** The brief arrives on stdin. Read as a stream: no `fs` in a website file (D18 (f)). */
async function readBrief() {
  let text = "";
  process.stdin.setEncoding("utf8");
  for await (const chunk of process.stdin) text += chunk;
  return JSON.parse(text);
}

const brief = await readBrief();
const jwtShape = new RegExp(brief.jwt_shape);
const say = (...parts) => console.error("[browser]", ...parts);

/** Poll `read` until `done(value)` or `timeoutMs`; return the last value either way. */
async function until(read, done, timeoutMs) {
  const deadline = Date.now() + timeoutMs;
  let value = await read().catch(() => null);
  while (!done(value) && Date.now() < deadline) {
    await new Promise((resolve) => setTimeout(resolve, 250));
    value = await read().catch(() => null);
  }
  return value;
}

async function launch(chromium) {
  try {
    const browser = await chromium.launch();
    return { browser, name: `Playwright's Chromium ${browser.version()}` };
  } catch (first) {
    try {
      const browser = await chromium.launch({ channel: "chrome" });
      return { browser, name: `the system's Chrome ${browser.version()}` };
    } catch (second) {
      const line = (error) => String(error?.message ?? error).split("\n")[0];
      return { reason: `no Playwright Chromium (${line(first)}) and no Chrome (${line(second)})` };
    }
  }
}

// -- what the page shows ------------------------------------------------------------

const nodeIdOf = (page) =>
  page.evaluate(() => {
    for (const p of document.querySelectorAll("p")) {
      if (p.textContent?.trim().startsWith("Node ID:")) {
        return p.querySelector("span")?.textContent?.trim() ?? null;
      }
    }
    return null;
  });

const badgeOf = (page) =>
  page.evaluate(() => {
    for (const span of document.querySelectorAll("span")) {
      const text = span.textContent?.trim();
      if (text === "ACTIVE RUNTIME" || text === "STOPPED" || text === "UNREACHABLE") return text;
    }
    return null;
  });

const requestsOf = (page) =>
  page.evaluate(() => {
    const panel = document.querySelector('[aria-labelledby="contribution-heading"]');
    if (!panel) return null;
    for (const dt of panel.querySelectorAll("dt")) {
      if (dt.textContent?.trim() === "Requests") {
        const value = Number.parseInt(dt.nextElementSibling?.textContent ?? "", 10);
        return Number.isFinite(value) ? value : null;
      }
    }
    return null;
  });

const modelsOf = (page) =>
  page.evaluate(() => [...document.querySelectorAll("select option")].map((o) => o.value));

/** The assistant's reply: the text from the stand-in's marker to the end of its line. */
const replyOf = (page) =>
  page.evaluate(() => {
    const text = document.body.innerText;
    const at = text.indexOf("[spoof-ollama:");
    return at < 0 ? null : text.slice(at).split("\n")[0];
  });

/** A refusal the playground shows: its error banner, or its catalogue notice. */
const refusalOf = (page) =>
  page.evaluate(() => {
    for (const h4 of document.querySelectorAll("h4")) {
      const box = h4.closest("div.rounded-xl");
      if (box) return box.textContent?.trim() || null;
    }
    const retry = [...document.querySelectorAll("button")].find(
      (b) => b.textContent?.trim() === "Retry"
    );
    return retry?.parentElement?.textContent?.trim() || null;
  });

const bodyText = (page) => page.evaluate(() => document.body.innerText);

/** Ask the node itself, with its own token, whether its runtime runs. */
async function nodeRunning() {
  try {
    const response = await fetch(`${brief.node_url}/api/v1/node/telemetry`, {
      headers: { "X-Network-Auth-Token": brief.node_token },
    });
    if (!response.ok) return null;
    const data = await response.json();
    return data.status === "ready" || data.status === "running";
  } catch {
    return null;
  }
}

async function send(page, prompt) {
  const box = page.getByPlaceholder(/Enter prompt/);
  await box.fill(prompt, { timeout: 10_000 });
  await box.press("Enter");
}

/** Wait for a streamed reply to stop growing; return it, or null. */
async function settledReply(page, timeoutMs) {
  const first = await until(() => replyOf(page), (v) => Boolean(v), timeoutMs);
  if (!first) return null;
  let previous = first;
  for (let i = 0; i < 40; i += 1) {
    await new Promise((resolve) => setTimeout(resolve, 500));
    const now = await replyOf(page);
    if (now === previous) return now;
    previous = now;
  }
  return previous;
}

// -- the run --------------------------------------------------------------------------

async function main() {
  let chromium;
  try {
    ({ chromium } = await import("playwright-core"));
  } catch (error) {
    console.log(JSON.stringify({ cannot_run: `playwright-core does not load: ${error}` }));
    return EXIT_CANNOT_RUN;
  }
  const launched = await launch(chromium);
  if (!launched.browser) {
    console.log(JSON.stringify({ cannot_run: launched.reason }));
    return EXIT_CANNOT_RUN;
  }
  const { browser } = launched;
  const observed = {
    browser: launched.name,
    page_errors: [],
    scan: { responses: 0, leaks: [] },
    logs: { connected: false, text: "" },
  };

  const scans = [];
  /** Every /api answer the remote-mode origin gave this browser, as path and status. */
  const remoteApi = [];
  const scan = async (response) => {
    const url = response.url();
    let text = JSON.stringify(await response.allHeaders().catch(() => ({})));
    if (url.includes("/api/sandbox/logs/stream")) {
      // An event stream never ends while the page is open, so its body cannot be
      // awaited. Its status is what the viewer's connection depends on.
      if (response.status() === 200) observed.logs.connected = true;
    } else {
      const body = await Promise.race([
        response.text().catch(() => ""),
        new Promise((resolve) => setTimeout(() => resolve(""), 15_000)),
      ]);
      text += body;
    }
    observed.scan.responses += 1;
    if (url.startsWith(`${brief.remote}/api/`)) {
      remoteApi.push({ path: new URL(url).pathname, status: response.status() });
    }
    for (const [needle, value] of Object.entries(brief.needles)) {
      if (value && text.includes(value)) observed.scan.leaks.push({ url, needle });
    }
    if (jwtShape.test(text)) observed.scan.leaks.push({ url, needle: "a JWT" });
  };

  const context = await browser.newContext();
  context.on("response", (response) => scans.push(scan(response)));
  context.on("page", (page) =>
    page.on("pageerror", (error) => observed.page_errors.push(`${page.url()}: ${error}`))
  );

  try {
    // 1. The dashboard, opened before anything was served (F16, F19, F11's "before").
    const dash = await context.newPage();
    await dash.goto(`${brief.local}/dashboard`);
    const nodeId = await until(() => nodeIdOf(dash), Boolean, 30_000);
    const badge = await until(() => badgeOf(dash), (v) => v === "ACTIVE RUNTIME", 15_000);
    const before = await until(() => requestsOf(dash), (v) => v !== null, 20_000);
    observed.dashboard = {
      node_id: nodeId,
      badge,
      text: await bodyText(dash),
      requests_before: before,
    };
    say("dashboard", JSON.stringify({ nodeId, badge, before }));

    // 2. The playground, in a second tab, on a coordinator nobody minted a token for (F17).
    const play = await context.newPage();
    await play.goto(`${brief.local}/playground`);
    const models = await until(() => modelsOf(play), (v) => v?.includes(brief.model), 30_000);
    let reply = null;
    if (models?.includes(brief.model)) {
      await send(play, "Say hello in five words.");
      reply = await settledReply(play, 60_000);
    }
    observed.playground = { models: models ?? [], reply, error: await refusalOf(play) };
    say("playground", JSON.stringify(observed.playground));

    // 3. The first tab's Contributed panel, never reloaded (F11).
    observed.contribution = {
      requests_after: await until(() => requestsOf(dash), (v) => v === 1, 45_000),
    };

    // 4. Start/stop, checked against the node itself (F19).
    await dash.bringToFront();
    const control = {};
    await dash.getByRole("button", { name: "Stop Host Node" }).click({ timeout: 10_000 });
    control.stopped_badge = await until(() => badgeOf(dash), (v) => v === "STOPPED", 20_000);
    control.stopped_node_running = await until(nodeRunning, (v) => v === false, 10_000);
    await dash.getByRole("button", { name: "Start Host Node" }).click({ timeout: 10_000 });
    control.started_badge = await until(
      () => badgeOf(dash),
      (v) => v === "ACTIVE RUNTIME",
      30_000
    );
    control.started_node_running = await until(nodeRunning, (v) => v === true, 10_000);
    control.error = await dash.evaluate(() => {
      const strong = [...document.querySelectorAll("strong")].find(
        (s) => s.textContent?.trim() === "Control Error:"
      );
      return strong?.parentElement?.textContent?.trim() ?? null;
    });
    observed.control = control;
    say("control", JSON.stringify(control));

    // 5. The log viewer (F19): whatever it shows, it is not a parser's complaint.
    observed.logs.text = await bodyText(dash);

    // 6. The same build bound to 0.0.0.0: remote mode serves no credential (F20, D18).
    const remote = await context.newPage();
    await remote.goto(`${brief.remote}/dashboard`);
    await new Promise((resolve) => setTimeout(resolve, 8_000));
    const remoteNode = await nodeIdOf(remote);
    await remote.goto(`${brief.remote}/playground`);
    const remoteModels = await until(() => modelsOf(remote), (v) => v?.length > 0, 10_000);
    let remoteReply = null;
    if (remoteModels?.length) {
      await send(remote, "Say hello in five words.");
      remoteReply = await settledReply(remote, 15_000);
    }
    const remoteError = await until(() => refusalOf(remote), Boolean, 15_000);
    // The playground never gets as far as sending here (its model list is refused
    // first), so the page sends the request it would have sent, from the browser.
    const chat = await remote.evaluate(async (model) => {
      const response = await fetch("/api/chat/completions", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ model, messages: [{ role: "user", content: "hi" }] }),
      });
      return { status: response.status, body: await response.text() };
    }, brief.model);
    if (!remoteReply && chat.body.includes("[spoof-ollama:")) remoteReply = chat.body.slice(0, 200);
    observed.remote = {
      node_id: remoteNode,
      reply: remoteReply,
      error: remoteError,
      chat_status: chat.status,
      api: remoteApi,
    };
    say("remote", JSON.stringify(observed.remote));
  } catch (error) {
    observed.error = String(error?.stack ?? error);
  } finally {
    await context.close().catch(() => {});
    await Promise.allSettled(scans);
    await browser.close().catch(() => {});
  }
  console.log(JSON.stringify(observed));
  return 0;
}

process.exitCode = await main();
