import { existsSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

export const ROOT = path.dirname(path.dirname(fileURLToPath(import.meta.url)));

try {
  process.loadEnvFile(path.join(ROOT, ".env"));
} catch {
  // no .env: the engine reports a missing key itself
}

const venvPython = path.join(ROOT, ".venv", process.platform === "win32" ? "Scripts/python.exe" : "bin/python");

export const OUTPUTS = path.resolve(process.env.PROVE_OUTPUTS || path.join(ROOT, "outputs"));
export const TEMPLATES = path.join(ROOT, "templates");
export const EXAMPLE = path.join(ROOT, "examples", "cvpr_example");
export const PYTHON = process.env.PROVE_PYTHON || (existsSync(venvPython) ? venvPython : "python");
export const ENGINE = process.env.PROVE_ENGINE || "prove.cli";
export const HOST = process.env.HOST || "127.0.0.1";
export const PORT = Number(process.env.PORT || 8600);

/** REDIS_URL: redis://[user:password@]host:port[/db], or rediss:// for TLS. Percent-encode special characters in the
 * password (for example @ as %40); they are decoded here. */
export function redisOptions(url: string) {
  const redis = new URL(url);
  const db = Number(redis.pathname.replace(/^\//, "") || 0);
  return {
    host: redis.hostname.replace(/^\[(.*)\]$/, "$1"),
    port: Number(redis.port || 6379),
    username: redis.username ? decodeURIComponent(redis.username) : undefined,
    password: redis.password ? decodeURIComponent(redis.password) : undefined,
    ...(Number.isInteger(db) && db > 0 ? { db } : {}),
    ...(redis.protocol === "rediss:" ? { tls: {} } : {}),
  };
}
export const REDIS = redisOptions(process.env.REDIS_URL || "redis://127.0.0.1:6379");

/** Keys are namespaced so a test instance never touches real jobs. */
export const PREFIX = process.env.PROVE_PREFIX || "prove";
export const QUEUE = "papers";
export const EVENTS = `${PREFIX}:events`;
export const CANCEL = `${PREFIX}:cancel`;
export const WORKER_KEY = `${PREFIX}:worker`;
export const RUNS_CACHE = `${PREFIX}:cache:runs`;
export const HEARTBEAT_MS = 5_000;
export const STALE_S = 90;
