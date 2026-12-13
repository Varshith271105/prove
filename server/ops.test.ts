import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { test } from "node:test";
import { parseLedger } from "./ledger.ts";
import { countRequest, render, resetRequests, type Sample } from "./metrics.ts";
import { schemas } from "./schemas.ts";

const sha = (text: string) => createHash("sha256").update(text, "utf8").digest("hex");

function chain(entries: Record<string, unknown>[]): string[] {
  const lines: string[] = [];
  entries.forEach((entry, i) => {
    lines.push(JSON.stringify({ seq: i + 1, ...entry, prev: i ? sha(lines[i - 1]!) : "0".repeat(64) }));
  });
  return lines;
}

test("a ledger written by the engine reads back with its chain intact and the latest result per version", () => {
  const lines = chain([
    { paper_version: "v1", check: "desk_check", passed: false },
    { paper_version: "v1", check: "overlap", passed: true },
    { paper_version: "v2", check: "desk_check", passed: true },
    { paper_version: "v1", check: "desk_check", passed: true },
  ]);
  const ledger = parseLedger(`${lines.join("\n")}\n`);
  assert.equal(ledger.intact, true);
  assert.equal(ledger.brokenAt, null);
  assert.equal(ledger.entries.length, 4);
  assert.equal(ledger.latest.v1!.desk_check!.passed, true);
  assert.equal(ledger.latest.v2!.desk_check!.passed, true);
  assert.equal(ledger.latest.v1!.overlap!.seq, 2);
});

test("an edited, removed or garbled ledger line is reported where the chain breaks", () => {
  const lines = chain([{ check: "a", passed: true }, { check: "b", passed: false }, { check: "c", passed: true }]);
  const edited = [...lines];
  edited[1] = edited[1]!.replace('"passed":false', '"passed":true');
  assert.deepEqual([parseLedger(edited.join("\n")).intact, parseLedger(edited.join("\n")).brokenAt], [false, 3]);
  assert.equal(parseLedger([lines[0], lines[2]].join("\n")).brokenAt, 3);
  assert.equal(parseLedger([lines[0], "{not json", lines[1]].join("\n")).brokenAt, 2);
  assert.deepEqual(parseLedger(""), { intact: true, brokenAt: null, entries: [], latest: {} });
});

const sample: Sample = {
  redis: true, workerOnline: false, queue: { waiting: 2, active: 1 }, lab: { running: 1, waiting: 3, limit: 2 },
  papers: 7, accounts: { users: 2, sessions: 1 }, uptimeSeconds: 12.4,
};

test("metrics render in the Prometheus text format with help, type and labels", () => {
  resetRequests();
  countRequest("GET", "/api/runs/:id", 200, 12);
  countRequest("GET", "/api/runs/:id", 200, 8);
  countRequest("POST", "/api/runs", 429, 1);
  const text = render(sample);
  assert.ok(text.endsWith("\n"));
  assert.match(text, /^# HELP prove_queue_jobs .+\n# TYPE prove_queue_jobs gauge\nprove_queue_jobs\{state="waiting"\} 2\nprove_queue_jobs\{state="active"\} 1$/m);
  assert.match(text, /^prove_http_requests_total\{method="GET",route="\/api\/runs\/:id",status="200"\} 2$/m);
  assert.match(text, /^prove_http_request_duration_seconds_sum\{method="GET",route="\/api\/runs\/:id",status="200"\} 0\.02$/m);
  assert.match(text, /^prove_http_requests_total\{method="POST",route="\/api\/runs",status="429"\} 1$/m);
  assert.match(text, /^prove_worker_up 0$/m);
  assert.match(text, /^prove_lab_jobs\{state="waiting"\} 3$/m);
  assert.match(text, /^prove_process_uptime_seconds 12$/m);
  for (const line of text.trim().split("\n")) assert.match(line, /^(# (HELP|TYPE) \w+ .+|\w+(\{[^}]*\})? -?[\d.]+)$/, line);
});

test("label values are escaped so a route name cannot break the format", () => {
  resetRequests();
  countRequest("GET", 'odd"route\\with\nnewline', 404, 1);
  assert.match(render(sample), /route="odd\\"route\\\\with\\nnewline"/);
});

test("every route schema has a summary and tag, and no body schema refuses extra properties", () => {
  for (const [name, schema] of Object.entries(schemas) as [string, Record<string, unknown>][]) {
    assert.ok(typeof schema.summary === "string" && (schema.tags as string[]).length, name);
    const body = schema.body as Record<string, unknown> | undefined;
    if (body) assert.notEqual(body.additionalProperties, false, `${name} would refuse fields the web app may add`);
    const params = schema.params as { properties?: Record<string, { pattern?: string }> } | undefined;
    for (const [key, value] of Object.entries(params?.properties ?? {})) assert.ok(!value.pattern, `${name}.${key}: ids are checked by the handler (404)`);
  }
});

test("REDIS_URL takes a password (percent-encoded), a database number and TLS", async () => {
  const { redisOptions } = await import("./config.ts");
  assert.deepEqual(redisOptions("redis://127.0.0.1:6379"), { host: "127.0.0.1", port: 6379, username: undefined, password: undefined });
  assert.deepEqual(redisOptions("redis://:s3cr%40t%2Fpw@redis.internal:6380/2"),
    { host: "redis.internal", port: 6380, username: undefined, password: "s3cr@t/pw", db: 2 });
  const tls = redisOptions("rediss://prove:pw@cache.example.org");
  assert.equal(tls.username, "prove");
  assert.deepEqual(tls.tls, {});
});
