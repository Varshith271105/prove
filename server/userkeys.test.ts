import assert from "node:assert/strict";
import { test } from "node:test";
import * as userkeys from "./userkeys.ts";

const header = (o: object) => Buffer.from(JSON.stringify(o)).toString("base64");

test("only known key names with sane values are taken from the header", () => {
  const keys = userkeys.parse(header({ GEMINI_API_KEY: " AIzaExample123456 ", PATH: "C:/evil", GROQ_API_KEY: "short", OPENAI_API_KEY: "has space in it" }));
  assert.deepEqual(keys, { GEMINI_API_KEY: "AIzaExample123456" });
  assert.deepEqual(userkeys.parse("not base64 json"), {});
  assert.deepEqual(userkeys.parse(undefined), {});
});

test("engine processes never get the server's keys, only the asker's", () => {
  process.env.GEMINI_API_KEY = "server-key-should-not-leak";
  process.env.GROQ_API_KEY = "server-groq-should-not-leak";
  const env = userkeys.env({ GROQ_API_KEY: "the-users-own-key-1" });
  assert.equal(env.GEMINI_API_KEY, undefined);
  assert.equal(env.GROQ_API_KEY, "the-users-own-key-1");
  assert.equal(env.PROVE_NO_DOTENV, "1");
  assert.equal(userkeys.env({}).GROQ_API_KEY, undefined);
  delete process.env.GEMINI_API_KEY;
  delete process.env.GROQ_API_KEY;
});

test("the request's keys reach engine calls made inside it", () => {
  userkeys.current.run({ GEMINI_API_KEY: "inside-the-request" }, () => {
    assert.equal(userkeys.env().GEMINI_API_KEY, "inside-the-request");
  });
  assert.equal(userkeys.env().GEMINI_API_KEY, undefined);
});

test("keys handed to the worker are sealed and unreadable under another secret", () => {
  const secret = Buffer.from(userkeys.newSecret(), "hex");
  const sealed = userkeys.seal({ GEMINI_API_KEY: "sealed-key-12345" }, secret)!;
  assert.ok(sealed && !sealed.includes("sealed-key"));
  assert.deepEqual(userkeys.unseal(sealed, secret), { GEMINI_API_KEY: "sealed-key-12345" });
  assert.deepEqual(userkeys.unseal(sealed, Buffer.from(userkeys.newSecret(), "hex")), {});
  assert.equal(userkeys.seal({ GEMINI_API_KEY: "x".repeat(20) }, null), null);
});

test("keys held for a paper are its owner's and can be forgotten", () => {
  userkeys.remember("p1", { GROQ_API_KEY: "held-groq-key-1" });
  assert.equal(userkeys.recall("p1").GROQ_API_KEY, "held-groq-key-1");
  assert.equal(userkeys.hasModelKey(userkeys.recall("p1")), true);
  assert.equal(userkeys.hasModelKey({ SEMANTIC_SCHOLAR_API_KEY: "only-search-key" }), false);
  userkeys.forget("p1");
  assert.deepEqual(userkeys.recall("p1"), {});
});
