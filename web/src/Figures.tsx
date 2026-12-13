import { Undo2 } from "lucide-react";
import { useState } from "react";
import type { FigureInfo, RunDetail } from "../../shared/types.ts";
import { api, Failure, Skeleton, useApi } from "./lib.tsx";

const LABEL: Record<string, string> = {
  kind: "Chart type", log: "Scale", palette: "Colours", span: "Width", direction: "Direction",
  x_label: "Horizontal label", y_label: "Vertical label", title: "Title",
};
const CHOICE: Record<string, string> = {
  bar: "Columns", hbar: "Bars", line: "Line", diagram: "Diagram", true: "Logarithmic", false: "Linear",
  column: "One column", full: "Full page", LR: "Left to right", TB: "Top to bottom",
  default: "Colour-blind safe", grayscale: "Greyscale", warm: "Warm", cool: "Cool",
};
const TEXT = ["title", "x_label", "y_label"];

export function Figures({ run, onChanged }: { run: RunDetail; onChanged: () => void }) {
  const { data, error, reload } = useApi<FigureInfo[]>(run.hasPdf ? `/api/runs/${run.id}/figure-edit` : null);
  if (!run.hasPdf) return <p className="empty">Figures can be changed once the paper is finished.</p>;
  if (error && !data) return <Failure message={error} retry={reload} />;
  if (!data) return <Skeleton lines={4} />;
  if (!data.length) return <p className="empty">This paper has no image figures.</p>;
  return (
    <div className="figure-list">
      {data.map((figure) => (
        <FigureCard key={figure.id} run={run} figure={figure} done={() => { reload(); onChanged(); }} />
      ))}
    </div>
  );
}

function FigureCard({ run, figure, done }: { run: RunDetail; figure: FigureInfo; done: () => void }) {
  const [changes, setChanges] = useState<Record<string, string | boolean>>({});
  const [labels, setLabels] = useState<Record<string, string>>({});
  const [caption, setCaption] = useState(figure.caption);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const editable = figure.spec !== null;
  const dirty = Object.keys(changes).length > 0 || Object.keys(labels).length > 0 || caption !== figure.caption;
  const url = `/api/runs/${run.id}/figures/${figure.id}`;

  const send = async (path: string, body?: object) => {
    setBusy(true);
    setProblem("");
    try {
      await api(`${url}/${path}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body ?? {}) });
      setChanges({}); setLabels({});
      done();
    } catch (e) {
      setProblem((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const apply = () => send("edit", {
    changes: { ...changes, ...(Object.keys(labels).length ? { nodes: Object.entries(labels).map(([id, label]) => ({ id, label })) } : {}) },
    ...(caption !== figure.caption ? { caption } : {}),
  });

  return (
    <article className="figure-card">
      <img src={`${url}.png?v=${figure.mtime}`} alt={figure.caption || figure.name} />
      <div className="figure-controls">
        <label className="field">
          <span>Caption</span>
          <textarea rows={2} value={caption} maxLength={600} disabled={busy || !figure.used} onChange={(e) => setCaption(e.target.value)} />
        </label>
        {!figure.used && <p className="hint">This figure is not placed in the paper, so its caption cannot be changed.</p>}
        {!editable && <p className="hint">You supplied this image, so only its caption can change.</p>}
        {editable && (
          <div className="figure-fields">
            {Object.entries(figure.options).map(([key, choices]) => (
              <label className="field" key={key}>
                <span>{LABEL[key] ?? key}</span>
                <select disabled={busy} value={String(changes[key] ?? figure.spec?.[key] ?? choices[0])}
                  onChange={(e) => setChanges({ ...changes, [key]: choices.find((c) => String(c) === e.target.value) ?? e.target.value })}>
                  {choices.map((c) => <option key={String(c)} value={String(c)}>{CHOICE[String(c)] ?? String(c)}</option>)}
                </select>
              </label>
            ))}
            {TEXT.filter((key) => key in (figure.spec ?? {})).map((key) => (
              <label className="field" key={key}>
                <span>{LABEL[key]}</span>
                <input disabled={busy} maxLength={60} value={String(changes[key] ?? figure.spec?.[key] ?? "")}
                  onChange={(e) => setChanges({ ...changes, [key]: e.target.value })} />
              </label>
            ))}
            {figure.nodes.map((node) => (
              <label className="field" key={node.id}>
                <span>Box: {node.label}</span>
                <input disabled={busy} maxLength={44} value={labels[node.id] ?? node.label}
                  onChange={(e) => setLabels({ ...labels, [node.id]: e.target.value })} />
              </label>
            ))}
            {figure.kind !== "diagram" && <p className="hint">The numbers come from your notes and cannot be changed here.</p>}
          </div>
        )}
        {problem && <p className="problem" role="alert">{problem}</p>}
        <div className="figure-actions">
          <button type="button" className="download primary" disabled={busy || !dirty} onClick={apply}>
            {busy ? "Rebuilding the paper…" : "Apply and rebuild"}
          </button>
          <button type="button" className="quiet" disabled={busy || figure.versions === 0} onClick={() => send("undo")}>
            <Undo2 size={16} aria-hidden /> Undo last change{figure.versions ? ` (${figure.versions})` : ""}
          </button>
        </div>
      </div>
    </article>
  );
}
