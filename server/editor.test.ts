import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { after, beforeEach, test } from "node:test";
import Fastify from "fastify";
import { checkContent, checkDecisions, checkMode, checkNote, checkPath, MAX_FILE, registerEditor } from "./editor.ts";

const root = mkdtempSync(path.join(tmpdir(), "prove-editor-"));
mkdirSync(path.join(root, "mine"));
writeFileSync(path.join(root, "mine", "main.pdf"), "%PDF");
mkdirSync(path.join(root, "draft")); // a paper without a PDF yet
after(() => rmSync(root, { recursive: true, force: true }));

let calls: { args: string[]; input?: string }[] = [];
let events: { id: string; event: unknown }[] = [];
let busy: string | null = null;
const editing = new Set<string>();
const app = Fastify();
registerEditor(app, {
  existingRun: async (request, reply) => {
    if (["mine", "draft"].includes(request.params.id)) return request.params.id;
    reply.code(404).send({ message: "No such paper." });
    return undefined;
  },
  editing,
  publish: async (id, event) => { events.push({ id, event }); },
  busyOn: () => busy,
  runDir: (id) => path.join(root, id),
  engine: async (args) => {
    const from = args.find((a, i) => args[i - 1] === "--from");
    calls.push({ args, input: from ? readFileSync(from, "utf8") : undefined });
    if (args.includes("compile")) return { stdout: JSON.stringify({ ok: true, version_n: 3, errors: [] }) };
    return { stdout: JSON.stringify({ ok: true }) };
  },
});
beforeEach(() => { calls = []; events = []; busy = null; editing.clear(); });

const json = (method: "GET" | "POST" | "PUT", url: string, payload?: object) => app.inject({ method, url, payload });

test("paths inside the LaTeX folder are allowed", () => {
  for (const ok of ["main.tex", "sections/intro.tex", "references.bib", "cvpr.sty", "IEEEtran.cls"]) assert.equal(checkPath(ok), ok);
});

test("paths outside the folder, hidden, of other kinds or made by the compiler are refused", () => {
  for (const bad of ["/etc/passwd", "C:/x.tex", "..\\main.tex", "../main.tex", "a/../../b.tex", "./main.tex", ".git/x.tex",
    "main.pdf", "figures/a.tex", "versions/0/paper.tex", "editor_drafts/main.tex", "revise_candidate.tex", "a/b/c/d/e.tex",
    "", "x".repeat(201) + ".tex", "a\0.tex", 42, null, undefined]) {
    assert.throws(() => checkPath(bad), { statusCode: 400 }, String(bad));
  }
});

test("file text must be a string, under the size limit, without null characters", () => {
  assert.equal(checkContent("\\section{A}"), "\\section{A}");
  assert.throws(() => checkContent("x".repeat(MAX_FILE + 1)), /under/);
  assert.throws(() => checkContent("é".repeat(MAX_FILE / 2 + 1)), /under/); // counted in bytes, not characters
  assert.throws(() => checkContent("a\0b"), /null/);
  assert.throws(() => checkContent(undefined), /missing/);
});

test("decisions name known-looking edits and say approve or reject", () => {
  assert.deepEqual(checkDecisions({ "0123456789-0": "approve", "abcdef0123-12": "reject" }), { "0123456789-0": "approve", "abcdef0123-12": "reject" });
  for (const bad of [null, [], {}, "x", { "../x": "approve" }, { "0123456789-0": "yes" }, { "0123456789-0": true }])
    assert.throws(() => checkDecisions(bad), { statusCode: 400 });
  const many = Object.fromEntries(Array.from({ length: 501 }, (_, i) => [`0123456789-${i}`, "reject"]));
  assert.throws(() => checkDecisions(many), /at most 500/);
});

test("the mode and the sign-off note are checked", () => {
  assert.equal(checkMode("review"), "review");
  assert.throws(() => checkMode("yolo"), { statusCode: 400 });
  assert.equal(checkNote(undefined), "");
  assert.equal(checkNote(" ok\u0007 "), "ok");
  assert.throws(() => checkNote("x".repeat(601)), /600/);
});

test("someone else's paper answers 404 and never reaches the engine", async () => {
  const response = await json("GET", "/api/runs/theirs/editor");
  assert.equal(response.statusCode, 404);
  assert.equal(calls.length, 0);
});

test("a bad path is refused before the engine is started", async () => {
  const response = await json("GET", `/api/runs/mine/editor/file?path=${encodeURIComponent("../../secret.tex")}`);
  assert.equal(response.statusCode, 400);
  assert.equal(calls.length, 0);
});

test("a paper without a PDF cannot be edited", async () => {
  const response = await json("GET", "/api/runs/draft/editor");
  assert.equal(response.statusCode, 400);
  assert.match(response.json().message, /not finished/);
});

test("saving hands the text to the engine through a file, not the command line", async () => {
  const response = await json("POST", "/api/runs/mine/editor/save", { path: "sections/intro.tex", content: "Hello \\cite{a}" });
  assert.equal(response.statusCode, 200);
  const [call] = calls;
  assert.deepEqual(call!.args.slice(0, 5), ["-m", "prove.revise.editor", path.join(root, "mine"), "save", "sections/intro.tex"]);
  assert.equal(call!.input, "Hello \\cite{a}");
  assert.ok(!call!.args.includes("Hello \\cite{a}"));
});

test("an oversized save is refused with a clear message", async () => {
  const response = await json("POST", "/api/runs/mine/editor/save", { path: "main.tex", content: "x".repeat(MAX_FILE + 10) });
  assert.equal(response.statusCode, 400);
  assert.equal(calls.length, 0);
});

test("compiling is refused while a job runs or another change is applied", async () => {
  busy = "revise";
  assert.equal((await json("POST", "/api/runs/mine/editor/compile")).statusCode, 400);
  busy = null;
  editing.add("mine");
  assert.equal((await json("POST", "/api/runs/mine/editor/compile")).statusCode, 400);
  assert.equal(calls.length, 0);
});

test("a compile reports its progress live and releases the paper", async () => {
  const response = await json("POST", "/api/runs/mine/editor/compile");
  assert.equal(response.statusCode, 200);
  assert.equal(response.json().version_n, 3);
  const kinds = events.map((e) => (e.event as { type: string; done?: boolean }));
  assert.deepEqual(kinds.map((k) => k.type), ["job", "state", "job"]);
  assert.equal(kinds.at(-1)!.done, true);
  assert.equal(editing.has("mine"), false);
});

test("decisions and the mode are validated before reaching the engine", async () => {
  assert.equal((await json("POST", "/api/runs/mine/review/decide", { decisions: { nope: "approve" } })).statusCode, 400);
  assert.equal((await json("PUT", "/api/runs/mine/review/mode", { mode: "always" })).statusCode, 400);
  assert.equal(calls.length, 0);
  assert.equal((await json("POST", "/api/runs/mine/review/decide", { decisions: { "0123456789-0": "approve" } })).statusCode, 200);
  assert.deepEqual(JSON.parse(calls[0]!.input!), { "0123456789-0": "approve" });
  assert.equal(calls[0]!.args[3], "decide");
});

test("a sign-off note goes to the engine as one argument", async () => {
  await json("POST", "/api/runs/mine/review/signoff", { note: "-rf ready" });
  assert.deepEqual(calls[0]!.args.slice(3), ["signoff", "--note=-rf ready"]);
});
