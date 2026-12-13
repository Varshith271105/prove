import { Check, X } from "lucide-react";
import { useMemo, useState } from "react";
import type { DecideResult, Proposal, ProposedEdit, RecordEntry, ReviewState } from "../../shared/editor.ts";
import { api, when } from "./lib.tsx";

type Choice = "approve" | "reject";
const ACTION: Record<RecordEntry["action"], string> = {
  approved: "Approved", rejected: "Rejected", approved_refused: "Approved, refused by the checks", kept: "Kept",
  edited: "Edited", signed_off: "Approved for submission",
};
const json = (body: unknown) => ({ headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

/** The edit as a word-level diff: removed words struck through, added words marked, the rest as it reads. */
export function WordDiff({ edit }: { edit: ProposedEdit }) {
  return (
    <p className="word-diff">
      {edit.diff.map(([op, text], i) => op === "-" ? <del key={i}><span className="sr">removed: </span>{text}</del>
        : op === "+" ? <ins key={i}><span className="sr">added: </span>{text}</ins> : <span key={i}>{text}</span>)}
    </p>
  );
}

/** Review mode: the mode switch, each waiting proposal edit by edit, the final approval and the decision record. */
export function Review({ runId, review, busy, onChanged }: {
  runId: string; review: ReviewState; busy: boolean; onChanged: () => void;
}) {
  const [choices, setChoices] = useState<Record<string, Choice>>({});
  const [working, setWorking] = useState<"" | "mode" | "decide" | "signoff">("");
  const [problem, setProblem] = useState("");
  const [outcome, setOutcome] = useState("");
  const [note, setNote] = useState("");
  const pendingIds = useMemo(() => review.proposals.flatMap((p) => p.edits.filter((e) => e.status === "pending").map((e) => e.id)), [review]);
  const chosen = Object.entries(choices).filter(([id]) => pendingIds.includes(id));
  const set = (ids: string[], choice: Choice | null) => setChoices((old) => {
    const next = { ...old };
    for (const id of ids) {
      if (choice) next[id] = choice;
      else delete next[id];
    }
    return next;
  });

  const run = async (what: typeof working, work: () => Promise<void>) => {
    setWorking(what);
    setProblem("");
    try {
      await work();
      onChanged();
    } catch (e) {
      setProblem((e as Error).message);
    } finally {
      setWorking("");
    }
  };
  const setMode = (mode: ReviewState["mode"]) => run("mode", async () => {
    await api(`/api/runs/${runId}/review/mode`, { method: "PUT", ...json({ mode }) });
  });
  const decide = () => run("decide", async () => {
    const results = await api<DecideResult[]>(`/api/runs/${runId}/review/decide`, { method: "POST", ...json({ decisions: Object.fromEntries(chosen) }) });
    const approved = results.reduce((n, r) => n + r.approved.length, 0);
    const rejected = results.reduce((n, r) => n + r.rejected.length, 0);
    const versions = results.flatMap((r) => (r.version_n === null ? [] : [r.version_n]));
    const refused = results.filter((r) => r.problem).map((r) => r.problem);
    const conflicts = results.reduce((n, r) => n + r.conflicts.length, 0);
    setOutcome([
      approved && `${approved} edit${approved > 1 ? "s" : ""} applied${versions.length ? ` as version ${versions.join(", ")}` : ""}`,
      rejected && `${rejected} rejected`,
      conflicts && `${conflicts} no longer fit the text and were left out`,
      refused.length && `refused by the checks: ${refused.join("; ")}`,
    ].filter(Boolean).join(". ") + ".");
    setChoices({});
  });
  const signOff = () => run("signoff", async () => {
    await api(`/api/runs/${runId}/review/signoff`, { method: "POST", ...json({ note }) });
    setNote("");
  });
  const blocked = busy || Boolean(working);

  return (
    <>
      <section className="score">
        <header><h3>Who decides</h3></header>
        <div className="review-mode">
          <div className="segmented" role="radiogroup" aria-label="Revision mode">
            {(["review", "autopilot"] as const).map((mode) => (
              <button key={mode} type="button" role="radio" aria-checked={review.mode === mode} className={review.mode === mode ? "on" : ""}
                disabled={blocked} onClick={() => review.mode !== mode && setMode(mode)}>
                {mode === "review" ? "You approve each change" : "Autopilot"}
                <small>{mode === "review" ? "proposals wait for you" : "kept if every check passes"}</small>
              </button>
            ))}
          </div>
          <p className="aside-note">
            {review.mode === "review"
              ? "One round proposes changes; nothing reaches the paper until you approve it. Approved edits still pass every check and become a new version."
              : "One round keeps every change that passes the checks. Make it submission-ready always runs on autopilot."}
          </p>
        </div>
      </section>

      {(review.proposals.length > 0 || outcome) && (
        <section className="score">
          <header><h3>Waiting for you: {review.pending} edit{review.pending === 1 ? "" : "s"}</h3></header>
          {outcome && <div className="notice good" role="status"><p>{outcome}</p></div>}
          {review.proposals.map((p) => <ProposalCard key={p.id} proposal={p} choices={choices} set={set} disabled={blocked} />)}
          {pendingIds.length > 0 && (
            <div className="review-actions" role="group" aria-label="Decide the proposed edits">
              <button type="button" className="quiet" disabled={blocked} onClick={() => set(pendingIds, "approve")}>Approve all</button>
              <button type="button" className="quiet" disabled={blocked} onClick={() => set(pendingIds, "reject")}>Reject all</button>
              {chosen.length > 0 && <button type="button" className="quiet" disabled={blocked} onClick={() => setChoices({})}>Clear</button>}
              <span className="grow" aria-live="polite">
                {chosen.length ? `${chosen.filter(([, c]) => c === "approve").length} to approve, ${chosen.filter(([, c]) => c === "reject").length} to reject`
                  : "Choose approve or reject on each edit, or for a whole section."}
              </span>
              <button type="button" className="download primary" disabled={blocked || !chosen.length} onClick={decide}>
                {working === "decide" ? "Applying" : `Apply ${chosen.length || ""} decision${chosen.length === 1 ? "" : "s"}`}
              </button>
            </div>
          )}
        </section>
      )}
      {problem && <div className="notice bad" role="alert"><p>{problem}</p></div>}

      <section className="score">
        <header><h3>Final approval</h3></header>
        {review.signed_off ? (
          <p><span className="tag low">Approved</span> You approved version {review.signed_off.version_n} for submission on {when(review.signed_off.at)}.
            {" "}Any later change needs a new approval.</p>
        ) : (
          <div className="signoff">
            <p className="aside-note">
              {review.pending ? `Decide the ${review.pending} waiting edit${review.pending === 1 ? "" : "s"} first.`
                : "When you have read the paper as it is now, approve it for submission. The approval is recorded with this exact version."}
            </p>
            <input type="text" value={note} maxLength={600} placeholder="Note (optional)" aria-label="Note for the approval"
              onChange={(e) => setNote(e.target.value)} disabled={blocked || review.pending > 0} />
            <button type="button" className="download primary" disabled={blocked || review.pending > 0} onClick={signOff}>
              {working === "signoff" ? "Approving" : "Approve for submission"}
            </button>
          </div>
        )}
      </section>

      <section className="score">
        <header><h3>Decision record</h3></header>
        <p className="lead aside-note">Who decided each change: you, or the autopilot after every check passed.</p>
        {review.record.length === 0 ? <p className="empty">No decisions yet.</p> : (
          <ul className="record">
            {[...review.record].reverse().map((entry) => (
              <li key={entry.id}>
                <span className={`who ${entry.who}`}>{entry.who === "author" ? "You" : "Autopilot"}</span>
                <span><strong>{ACTION[entry.action]}</strong>: {entry.summary}
                  {entry.sections && entry.sections.length > 0 && <small> · {entry.sections.join(", ")}</small>}</span>
                <small>{entry.version_n !== undefined ? `version ${entry.version_n} · ` : ""}{when(entry.at)}</small>
              </li>
            ))}
          </ul>
        )}
      </section>
    </>
  );
}

function ProposalCard({ proposal, choices, set, disabled }: {
  proposal: Proposal; choices: Record<string, Choice>; set: (ids: string[], c: Choice | null) => void; disabled: boolean;
}) {
  const sections = useMemo(() => {
    const groups = new Map<string, ProposedEdit[]>();
    for (const edit of proposal.edits) groups.set(edit.section, [...(groups.get(edit.section) ?? []), edit]);
    return [...groups];
  }, [proposal]);
  return (
    <article className="proposal" aria-label={proposal.label}>
      <div className="proposal-head">
        <strong>{proposal.label}</strong>
        <small className="aside-note">{when(proposal.at)}</small>
      </div>
      {proposal.points.length > 0 && <p className="aside-note">For: {proposal.points.join("; ")}</p>}
      {proposal.reference && <p className="aside-note">Adds the reference: {proposal.reference}. Read it before you approve.</p>}
      {sections.map(([section, edits]) => {
        const pending = edits.filter((e) => e.status === "pending").map((e) => e.id);
        return (
          <div key={section} className="proposal-section">
            <header>
              <h4>{section}</h4>
              {pending.length > 1 && <>
                <button type="button" className="link" disabled={disabled} onClick={() => set(pending, "approve")}>Approve section</button>
                <button type="button" className="link" disabled={disabled} onClick={() => set(pending, "reject")}>Reject section</button>
              </>}
            </header>
            {edits.map((edit) => <EditCard key={edit.id} edit={edit} choice={choices[edit.id]} set={set} disabled={disabled} />)}
          </div>
        );
      })}
    </article>
  );
}

function EditCard({ edit, choice, set, disabled }: {
  edit: ProposedEdit; choice?: Choice; set: (ids: string[], c: Choice | null) => void; disabled: boolean;
}) {
  const done = edit.status !== "pending";
  return (
    <div className={`edit-card ${choice ?? ""}`}>
      <WordDiff edit={edit} />
      {done ? (
        <small className="aside-note">
          {edit.status === "conflict" ? "Not applied: " : edit.status === "failed" ? "Refused by the checks: " : ""}
          {edit.why ?? (edit.status === "approved" ? "Approved" : "Rejected")}
        </small>
      ) : (
        <div className="choice" role="group" aria-label="Decide this edit">
          <button type="button" className="yes" aria-pressed={choice === "approve"} disabled={disabled}
            onClick={() => set([edit.id], choice === "approve" ? null : "approve")}><Check size={13} aria-hidden /> Approve</button>
          <button type="button" className="no" aria-pressed={choice === "reject"} disabled={disabled}
            onClick={() => set([edit.id], choice === "reject" ? null : "reject")}><X size={13} aria-hidden /> Reject</button>
        </div>
      )}
    </div>
  );
}
