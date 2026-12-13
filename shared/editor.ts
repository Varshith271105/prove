/** What the editor and review-mode routes send (server/editor.ts) and the interface reads. */

export interface EditorFile { path: string; size: number; main: boolean; draft: boolean; too_big: boolean }
export interface EditorFiles { main: string; files: EditorFile[]; drafts: number }
export interface EditorContent { path: string; content: string; draft: boolean }
export interface CompileError { file: string; line: number | null; message: string }
export interface CompileResult { ok: boolean; version_n?: number; pages?: number; errors: CompileError[] }

export type DiffOp = "=" | "-" | "+";
export interface ProposedEdit {
  id: string;
  before: string;
  after: string;
  section: string;
  status: "pending" | "approved" | "rejected" | "conflict" | "failed";
  diff: [DiffOp, string][];
  why?: string;
}
export interface Proposal {
  id: string;
  at: number;
  status: "open" | "closed";
  label: string;
  agent: string;
  mode: string;
  points: string[];
  summary: string;
  reference?: string;
  edits: ProposedEdit[];
}
export interface RecordEntry {
  id: string;
  at: number;
  who: "author" | "autopilot";
  action: "approved" | "rejected" | "approved_refused" | "kept" | "edited" | "signed_off";
  summary: string;
  version_n?: number;
  sections?: string[];
  agent?: string;
}
export interface ReviewState {
  mode: "autopilot" | "review";
  pending: number;
  proposals: Proposal[];
  closed: Proposal[];
  record: RecordEntry[];
  signed_off: RecordEntry | null;
}
export interface DecideResult {
  proposal: string;
  approved: string[];
  rejected: string[];
  conflicts: string[];
  problem: string | null;
  version_n: number | null;
}

/** Progress of a job on a paper, sent over the paper's event stream (lab, revise, move, editor compile). */
export interface JobEvent { type: "job"; kind: "lab" | "revise" | "move" | "editor" | "review"; step: string | null; done: boolean }
