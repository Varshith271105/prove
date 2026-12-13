import { useApi, when } from "./lib.tsx";

interface Entry {
  seq: number; at: string; paper_version: string; check: string; instrument: string; instrument_version: number;
  ran: boolean; passed: boolean | null; result: Record<string, unknown> | null; error: string | null;
}
interface LedgerState { version: string; current: Record<string, Entry>; intact: boolean; brokenAt: number | null; entries: Entry[] }

const CHECKS: [string, string][] = [
  ["desk_check", "Venue rules"], ["overlap", "Originality"], ["ai_signal", "AI signal"], ["review", "Review"],
  ["language", "Language"], ["novelty", "Prior work"],
];

/** Which checks this exact version of the paper has passed, from the append-only, hash-chained record. */
export function Ledger({ id }: { id: string }) {
  const { data } = useApi<LedgerState>(`/api/runs/${id}/ledger`, 0);
  if (!data) return null;
  return (
    <section className="score">
      <header><h3>Checks on this version</h3></header>
      <p className="lead aside-note">
        Every measurement is recorded against the exact text it measured; a later edit starts a fresh column.
        {data.intact ? " The record is intact." : ` The record was altered at entry ${data.brokenAt}; treat it with care.`}
      </p>
      <ul className="targets">
        {CHECKS.map(([key, label]) => {
          const e = data.current[key];
          const state = !e ? "Not measured" : !e.ran ? "Did not run" : e.passed === null ? "Recorded" : e.passed ? "Passed" : "Not passed";
          const tone = !e || !e.ran ? "" : e.passed === null ? "" : e.passed ? "low" : "high";
          return (
            <li key={key}>
              <span className={`tag ${tone}`}>{state}</span> {label}
              {e && <small>{e.error ?? `instrument v${e.instrument_version}, ${when(Date.parse(e.at) / 1000)}`}</small>}
            </li>
          );
        })}
      </ul>
    </section>
  );
}
