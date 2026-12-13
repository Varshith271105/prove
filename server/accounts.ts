/**
 * Accounts: users, sign-in sessions and who owns which paper, in one SQLite file (Node's built-in driver, no server).
 *
 * Passwords are hashed with scrypt and a random salt and compared in constant time. A session is a random token in an
 * HttpOnly, SameSite cookie; only its SHA-256 hash is stored, so a copy of the database cannot be used to sign in.
 * Administrators are made on the server (`npm run accounts -- add`); they own the papers that existed before accounts
 * did and see every paper, everyone else sees their own. Signing up on the web is closed unless PROVE_SIGNUP opens it.
 *
 * Accounts are off unless PROVE_AUTH=on: until then every request acts as one local user who sees every paper, and
 * signing up or in is refused, so no account is made in the meantime.
 *
 * The schema is versioned: `schema_version` records each migration applied, MIGRATIONS lists them in order, and open()
 * applies the missing ones once, each in its own transaction. A database written by newer code is refused, never changed.
 */
import { createHash, randomBytes, scryptSync, timingSafeEqual } from "node:crypto";
import { mkdirSync } from "node:fs";
import path from "node:path";
import { DatabaseSync } from "node:sqlite";
import { OUTPUTS } from "./config.ts";

export const AUTH = (process.env.PROVE_AUTH ?? "off").toLowerCase() === "on";
export const SESSION_COOKIE = "prove_session";
const SESSION_DAYS = 30;
const LOCAL = { id: 0, email: "local", name: "Local user", admin: true };

export interface User { id: number; email: string; name: string; admin: boolean }

let db: DatabaseSync | null = null;

/** Ordered schema changes. Append only: never edit or reorder one that has shipped; its number is its place here. */
export const MIGRATIONS: { name: string; sql: string }[] = [
  { name: "accounts, sessions, paper owners and the audit log", sql: `
    CREATE TABLE IF NOT EXISTS users (
      id INTEGER PRIMARY KEY, email TEXT NOT NULL UNIQUE COLLATE NOCASE, name TEXT NOT NULL,
      hash TEXT NOT NULL, salt TEXT NOT NULL, admin INTEGER NOT NULL DEFAULT 0, created INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS sessions (
      token TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      created INTEGER NOT NULL, expires INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS papers (
      run_id TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, created INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS audit (
      at INTEGER NOT NULL, user_id INTEGER, action TEXT NOT NULL, target TEXT);` },
  { name: "indexes for session expiry, owners and the audit log", sql: `
    CREATE INDEX IF NOT EXISTS sessions_expires ON sessions(expires);
    CREATE INDEX IF NOT EXISTS sessions_user ON sessions(user_id);
    CREATE INDEX IF NOT EXISTS papers_user ON papers(user_id);
    CREATE INDEX IF NOT EXISTS audit_at ON audit(at);` },
  { name: "lab queue, venue moves, job failures and busy markers survive a restart", sql: `
    CREATE TABLE IF NOT EXISTS lab_waiting (
      seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL UNIQUE, kind TEXT NOT NULL, args TEXT NOT NULL, queued INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS lab_moved (id TEXT PRIMARY KEY, moved_to TEXT NOT NULL, at INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS lab_failures (key TEXT PRIMARY KEY, problem TEXT NOT NULL, at INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS busy (
      name TEXT NOT NULL, id TEXT NOT NULL, owner TEXT NOT NULL, expires INTEGER NOT NULL, PRIMARY KEY (name, id));` },
];
export const SCHEMA_VERSION = MIGRATIONS.length;

export class SchemaError extends Error {}

/** The version a database is at (0 for a new or pre-migration one). */
export function schemaVersion(database: DatabaseSync): number {
  database.exec("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied INTEGER NOT NULL)");
  return Number((database.prepare("SELECT MAX(version) AS v FROM schema_version").get() as { v: number | null }).v ?? 0);
}

/** Apply the migrations this database lacks, in order, each once. Returns the versions applied. */
export function migrate(database: DatabaseSync, migrations = MIGRATIONS): number[] {
  const found = schemaVersion(database);
  if (found > migrations.length) {
    throw new SchemaError(`The database is at schema version ${found}, newer than this code (${migrations.length}). `
      + "Run the newer version of Prove, or restore a backup made with this version.");
  }
  const applied: number[] = [];
  for (let version = found + 1; version <= migrations.length; version++) {
    database.exec("BEGIN IMMEDIATE"); // another process (the accounts command) waits instead of applying it twice
    try {
      if (schemaVersion(database) >= version) {
        database.exec("COMMIT");
        continue;
      }
      database.exec(migrations[version - 1]!.sql);
      database.prepare("INSERT INTO schema_version (version, name, applied) VALUES (?, ?, ?)").run(version, migrations[version - 1]!.name, now());
      database.exec("COMMIT");
      applied.push(version);
    } catch (error) {
      database.exec("ROLLBACK");
      throw error;
    }
  }
  return applied;
}

/** The database, created and migrated on first use. `file` is for tests. */
export function open(file = process.env.PROVE_DB || path.join(OUTPUTS, "_prove.sqlite")): DatabaseSync {
  if (db) return db;
  mkdirSync(path.dirname(file), { recursive: true });
  const database = new DatabaseSync(file);
  database.exec("PRAGMA journal_mode = WAL; PRAGMA foreign_keys = ON; PRAGMA busy_timeout = 5000;");
  try {
    migrate(database);
  } catch (error) {
    database.close();
    throw error;
  }
  db = database;
  return db;
}

/** For tests: forget the open database. */
export function close() {
  db?.close();
  db = null;
}

const now = () => Math.floor(Date.now() / 1000);
const digest = (token: string) => createHash("sha256").update(token).digest("hex");
const hashOf = (password: string, salt: string) => scryptSync(password, salt, 64, { N: 16384, r: 8, p: 1 }).toString("hex");
const asUser = (row: Record<string, unknown>): User => ({ id: Number(row.id), email: String(row.email), name: String(row.name), admin: Boolean(row.admin) });

export class AccountError extends Error {}

export function audit(user: User | null, action: string, target = "") {
  open().prepare("INSERT INTO audit (at, user_id, action, target) VALUES (?, ?, ?, ?)").run(now(), user?.id ?? null, action, target);
}

/** Who may create their own account on the web: nobody (the default), everyone (PROVE_SIGNUP=open), or addresses at
 * listed domains (PROVE_SIGNUP=example.org,lab.example.org). Administrators are only ever made on the server. */
const signupRule = () => (process.env.PROVE_SIGNUP ?? "").trim().toLowerCase();
export const signupOpen = () => AUTH && Boolean(signupRule()) && hasUsers();
export function signupAllowed(email: string): boolean {
  const rule = signupRule();
  if (!signupOpen()) return false;
  if (rule === "open") return true;
  const domain = email.trim().toLowerCase().split("@")[1] ?? "";
  return Boolean(domain) && rule.split(",").map((d) => d.trim()).includes(domain);
}

/** Create an account. `admin` only from the server's own command line (`npm run accounts`), never from the web. */
export function signUp(email: string, password: string, name: string, admin = false): User {
  const clean = email.trim().toLowerCase();
  if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(clean)) throw new AccountError("That email address does not look right.");
  if (password.length < 10) throw new AccountError("Use a password of at least 10 characters.");
  const database = open();
  if (database.prepare("SELECT 1 FROM users WHERE email = ?").get(clean)) throw new AccountError("An account with that email already exists.");
  const salt = randomBytes(16).toString("hex");
  const result = database.prepare("INSERT INTO users (email, name, hash, salt, admin, created) VALUES (?, ?, ?, ?, ?, ?)")
    .run(clean, name.trim().slice(0, 80) || clean, hashOf(password, salt), salt, admin ? 1 : 0, now());
  const user = { id: Number(result.lastInsertRowid), email: clean, name: name.trim() || clean, admin };
  audit(user, admin ? "administrator created" : "sign up");
  return user;
}

export function signIn(email: string, password: string): User {
  const row = open().prepare("SELECT * FROM users WHERE email = ?").get(email.trim().toLowerCase()) as Record<string, unknown> | undefined;
  // the same work whether or not the account exists, so the reply time does not tell
  const expected = Buffer.from(row ? String(row.hash) : "0".repeat(128), "hex");
  const given = Buffer.from(hashOf(password, row ? String(row.salt) : "no-such-user"), "hex");
  if (!row || !timingSafeEqual(expected, given)) throw new AccountError("That email and password do not match an account.");
  const user = asUser(row);
  audit(user, "sign in");
  return user;
}

export function startSession(user: User): { token: string; maxAge: number } {
  const token = randomBytes(32).toString("base64url");
  const maxAge = SESSION_DAYS * 86400;
  open().prepare("INSERT INTO sessions (token, user_id, created, expires) VALUES (?, ?, ?, ?)").run(digest(token), user.id, now(), now() + maxAge);
  return { token, maxAge };
}

export function endSession(token: string) {
  open().prepare("DELETE FROM sessions WHERE token = ?").run(digest(token));
}

/** Delete sessions that have expired. Returns how many. */
export function purgeSessions(at = now()): number {
  return Number(open().prepare("DELETE FROM sessions WHERE expires <= ?").run(at).changes);
}

/** Change a password after checking the current one. Every session of the account ends (a stolen cookie stops working);
 * the caller starts a fresh one for the person making the change. */
export function changePassword(user: User, current: string, next: string): void {
  if (!AUTH) throw new AccountError("Sign-in is turned off on this server.");
  const row = open().prepare("SELECT * FROM users WHERE id = ?").get(user.id) as Record<string, unknown> | undefined;
  const given = Buffer.from(hashOf(current, row ? String(row.salt) : "no-such-user"), "hex");
  if (!row || !timingSafeEqual(Buffer.from(String(row.hash), "hex"), given)) throw new AccountError("The current password is not right.");
  if (next.length < 10) throw new AccountError("Use a password of at least 10 characters.");
  if (next === current) throw new AccountError("Choose a password different from the current one.");
  const salt = randomBytes(16).toString("hex");
  const database = open();
  database.prepare("UPDATE users SET hash = ?, salt = ? WHERE id = ?").run(hashOf(next, salt), salt, user.id);
  database.prepare("DELETE FROM sessions WHERE user_id = ?").run(user.id);
  audit(user, "password changed");
}

/** Forget who owned a paper (it was deleted). */
export function forgetPaper(runId: string) {
  open().prepare("DELETE FROM papers WHERE run_id = ?").run(runId);
}

/** Counts for the metrics page. */
export function counts(): { users: number; sessions: number; owned: number } {
  const one = (sql: string) => Number((open().prepare(sql).get(now()) as { n: number }).n);
  return {
    users: one("SELECT COUNT(*) AS n FROM users WHERE ? > 0"),
    sessions: one("SELECT COUNT(*) AS n FROM sessions WHERE expires > ?"),
    owned: one("SELECT COUNT(*) AS n FROM papers WHERE ? > 0"),
  };
}

/** The latest audit entries, newest first. */
export function auditLog(limit = 100): { at: number; userId: number | null; action: string; target: string }[] {
  return (open().prepare("SELECT * FROM audit ORDER BY rowid DESC LIMIT ?").all(limit) as Record<string, unknown>[])
    .map((r) => ({ at: Number(r.at), userId: r.user_id === null ? null : Number(r.user_id), action: String(r.action), target: String(r.target ?? "") }));
}

/** The signed-in user for a session token, or null. With accounts off, everyone is the local user. */
export function userOf(token: string | undefined): User | null {
  if (!AUTH) return LOCAL;
  if (!token) return null;
  const row = open().prepare(
    "SELECT users.* FROM sessions JOIN users ON users.id = sessions.user_id WHERE sessions.token = ? AND sessions.expires > ?",
  ).get(digest(token), now()) as Record<string, unknown> | undefined;
  return row ? asUser(row) : null;
}

/** Record who owns a paper (once; a later call for the same paper changes nothing). */
export function own(runId: string, user: User) {
  if (!AUTH) return;
  open().prepare("INSERT OR IGNORE INTO papers (run_id, user_id, created) VALUES (?, ?, ?)").run(runId, user.id, now());
}

/** A paper made from another (moved to a new venue) belongs to the original's owner, whoever looks at it first. */
export function ownLike(newId: string, fromId: string, fallback: User) {
  if (!AUTH) return;
  const row = open().prepare("SELECT user_id FROM papers WHERE run_id = ?").get(fromId) as { user_id: number } | undefined;
  open().prepare("INSERT OR IGNORE INTO papers (run_id, user_id, created) VALUES (?, ?, ?)").run(newId, row?.user_id ?? fallback.id, now());
}

/** Whether this user may see and change this paper. Papers from before accounts belong to the administrators. */
export function mayUse(runId: string, user: User): boolean {
  if (!AUTH || user.admin) return true;
  const row = open().prepare("SELECT user_id FROM papers WHERE run_id = ?").get(runId) as { user_id: number } | undefined;
  return row?.user_id === user.id;
}

/** The ids of the papers this user owns (administrators: null, meaning all). */
export function papersOf(user: User): Set<string> | null {
  if (!AUTH || user.admin) return null;
  const rows = open().prepare("SELECT run_id FROM papers WHERE user_id = ?").all(user.id) as { run_id: string }[];
  return new Set(rows.map((r) => r.run_id));
}

export function listUsers(): User[] {
  return (open().prepare("SELECT * FROM users ORDER BY id").all() as Record<string, unknown>[]).map(asUser);
}

export function hasUsers(): boolean {
  return !AUTH || Boolean(open().prepare("SELECT 1 FROM users LIMIT 1").get());
}

/** The session token from a Cookie header. */
export function tokenFrom(cookie: string | undefined): string | undefined {
  for (const part of (cookie ?? "").split(";")) {
    const [name, ...rest] = part.trim().split("=");
    if (name === SESSION_COOKIE) return decodeURIComponent(rest.join("="));
  }
  return undefined;
}

export function sessionCookie(token: string, maxAge: number, secure: boolean): string {
  return `${SESSION_COOKIE}=${encodeURIComponent(token)}; Path=/; HttpOnly; SameSite=Lax; Max-Age=${maxAge}${secure ? "; Secure" : ""}`;
}
