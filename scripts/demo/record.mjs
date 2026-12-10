// Records the video's scenes as numbered JPEG frames plus a timing file.
//
//   node record.mjs frames <out> --cast nat.json --meta '{"title":..}'   terminal scene
//   node record.mjs frames <out> --card title                            title card
//   node record.mjs browser <out> --state stack.json                     live dashboard
//
// Terminal scenes and cards are stepped through at 30 fps of virtual time, so each
// frame is exact whatever the machine's load. The browser scene is the real
// dashboard on the real stack, captured with Chrome's screencast as it happens;
// each frame keeps the time it was painted, and make_video.py holds every frame
// until the next one.

import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const { chromium } = require("playwright");

const HERE = dirname(fileURLToPath(import.meta.url));
const FPS = 30;

function arg(name, fallback = undefined) {
  const at = process.argv.indexOf(`--${name}`);
  return at === -1 ? fallback : process.argv[at + 1];
}

const [mode, outArg] = process.argv.slice(2);
const out = resolve(outArg);
mkdirSync(out, { recursive: true });

async function frames() {
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1920, height: 1080 }, deviceScaleFactor: 1 });
  let seconds;
  if (arg("card")) {
    await page.goto(pathToFileURL(join(HERE, "card.html")).href + `?card=${arg("card")}`);
    await page.evaluate(() => document.fonts.ready);
    seconds = await page.evaluate((name) => window.player.load(name), arg("card"));
  } else {
    const cast = JSON.parse(readFileSync(arg("cast"), "utf8"));
    const meta = JSON.parse(arg("meta", "{}"));
    await page.goto(pathToFileURL(join(HERE, "player.html")).href);
    await page.evaluate(() => document.fonts.ready);
    seconds = await page.evaluate(([c, m]) => window.player.load(c, m), [cast, meta]);
  }
  const count = Math.ceil(seconds * FPS);
  for (let i = 0; i < count; i += 1) {
    await page.evaluate((t) => window.player.renderAt(t), i / FPS);
    await page.screenshot({ path: join(out, `f${String(i).padStart(5, "0")}.jpg`), type: "jpeg", quality: 93 });
  }
  writeFileSync(join(out, "timing.json"), JSON.stringify({ fps: FPS, count }));
  await browser.close();
  console.log(`${out}: ${count} frames, ${seconds.toFixed(1)}s`);
}

// -- the live browser scene ---------------------------------------------------------

const CAPTION_CSS = `
  #demo-caption { position: fixed; left: 0; right: 0; bottom: 0; z-index: 2147483647;
    padding: 70px 74px 30px; pointer-events: none;
    background: linear-gradient(to top, rgba(8,8,10,.96) 55%, rgba(8,8,10,0));
    font-family: Geist, system-ui, sans-serif; color: #f2f0ec; }
  #demo-caption b { display: block; font: 600 15px "JetBrains Mono", monospace; color: #e87a2a;
    letter-spacing: .1em; margin-bottom: 8px; }
  #demo-caption span { font-size: 23px; line-height: 1.35; }
  #demo-caption i { position: absolute; right: 74px; bottom: 14px; font: 12px "JetBrains Mono", monospace;
    color: #6f6d72; font-style: normal; }
`;

async function caption(page, step, text) {
  await page.evaluate(
    ([css, s, t]) => {
      if (!document.getElementById("demo-caption-style")) {
        const style = document.createElement("style");
        style.id = "demo-caption-style";
        style.textContent = css;
        document.head.append(style);
      }
      let box = document.getElementById("demo-caption");
      if (!box) {
        box = document.createElement("div");
        box.id = "demo-caption";
        document.body.append(box);
      }
      box.innerHTML = `<b></b><span></span><i>caption added for the video · real recording, real time</i>`;
      box.querySelector("b").textContent = s;
      box.querySelector("span").textContent = t;
    },
    [CAPTION_CSS, step, text],
  );
}

const pause = (ms) => new Promise((r) => setTimeout(r, ms));

async function until(probe, ok, timeoutMs) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const value = await probe().catch(() => null);
    if (ok(value)) return value;
    await pause(400);
  }
  throw new Error("timed out");
}

async function smoothScroll(page, to, ms) {
  await page.evaluate(
    ([target, duration]) =>
      new Promise((done) => {
        let y = target;
        if (typeof target === "string") {
          const el = [...document.querySelectorAll("h1,h2,h3,h4,p,span,div")].find(
            (e) => e.children.length === 0 && e.textContent.trim() === target);
          // With the root zoomed, scrollY and getBoundingClientRect share units.
          y = el ? window.scrollY + el.getBoundingClientRect().top - 45 : 0;
        }
        const from = window.scrollY, start = performance.now();
        const tick = (now) => {
          const k = Math.min(1, (now - start) / duration);
          const e = k < 0.5 ? 2 * k * k : 1 - Math.pow(-2 * k + 2, 2) / 2;
          window.scrollTo(0, from + (y - from) * e);
          if (k < 1) requestAnimationFrame(tick); else done();
        };
        requestAnimationFrame(tick);
      }),
    [to, ms],
  );
}

async function browserScene() {
  const state = JSON.parse(readFileSync(arg("state"), "utf8"));
  const base = state.dashboard_url;
  const browser = await chromium.launch();
  // Chrome's screencast sends CSS pixels whatever the device scale, so the page is
  // laid out at 1280x720 and zoomed 1.5x into a 1920x1080 viewport instead.
  const context = await browser.newContext({ viewport: { width: 1920, height: 1080 }, deviceScaleFactor: 1 });
  await context.addInitScript(() => {
    document.addEventListener("DOMContentLoaded", () => {
      // The playground is taller: less zoom, so the thread and the prompt both fit.
      document.documentElement.style.zoom = location.pathname.includes("playground") ? "1.2" : "1.5";
    });
  });
  const page = await context.newPage();
  const frames = [];
  const cdp = await context.newCDPSession(page);
  let recording = false;
  cdp.on("Page.screencastFrame", async ({ data, metadata, sessionId }) => {
    if (recording) {
      const name = `f${String(frames.length).padStart(5, "0")}.jpg`;
      writeFileSync(join(out, name), Buffer.from(data, "base64"));
      frames.push({ name, t: metadata.timestamp });
    }
    await cdp.send("Page.screencastFrameAck", { sessionId }).catch(() => {});
  });

  // Load the dashboard once off camera, so the scene does not open on a blank page.
  await page.goto(`${base}/dashboard`, { waitUntil: "networkidle" });
  await page.getByText("ACTIVE RUNTIME").waitFor({ timeout: 30_000 });
  await caption(page, "THE HOST'S DASHBOARD", "A host sees its node, live telemetry, and what this machine has contributed.");
  await cdp.send("Page.startScreencast", { format: "jpeg", quality: 92, maxWidth: 1920, maxHeight: 1080 });
  recording = true;
  const t0 = Date.now();
  await pause(4500);
  await smoothScroll(page, "Hardware & Network Telemetry", 2200);
  await pause(3000);
  await smoothScroll(page, 0, 1600);
  await pause(800);

  // The playground: a request through the gateway, streamed back from the node.
  await page.goto(`${base}/playground`, { waitUntil: "networkidle" });
  await caption(page, "THE PLAYGROUND", "A request goes through the OpenAI-compatible gateway and streams back from the node.");
  const select = page.locator("select").first();
  await until(() => select.locator("option").allTextContents(), (v) => v && v.some((o) => o.includes("llama3.2:1b")), 30_000);
  await select.selectOption("llama3.2:1b");
  await pause(900);
  await smoothScroll(page, "Conversation History", 900);
  const box = page.getByPlaceholder(/Enter prompt/);
  await box.click();
  await box.pressSequentially("What does a scheduler do in a compute cluster? Two sentences.", { delay: 38 });
  await pause(500);
  await box.press("Enter");
  // The reply is finished when the page offers to submit again; leaving earlier
  // would cancel the stream, and the dashboard would rightly record a failure.
  await page.getByRole("button", { name: /Stop Generation/ }).waitFor({ timeout: 20_000 });
  await page.getByRole("button", { name: /Submit Prompt/ }).waitFor({ timeout: 240_000 });
  await pause(2200);

  // Back on the dashboard, the request is counted.
  await page.goto(`${base}/dashboard`, { waitUntil: "networkidle" });
  await caption(page, "METERED AND CREDITED", "The host's dashboard counts the request and the credits it contributed. Credits are an accounting unit, not money.");
  await smoothScroll(page, "Hardware & Network Telemetry", 1200);
  await until(
    () => page.evaluate(() => document.body.innerText),
    (text) => text && /Requests\s*\n\s*[1-9]/.test(text),
    30_000,
  );
  const shown = await page.evaluate(() => document.body.innerText);
  if (!/\bserved\b/.test(shown) || /\bfailed\b/.test(shown.split("RECENT REQUESTS")[1] || "")) {
    throw new Error("the dashboard does not show the request as served; not a usable take");
  }
  await pause(5000);
  recording = false;
  await cdp.send("Page.stopScreencast");
  const end = (Date.now() - t0) / 1000;
  writeFileSync(join(out, "timing.json"), JSON.stringify({ frames, end_t: frames[0].t + end }));
  await browser.close();
  console.log(`${out}: ${frames.length} frames over ${end.toFixed(1)}s`);
}

if (mode === "frames") await frames();
else if (mode === "browser") await browserScene();
else throw new Error(`unknown mode ${mode}`);
