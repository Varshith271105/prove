// Backups of a Prove server: the SQLite database (a consistent online copy, safe while the server runs) and the paper
// folders under outputs/ (a .tar.gz), with a manifest of SHA-256 sums and the schema version.
//
//   node scripts/backup.mjs [backup folder]          -> <folder>/prove-<UTC time>/ (default folder: ./backups)
//   node scripts/backup.mjs verify <backup dir>      -> checks the sums and the database's integrity
//   node scripts/backup.mjs restore <backup dir>     -> puts the database and outputs/ back (stop the server first;
//                                                       refuses to overwrite existing data unless --force is added)
//
// Paths follow the server's: PROVE_OUTPUTS (default ./outputs) and PROVE_DB (default <outputs>/_prove.sqlite).
// Not included, on purpose: .env (secrets: keep it in your secret store), .cache/ (models and caches, downloaded again),
// and the temporary _intake/, _imports/ and _busy/ folders.
import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { copyFileSync, createReadStream, existsSync, mkdirSync, readdirSync, readFileSync, renameSync, rmSync, statSync, writeFileSync } from "node:fs";
import path from "node:path";
import { DatabaseSync, backup as sqliteBackup } from "node:sqlite";
import { fileURLToPath } from "node:url";

const ROOT = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const SKIP = ["_intake", "_imports", "_busy"];

export function locations(env = process.env) {
  const outputs = path.resolve(env.PROVE_OUTPUTS || path.join(ROOT, "outputs"));
  return { outputs, db: path.resolve(env.PROVE_DB || path.join(outputs, "_prove.sqlite")) };
}

const sha256 = (file) => new Promise((resolve, reject) => {
  const hash = createHash("sha256");
  createReadStream(file).on("data", (chunk) => hash.update(chunk)).on("end", () => resolve(hash.digest("hex"))).on("error", reject);
});

/** tar with paths relative to `cwd` (GNU tar reads "C:\..." as a remote host; Windows' own tar is bsdtar). */
function tar(args, cwd) {
  const done = spawnSync("tar", args, { cwd, encoding: "utf8" });
  if (done.error || done.status !== 0) throw new Error(`tar failed: ${(done.error?.message ?? done.stderr ?? "").trim().slice(0, 400)}`);
}

export async function backup(target = path.join(ROOT, "backups"), env = process.env, now = new Date()) {
  const { outputs, db } = locations(env);
  const stamp = now.toISOString().replace(/[-:]/g, "").replace(/\.\d+Z$/, "Z");
  const dir = path.resolve(target, `prove-${stamp}`);
  mkdirSync(dir, { recursive: true });
  const manifest = { created: now.toISOString(), outputs, db, schemaVersion: null, files: {} };

  if (existsSync(db)) { // an online backup: pages are copied consistently even while the server writes
    const source = new DatabaseSync(db, { readOnly: true });
    try {
      await sqliteBackup(source, path.join(dir, "prove.sqlite"));
    } finally {
      source.close();
    }
    const copy = new DatabaseSync(path.join(dir, "prove.sqlite"));
    try {
      copy.exec("PRAGMA journal_mode = DELETE"); // one self-contained file: no -wal or -shm beside the copy
      manifest.schemaVersion = copy.prepare("SELECT MAX(version) AS v FROM schema_version").get()?.v ?? null;
    } catch {
      manifest.schemaVersion = 0; // a database from before migrations
    } finally {
      copy.close();
    }
  }

  if (existsSync(outputs)) {
    const names = readdirSync(outputs).filter((name) => !SKIP.includes(name) && !/^_prove\.sqlite/.test(name));
    if (names.length) {
      const parent = path.dirname(outputs);
      // archive the folder as "outputs/..." whatever it is called, by giving tar its own name relative to the parent
      const linkName = path.basename(outputs);
      const files = names.map((n) => path.join(linkName, n).split(path.sep).join("/"));
      tar(["-czf", path.relative(parent, path.join(dir, "outputs.tar.gz")).split(path.sep).join("/"), ...files], parent);
      manifest.outputsFolderName = linkName;
    }
  }
  for (const name of readdirSync(dir)) manifest.files[name] = { sha256: await sha256(path.join(dir, name)), bytes: statSync(path.join(dir, name)).size };
  writeFileSync(path.join(dir, "manifest.json"), JSON.stringify(manifest, null, 2), "utf8");
  return dir;
}

export async function verify(dir) {
  const manifest = JSON.parse(readFileSync(path.join(dir, "manifest.json"), "utf8"));
  const problems = [];
  for (const [name, { sha256: expected }] of Object.entries(manifest.files)) {
    const file = path.join(dir, name);
    if (!existsSync(file)) problems.push(`${name} is missing`);
    else if ((await sha256(file)) !== expected) problems.push(`${name} does not match its checksum`);
  }
  if (existsSync(path.join(dir, "prove.sqlite")) && !problems.length) {
    const copy = new DatabaseSync(path.join(dir, "prove.sqlite"), { readOnly: true });
    try {
      const result = copy.prepare("PRAGMA integrity_check").get();
      if (Object.values(result)[0] !== "ok") problems.push(`the database copy is damaged: ${Object.values(result)[0]}`);
    } finally {
      copy.close();
    }
  }
  return { ok: problems.length === 0, problems, manifest };
}

export async function restore(dir, env = process.env, force = false) {
  const { ok, problems, manifest } = await verify(dir);
  if (!ok) throw new Error(`The backup does not verify: ${problems.join("; ")}`);
  const { outputs, db } = locations(env);
  const papers = existsSync(outputs) ? readdirSync(outputs).filter((n) => !n.startsWith("_")) : [];
  if (!force && (existsSync(db) || papers.length)) {
    throw new Error(`${outputs} already holds data. Stop the server, move it aside, or add --force to overwrite.`);
  }
  mkdirSync(outputs, { recursive: true });
  if (manifest.files["outputs.tar.gz"]) {
    const scratch = path.join(path.dirname(outputs), `.restore-${Date.now()}`);
    mkdirSync(scratch, { recursive: true });
    try {
      tar(["-xzf", path.relative(scratch, path.join(dir, "outputs.tar.gz")).split(path.sep).join("/")], scratch);
      const unpacked = path.join(scratch, manifest.outputsFolderName ?? "outputs");
      for (const name of readdirSync(unpacked)) {
        rmSync(path.join(outputs, name), { recursive: true, force: true });
        renameSync(path.join(unpacked, name), path.join(outputs, name)); // same disk: the scratch folder sits beside outputs
      }
    } finally {
      rmSync(scratch, { recursive: true, force: true });
    }
  }
  if (manifest.files["prove.sqlite"]) {
    for (const suffix of ["-wal", "-shm"]) rmSync(db + suffix, { force: true }); // a stale log must not be replayed onto the copy
    mkdirSync(path.dirname(db), { recursive: true });
    copyFileSync(path.join(dir, "prove.sqlite"), db);
  }
  return { outputs, db, schemaVersion: manifest.schemaVersion };
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const [command, arg, flag] = process.argv.slice(2);
  try {
    if (command === "verify" && arg) {
      const { ok, problems } = await verify(path.resolve(arg));
      console.log(ok ? "The backup verifies." : `The backup does not verify:\n- ${problems.join("\n- ")}`);
      process.exitCode = ok ? 0 : 1;
    } else if (command === "restore" && arg) {
      const done = await restore(path.resolve(arg), process.env, flag === "--force");
      console.log(`Restored the database to ${done.db} (schema version ${done.schemaVersion}) and the papers to ${done.outputs}. Start the server.`);
    } else if (!command || !["verify", "restore"].includes(command)) {
      console.log(`Backup written to ${await backup(command ? path.resolve(command) : undefined)}`);
    } else {
      console.log("Usage: node scripts/backup.mjs [folder] | verify <backup dir> | restore <backup dir> [--force]");
      process.exitCode = 1;
    }
  } catch (error) {
    console.error(error.message);
    process.exitCode = 1;
  }
}
