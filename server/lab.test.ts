import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { after, test } from "node:test";

const folder = mkdtempSync(path.join(tmpdir(), "prove-jobs-"));
process.env.PROVE_OUTPUTS = folder;
process.env.PROVE_JOBS = "1";
process.env.PROVE_PYTHON = process.execPath; // a stand-in engine: node exits at once on the engine's arguments
const lab = await import("./lab.ts");
const accounts = await import("./accounts.ts"); // lab.ts keeps its waiting line in the database under PROVE_OUTPUTS

after(() => {
  accounts.close(); // an open SQLite file would lock the folder on Windows
  rmSync(folder, { recursive: true, force: true, maxRetries: 5 });
});

const until = async (check: () => boolean) => {
  for (let i = 0; i < 200 && !check(); i++) await new Promise((r) => setTimeout(r, 25));
  assert.ok(check());
};

test("with one slot, a second paper waits in line and starts when the first finishes", async () => {
  lab.start("paper_a", folder, ["template"], null);
  lab.start("paper_b", folder, ["template"], null);
  assert.equal(lab.busyOn("paper_a"), "lab");
  assert.equal(lab.progress("paper_b", "lab").waiting, 1);
  assert.match(lab.progress("paper_b", "lab").step ?? "", /Waiting for a free slot: next/);
  assert.throws(() => lab.start("paper_a", folder, ["template"], null), /already has a job/); // one job per paper
  await until(() => lab.busyOn("paper_a") === null);
  await until(() => lab.busyOn("paper_b") === null); // it took the free slot and finished too
  assert.deepEqual(lab.load(), { running: 0, waiting: 0, limit: 1 });
});
