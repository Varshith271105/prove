/** One-shot calls into the Python engine's helpers. */
import * as userkeys from "./userkeys.ts";
import { execFile } from "node:child_process";
import { promisify } from "node:util";
import { PYTHON, ROOT } from "./config.ts";

const run = promisify(execFile);

export async function helper(...args: string[]): Promise<string> {
  return (await runPython(["-m", "prove.export", ...args], 180_000)).stdout.trim();
}

/** Run the engine with these arguments; a failure carries the engine's last error line. */
export async function runPython(args: string[], timeout: number): Promise<{ stdout: string }> {
  try {
    return await run(PYTHON, args, {
      cwd: ROOT, windowsHide: true, timeout, maxBuffer: 16 * 1024 * 1024, env: userkeys.env(), // the keys of the request being handled, never the server's
    });
  } catch (error) {
    const stderr = (error as { stderr?: string }).stderr?.trim().split("\n").pop();
    throw new Error(stderr?.replace(/^\w*(Error|Exit): /, "") || (error as Error).message);
  }
}
