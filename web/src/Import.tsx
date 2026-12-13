import { FileInput, Trash2 } from "lucide-react";
import { useState, type FormEvent } from "react";
import { api, Capsule, Failure, navigate } from "./lib.tsx";

const PAPER = /\.(tex|zip|docx|pdf)$/i;

/** Start from a paper the author already has instead of from notes. */
export function ImportPaper({ onClose }: { onClose: () => void }) {
  const [file, setFile] = useState<File | null>(null);
  const [lookup, setLookup] = useState(false);
  const [problem, setProblem] = useState("");
  const [sending, setSending] = useState(false);

  const choose = (files: File[]) => {
    const found = files.find((f) => PAPER.test(f.name));
    setProblem(found || !files.length ? "" : "Choose a .tex, a .zip of a LaTeX project, a Word .docx or a PDF.");
    if (found) setFile(found);
  };

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!file) return setProblem("Choose the paper to import.");
    setProblem("");
    setSending(true);
    const body = new FormData();
    body.set("lookup", String(lookup));
    body.append("paper", file);
    try {
      const { id } = await api<{ id: string }>("/api/import", { method: "POST", body });
      navigate(`/papers/${id}`);
    } catch (error) {
      setProblem((error as Error).message);
      setSending(false);
    }
  };

  return (
    <form className="import" onSubmit={submit} aria-labelledby="import-title">
      <h2 id="import-title">Import a paper you already have</h2>
      <p className="help">
        The words, numbers, tables, figures and references come across as written; nothing is rewritten. Then measure it,
        revise it, or move it to a venue from the paper's page. LaTeX (a .tex, or a .zip of the project) and Word are copied
        exactly; from a PDF, equations and complex tables come across as plain text.
      </p>
      <div className="dropzone" onDragOver={(e) => e.preventDefault()}
        onDrop={(e) => { e.preventDefault(); choose([...e.dataTransfer.files]); }}>
        <FileInput size={20} aria-hidden />
        <label>
          {file ? "Choose another file" : "Drop the paper here or choose it"}
          <input type="file" accept=".tex,.zip,.docx,.pdf" className="sr"
            onChange={(e) => { choose([...(e.target.files ?? [])]); e.target.value = ""; }} />
        </label>
      </div>
      {file && (
        <ul className="figure-list">
          <li>
            <span>{file.name}</span>
            <button type="button" className="icon" aria-label={`Remove ${file.name}`} onClick={() => setFile(null)}><Trash2 size={16} aria-hidden /></button>
          </li>
        </ul>
      )}
      <label className="check">
        <input type="checkbox" checked={lookup} onChange={(e) => setLookup(e.target.checked)} />
        <span>Look up each reference in Semantic Scholar<small>So the venue's reference style can format it. Slower; a reference not found is kept exactly as written.</small></span>
      </label>
      {problem && <Failure message={problem} />}
      <div className="send">
        <Capsule type="submit" busy={sending}>Import the paper</Capsule>
        <button type="button" className="quiet" onClick={onClose} disabled={sending}>Cancel</button>
      </div>
    </form>
  );
}
