/**
 * Connect a Claude or ChatGPT subscription through its own command-line tool, so drafts can run on it instead of an
 * API key. The CLI does the sign-in (we never see a password or token) and keeps its login in a folder of Prove's own
 * (.cache/connect/<provider>), so it never touches the login of whoever runs the server.
 *
 *   Claude: `claude auth login --claudeai` prints an authorization URL, then waits for the code claude.ai shows.
 *   Codex:  `codex login --device-auth` prints a verification URL and a one-time code to enter there.
 *
 * A consumer subscription is for its owner's own use, so this works only for one person on their own machine
 * (accounts off); a server with accounts must use API keys.
 */
import { type ChildProcess, execFile, spawn } from "node:child_process";
import { existsSync, mkdirSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import path from "node:path";
import { promisify } from "node:util";
import { AUTH } from "./accounts.ts";
import { ROOT } from "./config.ts";

const run = promisify(execFile);
export type Provider = "claude" | "codex";
export const PROVIDERS: Provider[] = ["claude", "codex"];
const HOME = (p: Provider) => path.join(ROOT, ".cache", "connect", p);
const MARKER = ".connected";
// the CLI prints links as terminal hyperlinks: stop at BEL and ESC or the OAuth state is corrupted
const URL = /https?:\/\/[^\s<>"'`\x07\x1b]+/i;
const DEVICE_CODE = /\b([A-Z0-9]{4}-[A-Z0-9]{4,5})\b/;

interface Login { proc: ChildProcess; url: string | null; code: string | null; output: string[]; sent: boolean }
const logins = new Map<Provider, Login>();
const errors = new Map<Provider, string>();

/** The CLI: on PATH, or bundled with the VS Code extension (newest first). */
export function binary(provider: Provider): string | null {
  const exe = process.platform === "win32" ? ".exe" : "";
  const name = provider === "claude" ? "claude" : "codex";
  for (const dir of (process.env.PATH ?? "").split(path.delimiter)) {
    // Windows: only a real .exe (Node cannot start npm's .cmd shims without a shell); the bundled ones below are .exe
    for (const file of exe ? [name + exe] : [name]) if (dir && existsSync(path.join(dir, file))) return path.join(dir, file);
  }
  const extensions = path.join(homedir(), ".vscode", "extensions");
  if (!existsSync(extensions)) return null;
  const prefix = provider === "claude" ? "anthropic.claude-code-" : "openai.chatgpt-";
  const folders = readdirSync(extensions).filter((f) => f.startsWith(prefix)).sort().reverse();
  for (const folder of folders) {
    const candidates = provider === "claude"
      ? [path.join(extensions, folder, "resources", "native-binary", `claude${exe}`)]
      : [path.join(extensions, folder, "bin", process.platform === "win32" ? "windows-x86_64" : "linux-x86_64", `codex${exe}`)];
    for (const c of candidates) if (existsSync(c)) return c;
  }
  return null;
}

/** Environment for the CLI: its own login folder, and no API key that would bill instead of the subscription. */
export function cliEnv(provider: Provider): NodeJS.ProcessEnv {
  const env: NodeJS.ProcessEnv = { ...process.env };
  delete env.ANTHROPIC_API_KEY;
  delete env.OPENAI_API_KEY;
  if (provider === "claude") env.CLAUDE_CONFIG_DIR = HOME("claude");
  else env.CODEX_HOME = HOME("codex");
  return env;
}

// a personal subscription is never shared: with accounts on it is ignored even if it was connected earlier
export const connected = (provider: Provider) =>
  !AUTH && existsSync(path.join(HOME(provider), MARKER)) && binary(provider) !== null;

/** What the engine needs to use the connected subscriptions (added to its environment by userkeys.env). */
export function engineEnv(): NodeJS.ProcessEnv {
  const env: NodeJS.ProcessEnv = {};
  if (connected("claude")) Object.assign(env, { PROVE_CLAUDE_CODE: binary("claude")!, CLAUDE_CONFIG_DIR: HOME("claude") });
  if (connected("codex")) Object.assign(env, { PROVE_CODEX: binary("codex")!, CODEX_HOME: HOME("codex") });
  return env;
}

export async function status(provider: Provider) {
  const bin = binary(provider);
  const login = logins.get(provider);
  const live = login && login.proc.exitCode === null;
  if (!bin) return { provider, status: "not_installed" as const, url: null, code: null, detail: null, error: null };
  if (live) return { provider, status: "connecting" as const, url: login.url, code: login.code, detail: null, error: null };
  if (!existsSync(path.join(HOME(provider), MARKER))) return { provider, status: "disconnected" as const, url: null, code: null, detail: null, error: errors.get(provider) ?? null };
  try {
    const args = provider === "claude" ? ["auth", "status"] : ["login", "status"];
    const { stdout, stderr } = await run(bin, args, { env: cliEnv(provider), timeout: 15_000, windowsHide: true });
    let detail = (stdout || stderr).trim().split("\n")[0]?.slice(0, 120) ?? "signed in";
    if (provider === "claude") {
      const info = JSON.parse(stdout) as { loggedIn?: boolean; email?: string; subscriptionType?: string };
      if (!info.loggedIn) throw new Error("not signed in");
      detail = [info.email, info.subscriptionType].filter(Boolean).join(" · ") || "signed in";
    }
    return { provider, status: "connected" as const, url: null, code: null, detail, error: null };
  } catch {
    return { provider, status: "expired" as const, url: null, code: null, detail: null, error: "The sign-in has expired. Connect again." };
  }
}

/** Start the CLI's sign-in; resolves once it has printed the URL (and, for Codex, the one-time code). */
export async function start(provider: Provider): Promise<{ url: string; code: string | null }> {
  const bin = binary(provider);
  if (!bin) throw new Error(provider === "claude"
    ? "Claude Code is not installed. Install it with: npm install -g @anthropic-ai/claude-code"
    : "Codex is not installed. Install it with: npm install -g @openai/codex");
  const old = logins.get(provider);
  if (old && old.proc.exitCode === null && old.url) return { url: old.url, code: old.code };
  if (old) old.proc.kill();
  errors.delete(provider);
  mkdirSync(HOME(provider), { recursive: true });
  rmSync(path.join(HOME(provider), MARKER), { force: true });
  const args = provider === "claude" ? ["auth", "login", "--claudeai"] : ["login", "--device-auth"];
  const proc = spawn(bin, args, { env: cliEnv(provider), windowsHide: true, stdio: ["pipe", "pipe", "pipe"] });
  const login: Login = { proc, url: null, code: null, output: [], sent: false };
  logins.set(provider, login);
  let pending = ""; // output arrives in chunks that can split a line (and the long URL) anywhere
  const read = (chunk: Buffer) => {
    const lines = (pending + chunk.toString("utf8")).split(/\r?\n/);
    pending = lines.pop() ?? "";
    for (const line of lines) {
      if (!line.trim()) continue;
      login.output = [...login.output, line].slice(-10);
      // eslint-disable-next-line no-control-regex
      const clean = line.replace(/\x1b\[[0-9;]*m/g, "");
      if (!login.url) login.url = clean.match(URL)?.[0] ?? null;
      if (provider === "codex" && !login.code) login.code = clean.match(DEVICE_CODE)?.[1] ?? null;
    }
  };
  proc.stdout!.on("data", read);
  proc.stderr!.on("data", read);
  proc.on("exit", (code) => {
    if (logins.get(provider) !== login) return;
    if (code === 0) writeFileSync(path.join(HOME(provider), MARKER), "connected\n");
    else errors.set(provider, `Sign-in did not finish (${login.output.slice(-2).join(" | ").slice(0, 200) || `exit ${code}`}).`);
  });
  setTimeout(() => { if (proc.exitCode === null) proc.kill(); }, 10 * 60_000).unref(); // a sign-in waits at most 10 minutes
  const deadline = Date.now() + 20_000;
  while (!(login.url && (provider === "claude" || login.code)) && proc.exitCode === null && Date.now() < deadline)
    await new Promise((r) => setTimeout(r, 200));
  if (!login.url) {
    proc.kill();
    throw new Error(`The sign-in did not start: ${login.output.slice(-2).join(" | ").slice(0, 200)}`);
  }
  return { url: login.url, code: login.code };
}

/** Claude only: the code claude.ai shows after you authorize, passed to the waiting CLI. */
export function submitCode(provider: Provider, code: string) {
  const login = logins.get(provider);
  if (provider !== "claude") throw new Error("Codex finishes on its own once you enter its code on the web page.");
  if (!login || login.proc.exitCode !== null) throw new Error("No sign-in is waiting. Click Connect again.");
  if (login.sent) throw new Error("The code was already sent.");
  if (!/^[\w#-]{8,400}$/.test(code.trim())) throw new Error("Paste the code claude.ai showed you.");
  login.sent = true;
  login.proc.stdin!.end(code.trim() + "\n");
}

export async function disconnect(provider: Provider) {
  logins.get(provider)?.proc.kill();
  logins.delete(provider);
  const bin = binary(provider);
  if (bin && existsSync(HOME(provider)))
    await run(bin, provider === "claude" ? ["auth", "logout"] : ["logout"], { env: cliEnv(provider), timeout: 10_000, windowsHide: true }).catch(() => {});
  rmSync(HOME(provider), { recursive: true, force: true });
}
