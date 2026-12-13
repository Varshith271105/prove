/** Writes one paper at a time: the free model quotas and the search rate limit are shared. */
import { spawn, execFile, type ChildProcess } from "node:child_process";
import { createWriteStream } from "node:fs";
import { readFile } from "node:fs/promises";
import path from "node:path";
import { createInterface } from "node:readline";
import { Worker } from "bullmq";
import { Redis } from "ioredis";
import { CANCEL, ENGINE, HEARTBEAT_MS, PREFIX, PYTHON, QUEUE, REDIS, ROOT, STALE_S, WORKER_KEY } from "./config.ts";
import { helper } from "./engine.ts";
import { enqueue, publish, redis } from "./queue.ts";
import * as userkeys from "./userkeys.ts";
import { now, readJob, runDir, writeJob } from "./runs.ts";

const PAUSED = 75; // the engine's exit code for "try again later"
const MAX_PAUSES = 24;

const current = new Map<string, ChildProcess>(); // papers being written by this worker -> their engine process
const WRITERS = Math.max(1, Number(process.env.PROVE_WRITERS ?? 2) || 2); // papers at once; more workers can join the same queue

function killTree(pid: number) {
  if (process.platform === "win32") execFile("taskkill", ["/PID", String(pid), "/T", "/F"], () => {});
  else try { process.kill(-pid, "SIGTERM"); } catch { /* already gone */ }
}

async function readPause(id: string): Promise<{ reason: string; after: number }> {
  try {
    const data = JSON.parse(await readFile(path.join(runDir(id), "pause.json"), "utf8")) as { reason: string; retry_after: number };
    return { reason: data.reason, after: Math.min(Math.max(data.retry_after, 60), 6 * 3600) };
  } catch {
    return { reason: "The models were not answering.", after: 600 };
  }
}

async function write(id: string): Promise<void> {
  const job = await readJob(id);
  if (!job || job.status === "cancelled" || job.status === "done") return;
  // a previous worker died: its engine may still be running
  if (job.pid && job.status === "running" && now() - job.heartbeat < STALE_S) killTree(job.pid);

  const log = createWriteStream(path.join(runDir(id), "run.log"), { flags: "w" });
  // the author's own keys, sealed in Redis by the API under this run's secret (server/userkeys.ts)
  const keys = userkeys.unseal(await redis.get(`${PREFIX}:keys:${id}`));
  const child = spawn(PYTHON, ["-u", "-m", ENGINE, ...job.args], {
    cwd: ROOT,
    windowsHide: true,
    detached: process.platform !== "win32",
    env: userkeys.env(keys),
  });
  current.set(id, child);
  const stageAt: Record<string, number> = { ...job.stageAt };
  await writeJob(id, {
    status: "running", started: job.started ?? now(), heartbeat: now(), pid: child.pid ?? null, error: null,
    attempts: (job.attempts ?? 0) + 1, resumeAt: null, pauseReason: null,
  });
  await publish(id, { type: "state" });

  let lastLine = "";
  for (const stream of [child.stdout!, child.stderr!]) {
    createInterface({ input: stream }).on("line", (line) => {
      log.write(`${line}\n`);
      if (!line.trim()) return;
      lastLine = line.trim();
      void publish(id, { type: "line", line }).catch(() => {});
      const stage = /^\[(\d)\/5\] /.exec(line)?.[1];
      if (stage && !stageAt[stage]) {
        stageAt[stage] = now(); // only the first time: a rerun replays finished stages in seconds
        void writeJob(id, { stageAt: { ...stageAt } }).catch(() => {});
      }
      if (stage || line.startsWith("@@")) void publish(id, { type: "state" }).catch(() => {});
    });
  }
  const beat = setInterval(() => void writeJob(id, { heartbeat: now() }).catch(() => {}), HEARTBEAT_MS);
  const code = await new Promise<number>((resolve) => {
    child.on("error", (error) => { lastLine = error.message; resolve(1); });
    child.on("close", (exit) => resolve(exit ?? 1));
  });
  clearInterval(beat);
  current.delete(id);
  await new Promise<void>((resolve) => log.end(() => resolve()));

  const latest = await readJob(id);
  if (latest?.status !== "cancelled" && code === PAUSED) {
    const pause = await readPause(id);
    const pauses = (latest?.pauses ?? 0) + 1;
    if (pauses > MAX_PAUSES) {
      await writeJob(id, { status: "failed", finished: now(), pauses, error: `Still no model available after ${MAX_PAUSES} tries. ${pause.reason}` });
    } else {
      await writeJob(id, { status: "paused", pauses, pauseReason: pause.reason, resumeAt: now() + pause.after, pid: null });
      await enqueue(id, pause.after * 1000); // picks itself up again, no click needed
    }
  } else if (latest?.status !== "cancelled") {
    await writeJob(id, code === 0
      ? { status: "done", finished: now(), error: null }
      : { status: "failed", finished: now(), error: lastLine.slice(0, 600) || `The engine stopped (code ${code}).` });
    await redis.del(`${PREFIX}:keys:${id}`); // the draft is over: its keys are not kept
    if (code === 0 && job.email) {
      const notice = await helper("notify", job.email, runDir(id)).catch((e: Error) => e.message);
      await writeJob(id, { notice });
    }
  }
  await publish(id, { type: "state" });
}

const worker = new Worker(QUEUE, (job) => write(String(job.data.id)), {
  connection: { ...REDIS },
  prefix: PREFIX,
  concurrency: WRITERS,
  maxStalledCount: 10, // a restart in the middle of a paper should pick it up again
});
worker.on("error", (error) => console.error("worker:", error.message));

const subscriber = new Redis({ ...REDIS });
subscriber.on("error", () => {});
await subscriber.subscribe(CANCEL);
subscriber.on("message", (_channel, id) => {
  const child = current.get(id);
  if (child?.pid) killTree(child.pid);
});

const alive = () => void redis.set(WORKER_KEY, String(process.pid), "EX", 15).catch(() => {});
alive();
setInterval(alive, HEARTBEAT_MS);

for (const signal of ["SIGINT", "SIGTERM"] as const) {
  process.on(signal, () => {
    for (const child of current.values()) if (child.pid) killTree(child.pid); // resumed from cached answers next start
    process.exit(0);
  });
}
console.log("Prove worker ready");
