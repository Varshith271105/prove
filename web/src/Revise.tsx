import { useState } from "react";
import type { Decision, PaperVersion, PlanStep, ReadyRecord, ReadyTarget, ReviseState, RunDetail } from "../../shared/types.ts";
import type { ReviewState } from "../../shared/editor.ts";
import { api, Failure, Skeleton, useApi, when } from "./lib.tsx";
import { Review } from "./Review.tsx";
import { keyHeader } from "./keys.ts";
import { Ledger } from "./Ledger.tsx";

const STATUS: Record<PlanStep["status"], string> = { ready: "Ready", blocked: "Waiting", todo: "For you", done: "Done" };
const TONE: Record<PlanStep["status"], string> = { ready: "low", blocked: "medium", todo: "high", done: "" };
const DECISION: Record<Decision["kind"], string> = {
  accepted: "Kept", rejected: "Not kept", noted: "Noted", stopped: "Stopped", paused: "Paused", measured: "Measured", undo_offered: "Worse",
  proposed: "Proposed",
};

export function Revise({ run, onChanged }: { run: RunDetail; onChanged: () => void }) {
  const url = `/api/runs/${run.id}/revise`;
  const [watch, setWatch] = useState(false);
  // live: the paper's event stream reloads this on each step of the reviser (see useApi); the poll is a fallback
  const { data, error, reload } = useApi<ReviseState & { review?: ReviewState }>(run.hasPdf ? url : null, watch ? 4000 : 0);
  const [problem, setProblem] = useState("");
  const [restoring, setRestoring] = useState<number | null>(null);
  if (!run.hasPdf) return <p className="empty">The paper can be revised once it is finished.</p>;
  if (error && !data) return <Failure message={error} retry={reload} />;
  if (!data) return <Skeleton lines={6} />;
  const active = data.running || data.busy;
  if (watch !== active) {
    setWatch(active);
    if (!active) onChanged(); // a revision may have changed the paper
  }

  const start = async () => {
    setProblem("");
    try {
      await api(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ rounds: 3 }) });
      setWatch(true);
      reload();
    } catch (e) {
      setProblem((e as Error).message);
    }
  };
  const makeReady = async () => {
    setProblem("");
    try {
      await api(`/api/runs/${run.id}/ready`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ rounds: 3 }) });
      setWatch(true);
      reload();
    } catch (e) {
      setProblem((e as Error).message);
    }
  };
  const restore = async (n: number) => {
    setProblem("");
    setRestoring(n);
    try {
      await api(`/api/runs/${run.id}/versions/${n}/restore`, { method: "POST" });
      reload();
      onChanged();
    } catch (e) {
      setProblem((e as Error).message);
    } finally {
      setRestoring(null);
    }
  };
  const ready = data.plan.filter((s) => s.status === "ready" && s.agent !== "lab");
  const measure = data.plan.find((s) => s.rule === "measure");

  return (
    <>
      <div className="score-bar">
        <p role="status">
          {data.running ? `${(data.step ?? "Starting").trim()}…`
            : data.busy ? (data.busyHere ? "This paper is being measured. Revise it when that finishes." : "This paper has another job running. Revise it when that finishes.")
            : ready.length ? (data.review?.mode === "review"
              ? "The steps marked Ready can be done automatically. Each change that passes every check waits for your approval below, and every earlier version can be restored."
              : "The steps marked Ready can be done automatically. Each change is kept only if it passes every check, and every earlier version can be restored.")
            : measure && data.plan.some((s) => s.agent === "reviser" && s.status === "blocked")
              ? "Revising first reviews this version again, which takes a few minutes, then carries on with the steps. Each change is kept only if it passes every check."
            : "Nothing here can be fixed by rewriting right now. The steps below say who can act."}
        </p>
        <div className="head-actions">
          <button type="button" className="download primary" disabled={active} onClick={makeReady}
            title="Revise in rounds until the targets are met, progress stops, or the budget is spent">
            {data.running ? "Working" : "Make it submission-ready"}
          </button>
          <button type="button" className="download" disabled={active} onClick={start}>One round</button>
        </div>
      </div>
      {data.review && <Review runId={run.id} review={data.review} busy={active || restoring !== null} onChanged={() => { void reload(); onChanged(); }} />}
      <Targets targets={data.targets} record={data.ready} />
      <Letters run={run} />
      {(problem || data.failure) && <div className="notice bad" role="alert"><p>{problem || `Revision stopped: ${data.failure}`}</p></div>}
      {!data.has_notes && <div className="notice old"><p>This paper has no notes folder, so the reviser may only use facts already in the paper.</p></div>}

      <section className="score">
        <header><h3>Next steps</h3></header>
        <p className="lead aside-note">
          Chosen by fixed rules from the scores, in this order. The same scores always give the same plan.
          {measure && " Some scores are missing or out of date; the plan uses what was last measured."}
        </p>
        {data.plan.length === 0 ? <p className="empty">Nothing to do. Measure the paper in Scores to get a plan.</p>
          : <ol className="plan">{data.plan.map((step) => <Step key={step.rule} step={step} />)}</ol>}
      </section>

      <Ledger id={run.id} />

      <section className="score">
        <header><h3>Versions</h3></header>
        {data.versions.length === 0 ? <p className="empty">No versions saved yet. The first is saved when the paper is revised.</p>
          : <ol className="versions" reversed>
              {[...data.versions].reverse().map((v) => (
                <Version key={v.n} v={v} current={v.version === data.version} busy={active || restoring !== null}
                  restoring={restoring === v.n} onRestore={() => restore(v.n)} />
              ))}
            </ol>}
      </section>

      <section className="score">
        <header><h3>What was changed</h3></header>
        {data.decisions.length === 0 ? <p className="empty">Nothing yet.</p>
          : <ul className="evidence">{[...data.decisions].reverse().filter((d) => d.kind !== "noted").map((d, i) => (
              <DecisionItem key={i} d={d} latest={i === 0} busy={active || restoring !== null}
                current={data.versions.find((v) => v.version === data.version)?.n} onRestore={restore} />
            ))}</ul>}
      </section>
    </>
  );
}

function Step({ step }: { step: PlanStep }) {
  const targets = step.targets as Record<string, string | number | null>[];
  return (
    <li>
      <div className="plan-head">
        <span className={`tag ${TONE[step.status]}`}>{STATUS[step.status]}</span>
        <strong>{step.title}</strong>
        <span className="aside-note">{step.agent_name}</span>
      </div>
      {step.why && <p className="aside-note">{step.why}</p>}
      {targets.length > 0 && typeof targets[0] === "object" && (
        <details>
          <summary>{targets.length} item{targets.length > 1 ? "s" : ""}</summary>
          <ul className="evidence">
            {targets.map((t, i) => (
              <li key={i}>
                {String(t.point ?? t.title ?? t.sentence ?? "")}
                {t.severity && <small>{t.severity === "major" ? "Major" : "Minor"} point</small>}
                {t.different && <small>How yours differs, as found: {String(t.different)}</small>}
                {t.source && <small>Matches: {String(t.source)}</small>}
                {t.shared && <small>Shared words: {String(t.shared)}</small>}
                {t.problem && <small>Why it was left to you: {String(t.problem)}</small>}
              </li>
            ))}
          </ul>
        </details>
      )}
    </li>
  );
}

function Version({ v, current, busy, restoring, onRestore }: {
  v: PaperVersion; current: boolean; busy: boolean; restoring: boolean; onRestore: () => void;
}) {
  const s = v.scores;
  const parts = [
    s.major_weaknesses !== undefined && `${s.major_weaknesses} major review point${s.major_weaknesses === 1 ? "" : "s"}`,
    s.overlap !== undefined && `${s.overlap}% overlap`,
    s.ai_flagged !== undefined && `${s.ai_flagged}% flagged as AI`,
    s.close_uncited !== undefined && `${s.close_uncited} close work uncited`,
  ].filter(Boolean);
  return (
    <li className={current ? "current" : ""}>
      <div>
        <strong>Version {v.n}</strong> {current && <span className="tag low">Current</span>}
        <p>{v.label}</p>
        <small>{when(v.at)} · {v.pages} page{v.pages === 1 ? "" : "s"} · {v.words.toLocaleString()} words{parts.length ? ` · ${parts.join(" · ")}` : ""}</small>
      </div>
      {!current && <button type="button" className="quiet" disabled={busy} onClick={onRestore}>{restoring ? "Restoring" : "Restore"}</button>}
    </li>
  );
}

function DecisionItem({ d, latest, busy, current, onRestore }: {
  d: Decision; latest: boolean; busy: boolean; current?: number; onRestore: (n: number) => void;
}) {
  const undo = d.kind === "undo_offered" && latest && d.version_n !== undefined && current !== d.version_n;
  return (
    <li>
      <span className={`tag ${d.kind === "accepted" ? "low" : d.kind === "rejected" ? "high" : d.kind === "proposed" ? "running" : "medium"}`}>{DECISION[d.kind]}</span>
      {d.text}{d.version_n !== undefined && ` (version ${d.version_n})`}
      {undo && (
        <div className="undo-row">
          <button type="button" className="quiet" disabled={busy} onClick={() => onRestore(d.version_n as number)}>
            Undo: restore version {d.version_n}
          </button>
        </div>
      )}
      {d.reference && <small>Reference: {d.reference}. Read it before you submit.</small>}
      {d.unsupported && d.unsupported.length > 0 && <small>Not in your notes: {d.unsupported.join("; ")}</small>}
      {d.refused && d.refused.length > 0 && (
        <details>
          <summary>{d.refused.length} left as they were</summary>
          {d.refused.map((r, i) => <small key={i}>{r}</small>)}
        </details>
      )}
      {d.edits && d.edits.length > 0 && (
        <details>
          <summary>See the changes</summary>
          {d.edits.map((e, i) => (
            <div key={i} className="change">
              {e.point && <small>For: {e.point}</small>}
              <del>{e.before}</del>
              <ins>{e.after}</ins>
            </div>
          ))}
        </details>
      )}
      {!d.edits && d.verdicts && Object.keys(d.verdicts).length > 0 && (
        <details>
          <summary>Why</summary>
          {Object.entries(d.verdicts).map(([point, v]) => <small key={point}>{v.verdict}: {v.why}</small>)}
        </details>
      )}
    </li>
  );
}

const VALUE = (t: ReadyTarget) => `${t.value}${t.id === "ai" || t.id === "similarity" ? "%" : ""}`;
const SHORT: Record<string, string> = { desk: "Blockers", copied: "Copied", similarity: "Similarity", ai: "AI flagged", review: "Major points" };

/** Where the paper stands against the submission targets, and what each round of the loop bought. */
function Targets({ targets, record }: { targets: ReadyTarget[]; record: ReadyRecord | null }) {
  if (!targets.length) return null;
  const met = targets.filter((t) => t.met).length;
  return (
    <section className="score">
      <header><h3>Submission targets: {met} of {targets.length} met</h3></header>
      <ul className="targets">
        {targets.map((t) => (
          <li key={t.id} className={t.met ? "met" : ""}>
            <span className={`tag ${t.met ? "" : "high"}`}>{t.stale ? "out of date" : t.met ? "met" : "not yet"}</span>{" "}
            {t.label}: <strong>{VALUE(t)}</strong> (target {t.id === "ai" ? `at most ${t.target}%` : t.target})
            {t.stale && <small>Measured on an earlier version or by an older instrument; the next run measures it again.</small>}
            {t.why && <small>{t.why}</small>}
          </li>
        ))}
      </ul>
      {record && record.rounds.length > 0 && (
        <details open>
          <summary>Last run: {record.rounds.length} round(s). {record.stopped}</summary>
          <div className="scoreboard-wrap">
          <table className="scoreboard">
            <thead><tr><th>Round</th><th>Kept</th>{record.rounds[0]!.targets.map((t) => <th key={t.id} title={t.label}>{SHORT[t.id] ?? t.label}</th>)}<th>Tokens</th></tr></thead>
            <tbody>
              {record.rounds.map((r) => (
                <tr key={r.round}>
                  <td>{r.round}</td><td>{r.kept}</td>
                  {r.targets.map((t) => <td key={t.id} className={t.met ? "met" : ""}>{VALUE(t)}</td>)}
                  <td>{r.tokens.toLocaleString()}</td>
                </tr>
              ))}
            </tbody>
          </table>
          </div>
        </details>
      )}
      <p className="aside-note">
        Targets are measured, not judged by a model. The AI target is the level human papers reach on the same signals; no tool can
        promise what a commercial detector will say. Points that need new experiments are never counted here: they are yours.
      </p>
    </section>
  );
}

/** Submission letters, written from the paper and the record of kept changes, downloaded as Word files. */
function Letters({ run }: { run: RunDetail }) {
  const [journal, setJournal] = useState("");
  const [reviews, setReviews] = useState("");
  const [busy, setBusy] = useState<"" | "cover" | "response">("");
  const [problem, setProblem] = useState("");
  const write = async (kind: "cover" | "response") => {
    setBusy(kind);
    setProblem("");
    try {
      const rsp = await fetch(`/api/runs/${run.id}/letters/${kind}`, {
        method: "POST", headers: { "Content-Type": "application/json", ...keyHeader() },
        body: JSON.stringify(kind === "cover" ? { journal } : { reviews }),
      });
      if (!rsp.ok) throw new Error(((await rsp.json().catch(() => ({}))) as { message?: string }).message ?? `HTTP ${rsp.status}`);
      const link = document.createElement("a");
      link.href = URL.createObjectURL(await rsp.blob());
      link.download = `${run.id}_${kind}_letter.docx`;
      link.click();
      URL.revokeObjectURL(link.href);
    } catch (e) {
      setProblem((e as Error).message);
    } finally {
      setBusy("");
    }
  };
  return (
    <section className="score">
      <header><h3>Letters for submitting</h3></header>
      <div className="letters">
        <div>
          <h4>Cover letter</h4>
          <p className="help">Written from the paper and checked against it. Declarations only you can make are left as [TODO].</p>
          <label className="field">Journal<input type="text" value={journal} placeholder="Optional, e.g. IEEE Transactions on Multimedia"
            onChange={(e) => setJournal(e.target.value)} /></label>
          <button type="button" className="download" disabled={Boolean(busy)} onClick={() => write("cover")}>
            {busy === "cover" ? "Writing" : "Write the cover letter"}</button>
        </div>
        <div>
          <h4>Response to reviewers</h4>
          <p className="help">Paste the journal's reviews, or leave empty to answer Prove's review. Each comment is answered with the
            revised text quoted from the changes that were kept; a comment no change answers is marked [TODO] for you.</p>
          <textarea rows={5} value={reviews} onChange={(e) => setReviews(e.target.value)} placeholder="Reviewer 1: ..." />
          <button type="button" className="download" disabled={Boolean(busy)} onClick={() => write("response")}>
            {busy === "response" ? "Writing" : "Write the response letter"}</button>
        </div>
      </div>
      {problem && <div className="notice bad" role="alert"><p>{problem}</p></div>}
    </section>
  );
}
