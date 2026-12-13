import assert from "node:assert/strict";
import { test } from "node:test";
import { DEFAULTS, estimate, stageMinutes, type Finished } from "./eta.ts";

const run = (quick: boolean, minutes: number[]): Finished => {
  const kind = quick ? "quick" : "full";
  const stageAt: Record<string, number> = {};
  let t = 1000;
  minutes.forEach((m, i) => { stageAt[i + 1] = t; t += m * 60; });
  return { kind, stageAt, finished: t };
};

test("with no history the estimate uses the defaults and says so", () => {
  const eta = estimate({ kind: "quick", step: 0, stageAt: {}, now: 0, history: [] })!;
  const total = DEFAULTS.quick.reduce((a, b) => a + b, 0);
  assert.equal(eta.basis, "default");
  assert.ok(eta.lowMin < total && eta.highMin > total);
});

test("earlier runs of the same kind replace the defaults, other kinds are ignored", () => {
  const history = [run(true, [2, 2, 2, 2, 2]), run(true, [4, 4, 4, 4, 4]), run(false, [30, 30, 30, 30, 30])];
  const { minutes, runs } = stageMinutes(history, "quick");
  assert.equal(runs, 2);
  assert.deepEqual(minutes, [3, 3, 3, 3, 3]);
});

test("time already spent in the current stage counts, but never below a quarter of it", () => {
  const history = [run(true, [10, 10, 10, 10, 10])];
  const early = estimate({ kind: "quick", step: 3, stageAt: { 3: 0 }, now: 60, history })!;
  const late = estimate({ kind: "quick", step: 3, stageAt: { 3: 0 }, now: 60 * 60, history })!;
  assert.ok(early.highMin > late.highMin);
  assert.ok(late.lowMin >= Math.round((2.5 + 20) * 0.75) - 1); // 2.5 min still to go, plus two stages
  assert.equal(early.basis, "history");
});
