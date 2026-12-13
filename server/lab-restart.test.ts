import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { after, test } from "node:test";

const folder = mkdtempSync(path.join(tmpdir(), "prove-lab-restart-"));
process.env.PROVE_OUTPUTS = folder;
process.env.PROVE_DB = path.join(folder, "lab.sqlite");
process.env.PROVE_JOBS = "1";
process.env.PROVE_PYTHON = process.execPath; // a stand-in engine: node runs the "-e" script given as the job's arguments
const accounts = await import("./accounts.ts");
const state = await import("./state.ts");
const lab = await import("./lab.ts");
after(() => { accounts.close(); rmSync(folder, { recursive: true, force: true, maxRetries: 5 }); });

const until = async (check: () => boolean) => {
  for (let i = 0; i < 200 && !check(); i++) await new Promise((r) => setTimeout(r, 25));
  assert.ok(check());
};

test("a job queued behind a full slot is written to the database, and leaves it when it starts", async () => {
  lab.start("paper_a", folder, ["template"], null);
  lab.start("paper_b", folder, ["template"], null);
  assert.deepEqual(state.waitingJobs().map((j) => j.id), ["paper_b"]);
  await until(() => lab.busyOn("paper_b") === null);
  assert.deepEqual(state.waitingJobs(), []);
});

test("after a restart the jobs that were waiting start again, in their order", async () => {
  // what a server stopped while two jobs waited leaves in the database
  state.addWaiting({ id: "paper_c", kind: "lab", args: ["-e", "console.log('Done')"] });
  state.addWaiting({ id: "paper_d", kind: "revise", args: ["-e", "console.log('Done')"] });
  assert.equal(lab.resumeWaiting(), 2);
  assert.equal(lab.busyOn("paper_c"), "lab"); // running: the slot was free
  assert.equal(lab.progress("paper_d", "revise").waiting, 1); // still in line, and says so
  await until(() => lab.busyOn("paper_d") === null);
  assert.deepEqual(state.waitingJobs(), []);
});

test("a failure and a venue move are still known after a restart", async () => {
  lab.startMove("paper_e", folder, "cvpr2025"); // the stand-in prints nothing useful and exits with an error
  await until(() => lab.busyOn("paper_e") === null);
  const failure = lab.progress("paper_e", "move").failure;
  assert.ok(failure);
  accounts.close(); // the database is opened afresh, as by a restarted server
  assert.equal(lab.progress("paper_e", "move").failure, failure);
  state.setMoved("paper_e", "paper_e_cvpr");
  assert.equal(lab.movedTo("paper_e"), "paper_e_cvpr");
});
