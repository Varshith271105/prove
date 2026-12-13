/**
 * Server state that must outlive a restart, kept in the SQLite database (tables from migration 3 in accounts.ts):
 *
 * - the lab's waiting line (jobs queued behind the PROVE_JOBS limit), started again in order after a restart;
 * - which paper a venue move produced, so the new paper is still found and owned after a restart;
 * - why a lab, revise or move job failed, so the author still sees the reason;
 * - busy markers (a figure edit, a restore, rules being read): leases with an owner and an expiry, shared by every server
 *   process on the database. A marker whose owner process has gone (it crashed or restarted) is cleared at start, because
 *   the work it guarded stopped with it; one past its expiry is ignored, so a marker can never block a paper for good.
 */
import { hostname } from "node:os";
import { open } from "./accounts.ts";

export interface WaitingJob { id: string; kind: "lab" | "revise" | "move"; args: string[] }

const now = () => Math.floor(Date.now() / 1000);
export const OWNER = `${hostname()}:${process.pid}`;

// --- the lab's waiting line -------------------------------------------------------------------------------------
export function addWaiting(job: WaitingJob) {
  open().prepare("INSERT OR REPLACE INTO lab_waiting (id, kind, args, queued) VALUES (?, ?, ?, ?)")
    .run(job.id, job.kind, JSON.stringify(job.args), now());
}

export function removeWaiting(id: string) {
  open().prepare("DELETE FROM lab_waiting WHERE id = ?").run(id);
}

/** The waiting line, first come first served. */
export function waitingJobs(): WaitingJob[] {
  return (open().prepare("SELECT id, kind, args FROM lab_waiting ORDER BY seq").all() as { id: string; kind: WaitingJob["kind"]; args: string }[])
    .map((row) => ({ id: row.id, kind: row.kind, args: JSON.parse(row.args) as string[] }));
}

// --- venue moves and failures ---------------------------------------------------------------------------------------
export function setMoved(id: string, movedTo: string) {
  open().prepare("INSERT OR REPLACE INTO lab_moved (id, moved_to, at) VALUES (?, ?, ?)").run(id, movedTo, now());
}

export function clearMoved(id: string) {
  open().prepare("DELETE FROM lab_moved WHERE id = ?").run(id);
}

export function movedOf(id: string): string | null {
  return (open().prepare("SELECT moved_to FROM lab_moved WHERE id = ?").get(id) as { moved_to: string } | undefined)?.moved_to ?? null;
}

export function setFailure(key: string, problem: string) {
  open().prepare("INSERT OR REPLACE INTO lab_failures (key, problem, at) VALUES (?, ?, ?)").run(key, problem.slice(0, 2000), now());
}

export function clearFailure(key: string) {
  open().prepare("DELETE FROM lab_failures WHERE key = ?").run(key);
}

export function failureOf(key: string): string | null {
  return (open().prepare("SELECT problem FROM lab_failures WHERE key = ?").get(key) as { problem: string } | undefined)?.problem ?? null;
}

// --- busy markers -----------------------------------------------------------------------------------------------------
/** Take the marker `name` on this paper for at most `seconds`. False when someone else holds it. */
export function acquire(name: string, id: string, seconds: number, owner = OWNER): boolean {
  const database = open();
  database.prepare("DELETE FROM busy WHERE name = ? AND id = ? AND expires <= ?").run(name, id, now());
  return Number(database.prepare("INSERT OR IGNORE INTO busy (name, id, owner, expires) VALUES (?, ?, ?, ?)")
    .run(name, id, owner, now() + seconds).changes) === 1;
}

export function release(name: string, id: string, owner = OWNER) {
  open().prepare("DELETE FROM busy WHERE name = ? AND id = ? AND owner = ?").run(name, id, owner);
}

export function held(name: string, id: string): boolean {
  return Boolean(open().prepare("SELECT 1 FROM busy WHERE name = ? AND id = ? AND expires > ?").get(name, id, now()));
}

function alive(pid: number): boolean {
  try {
    process.kill(pid, 0);
    return true;
  } catch (error) {
    return (error as NodeJS.ErrnoException).code === "EPERM";
  }
}

/** At start: drop expired markers and those of processes on this machine that are no longer running. Returns how many. */
export function clearStale(isAlive: (pid: number) => boolean = alive): number {
  const database = open();
  let cleared = Number(database.prepare("DELETE FROM busy WHERE expires <= ?").run(now()).changes);
  const host = `${hostname()}:`;
  for (const row of database.prepare("SELECT name, id, owner FROM busy").all() as { name: string; id: string; owner: string }[]) {
    if (!row.owner.startsWith(host)) continue; // another machine's process: its own start clears it
    const pid = Number(row.owner.slice(host.length));
    if (pid !== process.pid && !isAlive(pid)) {
      cleared += Number(database.prepare("DELETE FROM busy WHERE name = ? AND id = ? AND owner = ?").run(row.name, row.id, row.owner).changes);
    }
  }
  return cleared;
}

/** Everything kept about a paper, for when it is deleted. */
export function forgetPaper(id: string) {
  const database = open();
  database.prepare("DELETE FROM lab_waiting WHERE id = ?").run(id);
  database.prepare("DELETE FROM lab_moved WHERE id = ? OR moved_to = ?").run(id, id);
  database.prepare("DELETE FROM lab_failures WHERE key IN (?, ?, ?)").run(`lab:${id}`, `revise:${id}`, `move:${id}`);
  database.prepare("DELETE FROM busy WHERE id = ?").run(id);
}

/** A Set of paper ids whose membership is a busy marker in the database: has/add/delete behave like a Set's, and every
 * server process on the same database sees the same markers. Drop-in for the `editing` and `reading` sets in api.ts. */
export class Leases extends Set<string> {
  readonly name: string;
  readonly seconds: number;

  constructor(name: string, seconds: number) {
    super();
    this.name = name;
    this.seconds = seconds;
  }

  override has(id: string): boolean {
    return super.has(id) || held(this.name, id);
  }

  override add(id: string): this {
    acquire(this.name, id, this.seconds);
    return super.add(id);
  }

  override delete(id: string): boolean {
    release(this.name, id);
    return super.delete(id);
  }
}
