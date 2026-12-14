/** The Editor tab: the paper's LaTeX beside its pages. Save keeps a draft (the paper does not change); Compile builds
 * the paper with the drafts in the sandbox and, if it compiles, makes it a new version that can be restored like any
 * other. Compile errors list their lines; choosing one jumps there. */
import { FileCode, Maximize2, Minimize2, PanelLeft, Play, RotateCcw, Save, ZoomIn, ZoomOut } from "lucide-react";
import { useCallback, useEffect, useRef, useState, type KeyboardEvent, type PointerEvent, type ReactNode } from "react";
import type { CompileError, CompileResult, EditorContent, EditorFiles } from "../../shared/editor.ts";
import type { RunDetail } from "../../shared/types.ts";
import { CodeEditor, type CodeEditorHandle } from "./CodeEditor.tsx";
import { api, Failure, setLeaveGuard, Skeleton, useApi, useLive } from "./lib.tsx";

interface Buffer { saved: string; text: string; draft: boolean }
const json = (body: unknown) => ({ headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
const LEAVE = "You have unsaved changes in the editor. Leave without saving them?";
const SPLIT_KEY = "prove-editor-split";
const SIDE_KEY = "prove-editor-files";

export default function Editor({ run, onCompiled }: { run: RunDetail; onCompiled: () => void }) {
  const base = `/api/runs/${run.id}`;
  const listing = useApi<EditorFiles>(`${base}/editor`);
  const [path, setPath] = useState<string | null>(null);
  const [buffers, setBuffers] = useState<Record<string, Buffer>>({});
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState<"" | "save" | "compile" | "discard">("");
  const [problem, setProblem] = useState("");
  const [status, setStatus] = useState("");
  const [errors, setErrors] = useState<CompileError[]>([]);
  const [rev, setRev] = useState(0);
  const editor = useRef<CodeEditorHandle>(null);
  const root = useRef<HTMLDivElement>(null);
  const [full, setFull] = useState(false);
  const [side, setSide] = useState(() => localStorage.getItem(SIDE_KEY) !== "closed");
  const toggleSide = () => setSide((open) => {
    try { localStorage.setItem(SIDE_KEY, open ? "closed" : "open"); } catch { /* not kept */ }
    return !open;
  });
  // full screen goes to the browser's top layer: the glass pane around the editor would otherwise trap a fixed box
  useEffect(() => {
    const box = root.current;
    if (!full || !box) return;
    box.setAttribute("popover", "manual");
    box.showPopover();
    document.documentElement.style.overflow = "hidden";
    const escape = (event: globalThis.KeyboardEvent) => { if (event.key === "Escape" && !event.defaultPrevented) setFull(false); };
    window.addEventListener("keydown", escape);
    return () => {
      window.removeEventListener("keydown", escape);
      document.documentElement.style.overflow = "";
      if (box.matches(":popover-open")) box.hidePopover();
      box.removeAttribute("popover");
    };
  }, [full]);
  const pendingLine = useRef<number | null>(null);

  const dirty = Object.entries(buffers).filter(([, b]) => b.text !== b.saved).map(([p]) => p);
  const dirtyRef = useRef(dirty);
  dirtyRef.current = dirty;

  // unsaved changes: asked before leaving the tab or the page, or closing the browser tab
  useEffect(() => {
    setLeaveGuard(() => (dirtyRef.current.length ? LEAVE : null));
    const unload = (event: BeforeUnloadEvent) => { if (dirtyRef.current.length) event.preventDefault(); };
    window.addEventListener("beforeunload", unload);
    return () => { setLeaveGuard(null); window.removeEventListener("beforeunload", unload); };
  }, []);

  const files = listing.data?.files ?? [];
  useEffect(() => { if (!path && listing.data) setPath(listing.data.main); }, [listing.data, path]);

  const open = useCallback(async (next: string, line?: number) => {
    setProblem("");
    pendingLine.current = line ?? null;
    setPath(next);
    if (buffers[next]) {
      if (line) requestAnimationFrame(() => editor.current?.goto(line));
      return;
    }
    setLoading(true);
    try {
      const file = await api<EditorContent>(`${base}/editor/file?path=${encodeURIComponent(next)}`);
      setBuffers((old) => ({ ...old, [next]: { saved: file.content, text: file.content, draft: file.draft } }));
    } catch (e) {
      setProblem((e as Error).message);
    } finally {
      setLoading(false);
    }
  }, [base, buffers]);
  useEffect(() => { if (path && !buffers[path] && !loading) void open(path); }, [path, buffers, loading, open]);
  useEffect(() => { // a jump to an error line in a file that was still loading
    if (path && buffers[path] && pendingLine.current) {
      const line = pendingLine.current;
      pendingLine.current = null;
      requestAnimationFrame(() => editor.current?.goto(line));
    }
  }, [path, buffers]);

  const saveAll = async (): Promise<boolean> => {
    for (const p of dirtyRef.current) {
      const text = buffers[p]!.text;
      await api(`${base}/editor/save`, { method: "POST", ...json({ path: p, content: text }) });
      setBuffers((old) => ({ ...old, [p]: { ...old[p]!, saved: text, draft: true } }));
    }
    return true;
  };
  const save = async () => {
    if (busy || !dirtyRef.current.length) return;
    setBusy("save");
    setProblem("");
    try {
      await saveAll();
      setStatus("Saved as a draft. Compile to make it the paper.");
      void listing.reload();
    } catch (e) {
      setProblem((e as Error).message);
    } finally {
      setBusy("");
    }
  };
  const compile = async () => {
    if (busy) return;
    setBusy("compile");
    setProblem("");
    setStatus("Compiling in the sandbox. This can take a minute.");
    try {
      await saveAll();
      const result = await api<CompileResult>(`${base}/editor/compile`, { method: "POST" });
      setErrors(result.errors);
      if (result.ok) {
        setStatus(`Compiled. It is now version ${result.version_n}: restore or undo it from the Revise tab.`);
        setBuffers((old) => Object.fromEntries(Object.entries(old).map(([p, b]) => [p, { ...b, draft: false }])));
        setRev((r) => r + 1);
        onCompiled();
      } else {
        setStatus(`It did not compile: ${result.errors.length} error${result.errors.length === 1 ? "" : "s"}. Your drafts are kept; the paper did not change.`);
      }
      void listing.reload();
    } catch (e) {
      setProblem((e as Error).message);
      setStatus("");
    } finally {
      setBusy("");
    }
  };
  const discard = async () => {
    if (busy || !window.confirm("Throw away every saved draft and unsaved change, and go back to the paper as it is?")) return;
    setBusy("discard");
    try {
      await api(`${base}/editor/discard`, { method: "POST", ...json({}) });
      setBuffers({});
      setErrors([]);
      setStatus("Drafts discarded.");
      void listing.reload();
    } catch (e) {
      setProblem((e as Error).message);
    } finally {
      setBusy("");
    }
  };
  useLive(run.id, (event) => { if (event.kind === "editor" && !event.done && !busy) setStatus(event.step ?? ""); });

  if (listing.error && !listing.data) return <Failure message={listing.error} retry={listing.reload} />;
  if (!listing.data) return <Skeleton lines={8} />;
  const current = path ? buffers[path] : undefined;
  const drafts = files.filter((f) => f.draft).length;
  const state = dirty.length ? "dirty" : drafts ? "draft" : "";

  return (
    <div className={`editor ${full ? "full" : ""}`} ref={root}>
      <div className="editor-bar">
        <button type="button" className="download" aria-pressed={side} aria-controls="editor-files" onClick={toggleSide} title={side ? "Hide the files" : "Show the files"}>
          <PanelLeft size={16} aria-hidden />Files</button>
        <button type="button" className="download" disabled={Boolean(busy) || !dirty.length} onClick={save} title="Save as a draft (Ctrl+S)">
          <Save size={16} aria-hidden />{busy === "save" ? "Saving" : "Save"}</button>
        <button type="button" className="download primary" disabled={Boolean(busy)} onClick={compile} title="Compile into a new version (Ctrl+Enter)">
          <Play size={16} aria-hidden />{busy === "compile" ? "Compiling" : "Compile"}</button>
        <button type="button" className="download" disabled={Boolean(busy) || (!dirty.length && !drafts)} onClick={discard}>
          <RotateCcw size={16} aria-hidden />Discard drafts</button>
        <p className="grow" role="status" aria-live="polite">
          <span className={`state-dot ${state}`} aria-hidden />
          {status || (dirty.length ? `${dirty.length} file${dirty.length > 1 ? "s" : ""} with unsaved changes`
            : drafts ? `${drafts} saved draft${drafts > 1 ? "s" : ""} not compiled yet` : "Matches the current version of the paper")}
        </p>
        <button type="button" className="download" onClick={() => setFull(!full)} title={full ? "Leave full screen (Esc)" : "Full screen"}>
          {full ? <Minimize2 size={16} aria-hidden /> : <Maximize2 size={16} aria-hidden />}{full ? "Exit full screen" : "Full screen"}</button>
      </div>
      {problem && <div className="notice bad" role="alert"><p>{problem}</p></div>}
      {errors.length > 0 && (
        <ul className="compile-errors" aria-label="Compile errors">
          {errors.map((e, i) => (
            <li key={i}>
              <button type="button" disabled={e.line === null} onClick={() => e.line !== null && void open(e.file, e.line)}>
                <strong>{e.file}{e.line !== null ? `:${e.line}` : ""}</strong><span>{e.message}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
      <div className="editor-main">
        {side && (
          <nav className="editor-side" id="editor-files" aria-label="Files of the LaTeX project">
            <p>Project files</p>
            <ul>
              {[...files].sort((a, b) => Number(a.path.includes("/")) - Number(b.path.includes("/")) || a.path.localeCompare(b.path)).map((f, i, all) => {
                const cut = f.path.lastIndexOf("/");
                const folder = f.path.slice(0, cut + 1);
                return (
                  <li key={f.path}>
                    {folder && folder !== all[i - 1]?.path.slice(0, all[i - 1]!.path.lastIndexOf("/") + 1) && <span className="folder">{folder}</span>}
                    <button type="button" className={folder ? "nested" : ""} aria-current={f.path === path} disabled={f.too_big} title={f.too_big ? "Too large to edit here" : f.path}
                      onClick={() => f.path !== path && void open(f.path)}>
                      <FileCode size={14} aria-hidden />
                      <span>{f.path.slice(cut + 1)}{f.main && <em> main</em>}</span>
                      {(buffers[f.path] && buffers[f.path]!.text !== buffers[f.path]!.saved) ? <b className="mark" aria-label="unsaved">•</b>
                        : f.draft ? <b className="mark" aria-label="saved draft">◦</b> : null}
                    </button>
                  </li>
                );
              })}
            </ul>
          </nav>
        )}
      <Split
        left={current && path ? (
          <CodeEditor ref={editor} docKey={path} value={current.text} label={`LaTeX source of ${path}`}
            onChange={(text) => { setStatus(""); setBuffers((old) => ({ ...old, [path]: { ...old[path]!, text } })); }}
            onSave={() => void save()} onCompile={() => void compile()} />
        ) : <div className="preview"><Skeleton lines={10} /></div>}
        right={<Preview run={run} rev={rev} />}
      />
      </div>
      <p className="aside-note"><FileCode size={14} aria-hidden /> Only the project's .tex, .bib, .sty and .cls files are listed. Ctrl+S saves, Ctrl+Enter compiles, Ctrl+F searches.</p>
    </div>
  );
}

/** The paper's pages as Prove draws them, refreshed whenever the PDF changes. */
function Preview({ run, rev }: { run: RunDetail; rev: number }) {
  const v = `${run.paperAt ?? 0}-${rev}`;
  const { data, error, reload } = useApi<{ count: number }>(`/api/runs/${run.id}/pages?v=${v}`);
  const [zoom, setZoom] = useState(100);
  if (error) return <div className="preview"><Failure message={error} retry={reload} /></div>;
  if (!data) return <div className="preview"><Skeleton lines={10} /></div>;
  if (!data.count) return <div className="preview"><p className="empty">No pages yet. Compile to build them.</p></div>;
  return (
    <div className="preview" aria-label="Pages of the compiled paper">
      <div className="preview-zoom">
        <button type="button" className="download" aria-label="Zoom out" disabled={zoom <= 40} onClick={() => setZoom(zoom - 20)}><ZoomOut size={16} aria-hidden /></button>
        <span>{zoom}%</span>
        <button type="button" className="download" aria-label="Zoom in" disabled={zoom >= 200} onClick={() => setZoom(zoom + 20)}><ZoomIn size={16} aria-hidden /></button>
      </div>
      {Array.from({ length: data.count }, (_, i) => (
        <img key={`${v}-${i}`} style={{ width: `${zoom}%` }} src={`/api/runs/${run.id}/pages/${i + 1}?v=${v}`} alt={`Page ${i + 1} of the compiled paper`} loading="lazy" />
      ))}
    </div>
  );
}

/** Two panes side by side with a splitter that can be dragged, or moved with the arrow keys (Shift for bigger steps,
 * Home and End for the limits). The split is remembered in this browser. */
function Split({ left, right }: { left: ReactNode; right: ReactNode }) {
  const [ratio, setRatio] = useState(() => {
    const saved = Number(localStorage.getItem(SPLIT_KEY));
    return saved >= 0.2 && saved <= 0.8 ? saved : 0.55;
  });
  const box = useRef<HTMLDivElement>(null);
  const [dragging, setDragging] = useState(false);
  const set = (value: number) => {
    const next = Math.min(0.8, Math.max(0.2, value));
    setRatio(next);
    try { localStorage.setItem(SPLIT_KEY, next.toFixed(3)); } catch { /* not kept */ }
  };
  const keys = (event: KeyboardEvent) => {
    const step = event.shiftKey ? 0.1 : 0.02;
    const moves: Record<string, number> = { ArrowLeft: ratio - step, ArrowRight: ratio + step, Home: 0.2, End: 0.8 };
    if (!(event.key in moves)) return;
    event.preventDefault();
    set(moves[event.key]!);
  };
  const move = (event: PointerEvent) => {
    if (!dragging || !box.current) return;
    const rect = box.current.getBoundingClientRect();
    set((event.clientX - rect.left) / rect.width);
  };
  return (
    <div className="split" ref={box} onPointerMove={move}>
      <div className="split-pane code" id="editor-code" style={{ flexBasis: `${ratio * 100}%` }}>{left}</div>
      <div role="separator" tabIndex={0} aria-orientation="vertical" aria-label="Resize the editor and the preview"
        aria-controls="editor-code" aria-valuemin={20} aria-valuemax={80} aria-valuenow={Math.round(ratio * 100)}
        className={`splitter ${dragging ? "dragging" : ""}`} onKeyDown={keys}
        onPointerDown={(e) => { e.currentTarget.setPointerCapture(e.pointerId); setDragging(true); }}
        onPointerUp={(e) => { e.currentTarget.releasePointerCapture(e.pointerId); setDragging(false); }}
        onDoubleClick={() => set(0.55)} />
      <div className="split-pane" style={{ flexBasis: `${(1 - ratio) * 100}%` }}>{right}</div>
    </div>
  );
}
