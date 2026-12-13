/** Runs the API and the worker together; either one is restarted if it crashes. */
import { spawn, type ChildProcess } from "node:child_process";
import { randomBytes } from "node:crypto";
import path from "node:path";
import { ROOT } from "./config.ts";

// One secret per start, in memory only: it seals people's API keys handed from the API to the worker (userkeys.ts).
process.env.PROVE_KEY_SECRET ||= randomBytes(32).toString("hex");

const children = new Map<string, ChildProcess>();
let stopping = false;

function start(name: "api" | "worker", restarts = 0) {
  const child = spawn(process.execPath, [path.join(ROOT, "server", `${name}.ts`)], { cwd: ROOT, stdio: "inherit" });
  children.set(name, child);
  const began = Date.now();
  child.on("exit", (code) => {
    if (stopping) return;
    const quick = Date.now() - began < 10_000 ? restarts + 1 : 0;
    if (quick > 3) {
      console.error(`The ${name} keeps stopping (code ${code}). Is Redis running?`);
      process.exit(1);
    }
    setTimeout(() => start(name, quick), 1_000);
  });
}

for (const signal of ["SIGINT", "SIGTERM"] as const) {
  process.on(signal, () => {
    stopping = true;
    for (const child of children.values()) child.kill(signal);
    process.exit(0);
  });
}

start("api");
start("worker");
