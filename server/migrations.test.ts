import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { DatabaseSync } from "node:sqlite";
import { after, afterEach, test } from "node:test";

const folder = mkdtempSync(path.join(tmpdir(), "prove-migrations-"));
process.env.PROVE_AUTH = "on";
process.env.PROVE_DB = path.join(folder, "unused.sqlite");
const accounts = await import("./accounts.ts");

let n = 0;
const file = () => path.join(folder, `db${++n}.sqlite`);
afterEach(() => accounts.close());
after(() => rmSync(folder, { recursive: true, force: true, maxRetries: 5 }));

const tables = (db: DatabaseSync) =>
  (db.prepare("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name").all() as { name: string }[]).map((r) => r.name);

test("a new database is migrated to the latest version, in order, once", () => {
  const where = file();
  const db = accounts.open(where);
  assert.equal(accounts.schemaVersion(db), accounts.SCHEMA_VERSION);
  assert.ok(accounts.SCHEMA_VERSION >= 3);
  for (const name of ["users", "sessions", "papers", "audit", "lab_waiting", "lab_moved", "lab_failures", "busy", "schema_version"])
    assert.ok(tables(db).includes(name), name);
  accounts.close();
  const again = new DatabaseSync(where);
  assert.deepEqual(accounts.migrate(again), []); // nothing left to apply
  assert.equal((again.prepare("SELECT COUNT(*) AS n FROM schema_version").get() as { n: number }).n, accounts.SCHEMA_VERSION);
  again.close();
});

test("a database from before migrations keeps its accounts and gains the new tables", () => {
  const where = file();
  const legacy = new DatabaseSync(where);
  legacy.exec(`
    CREATE TABLE users (id INTEGER PRIMARY KEY, email TEXT NOT NULL UNIQUE COLLATE NOCASE, name TEXT NOT NULL,
      hash TEXT NOT NULL, salt TEXT NOT NULL, admin INTEGER NOT NULL DEFAULT 0, created INTEGER NOT NULL);
    CREATE TABLE sessions (token TEXT PRIMARY KEY, user_id INTEGER NOT NULL, created INTEGER NOT NULL, expires INTEGER NOT NULL);
    CREATE TABLE papers (run_id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, created INTEGER NOT NULL);
    CREATE TABLE audit (at INTEGER NOT NULL, user_id INTEGER, action TEXT NOT NULL, target TEXT);
    INSERT INTO users VALUES (1, 'old@example.org', 'Old', 'h', 's', 1, 1);
    INSERT INTO papers VALUES ('paper_old', 1, 1);`);
  legacy.close();
  const db = accounts.open(where);
  assert.equal(accounts.schemaVersion(db), accounts.SCHEMA_VERSION);
  assert.equal(accounts.listUsers()[0]?.email, "old@example.org");
  assert.ok(tables(db).includes("lab_waiting"));
  const indexes = (db.prepare("SELECT name FROM sqlite_master WHERE type = 'index'").all() as { name: string }[]).map((r) => r.name);
  assert.ok(indexes.includes("sessions_expires"));
});

test("a database newer than the code is refused and left untouched", () => {
  const where = file();
  accounts.open(where);
  accounts.close();
  const raw = new DatabaseSync(where);
  raw.prepare("INSERT INTO schema_version (version, name, applied) VALUES (?, 'from the future', 0)").run(accounts.SCHEMA_VERSION + 5);
  raw.close();
  assert.throws(() => accounts.open(where), (error: Error) => error instanceof accounts.SchemaError && /newer than this code/.test(error.message));
  const check = new DatabaseSync(where);
  assert.equal(accounts.schemaVersion(check), accounts.SCHEMA_VERSION + 5);
  check.close();
});

test("a migration that fails is rolled back and the version does not move", () => {
  const db = new DatabaseSync(file());
  const steps = [{ name: "one", sql: "CREATE TABLE a (x INTEGER);" }, { name: "broken", sql: "CREATE TABLE b (y INTEGER); THIS IS NOT SQL;" }];
  assert.throws(() => accounts.migrate(db, steps));
  assert.equal(accounts.schemaVersion(db), 1);
  assert.ok(!tables(db).includes("b"), "the half-done migration left nothing behind");
  assert.deepEqual(accounts.migrate(db, steps.slice(0, 1)), []);
  db.close();
});

test("expired sessions are purged and live ones kept", () => {
  accounts.open(file());
  const user = accounts.signUp("purge@example.org", "a long password 1", "P");
  const live = accounts.startSession(user);
  accounts.open().prepare("INSERT INTO sessions (token, user_id, created, expires) VALUES ('old', ?, 1, 2)").run(user.id);
  assert.equal(accounts.purgeSessions(), 1);
  assert.equal(accounts.userOf(live.token)?.id, user.id);
  assert.equal(accounts.counts().sessions, 1);
});

test("a password change needs the current password and ends every session", () => {
  accounts.open(file());
  const user = accounts.signUp("change@example.org", "a long password 1", "C");
  const { token } = accounts.startSession(user);
  assert.throws(() => accounts.changePassword(user, "wrong password!", "another long one"), /not right/);
  assert.throws(() => accounts.changePassword(user, "a long password 1", "short"), /at least 10/);
  assert.throws(() => accounts.changePassword(user, "a long password 1", "a long password 1"), /different/);
  accounts.changePassword(user, "a long password 1", "another long one");
  assert.equal(accounts.userOf(token), null);
  assert.throws(() => accounts.signIn("change@example.org", "a long password 1"), /do not match/);
  assert.equal(accounts.signIn("change@example.org", "another long one").id, user.id);
  assert.ok(accounts.auditLog(10).some((e) => e.action === "password changed" && e.userId === user.id));
});

test("a deleted paper's owner record is forgotten", () => {
  accounts.open(file());
  const user = accounts.signUp("owner@example.org", "a long password 1", "O");
  accounts.own("paper_gone", user);
  assert.equal(accounts.mayUse("paper_gone", user), true);
  accounts.forgetPaper("paper_gone");
  assert.equal(accounts.mayUse("paper_gone", user), false);
});
