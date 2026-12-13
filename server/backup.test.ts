import assert from "node:assert/strict";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { DatabaseSync } from "node:sqlite";
import { after, test } from "node:test";
// @ts-expect-error: a plain .mjs script without type declarations
import { backup, restore, verify } from "../scripts/backup.mjs";

const folder = mkdtempSync(path.join(tmpdir(), "prove-backup-"));
const outputs = path.join(folder, "outputs");
const env = { PROVE_OUTPUTS: outputs, PROVE_DB: path.join(outputs, "_prove.sqlite") };
process.env.PROVE_DB = env.PROVE_DB;
process.env.PROVE_AUTH = "on";
const accounts = await import("./accounts.ts");
after(() => { accounts.close(); rmSync(folder, { recursive: true, force: true, maxRetries: 5 }); });

test("a backup copies the live database consistently and the paper folders, and restores them", async () => {
  mkdirSync(path.join(outputs, "paper_1", "latex_writeup"), { recursive: true });
  writeFileSync(path.join(outputs, "paper_1", "final_paper.tex"), "\\title{Kept}");
  writeFileSync(path.join(outputs, "paper_1", "latex_writeup", "references.bib"), "@misc{a}");
  mkdirSync(path.join(outputs, "_intake", "tmp"), { recursive: true }); // temporary: left out
  accounts.open(env.PROVE_DB);
  accounts.signUp("keep@example.org", "a long password 1", "Keep", true); // the server still has the database open (WAL)

  const dir = await backup(path.join(folder, "backups"), env, new Date("2026-12-13T10:00:00Z"));
  assert.match(path.basename(dir), /^prove-20261213T100000Z$/);
  const manifest = JSON.parse(readFileSync(path.join(dir, "manifest.json"), "utf8"));
  assert.equal(manifest.schemaVersion, accounts.SCHEMA_VERSION);
  assert.deepEqual(Object.keys(manifest.files).sort(), ["outputs.tar.gz", "prove.sqlite"]);
  assert.equal((await verify(dir)).ok, true);

  await assert.rejects(restore(dir, env), /already holds data/); // never overwrites without --force
  accounts.close();
  rmSync(outputs, { recursive: true, force: true });
  const done = await restore(dir, env);
  assert.equal(done.schemaVersion, accounts.SCHEMA_VERSION);
  assert.equal(readFileSync(path.join(outputs, "paper_1", "final_paper.tex"), "utf8"), "\\title{Kept}");
  assert.ok(existsSync(path.join(outputs, "paper_1", "latex_writeup", "references.bib")));
  assert.ok(!existsSync(path.join(outputs, "_intake")));
  const db = new DatabaseSync(env.PROVE_DB, { readOnly: true });
  assert.equal((db.prepare("SELECT email FROM users").get() as { email: string }).email, "keep@example.org");
  db.close();
});

test("a damaged backup does not verify and is not restored", async () => {
  mkdirSync(outputs, { recursive: true });
  const dir = await backup(path.join(folder, "backups2"), env);
  writeFileSync(path.join(dir, "prove.sqlite"), "not a database any more");
  const result = await verify(dir);
  assert.equal(result.ok, false);
  assert.match(result.problems.join(" "), /prove\.sqlite does not match/);
  await assert.rejects(restore(dir, env, true), /does not verify/);
});
