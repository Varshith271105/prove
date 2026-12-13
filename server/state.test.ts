import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import { hostname, tmpdir } from "node:os";
import path from "node:path";
import { after, test } from "node:test";

const folder = mkdtempSync(path.join(tmpdir(), "prove-state-"));
process.env.PROVE_DB = path.join(folder, "state.sqlite");
const accounts = await import("./accounts.ts");
const state = await import("./state.ts");
after(() => { accounts.close(); rmSync(folder, { recursive: true, force: true, maxRetries: 5 }); });

test("the lab's waiting line is kept in order and survives reopening the database", () => {
  state.addWaiting({ id: "a", kind: "lab", args: ["-m", "prove.lab", "dir a"] });
  state.addWaiting({ id: "b", kind: "revise", args: ["x"] });
  state.addWaiting({ id: "c", kind: "move", args: [] });
  state.removeWaiting("b");
  accounts.close(); // as after a restart
  assert.deepEqual(state.waitingJobs(), [
    { id: "a", kind: "lab", args: ["-m", "prove.lab", "dir a"] },
    { id: "c", kind: "move", args: [] },
  ]);
  state.removeWaiting("a");
  state.removeWaiting("c");
  assert.deepEqual(state.waitingJobs(), []);
});

test("venue moves and failures are remembered until cleared", () => {
  state.setMoved("p1", "p1_moved");
  state.setFailure("lab:p1", "Could not measure: torch is missing");
  accounts.close();
  assert.equal(state.movedOf("p1"), "p1_moved");
  assert.equal(state.failureOf("lab:p1"), "Could not measure: torch is missing");
  state.clearMoved("p1");
  state.clearFailure("lab:p1");
  assert.equal(state.movedOf("p1"), null);
  assert.equal(state.failureOf("lab:p1"), null);
});

test("a busy marker is held by one owner, released by it, and ignored once expired", () => {
  assert.equal(state.acquire("editing", "p2", 60, "host:1"), true);
  assert.equal(state.acquire("editing", "p2", 60, "host:2"), false);
  assert.equal(state.held("editing", "p2"), true);
  state.release("editing", "p2", "host:2"); // not its marker: nothing happens
  assert.equal(state.held("editing", "p2"), true);
  state.release("editing", "p2", "host:1");
  assert.equal(state.held("editing", "p2"), false);
  accounts.open().prepare("INSERT INTO busy (name, id, owner, expires) VALUES ('reading', 'p3', 'host:9', 1)").run();
  assert.equal(state.held("reading", "p3"), false);
  assert.equal(state.acquire("reading", "p3", 60, "host:10"), true); // the expired marker does not block
});

test("markers of processes that stopped are cleared at start; live ones and other machines' stay", () => {
  const me = hostname();
  const insert = accounts.open().prepare("INSERT OR REPLACE INTO busy (name, id, owner, expires) VALUES (?, ?, ?, ?)");
  const later = Math.floor(Date.now() / 1000) + 600;
  insert.run("editing", "dead", `${me}:111`, later);
  insert.run("editing", "alive", `${me}:222`, later);
  insert.run("editing", "remote", "another-machine:111", later);
  const cleared = state.clearStale((pid) => pid === 222);
  assert.ok(cleared >= 1);
  assert.equal(state.held("editing", "dead"), false);
  assert.equal(state.held("editing", "alive"), true);
  assert.equal(state.held("editing", "remote"), true);
});

test("Leases behave like the Set the API used, backed by the database", () => {
  const editing = new state.Leases("figure", 60);
  assert.equal(editing.has("p4"), false);
  editing.add("p4");
  assert.equal(editing.has("p4"), true);
  assert.equal(new state.Leases("figure", 60).has("p4"), true); // another server process sees it
  editing.delete("p4");
  assert.equal(editing.has("p4"), false);
  assert.ok(editing instanceof Set);
});

test("forgetting a paper removes everything kept about it", () => {
  state.addWaiting({ id: "p5", kind: "lab", args: [] });
  state.setMoved("p5", "p5_new");
  state.setMoved("p0", "p5");
  state.setFailure("revise:p5", "x");
  state.setFailure("revise:p5x", "keep");
  state.acquire("editing", "p5", 60);
  state.forgetPaper("p5");
  assert.deepEqual(state.waitingJobs(), []);
  assert.equal(state.movedOf("p5"), null);
  assert.equal(state.movedOf("p0"), null);
  assert.equal(state.failureOf("revise:p5"), null);
  assert.equal(state.failureOf("revise:p5x"), "keep");
  assert.equal(state.held("editing", "p5"), false);
});
