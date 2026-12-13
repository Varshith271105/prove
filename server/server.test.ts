import assert from "node:assert/strict";
import { test } from "node:test";
import { engineArgs, parseSubmission } from "./inputs.ts";
import { bibEntries, rating, statusOf, stepOf, texTitle, validId, venueName, type JobFile } from "./runs.ts";

const job = (status: JobFile["status"], heartbeat: number) => ({ status, heartbeat }) as JobFile;
const good = { idea: "i", log: "l", venue: "cvpr2025", cutoff: "2024-11", quick: "true" };

test("a silent running job is interrupted unless the queue still holds it", () => {
  assert.equal(statusOf(job("running", 1000), false, new Set(), "a", 1030), "running");
  assert.equal(statusOf(job("running", 1000), false, new Set(), "a", 2000), "interrupted");
  assert.equal(statusOf(job("queued", 1000), false, new Set(["a"]), "a", 2000), "queued");
  assert.equal(statusOf(null, true, new Set(), "a"), "done");
});

test("stage, title, venue, scores and ids are read correctly", () => {
  assert.equal(stepOf("[1/5] Outline\n  x\n[2/5] Literature review\n"), 2);
  assert.equal(texTitle("\\title{\\textbf{TSAM}: A {Temporal} Model\\\\for X}"), "TSAM : A Temporal Model for X");
  assert.equal(venueName("cvpr2025"), "CVPR 2025");
  assert.deepEqual(["high", "3 (good)", 4, undefined].map(rating), [3, 3, 4, 0]);
  assert.equal(validId("web_20261209_000022"), true);
  assert.equal(validId("../x"), false);
});

test("a submission is validated and turned into engine arguments", () => {
  const args = engineArgs(parseSubmission(good, ["cvpr2025"], false), "R", "T");
  assert.ok(args.includes("--quick") && !args.includes("--fast"));
  const fast = engineArgs(parseSubmission({ ...good, depth: "fast" }, ["cvpr2025"], false), "R", "T");
  assert.ok(fast.includes("--fast") && fast.includes("--quick"));
  assert.ok(!engineArgs(parseSubmission({ ...good, depth: "full" }, ["cvpr2025"], false), "R", "T").includes("--quick"));
  assert.equal(args[args.indexOf("--latex_template_dir") + 1], "T");
  assert.throws(() => parseSubmission({ ...good, idea: " " }, ["cvpr2025"], false), /idea/);
  assert.throws(() => parseSubmission({ ...good, venue: "../etc" }, ["cvpr2025"], false), /venue/);
  assert.throws(() => parseSubmission({ ...good, model: "--output_dir" }, ["cvpr2025"], false), /model/);
});

test("references added to the .bib are listed", () => {
  const bib = "@article{A2026,\n  title={{Paper Pilot: A System}},\n  author={N. Jha},\n  journal={ArXiv},\n  year={2026},\n  volume={abs/1}\n}\n\n@misc{B,\n  note={no title}\n}\n";
  assert.deepEqual(bibEntries(bib), [{ title: "Paper Pilot: A System", year: 2026, venue: "ArXiv", citations: null }]);
});
