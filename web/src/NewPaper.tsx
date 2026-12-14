import { FileUp, ImagePlus, Table2, Trash2 } from "lucide-react";
import { useState, type DragEvent, type FormEvent } from "react";
import type { IntakeReply, Venue } from "../../shared/types.ts";
import { ImportPaper } from "./Import.tsx";
import { hasModelKey } from "./keys.ts";
import { api, Capsule, Failure, navigate, Skeleton, useApi } from "./lib.tsx";

interface Figure { file: File; caption: string }
const DATA = /\.(csv|tsv|xlsx|json|parquet)$/i;
const IMAGE = /\.(png|jpe?g)$/i;
const TEXT = /\.(md|markdown|txt|tex)$/i;
const DOCUMENT = /\.(docx|pdf|pptx)$/i;
const NOTES_ACCEPT = ".md,.txt,.tex,.docx,.pdf,.pptx,.csv,.tsv,.xlsx,.json,.parquet,.png,.jpg,.jpeg";

/** Where each dropped file goes: text into the notes, data to the analysis, pictures to the figures. */
interface Routes {
  addData: (files: File[]) => void;
  addFigures: (files: File[], captions?: Record<string, string>) => void;
  vision: boolean;
  onNotes: (notes: string[]) => void;
}

const fromBase64 = (name: string, data: string) => {
  const bytes = Uint8Array.from(atob(data), (c) => c.charCodeAt(0));
  return new File([bytes], name, { type: /\.png$/i.test(name) ? "image/png" : "image/jpeg" });
};

// text typed here survives moving to another page of the app
const draft = { idea: "", log: "", venue: "", example: false };

const dropped = (event: DragEvent) => {
  event.preventDefault();
  return [...event.dataTransfer.files];
};

function Notes({ name, label, help, value, onChange, routes }: {
  name: string; label: string; help: string; value: string; onChange: (value: string) => void; routes: Routes;
}) {
  const [reading, setReading] = useState("");
  const [problem, setProblem] = useState("");
  const read = async (files: File[]) => {
    if (!files.length) return;
    setProblem("");
    routes.addData(files.filter((f) => DATA.test(f.name)));
    routes.addFigures(files.filter((f) => IMAGE.test(f.name)));
    let text = value.trim();
    const failed: string[] = [];
    for (const file of files) {
      if (TEXT.test(file.name)) {
        text = [text, `## From ${file.name}\n\n${(await file.text()).trim()}`].filter(Boolean).join("\n\n");
      } else if (DOCUMENT.test(file.name)) {
        setReading(file.name);
        try {
          const body = new FormData();
          body.set("vision", String(routes.vision));
          body.set("file", file);
          const found = await api<IntakeReply>("/api/intake", { method: "POST", body });
          text = [text, found.text.trim()].filter(Boolean).join("\n\n");
          routes.addFigures(found.images.map((i) => fromBase64(i.name, i.data)),
            Object.fromEntries(found.images.map((i) => [i.name, i.caption])));
          if (found.notes.length) routes.onNotes(found.notes);
        } catch (error) {
          failed.push((error as Error).message);
        }
        onChange(text); // each document shows as soon as it is read
      } else if (!DATA.test(file.name) && !IMAGE.test(file.name)) {
        failed.push(`${file.name}: add Word, PDF, PowerPoint, text, data files or images.`);
      }
    }
    setReading("");
    onChange(text);
    if (failed.length) setProblem(failed.join(" "));
  };
  return (
    <div className="notes" onDragOver={(e) => e.preventDefault()} onDrop={(e) => void read(dropped(e))}>
      <div className="field-head">
        <label htmlFor={name}>{label}</label>
        <label className="attach">
          <FileUp size={16} aria-hidden />{reading ? "Reading…" : "Add files"}
          <input type="file" accept={NOTES_ACCEPT} multiple className="sr" disabled={Boolean(reading)}
            onChange={(e) => { void read([...(e.target.files ?? [])]); e.target.value = ""; }} />
        </label>
      </div>
      <p className="help" id={`${name}-help`}>{help}</p>
      {reading && <p role="status" className="help">Reading {reading}. A long PDF can take a minute.</p>}
      {problem && <Failure message={problem} />}
      <textarea id={name} aria-describedby={`${name}-help`} value={value} onChange={(e) => onChange(e.target.value)} rows={12} />
    </div>
  );
}

export function NewPaper() {
  const venues = useApi<Venue[]>("/api/venues");
  const [idea, setIdea] = useState(draft.idea);
  const [log, setLog] = useState(draft.log);
  const [venue, setVenue] = useState(draft.venue);
  const [example, setExample] = useState(draft.example);
  const [figures, setFigures] = useState<Figure[]>([]);
  const [data, setData] = useState<File[]>([]);
  const [template, setTemplate] = useState<File | null>(null);
  const [problem, setProblem] = useState("");
  const [sending, setSending] = useState(false);
  const [importing, setImporting] = useState(false);
  Object.assign(draft, { idea, log, venue, example });
  const chosen = venue || venues.data?.[0]?.id || "";

  const loadExample = async () => {
    if ((idea.trim() || log.trim()) && !window.confirm("Replace what you have typed with the example?")) return;
    setProblem("");
    try {
      const data = await api<{ idea: string; log: string }>("/api/example");
      setIdea(data.idea);
      setLog(data.log);
      setExample(true);
      if (venues.data?.some((v) => v.id === "cvpr2025")) setVenue("cvpr2025");
    } catch (error) {
      setProblem((error as Error).message);
    }
  };

  const addData = (files: File[]) =>
    setData((old) => [...old, ...files.filter((f) => DATA.test(f.name) && !old.some((o) => o.name === f.name))].slice(0, 10));

  const addFigures = (files: File[], captions: Record<string, string> = {}) =>
    setFigures((old) => [
      ...old,
      ...files.filter((f) => /\.(png|jpe?g|pdf)$/i.test(f.name) && !old.some((o) => o.file.name === f.name))
        .map((file) => ({ file, caption: captions[file.name] ?? "" })),
    ]);
  const [vision, setVision] = useState(true);
  const [readNotes, setReadNotes] = useState<string[]>([]);
  const routes: Routes = { addData, addFigures, vision, onNotes: (n) => setReadNotes((old) => [...old, ...n]) };

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setProblem("");
    setSending(true);
    const form = new FormData(event.currentTarget);
    const body = new FormData();
    const safe = (name: string) => name.replace(/[^\w.-]/g, "_").replace(/^\.+/, "");
    body.set("idea", idea);
    body.set("log", log);
    body.set("venue", chosen);
    for (const name of ["cutoff", "pageLimit", "email", "model"]) body.set(name, String(form.get(name) ?? ""));
    body.set("depth", String(form.get("depth") ?? "fast"));
    body.set("plotting", String(form.has("plotting")));
    body.set("exampleFigures", String(example && !figures.length));
    body.set("captions", JSON.stringify(Object.fromEntries(figures.map((f) => [safe(f.file.name), f.caption]))));
    for (const figure of figures) body.append("figures", figure.file);
    for (const file of data) body.append("data", file);
    if (chosen === "custom" && template) body.set("template", template);
    try {
      const { id } = await api<{ id: string }>("/api/runs", { method: "POST", body });
      Object.assign(draft, { idea: "", log: "", venue: "", example: false });
      navigate(`/papers/${id}`);
    } catch (error) {
      setProblem((error as Error).message);
      setSending(false);
    }
  };

  const month = new Date().toISOString().slice(0, 7);
  const subscription = useApi<{ providers: { status: string }[] }>("/api/connect", 0);

  return (
    <>
      <header className="paper-head">
        <div>
          <h1>New paper</h1>
          <p><span>Rough notes are fine. Everything the paper claims should be somewhere in them.</span></p>
        </div>
        <div className="head-actions">
          <button type="button" className="quiet" onClick={() => setImporting(true)} aria-expanded={importing}>Import a paper you have</button>
          <button type="button" className="quiet" onClick={loadExample}>Fill with an example</button>
        </div>
      </header>
      {!hasModelKey() && !subscription.data?.providers.some((p) => p.status === "connected") && (
        <p className="notice bad">
          <span><strong>Add your API key first.</strong> Prove writes with your own key, saved only in this browser.</span>
          <a className="btn primary" href="/settings" onClick={(e) => { e.preventDefault(); navigate("/settings"); }}>Open Settings</a>
        </p>
      )}
      {importing && <ImportPaper onClose={() => setImporting(false)} />}
      <form className="new" onSubmit={submit}>
        <fieldset>
          <legend>Your research</legend>
          <div className="two">
            <Notes name="idea" label="Idea and method" value={idea} onChange={setIdea} routes={routes}
              help="The problem, what you did, and why it should work. Drop Word, PDF or PowerPoint files here too." />
            <Notes name="log" label="Experiments and results" value={log} onChange={setLog} routes={routes}
              help={data.length ? "Setup, datasets, baselines and metrics. The numbers can come from your data files below." : "Setup, datasets, baselines, metrics, tables. Reports, slides and spreadsheets can be dropped here."} />
          </div>
          <p className="help">
            Documents are read, never rewritten: text, tables, the numbers behind PowerPoint charts and speaker notes go into
            the notes under the file's name; their pictures go to Figures; spreadsheets go to Data files.
          </p>
          <label className="check">
            <input type="checkbox" checked={vision} onChange={(e) => setVision(e.target.checked)} />
            <span>Read equations, tables and scanned pages in PDFs from the page image
              <small>A model reads them, and a reading is kept only if it matches the PDF's own text.</small></span>
          </label>
          {readNotes.length > 0 && (
            <div className="notice old" role="status">
              <p>Check these in what was read:</p>
              <ul className="import-notes">{readNotes.map((n, i) => <li key={i}>{n}</li>)}</ul>
            </div>
          )}
        </fieldset>

        <fieldset onDragOver={(e) => e.preventDefault()} onDrop={(e) => addFigures(dropped(e))}>
          <legend>Figures</legend>
          <label className="dropzone">
            <ImagePlus size={22} aria-hidden />
            <span>Drop PNG, JPG or PDF figures here, or choose files</span>
            <input type="file" accept=".png,.jpg,.jpeg,.pdf" multiple className="sr"
              onChange={(e) => { addFigures([...(e.target.files ?? [])]); e.target.value = ""; }} />
          </label>
          {example && !figures.length && <p className="help">The example's architecture figure will be included.</p>}
          {figures.length > 0 && (
            <ul className="figure-list">
              {figures.map((figure, i) => (
                <li key={figure.file.name}>
                  <label>
                    <span>{figure.file.name}</span>
                    <input type="text" placeholder="Caption: what does it show?" value={figure.caption}
                      onChange={(e) => setFigures(figures.map((f, j) => (j === i ? { ...f, caption: e.target.value } : f)))} />
                  </label>
                  <button type="button" className="icon" aria-label={`Remove ${figure.file.name}`}
                    onClick={() => setFigures(figures.filter((_, j) => j !== i))}>
                    <Trash2 size={18} aria-hidden />
                  </button>
                </li>
              ))}
            </ul>
          )}
        </fieldset>

        <fieldset onDragOver={(e) => e.preventDefault()} onDrop={(e) => addData(dropped(e))}>
          <legend>Data files <small className="optional">optional</small></legend>
          <label className="dropzone">
            <Table2 size={22} aria-hidden />
            <span>Drop CSV, TSV, Excel, JSON or Parquet files with your raw results, or choose files</span>
            <input type="file" accept=".csv,.tsv,.xlsx,.json,.parquet" multiple className="sr"
              onChange={(e) => { addData([...(e.target.files ?? [])]); e.target.value = ""; }} />
          </label>
          <p className="help">
            Prove writes analysis code for them, runs it in a locked-down process (no network, no keys), and uses only the
            numbers the code computes, for the text and for charts. The code is kept so you can check it.
          </p>
          {data.length > 0 && (
            <ul className="figure-list">
              {data.map((file) => (
                <li key={file.name}>
                  <span>{file.name} <small>{(file.size / 1024).toFixed(file.size < 10240 ? 1 : 0)} KB</small></span>
                  <button type="button" className="icon" aria-label={`Remove ${file.name}`}
                    onClick={() => setData(data.filter((f) => f !== file))}>
                    <Trash2 size={18} aria-hidden />
                  </button>
                </li>
              ))}
            </ul>
          )}
        </fieldset>

        <fieldset>
          <legend>Where is it going?</legend>
          {venues.error && <Failure message={venues.error} retry={venues.reload} />}
          {!venues.data && !venues.error && <Skeleton lines={2} />}
          {venues.data && (
            <div className="venues">
              {[...venues.data, { id: "custom", name: "Your own template", pageLimit: null }].map((v) => (
                <label key={v.id} className="venue">
                  <input type="radio" name="venue" value={v.id} checked={chosen === v.id} onChange={() => setVenue(v.id)} />
                  <strong>{v.name}{"kind" in v && v.kind === "journal" && <small className="optional"> journal</small>}</strong>
                  <span>
                    {v.id === "custom" ? "A zip with template.tex, guidelines.md and style files"
                      : v.pageLimit ? `${v.pageLimit} pages of main text` : "Page limit from its guidelines"}
                  </span>
                </label>
              ))}
            </div>
          )}
          {chosen === "custom" && (
            <label className="field">
              Template zip
              <input type="file" accept=".zip" onChange={(e) => setTemplate(e.target.files?.[0] ?? null)} />
            </label>
          )}
        </fieldset>

        <fieldset>
          <legend>How should it be written?</legend>
          <div className="options">
            <label className="field">
              Depth
              <select name="depth" defaultValue="fast">
                <option value="fast">Fast: a draft in about 3 to 5 minutes, then polished in the background</option>
                <option value="quick">Quick: one review, one revision</option>
                <option value="full">Thorough: three reviewers, up to three revisions</option>
              </select>
            </label>
            <label className="field">
              Search literature up to
              <input type="month" name="cutoff" defaultValue={month} required />
            </label>
            <label className="field">
              Page limit (0 uses the venue's)
              <input type="number" name="pageLimit" min={0} max={100} defaultValue={0} />
            </label>
            <label className="field">
              Email me when ready
              <input type="email" name="email" placeholder="Optional" />
            </label>
            <label className="field">
              Preferred model
              <input type="text" name="model" placeholder="Optional, e.g. gemini:gemini-3.8-flash" />
            </label>
            <label className="check">
              <input type="checkbox" name="plotting" />
              <span>Draw extra figures from my results<small>Runs model-written plotting code on the server.</small></span>
            </label>
          </div>
        </fieldset>

        {problem && <Failure message={problem} />}
        <div className="send">
          <Capsule type="submit" busy={sending}>Write the paper</Capsule>
          <p>A fast draft usually takes 5 to 15 minutes on free model keys, a full one longer. It keeps going if you close the tab.</p>
        </div>
      </form>
    </>
  );
}
