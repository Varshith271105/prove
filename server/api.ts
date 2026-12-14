import { randomBytes, randomUUID, timingSafeEqual } from "node:crypto";
import { createReadStream, existsSync, writeFileSync } from "node:fs";
import { cp, mkdir, readdir, readFile, rm, stat, writeFile } from "node:fs/promises";
import path from "node:path";
import multipart from "@fastify/multipart";
import swagger from "@fastify/swagger";
import swaggerUi from "@fastify/swagger-ui";
import serveStatic from "@fastify/static";
import Fastify, { type FastifyReply, type FastifyRequest } from "fastify";
import { Redis } from "ioredis";
import type { IntakeResult, MoveState, Requirements, ReviseState, RunDetail, RunSummary, SystemStatus, Venue } from "../shared/types.ts";
import { EVENTS, EXAMPLE, HOST, OUTPUTS, PORT, PREFIX, REDIS, ROOT, RUNS_CACHE, TEMPLATES, WORKER_KEY } from "./config.ts";
import { helper, runPython } from "./engine.ts";
import * as lab from "./lab.ts";
import { DATA_FILE, engineArgs, InputError, MAX_DATA_FILES, parseSubmission } from "./inputs.ts";
import { estimate, type Finished } from "./eta.ts";
import { cancel, publish, queue, queuedIds, redis, resume, submit } from "./queue.ts";
import * as runs from "./runs.ts";
import * as accounts from "./accounts.ts";
import * as userkeys from "./userkeys.ts";
import * as connect from "./connect.ts";
import { readLedger } from "./ledger.ts";
import * as metrics from "./metrics.ts";
import { schemas } from "./schemas.ts";
import * as saved from "./state.ts";
import { registerEditor } from "./editor.ts";

// Accounts off means every visitor is the administrator, so that mode never listens beyond this computer.
const LOOPBACK = /^(127\.\d+\.\d+\.\d+|::1|localhost)$/i;
if (!accounts.AUTH && !LOOPBACK.test(HOST)) {
  console.error(`Refusing to listen on ${HOST}: accounts are off (PROVE_AUTH is not "on"), so anyone who could reach this `
    + "server would be its administrator. Listen on 127.0.0.1, or turn accounts on.");
  process.exit(1);
}
// Names this server answers to. A page on another site that points its own name at 127.0.0.1 (DNS rebinding) sends
// its own name as Host, and is refused. Public names are honoured only with accounts on.
const PUBLIC_HOSTS = accounts.AUTH ? (process.env.PROVE_PUBLIC_HOSTS ?? "").split(",").map((h) => h.trim().toLowerCase()).filter(Boolean) : [];
function knownHost(header: string | undefined) {
  if (!header) return false;
  const name = header.toLowerCase().replace(/:\d+$/, "").replace(/^\[(.*)\]$/, "$1");
  return LOOPBACK.test(name) || PUBLIC_HOSTS.includes(name);
}

// Behind a reverse proxy, PROVE_TRUST_PROXY names it (addresses or ranges, comma-separated, or "loopback"); otherwise
// forwarded-for headers are ignored, so a client cannot forge its address to slip past the sign-in limit.
// Every request gets an id (a caller's X-Request-Id when it is a plain token, else a new UUID): it is in each log line,
// JSON with the route, status and time taken, and comes back as X-Request-Id. Cookies are never logged.
const REQUEST_ID = /^[A-Za-z0-9._:-]{8,80}$/;
const app = Fastify({
  logger: { level: process.env.PROVE_LOG_LEVEL || "info", redact: ["req.headers.cookie", "req.headers.authorization", "req.headers['x-prove-keys']", "res.headers['set-cookie']"] },
  genReqId: (raw) => {
    const given = raw.headers["x-request-id"];
    return typeof given === "string" && REQUEST_ID.test(given) ? given : randomUUID();
  },
  trustProxy: process.env.PROVE_TRUST_PROXY || false,
});
app.decorateRequest("user", null);
const keysOf = new WeakMap<object, userkeys.Keys>();
app.decorateRequest("keys", {
  getter(this: object) { return keysOf.get(this) ?? {}; },
  setter(this: object, value: userkeys.Keys) { keysOf.set(this, value); },
});
declare module "fastify" {
  interface FastifyRequest { user: accounts.User | null; keys: userkeys.Keys }
}
// The person's own API keys (stored only in their browser, sent in X-Prove-Keys) travel with the whole request, so every
// engine process it starts gets them and none of the server's (server/userkeys.ts).
app.addHook("onRequest", (request, _reply, done) => {
  request.keys = userkeys.parse(request.headers[userkeys.HEADER]);
  userkeys.current.run(request.keys, done);
});
await app.register(multipart, { limits: { fileSize: 25 * 1024 * 1024, files: 40, fieldSize: 2 * 1024 * 1024, fields: 60, parts: 120 } });

// The OpenAPI document (/api/openapi.json) is built from the route schemas (server/schemas.ts); /api/docs shows it with
// Swagger UI served from this server (its own files, no inline script), so the strict policy below needs no exception.
await app.register(swagger, {
  openapi: {
    openapi: "3.0.3",
    info: { title: "Prove API", version: "1", description: "Write, import, measure, revise and move papers. Every route but sign-in, "
      + "health and these docs needs the session cookie when accounts are on; writes must come from this site (same origin)." },
    components: { securitySchemes: { session: { type: "apiKey", in: "cookie", name: accounts.SESSION_COOKIE } } },
    security: [{ session: [] }],
    tags: [{ name: "accounts" }, { name: "papers" }, { name: "venues" }, { name: "operations" }],
  },
});
await app.register(swaggerUi, { routePrefix: "/api/docs", uiConfig: { validatorUrl: null, deepLinking: false }, staticCSP: false });
app.get("/api/openapi.json", { schema: { hide: true } }, async () => app.swagger());

// A JSON route called with no body (a bare POST) gets an empty object, so its body schema does not refuse it.
app.addHook("preValidation", async (request) => {
  if (request.body === undefined && request.routeOptions.schema?.body && !request.isMultipart()) request.body = {};
});

// Error messages reach the browser without the server's file paths; the full error stays in the server log.
const scrub = (text: string) => text
  .split(ROOT).join("")
  .replace(/[A-Za-z]:[\\/][^\s'"`:]*[\\/]([^\\/\s'"`:]+)/g, "$1")
  .replace(/(?<![\w.])\/(?:home|Users|tmp|var|opt|srv|root|mnt)\/[^\s'"`:]*\/([^/\s'"`:]+)/g, "$1");
app.setErrorHandler((error: Error & { statusCode?: number }, request, reply) => {
  const status = error.statusCode && error.statusCode >= 400 ? error.statusCode : 500;
  if (status >= 500) request.log.error({ err: error, url: request.url }, "request failed");
  reply.code(status).send({ message: scrub(error.message || "Something went wrong on the server.").slice(0, 600) });
});

// Browsers get no framing by other sites, no content sniffing, and a policy that runs only this app's own scripts.
app.addHook("onSend", async (request, reply, payload) => {
  reply.header("X-Request-Id", request.id);
  reply.header("X-Content-Type-Options", "nosniff");
  reply.header("X-Frame-Options", "DENY");
  reply.header("Referrer-Policy", "same-origin");
  reply.header("Cross-Origin-Opener-Policy", "same-origin");
  reply.header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    + "img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; frame-src 'self'; object-src 'none'; "
    + "base-uri 'self'; form-action 'self'; frame-ancestors 'none'");
  return payload;
});

// Expensive work (Python for minutes, model calls) is limited: a few at a time on the server, one at a time per person,
// and a ceiling per hour on what starts paid model work, so no one can exhaust the machine or the model budget.
const HEAVY = new Set(["POST /api/import", "POST /api/intake", "GET /api/runs/:id/journals", "POST /api/runs/:id/letters/:kind",
  "GET /api/runs/:id/review-report.docx", "GET /api/runs/:id/paper.docx", "GET /api/runs/:id/latex.zip",
  "POST /api/runs/:id/requirements", "POST /api/runs/:id/figures/:figure/edit", "GET /api/runs/:id/figure-edit",
  "POST /api/runs/:id/editor/save", "POST /api/runs/:id/editor/compile", "POST /api/runs/:id/review/decide"]);
const HOURLY: Record<string, number> = { "POST /api/runs": 20, "POST /api/runs/:id/lab": 40, "POST /api/runs/:id/revise": 20,
  "POST /api/runs/:id/ready": 10, "POST /api/runs/:id/move": 20, "POST /api/runs/:id/letters/:kind": 30, "POST /api/import": 30,
  "POST /api/intake": 60, "POST /api/runs/:id/editor/save": 600, "POST /api/runs/:id/editor/compile": 60,
  "POST /api/runs/:id/review/decide": 60 };
const MAX_HEAVY = Math.max(1, Number(process.env.PROVE_HEAVY || 3));
const heavyNow = new Map<string, number>(); // person -> heavy requests running
let heavyTotal = 0;
const starts = new Map<string, number[]>(); // person + route -> start times in the last hour
const who = (request: FastifyRequest) => request.user ? `u${request.user.id}` : `ip${request.ip}`;
app.addHook("preHandler", async (request, reply) => {
  const route = `${request.method} ${request.routeOptions.url ?? ""}`;
  const limit = HOURLY[route];
  if (limit) {
    const key = `${who(request)} ${route}`;
    const recent = (starts.get(key) ?? []).filter((t) => Date.now() - t < 3_600_000);
    if (recent.length >= limit) return reply.code(429).send({ message: "That has been started many times in the last hour. Try again later." });
    const at = Date.now();
    starts.set(key, [...recent, at]); // reserved now, so simultaneous requests cannot all slip under the limit
    (request as FastifyRequest & { counted?: number }).counted = at;
  }
  if (!HEAVY.has(route)) return;
  const person = who(request);
  if ((heavyNow.get(person) ?? 0) >= 1) return reply.code(429).send({ message: "Another export or import of yours is still running. Try again when it finishes." });
  if (heavyTotal >= MAX_HEAVY) return reply.code(429).send({ message: "The server is busy with other exports and imports. Try again in a minute." });
  heavyNow.set(person, (heavyNow.get(person) ?? 0) + 1);
  heavyTotal += 1;
  (request as FastifyRequest & { heavy?: string }).heavy = person;
});
const release = async (request: FastifyRequest) => {
  const held = request as FastifyRequest & { heavy?: string };
  if (!held.heavy) return;
  heavyNow.set(held.heavy, Math.max(0, (heavyNow.get(held.heavy) ?? 1) - 1));
  heavyTotal = Math.max(0, heavyTotal - 1);
  held.heavy = undefined;
};
app.addHook("onResponse", async (request, reply) => {
  // only what actually started counts toward the hourly limit: a request refused as busy or invalid gives its slot back
  const at = (request as FastifyRequest & { counted?: number }).counted;
  if (at !== undefined && reply.statusCode >= 400) {
    const key = `${who(request)} ${request.method} ${request.routeOptions.url ?? ""}`;
    starts.set(key, (starts.get(key) ?? []).filter((t) => t !== at));
  }
});
app.addHook("onResponse", release);
app.addHook("onResponse", async (request, reply) => {
  metrics.countRequest(request.method, request.routeOptions.url ?? "(no route)", reply.statusCode, reply.elapsedTime);
});
app.addHook("onRequestAbort", release);
setInterval(() => { // forget old entries so the maps stay small
  for (const [key, times] of starts) if (!times.some((t) => Date.now() - t < 3_600_000)) starts.delete(key);
  for (const [key, count] of attempts) if (!count.some((t) => Date.now() - t < 60_000)) attempts.delete(key);
}, 600_000).unref();

// Nobody else's web page may drive this server from the user's browser: unknown Host names (DNS rebinding), writes
// from another origin, and any API request a browser marks as cross-site (an image or link on another site) are refused.
app.addHook("onRequest", async (request, reply) => {
  if (!knownHost(request.headers.host)) return reply.code(421).send({ message: "Unknown host name." });
  const origin = request.headers.origin;
  let sameOrigin = true;
  try {
    sameOrigin = !origin || new URL(origin).host === request.headers.host;
  } catch {
    sameOrigin = false;
  }
  if (request.method !== "GET" && request.method !== "HEAD" && !sameOrigin)
    return reply.code(403).send({ message: "Cross-site request refused." });
  if (request.url.startsWith("/api/") && request.headers["sec-fetch-site"] === "cross-site")
    return reply.code(403).send({ message: "Cross-site request refused." });
});

// Every API request acts as a signed-in user (unless PROVE_AUTH=on, the local user). Signing in and the system status are open.
// The docs and the metrics page (which checks its own token or an administrator) are open too.
const OPEN = /^\/api\/(auth\/|health$|docs(\/|$)|openapi\.json$|metrics$)/;
app.addHook("onRequest", async (request, reply) => {
  if (!request.url.startsWith("/api/")) return;
  request.user = accounts.userOf(accounts.tokenFrom(request.headers.cookie));
  if (!request.user && !OPEN.test(request.url.split("?")[0]!)) return reply.code(401).send({ message: "Sign in to continue." });
});

async function existingRun(request: FastifyRequest<{ Params: { id: string } }>, reply: FastifyReply) {
  const { id } = request.params;
  // someone else's paper answers exactly like a missing one, so its existence is not revealed
  if (!runs.validId(id) || !existsSync(runs.runDir(id)) || !request.user || !accounts.mayUse(id, request.user))
    return void reply.code(404).send({ message: "No such paper." });
  userkeys.remember(id, request.keys); // for this paper's later work (measuring, polishing) once its owner is known
  return id;
}

// --- accounts ---------------------------------------------------------------------------------------------------
const attempts = new Map<string, number[]>(); // address -> times of recent sign-in attempts
function throttle(address: string) {
  const recent = (attempts.get(address) ?? []).filter((t) => Date.now() - t < 60_000);
  if (recent.length >= 10) throw new InputError("Too many attempts. Wait a minute and try again.");
  attempts.set(address, [...recent, Date.now()]);
}
const secure = (request: FastifyRequest) => request.protocol === "https";

app.get("/api/auth/me", { schema: schemas.me }, async (request) => ({ user: request.user, accounts: accounts.AUTH, signup: accounts.signupOpen() }));

// With accounts off there is nothing to sign up for or into: refuse, so no stray first (admin) account is made.
app.addHook("preHandler", async (request, reply) => {
  if (!accounts.AUTH && /^\/api\/auth\/(signup|login)$/.test(request.url.split("?")[0]!)) {
    return reply.code(404).send({ message: "Sign-in is turned off on this server." });
  }
});

app.post<{ Body: { email?: string; password?: string; name?: string } }>("/api/auth/signup", { schema: schemas.signup }, async (request, reply) => {
  throttle(request.ip);
  if (!accounts.signupAllowed(String(request.body?.email ?? "")))
    return reply.code(403).send({ message: "Accounts on this server are created by its administrator." });
  try {
    const user = accounts.signUp(String(request.body?.email ?? ""), String(request.body?.password ?? ""), String(request.body?.name ?? ""));
    const { token, maxAge } = accounts.startSession(user);
    return reply.header("set-cookie", accounts.sessionCookie(token, maxAge, secure(request))).code(201).send({ user });
  } catch (error) {
    if (error instanceof accounts.AccountError) throw new InputError(error.message);
    throw error;
  }
});

app.post<{ Body: { email?: string; password?: string } }>("/api/auth/login", { schema: schemas.login }, async (request, reply) => {
  throttle(request.ip);
  try {
    const user = accounts.signIn(String(request.body?.email ?? ""), String(request.body?.password ?? ""));
    const { token, maxAge } = accounts.startSession(user);
    return reply.header("set-cookie", accounts.sessionCookie(token, maxAge, secure(request))).send({ user });
  } catch (error) {
    if (error instanceof accounts.AccountError) throw new InputError(error.message);
    throw error;
  }
});

app.post("/api/auth/logout", { schema: schemas.logout }, async (request, reply) => {
  const token = accounts.tokenFrom(request.headers.cookie);
  if (token) accounts.endSession(token);
  return reply.header("set-cookie", accounts.sessionCookie("", 0, secure(request))).send({ ok: true });
});

const workerOnline = async () => (await redis.exists(WORKER_KEY)) === 1;

async function listRuns(): Promise<RunSummary[]> {
  const cached = await redis.get(RUNS_CACHE);
  if (cached) return JSON.parse(cached) as RunSummary[];
  const queued = new Set(await queuedIds());
  const all = await Promise.all((await runs.listIds()).map((id) => runs.summary(id, queued)));
  all.sort((a, b) => b.created - a.created);
  await redis.set(RUNS_CACHE, JSON.stringify(all), "EX", 5); // also cleared on every state change
  return all;
}

/** A fast draft is polished once, as soon as it is done, by the same reviser the Revise tab runs.
 * Synchronous on purpose: the marker is created atomically ("wx") and the revise starts before anything else can run,
 * so two requests (or a request and the sweep) cannot both start it. */
function polishOnce(id: string): void {
  const dir = runs.runDir(id);
  const marker = path.join(dir, "polish_started");
  if (existsSync(marker) || existsSync(path.join(dir, "revise_state.json")) || lab.busyOn(id) || editing.has(id)) return;
  try {
    writeFileSync(marker, new Date().toISOString(), { encoding: "utf8", flag: "wx" });
  } catch {
    return; // someone else claimed it first
  }
  lab.startReady(id, dir, 2); // two rounds at most: the author can run more from the Revise tab
}

/** Polish finished fast drafts even when nobody has the page open; one at a time, as the lab runs one job. */
/** Hand the author's keys to the worker for this paper's draft: sealed in Redis under this run's secret, for a day. */
async function holdKeys(id: string, keys: userkeys.Keys) {
  userkeys.remember(id, keys);
  const sealed = userkeys.seal(keys);
  if (sealed) await redis.set(`${PREFIX}:keys:${id}`, sealed, "EX", 86_400);
}

async function sweepPolish(): Promise<void> {
  if (lab.load().waiting) return; // polish when a slot is free, so authors' own jobs go first
  const queued = new Set(await queuedIds());
  for (const id of await runs.listIds()) {
    const job = await runs.readJob(id);
    // only drafts that finished recently: an old draft the author never opened again is left as it is
    if (!runs.isFast(job) || job?.status !== "done" || queued.has(id) || !job.finished || runs.now() - job.finished > 6 * 3600) continue;
    const dir = runs.runDir(id);
    if (existsSync(path.join(dir, "polish_started")) || existsSync(path.join(dir, "revise_state.json"))) continue;
    if (!userkeys.hasModelKey(userkeys.recall(id)) && !subscribed()) continue; // only with the author's own keys, never the server's
    polishOnce(id);
    return;
  }
}

/** Stage timings of earlier clean runs, for the time estimate. */
async function history(): Promise<Finished[]> {
  const key = `${PREFIX}:cache:history`;
  const cached = await redis.get(key);
  if (cached) return JSON.parse(cached) as Finished[];
  const found: Finished[] = [];
  for (const id of await runs.listIds()) {
    const job = await runs.readJob(id);
    if (job?.status === "done" && job.finished && job.stageAt && (job.attempts ?? 0) === 1 && !job.pauses)
      found.push({ kind: runs.kindOf(job), stageAt: job.stageAt, finished: job.finished });
  }
  await redis.set(key, JSON.stringify(found), "EX", 60);
  return found;
}

app.get("/api/runs", { schema: schemas.runs }, async (request) => {
  const mine = request.user ? accounts.papersOf(request.user) : new Set<string>();
  const all = await listRuns();
  return mine ? all.filter((r) => mine.has(r.id)) : all;
});

app.get<{ Params: { id: string } }>("/api/runs/:id", { schema: schemas.run }, async (request, reply) => {
  const id = await existingRun(request, reply);
  if (!id) return reply;
  const queued = await queuedIds();
  const summary = await runs.summary(id, new Set(queued));
  const job = await runs.readJob(id);
  const quick = runs.isQuick(job);
  const fast = runs.isFast(job);
  if (fast && summary.status === "done") polishOnce(id);
  const used = await runs.usage(id);
  const detail: RunDetail = {
    ...summary,
    quick,
    fast,
    polishing: fast && lab.busyOn(id) === "revise",
    polished: fast && existsSync(path.join(runs.runDir(id), "polish_started")) && lab.busyOn(id) !== "revise",
    paperAt: await stat(path.join(runs.runDir(id), "final_paper.pdf")).then((s) => Math.round(s.mtimeMs), () => null),
    eta: summary.status === "running" || summary.status === "queued"
      ? estimate({ kind: runs.kindOf(job), step: summary.step, stageAt: job?.stageAt ?? {}, now: runs.now(), history: await history() })
      : null,
    readiness: await runs.readiness(id),
    instructions: await runs.instructions(id),
    usage: used ? { liveTokens: used.live_tokens, reusedTokens: used.reused_tokens } : null,
    ahead: Math.max(queued.indexOf(id), 0),
    workerOnline: await workerOnline(),
    ...(await runs.logLines(id)),
    resumable: job !== null,
    notice: job?.notice ?? null,
    imported: await runs.imported(id),
    report: await runs.report(id),
    reviews: await runs.reviews(id),
    references: await runs.references(id),
    outline: await runs.outline(id),
    figures: await runs.figures(id),
  };
  return detail;
});

// one Redis subscription shared by every open browser tab
const listeners = new Map<string, Set<(data: string) => void>>();
const subscriber = new Redis({ ...REDIS });
subscriber.on("error", () => {});
void subscriber.subscribe(EVENTS).catch(() => {});
subscriber.on("message", (_channel, message) => {
  const { id, ...event } = JSON.parse(message) as { id: string };
  for (const send of listeners.get(id) ?? []) send(JSON.stringify(event));
});

app.get<{ Params: { id: string } }>("/api/runs/:id/events", { schema: schemas.events }, async (request, reply) => {
  const id = await existingRun(request, reply);
  if (!id) return reply;
  reply.hijack();
  reply.raw.writeHead(200, {
    "Content-Type": "text/event-stream", "Cache-Control": "no-cache", Connection: "keep-alive",
  });
  reply.raw.write("retry: 3000\n\n");
  const send = (data: string) => reply.raw.write(`data: ${data}\n\n`);
  const set = listeners.get(id) ?? new Set();
  listeners.set(id, set.add(send));
  const ping = setInterval(() => reply.raw.write(": ping\n\n"), 20_000);
  request.raw.on("close", () => {
    clearInterval(ping);
    set.delete(send);
    if (!set.size) listeners.delete(id);
  });
});

/** Venues come from their rules (name, journal or conference, page limit), so the list and the desk check agree.
 * Folders starting with "_" hold shared rules, not venues. */
async function venues(): Promise<Venue[]> {
  const listed = new Map((await ruleVenues()).map((v) => [v.id, v]));
  const folders = (await readdir(TEMPLATES, { withFileTypes: true })).filter((e) => e.isDirectory() && !e.name.startsWith("_"));
  const all = await Promise.all(folders.map(async ({ name }) => {
    const guidelines = await readFile(path.join(TEMPLATES, name, "guidelines.md"), "utf8").catch(() => "");
    const rules = listed.get(name);
    return { id: name, name: rules?.name ?? runs.venueName(name), kind: rules?.kind ?? "conference", pageLimit: rules?.pageLimit ?? null, guidelines };
  }));
  return all.sort((a, b) => (a.kind === b.kind ? a.name.localeCompare(b.name) : a.kind === "journal" ? -1 : 1));
}

app.get("/api/venues", { schema: schemas.venues }, venues);

app.get("/api/example", { schema: schemas.example }, async () => ({
  idea: await readFile(path.join(EXAMPLE, "idea_sparse.md"), "utf8"),
  log: await readFile(path.join(EXAMPLE, "experimental_log.md"), "utf8"),
  figures: (await readdir(path.join(EXAMPLE, "figures"))).filter((f) => /\.(png|jpe?g)$/i.test(f)),
}));

app.post("/api/runs", { schema: schemas.create }, async (request, reply) => {
  if (!userkeys.hasModelKey(request.keys) && !subscribed()) throw new InputError("Add your own API key in Settings, or connect Claude or Codex there (a free Gemini or Groq key works).");
  const fields: Record<string, string> = {};
  const figures: { name: string; data: Buffer }[] = [];
  const dataFiles: { name: string; data: Buffer }[] = [];
  let template: Buffer | null = null;
  for await (const part of request.parts()) {
    if (part.type === "field") fields[part.fieldname] = String(part.value);
    else if (part.fieldname === "template") template = await part.toBuffer();
    else if (part.fieldname === "data") {
      const name = path.basename(part.filename).replace(/[^\w.-]/g, "_").replace(/^\.+/, "");
      if (!DATA_FILE.test(name)) throw new InputError(`${part.filename}: data files must be CSV, TSV, Excel (.xlsx), JSON or Parquet.`);
      if (dataFiles.length >= MAX_DATA_FILES) throw new InputError(`Up to ${MAX_DATA_FILES} data files.`);
      dataFiles.push({ name, data: await part.toBuffer() });
    } else {
      const data = await part.toBuffer();
      const name = path.basename(part.filename).replace(/[^\w.-]/g, "_").replace(/^\.+/, "");
      if (!/\.(png|jpe?g|pdf)$/i.test(name)) throw new InputError(`${part.filename}: figures must be PNG, JPG or PDF.`);
      figures.push({ name, data });
    }
  }
  const submission = parseSubmission(fields, (await venues()).map((v) => v.id), template !== null, dataFiles.length > 0);
  // With accounts on, the finished paper is mailed only to the person's own address: the server is not a relay.
  if (accounts.AUTH && submission.email) submission.email = request.user?.email ?? "";
  if (!(await redis.ping())) throw new Error("Redis is not answering.");

  const at = new Date();
  const local = new Date(at.getTime() - at.getTimezoneOffset() * 60_000);
  const stamp = local.toISOString().replace(/[-:]/g, "").replace("T", "_").slice(0, 15);
  const id = `paper_${stamp}_${randomBytes(2).toString("hex")}`;
  const dir = runs.runDir(id);
  const materials = path.join(dir, "raw_materials");
  await mkdir(path.join(materials, "figures"), { recursive: true });
  try {
    await writeFile(path.join(materials, "idea_sparse.md"), submission.idea, "utf8");
    await writeFile(path.join(materials, "experimental_log.md"), submission.log, "utf8");
    if (dataFiles.length) {
      await mkdir(path.join(materials, "data"), { recursive: true });
      for (const file of dataFiles) await writeFile(path.join(materials, "data", file.name), file.data);
    }
    const captions = JSON.parse(fields.captions || "{}") as Record<string, string>;
    if (figures.length) {
      for (const figure of figures) await writeFile(path.join(materials, "figures", figure.name), figure.data);
      const info = figures.map((f) => ({ name: f.name, caption: captions[f.name] ?? "" }));
      await writeFile(path.join(materials, "figures", "info.json"), JSON.stringify(info), "utf8");
    } else if (fields.exampleFigures === "true") {
      await cp(path.join(EXAMPLE, "figures"), path.join(materials, "figures"), { recursive: true });
    }
    let templateDir = path.join(TEMPLATES, submission.venue);
    if (submission.venue === "custom") {
      templateDir = path.join(dir, "template");
      const archive = path.join(dir, "template.zip");
      await writeFile(archive, template!);
      await helper("unpack", archive, templateDir).catch((e: Error) => { throw new InputError(e.message); });
    }
    await holdKeys(id, request.keys);
    await submit(id, engineArgs(submission, dir, templateDir), submission.email);
  } catch (error) {
    await rm(dir, { recursive: true, force: true });
    throw error;
  }
  if (request.user) accounts.own(id, request.user);
  accounts.audit(request.user, "paper created", id);
  return reply.code(201).send({ id });
});

/** A paper the author already has (LaTeX, Word or PDF) becomes a new paper that can be measured, revised and moved. */
app.post("/api/import", { schema: schemas.import }, async (request, reply) => {
  const fields: Record<string, string> = {};
  let upload: { name: string; data: Buffer } | null = null;
  for await (const part of request.parts()) {
    if (part.type === "field") fields[part.fieldname] = String(part.value);
    else {
      const name = path.basename(part.filename).replace(/[^\w.-]/g, "_").replace(/^\.+/, "");
      if (upload) throw new InputError("Import one paper at a time.");
      if (!/\.(tex|zip|docx|pdf|md|markdown|txt)$/i.test(name))
        throw new InputError(`${part.filename}: import takes a .tex file, a .zip of a LaTeX project, a Word .docx, a PDF, Markdown (.md) or plain text (.txt).`);
      upload = { name, data: await part.toBuffer() };
    }
  }
  if (!upload) throw new InputError("Choose the paper to import.");
  const folder = path.join(OUTPUTS, "_imports");
  await mkdir(folder, { recursive: true });
  const file = path.join(folder, `${randomBytes(4).toString("hex")}_${upload.name}`);
  await writeFile(file, upload.data);
  try {
    const args = ["-m", "prove.importer", file, "--name", upload.name, ...(fields.lookup === "true" ? [] : ["--no-lookup"])];
    const { stdout } = await runPython(args, 15 * 60_000).catch((e: Error) => { throw new InputError(e.message); });
    const result = JSON.parse(stdout.trim().split("\n").pop() ?? "{}") as { id: string; notes: string[] };
    await redis.del(RUNS_CACHE).catch(() => undefined); // the list cache lives 5 s anyway; the paper is imported
    if (request.user && result.id) accounts.own(result.id, request.user);
    if (result.id) accounts.audit(request.user, "paper imported", `${result.id} from ${upload.name}`);
    return reply.code(201).send(result);
  } finally {
    await rm(file, { force: true });
  }
});

/** One document read into notes: its text (Markdown, headed with its name), its pictures as figures, or "data"
 * for a data file the analysis step reads. Nothing is stored: the form keeps the result until the paper is sent. */
const INTAKE_FILE = /\.(docx|pdf|pptx|md|markdown|txt|tex|csv|tsv|xlsx|json|parquet|png|jpe?g)$/i;
const OLD_FILE = /\.(doc|ppt|xls|rtf|odt|odp)$/i;
app.post("/api/intake", { schema: schemas.intake }, async (request, reply) => {
  const fields: Record<string, string> = {};
  let upload: { name: string; data: Buffer } | null = null;
  for await (const part of request.parts()) {
    if (part.type === "field") fields[part.fieldname] = String(part.value);
    else {
      const name = path.basename(part.filename).replace(/[^\w.-]/g, "_").replace(/^\.+/, "") || "document";
      if (upload) throw new InputError("Add one document at a time.");
      if (OLD_FILE.test(name)) throw new InputError(`${part.filename}: save it in the newer format (.docx, .pptx or .xlsx) and add it again.`);
      if (!INTAKE_FILE.test(name)) throw new InputError(`${part.filename}: add Word, PDF, PowerPoint, text, data files or images.`);
      upload = { name, data: await part.toBuffer() };
    }
  }
  if (!upload) throw new InputError("Choose a document.");
  const folder = path.join(OUTPUTS, "_intake", randomBytes(6).toString("hex"));
  await mkdir(path.join(folder, "out"), { recursive: true });
  const file = path.join(folder, upload.name);
  await writeFile(file, upload.data);
  try {
    const args = ["-m", "prove.intake", file, "--out", path.join(folder, "out"), "--name", upload.name,
      ...(fields.vision === "false" ? ["--no-vision"] : [])];
    const { stdout } = await runPython(args, 10 * 60_000).catch((e: Error) => { throw new InputError(e.message); });
    const result = JSON.parse(stdout.trim().split("\n").pop() ?? "{}") as IntakeResult & { images: { file: string; caption: string }[] };
    const images = await Promise.all(result.images.map(async (image) => ({
      name: image.file, caption: image.caption,
      data: (await readFile(path.join(folder, "out", path.basename(image.file)))).toString("base64"),
    })));
    return { ...result, images };
  } finally {
    await rm(folder, { recursive: true, force: true });
  }
});

/** Words from the author while the paper is being written: a note, or the answer to a readiness question. */
async function liveRun(request: FastifyRequest<{ Params: { id: string } }>, reply: FastifyReply) {
  const id = await existingRun(request, reply);
  if (!id) return null;
  const { status } = await runs.summary(id, new Set(await queuedIds()));
  if (status !== "queued" && status !== "running" && status !== "paused") {
    void reply.code(409).send({ message: "This paper is finished. Instructions only apply while it is being written." });
    return null;
  }
  return id;
}

const words = (value: unknown) => {
  const text = typeof value === "string" ? value.trim() : "";
  if (text.length > 4000) throw new InputError("That is too long. Keep it under 4000 characters.");
  return text;
};

app.post<{ Params: { id: string }; Body: { text?: string } }>("/api/runs/:id/instructions", { schema: schemas.instructions }, async (request, reply) => {
  const id = await liveRun(request, reply);
  if (!id) return reply;
  const text = words(request.body?.text);
  if (!text) throw new InputError("Write what you want changed or added.");
  await runs.addEntry(id, { kind: "note", text });
  await publish(id, { type: "state" });
  return reply.code(201).send({ id });
});

app.post<{ Params: { id: string }; Body: { itemId?: string; answer?: string; skip?: boolean } }>(
  "/api/runs/:id/answers", { schema: schemas.answers }, async (request, reply) => {
    const id = await liveRun(request, reply);
    if (!id) return reply;
    const item = (await runs.readiness(id)).find((i) => i.id === request.body?.itemId);
    if (!item) throw new InputError("That question does not exist.");
    const text = request.body.skip ? null : words(request.body.answer);
    if (!request.body.skip && !text) throw new InputError("Write an answer, or choose Skip.");
    await runs.addEntry(id, { kind: "answer", itemId: item.id, question: item.question, text });
    await publish(id, { type: "state" });
    return reply.code(201).send({ id });
  });

app.post<{ Params: { id: string } }>("/api/runs/:id/cancel", { schema: schemas.cancel }, async (request, reply) => {
  const id = await existingRun(request, reply);
  if (!id) return reply;
  const { status } = await runs.summary(id, new Set(await queuedIds()));
  if (status !== "queued" && status !== "running" && status !== "paused")
    return reply.code(409).send({ message: "It is not running." });
  await cancel(id);
  return { id };
});

app.post<{ Params: { id: string } }>("/api/runs/:id/resume", { schema: schemas.resume }, async (request, reply) => {
  const id = await existingRun(request, reply);
  if (!id) return reply;
  const job = await runs.readJob(id);
  const { status } = await runs.summary(id, new Set(await queuedIds()));
  if (!job || status === "queued" || status === "running" || status === "done")
    return reply.code(409).send({ message: "There is nothing to resume." });
  if (!userkeys.hasModelKey(request.keys) && !subscribed()) throw new InputError("Add your own API key in Settings first.");
  await holdKeys(id, request.keys);
  await resume(id);
  return { id };
});

function sendFile(reply: FastifyReply, file: string, type: string, download?: string) {
  if (!existsSync(file)) return reply.code(404).send({ message: "That file does not exist yet." });
  if (download) reply.header("Content-Disposition", `attachment; filename="${download}"`);
  return reply.type(type).header("Cache-Control", "private, no-cache").send(createReadStream(file));
}

app.get<{ Params: { id: string }; Querystring: { download?: string } }>("/api/runs/:id/paper.pdf", { schema: schemas.pdf }, async (request, reply) => {
  const id = await existingRun(request, reply);
  if (!id) return reply;
  if (request.query.download) accounts.audit(request.user, "paper downloaded", `${id} pdf`);
  return sendFile(reply, path.join(runs.runDir(id), "final_paper.pdf"), "application/pdf",
    request.query.download ? `${id}.pdf` : undefined);
});

app.get<{ Params: { id: string } }>("/api/runs/:id/latex.zip", { schema: schemas.latex }, async (request, reply) => {
  const id = await existingRun(request, reply);
  if (!id) return reply;
  await helper("zip", runs.runDir(id));
  accounts.audit(request.user, "paper downloaded", `${id} latex.zip`);
  return sendFile(reply, path.join(runs.runDir(id), "latex.zip"), "application/zip", `${id}_latex.zip`);
});

/** Journals that publish close work, with OpenAlex's facts (open access, APC, h-index); asked for, never automatic. */
app.get<{ Params: { id: string }; Querystring: { oa?: string; maxApc?: string } }>("/api/runs/:id/journals", { schema: schemas.journals }, async (request, reply) => {
  const id = await existingRun(request, reply);
  if (!id) return reply;
  if (!existsSync(path.join(runs.runDir(id), "final_paper.tex"))) throw new InputError("The paper is not finished yet.");
  const args = ["-m", "prove.journals", runs.runDir(id)];
  if (request.query.oa === "1") args.push("--open-access");
  const apc = Number(request.query.maxApc);
  if (request.query.maxApc && Number.isFinite(apc) && apc >= 0) args.push("--max-apc", String(apc));
  const { stdout } = await runPython(args, 3 * 60_000).catch((e: Error) => { throw new InputError(e.message); });
  return JSON.parse(stdout.trim().split("\n").pop() ?? "{}");
});

/** A cover letter (POST {journal}) or a response to reviewers (POST {reviews}: the journal's comments, or empty for
 * Prove's own review), as a Word file. The response quotes only changes the agents kept. */
app.post<{ Params: { id: string; kind: string }; Body: { journal?: string; reviews?: string } }>("/api/runs/:id/letters/:kind", { schema: schemas.letters }, async (request, reply) => {
  const id = await existingRun(request, reply);
  if (!id) return reply;
  const kind = request.params.kind;
  if (kind !== "cover" && kind !== "response") throw new InputError("Choose a cover letter or a response to reviewers.");
  const dir = runs.runDir(id);
  if (!existsSync(path.join(dir, "final_paper.tex"))) throw new InputError("The paper is not finished yet.");
  const args = ["-m", "prove.letters", dir, kind];
  const journal = String(request.body?.journal ?? "").trim().slice(0, 200);
  if (kind === "cover" && journal) args.push("--journal", journal);
  const reviews = String(request.body?.reviews ?? "").slice(0, 60_000);
  let reviewsFile: string | null = null;
  if (kind === "response" && reviews.trim()) {
    reviewsFile = path.join(dir, `reviews_${randomBytes(4).toString("hex")}.txt`);
    await writeFile(reviewsFile, reviews, "utf8");
    args.push("--reviews", reviewsFile);
  }
  try {
    await runPython(args, 6 * 60_000).catch((e: Error) => { throw new InputError(e.message); });
  } finally {
    if (reviewsFile) await rm(reviewsFile, { force: true });
  }
  accounts.audit(request.user, "paper downloaded", `${id} ${kind} letter`);
  return sendFile(reply, path.join(dir, `${kind}_letter.docx`),
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document", `${id}_${kind}_letter.docx`);
});

/** The full report: peer review, revision plan, every measurement, desk check, your to-do list and versions. */
app.get<{ Params: { id: string } }>("/api/runs/:id/review-report.docx", { schema: schemas.reviewReport }, async (request, reply) => {
  const id = await existingRun(request, reply);
  if (!id) return reply;
  if (!existsSync(path.join(runs.runDir(id), "final_paper.tex"))) throw new InputError("The paper is not finished yet.");
  await runPython(["-m", "prove.report", runs.runDir(id)], 5 * 60_000).catch((e: Error) => { throw new InputError(e.message); });
  accounts.audit(request.user, "paper downloaded", `${id} review report`);
  return sendFile(reply, path.join(runs.runDir(id), "review_report.docx"),
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document", `${id}_review_report.docx`);
});

/** The paper as a Word document, made fresh from the current version. */
app.get<{ Params: { id: string } }>("/api/runs/:id/paper.docx", { schema: schemas.docx }, async (request, reply) => {
  const id = await existingRun(request, reply);
  if (!id) return reply;
  if (!existsSync(path.join(runs.runDir(id), "final_paper.pdf"))) throw new InputError("The paper is not finished yet.");
  await runPython(["-m", "prove.word", runs.runDir(id)], 10 * 60_000).catch((e: Error) => { throw new InputError(e.message); });
  accounts.audit(request.user, "paper downloaded", `${id} docx`);
  return sendFile(reply, path.join(runs.runDir(id), "paper.docx"),
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document", `${id}.docx`);
});

// one renderer per paper at a time: the gallery and a paper's page ask for many pages at once
const drawing = new Map<string, Promise<string>>();
const drawPages = (id: string) => {
  let job = drawing.get(id);
  if (!job) drawing.set(id, (job = helper("pages", runs.runDir(id)).finally(() => drawing.delete(id))));
  return job;
};

app.get<{ Params: { id: string } }>("/api/runs/:id/pages", { schema: schemas.pages }, async (request, reply) => {
  const id = await existingRun(request, reply);
  if (!id) return reply;
  if (!existsSync(path.join(runs.runDir(id), "final_paper.pdf"))) return { count: 0 };
  return { count: Number(await drawPages(id)) };
});

app.get<{ Params: { id: string; page: string } }>("/api/runs/:id/pages/:page", { schema: schemas.page }, async (request, reply) => {
  const id = await existingRun(request, reply);
  if (!id) return reply;
  if (!/^\d{1,3}$/.test(request.params.page)) return reply.code(404).send({ message: "No such page." });
  const file = path.join(runs.runDir(id), "pages", `page-${request.params.page}.png`);
  // Pages are drawn on first request, so a page asked for directly (the papers gallery) is drawn here too.
  if (!existsSync(file) && existsSync(path.join(runs.runDir(id), "final_paper.pdf"))) await drawPages(id).catch(() => "");
  return sendFile(reply, file, "image/png");
});

app.get<{ Params: { id: string; name: string } }>("/api/runs/:id/figures/:name", { schema: schemas.figure }, async (request, reply) => {
  const id = await existingRun(request, reply);
  if (!id) return reply;
  const name = path.basename(request.params.name);
  const type = /\.png$/i.test(name) ? "image/png" : "image/jpeg";
  return sendFile(reply, path.join(runs.runDir(id), "latex_writeup", "figures", name), type);
});

const editing = new saved.Leases("editing", 15 * 60); // a Set whose entries are leases in the database (server/state.ts)
const FIGURE_ID = /^[A-Za-z0-9_-]{1,60}$/;

/** Figure edits recompile the paper, so one at a time per paper, and only once it has a PDF. */
async function figureCall(request: FastifyRequest<{ Params: { id: string } }>, reply: FastifyReply, work: (id: string) => Promise<unknown>) {
  const id = await existingRun(request, reply);
  if (!id) return reply;
  if (!existsSync(path.join(runs.runDir(id), "final_paper.pdf"))) throw new InputError("The paper has no PDF yet.");
  if (editing.has(id)) throw new InputError("Another figure change is still being applied. Try again in a moment.");
  if (lab.busyOn(id) === "revise") throw new InputError("This paper is being revised. Change figures when that finishes.");
  editing.add(id);
  try {
    return await work(id);
  } finally {
    editing.delete(id);
  }
}

app.get<{ Params: { id: string } }>("/api/runs/:id/figure-edit", { schema: schemas.figureEdit }, (request, reply) =>
  figureCall(request, reply, async (id) => JSON.parse(await helper("figures", runs.runDir(id)))));

app.post<{ Params: { id: string; figure: string }; Body: { changes?: object; caption?: string } }>(
  "/api/runs/:id/figures/:figure/edit", { schema: schemas.figureChange }, (request, reply) => figureCall(request, reply, async (id) => {
    if (!FIGURE_ID.test(request.params.figure)) throw new InputError("That figure does not exist.");
    const caption = request.body?.caption;
    if (caption !== undefined && (typeof caption !== "string" || caption.length > 600)) throw new InputError("Keep the caption under 600 characters.");
    const body = Buffer.from(JSON.stringify({ changes: request.body?.changes ?? {}, caption }), "utf8").toString("base64");
    await helper("figure-edit", runs.runDir(id), request.params.figure, body).catch((e: Error) => { throw new InputError(e.message); });
    await rm(path.join(runs.runDir(id), "pages"), { recursive: true, force: true });
    return { ok: true };
  }));

app.post<{ Params: { id: string; figure: string } }>("/api/runs/:id/figures/:figure/undo", { schema: schemas.figureUndo }, (request, reply) =>
  figureCall(request, reply, async (id) => {
    if (!FIGURE_ID.test(request.params.figure)) throw new InputError("That figure does not exist.");
    await helper("figure-undo", runs.runDir(id), request.params.figure).catch((e: Error) => { throw new InputError(e.message); });
    await rm(path.join(runs.runDir(id), "pages"), { recursive: true, force: true });
    return { ok: true };
  }));

app.get<{ Params: { id: string } }>("/api/runs/:id/lab", { schema: schemas.lab }, async (request, reply) => {
  const id = await existingRun(request, reply);
  return id ? lab.state(id, runs.runDir(id)) : reply;
});

app.post<{ Params: { id: string }; Body: { only?: string[] } }>("/api/runs/:id/lab", { schema: schemas.measure }, async (request, reply) => {
  const id = await existingRun(request, reply);
  if (!id) return reply;
  if (!existsSync(path.join(runs.runDir(id), "final_paper.pdf"))) throw new InputError("The paper is not finished yet.");
  if (lab.busyOn(id)) throw new InputError("This paper is already being measured or revised. Try again when it finishes.");
  const only = request.body?.only ?? lab.INSTRUMENTS;
  if (!Array.isArray(only) || !only.length || only.some((n) => !lab.INSTRUMENTS.includes(n))) throw new InputError("Unknown measurement.");
  const venue = await runs.venueFolder(id);
  if (lab.busyOn(id)) throw new InputError("This paper is already being measured or revised. Try again when it finishes.");
  lab.start(id, runs.runDir(id), only, venue);
  return reply.code(202).send({ id });
});

/** Moving a finished paper to another venue's template, as a new paper. */
interface RuleVenue { id: string; name: string; kind: "journal" | "conference"; pageLimit: number | null }
let venueList: RuleVenue[] | null = null;
async function ruleVenues() {
  venueList ??= JSON.parse((await runPython(["-m", "prove.formatting", "venues"], 60_000)).stdout) as RuleVenue[];
  return venueList;
}

app.get<{ Params: { id: string } }>("/api/runs/:id/move", { schema: schemas.move }, async (request, reply): Promise<MoveState | typeof reply> => {
  const id = await existingRun(request, reply);
  if (!id) return reply;
  const moved = lab.movedTo(id);
  if (moved && request.user) accounts.ownLike(moved, id, request.user); // the moved paper belongs to the original's owner
  return { ...lab.progress(id, "move"), moved, venues: await ruleVenues(), current: await runs.venueFolder(id) };
});

app.post<{ Params: { id: string }; Body: { venue?: string } }>("/api/runs/:id/move", { schema: schemas.startMove }, async (request, reply) => {
  const id = await existingRun(request, reply);
  if (!id) return reply;
  if (!existsSync(path.join(runs.runDir(id), "final_paper.pdf"))) throw new InputError("The paper is not finished yet.");
  const venue = String(request.body?.venue ?? "");
  if (!(await ruleVenues()).some((v) => v.id === venue)) throw new InputError("Choose one of the listed venues.");
  if (venue === (await runs.venueFolder(id))) throw new InputError("The paper is already laid out for that venue.");
  if (lab.busyOn(id)) throw new InputError("This paper is being measured, revised or moved. Try again when it finishes.");
  if (editing.has(id)) throw new InputError("A figure change or restore is being applied to this paper. Try again in a moment.");
  lab.startMove(id, runs.runDir(id), venue);
  accounts.audit(request.user, "paper moved", `${id} to ${venue}`);
  return reply.code(202).send({ id });
});

/** The paper's own rules: the venue's guidelines and the author's requirements, read and grounded by the engine. */
const reading = new saved.Leases("reading", 15 * 60);
const OWN_FILE = "own_versions.json";

async function ownVersions(id: string): Promise<string[]> {
  try {
    const data = JSON.parse(await readFile(path.join(runs.runDir(id), OWN_FILE), "utf8")) as { titles?: unknown };
    return Array.isArray(data.titles) ? data.titles.map(String) : [];
  } catch {
    return [];
  }
}

async function requirementsCall(id: string, extra: string[], timeout = 60_000): Promise<Requirements> {
  // the engine recognises the venue from the paper when the run does not record it
  const venue = await runs.venueFolder(id);
  const own = await ownVersions(id);
  const none: Requirements = { venue: null, sources: [], items: [], unresolved: 0, own, reading: false };
  let stdout: string;
  try {
    ({ stdout } = await runPython(["-m", "prove.formatting", runs.runDir(id), "rules", ...extra, ...(venue ? ["--venue", venue] : [])], timeout));
  } catch (e) {
    if (/does not use a built-in venue|no finished paper/i.test((e as Error).message)) return none;
    throw new InputError((e as Error).message);
  }
  const last = stdout.trim().split("\n").pop() ?? "{}";
  return { ...(JSON.parse(last) as Omit<Requirements, "own" | "reading">), own, reading: reading.has(id) };
}

app.get<{ Params: { id: string } }>("/api/runs/:id/requirements", { schema: schemas.requirements }, async (request, reply) => {
  const id = await existingRun(request, reply);
  if (!id) return reply;
  return requirementsCall(id, []);
});

app.post<{ Params: { id: string } }>("/api/runs/:id/requirements", { schema: schemas.addRequirements }, async (request, reply) => {
  const id = await existingRun(request, reply);
  if (!id) return reply;
  if (reading.has(id)) throw new InputError("Rules are already being read for this paper. Wait for them to finish.");
  let origin = "guidelines";
  let source: string[] = [];
  let temp: string | null = null;
  const dir = runs.runDir(id);
  if (request.isMultipart()) {
    for await (const part of request.parts()) {
      if (part.type === "file") {
        if (!/\.pdf$/i.test(part.filename)) throw new InputError("Guidelines must be a PDF.");
        temp = path.join(dir, `guidelines_upload_${Date.now()}.pdf`);
        await writeFile(temp, await part.toBuffer());
        source = ["--pdf", temp];
      } else if (part.fieldname === "origin") {
        origin = String(part.value);
      }
    }
  } else {
    const body = (request.body ?? {}) as { origin?: string; url?: string; text?: string };
    origin = String(body.origin ?? "guidelines");
    const url = String(body.url ?? "").trim();
    const text = String(body.text ?? "").trim();
    if (url) {
      if (!/^https?:\/\/\S+$/i.test(url) || url.length > 2000) throw new InputError("Give a web address starting with http:// or https://.");
      source = ["--url", url];
    } else if (text) {
      if (text.length > 200_000) throw new InputError("That text is too long. Paste the guidelines section only.");
      temp = path.join(dir, `guidelines_text_${Date.now()}.txt`);
      await writeFile(temp, text, "utf8");
      source = ["--text-file", temp];
    }
  }
  if (!["guidelines", "author"].includes(origin)) throw new InputError("Say whether these are the venue's guidelines or your own requirements.");
  if (!source.length) throw new InputError("Give a web address, a PDF or some text.");
  reading.add(id);
  try {
    return await requirementsCall(id, ["add", origin, ...source], 600_000);
  } finally {
    reading.delete(id);
    if (temp) await rm(temp, { force: true });
  }
});

app.delete<{ Params: { id: string; source: string } }>("/api/runs/:id/requirements/:source", { schema: schemas.removeRequirement }, async (request, reply) => {
  const id = await existingRun(request, reply);
  if (!id) return reply;
  if (!/^s\d{1,4}$/.test(request.params.source)) throw new InputError("There is no such source.");
  return requirementsCall(id, ["remove", request.params.source]);
});

app.post<{ Params: { id: string }; Body: { fingerprint?: string; value?: unknown } }>("/api/runs/:id/requirements/choose", { schema: schemas.chooseRequirement }, async (request, reply) => {
  const id = await existingRun(request, reply);
  if (!id) return reply;
  const fingerprint = String(request.body?.fingerprint ?? "");
  if (!/^[0-9a-f]{12}$/.test(fingerprint)) throw new InputError("That choice no longer exists.");
  return requirementsCall(id, ["choose", fingerprint, "--value", String(request.body?.value ?? "")]);
});

app.put<{ Params: { id: string }; Body: { titles?: unknown } }>("/api/runs/:id/own-versions", { schema: schemas.ownVersions }, async (request, reply) => {
  const id = await existingRun(request, reply);
  if (!id) return reply;
  const raw = request.body?.titles;
  if (!Array.isArray(raw)) throw new InputError("Give a list of titles.");
  const titles = raw.map((t) => String(t).replace(/\s+/g, " ").trim()).filter(Boolean);
  if (titles.length > 10 || titles.some((t) => t.length > 400)) throw new InputError("Up to 10 titles, each under 400 characters.");
  await writeFile(path.join(runs.runDir(id), OWN_FILE), JSON.stringify({ titles }, null, 2), "utf8");
  return { titles };
});

/** Revision: the plan the rule table makes from the scores, saved versions, and the reviser's decisions. */
async function reviseStatus(id: string): Promise<ReviseState> {
  const { stdout } = await runPython(["-m", "prove.revise", runs.runDir(id), "status"], 60_000);
  const busyHere = lab.busyOn(id) === "lab";
  return { ...lab.progress(id, "revise"), busyHere, ...JSON.parse(stdout) } as ReviseState;
}

app.get<{ Params: { id: string } }>("/api/runs/:id/revise", { schema: schemas.revise }, async (request, reply) => {
  const id = await existingRun(request, reply);
  if (!id) return reply;
  if (!existsSync(path.join(runs.runDir(id), "final_paper.pdf"))) throw new InputError("The paper is not finished yet.");
  return reviseStatus(id);
});

/** Revise in rounds until every target is met, progress stops, or the budget is spent. */
app.post<{ Params: { id: string }; Body: { rounds?: number } }>("/api/runs/:id/ready", { schema: schemas.ready }, async (request, reply) => {
  const id = await existingRun(request, reply);
  if (!id) return reply;
  if (!existsSync(path.join(runs.runDir(id), "final_paper.pdf"))) throw new InputError("The paper is not finished yet.");
  if (lab.busyOn(id)) throw new InputError("This paper is being measured or revised. Try again when it finishes.");
  if (editing.has(id)) throw new InputError("A figure change or restore is being applied to this paper. Try again in a moment.");
  const rounds = Math.round(Number(request.body?.rounds ?? 3));
  if (!(rounds >= 1 && rounds <= 5)) throw new InputError("Choose between 1 and 5 rounds.");
  lab.startReady(id, runs.runDir(id), rounds);
  accounts.audit(request.user, "paper revised", `${id} until ready, ${rounds} rounds at most`);
  return reply.code(202).send({ id });
});

app.post<{ Params: { id: string }; Body: { rounds?: number } }>("/api/runs/:id/revise", { schema: schemas.startRevise }, async (request, reply) => {
  const id = await existingRun(request, reply);
  if (!id) return reply;
  if (!existsSync(path.join(runs.runDir(id), "final_paper.pdf"))) throw new InputError("The paper is not finished yet.");
  if (lab.busyOn(id)) throw new InputError("This paper is being measured or revised. Try again when it finishes.");
  if (editing.has(id)) throw new InputError("A figure change or restore is being applied to this paper. Try again in a moment.");
  const rounds = Math.round(Number(request.body?.rounds ?? 3));
  if (!(rounds >= 1 && rounds <= 6)) throw new InputError("Choose between 1 and 6 rounds.");
  lab.startRevise(id, runs.runDir(id), rounds);
  accounts.audit(request.user, "paper revised", `${id} ${rounds} rounds`);
  return reply.code(202).send({ id });
});

app.post<{ Params: { id: string; n: string } }>("/api/runs/:id/versions/:n/restore", { schema: schemas.restore }, async (request, reply) => {
  const id = await existingRun(request, reply);
  if (!id) return reply;
  if (!/^\d{1,4}$/.test(request.params.n)) throw new InputError("There is no such version.");
  if (lab.busyOn(id)) throw new InputError("This paper is being measured or revised. Restore it when that finishes.");
  if (editing.has(id)) throw new InputError("A figure change is being applied. Try again in a moment.");
  editing.add(id);
  try {
    await runPython(["-m", "prove.revise", runs.runDir(id), "restore", request.params.n], 120_000)
      .catch((e: Error) => { throw new InputError(e.message); });
  } finally {
    editing.delete(id);
  }
  accounts.audit(request.user, "version restored", `${id} version ${request.params.n}`);
  return { ok: true };
});

registerEditor(app, { existingRun, editing, publish }); // the LaTeX editor and review mode (server/editor.ts)

/** The validation ledger: every check that ran on each version of the paper (prove/ledger.py writes it, append-only). */
app.get<{ Params: { id: string } }>("/api/runs/:id/ledger", { schema: schemas.ledger }, async (request, reply) => {
  const id = await existingRun(request, reply);
  if (!id) return reply;
  const ledger = await readLedger(runs.runDir(id));
  const { version } = await lab.state(id, runs.runDir(id));
  return { id, version, current: ledger.latest[version] ?? {}, ...ledger };
});

/** Erase a paper (GDPR): its folder with every file and the ledger, its owner record and saved state. The audit log keeps
 * only that it was deleted, by whom and when. */
app.delete<{ Params: { id: string } }>("/api/runs/:id", { schema: schemas.remove }, async (request, reply) => {
  const id = await existingRun(request, reply);
  if (!id) return reply;
  const { status } = await runs.summary(id, new Set(await queuedIds()));
  if (status === "queued" || status === "running" || status === "paused")
    return reply.code(409).send({ message: "This paper is still being written. Cancel it first, then delete it." });
  if (lab.busyOn(id) || editing.has(id) || reading.has(id))
    return reply.code(409).send({ message: "This paper is being measured, revised, moved or changed. Delete it when that finishes." });
  await rm(runs.runDir(id), { recursive: true, force: true });
  accounts.forgetPaper(id);
  saved.forgetPaper(id);
  await redis.del(RUNS_CACHE).catch(() => undefined);
  accounts.audit(request.user, "paper deleted", id);
  return { ok: true, id };
});

/** Change your password (accounts on). Every session of the account ends; this browser gets a new one. */
app.post<{ Body: { current?: string; password?: string } }>("/api/auth/password", { schema: schemas.password }, async (request, reply) => {
  if (!accounts.AUTH) return reply.code(404).send({ message: "Sign-in is turned off on this server." });
  if (!request.user) return reply.code(401).send({ message: "Sign in to continue." });
  throttle(request.ip);
  try {
    accounts.changePassword(request.user, String(request.body?.current ?? ""), String(request.body?.password ?? ""));
  } catch (error) {
    if (error instanceof accounts.AccountError) throw new InputError(error.message);
    throw error;
  }
  const { token, maxAge } = accounts.startSession(request.user);
  return reply.header("set-cookie", accounts.sessionCookie(token, maxAge, secure(request))).send({ ok: true });
});

/** For uptime checks and load balancers: open; 503 when Redis does not answer. `worker` says whether a worker's heartbeat
 * is fresh (papers wait in the queue without one). */
app.get("/api/health", { schema: schemas.health }, async (_request, reply) => {
  const up = await redis.ping().then(() => true, () => false);
  const worker = up && (await workerOnline().catch(() => false));
  return reply.code(up ? 200 : 503).send({ ok: up && worker, redis: up, worker });
});

/** Prometheus metrics: for administrators, or a scraper sending Authorization: Bearer <PROVE_METRICS_TOKEN>. */
const METRICS_TOKEN = process.env.PROVE_METRICS_TOKEN ?? "";
function scraper(header: string | undefined): boolean {
  const given = Buffer.from(/^Bearer (.+)$/.exec(header ?? "")?.[1] ?? "");
  const expected = Buffer.from(METRICS_TOKEN);
  return METRICS_TOKEN.length >= 16 && given.length === expected.length && timingSafeEqual(given, expected);
}
app.get("/api/metrics", { schema: schemas.metrics }, async (request, reply) => {
  if (!request.user?.admin && !scraper(request.headers.authorization))
    return reply.code(request.user ? 403 : 401).send({ message: "Only an administrator can see the metrics." });
  const up = await redis.ping().then(() => true, () => false);
  const queueCounts = up ? await queue.getJobCounts("waiting", "active", "delayed", "prioritized", "failed").catch(() => ({})) : {};
  const { users, sessions } = accounts.counts();
  const body = metrics.render({
    redis: up, workerOnline: up && (await workerOnline().catch(() => false)), queue: queueCounts as Record<string, number>,
    lab: lab.load(), papers: (await runs.listIds()).length, accounts: { users, sessions }, uptimeSeconds: process.uptime(),
  });
  return reply.type("text/plain; version=0.0.4; charset=utf-8").header("Cache-Control", "no-store").send(body);
});

/** The latest audit entries, for administrators. */
app.get<{ Querystring: { limit?: string } }>("/api/audit", { schema: schemas.audit }, async (request, reply) => {
  if (!request.user?.admin) return reply.code(403).send({ message: "Only an administrator can see the audit log." });
  const limit = Math.min(Math.max(Math.round(Number(request.query.limit ?? 100)) || 100, 1), 500);
  return { entries: accounts.auditLog(limit) };
});

// --- connecting a subscription (Claude Code, Codex): one person on their own machine only -----------------------------
const isProvider = (p: string): p is connect.Provider => (connect.PROVIDERS as string[]).includes(p);
function localOnly() {
  if (accounts.AUTH) throw new InputError("Subscriptions can be connected only when Prove runs for one person (accounts off). Use API keys.");
}
app.get("/api/connect", async () => ({ local: !accounts.AUTH, providers: await Promise.all(connect.PROVIDERS.map(connect.status)) }));
app.post<{ Params: { provider: string } }>("/api/connect/:provider", async (request, reply) => {
  localOnly();
  if (!isProvider(request.params.provider)) return reply.code(404).send({ message: "Unknown service." });
  return await connect.start(request.params.provider).catch((e: Error) => { throw new InputError(e.message); });
});
app.post<{ Params: { provider: string }; Body: { code?: string } }>("/api/connect/:provider/code", async (request, reply) => {
  localOnly();
  if (!isProvider(request.params.provider)) return reply.code(404).send({ message: "Unknown service." });
  try {
    connect.submitCode(request.params.provider, String(request.body?.code ?? ""));
  } catch (e) {
    throw new InputError((e as Error).message);
  }
  return { status: "submitted" };
});
app.delete<{ Params: { provider: string } }>("/api/connect/:provider", async (request, reply) => {
  localOnly();
  if (!isProvider(request.params.provider)) return reply.code(404).send({ message: "Unknown service." });
  await connect.disconnect(request.params.provider);
  return { status: "disconnected" };
});
const subscribed = () => !accounts.AUTH && connect.PROVIDERS.some(connect.connected);

app.get("/api/system", { schema: schemas.system }, async (request): Promise<SystemStatus> => {
  const up = await redis.ping().then(() => true, () => false);
  const counts = up ? await queue.getJobCounts("waiting", "active") : { waiting: 0, active: 0 };
  return {
    redis: up,
    workerOnline: up && (await workerOnline()),
    latex: existsSync(path.join(ROOT, "tools", "tectonic", "tectonic.exe")) || existsSync(path.join(ROOT, "tools", "tectonic", "tectonic")),
    keys: {
      gemini: Boolean(request.keys.GEMINI_API_KEY), // the asker's own keys, from their browser
      groq: Boolean(request.keys.GROQ_API_KEY),
      semanticScholar: Boolean(request.keys.SEMANTIC_SCHOLAR_API_KEY),
      email: Boolean(process.env.SMTP_EMAIL && process.env.SMTP_PASSWORD),
    },
    waiting: counts.waiting ?? 0,
    active: counts.active ?? 0,
    jobs: lab.load(),
  };
});

const dist = path.join(ROOT, "web", "dist");
if (existsSync(dist)) {
  await app.register(serveStatic, { root: dist });
  app.setNotFoundHandler((request, reply) =>
    request.url.startsWith("/api/") || request.method !== "GET"
      ? reply.code(404).send({ message: "Not found." })
      : reply.sendFile("index.html"));
}

await mkdir(OUTPUTS, { recursive: true });
try {
  accounts.open(); // applies pending migrations once; refuses a database newer than this code
} catch (error) {
  console.error(`Cannot start: ${(error as Error).message}`);
  process.exit(1);
}
saved.clearStale();
const purge = () => {
  try {
    const gone = accounts.purgeSessions();
    if (gone) app.log.info({ sessions: gone }, "expired sessions purged");
  } catch (error) {
    app.log.warn(`session purge: ${(error as Error).message}`);
  }
};
purge();
setInterval(purge, 3_600_000).unref();
lab.recover();
const resumed = lab.resumeWaiting();
if (resumed) app.log.info({ jobs: resumed }, "lab jobs waiting before the restart are back in line");
await app.listen({ host: HOST, port: PORT });
setInterval(() => void sweepPolish().catch((error: Error) => app.log.warn(`polish sweep: ${error.message}`)), 30_000).unref();
console.log(`Prove is at http://${HOST}:${PORT}`);
