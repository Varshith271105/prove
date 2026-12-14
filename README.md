# Prove

Give it your research notes, results and a venue template; it drafts a LaTeX paper
with a real bibliography, reviews it, revises it and compiles the PDF.

Phase 1 ports [google-research/paper-orchestra](https://github.com/google-research/paper-orchestra).

## Setup

A native install, reproducible to the exact versions: Python **3.11** (tested with 3.11.9), Node **24** (tested with
24.22), Redis 7 or [Memurai](https://www.memurai.com/) on Windows, and Tectonic **0.17.0**. Python packages come from
hash-locked files (`requirements.lock` for the engine, `requirements-lab.lock` for the measurement models, CPU-only
torch), so every install gets the same versions and pip refuses any file whose hash differs; Node packages come from
`package-lock.json` through `npm ci`.

Windows (PowerShell):

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python -m pip install --require-hashes -r requirements.lock -r requirements-lab.lock
npm ci
```

Linux or macOS:

```bash
python3.11 -m venv .venv
.venv/bin/python -m pip install --require-hashes -r requirements.lock -r requirements-lab.lock
npm ci
sudo apt-get install -y bubblewrap   # Linux: the sandbox for LaTeX and generated code
```

`requirements-lab.lock` (about 1 GB with torch) is only needed for the measurement lab; leave it off the command for a
smaller install. The `.txt` files list the direct dependencies; to change one, edit the `.txt` and regenerate the lock
with the command in the lock file's header.

Copy `.env.example` to `.env` and add your keys. For PDFs, put
[Tectonic 0.17.0](https://github.com/tectonic-typesetting/tectonic/releases/tag/tectonic%400.17.0) at
`tools\tectonic\tectonic.exe` (`tools/tectonic/tectonic` elsewhere), or have `latexmk` on PATH. Check the archive
against the SHA-256 published on the release page before unpacking it.

## Docker

Needs only Docker with Compose 2.24 or newer, on an x86-64 machine. Redis, the worker, the LaTeX engine and the
sandbox are all included.

First add a long random password to `.env`, letters and digits only (no spaces or symbols):

```
REDIS_PASSWORD=
```

```powershell
docker compose up -d --build
```

Accounts are on in Docker, so make the first administrator (it asks for a password):

```powershell
docker compose exec app node scripts/accounts.ts add you@example.org "Your name" --admin
```

Then open http://localhost:8600. Papers, accounts and downloads are kept in Docker volumes; `docker compose down`
keeps them, `docker compose down -v` deletes them. To let other people reach it, put an HTTPS reverse proxy in front
and set `PROVE_PUBLIC_HOSTS` and `PROVE_TRUST_PROXY` in `.env` (see "Settings").

## Use

### Web app

Needs Node 24 or newer and a Redis server on `127.0.0.1:6379` (on Windows,
[Memurai](https://www.memurai.com/)); set `REDIS_URL` to use another.

```powershell
npm install
```
```powershell
npm run build
```
```powershell
npm start
```

Then open http://127.0.0.1:8600. Submit a paper, close the tab and come back later; the
page address links to that paper. A separate worker writes one paper at a time. If the
server or computer restarts mid-run, the paper is picked up again, reusing the answers
already received. The computer has to stay on and awake for it to progress.

With accounts off (the default) the server listens only on this computer, and it refuses to start on any other
address. See "Security" below before letting anyone else reach it.

| Folder | What it is |
|---|---|
| `web/` | React + TypeScript interface |
| `server/` | Fastify API (`api.ts`) and BullMQ worker (`worker.ts`) |
| `prove/` | Python engine the worker runs |

### Command line

Command line (add `--background` to return at once, then `python -m prove.jobs list`):
```powershell
.\.venv\Scripts\python -m prove.cli --raw_materials_dir examples\cvpr_example --latex_template_dir templates\cvpr2025 --quick
```

Inputs, in the raw materials folder:

| File | Content |
|---|---|
| `idea_sparse.md` | problem, method, contributions (rough notes are fine) |
| `experimental_log.md` | setup, results, metrics, observations |
| `figures/` (optional) | images; `info.json` can give `[{"name": ..., "caption": ...}]` |

A venue template is a folder with `template.tex`, `guidelines.md` and its style files.
`templates/` has six venues: CVPR 2025, ICLR 2025, ICCCT 2027 and ICIPTM 2027 (conferences), and Elsevier journal
(elsarticle) and IEEE Transactions / IEEE Access (journals). `templates/_profiles/` holds the shared publisher rules.

Useful flags: `--use_plotting true` (draw figures), `--quick` (less quota),
`--page_limit N`, `--research_cutoff YYYY-MM`, `--writer_model_name`.

Other tools: `python -m prove.batch --help`, `python -m prove.evaluate --help`.

## Read before submitting anything

`outputs/<run>/run_report.json` lists page count, review scores, citations that were
removed, numbers and claims that do not appear in your notes, and any warnings (the
**Checks** tab in the app shows the same). Revisions that add unsupported details are
rejected, but the check is itself done by a model and can miss things. The draft is
a starting point: check every claim, number and citation yourself, and follow your
venue's policy on disclosing AI assistance. Review scores come from a language model
and are not a prediction of acceptance.

`--use_plotting` executes model-written Python on your machine (in a separate process
without your API keys, but not otherwise sandboxed).

## Your documents as notes

Drop Word (.docx), PDF, PowerPoint (.pptx), text, spreadsheets or images into either notes box. Nothing is rewritten or
summarised; everything lands under a "## From <file>" heading so each fact can be traced to its file.

- **Word:** text with headings and lists, tables (merged cells repeated so no number loses its column), equations, pictures with captions.
- **PowerPoint:** each slide's title and bullets, tables, the numbers behind every chart, speaker notes, pictures.
- **PDF:** text in reading order without running headers, tables, pictures and drawn figures with captions. Equations,
  tables the layout hides, and scanned pages are read from the page image by a model, and a reading is kept only if it
  matches the PDF's own text: the same letters, digits and Greek symbols for an equation (a misread exponent is refused),
  every number for a table. A scanned page has no text to check against, so its text is marked "check every number".
  Untick "Read equations, tables and scanned pages" to keep everything local; at most 60 readings per document.
- **Spreadsheets and data files** go to Data files, where code computes every number; **images** go to Figures.
- Old formats (.doc, .ppt, .xls) are refused with a request to save them in the newer format.

From the command line: `python -m prove.intake <file> --out <folder>`. The same PDF reading is used when you import a
finished PDF paper.

## Accounts and many users

Accounts are **off by default** for now: Prove runs as one local user who sees every paper, and the sign-in screen
never shows. Set `PROVE_AUTH=on` to turn them on. Prove is then multi-user. Everyone signs in; each person sees and
changes only their own papers, and a paper that is not
yours answers exactly like one that does not exist. **Administrators are made on the server**, never on the web:
`npm run accounts -- add you@example.org "Your name" --admin` (it asks for the password). An administrator sees every
paper, including those written before accounts existed. Signing up on the web is closed unless `PROVE_SIGNUP` opens it,
to everyone (`open`) or to addresses at listed domains (`example.org,lab.example.org`). Passwords are hashed with scrypt; a session is an
HttpOnly cookie whose token is stored only as a hash; sign-in attempts are limited per address. Accounts live in one
SQLite file (`outputs/_prove.sqlite`, or `PROVE_DB`), with no database server to run.

**Several users at once.** Measuring, revising and moving run as jobs: one per paper at a time, several papers at once
(`PROVE_JOBS`, default 2, since each loads detector models of a few GB). More wait in line and show their place.
Drafting runs `PROVE_WRITERS` papers at once per worker (default 2), and more worker processes, on this machine or
others, can join the same Redis queue. A running job survives a server restart.

## Your API keys

Each person uses their own keys. Open **Settings** in the web app and paste at least one model key (Gemini and Groq
have free keys; Claude, OpenAI and OpenRouter work too); Semantic Scholar and OpenAlex keys are optional. The keys are
saved only in that browser and sent with each request. The server never stores or logs them and never uses keys of its
own: engine processes get the asker's keys only, `.env` keys are removed from their environment, and the engine does not
read `.env` for keys when the server runs it. While a draft runs on the worker, its keys sit in Redis encrypted with a
secret that exists only in the running server's memory, and are deleted when the draft ends; after a restart they are
unreadable, so open the paper in the browser again to continue. On a server reached over a network, serve Prove over
HTTPS so the keys are not sent in the clear.

## Security

Papers, notes and fetched pages are treated as untrusted: an uploaded paper or a steered model could otherwise make
LaTeX read the server's files into a PDF, or make figure code run anything.

- **Sandbox.** LaTeX, model-written figure and analysis code, and pandoc (Word conversion) run where they can reach
  only their own folder. On Windows that is an AppContainer (the sandbox Windows gives browsers), a fresh one per run:
  it cannot read your files (`.env`, other papers), write anywhere else, or use the network; LaTeX alone may reach the
  internet for packages, never this machine or the local network. On Linux it is bubblewrap (`bwrap`), which must be
  installed. With no sandbox available, untrusted work is refused; `PROVE_SANDBOX=off` runs it unconfined, for one
  person who trusts every document. A compile that read any file from outside the paper's folder is discarded too.
- **Fetching.** Addresses taken from documents or pages are fetched only if every address the name resolves to is
  public, and the connection goes to the address that was checked, so internal services and cloud metadata stay
  out of reach.
- **The server.** With accounts off it listens only on 127.0.0.1 and refuses other addresses. It answers only to its
  own names (`PROVE_PUBLIC_HOSTS` adds yours, with accounts on), which blocks DNS rebinding; refuses writes from other
  sites and any API request a browser marks cross-site; sends a content security policy and no-framing headers; and
  keeps file paths out of error messages. Behind a reverse proxy set `PROVE_TRUST_PROXY` to its address, so client
  addresses cannot be forged.
- **Limits.** Imports, exports and other heavy requests run a few at a time (`PROVE_HEAVY`, default 3) and one at a
  time per person; starting papers, measurements, revisions and moves is capped per hour. Uploads are capped in size
  and number. With accounts on, a finished paper is mailed only to the person's own address.

Still to do for a hosted service: compute in containers per tenant, Postgres instead of SQLite, backups, an audit log
of paper actions, single sign-on, and per-user model budgets.

## Where to submit (Scores tab)

**Suggest journals** finds the journals that publish the work closest to the paper, from every publisher (a
publisher's own finder shows only its own), through OpenAlex. Each comes with a fit score (its share of the closest
recent articles), open access, APC in USD, h-index and mean citations per article over two years, plus examples of the
close work it published, and a note when Prove has a template for that publisher. Filter by open access or a
highest APC. Quartiles are not shown: OpenAlex does not publish them. When OpenAlex's free daily limit is used up, the
journals come from Semantic Scholar without those facts. A free `OPENALEX_API_KEY` raises the limit from about 100
to about 1,000 lookups a day; it is worth adding. `python -m prove.journals <run folder> [--open-access] [--max-apc N]`.

## Letters (Revise tab)

- **Response to reviewers.** Paste the journal's reviews (or leave it empty to answer Prove's own review). Each comment
  is matched to the changes the agents made and kept, and the letter quotes the revised text word for word from that
  record, with its version. A comment no kept change answers gets a `[TODO]` for you; the letter never claims a change
  that was not made.
- **Cover letter.** Written from the paper (its title, contributions, and how it differs from the closest prior work),
  fact-checked against the paper; declarations only you can make are `[TODO]`.

Both download as Word files. `python -m prove.letters <run folder> cover [--journal "Name"]` or
`response [--reviews file.txt]`.

## Language check (Scores tab)

Grammar, punctuation, spelling and style issues from LanguageTool's free public API, with suggestions. Words the paper
uses repeatedly (technical terms), acronyms and LaTeX are not counted, so a methods section is not buried in false
"spelling errors". Nothing is changed. Some company networks block LanguageTool; the check then says so.

## Not built yet
Billing and subscription plans; organisations and shared papers between users; single sign-on.

## Bringing in a paper you already have

New paper → **Import a paper you have** takes a Word file (.docx), a PDF, LaTeX (a .tex, or a .zip of the
project), Markdown (.md) or plain text (.txt). The paper becomes a run like any other: measure it, revise it, move it to
another venue.

- **Nothing is rewritten.** Words, numbers, tables, figures and references come across as they are. After
  the import, every sentence of the original is looked for in the new PDF, and any that are missing are listed.
- **Word and LaTeX are copied exactly**: equations, tables, figures with their captions, citations linked to the
  reference list. LaTeX keeps its `\input` files, figures and .bib; a .zip may not reach outside its own folder.
- **PDF is the weakest source.** Title, authors, sections, figures, tables and references are recovered from the
  layout. Displayed equations and tables the layout hides are read from the page image and kept only when they match
  the PDF's own text (see "Your documents as notes"); the rest comes across as plain text, and the import says how many.
- **References** are parsed from the list. Tick "Look up each reference" and each one is matched in Semantic
  Scholar (same title and year) so the venue's style can format it; one that is not found is kept word for word.
- **Markdown** goes through pandoc, sandboxed, with raw LaTeX and HTML turned off (they come across as text, never
  as commands). YAML front matter gives the title, authors and abstract; otherwise a single `# ` heading is the title.
  Lists, emphasis, `$maths$`, tables and a References section come across. Pictures it only links to are left out
  and listed.
- **Plain text**: the first short line is the title; headings are recognised when numbered (`2.1 Participants`),
  in capitals, underlined, or a usual section name (Abstract, Introduction, References); lines wrapped by hand are
  joined again; one reference a line (or `[n]` / `n.` starting each) under References.
- An imported paper has no notes, so the fact checks compare a change with the paper itself: a revision may
  restate what it says but not add to it.

From the command line: `python -m prove.importer <file> [--no-lookup]`.

## Word documents

Results → **Word document** downloads the current version as .docx, made fresh each time: numbered sections,
figures and tables with their captions, equations as real Word equations, numbered citations and a reference
list (author-year where the venue uses it). Cross-references become their numbers. After it is made, every
sentence is looked for in the Word text. From the command line: `python -m prove.word <run folder>`.

## Tests

Everything at once (Python lint with ruff, the TypeScript check, every Python and server test, the web build):

```powershell
npm run verify
```

The same runs in CI on every push (`.github/workflows/ci.yml`), once this folder is a git repository.

To try the app without spending model quota, set `$env:PROVE_ENGINE = "tests.fake_engine"`
before `npm start`.

## While a paper is being written

- **Readiness check**: beside the outline, a reviewer lists tests or details that would strengthen the paper. Answering is optional and writing never waits; unanswered items are counted as gaps in the review.
- **Instructions**: anything typed in "Tell the writer something" is read before the literature, writing and review stages and overrides the venue template where they conflict.
- **Auto-pause and resume**: if the model quota runs out or the service stops answering, the run pauses (exit code 75), retries by itself after the suggested wait, and reuses every finished answer, so no tokens are spent twice. Token use and reuse are in `usage.json` and shown in Checks.
- **Time left**: a range from your earlier papers of the same kind, or typical times before the first.

## Your data files

Add raw results as CSV, TSV, Excel (.xlsx), JSON or Parquet files (New paper → Data files, or `raw_materials/data/` from the command line), up to 10 files of 50 MB each. With data files, the experiments box can be left empty.

Before the outline, Prove analyses them:

1. Each file is described by code: columns, types, ranges and the first rows. The model sees only that description.
2. A model writes pandas / numpy / scipy code that reports findings, tables and chart data through three helpers. It runs a statistical test only if your notes ask for one or the data has repeated samples per group, and it must say which test it used.
3. The code runs in a separate Python process on copies of the files, with a 3-minute limit. It has no network, cannot start other programs, cannot write or delete anything outside its own folder, and gets none of your API keys. If it fails, the model sees the error and tries again, three attempts in all.
4. A reported number that is written into the code and is not in the data (a typed-in "result") is dropped.

What is left becomes your notes, under "Results computed by code from the author's data files" (`raw_materials/data_results.md`). So the writer, the reviser and every number check in Prove treat these numbers exactly like numbers you wrote, and nothing else. Charts from the data are drawn by the same code as every other chart and can be edited in Results → Figures. The analysis code is kept in `data_analysis/analysis.py` with the file descriptions and results: read it before you submit, because a wrong analysis computes wrong numbers just as faithfully. `.xls` files must be saved as `.xlsx` first.

## Figures

Stage 3 draws figures without an image model. A planner proposes up to four figures from your notes: architecture or workflow diagrams (boxes and arrows laid out by code) and bar or line charts. A chart is refused if any plotted number is not in your notes, and a caption never states numbers of its own. The specs are saved in `figure_specs/` so a figure can be redrawn (colours, size, wording) without a model call. Figures you supply are kept, and placeholder boxes written by a weak model are replaced by the real files. Turn this off with `--auto_figures false`; `--use_plotting true` still uses the older model-written plotting code.

### Changing figures after the paper is done

Results → Figures shows each figure next to its controls: caption, chart type, linear or log scale, colours (colour-blind safe, greyscale, warm, cool), one column or full width, titles and axis labels, and the text of each diagram box. **Apply and rebuild** redraws the figure from its saved spec, updates the LaTeX and recompiles the PDF with no model call. **Undo last change** steps back one change at a time. A chart's numbers can never be edited here; a change that does not draw or compile is rolled back and the paper stays as it was. Images you supplied only allow a caption change. The same operations are available from the command line: `python -m prove.export figures|figure-edit|figure-undo`.

## Measuring a paper (Scores tab)

Results → Scores measures a finished paper and changes nothing. Each result says which version of the text it measured and what it could not see.

- **AI signal**: one combined detector that runs on your machine: a logistic model on 16 writing habits (`prove/lab/style.py`: sentence-length variety, stock words, long abstract words, transition openers, first person, trailing ", enabling ..." clauses, abstract nouns, "This" openers and others) plus two open neural detectors (desklib and the 2019 OpenAI RoBERTa detector). Its alarm level is set on development papers only; passages under 120 words, and scores just under the line, count as "uncertain" and are never called AI. Measured on 56 held-out papers (2010-2021 arXiv, 223 human passages, 401 AI passages by five free models; `benchmarks/ai_detection_eval.json`, 95% paper-bootstrap intervals): **4.9% of human passages flagged (1.3-9.0%)**, 71% of generic AI text caught (63-78%), and **28% of AI text written from notes the way Prove writes (20-36%)**. Its score separates human from AI passages better than before (AUROC 0.97 generic, 0.89 from notes; catch rate at a 5% false-alarm level 88% and 40%). The detector it replaces flagged 10.3% of human passages on the same test papers (5.4-15.2%), not the 15% earlier reported on 4 papers, and caught 35% of from-notes text; its "74% caught" figure came from 21 passages and is withdrawn. Known gaps: text after Prove's humaniser and model-paraphrased human text were not measured (the free models ran out of quota first); abstracts are flagged more often than other sections; a low score does not mean commercial detectors will pass the paper. Each flagged passage says which habits pushed it. Features that only reflect how test texts were made (parentheses, digits, "e.g.") are left out on purpose, so the humaniser never learns to add them. Rebuild with `python -m benchmarks.ai_detection_data` and `python -m benchmarks.ai_detection_eval score`, then `--write`.
- **Text overlap**: each sentence is looked up by exact phrase in OpenAlex, Europe PMC (open-access life-science full texts) and Wikipedia, and by meaning in Semantic Scholar; cited and matching papers on arXiv are compared in full. Every sentence is also compared, by meaning, with the papers it cites, which is where a too-close paraphrase usually comes from. The sources the sentences lead to most often are opened in full (open-access PDF, or the publisher page and the PDF it names; never a private address) and compared sentence by sentence, which also catches copy-and-edit: a sentence sharing a third or more of its 5-word sequences with a source. Each source gets a verdict decided by code (copied, paraphrased, or a one-sentence coincidence) with the matching passages side by side, and copies of the same text are listed under the original. All free; answers are cached. Ideas taken from the Sankalan plagiarism checker are listed in `docs/sankalan-plagiarism-review.md`. A **whole-paper paraphrase check** (`prove/lab/paraphrase.py`, `discover.py`, `align.py`) handles rewordings that rename the method: a model describes the paper in standard terms (queries, neutral claims, the paper's own names), five free lanes search for the source (Semantic Scholar search and full-text snippets, arXiv, OpenAlex, Crossref), the closest candidates are opened in full and every sentence is aligned by meaning, with two-sentence windows (merged or split sentences) and names only one side uses made neutral; a source counts as paraphrased only with enough aligned sentences in the source's own order. A model judge's label is advisory: it tips weaker aligned evidence, and its "same idea" label (no matching sentences, basis "judgement", check by hand) is shown only for the closest candidate, with a close abstract, when the paper never names it. **Measurement status:** a whole-paper benchmark that is a superset of Sankalan's synthetic suite, split into dev and a held-out test split, is in `benchmarks/plagiarism_suite.py` (cases cached in `plagiarism_suite_cases.json`); with the shared Semantic Scholar key heavily throttled a paper took 4 to 15 minutes, and only 3 dev cases (verbatim, 3/3) were measured before the deadline. The whole-paper thresholds are not yet calibrated and the test split has not been run, so no paraphrase detection rate is claimed yet; see `benchmarks/plagiarism_bench.json`.
- **Closest prior work**: what it already did, what is different here, and whether you cite it.
- **Venue review**: a panel of three reviewers on the venue's form (`templates/<venue>/review.json`, or a general form). Where more than one model provider is configured, the reviewers are led by different providers (with Gemini and Groq keys: two Gemini, one Groq), so one model's blind spots are not repeated three times; the card says which model each used. Quotes that are not in the paper are dropped. Then each reviewer checks the others' points against the paper, without knowing who raised them, and confirms or rejects each. A point most of its readers reject is shown apart as disputed, never deleted. The card shows each rating and how far apart they are; the arithmetic is done in code. A review is reused when only the layout changed (the words are the same), so measuring again after a layout fix costs no model calls.
- **The review is a full peer review.** Each reviewer scores every criterion against fixed anchors (the lowest means a flaw that alone sinks the paper at this venue) and justifies each score in one sentence. Each weakness names its section and category (soundness, novelty, clarity, reproducibility, literature, significance, ethics, presentation), quotes the paper, and says what would resolve it. Journals are reviewed on a journal form (significance, originality, rigour, validity, reproducibility, literature, clarity; reject, major revision, minor revision, accept). Then the handling editor writes a summary and a revision plan in order: **must**, **should**, **could**. Every item names the reviewer points it answers, and code checks that: an item that answers no point is dropped, and a major point the editor leaves out is added as a must-fix. A panel that ended up on one model family says so.
- **Version 5: numbers fitted to real decisions.** Each criterion is scored against concrete anchors (what a low, middle and high score look like; the idea of anchoring every level comes from Sanakalan's council rubric), each reviewer answers seven evidence checks (claims tested, baselines, ablations, statistics, breadth, limitations, reproducibility; a "yes" must quote the paper or it counts as "partly") and estimates the chance of acceptance. Reviewers read the paper double-blind (authors, affiliations and acknowledgements are removed) and lead with different models of one provider where several are available. A small logistic model fitted on development papers turns the criterion scores and the number of confirmed major weaknesses into a chance of acceptance and, on the ICLR form, a calibrated rating; the raw panel mean is kept beside it. On other venues the chance is a relative signal only. Pairwise comparison with reference papers of known outcome (in both orders, to cancel position bias) is built in but not yet measured. `python -m prove.lab.review_check evaluate <iclr_papers.json>` builds a development set and a held-out test set from ICLR 2026 (first arXiv versions posted before the decisions) and measures everything; a review costs about 80,000 tokens in 7 calls.
- **Review report** (Results → Review report) is one Word document with the review, the revision plan, why each score, every measurement, the desk check, what only you can do, and every version with its scores. Written by code from what was measured; no model is called. `python -m prove.report <run folder>`.
- **Closest prior work** ranks candidates with a small local sentence model. SPECTER2, a model trained on scientific papers, was compared on the same task (finding the papers a paper really cites among same-topic papers it does not); on 18 papers across 12 fields its base model did no better (mean average precision 0.335 against 0.344, recall at 10 0.256 against 0.283), so it was not adopted. Its query adapter could not be tried: it needs a package that pins an older transformers than the detectors use. Rerun with `python benchmarks/novelty_embedders.py`.

Set up once (about 4.3 GB of models, then the app works offline for the AI signal):

```
pip install --require-hashes -r requirements-lab.lock
python -m prove.lab.models
```

From the command line: `python -m prove.lab <run folder> [--only ai_signal,overlap,novelty,review] [--venue iclr2025]`. A free `OPENALEX_API_KEY` in `.env` raises exact-phrase lookups from about 100 to about 1000 a day. Paper text is sent to OpenAlex and Semantic Scholar sentence by sentence, and to your model provider for the last two measurements.

How good the instruments are is itself measured: `python -m prove.lab.calibrate` (detectors, results in `prove/lab/calibration.json`) and `python -m prove.lab.review_check` (reviewer against real ICLR 2026 reviews, results in `prove/lab/review_check.json`). None of this predicts Turnitin, iThenticate, GPTZero or Originality.ai.

## Fast drafts

New paper → Depth → **Fast** (the default) gives a first PDF in minutes instead of 15 to 60:

- The literature search and the figures run at the same time.
- Every section is written at the same time, one model answer each, instead of one long answer for the whole
  paper. Each writer sees the whole outline and what the other sections cover; a short pass afterwards makes
  terms consistent across sections.
- There is no review-and-rewrite loop before the PDF. When the draft is done, the app starts the reviser on it
  (the same one as the Revise tab): small checked edits, each kept only if it passes the gates, each a version.

Sections written separately can still repeat each other a little; the review that follows catches most of it.
Quick and Thorough work as before. From the command line, add `--fast`.

A model that does not answer is now given up after a few minutes (7 for writing, 2 for short questions) and
the next one is tried, with a line in the log; no single call can wait more than 25 minutes in total.

## Revising a paper (Revise tab)

Results → Revise turns the scores into a plan and carries out the parts a program can do honestly.

- **The plan comes from a fixed rule table** (`prove/revise/policy.py`): copied text, page limit, reviewer points that better writing can answer, close work you do not cite, limits the paper should admit, points that need new results, and AI signal. The same scores always give the same plan, and each step names who acts: an agent, the lab, or you.
- **The reviser edits only the sentences concerned.** It returns exact find-and-replace patches; a patch that is not found exactly once, or that would drop a citation, label or section break, is discarded.
- **A detail the notes lack becomes a placeholder.** If answering a point needs something only you know (an encoder, a dataset size), the reviser writes `[TODO: …]` where it belongs instead of inventing it. Placeholders are a must-fix item in Venue rules until you fill them.
- **A change is kept only if it passes every gate:** nothing added that your notes or the paper do not already say (including analyses: a new t-test, p-value, confidence interval, bootstrap, cross-validation, grid search, ablation or number of runs must already be in your notes); an independent check agrees each targeted point is answered; the paper compiles and gets no longer (or stays within the venue limit); flagged AI text does not rise by more than 5 points. Otherwise the paper stays exactly as it was, and the reason is shown.
- **Close papers you do not cite are added, not invented.** The reference is built from the published record in Semantic Scholar (same title, authors, year, and a DOI or arXiv number), never by a model. The new sentences may say only what that paper's abstract and your paper say, and sentences of yours that the new reference contradicts are corrected. Read each paper yourself before submitting.
- **Text that matches a published paper is reworded and credited.** If the idea is the source's, the sentence must cite it; new words alone would still be plagiarism. Numbers and meaning must stay the same. What cannot be fixed this way comes back to you with the reason.
- **Points that need new experiments are never rewritten away.** They go on your list. The reviser can only make the paper say those limits plainly.
- **Every change is a version** in `<run>/versions/` with its PDF and scores. Restoring saves the current text first, so a restore can be undone.
- **An undo is offered when the review gets worse.** After a run the review is measured again. If it now leans to reject, the rating falls by 5% of its scale or more, or major points rise, the run says so and offers to restore the version from before it. Nothing is undone by itself: one review is noisy, so you decide.

- **Stock filler never reaches a draft.** The drafting prompts carry the same writing rules, and a fixed pass (no model) removes filler openers ("Furthermore,", "It is worth noting that"), "utilize", "leverage", "in order to", "delve into" before the first compile; maths, citations and commands are locked.
- **The humaniser rewrites what the AI signal flags, and only the style.** Each flagged paragraph is rewritten with the specific habits that flagged it as instructions (for example "many long, abstract words: use shorter, concrete words"), and the rewrite is kept only if those signals drop. It takes the paragraphs the calibrated detector scores above its alarm level, most machine-like first (at most 8 per run). Citations, references, labels, maths, numbers and LaTeX commands are locked as tokens before the model sees the text, and each must come back exactly once. A rewritten paragraph is kept only if it is 0.6 to 1.3 times as long, means the same (sentence-model similarity 0.88 or more), is no harder to read (Flesch reading ease), adds nothing your notes or the paper lack, and scores lower on the detector. Otherwise it is tried once more with the reason, then left as it was. Then the whole paper passes the shared gates above. It does not try to beat commercial detectors, and it cannot see what they see: on papers Prove writes from detailed notes the open detector rarely fires, so the humaniser often has nothing to do. If a venue asks how AI was used, say so; the desk check keeps asking.

- **Make it submission-ready** revises in rounds until the paper meets measured targets: no desk-check blockers, no sentence copied word for word, no more text flagged as AI than in human papers (their level plus 5 points), and no major review point that better writing could answer. Between rounds only the free instruments are measured; the review, which costs model calls, is measured once at the end. It stops when every target is met, a round keeps nothing, the targets stop improving, or 1,500,000 model tokens are spent, and a scoreboard shows what each round bought. A fast draft gets two rounds of this automatically. `python -m prove.revise <run folder> ready [--rounds 3]`.
- **A run has limits, so it cannot loop or spend a day's quota:** at most 12 steps (`PROVE_REVISE_MAX_STEPS`), at most 600,000 model tokens (`PROVE_REVISE_TOKENS`), and it stops after 3 refused changes in a row, since the rest most likely needs you. Each stop says why; run it again to continue where it stopped.

From the command line: `python -m prove.revise <run folder> status | run [--rounds 3] | restore <n>`.

## Journals

Two journal venues are built in, next to the conferences: **IEEE Transactions / IEEE Access** (IEEEtran journal layout,
14 pages assumed, abstract 150 to 250 words, data availability statement) and **Elsevier journal** (elsarticle, abstract
at most 250 words, 1 to 7 keywords, competing interests, author contributions and data availability statements). Add the
journal's own author guidelines on the paper's Venue rules to apply its exact limits. Journal venues are reviewed on the
journal form. Springer Nature's class is not freely redistributable: use "Your own template" with the journal's template
zip and pick the Springer Nature rules.

## Model providers

Gemini and Groq keys are enough. On Groq's free tier a request is limited to about 4,800 tokens, smaller than most full
papers, so reviews of a full paper run on Gemini and the review says the panel is one model family. For a mixed panel, add
a key for a provider with a larger limit and name its models in a chain, for example
`MISTRAL_API_KEY=...` and `PROVE_REFLECTION_MODELS=gemini:gemini-3.5-flash,mistral:mistral-large-latest`. Supported:
`gemini`, `groq`, `anthropic` (Claude, through the Messages API, `ANTHROPIC_API_KEY`), `openai`, `openrouter`,
`mistral`, `cerebras`, `deepseek`. Gemini and Claude models read images; Claude also reads PDFs.

The default chains end with Claude (`anthropic:claude-opus-5-5` for writing and review, `anthropic:claude-haiku-5-5`
for fast work), so with an Anthropic key it takes over when the free models are busy. To lead with it, name it first,
for example `PROVE_WRITER_MODELS=anthropic:claude-opus-5-5,gemini:gemini-3.8-flash`.

**Fallback.** A model whose provider has no key is skipped without a request. A busy model (HTTP 5xx, or Claude's 529
"overloaded") rests for its `retry-after` and the next one answers; a rate limit (429) waits for its cooldown; a key the
provider refuses (401/403) takes all of that provider's models out of the run; a provider that cannot be reached rests
all its models for 30 s; an answer cut off at its length limit, or declined, counts as unusable and the next model is
tried. When every model has failed, the error lists why each one did.

## Known limits

These are limits of what any tool can see, not settings:

- **Plagiarism:** Prove searches public sources (OpenAlex, Semantic Scholar, arXiv full texts). Turnitin and iThenticate
  also search private databases of submissions and paywalled journals that nobody else can query, so a journal's check can
  still find a match Prove could not.
- **AI detection:** the humaniser is steered by two open signals calibrated on human papers (see AI signal). Commercial detectors are
  closed and change without notice; no tool can promise a pass, and most journals ask you to disclose AI use anyway.
- **Acceptance:** the review was compared with real ICLR 2026 reviews and decisions (`prove/lab/review_check.json`). On 35
  development papers (18 accepted), version 5's calibrated chance ranks an accepted paper above a rejected one 76% of the time
  (leave-one-out; version 4 on the same papers: 71%), calls accept or reject right for 63% (version 4: 60%), agrees with the
  real mean rating at a rank correlation of 0.58 (version 4: 0.48) and misses the real mean rating by 0.46 points on ICLR's
  0-10 scale (version 4: 0.97). It raises about 11% of the points real reviewers make (one real reviewer raises 13% of the
  others'). These are development numbers: the held-out test run (40 papers) has not been made yet, because the free model
  quota ran out, so treat the chance as a rough guide. Points that need new experiments stay on your list.
- **Reading pictures:** equations and tables in PDFs need a Gemini key with quota left; without one they stay plain text
  and the notes say so.

## Venue rules and moving a paper (Scores tab)

**Venue rules** is the desk check editors run before a paper reaches reviewers. Rules come in layers: `templates/_profiles/base.json` (every rule and its default), a publisher profile (`ieee-conference`, `springer-lncs`, `springer-nature`, `elsevier`, `acm`, `article`), then the venue's `templates/<venue>/rules.json`, which holds only what differs (`"extends"` names the profile; a key ending in `+` appends to a list). Adding a journal is a short file. Each venue's rules cover the page limit and whether references count, abstract length, keywords, anonymous review, caption placement, table rules, the required AI-use statement and the similarity limit; everything else comes from the venue's own `template.tex`. The paper is compiled and checked on the PDF and the LaTeX log: class and packages, columns, body font size, line numbers where the venue asks for them, that every sentence of the source made it into the PDF, the order of the sections, floats placed near their first mention and not after the conclusion, an author name left in the PDF's own metadata for double-blind venues, margin or spacing changes, pages, paper size, embedded fonts, unresolved references and citations, text or tables running into the margin, abstract and keywords, author names for double-blind venues, acknowledgements, captions, figures the text never mentions, expected sections, required declarations (funding, competing interests, ethics approval, consent, data and code availability, author contributions), figure, table and reference counts, and `[TODO]` placeholders left in the text. A check that cannot be run says so; it never counts as a pass.

**The venue's own guidelines.** Add the call for papers or a journal's author guidelines (a link, a PDF or pasted text), or your own requirements ("my supervisor wants at most 11 pages"). A model proposes rules from a fixed list of 20 settings, each with the sentence that states it. A rule is kept only if that sentence really is in the source and, for a number, the number is in the sentence; the others are listed as left out, with the reason. The rules are then compared with the built-in ones, by code:

- **same as built-in** or **added** (fills a gap, for example a required Data availability statement);
- **your stricter limit**: you asked for less than the venue allows, which satisfies both, so it applies;
- **your call**: the sources disagree (the venue's guidelines against the built-in rules, or your limit looser than the venue's). The venue's guidelines are recommended until you choose, and your choice is remembered until the values in play change.

They are kept in `<run>/venue_requirements.json` and apply to the desk check and the template checker. A missing declaration gets a heading with a `[TODO]` placeholder; only you can write it. Web pages that load their text with scripts can look empty; use a PDF or paste the text. Only public web addresses are read.

The **template checker** (a step in the Revise plan) fixes what it can without changing what the paper says:

- **Mechanical repairs:** restores the template's preamble (which also restores its columns and font size), moves a float to just after the paragraph that first mentions it, clears the author from the PDF's metadata for double-blind venues, removes margin and spacing changes, scales wide tables to the column, moves captions, replaces vertical table rules, hides author names and acknowledgements for double-blind venues, removes citations with no reference entry, and adds an AI-use statement where the venue requires one. Read that statement; it says you checked every claim.
- **Model repairs:** shortens text to the page limit, rewrites an over-long abstract, writes missing keywords from words already in the paper, and adds a reference to figures the text never mentions.
- **Gates:** a model repair may add no number, citation, analysis or claim (the same fact check as the reviser), and a trim may drop none (or any section, table, figure, equation or label). Every change must compile and may not break a check that passed. Otherwise the paper stays as it was. Every kept change is a version you can restore.

What it never does is pad a paper to a page minimum or invent author names; those go on your list.

**Move to another venue** lays the same paper out in another venue's template as a new paper. It sets the class, author block (anonymous for double-blind venues, with the names kept in `moved.json`), reference style (`\citet` becomes "Smith et al.~\cite" where the venue has no natbib), columns (wide figures and tables span both columns, single-column figures are resized), and then runs the template checker. The original paper is not changed.

From the command line:

```
python -m prove.formatting <run folder> check
python -m prove.formatting <run folder> fix [--no-models]
python -m prove.formatting <run folder> move iclr2025 [--no-models]
python -m prove.formatting <run folder> rules add guidelines --url https://…/submission-guidelines
python -m prove.formatting <run folder> rules add author --text "Keep the abstract under 180 words."
python -m prove.formatting <run folder> rules choose <fingerprint> --value 200
```

**Your earlier versions.** The overlap and prior-work checks leave out any source titled like this paper and list what they left out. If you posted an earlier version under another title (a preprint, a workshop version), name it under "Your earlier versions of this paper" (`<run>/own_versions.json`). List only versions of this same paper: venues count reuse of your other published papers as overlap.

The rules are only as good as the venue's published instructions. ICIPTM's 6-page limit is an assumption (its files state none) and is marked as such. The venue's own checks (IEEE PDF eXpress, iThenticate) are not run here.

## Operations

How to run Prove for more than one person: what to set, where the data lives, how to back it up, upgrade it and rotate
its keys.

### Settings (environment, or `.env` in the project folder)

| Variable | Default | What it does |
|---|---|---|
| `HOST`, `PORT` | `127.0.0.1`, `8600` | Where the API listens. Any address but loopback needs `PROVE_AUTH=on`. |
| `PROVE_AUTH` | `off` | `on`: accounts and sign-in. Off: one local administrator, loopback only. |
| `PROVE_SIGNUP` | empty | Who may sign up on the web: empty (nobody), `open`, or email domains. |
| `PROVE_PUBLIC_HOSTS` | empty | Host names the server answers to besides localhost (accounts on only). |
| `PROVE_TRUST_PROXY` | off | The reverse proxy in front (addresses, ranges or `loopback`). |
| `REDIS_URL` | `redis://127.0.0.1:6379` | Queue and events. With a password: `redis://:PASSWORD@host:6379/0`, or `redis://user:PASSWORD@host:6379` with Redis ACLs; `rediss://` for TLS. Percent-encode special characters in the password (`@` is `%40`). |
| `PROVE_PREFIX` | `prove` | Redis key prefix, so two instances can share one Redis. |
| `PROVE_OUTPUTS` | `./outputs` | Paper folders. |
| `PROVE_DB` | `<outputs>/_prove.sqlite` | Accounts, sessions, owners, audit log and saved server state. |
| `PROVE_JOBS` / `PROVE_WRITERS` / `PROVE_HEAVY` | 2 / 2 / 3 | Lab jobs, papers being written, and imports/exports at once. |
| `PROVE_LOG_LEVEL` | `info` | `debug`, `info`, `warn` or `error` for the API's JSON log. |
| `PROVE_METRICS_TOKEN` | empty | A secret of at least 16 characters that lets a scraper read `/api/metrics`. |
| `PROVE_SANDBOX` | `on` | Leave on: LaTeX, pandoc and generated code run confined. |
| `GEMINI_API_KEY`, `GROQ_API_KEY`, `ANTHROPIC_API_KEY`, ... | | Model providers; see "Model providers". |
| `SEMANTIC_SCHOLAR_API_KEY`, `OPENALEX_API_KEY` | | Literature search limits. |
| `SMTP_EMAIL`, `SMTP_PASSWORD` | | The finished-paper email. |

On Linux, the sandbox (bubblewrap) needs unprivileged user namespaces. Ubuntu 24.04 restricts them through AppArmor;
allow them with `sudo sysctl -w kernel.apparmor_restrict_unprivileged_userns=0` (and a file in `/etc/sysctl.d/` to keep
it), or give bubblewrap an AppArmor profile that permits `userns`.

### Where the data lives

- `outputs/<paper id>/`: everything about one paper: notes, LaTeX, PDF, reviews, `lab_report.json`, versions, and
  `validation_ledger.jsonl` (below).
- `outputs/_prove.sqlite` (with `-wal` and `-shm` beside it while the server runs): accounts (scrypt-hashed
  passwords), sessions (only token hashes), who owns which paper, the audit log, the lab's waiting line, venue moves,
  job failures and busy markers.
- `outputs/_busy/`: a lock file for each running lab job. `outputs/_intake/`, `outputs/_imports/`: temporary.
- `.cache/`: downloaded models, model answers and search results. It can be deleted; it is filled again (the lab
  models with `python -m prove.lab.models`, pinned to fixed revisions).
- Redis: the paper queue and live events only. Losing it loses nothing permanent; a queued paper can be resumed.
- `.env`: secrets. Keep it out of backups that others can read, and never commit it.

### Health, logs, metrics and the API

- `GET /api/health` (open): `{"ok", "redis", "worker"}`; HTTP 503 when Redis does not answer, `worker: false` when
  no worker's heartbeat is fresh. Use it for uptime checks.
- The API logs one JSON line per request with a request id, the route, the status and the time taken; cookies are
  never logged. Each reply carries `X-Request-Id`; a caller's own `X-Request-Id` (a plain token) is kept, so a
  proxy's id follows the request through.
- `GET /api/metrics`: Prometheus text, for administrators, or for a scraper with
  `Authorization: Bearer <PROVE_METRICS_TOKEN>`: requests by route and status, time spent, the paper queue by state,
  lab jobs running and waiting, papers, accounts, sessions, and whether Redis and the worker are up.
- `GET /api/docs`: the API reference (Swagger UI, served from this server; it works under the app's strict content
  policy). The OpenAPI document is `GET /api/openapi.json`. Both are open; every other route still needs sign-in.
- `GET /api/audit` (administrators): the latest audit entries. Recorded: sign-up, sign-in, password changes, and
  every paper created, imported, downloaded, moved, revised, restored or deleted, with who and when.
- `GET /api/runs/:id/ledger`: the paper's validation ledger: each check that ran (desk check, overlap, AI signal,
  review, language, novelty), on which version of the text, with which instrument version, its result, whether it
  passed, and when. It is appended to by the lab and never rewritten; each line holds the hash of the line before, so
  `"intact": false` shows that the file was edited.

### Accounts, passwords and erasure

- Administrators are made on the server: `npm run accounts -- add <email> "<name>" --admin`.
- `POST /api/auth/password` with `{"current", "password"}` changes a password and ends every other session of the
  account. Expired sessions are purged at start and every hour.
- `DELETE /api/runs/:id` (the owner or an administrator) erases a paper: its folder, ledger, owner record and saved
  state. Cancel a paper that is still being written first. The audit log keeps only the id, who deleted it and when.

### Backups and restore

```
npm run backup                                  # -> backups/prove-<UTC time>/  (or: node scripts/backup.mjs <folder>)
node scripts/backup.mjs verify backups/prove-20261213T100000Z
```

A backup is the database, copied online and consistently with SQLite's backup API (safe while the server runs), plus
`outputs.tar.gz` of every paper folder, and `manifest.json` with SHA-256 sums and the schema version. `.env` and
`.cache/` are not included. Copy the backup folder off the machine; run it daily (Task Scheduler, cron or a systemd
timer).

To restore: stop the API and the worker, then

```
node scripts/backup.mjs restore backups/prove-20261213T100000Z          # refuses if outputs/ already has data
node scripts/backup.mjs restore backups/prove-20261213T100000Z --force  # overwrite
```

It verifies the sums first, unpacks the papers into `PROVE_OUTPUTS` and puts the database at `PROVE_DB`. Restore with
the same or a newer version of Prove: a newer version migrates the restored database on start.

### Upgrades and migrations

1. Back up (above).
2. Stop the server (`npm start` runs the API and the worker; stop both).
3. Update the code, then `pip install --require-hashes -r requirements.lock -r requirements-lab.lock` and `npm ci`.
4. Start it. The database schema is versioned (`schema_version` table); missing migrations are applied once, in order,
   each in its own transaction, before the server listens. The log says nothing when there is nothing to do.

A database written by a newer version is refused ("newer than this code"), never changed: to go back to an older
version, restore the backup you made before the upgrade. Migrations are listed in `server/accounts.ts` (`MIGRATIONS`):
add new ones at the end, never edit one that has shipped.

### Key rotation

- **Model and service keys** (`GEMINI_API_KEY`, `ANTHROPIC_API_KEY`, ...): create the new key at the provider, put it in
  `.env`, restart, then revoke the old one. A refused key only takes that provider's models out until the restart.
- **Redis password**: set the new password in Redis (`CONFIG SET requirepass`, or a new ACL user beside the old one),
  update `REDIS_URL`, restart the API and the worker, then remove the old password.
- **`PROVE_METRICS_TOKEN`**: set a new random value (for example `node -e "console.log(require('crypto').randomBytes(24).toString('hex'))"`),
  restart, update the scraper.
- **Sessions**: a password change ends that account's sessions. To sign everyone out, stop the server and run
  `DELETE FROM sessions;` on the database (for example with `sqlite3 outputs/_prove.sqlite`).
- **SMTP password**: as for model keys.
