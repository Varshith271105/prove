/**
 * Runs the measurement lab, the reviser and venue moves on finished papers: one job per paper at a time, several papers
 * at once (PROVE_JOBS, default 2: each job loads detector models of a few GB). Jobs beyond that wait in line, first come
 * first served, and say their place. Each running job has a lock file, so a restarted server keeps track of it; the
 * waiting line, the papers venue moves produced and the reasons jobs failed are kept in the database (server/state.ts),
 * so a restart loses none of them: waiting jobs start again in their order.
 */
import * as userkeys from "./userkeys.ts";
import { spawn } from "node:child_process";
import { createHash } from "node:crypto";
import { existsSync, mkdirSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { readFile } from "node:fs/promises";
import path from "node:path";
import type { LabState } from "../shared/types.ts";
import { OUTPUTS, PYTHON, ROOT } from "./config.ts";
import * as saved from "./state.ts";

const LOCKS = path.join(OUTPUTS, "_busy");
export const LIMIT = Math.max(1, Number(process.env.PROVE_JOBS ?? 2) || 2);

export const INSTRUMENTS = ["ai_signal", "overlap", "novelty", "review", "template", "language"];
type Kind = "lab" | "revise" | "move";
interface Job { id: string; kind: Kind; args: string[]; log: string[]; pid?: number }

const running = new Map<string, Job>(); // paper id -> its running job
const waiting: Job[] = []; // mirrored in the database, in order
/** Listeners told of each job's progress (a log line) and its end, for live updates (server/editor.ts). */
type JobListener = (id: string, kind: Kind, step: string | null, done: boolean) => void;
const jobListeners = new Set<JobListener>();
export function onJob(listener: JobListener): () => void {
  jobListeners.add(listener);
  return () => jobListeners.delete(listener);
}
const tell = (job: Job, step: string | null, done: boolean) => {
  for (const listener of jobListeners) try { listener(job.id, job.kind, step, done); } catch { /* a listener must not stop a job */ }
};

/** The kind of job this paper has running or waiting, or null. */
export function busyOn(id: string): Kind | null {
  return running.get(id)?.kind ?? waiting.find((j) => j.id === id)?.kind ?? null;
}

export const load = () => ({ running: running.size, waiting: waiting.length, limit: LIMIT });

export function start(id: string, dir: string, only: string[], venue: string | null): void {
  launch(id, "lab", ["-u", "-m", "prove.lab", dir, "--only", only.join(","), ...(venue ? ["--venue", venue] : [])]);
}

export function startRevise(id: string, dir: string, rounds: number): void {
  launch(id, "revise", ["-u", "-m", "prove.revise", dir, "run", "--rounds", String(rounds)]);
}

/** Revise in rounds until the paper meets the submission targets (prove/revise/ready.py). Shown as a revise. */
export function startReady(id: string, dir: string, rounds: number): void {
  launch(id, "revise", ["-u", "-m", "prove.revise", dir, "ready", "--rounds", String(rounds)]);
}

/** Lay the paper out for another venue, as a new paper. The original is not changed. */
export function startMove(id: string, dir: string, venue: string): void {
  saved.clearMoved(id);
  launch(id, "move", ["-u", "-m", "prove.formatting", dir, "move", venue]);
}

export const movedTo = (id: string) => saved.movedOf(id);

export function progress(id: string, kind: Kind) {
  const job = running.get(id);
  const place = waiting.findIndex((j) => j.id === id && j.kind === kind);
  const mine = job?.kind === kind;
  return {
    running: mine || place >= 0,
    busy: Boolean((job && !mine) || waiting.some((j) => j.id === id && j.kind !== kind)), // another job on this paper
    step: mine ? job!.log.at(-1) ?? "Starting"
      : place >= 0 ? `Waiting for a free slot: ${place === 0 ? "next" : `${place + 1} in line`} (${running.size} of ${LIMIT} running)` : null,
    waiting: place >= 0 ? place + 1 : 0,
    failure: saved.failureOf(`${kind}:${id}`),
  };
}

function alive(pid: number): boolean {
  try {
    process.kill(pid, 0);
    return true;
  } catch (error) {
    return (error as NodeJS.ErrnoException).code === "EPERM";
  }
}

const lockOf = (id: string) => path.join(LOCKS, `${id}.json`);

/** On start: jobs from before a restart that are still running are waited for, not started a second time. */
export function recover(): void {
  if (!existsSync(LOCKS)) return;
  for (const file of readdirSync(LOCKS).filter((f) => f.endsWith(".json"))) {
    let held: { id: string; kind: Kind; pid: number } | null = null;
    try {
      held = JSON.parse(readFileSync(path.join(LOCKS, file), "utf8"));
    } catch {
      held = null;
    }
    if (!held || !alive(held.pid)) {
      rmSync(path.join(LOCKS, file), { force: true });
      continue;
    }
    const job: Job = { id: held.id, kind: held.kind, args: [], pid: held.pid,
      log: ["Still running from before the server restarted; its progress shows here when it finishes."] };
    running.set(held.id, job);
    const timer = setInterval(() => {
      if (alive(held!.pid)) return;
      clearInterval(timer);
      finish(job, null);
    }, 3_000);
  }
}

/** On start, after recover(): the jobs that were waiting in line before the restart, in their order. */
export function resumeWaiting(): number {
  let resumed = 0;
  for (const job of saved.waitingJobs()) {
    if (running.has(job.id) || waiting.some((j) => j.id === job.id)) {
      if (running.has(job.id)) saved.removeWaiting(job.id); // it is running after all
      continue;
    }
    waiting.push({ ...job, log: [] });
    resumed += 1;
  }
  startNext();
  return resumed;
}

function startNext() {
  while (running.size < LIMIT && waiting.length) { // the next in line takes the free slot
    const next = waiting.shift()!;
    saved.removeWaiting(next.id);
    run(next);
  }
}

function launch(id: string, kind: Kind, args: string[]): void {
  if (busyOn(id)) throw new Error("This paper already has a job running or waiting.");
  saved.clearFailure(`${kind}:${id}`);
  const job: Job = { id, kind, args, log: [] };
  if (running.size >= LIMIT) {
    waiting.push(job);
    saved.addWaiting({ id, kind, args });
    return;
  }
  run(job);
}

function finish(job: Job, problem: string | null) {
  if (running.get(job.id) === job) running.delete(job.id);
  rmSync(lockOf(job.id), { force: true });
  if (problem) saved.setFailure(`${job.kind}:${job.id}`, problem);
  tell(job, problem, true);
  startNext();
}

function run(job: Job): void {
  running.set(job.id, job);
  // the asker's own keys for this paper (server/userkeys.ts); the server's are never passed on
  const child = spawn(PYTHON, job.args, { cwd: ROOT, windowsHide: true, env: userkeys.env(userkeys.recall(job.id)) });
  if (child.pid) {
    job.pid = child.pid;
    mkdirSync(LOCKS, { recursive: true });
    writeFileSync(lockOf(job.id), JSON.stringify({ id: job.id, kind: job.kind, pid: child.pid, at: Date.now() }), "utf8");
  }
  // output arrives in chunks that can end mid-line: keep the unfinished part until its newline comes
  const take = (line: string) => {
    if (!line.trim()) return;
    const done = /^MOVED (\S+)$/.exec(line.trim());
    if (done) saved.setMoved(job.id, done[1]!);
    job.log.push(line);
    tell(job, line, false);
    job.log.splice(0, Math.max(job.log.length - 40, 0));
  };
  const reader = () => {
    let rest = "";
    return {
      data: (chunk: Buffer) => {
        const lines = (rest + chunk.toString("utf8")).split(/\r?\n/);
        rest = lines.pop() ?? "";
        lines.forEach(take);
      },
      flush: () => { take(rest); rest = ""; },
    };
  };
  const out = reader(), err = reader();
  child.stdout.on("data", out.data);
  child.stderr.on("data", err.data);
  child.on("error", (error) => finish(job, error.message));
  // exit code 1 means every instrument failed and said why in the report; anything else is a crash
  child.on("close", (code) => {
    out.flush();
    err.flush();
    finish(job, code === 0 || (code === 1 && job.log.at(-1)?.startsWith("Done")) ? null
      : (job.log.findLast((l) => l.startsWith("Could not move")) ?? job.log.at(-1) ?? `exit code ${code}`));
  });
}

export async function state(id: string, dir: string): Promise<LabState> {
  const report = await readFile(path.join(dir, "lab_report.json"), "utf8").then((t) => JSON.parse(t), () => ({}));
  const tex = await readFile(path.join(dir, "final_paper.tex"), "utf8").then((t) => t.replace(/\r\n/g, "\n"), () => "");
  return {
    ...progress(id, "lab"),
    version: createHash("sha256").update(tex, "utf8").digest("hex").slice(0, 16),
    report,
  };
}
