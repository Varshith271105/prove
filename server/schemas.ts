/**
 * JSON schemas for the API routes: they validate params, query strings and JSON bodies, and they make the OpenAPI document
 * at /api/openapi.json (the docs page is /api/docs).
 *
 * Deliberately permissive where the handlers already give a better message: ids are checked by the handler (an unknown or
 * malformed id answers 404, exactly like someone else's paper), ranges ("between 1 and 5 rounds") stay in the handler, and
 * no body schema forbids extra properties, so nothing the web app sends today is refused. Multipart routes (new paper,
 * import, intake, guidelines upload) are described but their parts are checked by the handler.
 */
const str = (description: string, extra: Record<string, unknown> = {}) => ({ type: "string", description, ...extra });
const obj = (properties: Record<string, unknown>, required: string[] = []) => ({ type: "object", properties, ...(required.length ? { required } : {}) });

const id = obj({ id: str("Paper id, e.g. paper_20261213_101500_ab12 or imported_20261213_101500_ab12", { maxLength: 200 }) }, ["id"]);
const message = obj({ message: str("What went wrong, for a person") });
const errors = { 400: { description: "Invalid input", ...message }, 404: { description: "No such paper (or not yours)", ...message } };

type Schema = Record<string, unknown>;
const route = (tags: string[], summary: string, extra: Schema = {}): Schema => ({ tags, summary, ...extra });
const paper = (summary: string, extra: Schema = {}) => route(["papers"], summary, { params: id, response: errors, ...extra });
const multipart = { consumes: ["multipart/form-data"] };

export const schemas = {
  me: route(["accounts"], "Who is signed in, and whether accounts and sign-up are on"),
  signup: route(["accounts"], "Create an account (only when PROVE_SIGNUP allows the address)", {
    body: obj({ email: str("Email address"), password: str("At least 10 characters"), name: { type: ["string", "null"], description: "Display name" } }),
  }),
  login: route(["accounts"], "Sign in; sets the HttpOnly session cookie", { body: obj({ email: str("Email address"), password: str("Password") }) }),
  logout: route(["accounts"], "Sign out; ends this session"),
  password: route(["accounts"], "Change your password; every other session of the account ends", {
    body: obj({ current: str("The current password"), password: str("The new password, at least 10 characters") }, ["current", "password"]),
  }),
  runs: route(["papers"], "Papers you can see (administrators: all), newest first"),
  run: paper("One paper: status, progress, report, reviews, references, figures"),
  events: paper("Live progress as server-sent events (text/event-stream)"),
  venues: route(["venues"], "Venues with built-in rules and templates"),
  example: route(["venues"], "The example idea, log and figures for a first paper"),
  create: route(["papers"], "Start writing a paper. Multipart: idea, log, venue, cutoff, depth, email, captions; files figures, data, template", multipart),
  import: route(["papers"], "Import a paper you have: .tex, .zip of a LaTeX project, .docx, .pdf, .md or .txt (multipart; field lookup)", multipart),
  intake: route(["papers"], "Read one document into notes (multipart; field vision); nothing is stored", multipart),
  instructions: paper("A note to the writer while the paper is being written", { body: obj({ text: str("Up to 4000 characters") }) }),
  answers: paper("Answer or skip a readiness question while the paper is being written", {
    body: obj({ itemId: str("The question's id"), answer: { type: ["string", "null"] }, skip: { type: "boolean" } }),
  }),
  cancel: paper("Stop writing this paper"),
  resume: paper("Start again from the answers already received"),
  remove: paper("Delete the paper: its folder, ledger, ownership and saved state (owner or administrator)"),
  pdf: paper("The paper as PDF", { querystring: obj({ download: str("Any value: send as an attachment") }) }),
  latex: paper("The LaTeX project as a .zip"),
  journals: paper("Journals that publish close work (OpenAlex)", {
    querystring: obj({ oa: str("1: open access only"), maxApc: str("Highest article charge, in USD") }),
  }),
  letters: route(["papers"], "A cover letter or a response to reviewers, as .docx", {
    params: obj({ id: id.properties.id, kind: str("cover or response") }, ["id", "kind"]),
    body: obj({ journal: str("For a cover letter"), reviews: str("For a response: the reviewers' comments (empty: Prove's own review)") }),
    response: errors,
  }),
  reviewReport: paper("The full review report as .docx"),
  docx: paper("The paper as a Word document"),
  pages: paper("How many pages the PDF has"),
  page: route(["papers"], "One page drawn as PNG", { params: obj({ id: id.properties.id, page: str("Page number") }, ["id", "page"]), response: errors }),
  figure: route(["papers"], "One figure image", { params: obj({ id: id.properties.id, name: str("File name") }, ["id", "name"]), response: errors }),
  figureEdit: paper("The figures that can be changed and how"),
  figureChange: route(["papers"], "Change a figure (recompiles the paper)", {
    params: obj({ id: id.properties.id, figure: str("Figure id") }, ["id", "figure"]),
    body: obj({ changes: { type: "object" }, caption: str("New caption, up to 600 characters") }),
    response: errors,
  }),
  figureUndo: route(["papers"], "Undo the last change to a figure", {
    params: obj({ id: id.properties.id, figure: str("Figure id") }, ["id", "figure"]), response: errors,
  }),
  lab: paper("Measurements: progress and the report"),
  measure: paper("Measure the paper (all instruments, or those listed)", {
    body: obj({ only: { type: "array", items: { type: "string" }, description: "ai_signal, overlap, novelty, review, template, language" } }),
  }),
  ledger: paper("The validation ledger: every check that ran on each version of the paper, with instrument versions and verdicts"),
  move: paper("Moving to another venue: progress, venues, and the paper it produced"),
  startMove: paper("Lay the paper out for another venue, as a new paper", { body: obj({ venue: str("Venue id") }) }),
  requirements: paper("The paper's rules: the venue's guidelines and the author's requirements"),
  addRequirements: paper("Add guidelines or requirements: JSON {origin, url | text}, or multipart with a PDF and origin"),
  removeRequirement: route(["papers"], "Remove one source of rules", {
    params: obj({ id: id.properties.id, source: str("Source id, e.g. s1") }, ["id", "source"]), response: errors,
  }),
  chooseRequirement: paper("Settle a rule the sources disagree on", { body: obj({ fingerprint: str("12 hex digits"), value: {} }) }),
  ownVersions: paper("Titles of your own earlier versions (not counted as overlap)", {
    body: obj({ titles: { type: "array", items: { type: ["string", "number", "null"] } } }, ["titles"]),
  }),
  revise: paper("Revision plan, versions and decisions"),
  ready: paper("Revise in rounds until the submission targets are met", { body: obj({ rounds: { type: "number", description: "1 to 5" } }) }),
  startRevise: paper("Revise for a number of rounds", { body: obj({ rounds: { type: "number", description: "1 to 6" } }) }),
  restore: route(["papers"], "Restore a saved version", { params: obj({ id: id.properties.id, n: str("Version number") }, ["id", "n"]), response: errors }),
  health: route(["operations"], "Liveness and readiness: Redis and the worker heartbeat (open, no sign-in)", {
    response: {
      200: obj({ ok: { type: "boolean" }, redis: { type: "boolean" }, worker: { type: "boolean" } }),
      503: obj({ ok: { type: "boolean" }, redis: { type: "boolean" }, worker: { type: "boolean" } }),
    },
  }),
  metrics: route(["operations"], "Prometheus metrics (administrators, or Authorization: Bearer PROVE_METRICS_TOKEN)", { produces: ["text/plain"] }),
  system: route(["operations"], "Redis, worker, LaTeX, keys and queue state, for the status bar"),
  audit: route(["operations"], "The latest audit log entries (administrators)", { querystring: obj({ limit: str("Up to 500") }) }),
} satisfies Record<string, Schema>;
