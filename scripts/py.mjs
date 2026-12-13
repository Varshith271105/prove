// Runs the project's Python (the .venv one when it exists) with the given arguments, on Windows and elsewhere alike.
import { existsSync } from "node:fs";
import { spawnSync } from "node:child_process";

const venv = process.platform === "win32" ? ".venv/Scripts/python.exe" : ".venv/bin/python";
const python = existsSync(venv) ? venv : process.platform === "win32" ? "python" : "python3";
const result = spawnSync(python, process.argv.slice(2), { stdio: "inherit" });
process.exit(result.status ?? 1);
