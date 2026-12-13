import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { after, before, test } from "node:test";

const folder = mkdtempSync(path.join(tmpdir(), "prove-accounts-"));
process.env.PROVE_DB = path.join(folder, "test.sqlite");
process.env.PROVE_AUTH = "on";
const accounts = await import("./accounts.ts");

before(() => accounts.open(process.env.PROVE_DB));
after(() => { accounts.close(); rmSync(folder, { recursive: true, force: true }); });

test("administrators are made only on purpose; web sign-up is closed unless opened", () => {
  assert.equal(accounts.signupAllowed("x@example.org"), false); // no accounts yet: nobody may claim the first
  const admin = accounts.signUp("Admin@Example.org", "a long password 1", "Ada", true);
  assert.equal(accounts.signupAllowed("x@example.org"), false); // closed by default
  process.env.PROVE_SIGNUP = "example.org";
  assert.equal(accounts.signupAllowed("x@example.org"), true);
  assert.equal(accounts.signupAllowed("x@elsewhere.com"), false);
  process.env.PROVE_SIGNUP = "";
  const user = accounts.signUp("bob@example.org", "another long one", "Bob");
  assert.equal(admin.admin, true);
  assert.equal(user.admin, false);
  assert.throws(() => accounts.signUp("bob@example.org", "whatever long", "Bob"), /already exists/);
  assert.throws(() => accounts.signUp("carol@example.org", "short", "Carol"), /at least 10/);
});

test("signing in checks the password, and an unknown email gives the same answer", () => {
  assert.equal(accounts.signIn("admin@example.org", "a long password 1").name, "Ada");
  assert.throws(() => accounts.signIn("admin@example.org", "wrong password!"), /do not match/);
  assert.throws(() => accounts.signIn("nobody@example.org", "a long password 1"), /do not match/);
});

test("a session finds its user until it is ended, and only its hash is stored", () => {
  const bob = accounts.signIn("bob@example.org", "another long one");
  const { token } = accounts.startSession(bob);
  assert.equal(accounts.userOf(token)?.email, "bob@example.org");
  assert.equal(accounts.userOf(accounts.tokenFrom(`other=1; prove_session=${encodeURIComponent(token)}`))?.id, bob.id);
  const stored = accounts.open().prepare("SELECT token FROM sessions").all() as { token: string }[];
  assert.ok(stored.every((row) => row.token !== token)); // a copy of the database cannot sign anyone in
  accounts.endSession(token);
  assert.equal(accounts.userOf(token), null);
  assert.equal(accounts.userOf("made-up-token"), null);
});

test("each user sees their own papers; the administrator sees all", () => {
  const admin = accounts.signIn("admin@example.org", "a long password 1");
  const bob = accounts.signIn("bob@example.org", "another long one");
  accounts.own("paper_bob", bob);
  accounts.own("paper_bob", admin); // a second claim changes nothing
  assert.equal(accounts.mayUse("paper_bob", bob), true);
  assert.equal(accounts.mayUse("paper_old", bob), false); // from before accounts: the administrators'
  assert.equal(accounts.mayUse("paper_old", admin), true);
  assert.deepEqual([...(accounts.papersOf(bob) ?? [])], ["paper_bob"]);
  assert.equal(accounts.papersOf(admin), null);
});
