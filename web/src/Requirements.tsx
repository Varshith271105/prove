import { useState } from "react";
import type { RequirementItem, Requirements, RuleSource, RuleValue, RunDetail } from "../../shared/types.ts";
import { api, useApi } from "./lib.tsx";

const SETTING: Record<string, string> = {
  max_pages: "Page limit", min_pages: "Minimum pages", pages_counted: "Pages counted", paper: "Paper size", columns: "Columns",
  abstract_min_words: "Abstract, at least", abstract_max_words: "Abstract, at most", keywords_min: "Keywords, at least",
  keywords_max: "Keywords, at most", double_blind: "Double-blind", table_captions: "Table captions", figure_captions: "Figure captions",
  ai_disclosure: "AI-use statement", similarity_max: "Similarity, at most", citation_style: "Citation style",
  max_figures: "Figures, at most", max_tables: "Tables, at most", max_references: "References, at most",
  title_max_words: "Title, at most", statement: "Required declaration",
};
const UNIT: Record<string, string> = {
  max_pages: " pages", min_pages: " pages", abstract_min_words: " words", abstract_max_words: " words", similarity_max: "%",
  title_max_words: " words", keywords_min: "", keywords_max: "",
};
const STATEMENT: Record<string, string> = {
  funding: "Funding", competing_interests: "Competing interests", ethics_approval: "Ethics approval", consent: "Consent",
  data_availability: "Data availability", code_availability: "Code availability", author_contributions: "Author contributions",
};

function show(setting: string, value: RuleValue | null): string {
  if (value === null) return "not set";
  if (typeof value === "boolean") return value ? "required" : "not required";
  if (setting === "statement") return STATEMENT[String(value)] ?? String(value);
  if (setting === "pages_counted") return value === "main" ? "main text only" : "everything, references included";
  if (setting === "columns") return value === 1 ? "one" : "two";
  return `${value}${UNIT[setting] ?? ""}`;
}

const TAG: Record<RequirementItem["status"], string> = { confirmed: "same as built-in", adds: "added", stricter: "your stricter limit", conflict: "your call" };
const who = (origin: string) => (origin === "guidelines" ? "Venue guidelines" : "You");

export function RequirementsPanel({ run }: { run: RunDetail }) {
  const url = `/api/runs/${run.id}/requirements`;
  const { data, reload } = useApi<Requirements>(url);
  const [origin, setOrigin] = useState<"guidelines" | "author">("guidelines");
  const [link, setLink] = useState("");
  const [text, setText] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const [told, setTold] = useState("");
  if (!data) return null;
  if (!data.venue) return null;

  const send = async (init: RequestInit, path = url) => {
    setProblem("");
    setTold("");
    setBusy(true);
    try {
      await api<Requirements>(path, init);
      reload();
      return true;
    } catch (e) {
      setProblem((e as Error).message);
      return false;
    } finally {
      setBusy(false);
    }
  };
  const read = async () => {
    let init: RequestInit;
    if (file) {
      const form = new FormData();
      form.append("origin", origin);
      form.append("file", file);
      init = { method: "POST", body: form };
    } else {
      init = { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ origin, url: link.trim(), text: link.trim() ? "" : text }) };
    }
    if (await send(init)) {
      setLink(""); setText(""); setFile(null);
      setTold("Read. To apply these rules, measure Venue rules again.");
    }
  };
  const choose = (item: RequirementItem, value: RuleValue) =>
    send({ method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ fingerprint: item.fingerprint, value }) }, `${url}/choose`);

  const conflicts = data.items.filter((i) => i.status === "conflict");
  const others = data.items.filter((i) => i.status !== "conflict");
  const ready = Boolean(file || link.trim() || text.trim());

  return (
    <section className="score">
      <header><h3>The venue's own guidelines</h3></header>
      <p>
        Built-in rules cover the venue's template. Add the call for papers or the journal's author guidelines (a link, a PDF or pasted
        text), or your own requirements, and their rules are added to the check. A rule is kept only if the sentence that states it is
        in the source, so each one below shows its words.
      </p>
      <div className="req-form">
        <div className="segmented" role="radiogroup" aria-label="Whose rules">
          {(["guidelines", "author"] as const).map((o) => (
            <button key={o} type="button" role="radio" aria-checked={origin === o} className={origin === o ? "on" : ""} onClick={() => setOrigin(o)}>
              {o === "guidelines" ? "Venue guidelines" : "My own requirements"}
            </button>
          ))}
        </div>
        <label>
          <span>Web address</span>
          <input type="url" placeholder="https://…/submission-guidelines" value={link} disabled={busy || Boolean(file)}
            onChange={(e) => setLink(e.target.value)} />
        </label>
        <label>
          <span>or a PDF</span>
          <input type="file" accept="application/pdf,.pdf" disabled={busy} onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
        </label>
        <label>
          <span>or paste the text</span>
          <textarea rows={3} value={text} disabled={busy || Boolean(file) || Boolean(link.trim())}
            placeholder={origin === "guidelines" ? "Paste the formatting part of the guidelines" : "For example: keep the abstract under 180 words"}
            onChange={(e) => setText(e.target.value)} />
        </label>
        <button type="button" className="download primary" disabled={!ready || busy || data.reading} onClick={read}>
          {busy || data.reading ? "Reading the rules" : "Read the rules"}
        </button>
      </div>
      {(busy || data.reading) && <p role="status">Reading the rules and checking each against its source. This takes up to a minute.</p>}
      {problem && <div className="notice bad" role="alert"><p>{problem}</p></div>}
      {told && !problem && <p className="notice good" role="status">{told}</p>}

      {conflicts.length > 0 && (
        <>
          <h4>{conflicts.length} rule{conflicts.length > 1 ? "s" : ""} the sources disagree on</h4>
          <ul className="req-list">
            {conflicts.map((item) => <Conflict key={item.fingerprint} item={item} busy={busy} onChoose={(v) => choose(item, v)} />)}
          </ul>
        </>
      )}
      {others.length > 0 && (
        <details open={conflicts.length === 0}>
          <summary>{others.length} rule{others.length > 1 ? "s" : ""} found that agree with or add to the built-in ones</summary>
          <ul className="req-list">
            {others.map((item, i) => (
              <li key={i}>
                <div className="req-head">
                  <strong>{SETTING[item.setting] ?? item.setting}: {show(item.setting, item.chosen)}</strong>
                  <span className={`tag ${item.status === "confirmed" ? "low" : "medium"}`}>{TAG[item.status]}</span>
                </div>
                {item.status === "stricter" && item.profile !== null && <small>The venue allows {show(item.setting, item.profile)}; your tighter limit satisfies it too.</small>}
                {[...item.sources.filter((s) => s.value === item.chosen), ...item.sources].slice(0, 1).map((s, j) => (
                  <blockquote key={j}>{s.quote}<cite>{who(s.origin)}</cite></blockquote>
                ))}
              </li>
            ))}
          </ul>
        </details>
      )}
      {data.sources.length > 0 && (
        <details>
          <summary>{data.sources.length} source{data.sources.length > 1 ? "s" : ""} read</summary>
          <ul className="evidence">
            {data.sources.map((s) => <Source key={s.id} source={s} busy={busy} onRemove={() => send({ method: "DELETE" }, `${url}/${s.id}`)} />)}
          </ul>
        </details>
      )}
      <OwnVersions run={run} titles={data.own} onSaved={reload} />
    </section>
  );
}

function Conflict({ item, busy, onChoose }: { item: RequirementItem; busy: boolean; onChoose: (value: RuleValue) => void }) {
  const said = (value: RuleValue) => {
    const by: string[] = item.sources.filter((s) => s.value === value).map((s) => who(s.origin));
    if (item.profile === value) by.push("Built-in rules");
    return [...new Set(by)].join(", ");
  };
  return (
    <li className={item.resolved ? "" : "open"}>
      <div className="req-head">
        <strong>{SETTING[item.setting] ?? item.setting}</strong>
        {!item.resolved && <span className="tag medium">your call</span>}
      </div>
      <div className="segmented" role="radiogroup" aria-label={SETTING[item.setting] ?? item.setting}>
        {item.options.map((v) => (
          <button key={String(v)} type="button" role="radio" aria-checked={item.chosen === v} className={item.chosen === v ? "on" : ""}
            disabled={busy} onClick={() => onChoose(v)}>
            {show(item.setting, v)} <small>{said(v)}{v === item.value ? " · recommended" : ""}</small>
          </button>
        ))}
      </div>
      {item.sources.map((s, i) => <blockquote key={i}>{s.quote}<cite>{who(s.origin)}</cite></blockquote>)}
      {!item.resolved && <small>Until you choose, the check uses the recommended value: the venue's own guidelines decide what it accepts.</small>}
    </li>
  );
}

function Source({ source, busy, onRemove }: { source: RuleSource; busy: boolean; onRemove: () => void }) {
  return (
    <li>
      <div className="req-head">
        <span>{who(source.origin)}: {source.kind === "url" ? <a href={source.label} target="_blank" rel="noreferrer noopener">{source.label}</a> : source.label}</span>
        <button type="button" className="quiet" disabled={busy} onClick={onRemove}>Remove</button>
      </div>
      <small>
        {source.rules.length} rule{source.rules.length === 1 ? "" : "s"} kept
        {source.rules.length === 0 && ". The text states none of the rules this checker knows. A page that loads its content with scripts can look empty: try a PDF or paste the text"}
        {source.dropped.length > 0 && `, ${source.dropped.length} left out because they could not be traced to the text`}.
      </small>
      {source.dropped.length > 0 && (
        <details>
          <summary>Left out</summary>
          {source.dropped.map((d, i) => <small key={i}>{SETTING[d.setting] ?? d.setting}: {d.why}{d.quote ? ` (“${d.quote}”)` : ""}</small>)}
        </details>
      )}
    </li>
  );
}

function OwnVersions({ run, titles, onSaved }: { run: RunDetail; titles: string[]; onSaved: () => void }) {
  const [draft, setDraft] = useState<string | null>(null);
  const [problem, setProblem] = useState("");
  const value = draft ?? titles.join("\n");
  const save = async () => {
    setProblem("");
    try {
      await api(`/api/runs/${run.id}/own-versions`, {
        method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ titles: value.split("\n") }),
      });
      setDraft(null);
      onSaved();
    } catch (e) {
      setProblem((e as Error).message);
    }
  };
  return (
    <details className="own">
      <summary>Your earlier versions of this paper{titles.length ? ` (${titles.length})` : ""}</summary>
      <p className="aside-note">
        A copy with this paper's title is already left out of the overlap and prior-work checks. If you posted an earlier version under
        another title (a preprint, a workshop version), list it here, one title per line. List only versions of this same paper: venues
        count reuse of your other published papers as overlap.
      </p>
      <textarea rows={2} value={value} onChange={(e) => setDraft(e.target.value)} aria-label="Titles of your earlier versions" />
      <div className="move-row">
        <button type="button" className="quiet" disabled={draft === null} onClick={save}>Save</button>
        {draft === null && titles.length > 0 && <small>Measure the overlap and prior work again to apply it.</small>}
      </div>
      {problem && <div className="notice bad" role="alert"><p>{problem}</p></div>}
    </details>
  );
}
