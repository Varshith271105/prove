/**
 * The API end to end: a real server on port 8604 with accounts on, a throwaway database and outputs folder, and its own
 * Redis key prefix. Skipped when Redis is not running.
 */
import assert from "node:assert/strict";
import { spawn, type ChildProcess } from "node:child_process";
import { createHash, randomBytes } from "node:crypto";
import { request } from "node:http";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { after, before, test } from "node:test";
import { fileURLToPath } from "node:url";
import { Redis } from "ioredis";

const ROOT = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const PORT = 8604;
const BASE = `http://127.0.0.1:${PORT}`;
const folder = mkdtempSync(path.join(tmpdir(), "prove-api-"));
const outputs = path.join(folder, "outputs");
mkdirSync(outputs);
const TOKEN = randomBytes(24).toString("hex");
process.env.PROVE_DB = path.join(folder, "test.sqlite");
process.env.PROVE_AUTH = "on";
process.env.PROVE_OUTPUTS = outputs;
const accounts = await import("./accounts.ts");

const probe = new Redis({ maxRetriesPerRequest: 1, lazyConnect: true, retryStrategy: () => null });
probe.on("error", () => {});
const redisUp = await probe.connect().then(() => probe.ping()).then(() => true, () => false);
probe.disconnect();
const skip = redisUp ? false : "Redis is not running";

let server: ChildProcess | null = null;
const PAPER = "paper_20261213_101500_ab12";
const OTHER = "paper_20261213_101501_cd34";
const cookies: Record<string, string> = {};

function writeLedger(dir: string) {
  const lines: string[] = [];
  for (const [i, check, passed] of [[1, "desk_check", false], [2, "desk_check", true]] as const) {
    const prev = lines.length ? createHash("sha256").update(lines.at(-1)!, "utf8").digest("hex") : "0".repeat(64);
    lines.push(JSON.stringify({ seq: i, at: "2026-12-13T10:00:00Z", paper_version: i === 1 ? "old" : "abc", check, instrument: "template",
      instrument_version: 2, ran: true, passed, result: { blockers: passed ? 0 : 2 }, error: null, prev }));
  }
  writeFileSync(path.join(dir, "validation_ledger.jsonl"), `${lines.join("\n")}\n`, "utf8");
}

function makePaper(id: string) {
  const dir = path.join(outputs, id);
  mkdirSync(dir, { recursive: true });
  writeFileSync(path.join(dir, "final_paper.tex"), "\\documentclass{article}\\title{Test Paper}\\begin{document}x\\end{document}\n");
  writeFileSync(path.join(dir, "job.json"), JSON.stringify({ status: "done", created: 1, heartbeat: 1, args: [], email: "",
    started: 1, finished: 2, error: null, notice: null, pid: null }));
  writeLedger(dir);
  return dir;
}

async function call(url: string, init: RequestInit & { as?: string } = {}) {
  const headers = new Headers(init.headers);
  if (init.as) headers.set("cookie", `prove_session=${cookies[init.as]}`);
  return fetch(`${BASE}${url}`, { ...init, headers, redirect: "manual" });
}

const json = (body: unknown): RequestInit => ({ method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });

async function login(who: string, email: string, password: string) {
  const res = await call("/api/auth/login", json({ email, password }));
  assert.equal(res.status, 200, await res.clone().text());
  cookies[who] = /prove_session=([^;]+)/.exec(res.headers.get("set-cookie") ?? "")![1]!;
}

before(async () => {
  if (skip) return;
  const admin = accounts.signUp("admin@example.org", "admin password 1", "Ada", true);
  const bob = accounts.signUp("bob@example.org", "bob password 12", "Bob");
  accounts.signUp("eve@example.org", "eve password 12", "Eve");
  makePaper(PAPER);
  makePaper(OTHER);
  accounts.own(PAPER, bob);
  accounts.own(OTHER, admin);
  server = spawn(process.execPath, [path.join(ROOT, "server", "api.ts")], {
    cwd: ROOT, stdio: ["ignore", "ignore", "pipe"],
    env: { ...process.env, PORT: String(PORT), HOST: "127.0.0.1", PROVE_AUTH: "on", PROVE_DB: process.env.PROVE_DB,
      PROVE_OUTPUTS: outputs, PROVE_PREFIX: `provetest${randomBytes(3).toString("hex")}`, PROVE_METRICS_TOKEN: TOKEN, PROVE_LOG_LEVEL: "warn" },
  });
  let errors = "";
  server.stderr!.on("data", (chunk: Buffer) => { errors += chunk.toString(); });
  for (let i = 0; i < 150; i++) {
    if (await fetch(`${BASE}/api/health`).then(() => true, () => false)) break;
    if (server.exitCode !== null) throw new Error(`the server stopped: ${errors}`);
    await new Promise((r) => setTimeout(r, 200));
  }
  await login("admin", "admin@example.org", "admin password 1");
  await login("bob", "bob@example.org", "bob password 12");
  await login("eve", "eve@example.org", "eve password 12");
});

after(async () => {
  if (server && server.exitCode === null) {
    const stopped = new Promise((resolve) => server!.once("exit", resolve));
    server.kill();
    await stopped;
  }
  accounts.close();
  rmSync(folder, { recursive: true, force: true, maxRetries: 10, retryDelay: 200 });
});

test("health checks Redis and the worker heartbeat, and every reply carries a request id", { skip }, async () => {
  const res = await call("/api/health");
  assert.equal(res.status, 200);
  assert.deepEqual(await res.json(), { ok: false, redis: true, worker: false }); // no worker on this test prefix
  assert.match(res.headers.get("x-request-id") ?? "", /^[0-9a-f-]{36}$/);
  const traced = await call("/api/health", { headers: { "x-request-id": "trace-12345678" } });
  assert.equal(traced.headers.get("x-request-id"), "trace-12345678");
  const bad = await call("/api/health", { headers: { "x-request-id": "<script>" } });
  assert.notEqual(bad.headers.get("x-request-id"), "<script>");
});

test("the API docs are self-hosted, open, and work under the strict content policy", { skip }, async () => {
  const page = await call("/api/docs");
  assert.equal(page.status, 200);
  const html = await page.text();
  const csp = page.headers.get("content-security-policy") ?? "";
  assert.match(csp, /script-src 'self';/);
  assert.doesNotMatch(csp, /unsafe-eval|script-src[^;]*unsafe-inline/);
  assert.ok(!/<script(?![^>]*\bsrc=)[^>]*>/i.test(html), "no inline script");
  assert.ok(!/(src|href)="https?:/i.test(html), "no outside assets");
  const assets = [...html.matchAll(/(?:src|href)="(\/api\/docs\/static\/[^"]+)"/g)].map((m) => m[1]!);
  assert.ok(assets.some((a) => a.endsWith("swagger-ui-bundle.js")));
  for (const asset of assets) assert.equal((await call(asset)).status, 200, asset);
  assert.equal((await call("/api/docs/static/swagger-initializer.js")).status, 200);
  const spec = await (await call("/api/openapi.json")).json() as { openapi: string; paths: Record<string, Record<string, unknown>> };
  assert.match(spec.openapi, /^3\./);
  assert.ok(spec.paths["/api/runs/{id}/ledger"]?.get);
  assert.ok(spec.paths["/api/runs/{id}"]?.delete);
  assert.ok(spec.paths["/api/auth/password"]?.post);
  assert.ok(spec.paths["/api/runs/{id}/revise"]?.post);
  assert.ok(!spec.paths["/api/docs/json"], "the docs' own routes are hidden");
});

test("signed-out requests are refused except sign-in, health and docs", { skip }, async () => {
  assert.equal((await call("/api/runs")).status, 401);
  assert.equal((await call(`/api/runs/${PAPER}/ledger`)).status, 401);
  assert.equal((await call("/api/metrics")).status, 401);
  assert.equal((await call("/api/auth/me")).status, 200);
});

test("cross-site writes and unknown host names are still refused", { skip }, async () => {
  const forged = await call(`/api/runs/${PAPER}`, { method: "DELETE", as: "bob", headers: { origin: "https://evil.example" } });
  assert.equal(forged.status, 403);
  assert.ok(existsSync(path.join(outputs, PAPER)));
  const rebound = await new Promise<number>((resolve, reject) => { // fetch will not send another Host header
    request({ host: "127.0.0.1", port: PORT, path: "/api/health", headers: { host: "evil.example" } }, (res) => { res.resume(); resolve(res.statusCode ?? 0); })
      .on("error", reject).end();
  });
  assert.equal(rebound, 421);
});

test("metrics are Prometheus text for administrators and the scrape token only", { skip }, async () => {
  assert.equal((await call("/api/metrics", { as: "bob" })).status, 403);
  assert.equal((await call("/api/metrics", { headers: { authorization: "Bearer wrong-token-0123456789" } })).status, 401);
  const scraped = await call("/api/metrics", { headers: { authorization: `Bearer ${TOKEN}` } });
  assert.equal(scraped.status, 200);
  assert.match(scraped.headers.get("content-type") ?? "", /text\/plain; version=0\.0\.4/);
  const text = await (await call("/api/metrics", { as: "admin" })).text();
  assert.match(text, /^# TYPE prove_http_requests_total counter$/m);
  assert.match(text, /prove_http_requests_total\{method="GET",route="\/api\/health",status="200"\} \d+/);
  assert.match(text, /prove_redis_up 1/);
  assert.match(text, /prove_queue_jobs\{state="waiting"\} 0/);
  assert.match(text, /prove_lab_jobs\{state="running"\} 0/);
  assert.match(text, /prove_users 3/);
  assert.match(text, /prove_papers 2/);
});

test("the ledger is served to the paper's owner only, with its chain checked", { skip }, async () => {
  const res = await call(`/api/runs/${PAPER}/ledger`, { as: "bob" });
  assert.equal(res.status, 200);
  const ledger = await res.json() as { intact: boolean; entries: { check: string; passed: boolean }[]; latest: Record<string, unknown>; version: string };
  assert.equal(ledger.intact, true);
  assert.deepEqual(ledger.entries.map((e) => e.passed), [false, true]);
  assert.deepEqual(Object.keys(ledger.latest).sort(), ["abc", "old"]);
  assert.match(ledger.version, /^[0-9a-f]{16}$/);
  assert.equal((await call(`/api/runs/${PAPER}/ledger`, { as: "eve" })).status, 404); // someone else's paper: like a missing one
  assert.equal((await call("/api/runs/paper_19990101_000000_0000/ledger", { as: "admin" })).status, 404);
  assert.equal((await call(`/api/runs/${PAPER}/ledger`, { as: "admin" })).status, 200);
});

test("validation accepts what the web app sends and refuses wrong types", { skip }, async () => {
  const bare = await call(`/api/runs/${PAPER}/lab`, { method: "POST", as: "bob" }); // a bare POST still reaches the handler
  assert.equal(bare.status, 400);
  assert.match((await bare.json() as { message: string }).message, /not finished/);
  const typed = await call(`/api/runs/${PAPER}/revise`, { ...json({ rounds: "many" }), as: "bob" });
  assert.equal(typed.status, 400);
  assert.match((await typed.json() as { message: string }).message, /rounds/);
  const titles = await call(`/api/runs/${PAPER}/own-versions`, { ...json({ titles: ["An earlier preprint", ""] }), method: "PUT", as: "bob" });
  assert.deepEqual(await titles.json(), { titles: ["An earlier preprint"] });
  const signup = await call("/api/auth/signup", json({ email: "x@example.org", password: "long password 1", name: null }));
  assert.equal(signup.status, 403); // sign-up closed, but the null name the form can send passes validation
});

test("deleting a paper is for its owner or an administrator, and erases folder and records", { skip }, async () => {
  assert.equal((await call(`/api/runs/${PAPER}`, { method: "DELETE", as: "eve" })).status, 404);
  const res = await call(`/api/runs/${PAPER}`, { method: "DELETE", as: "bob" });
  assert.equal(res.status, 200, await res.clone().text());
  assert.ok(!existsSync(path.join(outputs, PAPER)));
  assert.equal(accounts.mayUse(PAPER, accounts.listUsers().find((u) => u.email === "bob@example.org")!), false);
  assert.equal((await call(`/api/runs/${PAPER}`, { method: "DELETE", as: "bob" })).status, 404);
  assert.equal((await call(`/api/runs/${OTHER}`, { method: "DELETE", as: "admin" })).status, 200);
  const audit = await (await call("/api/audit", { as: "admin" })).json() as { entries: { action: string; target: string }[] };
  assert.ok(audit.entries.some((e) => e.action === "paper deleted" && e.target === PAPER));
  assert.equal((await call("/api/audit", { as: "bob" })).status, 403);
});

test("changing a password checks the current one and ends every other session", { skip }, async () => {
  const wrong = await call("/api/auth/password", { ...json({ current: "not it at all", password: "a brand new password" }), as: "eve" });
  assert.equal(wrong.status, 400);
  const short = await call("/api/auth/password", { ...json({ current: "eve password 12", password: "short" }), as: "eve" });
  assert.equal(short.status, 400);
  const old = cookies.eve!;
  const res = await call("/api/auth/password", { ...json({ current: "eve password 12", password: "a brand new password" }), as: "eve" });
  assert.equal(res.status, 200);
  cookies.eve = /prove_session=([^;]+)/.exec(res.headers.get("set-cookie") ?? "")![1]!;
  assert.notEqual(cookies.eve, old);
  assert.equal((await call("/api/runs", { headers: { cookie: `prove_session=${old}` } })).status, 401);
  assert.equal((await call("/api/runs", { as: "eve" })).status, 200);
  await login("eve", "eve@example.org", "a brand new password");
  assert.equal((await call("/api/auth/password", json({ current: "x", password: "yyyyyyyyyyyy" }))).status, 401);
});

test("the server applied the migrations once and recorded them", { skip }, () => {
  const db = accounts.open();
  assert.equal(accounts.schemaVersion(db), accounts.SCHEMA_VERSION);
  const rows = db.prepare("SELECT version FROM schema_version ORDER BY version").all() as { version: number }[];
  assert.deepEqual(rows.map((r) => r.version), accounts.MIGRATIONS.map((_, i) => i + 1));
  assert.ok(readFileSync(process.env.PROVE_DB!).length > 0);
});
