import { CountUp } from "./motion.tsx";
import type { ReactNode } from "react";
import { useState } from "react";
import type { JournalResult, LanguageCheck, AiSignal, DeskCheck, LabState, MoveState, Novelty, Overlap, RunDetail, ReviewPoint, SourceVerdict, TemplateCheck, VenueReview } from "../../shared/types.ts";
import { api, Failure, Link, Skeleton, useApi } from "./lib.tsx";
import { RequirementsPanel } from "./Requirements.tsx";

const DETECTOR: Record<string, string> = {
  binoculars: "Binoculars method", fast_detectgpt: "Fast-DetectGPT method", desklib: "desklib v1.01", roberta: "OpenAI RoBERTa (2019)",
  combined: "Combined detector (writing habits and local models)", style: "Writing habits",
};
const REVIEWER: Record<string, string> = { methods: "methods", novelty: "novelty", reader: "applied" };
const STEP: Record<string, string> = {
  ai_signal: "Scoring each passage with the AI detectors", overlap: "Looking up every sentence in published papers",
  novelty: "Finding the closest prior work", review: "Three reviewers are reading the paper",
  template: "Checking the paper against the venue's rules",
  language: "Checking grammar, punctuation and style",
};

export function Scores({ run }: { run: RunDetail }) {
  const url = `/api/runs/${run.id}/lab`;
  const [watch, setWatch] = useState(true);
  const { data, error, reload } = useApi<LabState>(run.hasPdf ? url : null, watch ? 4000 : 0);
  const [problem, setProblem] = useState("");
  if (!run.hasPdf) return <p className="empty">Scores can be measured once the paper is finished.</p>;
  if (error && !data) return <Failure message={error} retry={reload} />;
  if (!data) return <Skeleton lines={6} />;
  if (watch !== (data.running || data.busy)) setWatch(data.running || data.busy);

  const { report } = data;
  const measure = async (only?: string) => {
    setProblem("");
    try {
      await api(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(only ? { only: [only] } : {}) });
      setWatch(true);
      reload();
    } catch (e) {
      setProblem((e as Error).message);
    }
  };
  const current = /^Measuring: (\w+)/.exec(data.step ?? "")?.[1];
  const none = !Object.keys(report).length;
  const block = (name: keyof LabState["report"], title: string, body: ReactNode) => {
    const item = report[name];
    return (
      <section className="score">
        <header>
          <h3>{title}</h3>
          <button type="button" className="quiet" disabled={data.running || data.busy} onClick={() => measure(name)}>{item ? "Measure again" : "Measure"}</button>
        </header>
        {!item ? <p className="aside-note">Not measured yet.</p>
          : !item.ok ? <div className="notice bad"><p>Could not be measured: {item.error}</p></div>
          : <>
              {item.version !== data.version && <div className="notice old"><p>The paper changed after this was measured.</p></div>}
              {body}
            </>}
      </section>
    );
  };

  return (
    <>
      <div className="score-bar">
        <p role="status">
          {data.running ? `${STEP[current ?? ""] ?? data.step?.trim() ?? "Measuring"}…`
            : data.busy ? "This paper is being revised or moved. Measure it when that finishes."
            : none ? "Measure the paper before you submit it. It takes several minutes and changes nothing." : ""}
        </p>
        <button type="button" className="download primary" disabled={data.running || data.busy} onClick={() => measure()}>
          {data.running ? "Measuring" : none ? "Measure this paper" : "Measure everything again"}
        </button>
      </div>
      {(problem || data.failure) && <div className="notice bad" role="alert"><p>{problem || `Measuring stopped: ${data.failure}`}</p></div>}
      {block("template", "Venue rules", report.template?.ok && <Rules data={report.template} />)}
      <RequirementsPanel run={run} />
      <Journals run={run} />
      <Move run={run} />
      {block("ai_signal", "AI signal", report.ai_signal?.ok && <Signal data={report.ai_signal} />)}
      {block("overlap", "Text overlap", report.overlap?.ok && <Shared data={report.overlap} />)}
      {block("novelty", "Closest prior work", report.novelty?.ok && <Closest data={report.novelty} />)}
      {block("review", "Venue review", report.review?.ok && <Review data={report.review} />)}
      {block("language", "Language", report.language?.ok && <Language data={report.language} />)}
    </>
  );
}

function Headline({ value, children }: { value: string; children: ReactNode }) {
  // Numbers count up once when they arrive; anything else is shown as it is.
  const m = /^(\d+(?:\.(\d+))?)(%?)$/.exec(value);
  const shown = m ? <CountUp value={Number(m[1])} decimals={m[2]?.length ?? 0} suffix={m[3]} /> : value;
  return <div className="headline"><strong aria-label={value}>{shown}</strong><p>{children}</p></div>;
}

function Signal({ data }: { data: AiSignal }) {
  const flagged = data.passages.filter((p) => p.flagged);
  const b = data.baseline as AiSignal["baseline"] & { humanised?: number };
  const uncertain = (data as AiSignal & { uncertain_share?: number }).uncertain_share ?? 0;
  const blind = (b.from_notes ?? 0) < 80;
  return (
    <>
      <Headline value={`${data.flagged_share}%`}>
        of the text looks more machine-written than 95% of human papers do{data.votes_needed > 1 ? `, by at least ${data.votes_needed} detectors` : ""}.
      </Headline>
      <p>
        On test papers this check flagged {b.human}% of human writing, {b.generic}% of AI text written from a short summary
        {b.from_notes !== undefined && <> and {b.from_notes}% of AI text written from detailed notes, which is how Prove writes</>}
        {b.humanised !== undefined && <> ({b.humanised}% after Prove's humaniser)</>}.
        {uncertain > 0 && <> Another {uncertain}% is too short or too close to the line to call either way, and is not counted as AI.</>}
        {blind && <strong> A low score therefore does not mean other detectors will see this paper as human.</strong>}
      </p>
      <dl className="facts">
        {Object.entries(data.by_detector).map(([name, share]) => <div key={name}><dt>{DETECTOR[name] ?? name}</dt><dd>{share}%</dd></div>)}
      </dl>
      {flagged.length > 0 && (
        <details>
          <summary>{flagged.length} flagged passage{flagged.length > 1 ? "s" : ""}</summary>
          <ul className="evidence">{flagged.map((p, i) => <li key={i}>{p.text}</li>)}</ul>
        </details>
      )}
      <p className="aside-note">Not measured: {data.not_measured.join(", ")}. They use other models and can disagree with this result.</p>
    </>
  );
}

// Added by the whole-paper paraphrase check (overlap instrument 3): a "same idea" verdict, what each verdict rests on, and
// what the claim-based search covered. Older measurements lack them.
type Verdict = Omit<SourceVerdict, "verdict"> & { verdict: SourceVerdict["verdict"] | "same idea"; basis?: string; reason?: string };
type WholePaper = { candidates: number; opened: number; asked: number; failed: number };

function Shared({ data }: { data: Overlap }) {
  const c = data.coverage;
  const whole = (c as { whole_paper?: WholePaper | null }).whole_paper;
  const sources = data.sources as Verdict[] | undefined;
  return (
    <>
      <Headline value={`${data.score}%`}>
        of the words sit in a run of 8 or more words that also appears in a published paper.
        {data.largest_source && ` Largest single source: ${data.largest_source.share}%.`}
      </Headline>
      {data.inconclusive && (
        <div className="notice bad" role="alert">
          <p>Most lookups were refused by the search services this time, so this check has not shown the paper is clean. Measure again later.</p>
        </div>
      )}
      {data.text_match_percent !== undefined && (
        <p className="lead">
          {data.text_match_percent}% of the words are in sentences that match a source judged copied or paraphrased
          {data.sources?.length ? "" : "; no source reached that level"}.
        </p>
      )}
      {sources && sources.filter((v) => v.verdict !== "one sentence").map((v) => (
        <details key={v.source} className="source-verdict" open>
          <summary>
            <span className="tag high">{v.verdict}</span> {v.source}
            {v.verdict === "same idea" ? ": no matching sentences. This rests on a model's judgement that the core idea is the same; check it yourself."
              : `: ${v.copied} copied and ${v.reworded} reworded sentence${v.copied + v.reworded === 1 ? "" : "s"}`}
            {v.verdict !== "same idea" && (v.full_text ? " (compared with its full text)" : " (compared with snippets only)")}
          </summary>
          {v.basis && v.verdict !== "same idea" && <p className="aside-note">Basis: {v.basis}.</p>}
          {v.reason && <p className="aside-note">{v.reason}</p>}
          <ul className="evidence">
            {v.evidence.map((e, i) => (
              <li key={i}>{e.ours}<small>{e.kind === "copied" ? "Copied" : "Reworded"} ({Math.round(e.score * 100)}%): {e.theirs}</small></li>
            ))}
          </ul>
          {v.also_found_at.length > 0 && <p className="aside-note">Also found at: {v.also_found_at.join("; ")}</p>}
        </details>
      ))}
      {data.matches.length > 0 && (
        <details open>
          <summary>{data.matches.length} matching place{data.matches.length > 1 ? "s" : ""}</summary>
          <ul className="evidence">{data.matches.map((m, i) => <li key={i}>{m.sentence}<small>Shares {m.words} words with “{m.source}”: {m.shared}</small></li>)}</ul>
        </details>
      )}
      {data.reworded.length > 0 && (
        <details>
          <summary>{data.reworded.length} sentence{data.reworded.length > 1 ? "s" : ""} close to a published one (not counted in the score)</summary>
          <ul className="evidence">{data.reworded.map((r, i) => <li key={i}>{r.sentence}<small>“{r.source}”: {r.theirs}</small></li>)}</ul>
        </details>
      )}
      <p className="aside-note">
        In a test, {data.traced_in_test}% of single sentences copied from published papers were traced, so the true figure can be higher.
        {c.exact < c.sentences / 2 && ` Only ${c.exact} sentences got an exact-phrase search because the free daily limit ran out; measure again tomorrow.`}
        {" "}Looked up {c.looked_up} of {c.sentences} sentences{c.failed ? ` (${c.failed} lookups failed)` : ""} and read {c.cited_full_text} of {c.cited} cited papers in full.
        {c.full_texts_opened ? ` Opened ${c.full_texts_opened} source${c.full_texts_opened === 1 ? "" : "s"} in full to compare every sentence.` : ""}
        {whole && ` Searched for the papers it may be reworded from by its claims: ${whole.candidates} candidates, ${whole.opened} read in full and compared by meaning${whole.failed ? ` (${whole.failed} of ${whole.asked} searches failed)` : ""}.`}
        {c.also_searched && Object.keys(c.also_searched).length > 0 && ` Exact phrases were also searched in ${Object.entries(c.also_searched).map(([k, n]) => `${k} (${n})`).join(" and ")}.`}
        Not searched: {data.not_searched.join(", ")}.
      </p>
      <OwnSkipped items={data.skipped_own} />
    </>
  );
}

function OwnSkipped({ items }: { items?: { source: string; why: string }[] }) {
  if (!items?.length) return null;
  return (
    <p className="aside-note">
      Left out as your own: {items.map((i) => `“${i.source}” (${i.why})`).join("; ")}.
    </p>
  );
}

function Closest({ data }: { data: Novelty }) {
  return (
    <>
      {data.strongest_angle && <p className="lead">{data.strongest_angle}</p>}
      {data.claims_at_risk.length > 0 && (
        <>
          <h4>Claims a reviewer could say are already done</h4>
          <ul className="evidence">{data.claims_at_risk.map((c, i) => <li key={i}>{c}</li>)}</ul>
        </>
      )}
      <details open>
        <summary>{data.works.length} closest papers of {data.coverage.papers_considered} found</summary>
        <ul className="evidence">
          {data.works.map((w) => (
            <li key={w.title}>
              <strong>{w.title}</strong> {w.year && `(${w.year})`} <span className={`tag ${w.threat}`}>{w.threat === "unrated" ? "not rated" : `${w.threat} overlap`}</span>
              {!w.cited && <span className="tag">not cited</span>}
              {w.shared && <small>Same: {w.shared}</small>}
              {w.different && <small>Different here: {w.different}</small>}
            </li>
          ))}
        </ul>
      </details>
      <p className="aside-note">Based on titles and abstracts. A close paper described in other words can be missed.</p>
      <OwnSkipped items={data.skipped_own} />
    </>
  );
}

function Review({ data }: { data: VenueReview }) {
  const major = data.weaknesses.filter((w) => w.severity === "major").length;
  const b = data.benchmark;
  return (
    <>
      <Headline value={String(major)}>major weakness{major === 1 ? "" : "es"} to fix before submitting. Reviewed for {data.venue}.</Headline>
      {b && (
        <p>
          On {b.papers} papers with public reviews, this reviewer raised {Math.round(b.points_covered * 100)}% of the points real reviewers made; one
          real reviewer raised {Math.round(b.human_points_covered * 100)}% of the others’ points.{" "}
          {b.accept_vs_reject
            ? `On development papers its calibrated chance ranked an accepted paper above a rejected one ${Math.round(b.accept_vs_reject * 100)}% of the time; this is not yet confirmed on held-out papers, so treat the numbers as a rough guide and act on the criticism.`
            : "Its ratings did not predict which papers were accepted, so use the criticism and not the numbers."}
        </p>
      )}
      <dl className="facts">
        <div><dt>rating (not a prediction)</dt><dd>{data.rating} / {data.scale[1]}{data.meta?.recommendation ? `, ${data.meta.recommendation}` : ""}</dd></div>
        {data.spread && <div><dt>reviewers ranged</dt><dd>{data.spread.low} to {data.spread.high} ({data.spread.agreement})</dd></div>}
        {Object.entries(data.criteria).map(([name, c]) => <div key={name}><dt>{name}</dt><dd>{c.mean} / {c.high}</dd></div>)}
      </dl>
      {data.meta?.summary && (
        <div className="meta-review">
          <h4>The editor's summary</h4>
          <p>{data.meta.summary}</p>
        </div>
      )}
      {data.meta && data.meta.plan.length > 0 && (
        <>
          <h4>Revision plan</h4>
          <ol className="plan-list">
            {data.meta.plan.map((item, i) => (
              <li key={i}>
                <span className={`tag ${item.priority === "must" ? "high" : ""}`}>{item.priority}</span>{" "}
                {item.section && <strong>{item.section}: </strong>}{item.action}
                <small>Answers: {item.answers.join("; ")}</small>
              </li>
            ))}
          </ol>
        </>
      )}
      {Object.values(data.criteria).some((c) => c.why?.length) && (
        <details>
          <summary>Why each score</summary>
          <dl className="why-scores">
            {Object.entries(data.criteria).map(([name, c]) => (
              <div key={name}>
                <dt>{name}: {c.scores?.join(", ") ?? c.mean} of {c.high}</dt>
                {(c.why ?? []).map((w, i) => <dd key={i}>{w}</dd>)}
              </div>
            ))}
          </dl>
        </details>
      )}
      {data.reviewers && (
        <p className="aside-note">
          Panel: {data.reviewers.map((r) => `Reviewer ${r.letter} (${REVIEWER[r.focus] ?? r.focus}${r.model && r.model !== "cache" ? `, ${r.model}` : ""}) gave ${r.rating}`).join("; ")}.
          {data.cross_reviewed && " Each reviewer then checked the others’ points without knowing who raised them."}
        </p>
      )}
      {data.panel_note && <p className="aside-note">{data.panel_note}</p>}
      <h4>{data.cross_reviewed ? "Weaknesses, most confirmed first" : "Weaknesses, most shared first"}</h4>
      <Points items={data.weaknesses} />
      {data.disputed && data.disputed.length > 0 && (
        <details>
          <summary>{data.disputed.length} point{data.disputed.length === 1 ? "" : "s"} the other reviewers rejected</summary>
          <Points items={data.disputed} />
        </details>
      )}
      <p className="aside-note">{data.form_source}</p>
    </>
  );
}

function Points({ items }: { items: ReviewPoint[] }) {
  return (
    <ul className="evidence">
      {items.map((w, i) => (
        <li key={i}>
          <span className={`tag ${w.severity === "major" ? "high" : ""}`}>{w.severity}</span>
          {w.category && <span className="tag">{w.category}</span>} {w.section && <strong>{w.section}: </strong>}{w.point}
          {w.quote && <small>In the paper: “{w.quote}”</small>}
          {w.fix && <small>To fix: {w.fix}</small>}
          <small>Raised by: {w.by.map((b) => REVIEWER[b] ?? b).join(", ")}</small>
          {w.votes && w.confirmed !== undefined && (
            <small>
              Panel: {w.confirmed} confirmed, {w.rejected} rejected
              {Object.entries(w.votes).filter(([, v]) => v.vote === "reject").map(([letter, v]) => `. Reviewer ${letter}: ${v.why}`).join("")}
            </small>
          )}
        </li>
      ))}
    </ul>
  );
}

const FIXER: Record<DeskCheck["fix"], string> = { auto: "fixed automatically", agent: "a model can fix it", author: "only you can fix it" };

function Rules({ data }: { data: TemplateCheck }) {
  if (!data.venue) return <p>{data.note}</p>;
  const failed = data.checks.filter((c) => c.status === "fail");
  const unknown = data.checks.filter((c) => c.status === "unknown");
  const ordered = [...failed.filter((c) => c.severity === "blocker"), ...failed.filter((c) => c.severity === "warning"), ...unknown];
  return (
    <>
      <Headline value={`${data.blockers}`}>
        {data.blockers === 1 ? "problem" : "problems"} an editor could reject the paper for before review, under {data.venue_name}'s rules
        {data.warnings ? `, and ${data.warnings} that reviewers may notice` : ""}. {data.passed} of {data.checks.length} checks pass
        {data.pages && `; the PDF has ${data.pages.total} pages`}.
      </Headline>
      {ordered.length > 0 && (
        <ul className="desk">
          {ordered.map((c) => (
            <li key={c.id} className={c.status === "unknown" ? "unknown" : c.severity}>
              <span className="tag">{c.status === "unknown" ? "not checked" : c.severity === "blocker" ? "must fix" : "should fix"}</span>
              <div>
                <strong>{c.rule}</strong>
                {c.detail && <p>{c.detail}</p>}
                {c.where.length > 0 && <ul className="evidence">{c.where.map((w, i) => <li key={i}>{w}</li>)}</ul>}
                {c.status === "fail" && <small>{FIXER[c.fix]}{c.fix !== "author" ? " from the Revise tab" : ""}</small>}
              </div>
            </li>
          ))}
        </ul>
      )}
      <p className="aside-note">Rules from {data.rules_source}{data.layers?.includes("guidelines") ? ", with the venue's guidelines you added" : ""}{data.layers?.includes("author") ? " and your own requirements" : ""}. Checked on the compiled PDF and its LaTeX log. The venue's own checks (for example IEEE PDF eXpress or iThenticate) are not run here.</p>
    </>
  );
}

function Move({ run }: { run: RunDetail }) {
  const url = `/api/runs/${run.id}/move`;
  const [watch, setWatch] = useState(false);
  const { data, reload } = useApi<MoveState>(url, watch ? 3000 : 0);
  const [venue, setVenue] = useState("");
  const [problem, setProblem] = useState("");
  if (!data) return null;
  // keep asking while another job holds the lab too, or its "busy" message would never clear
  if (watch !== (data.running || data.busy)) setWatch(data.running || data.busy);
  const choices = data.venues.filter((v) => v.id !== data.current);
  const go = async () => {
    setProblem("");
    try {
      await api(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ venue }) });
      setWatch(true);
      reload();
    } catch (e) {
      setProblem((e as Error).message);
    }
  };
  return (
    <section className="score">
      <header><h3>Move to another venue</h3></header>
      <p>
        Lays the same paper out in another venue's template as a new paper: its class, author block, reference style, columns and
        page limit. Then the template checker fixes what it can, and lists the rest for you. This paper is not changed.
      </p>
      <div className="move-row">
        <label>
          <span className="sr">Venue</span>
          <select value={venue} onChange={(e) => setVenue(e.target.value)} disabled={data.running || data.busy}>
            <option value="">Choose a venue</option>
            {choices.map((v) => <option key={v.id} value={v.id}>{v.name}</option>)}
          </select>
        </label>
        <button type="button" className="download primary" disabled={!venue || data.running || data.busy} onClick={go}>
          {data.running ? "Moving" : "Move"}
        </button>
      </div>
      {data.running && <p role="status">{data.step?.trim()}…</p>}
      {data.busy && !data.running && <p role="status">This paper is being measured or revised. Move it when that finishes.</p>}
      {(problem || data.failure) && <div className="notice bad" role="alert"><p>{problem || data.failure}</p></div>}
      {data.moved && !data.running && <p className="notice good">The new paper is ready: <Link to={`/papers/${data.moved}`}>open it</Link>.</p>}
    </section>
  );
}

/** Where to submit: journals across publishers that publish close work, found only when asked (it uses OpenAlex quota). */
function Journals({ run }: { run: RunDetail }) {
  const [data, setData] = useState<JournalResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const [openOnly, setOpenOnly] = useState(false);
  const [maxApc, setMaxApc] = useState("");
  const find = async () => {
    setBusy(true);
    setProblem("");
    try {
      const query = new URLSearchParams({ ...(openOnly ? { oa: "1" } : {}), ...(maxApc ? { maxApc } : {}) });
      setData(await api<JournalResult>(`/api/runs/${run.id}/journals?${query}`));
    } catch (e) {
      setProblem((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <section className="score">
      <header><h3>Where to submit</h3></header>
      <p>
        Journals from every publisher that publish the work closest to this paper, with open access, APC, h-index and mean
        citations per article over two years. Publishers' own finders show only their own journals.
      </p>
      <div className="move-row">
        <label className="check"><input type="checkbox" checked={openOnly} onChange={(e) => setOpenOnly(e.target.checked)} /><span>Open access only</span></label>
        <label className="field">Highest APC (USD)<input type="number" min={0} value={maxApc} placeholder="Any" onChange={(e) => setMaxApc(e.target.value)} /></label>
        <button type="button" className="download primary" disabled={busy} onClick={find}>{busy ? "Searching" : "Suggest journals"}</button>
      </div>
      {problem && <div className="notice bad" role="alert"><p>{problem}</p></div>}
      {data && (
        <>
          {data.journals.length === 0 ? <p className="empty">{data.note}</p> : (
            <ol className="journal-list">
              {data.journals.map((j) => (
                <li key={j.name}>
                  <strong>{j.homepage ? <a href={j.homepage} target="_blank" rel="noreferrer">{j.name}</a> : j.name}</strong>
                  {j.publisher && <span> ({j.publisher})</span>}
                  <small>
                    Fit {j.fit}%, {j.open_access ? "open access" : "subscription"}
                    {j.apc_usd != null && `, APC $${j.apc_usd.toLocaleString()}`}
                    {j.h_index != null && `, h-index ${j.h_index}`}
                    {j.mean_citations_2y ? `, ${j.mean_citations_2y} citations per article (2 years)` : ""}
                  </small>
                  <small>Close work it published: {j.examples.map((e) => `"${e.title}" (${e.year ?? "?"})`).join("; ")}</small>
                  {j.template && <small>A template for this publisher is built in: choose it in Move to another venue.</small>}
                </li>
              ))}
            </ol>
          )}
          <p className="aside-note">{data.note} Searched {data.considered} close recent articles.</p>
        </>
      )}
    </section>
  );
}

function Language({ data }: { data: LanguageCheck }) {
  return (
    <>
      <Headline value={String(data.count)}>
        grammar, punctuation, spelling and style issues ({data.per_1000_words} per 1,000 words). Technical terms the paper uses
        repeatedly, acronyms and LaTeX are not counted.
      </Headline>
      {Object.keys(data.by_category).length > 0 && (
        <p className="aside-note">{Object.entries(data.by_category).map(([k, n]) => `${k}: ${n}`).join(" · ")}</p>
      )}
      {data.issues.length > 0 && (
        <details>
          <summary>The issues, with suggestions</summary>
          <ul className="evidence">
            {data.issues.slice(0, 80).map((i, n) => (
              <li key={n}>{i.message}<small>“…{i.context}…”{i.suggestions.length ? ` Suggested: ${i.suggestions.join(", ")}` : ""}</small></li>
            ))}
          </ul>
        </details>
      )}
      <p className="aside-note">Checked by LanguageTool's free service; nothing in the paper is changed.</p>
    </>
  );
}
