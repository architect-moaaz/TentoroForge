#!/usr/bin/env node
// Forge runner — walks an app's journeys in Chrome on THIS computer.
//
//   node forge_runner.mjs <server> <token> [--hidden]
//
// The app and its data stay on the Forge server. This program does only the light half:
//   1. asks the server for the journey files (waiting while the app copy starts),
//   2. listens on a port here and passes each request to the server, swapping the app's own
//      address for this one in both directions, so every address it builds still works,
//   3. runs Playwright (a visible Chrome window, unless --hidden),
//   4. sends the results back so Forge can write the report.
//
// Needs Node 18 or newer. The first run installs Playwright and Chrome into ~/.forge-runner.
import { spawn } from "node:child_process";
import fs from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";

const [serverArg, token, ...flags] = process.argv.slice(2);
if (!serverArg || !token) {
  console.error("usage: node forge_runner.mjs <server> <token> [--hidden]");
  process.exit(2);
}
const server = serverArg.replace(/\/+$/, "");
const door = (name) => `${server}/api/remote-verify/${token}/${name}`;
const hidden = flags.includes("--hidden");
const say = (m) => console.log(`[forge-runner] ${m}`);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const win = process.platform === "win32";

function run(cmd, args, opts = {}) {
  return new Promise((resolve) => {
    const child = spawn(cmd, args, { stdio: "inherit", shell: win, ...opts });
    child.on("close", (code) => resolve(code ?? 1));
    child.on("error", () => resolve(1));
  });
}

// 1. the journey files, once the app copy is up
async function manifest() {
  say("asking Forge to start the app copy...");
  const started = Date.now();
  for (;;) {
    const res = await fetch(door("manifest"));
    if (res.status === 200) return res.json();
    if (res.status !== 202) {
      console.error(`Forge said no (${res.status}): ${await res.text()}`);
      process.exit(1);
    }
    if (Date.now() - started > 10 * 60 * 1000) {
      console.error("the app copy did not come up in ten minutes");
      process.exit(1);
    }
    process.stdout.write(".");
  }
}

// 2. Playwright, installed once
async function ensurePlaywright(home) {
  fs.mkdirSync(home, { recursive: true });
  const pkg = path.join(home, "package.json");
  if (!fs.existsSync(pkg)) fs.writeFileSync(pkg, JSON.stringify({ name: "forge-runner", private: true }));
  if (!fs.existsSync(path.join(home, "node_modules", "@playwright", "test"))) {
    say("installing Playwright (first run only)...");
    if ((await run("npm", ["install", "@playwright/test"], { cwd: home })) !== 0) throw new Error("npm install failed");
  }
  // JOURNEY_CHROMIUM names a Chrome already on this computer: nothing to download.
  if (process.env.JOURNEY_CHROMIUM) return;
  say("making sure Chrome is installed (first run downloads it)...");
  if ((await run("npx", ["playwright", "install", "chromium"], { cwd: home })) !== 0) throw new Error("chromium install failed");
}

// 3. the doorway: a port on this computer -> the server -> the app copy
const SKIP_UP = new Set(["host", "connection", "content-length", "transfer-encoding", "upgrade", "keep-alive"]);
const TEXTY = /^(text\/|application\/(json|javascript|x-javascript|xml)|image\/svg)/i;

// The doorway always takes a port of its OWN choosing and swaps the app's address for ours in what
// goes up and what comes back. (Reusing the copy's port looked cleverer, but a computer that is
// also the server, or one with a service listening on IPv6 only, lets the bind succeed and the
// doorway then answers its own requests in a loop.)
function makeProxy(appOrigin, getLocalOrigin) {
  const toApp = (v) => (typeof v === "string" ? v.split(getLocalOrigin()).join(appOrigin) : v);
  const toLocal = (v) => (typeof v === "string" ? v.split(appOrigin).join(getLocalOrigin()) : v);
  return http.createServer(async (req, res) => {
    try {
      const rewriting = getLocalOrigin() !== appOrigin;
      const chunks = [];
      for await (const c of req) chunks.push(c);
      const body = Buffer.concat(chunks);
      const headers = {};
      for (const [k, v] of Object.entries(req.headers)) {
        if (SKIP_UP.has(k)) continue;
        const one = Array.isArray(v) ? v.join(", ") : v;
        headers[k] = rewriting && (k === "origin" || k === "referer") ? toApp(one) : one;
      }
      const hasBody = !["GET", "HEAD"].includes(req.method) && body.length > 0;
      const up = await fetch(`${door("proxy")}${req.url}`, {
        method: req.method,
        headers,
        body: hasBody ? body : undefined,
      });
      if (!up.ok && !(up.headers.get("content-type") || "").includes("json")) {
        res.writeHead(502).end(`Forge: ${up.status}`);
        return;
      }
      const answer = await up.json();
      if (answer.detail !== undefined) {
        res.writeHead(502, { "content-type": "text/plain" }).end(`Forge: ${JSON.stringify(answer.detail)}`);
        return;
      }
      let bytes = Buffer.from(answer.body, "base64");
      const type = (answer.headers.find(([k]) => k.toLowerCase() === "content-type") || [, ""])[1];
      if (rewriting && TEXTY.test(type)) bytes = Buffer.from(toLocal(bytes.toString("utf8")), "utf8");
      const flat = [];
      for (const [k, v] of answer.headers) flat.push(k, rewriting && k.toLowerCase() === "location" ? toLocal(v) : v);
      res.writeHead(answer.status, flat);
      const noBody = req.method === "HEAD" || [204, 205, 304].includes(answer.status);
      res.end(noBody ? undefined : bytes);
    } catch (err) {
      if (!res.headersSent) res.writeHead(502, { "content-type": "text/plain" });
      res.end(`runner: ${err.message}`);
    }
  });
}

async function listen(appPort) {
  const appOrigin = `http://127.0.0.1:${appPort}`;
  let localOrigin = "";
  const proxy = makeProxy(appOrigin, () => localOrigin);
  // A live-reload socket (the dev server's hot reload) is not carried: refuse it plainly.
  proxy.on("upgrade", (_req, socket) => socket.destroy());
  await new Promise((resolve, reject) => {
    proxy.once("error", reject);
    proxy.listen(0, "127.0.0.1", resolve);
  });
  localOrigin = `http://127.0.0.1:${proxy.address().port}`;
  return { proxy, origin: localOrigin };
}

// ── go ────────────────────────────────────────────────────────────────────
const plan = await manifest();
console.log();
const home = process.env.FORGE_RUNNER_HOME || path.join(os.homedir(), ".forge-runner");
const dir = path.join(home, `run-${token.slice(0, 8).replace(/[^A-Za-z0-9]/g, "_")}`, "journeys");
fs.mkdirSync(dir, { recursive: true });
for (const [name, b64] of Object.entries(plan.files)) fs.writeFileSync(path.join(dir, name), Buffer.from(b64, "base64"));

await ensurePlaywright(home);
const { proxy, origin } = await listen(plan.port);
say(`the app copy is reachable here on ${origin}`);

const env = {
  ...process.env,
  JOURNEY_BASE_URL: origin,
  JOURNEY_QUERY_URL: door("query"),
  JOURNEY_RESULTS: "results.json",
  ...(hidden ? {} : { JOURNEY_HEADED: "1" }),
};
say(hidden ? "running the journeys (Chrome hidden)..." : "running the journeys — watch the Chrome window...");
const code = await run("npx", ["playwright", "test", "--config", path.join(dir, "playwright.config.ts")], { cwd: home, env });
proxy.close();

const resultsFile = path.join(dir, "results.json");
if (!fs.existsSync(resultsFile)) {
  console.error("Playwright wrote no results; nothing to send.");
  process.exit(code || 1);
}
say("sending the results back to Forge...");
const sent = await fetch(door("results"), {
  method: "POST",
  headers: { "content-type": "application/json" },
  body: fs.readFileSync(resultsFile),
});
if (!sent.ok) {
  console.error(`Forge did not take the results (${sent.status}): ${await sent.text()}`);
  process.exit(1);
}
const summary = await sent.json();
for (const r of summary.results || []) {
  console.log(`  ${String(r.status).toUpperCase().padEnd(8)} ${String(r.viewport).padEnd(8)} ${r.name}${r.failing_step ? `  | failed at: ${r.failing_step}` : ""}`);
}
say("done. The report is in your Forge chat.");
process.exit(0);
