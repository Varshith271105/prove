/**
 * Reads a paper's validation ledger (written by prove/ledger.py, one JSON line per finished check, append-only) and checks
 * its hash chain: each line's `prev` is the SHA-256 of the line before it, so an edited or removed line is detected.
 */
import { createHash } from "node:crypto";
import { readFile } from "node:fs/promises";
import path from "node:path";

export const LEDGER_FILE = "validation_ledger.jsonl";
const GENESIS = "0".repeat(64);

export interface LedgerEntry {
  seq: number;
  at: string; // ISO 8601, UTC
  paper_version: string; // first 16 hex of the SHA-256 of final_paper.tex
  check: "desk_check" | "overlap" | "ai_signal" | "review" | "language" | "novelty" | string;
  instrument: string; // the lab instrument (the desk check is "template")
  instrument_version: number;
  ran: boolean;
  passed: boolean | null;
  result: Record<string, unknown>;
  error: string | null;
  prev: string;
}

export interface Ledger {
  intact: boolean;
  brokenAt: number | null; // the line where the chain first breaks
  entries: LedgerEntry[];
  latest: Record<string, Record<string, LedgerEntry>>; // paper version -> check -> its latest line
}

/** Parse and verify ledger text (exported for tests). */
export function parseLedger(text: string): Ledger {
  const lines = text.split("\n").filter((line) => line.trim());
  const entries: LedgerEntry[] = [];
  let previous: string | null = null;
  let brokenAt: number | null = null;
  lines.forEach((line, index) => {
    let entry: LedgerEntry | null = null;
    try {
      entry = JSON.parse(line) as LedgerEntry;
    } catch {
      brokenAt ??= index + 1;
    }
    if (entry) {
      const expected = previous === null ? GENESIS : createHash("sha256").update(previous, "utf8").digest("hex");
      if (entry.prev !== expected) brokenAt ??= entry.seq ?? index + 1;
      entries.push(entry);
    }
    previous = line;
  });
  const latest: Ledger["latest"] = {};
  for (const entry of entries) (latest[entry.paper_version] ??= {})[entry.check] = entry;
  return { intact: brokenAt === null, brokenAt, entries, latest };
}

export async function readLedger(dir: string): Promise<Ledger> {
  const text = await readFile(path.join(dir, LEDGER_FILE), "utf8").catch(() => "");
  return parseLedger(text);
}
