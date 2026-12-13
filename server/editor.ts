/**
 * The in-browser LaTeX editor and review mode, as routes on the main app (registered from api.ts):
 *
 *   GET  /api/runs/:id/editor                 the paper's own text files (.tex .bib .sty .cls in its LaTeX folder)
 *   GET  /api/runs/:id/editor/file?path=      one file's text (a saved draft if there is one)
 *   POST /api/runs/:id/editor/save            { path, content }: save a draft; the paper does not change
 *   POST /api/runs/:id/editor/discard         { path? }: drop one draft, or all
 *   POST /api/runs/:id/editor/compile         compile with the drafts in the sandbox; success makes a new version
 *   GET  /api/runs/:id/review                 proposals waiting for the author, the decision record, the mode
 *   PUT  /api/runs/:id/review/mode            { mode: "autopilot" | "review" }
 *   POST /api/runs/:id/review/decide          { decisions: { editId: "approve" | "reject" } }
 *   POST /api/runs/:id/review/signoff         { note? }: the author's final approval of the current version
 *
 * Every route checks the paper belongs to the person asking. The engine (prove/revise/editor.py, review.py) checks
 * everything again; the checks here refuse bad input before a Python process is started. Job progress of the lab,
 * the reviser and these routes goes out on the paper's event stream as { type: "job" } events.
 */
import { existsSync } from "node:fs";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import type { FastifyInstance, FastifyReply, FastifyRequest } from "fastify";
import type { JobEvent } from "../shared/editor.ts";
import type { RunEvent } from "../shared/types.ts";
import { runPython } from "./engine.ts";
import { InputError } from "./inputs.ts";
import * as lab from "./lab.ts";
import { runDir as defaultRunDir } from "./runs.ts";

export const MAX_FILE = 1_000_000; // bytes, as the engine's limit
export const MAX_PATH = 200;
const EDITABLE = /\.(tex|bib|sty|cls)$/i;
const SKIP = new Set(["versions", "pages", "editor_drafts", "raw_materials", "figures", "__pycache__", "node_modules", "_busy"]);
const EDIT_ID = /^[0-9a-f]{10}-\d{1,4}$/;

/** A relative path inside the paper's LaTeX folder, or InputError. Mirrors prove/revise/editor.py check_path. */
export function checkPath(raw: unknown): string {
  if (typeof raw !== "string" || !raw || raw.length > MAX_PATH) throw new InputError("Give the file's path inside the paper's LaTeX folder.");
  if (/[\0\\:]/.test(raw) || raw.startsWith("/")) throw new InputError("Only paths inside the paper's LaTeX folder can be opened.");
  const parts = raw.split("/");
  if (parts.length > 4 || parts.some((p) => !p || p === "." || p === ".." || p.startsWith(".")))
    throw new InputError("Only paths inside the paper's LaTeX folder can be opened.");
  if (parts.slice(0, -1).some((p) => SKIP.has(p))) throw new InputError("That folder is not part of the LaTeX project.");
  if (!EDITABLE.test(parts.at(-1)!)) throw new InputError("Only .tex, .bib, .sty and .cls files can be edited.");
  if (parts.at(-1)!.startsWith("revise_candidate.")) throw new InputError("That file is made by the compiler.");
  return parts.join("/");
}

export function checkContent(raw: unknown): string {
  if (typeof raw !== "string") throw new InputError("The file's text is missing.");
  if (Buffer.byteLength(raw, "utf8") > MAX_FILE) throw new InputError(`Keep each file under ${MAX_FILE / 1000} kB.`);
  if (raw.includes("\0")) throw new InputError("The text contains a null character.");
  return raw;
}

export function checkDecisions(raw: unknown): Record<string, "approve" | "reject"> {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) throw new InputError("Say which edits to approve or reject.");
  const entries = Object.entries(raw as Record<string, unknown>);
  if (!entries.length) throw new InputError("Say which edits to approve or reject.");
  if (entries.length > 500) throw new InputError("Decide at most 500 edits at once.");
  for (const [key, value] of entries) {
    if (!EDIT_ID.test(key)) throw new InputError("Unknown edit.");
    if (value !== "approve" && value !== "reject") throw new InputError('Each edit is "approve" or "reject".');
  }
  return Object.fromEntries(entries) as Record<string, "approve" | "reject">;
}

export function checkMode(raw: unknown): "autopilot" | "review" {
  if (raw !== "autopilot" && raw !== "review") throw new InputError('Choose "autopilot" or "review".');
  return raw;
}

export function checkNote(raw: unknown): string {
  if (raw === undefined || raw === null) return "";
  if (typeof raw !== "string" || raw.length > 600) throw new InputError("Keep the note under 600 characters.");
  return raw.replace(/[\0-\x08\x0b-\x1f]/g, " ").trim();
}

type Params = { Params: { id: string } };
export interface EditorDeps {
  /** The ownership check from api.ts: the paper id, or undefined once it has replied 404. */
  existingRun: (request: FastifyRequest<Params>, reply: FastifyReply) => Promise<string | undefined>;
  /** Papers with a change being applied (figure edits, restores, and these routes): one at a time. */
  editing: Set<string>;
  publish?: (id: string, event: RunEvent) => Promise<unknown>;
  engine?: (args: string[], timeout: number) => Promise<{ stdout: string }>;
  runDir?: (id: string) => string;
  busyOn?: (id: string) => string | null;
}

export function registerEditor(app: FastifyInstance, deps: EditorDeps): void {
  const engine = deps.engine ?? runPython;
  const runDir = deps.runDir ?? defaultRunDir;
  const busyOn = deps.busyOn ?? lab.busyOn;
  const publish = (id: string, event: RunEvent) => (deps.publish ? deps.publish(id, event).catch(() => {}) : Promise.resolve());
  const tell = (id: string, kind: JobEvent["kind"], step: string | null, done: boolean) => publish(id, { type: "job", kind, step, done });

  // the lab, reviser and venue moves report each step live, so the tabs need not poll
  if (deps.publish) lab.onJob((id, kind, step, done) => {
    void tell(id, kind, step, done);
    if (done) void publish(id, { type: "state" });
  });

  const call = async (args: string[], timeout = 60_000) => {
    const { stdout } = await engine(args, timeout).catch((e: Error) => { throw new InputError(e.message); });
    return JSON.parse(stdout) as unknown;
  };
  const editorCall = (id: string, ...args: string[]) => call(["-m", "prove.revise.editor", runDir(id), ...args]);
  const reviseCall = (id: string, args: string[], timeout = 60_000) => call(["-m", "prove.revise", runDir(id), ...args], timeout);

  /** The paper must exist, be the asker's, and have a PDF (the editor works on finished papers). */
  const paper = async (request: FastifyRequest<Params>, reply: FastifyReply) => {
    const id = await deps.existingRun(request, reply);
    if (!id) return undefined;
    const dir = runDir(id);
    if (!existsSync(path.join(dir, "final_paper.pdf")) && !existsSync(path.join(dir, "main.pdf")))
      throw new InputError("The paper is not finished yet.");
    return id;
  };
  /** Work that changes the paper: refused while a job runs on it, and one change at a time. */
  const changing = async <T>(id: string, work: () => Promise<T>): Promise<T> => {
    if (busyOn(id)) throw new InputError("This paper is being measured or revised. Try again when that finishes.");
    if (deps.editing.has(id)) throw new InputError("Another change is being applied to this paper. Try again in a moment.");
    deps.editing.add(id);
    try {
      return await work();
    } finally {
      deps.editing.delete(id);
    }
  };
  /** Text that may be any size goes to the engine through a private temporary file, not the command line. */
  const viaFile = async <T>(text: string, work: (file: string) => Promise<T>): Promise<T> => {
    const folder = await mkdtemp(path.join(tmpdir(), "prove-editor-"));
    const file = path.join(folder, "input");
    try {
      await writeFile(file, text, { encoding: "utf8", mode: 0o600 });
      return await work(file);
    } finally {
      await rm(folder, { recursive: true, force: true });
    }
  };

  app.get<Params>("/api/runs/:id/editor", async (request, reply) => {
    const id = await paper(request, reply);
    return id ? editorCall(id, "files") : reply;
  });

  app.get<Params & { Querystring: { path?: string } }>("/api/runs/:id/editor/file", async (request, reply) => {
    const rel = checkPath(request.query.path);
    const id = await paper(request, reply);
    return id ? editorCall(id, "read", rel) : reply;
  });

  app.post<Params & { Body: { path?: unknown; content?: unknown } }>("/api/runs/:id/editor/save", { bodyLimit: 3 * MAX_FILE },
    async (request, reply) => {
      const rel = checkPath(request.body?.path);
      const content = checkContent(request.body?.content);
      const id = await paper(request, reply);
      if (!id) return reply;
      return viaFile(content, (file) => editorCall(id, "save", rel, "--from", file));
    });

  app.post<Params & { Body: { path?: unknown } }>("/api/runs/:id/editor/discard", async (request, reply) => {
    const rel = request.body?.path === undefined || request.body?.path === null ? null : checkPath(request.body.path);
    const id = await paper(request, reply);
    if (!id) return reply;
    return editorCall(id, "discard", ...(rel ? [rel] : []));
  });

  app.post<Params>("/api/runs/:id/editor/compile", async (request, reply) => {
    const id = await paper(request, reply);
    if (!id) return reply;
    return changing(id, async () => {
      await tell(id, "editor", "Compiling in the sandbox", false);
      try {
        const result = await call(["-m", "prove.revise.editor", runDir(id), "compile"], 11 * 60_000) as { ok: boolean };
        if (result.ok) {
          await rm(path.join(runDir(id), "pages"), { recursive: true, force: true, maxRetries: 3 }).catch(() => {}); // page images are drawn again
          await publish(id, { type: "state" });
        }
        await tell(id, "editor", result.ok ? "Compiled as a new version" : "The paper did not compile", true);
        return result;
      } catch (error) {
        await tell(id, "editor", (error as Error).message, true);
        throw error;
      }
    });
  });

  app.get<Params>("/api/runs/:id/review", async (request, reply) => {
    const id = await paper(request, reply);
    return id ? reviseCall(id, ["review"]) : reply;
  });

  app.put<Params & { Body: { mode?: unknown } }>("/api/runs/:id/review/mode", async (request, reply) => {
    const mode = checkMode(request.body?.mode);
    const id = await paper(request, reply);
    if (!id) return reply;
    return reviseCall(id, ["mode", mode]);
  });

  app.post<Params & { Body: { decisions?: unknown } }>("/api/runs/:id/review/decide", async (request, reply) => {
    const decisions = checkDecisions(request.body?.decisions);
    const id = await paper(request, reply);
    if (!id) return reply;
    return changing(id, async () => {
      await tell(id, "review", "Applying your decisions", false);
      try {
        const results = await viaFile(JSON.stringify(decisions), (file) => reviseCall(id, ["decide", "--from", file], 15 * 60_000));
        await rm(path.join(runDir(id), "pages"), { recursive: true, force: true, maxRetries: 3 }).catch(() => {});
        await publish(id, { type: "state" });
        return results;
      } finally {
        await tell(id, "review", null, true);
      }
    });
  });

  app.post<Params & { Body: { note?: unknown } }>("/api/runs/:id/review/signoff", async (request, reply) => {
    const note = checkNote(request.body?.note);
    const id = await paper(request, reply);
    if (!id) return reply;
    return changing(id, () => reviseCall(id, ["signoff", ...(note ? [`--note=${note}`] : [])]));
  });
}
