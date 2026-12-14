/**
 * Each person's own API keys. They are typed into the web app's Settings and stored only in that browser; every
 * request carries them in the X-Prove-Keys header. The server never writes them to disk, never logs them, and never
 * uses keys of its own: engine processes get the asker's keys and nothing else (the server's .env keys are removed
 * from their environment, and PROVE_NO_DOTENV stops the engine reading .env for keys).
 *
 * Work that outlives the request (a draft on the worker, a measurement waiting in line, polishing after a draft) needs
 * the keys a little longer: they are held in memory for that paper, and for the worker in Redis sealed with AES-256-GCM
 * under a secret that exists only in the running server's memory (start.ts makes one per start), for at most a day.
 * A restart therefore makes them unreadable: the paper then asks for the keys again (open it in the browser).
 */
import { AsyncLocalStorage } from "node:async_hooks";
import { createCipheriv, createDecipheriv, randomBytes } from "node:crypto";
import * as connect from "./connect.ts";

export const NAMES = ["GEMINI_API_KEY", "GROQ_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "OPENROUTER_API_KEY",
  "MISTRAL_API_KEY", "CEREBRAS_API_KEY", "DEEPSEEK_API_KEY", "SEMANTIC_SCHOLAR_API_KEY", "OPENALEX_API_KEY", "TAVILY_API_KEY"] as const;
export const MODEL_KEYS = NAMES.filter((n) => !["SEMANTIC_SCHOLAR_API_KEY", "OPENALEX_API_KEY", "TAVILY_API_KEY"].includes(n));
export type Keys = Partial<Record<(typeof NAMES)[number], string>>;
export const HEADER = "x-prove-keys";
const VALUE = /^[\x21-\x7e]{8,300}$/; // printable ASCII, no spaces: what every provider's keys look like

/** The keys in a request header (base64 of a JSON object), keeping only known names with sane values. */
export function parse(header: string | string[] | undefined): Keys {
  if (typeof header !== "string" || !header || header.length > 8000) return {};
  try {
    const raw = JSON.parse(Buffer.from(header, "base64").toString("utf8")) as Record<string, unknown>;
    const keys: Keys = {};
    for (const name of NAMES) {
      const value = raw?.[name];
      if (typeof value === "string" && VALUE.test(value.trim())) keys[name] = value.trim();
    }
    return keys;
  } catch {
    return {};
  }
}

export const hasModelKey = (keys: Keys) => MODEL_KEYS.some((n) => keys[n]);

/** The keys of the request being handled (set by api.ts for the whole request, engine calls included). */
export const current = new AsyncLocalStorage<Keys>();

/** Environment for an engine process: the server's own keys removed, the asker's added, .env not read for keys. */
export function env(keys: Keys = current.getStore() ?? {}): NodeJS.ProcessEnv {
  const out: NodeJS.ProcessEnv = { ...process.env, PYTHONIOENCODING: "utf-8", PROVE_NO_DOTENV: "1" };
  for (const name of NAMES) delete out[name];
  for (const name of ["PROVE_CLAUDE_CODE", "PROVE_CODEX", "CLAUDE_CONFIG_DIR", "CODEX_HOME"]) delete out[name];
  return { ...out, ...keys, ...connect.engineEnv() }; // a subscription the person connected (local mode only)
}

// --- holding keys for work that outlives the request ---------------------------------------------------------------
const held = new Map<string, { keys: Keys; until: number }>();
const DAY_MS = 24 * 3600 * 1000;

export function remember(id: string, keys: Keys) {
  if (Object.keys(keys).length) held.set(id, { keys, until: Date.now() + DAY_MS });
}
export function recall(id: string): Keys {
  const entry = held.get(id);
  if (!entry || entry.until < Date.now()) {
    held.delete(id);
    return {};
  }
  return entry.keys;
}
export function forget(id: string) {
  held.delete(id);
}
setInterval(() => { for (const [id, e] of held) if (e.until < Date.now()) held.delete(id); }, 3600_000).unref();

const secret = () => {
  const hex = process.env.PROVE_KEY_SECRET ?? "";
  return /^[0-9a-f]{64}$/i.test(hex) ? Buffer.from(hex, "hex") : null;
};
export const newSecret = () => randomBytes(32).toString("hex");

export function seal(keys: Keys, key = secret()): string | null {
  if (!key) return null;
  const iv = randomBytes(12);
  const cipher = createCipheriv("aes-256-gcm", key, iv);
  const data = Buffer.concat([cipher.update(JSON.stringify(keys), "utf8"), cipher.final()]);
  return Buffer.concat([iv, cipher.getAuthTag(), data]).toString("base64");
}

export function unseal(sealed: string | null | undefined, key = secret()): Keys {
  if (!sealed || !key) return {};
  try {
    const raw = Buffer.from(sealed, "base64");
    const decipher = createDecipheriv("aes-256-gcm", key, raw.subarray(0, 12));
    decipher.setAuthTag(raw.subarray(12, 28));
    return parse(Buffer.from(Buffer.concat([decipher.update(raw.subarray(28)), decipher.final()]).toString("utf8"), "utf8")
      .toString("base64"));
  } catch {
    return {};
  }
}
