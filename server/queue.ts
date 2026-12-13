import { Queue } from "bullmq";
import { Redis } from "ioredis";
import type { RunEvent } from "../shared/types.ts";
import { CANCEL, EVENTS, PREFIX, QUEUE, REDIS, RUNS_CACHE } from "./config.ts";
import { now, writeJob } from "./runs.ts";

export const redis = new Redis({ ...REDIS, maxRetriesPerRequest: 2 });
redis.on("error", () => {}); // reported through /api/system and failed requests

export const queue = new Queue(QUEUE, {
  connection: { ...REDIS },
  prefix: PREFIX,
  defaultJobOptions: { removeOnComplete: true, removeOnFail: true },
});
queue.on("error", () => {});

export async function publish(id: string, event: RunEvent) {
  if (event.type === "state") await redis.del(RUNS_CACHE);
  await redis.publish(EVENTS, JSON.stringify({ id, ...event }));
}

/** Ids still waiting or being worked on, oldest first. */
export async function queuedIds(): Promise<string[]> {
  const jobs = await queue.getJobs(["active", "waiting", "delayed", "prioritized"], 0, 200, true);
  return jobs.filter(Boolean).map((j) => String(j.data.id));
}

/** Drops this paper's jobs that have not started. The one being worked on finishes on its own. */
async function dropWaiting(id: string) {
  const jobs = await queue.getJobs(["waiting", "delayed", "prioritized"], 0, 200, true);
  for (const job of jobs) if (job?.data.id === id) await job.remove().catch(() => {});
}

/** Queue a paper now, or after `delayMs` (a paused paper waiting for its quota). */
export async function enqueue(id: string, delayMs = 0) {
  await dropWaiting(id);
  await queue.add("paper", { id }, { jobId: `${id}-${Date.now().toString(36)}`, delay: delayMs || undefined });
}

export async function submit(id: string, args: string[], email: string) {
  await writeJob(id, {
    status: "queued", created: now(), heartbeat: now(), args, email,
    started: null, finished: null, error: null, notice: null, pid: null,
    stageAt: {}, attempts: 0, pauses: 0, resumeAt: null, pauseReason: null,
  });
  await enqueue(id);
  await publish(id, { type: "state" });
}

/** Start again from the answers already received, keeping the stage timings of the first attempt. */
export async function resume(id: string) {
  await writeJob(id, {
    status: "queued", heartbeat: now(), finished: null, error: null, pid: null, resumeAt: null, pauseReason: null,
  });
  await enqueue(id);
  await publish(id, { type: "state" });
}

export async function cancel(id: string) {
  await writeJob(id, { status: "cancelled", finished: now() });
  await redis.publish(CANCEL, id); // the worker stops the engine if this one is running
  await dropWaiting(id);
  await publish(id, { type: "state" });
}
