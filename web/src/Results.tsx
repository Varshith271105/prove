import { ClipboardCheck, Download, FileArchive, FileText } from "lucide-react";
import { lazy, Suspense, useState, type KeyboardEvent } from "react";
import type { RunDetail } from "../../shared/types.ts";
import { Figures } from "./Figures.tsx";
import { Revise } from "./Revise.tsx";
import { Scores } from "./Scores.tsx";
import { Failure, mayLeave, Skeleton, useApi } from "./lib.tsx";

// the editor (and CodeMirror with it) loads only when its tab is opened
const Editor = lazy(() => import("./Editor.tsx"));

const TABS = ["Paper", "Editor", "Scores", "Revise", "Checks", "Reviews", "References", "Outline", "Figures"] as const;
type Tab = (typeof TABS)[number];

export function Results({ run }: { run: RunDetail }) {
  const [tab, choose] = useState<Tab>("Paper");
  // leaving the editor with unsaved changes asks first
  const setTab = (next: Tab) => { if (next === tab || (tab === "Editor" && !mayLeave())) return; choose(next); };
  const [rev, setRev] = useState(0); // bumped when a figure change rebuilds the PDF, so page images are fetched again
  const base = `/api/runs/${run.id}`;
  const report = run.report;
  const unchecked = !report || report.claims_to_verify === undefined;
  const overLimit = Boolean(report?.page_limit && (report.main_text_ends_on_page ?? 0) > report.page_limit);
  const flagged = (report?.claims_to_verify?.length ?? 0)
    + (report?.numbers_not_found_in_notes ?? report?.table_numbers_not_found_in_log ?? []).length
    + (report?.warnings?.length ?? 0) + (overLimit ? 1 : 0);

  const arrows = (event: KeyboardEvent) => {
    const move = event.key === "ArrowRight" ? 1 : event.key === "ArrowLeft" ? -1 : 0;
    if (!move) return;
    const next = TABS[(TABS.indexOf(tab) + move + TABS.length) % TABS.length]!;
    if (tab === "Editor" && !mayLeave()) return;
    choose(next);
    document.getElementById(`tab-${next}`)?.focus();
  };

  return (
    <section className="panel results">
      {run.hasPdf && (
        <div className="downloads">
          <a className="download primary" href={`${base}/paper.pdf?download=1`}><Download size={18} aria-hidden />Download PDF</a>
          <a className="download" href={`${base}/latex.zip`}><FileArchive size={18} aria-hidden />LaTeX project</a>
          <a className="download" href={`${base}/paper.docx`} title="Made from the current version; takes a few seconds">
            <FileText size={18} aria-hidden />Word document</a>
          <a className="download" href={`${base}/review-report.docx`} title="The review, revision plan, scores, desk check, your to-do list and versions">
            <ClipboardCheck size={18} aria-hidden />Review report</a>
          {report && (
            <p>
              {report.pages_total} pages{report.page_limit ? ` (limit ${report.page_limit} for main text)` : ""},{" "}
              {report.papers_cited} references cited
            </p>
          )}
        </div>
      )}
      {run.fast && (
        <div className="notice old" role="status">
          <p>
            {run.polishing ? "This is the fast draft. It is being reviewed and polished now, in small checked edits; the paper updates as each one is kept."
              : run.polished ? "This fast draft was polished once by the reviser. The Revise tab shows each edit it kept or refused, and the Versions list keeps the draft as it was."
              : "This is a fast draft: written in one pass and not yet reviewed. Polish it in the Revise tab, or read it as a first draft."}
          </p>
          {tab !== "Revise" && <button type="button" className="quiet" onClick={() => setTab("Revise")}>See progress</button>}
        </div>
      )}
      {run.imported && (
        <div className="notice old" role="status">
          <p>
            <strong>Imported from {run.imported.from}.</strong> It was not drafted here, so there are no notes to check it against.
            {run.imported.notes.length > 0 && " Check these before you submit:"}
          </p>
          {run.imported.notes.length > 0 && <ul className="import-notes">{run.imported.notes.map((n) => <li key={n}>{n}</li>)}</ul>}
        </div>
      )}
      {!run.imported && <div className={`notice verdict ${unchecked || flagged ? "bad" : "good"}`}>
        <p>
          <strong>
            {unchecked ? "Not checked against your notes."
              : flagged ? `${flagged} thing${flagged > 1 ? "s" : ""} to check before you submit.`
              : "Nothing flagged."}
          </strong>{" "}
          {unchecked ? "It may state details you never reported."
            : flagged ? "" : "Still read it against your records."}
        </p>
        {tab !== "Checks" && <button type="button" className="quiet" onClick={() => setTab("Checks")}>See checks</button>}
      </div>}
      <div className="tabs" role="tablist" aria-label="Paper details" onKeyDown={arrows}>
        {TABS.map((name) => (
          <button key={name} id={`tab-${name}`} type="button" role="tab" aria-selected={tab === name}
            tabIndex={tab === name ? 0 : -1} onClick={() => setTab(name)}>
            {name}
            {name === "Checks" && (unchecked || flagged > 0) && <span className="count">{unchecked ? "!" : flagged}</span>}
          </button>
        ))}
      </div>
      <div role="tabpanel" aria-labelledby={`tab-${tab}`} className="tabpanel" key={tab}>
        {tab === "Paper" ? <Pages run={run} rev={`${rev}-${run.paperAt ?? 0}`} />
          : tab === "Editor" ? (run.hasPdf
            ? <Suspense fallback={<Skeleton lines={10} />}><Editor run={run} onCompiled={() => setRev((r) => r + 1)} /></Suspense>
            : <p className="empty">The paper can be edited once it is finished.</p>)
          : tab === "Scores" ? <Scores run={run} />
          : tab === "Revise" ? <Revise run={run} onChanged={() => setRev((r) => r + 1)} />
          : tab === "Checks" ? <Checks run={run} />
          : tab === "Reviews" ? <Reviews run={run} />
          : tab === "References" ? <References run={run} />
          : tab === "Outline" ? <Outline run={run} />
          : <Figures run={run} onChanged={() => setRev((r) => r + 1)} />}
      </div>
    </section>
  );
}

function Pages({ run, rev }: { run: RunDetail; rev: string }) {
  const { data, error, reload } = useApi<{ count: number }>(`/api/runs/${run.id}/pages?v=${rev}`);
  if (error) return <Failure message={error} retry={reload} />;
  if (!data) return <Skeleton lines={10} />;
  if (!data.count) return <p className="empty">This run has no finished PDF.</p>;
  return (
    <div className="sheets">
      {Array.from({ length: data.count }, (_, i) => (
        <a key={i} href={`/api/runs/${run.id}/paper.pdf#page=${i + 1}`} target="_blank" rel="noreferrer">
          <img src={`/api/runs/${run.id}/pages/${i + 1}?v=${rev}`} alt={`Page ${i + 1} of the paper`} loading="lazy" />
        </a>
      ))}
    </div>
  );
}

function Flags({ title, help, items }: { title: string; help: string; items: string[] | undefined }) {
  if (!items?.length) return null;
  return (
    <div className="flags">
      <h3>{title}</h3>
      <p>{help}</p>
      <ul>{items.map((item, i) => <li key={i}>{item}</li>)}</ul>
    </div>
  );
}

function Checks({ run }: { run: RunDetail }) {
  const report = run.report;
  if (!report) return <p className="empty">No report was saved for this run.</p>;
  const unchecked = report.claims_to_verify === undefined;
  const over = report.page_limit && (report.main_text_ends_on_page ?? 0) > report.page_limit;
  return (
    <>
      {unchecked && (
        <div className="notice bad">
          <p>Compare every number and method detail with your own records.</p>
        </div>
      )}
      {over && <div className="notice bad"><p>Main text runs to page {report.main_text_ends_on_page}; the limit is {report.page_limit}.</p></div>}
      <Flags title="Check these against your records" help="The paper states them, but your notes do not." items={report.claims_to_verify} />
      <Flags title="Numbers not found in your notes" help="Some may be sums or differences of your results. Confirm each one."
        items={report.numbers_not_found_in_notes ?? report.table_numbers_not_found_in_log} />
      <Flags title="Removed from revisions" help="A revision tried to add these without support, so they were taken out."
        items={report.claims_removed_from_revisions} />
      <Flags title="Citations removed" help="They did not match any paper found by the literature search."
        items={report.citations_removed_as_unknown} />
      <Flags title="Warnings" help="Problems met while building the paper." items={report.warnings} />
      <Flags title="Asked for, not provided" help="The readiness check suggested these and they were left open, so the reviewer counted them as gaps."
        items={report.readiness?.gaps} />
      {run.usage && (
        <p className="aside-note">
          Model use: about {Math.round(run.usage.liveTokens / 1000).toLocaleString()}k tokens spent
          {run.usage.reusedTokens > 0 && `, and about ${Math.round(run.usage.reusedTokens / 1000).toLocaleString()}k reused from earlier answers instead of being asked again`}.
        </p>
      )}
    </>
  );
}

function Reviews({ run }: { run: RunDetail }) {
  if (!run.reviews.length) return <p className="empty">No review was saved for this run.</p>;
  return (
    <>
      <p className="aside-note">These are written by an AI reviewer. They do not predict acceptance.</p>
      {run.reviews.map((review) => (
        <article key={review.version} className="review">
          <header>
            <h3>{review.version === "v0" ? "First draft" : `Revision ${review.version.slice(1)}`}</h3>
            {review.overall !== null && <span className="overall">{review.overall} / 10</span>}
          </header>
          <dl className="scores">
            {review.scores.map((s) => (
              <div key={s.name}>
                <dt>{s.name}</dt>
                <dd>
                  <meter min={0} max={s.max} value={s.value}>{s.value} of {s.max}</meter>
                  <span>{s.value}/{s.max}</span>
                </dd>
              </div>
            ))}
          </dl>
          {review.evidenceGaps.length > 0 && (
            <p className="aside-note">Counted as gaps because you did not provide them: {review.evidenceGaps.join("; ")}.</p>
          )}
          {review.summary && <p>{review.summary}</p>}
          {([["Strengths", review.strengths], ["Weaknesses", review.weaknesses], ["Questions for you", review.questions]] as const)
            .map(([title, items]) => items.length > 0 && (
              <details key={title} open={title === "Weaknesses"}>
                <summary>{title} ({items.length})</summary>
                <ul>{items.map((item, i) => <li key={i}>{item}</li>)}</ul>
              </details>
            ))}
        </article>
      ))}
    </>
  );
}

function References({ run }: { run: RunDetail }) {
  if (!run.references.length) return <p className="empty">No references were collected.</p>;
  return (
    <div className="scroll">
      <table>
        <thead><tr><th>Title</th><th>Year</th><th>Venue</th><th>Cited by</th></tr></thead>
        <tbody>
          {run.references.map((r, i) => (
            <tr key={i}><td>{r.title}</td><td>{r.year}</td><td>{r.venue}</td><td>{r.citations?.toLocaleString()}</td></tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Outline({ run }: { run: RunDetail }) {
  if (!run.outline.length) return <p className="empty">No outline was saved.</p>;
  return (
    <ul className="outline">
      {run.outline.map((section, i) => (
        <li key={i}>
          <h3>{section.title}</h3>
          {section.points.length > 0 && <ul>{section.points.map((p, j) => <li key={j}>{p}</li>)}</ul>}
        </li>
      ))}
    </ul>
  );
}

