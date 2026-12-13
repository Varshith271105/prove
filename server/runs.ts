/** Reads and writes the run folders. job.json keeps the same shape the Python CLI uses. */
import { readFileSync } from "node:fs";
import { appendFile, readdir, readFile, rename, stat, writeFile } from "node:fs/promises";
import path from "node:path";
import type { Instruction, ReadinessItem, Reference, Report, Review, RunSummary, Section, Status } from "../shared/types.ts";
import { OUTPUTS, STALE_S, TEMPLATES } from "./config.ts";

export interface JobFile {
  status: Status;
  created: number;
  heartbeat: number;
  args: string[];
  email: string;
  started: number | null;
  finished: number | null;
  error: string | null;
  notice: string | null;
  pid: number | null;
  stageAt?: Record<string, number>; // when each stage first began
  attempts?: number;
  pauses?: number;
  resumeAt?: number | null;
  pauseReason?: string | null;
}

export const validId = (id: string) => /^[A-Za-z0-9][A-Za-z0-9_-]{0,80}$/.test(id);
export const runDir = (id: string) => path.join(OUTPUTS, id);
export const now = () => Date.now() / 1000;

async function text(file: string): Promise<string> {
  try {
    return await readFile(file, "utf8");
  } catch {
    return "";
  }
}

async function json<T>(file: string): Promise<T | null> {
  for (let attempt = 0; attempt < 3; attempt++) {
    const raw = await text(file);
    if (!raw) return null;
    try {
      return JSON.parse(raw) as T;
    } catch {
      await new Promise((r) => setTimeout(r, 40)); // caught mid-write
    }
  }
  return null;
}

export const readJob = (id: string) => json<JobFile>(path.join(runDir(id), "job.json"));

let writes: Promise<unknown> = Promise.resolve();

export function writeJob(id: string, changes: Partial<JobFile>): Promise<JobFile> {
  const next = writes.then(async () => {
    const file = path.join(runDir(id), "job.json");
    const job = { ...(await json<JobFile>(file)), ...changes } as JobFile;
    const temp = `${file}.${process.pid}.tmp`;
    await writeFile(temp, JSON.stringify(job, null, 2), "utf8");
    for (let attempt = 0; ; attempt++) {
      try {
        await rename(temp, file);
        return job;
      } catch (error) {
        if (attempt > 20) throw error; // Windows refuses while a reader has the file open
        await new Promise((r) => setTimeout(r, 50));
      }
    }
  });
  writes = next.catch(() => {});
  return next;
}

/** The queue is the truth for waiting jobs, the heartbeat for running ones. */
export function statusOf(job: JobFile | null, hasPdf: boolean, queued: Set<string>, id: string, at = now()): Status {
  if (!job) return hasPdf ? "done" : "interrupted";
  if (job.status !== "queued" && job.status !== "running") return job.status;
  if (at - job.heartbeat <= STALE_S) return job.status;
  return queued.has(id) ? "queued" : "interrupted";
}

export function stepOf(log: string): number {
  const found = [...log.matchAll(/^\[(\d)\/5\] /gm)];
  return found.length ? Number(found[found.length - 1]![1]) : 0;
}

/** Contents of the first \title{...}, braces balanced, commands removed. */
export function texTitle(tex: string): string {
  const start = tex.indexOf("\\title{");
  if (start < 0) return "";
  let depth = 1;
  let i = start + 7;
  for (; i < tex.length && depth; i++) depth += tex[i] === "{" ? 1 : tex[i] === "}" ? -1 : 0;
  return tex
    .slice(start + 7, i - 1)
    .replace(/\\\\/g, " ")
    .replace(/\\[A-Za-z]+\*?/g, "")
    .replace(/[{}$~]/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}

function notesTitle(notes: string): string {
  const line = notes.split("\n").map((l) => l.replace(/^#+\s*|\*\*/g, "").trim())
    .find((l) => l && !/^(idea|sparse idea|abstract|overview|method(ology)?|problem statement)\b:?$/i.test(l));
  return line ? (line.length > 70 ? `${line.slice(0, 67).replace(/\s+\S*$/, "")}...` : line) : "";
}

const venueNames = new Map<string, string>();

export function venueName(folder: string): string {
  if (!venueNames.has(folder)) {
    let name = "";
    try { // the venue's rules name it; a custom template has none
      if (/^[\w-]+$/.test(folder)) name = String(JSON.parse(readFileSync(path.join(TEMPLATES, folder, "rules.json"), "utf8")).venue ?? "");
    } catch { name = ""; }
    venueNames.set(folder, name);
  }
  if (venueNames.get(folder)) return venueNames.get(folder)!;
  const match = /^([a-z]+)[_-]?(\d{4})$/i.exec(folder);
  if (match) return `${match[1]!.toUpperCase()} ${match[2]}`;
  return folder === "template" ? "Your template" : folder;
}

const argument = (job: JobFile | null, flag: string) => {
  const at = job?.args.indexOf(flag) ?? -1;
  return at >= 0 ? job!.args[at + 1] ?? "" : "";
};

const exists = (file: string) => stat(file).then(() => true, () => false);

/** The built-in template this run used, or null for an uploaded one. */
export async function venueFolder(id: string): Promise<string | null> {
  const template = argument(await readJob(id), "--latex_template_dir");
  return template && path.resolve(path.dirname(template)) === TEMPLATES ? path.basename(template) : null;
}

export async function summary(id: string, queued: Set<string>): Promise<RunSummary> {
  const dir = runDir(id);
  const job = await readJob(id);
  const hasPdf = await exists(path.join(dir, "final_paper.pdf"));
  const status = statusOf(job, hasPdf, queued, id);
  const log = await text(path.join(dir, "run.log"));
  const title =
    texTitle(await text(path.join(dir, "final_paper.tex"))) ||
    notesTitle(await text(path.join(dir, "raw_materials", "idea_sparse.md"))) ||
    id;
  const created = job?.created ?? (await stat(dir)).birthtimeMs / 1000;
  const template = argument(job, "--latex_template_dir");
  return {
    id,
    title,
    venue: template ? venueName(path.basename(template)) : "",
    status,
    step: status === "done" ? 5 : stepOf(log),
    created,
    started: job?.started ?? null,
    finished: job?.finished ?? null,
    error: job?.error ?? null,
    hasPdf: hasPdf && status === "done",
    pause: status === "paused" ? { reason: job?.pauseReason ?? "", resumeAt: job?.resumeAt ?? 0 } : null,
  };
}

export async function listIds(): Promise<string[]> {
  const entries = await readdir(OUTPUTS, { withFileTypes: true }).catch(() => []);
  const ids: string[] = [];
  for (const entry of entries) {
    if (!entry.isDirectory() || !validId(entry.name)) continue;
    const dir = runDir(entry.name);
    if ((await exists(path.join(dir, "job.json"))) || (await exists(path.join(dir, "outline.json")))) ids.push(entry.name);
  }
  return ids;
}

export async function logLines(id: string, keep = 200): Promise<{ log: string[]; logStart: number }> {
  const all = (await text(path.join(runDir(id), "run.log"))).split(/\r?\n/).filter((l) => l.trim());
  const logStart = Math.max(all.length - keep, 0);
  return { log: all.slice(logStart), logStart };
}

export const report = (id: string) => json<Report>(path.join(runDir(id), "run_report.json"));

const WORDS: Record<string, number> = {
  "very high": 4, excellent: 4, high: 3, good: 3, medium: 2, fair: 2, low: 1, poor: 1,
};
const AXES: [string, number][] = [
  ["Originality", 4], ["Quality", 4], ["Clarity", 4], ["Significance", 4],
  ["Soundness", 4], ["Presentation", 4], ["Contribution", 4], ["Overall", 10],
];

export function rating(value: unknown): number {
  if (typeof value === "number") return value;
  const word = String(value ?? "").trim().toLowerCase();
  return parseFloat(word) || WORDS[word] || 0;
}

const list = (value: unknown): string[] =>
  Array.isArray(value) ? value.map(String) : value ? [String(value)] : [];

export async function reviews(id: string): Promise<Review[]> {
  const dir = path.join(runDir(id), "latex_writeup", "peer_reviews");
  const files = (await readdir(dir).catch(() => [] as string[])).filter((f) => f.endsWith(".json")).sort();
  const out: Review[] = [];
  for (const file of files) {
    const data = await json<Record<string, unknown>>(path.join(dir, file));
    if (!data) continue;
    const scores = AXES.map(([name, max]) => ({ name, max, value: rating(data[name]) })).filter((s) => s.value > 0);
    out.push({
      version: file.replace(/^review_|\.json$/g, ""),
      overall: rating(data.Overall) || null,
      scores: scores.filter((s) => s.name !== "Overall"),
      summary: String(data.Summary ?? ""),
      strengths: list(data.Strengths),
      weaknesses: list(data.Weaknesses),
      questions: list(data.Questions),
      evidenceGaps: list(data["Evidence gaps"]),
    });
  }
  return out;
}

export async function references(id: string): Promise<Reference[]> {
  const papers = await json<Record<string, unknown>[]>(path.join(runDir(id), "literature_agent_output", "papers.json"));
  const found = (papers ?? []).map((p) => ({
    title: String(p.title ?? ""),
    year: typeof p.year === "number" ? p.year : null,
    venue: String(p.venue ?? ""),
    citations: typeof p.citation_count === "number" ? p.citation_count : null,
  }));
  const plain = (title: string) => title.toLowerCase().replace(/[^a-z0-9]/g, "");
  const known = new Set(found.map((r) => plain(r.title)));
  const added = bibEntries(await text(path.join(runDir(id), "latex_writeup", "references.bib")));
  return [...found, ...added.filter((r) => !known.has(plain(r.title)))];
}

/** References in a .bib file, for the ones added while revising. */
export function bibEntries(bib: string): Reference[] {
  return bib.split(/\n\s*(?=@)/).flatMap((entry) => {
    const field = (name: string) =>
      new RegExp(`(?<!\\w)${name}\\s*=\\s*[{"](.+?)[}"]\\s*,?\\s*(?:\\n|$)`, "is").exec(entry)?.[1]?.replace(/[{}\\]/g, "").replace(/\s+/g, " ").trim();
    const title = field("title");
    return title ? [{ title, year: Number(field("year")) || null, venue: field("journal") ?? field("booktitle") ?? "", citations: null }] : [];
  });
}

export async function outline(id: string): Promise<Section[]> {
  const data = await json<{ section_plan?: Record<string, unknown>[] }>(path.join(runDir(id), "outline.json"));
  return (data?.section_plan ?? []).map((section) => {
    const subsections = Array.isArray(section.subsections) ? (section.subsections as Record<string, unknown>[]) : [];
    return {
      title: String(section.section_title ?? ""),
      points: subsections.map((s) => String(s.subsection_title ?? "")).filter(Boolean),
    };
  });
}

export const isQuick = (job: JobFile | null) => Boolean(job?.args.includes("--quick"));
export const isFast = (job: JobFile | null) => Boolean(job?.args.includes("--fast"));
export const kindOf = (job: JobFile | null): "fast" | "quick" | "full" => (isFast(job) ? "fast" : isQuick(job) ? "quick" : "full");

interface Entry {
  id: string;
  kind: "note" | "answer";
  at: number;
  text: string | null;
  itemId?: string;
  question?: string;
}

async function entries(id: string): Promise<Entry[]> {
  const raw = await text(path.join(runDir(id), "instructions.jsonl"));
  const found: Entry[] = [];
  for (const line of raw.split("\n")) {
    try {
      const entry = JSON.parse(line) as Entry;
      if (entry && typeof entry.id === "string") found.push(entry);
    } catch {
      // a half-written line is read next time
    }
  }
  return found;
}

export async function addEntry(id: string, entry: Omit<Entry, "id" | "at">): Promise<string> {
  const full = { id: `i${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`, at: now(), ...entry };
  await appendFile(path.join(runDir(id), "instructions.jsonl"), `${JSON.stringify(full)}\n`, "utf8");
  return full.id;
}

export async function readiness(id: string): Promise<ReadinessItem[]> {
  const data = await json<{ items?: Omit<ReadinessItem, "state" | "answer" | "applied">[] }>(path.join(runDir(id), "readiness.json"));
  const state = await json<{ applied?: Record<string, string> }>(path.join(runDir(id), "steering_state.json"));
  const answers = new Map((await entries(id)).filter((e) => e.kind === "answer").map((e) => [e.itemId, e]));
  return (data?.items ?? []).map((item) => {
    const answer = answers.get(item.id);
    return {
      ...item,
      state: !answer ? "open" : answer.text ? "answered" : "skipped",
      answer: answer?.text ?? null,
      applied: answer ? state?.applied?.[answer.id] ?? null : null,
    };
  });
}

export async function instructions(id: string): Promise<Instruction[]> {
  const state = await json<{ applied?: Record<string, string> }>(path.join(runDir(id), "steering_state.json"));
  return (await entries(id))
    .filter((e) => e.kind === "note" && e.text)
    .map((e) => ({ id: e.id, text: e.text!, at: e.at, applied: state?.applied?.[e.id] ?? null }));
}

export async function usage(id: string): Promise<Report["usage"] | null> {
  return json<NonNullable<Report["usage"]>>(path.join(runDir(id), "usage.json"));
}

/** What an imported paper came from and what could not be carried across exactly. */
export async function imported(id: string): Promise<{ from: string; kind: string; notes: string[] } | null> {
  const raw = await text(path.join(runDir(id), "imported.json"));
  if (!raw) return null;
  try {
    const data = JSON.parse(raw) as { from?: string; kind?: string; notes?: string[] };
    return { from: data.from ?? "", kind: data.kind ?? "", notes: data.notes ?? [] };
  } catch {
    return null;
  }
}

export async function figures(id: string): Promise<string[]> {
  const files = await readdir(path.join(runDir(id), "latex_writeup", "figures")).catch(() => [] as string[]);
  return files.filter((f) => /\.(png|jpe?g)$/i.test(f)).sort();
}
