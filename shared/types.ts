/** What the API sends and the interface reads. */
export type Status = "queued" | "running" | "paused" | "done" | "failed" | "interrupted" | "cancelled";

export const STAGES = ["Outline", "Literature", "Figures", "Writing", "Review"] as const;

export interface RunSummary {
  id: string;
  title: string;
  venue: string;
  status: Status;
  step: number; // 0 before the first stage, then 1..5
  created: number; // seconds
  started: number | null;
  finished: number | null;
  error: string | null;
  hasPdf: boolean;
  pause: { reason: string; resumeAt: number } | null;
}

export interface Report {
  pages_total?: number;
  main_text_ends_on_page?: number;
  page_limit?: number | null;
  papers_in_bibliography?: number;
  papers_cited?: number;
  citations_removed_as_unknown?: string[];
  table_numbers_not_found_in_log?: string[];
  numbers_not_found_in_notes?: string[];
  claims_to_verify?: string[];
  claims_removed_from_revisions?: string[];
  warnings?: string[];
  usage?: { live_tokens: number; reused_tokens: number; live_calls: number; reused_calls: number };
  readiness?: { asked: number; answered: number; gaps: string[] };
  instructions_applied?: number;
  models_used?: Record<string, number>;
  minutes?: number;
}

export interface Review {
  version: string;
  overall: number | null;
  scores: { name: string; value: number; max: number }[];
  summary: string;
  strengths: string[];
  weaknesses: string[];
  questions: string[];
  evidenceGaps: string[];
}

export interface Reference {
  title: string;
  year: number | null;
  venue: string;
  citations: number | null;
}

export interface Section {
  title: string;
  points: string[];
}

export interface ReadinessItem {
  id: string;
  kind: string;
  title: string;
  why: string;
  question: string;
  severity: "high" | "medium" | "low";
  state: "open" | "answered" | "skipped";
  answer: string | null;
  applied: string | null; // the stage that used the answer, once one has
}

export interface Instruction {
  id: string;
  text: string;
  at: number;
  applied: string | null; // the stage number that used it, once one has
}

export interface EtaInfo {
  lowMin: number;
  highMin: number;
  basis: "history" | "default";
  runs: number;
}

export interface RunDetail extends RunSummary {
  quick: boolean;
  fast: boolean; // written all at once; reviewing and polishing come afterwards
  polishing: boolean; // the reviser is working on this fast draft now
  polished: boolean; // the automatic polish of this fast draft has run (see the Versions tab for what it kept)
  paperAt: number | null; // when the PDF last changed, so page images are fetched again after any revision
  eta: EtaInfo | null;
  readiness: ReadinessItem[];
  instructions: Instruction[];
  usage: { liveTokens: number; reusedTokens: number } | null;
  ahead: number; // papers queued before this one
  workerOnline: boolean;
  resumable: boolean;
  log: string[];
  logStart: number; // line number of log[0], so each line keeps one identity
  notice: string | null;
  imported: { from: string; kind: string; notes: string[] } | null; // a paper the author imported rather than drafted here
  report: Report | null;
  reviews: Review[];
  references: Reference[];
  outline: Section[];
  figures: string[];
}

export interface Venue {
  id: string;
  name: string;
  kind: "journal" | "conference";
  pageLimit: number | null;
  guidelines: string;
}

export interface SystemStatus {
  jobs?: { running: number; waiting: number; limit: number }; // measuring, revising and moving, across all users
  redis: boolean;
  workerOnline: boolean;
  latex: boolean;
  keys: { gemini: boolean; groq: boolean; semanticScholar: boolean; email: boolean };
  waiting: number;
  active: number;
}

export type RunEvent = { type: "line"; line: string } | { type: "state" } | import("./editor.ts").JobEvent;

/** One image figure of a finished paper and what the author may change about it. */
export interface FigureInfo {
  name: string;
  id: string;
  caption: string;
  kind: "bar" | "hbar" | "line" | "diagram" | null; // null: supplied by the author, only the caption can change
  used: boolean;
  spec: Record<string, string | boolean | null> | null;
  options: Record<string, (string | boolean)[]>;
  nodes: { id: string; label: string }[];
  versions: number;
  mtime: number;
}

interface Measured { version: string; at: number; ok: boolean; error?: string }

export interface AiSignal extends Measured {
  flagged_share: number;
  by_detector: Record<string, number>;
  votes_needed: number;
  baseline: { papers: number; human: number; generic?: number; from_notes?: number }; // share flagged on test papers
  passages: { text: string; words: number; over: string[]; percentile: Record<string, number>; flagged: boolean }[];
  not_measured: string[];
}

export interface SourceVerdict {
  source: string;
  verdict: "copied" | "paraphrased" | "one sentence";
  copied: number;
  reworded: number;
  evidence: { ours: string; theirs: string; kind: "copied" | "reworded"; score: number }[];
  full_text: boolean; // the source's full text was opened, not only snippets
  also_found_at: string[]; // other places carrying the same text
}

export interface Overlap extends Measured {
  score: number;
  sources?: SourceVerdict[]; // one verdict per source, decided by code (older measurements lack it)
  text_match_percent?: number; // share of the words in sentences that match a copied or paraphrased source
  inconclusive?: boolean; // most lookups were refused: nothing is shown, either way
  largest_source: { source: string; share: number } | null;
  matches: { source: string; sentence: string; shared: string; words: number; near_copy?: number }[];
  reworded: { sentence: string; source: string; theirs: string; similarity: number }[];
  coverage: { sentences: number; looked_up: number; failed: number; exact: number; cited: number; cited_full_text: number; sources: number;
    also_searched?: Record<string, number>; full_texts_opened?: number };
  traced_in_test: number;
  not_searched: string[];
  skipped_own?: { source: string; why: string }[];
}

export interface Novelty extends Measured {
  works: { title: string; year: number | null; venue: string; similarity: number; cited: boolean; shared: string; different: string; threat: "high" | "medium" | "low" | "unrated" }[];
  claims_at_risk: string[];
  strongest_angle: string;
  coverage: { queries: string[]; papers_considered: number; failed_searches: number };
  skipped_own?: { source: string; why: string }[];
}

export interface ReviewPoint {
  point: string;
  severity: "major" | "minor";
  quote: string;
  fix: string;
  by: string[];
  category?: string; // soundness, novelty, clarity, reproducibility, literature, significance, ethics, presentation
  section?: string;
  votes?: Record<string, { vote: "confirm" | "reject"; why: string }>;
  confirmed?: number;
  rejected?: number;
}

export interface VenueReview extends Measured {
  venue: string;
  form_source: string;
  rating: number;
  scale: [number, number];
  accept_line: number;
  leaning: "accept" | "reject";
  criteria: Record<string, { mean: number; high: number; low?: number; scores?: number[]; why?: string[] }>;
  /** the handling editor's summary and revision plan; every item answers reviewer points (older reviews lack it) */
  meta?: {
    summary: string;
    recommendation: string;
    plan: { points: number[]; priority: "must" | "should" | "could"; section: string; action: string; answers: string[] }[];
  } | null;
  weaknesses: ReviewPoint[];
  /** points most of the other reviewers rejected; shown apart, never deleted (older reviews lack it) */
  disputed?: ReviewPoint[];
  cross_reviewed?: boolean;
  reviewers?: { letter: string; focus: string; model: string | null; rating: number }[];
  panel_note?: string | null; // set when every reviewer ended up on one model family
  spread?: { low: number; high: number; sd: number; agreement: "close" | "some disagreement" | "split" };
  strengths: string[];
  questions: string[];
  benchmark: { papers: number; points_covered: number; human_points_covered: number; accept_vs_reject: number; rating_gap: number } | null;
}

export interface DeskCheck {
  id: string;
  rule: string;
  status: "pass" | "fail" | "unknown";
  severity: "blocker" | "warning";
  detail: string;
  where: string[];
  fix: "auto" | "agent" | "author";
}

export interface TemplateCheck extends Measured {
  venue: string | null;
  venue_name: string;
  rules_source?: string;
  layers?: string[]; // base, publisher profile, venue, then "guidelines" and "author" when the paper has its own rules
  note?: string;
  pages: { total: number; main: number } | null;
  checks: DeskCheck[];
  blockers: number;
  warnings: number;
  unknown: number;
  passed: number;
}

/** Rules read from the venue's own guidelines or the author's requirements, each traced to a sentence. */
export type RuleValue = string | number | boolean;
export interface SourcedRule { setting: string; value: RuleValue; quote: string; origin: "guidelines" | "author" }
export interface RuleSource {
  id: string;
  origin: "guidelines" | "author";
  kind: "url" | "pdf" | "text";
  label: string;
  added: string;
  rules: SourcedRule[];
  dropped: { setting: string; why: string; quote?: string }[];
}
export interface RequirementItem {
  setting: string;
  status: "confirmed" | "adds" | "stricter" | "conflict"; // stricter: the author's tighter limit, which satisfies the venue too
  profile: RuleValue | null; // what the venue's built-in rules say
  value: RuleValue; // recommended
  options: RuleValue[];
  sources: SourcedRule[];
  fingerprint: string | null;
  chosen: RuleValue;
  resolved: boolean;
}
export interface Requirements {
  venue: string | null;
  sources: RuleSource[];
  items: RequirementItem[];
  unresolved: number;
  own: string[]; // titles of the author's earlier versions, left out of overlap and novelty
  reading: boolean;
}

/** Moving a paper to another venue: progress, and the new paper once it exists. */
export interface MoveState {
  running: boolean;
  busy: boolean;
  step: string | null;
  failure: string | null;
  moved: string | null; // id of the new paper
  venues: { id: string; name: string }[];
  current: string | null;
}

/** What the lab measured. A result whose version differs from the paper's was measured on an older text. */
export interface LabState {
  running: boolean; // this job is running or waiting in line
  busy: boolean; // another job is running on this paper
  waiting?: number; // place in line, 0 when running
  step: string | null;
  failure: string | null;
  version: string;
  report: { ai_signal?: AiSignal; overlap?: Overlap; novelty?: Novelty; review?: VenueReview; template?: TemplateCheck; language?: LanguageCheck };
}

/** One step the rule table calls for, and who should take it. */
export interface PlanStep {
  rule: string;
  watches: string;
  agent: string;
  agent_name: string;
  title: string;
  status: "ready" | "blocked" | "todo" | "done";
  why: string;
  targets: Record<string, string | number | null>[] | string[];
}

export interface PaperVersion {
  n: number;
  at: number;
  label: string;
  by: string;
  note: string;
  version: string;
  words: number;
  pages: number;
  scores: { ai_flagged?: number; overlap?: number; close_uncited?: number; major_weaknesses?: number };
}

export interface Decision {
  at: number;
  kind: "accepted" | "rejected" | "noted" | "stopped" | "paused" | "measured" | "undo_offered" | "proposed";
  proposal?: string; // review mode: the proposal this change became
  text: string;
  mode?: "fix" | "acknowledge" | "cite" | "reword" | "format" | "humanise";
  agent?: string;
  refused?: string[]; // what an agent tried and its gates refused, with why
  reference?: string; // the confirmed record of a work this change cites
  why?: string;
  points?: string[];
  edits?: { before: string; after: string; point: string }[];
  unsupported?: string[];
  verdicts?: Record<string, { verdict: string; why: string }>;
  version_n?: number;
}

export interface ReviseState {
  running: boolean;
  busy: boolean; // another paper is being measured or revised
  busyHere: boolean; // this paper is being measured
  step: string | null;
  failure: string | null;
  version: string;
  plan: PlanStep[];
  versions: PaperVersion[];
  decisions: Decision[];
  detector: { auroc: number; caught: number; trusted: boolean };
  agents: Record<string, { name: string; built: boolean; does?: string; phase?: number }>;
  targets: ReadyTarget[]; // where the paper stands against the submission targets now
  ready: ReadyRecord | null; // the last "make it submission-ready" loop
  has_notes: boolean;
  pages: number;
  page_limit: number | null;
}

/** A document read into notes by POST /api/intake. */
export interface IntakeResult {
  kind: "word" | "pdf" | "slides" | "text" | "data" | "image";
  text: string; // Markdown, headed "## From <file>"
  data: boolean; // a data file: it goes to the analysis step, not into the notes
  notes: string[]; // what could not be read exactly, for the author
}

export interface IntakeReply extends IntakeResult {
  images: { name: string; caption: string; data: string }[]; // base64 PNG or JPEG
}

export interface ReadyTarget { id: string; label: string; value: number; target: number | string; met: boolean; why?: string; stale?: boolean }

export interface ReadyRecord {
  started: number;
  finished?: number;
  max_rounds: number;
  stopped: string;
  rounds: { round: number; kept: number; targets: ReadyTarget[]; tokens: number; version: string; at: number }[];
  final?: ReadyTarget[];
}

export interface JournalSuggestion {
  name: string;
  publisher: string;
  fit: number; // share of the closest recent articles this journal published
  open_access: boolean;
  apc_usd: number | null;
  h_index: number | null;
  mean_citations_2y: number;
  homepage: string | null;
  examples: { title: string; year: number | null; similarity: number }[];
  template: string | null; // a built-in venue for this publisher, to move the paper to
}

export interface JournalResult { journals: JournalSuggestion[]; considered: number; note: string; facts_missing?: string | null }

export interface LanguageCheck extends Measured {
  issues: { category: string; message: string; text: string; context: string; suggestions: string[]; rule: string }[];
  count: number;
  by_category: Record<string, number>;
  words: number;
  per_1000_words: number;
  language: string;
}
