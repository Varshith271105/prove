import assert from "node:assert/strict";
import { test } from "node:test";
import { around, wrap } from "./ring.ts";

test("the ring wraps and turns the short way", () => {
  assert.equal(wrap(-1, 10), 9);
  assert.equal(wrap(20.4, 10), 0);
  assert.equal(around(9, 0, 10), -1);
  assert.equal(around(0, 29, 10), 1);
  assert.equal(around(0, 0, 1), 0);
});
