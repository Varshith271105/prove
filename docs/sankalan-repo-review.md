# What Prove can take from the Sanakalan repo

Reviewed: https://github.com/shobitsai/Sanakalan, one commit (`4fd7009`, 12 Dec 2026, by shobitsai). The read was of the code, with key claims spot-checked.

Sanakalan is the team's "Sankalan 2.0" build of the architecture PDF. It takes an existing paper and runs it through these stages: requirements, plagiarism, an LLM council review, revision, optional humanisation, formatting, validation and approval. It is a FastAPI/LangGraph monolith with Postgres, MinIO, Redis, a TeX Live service and a separate similarity service.

**Licence:** the repo has no licence file, so reuse needs the authors' OK. The PaperOrchestra files inside it are Apache-2.0 (Google); anything ported from them keeps the copyright header and a "modified" note.

## Worth taking (ranked by value to Prove)

| # | Feature | Where in Sanakalan | Why it matters for Prove | Size |
|---|---|---|---|---|
| 1 | **Read any venue's rules from its guidelines (URL or PDF).** The model only proposes `{setting, value, quote}`. A rule is kept only if its quote really occurs in the source and the setting is on an allow-list. | `requirements/sources.py`, `parser.py`, `settings.py` | Prove supports 4 hand-written venues. With this, a user pastes a link and gets checkable rules, each traced to a sentence. | medium |
| 2 | **Rule conflicts.** Venue vs the author's own requirements vs the paper, decided by code, with the author's choice remembered. | `requirements/conflicts.py` | Pairs with 1: "the guideline says 200 words, your template says 250". | small |
| 3 | **Layered venue profiles** (base, then publisher, journal and article type) and **mandatory declarations** (funding, competing interests, ethics, consent, data and code availability, author contributions). | `journals/profiles/*.yaml`, `validation/checks/statements.py` | Q1 journals (Springer Nature, Elsevier) desk-reject without a Declarations section, and Prove does not check for one. Profiles also make adding a journal a 10-line file. | medium |
| 4 | **Humaniser safety design.** LaTeX, math, citations and numbers are locked as tokens, and each must come back exactly once. Numbers must match exactly, length must stay within 0.6–1.3×, meaning similarity must be at least 0.88, readability must not drop, and a failed paragraph is retried once with feedback, then left as it was. | `humanisation/protect.py`, `checks.py`, `humaniser.py` | Ready-made gates for Prove's phase 3. It is a style pass, not detector evasion; measuring its effect still needs a commercial detector key. | medium |
| 5 | **Review council structure.** Reviewers from different providers, a rubric anchored for scores 1–5, anonymised cross-review with confirm/reject votes on each other's points, disagreement shown as score spread, and arithmetic done in code. | `review/council.py`, `rubric.py` | The basis for Prove's phase 5. Prove's own improvements still apply (see "Prove is already better"). | medium |
| 6 | **Import an existing paper** (DOCX, PDF or LaTeX) and **export DOCX** (pandoc). | `documents/extraction/*`, `formatting/conversion/pandoc.py` | Prove only starts from notes. The main use case, "rejected, retarget it", starts from a finished paper, often a Word file. | medium-large |
| 7 | **Excluding the author's own published copy** (title similarity ≥ 0.90, shown to the user). | similarity-service `tools/self_match.py` | Prove's overlap check would currently flag the author's own arXiv preprint as copying. | small |
| 8 | **More desk checks:** column count and body font size read from the PDF, line numbers, section order, word, figure and reference limits, "content preserved" (manuscript tokens found in the PDF text), author names searched in the PDF for double-blind venues. | `validation/checks/layout.py`, `limits.py`, `structure.py`, `content.py` | Fills gaps in Prove's desk check. | small-medium |
| 9 | **Small guards for the reviser:** `[TODO: …]` placeholders instead of invented details, a keyword check for invented analyses (t-test, p-value, bootstrap, grid search), and an offer to undo a revision if the review score drops. | `revision/planner.py`, `reviser.py`, `workflow/stages/final_validation.py` | Cheap, and they strengthen Prove's existing gates. | small |
| 10 | **SPECTER2 for novelty.** Compares in the same space as Semantic Scholar's precomputed paper vectors, plus a query adapter for claim-to-paper search. | similarity-service `tools/vector_math.py` | A scientific-paper embedding instead of general MiniLM. It needs a benchmark before it replaces anything. | small-medium |
| 11 | **Review reuse by content hash and rubric version.** | `stages/review.py` | Saves model quota when only layout changed. | small |
| 12 | **Figure placement rules** from PaperOrchestra (figure near or before its first mention, none after the Conclusion) and the **both-orders side-by-side** paper comparison for evals. | `third_party/paper-orchestra/methods/prompts/format_agent.py`, `autoraters/sxs_paper_quality.py` | More desk checks, and a fairer way to judge "did revision improve the paper". | small |

## Prove is already better (do not replace)

- **Plagiarism.** Sanakalan's similarity service compares only abstracts. It does no sentence-level or exact-phrase matching, no full-text comparison and no OpenAlex search, has no measured detection rate, and is not connected to the backend (its adapter always says "unavailable", so plagiarism never blocks a run). Prove looks up every sentence, compares full texts and has a measured detection rate.
- **Novelty.** Sanakalan's novelty judge sees only titles and scores, never the texts, and nothing checks its claims against the paper. Prove's states shared and different points and only lists claims found verbatim in the paper.
- **Review.** Sanakalan keeps issues whose quotes are not in the paper. Its cross-review sees only the abstract. It has never been compared with real reviews. Prove drops unfound quotes and was benchmarked on 16 ICLR 2026 papers.
- **Revision gates.** In Sanakalan, numbers and claim checks only warn, and there is no judge of whether a criticism was answered and no compile, page or AI gate. Prove blocks on all of these.
- **Versions.** Sanakalan cannot restore an arbitrary version; Prove can. It also has no "move to another venue".
- **Figures and references.** Sanakalan's compiler takes one .tex with no figures and no BibTeX, and the `sn-jnl.cls` class is not shipped. Prove handles figures, BibTeX and multi-file papers.
- **Desk check.** Sanakalan has no margin-overrun-as-blocker, embedded-font, caption-placement or AI-disclosure checks.
- **Evidence.** None of Sanakalan's evals have recorded results. Its tests use fake models only.

## Not worth taking

- The infrastructure (Postgres, MinIO, LangGraph checkpoints, Docker services, a 4.5 GB TeX Live image). Prove's files and Redis do the same job at this scale.
- The similarity service as a whole. Only the self-match idea and SPECTER2 are worth taking.
- PaperOrchestra's refinement prompt line "Never explicitly state a limitation." It contradicts Prove's honesty rules.

## What was implemented (12 Dec 2026)

Items 1, 2, 3, 7 and 9, written in Prove's own code (no Sanakalan code was copied):

- **1, guidelines to rules:** `prove/formatting/guidelines.py`. Stricter than Sanakalan's: a number must also appear in its quote, a quote shortened with "..." is checked piece by piece, and a short rule counts only as a whole line. Only public web addresses are read, and every redirect is checked again. Tried on a Springer *Applied Intelligence* page: 13 rules kept, 0 dropped, all 7 declarations found. The SCRS ICCCT page loads its text with scripts, so the model correctly found nothing there; pasting the guidelines works.
- **2, conflicts:** `prove/formatting/requirements.py`. Unlike Sanakalan, a stricter limit of the author's is not a conflict (it satisfies the venue too); only looser wishes and guideline-vs-built-in differences are asked about.
- **3, layered profiles and declarations:** `templates/_profiles/*.json`, `declarations` and `no_placeholders` checks, and a fixer that adds a Declarations section with placeholders.
- **7, own copies:** Prove already left out same-title sources, but silently. Now they are listed, and the author can name differently titled earlier versions. Applies to overlap and prior work.
- **9, reviser guards:** `[TODO]` placeholders, an invented-analysis check that blocks (Sanakalan's only warns), and an undo offer when the re-measured review is worse.

## What was implemented (13 Dec 2026)

The rest of the "worth taking" list, again in Prove's own code, keeping out each weakness listed above:

- **4, humaniser:** `prove/revise/humanise.py`, the `ai_signal` step of the Revise plan. Sanakalan's gates (tokens locked and returned once, length 0.6 to 1.3, meaning 0.88, readability, one retry) plus two more: the fact check every reviser edit passes, and the calibrated detector must score the paragraph lower. Live test: a stock "AI" paragraph went from 10.4 to 8.4 on the detector with its citation, numbers, maths and table reference intact. Prove's own drafts mostly score below the alarm level, so it often has nothing to do.
- **5, review panel:** `prove/lab/venue_review.py`. Reviewers led by different providers (with the keys here, Gemini and Groq), anonymised cross-review with confirm/reject votes on the full paper (Sanakalan's sees only the abstract), disputed points shown apart instead of dropped, the spread of ratings, all arithmetic in code. Unfound quotes are still dropped.
- **6, import and Word:** `prove/importer.py` (Word through pandoc, PDF through PyMuPDF, LaTeX zips with `\input`, figures and .bib; every sentence of the source is looked for in the new PDF) and `prove/word.py` (numbered sections, captions, real Word equations, numbered or author-year references, cross-references as numbers).
- **8, desk checks:** columns, body font size and line numbers read from the PDF, section order, content kept in the PDF (sentence runs, not tokens), and the author field of the PDF metadata for double-blind venues. Columns, font size and the metadata author are fixed automatically.
- **10, SPECTER2:** benchmarked against the current model in `benchmarks/novelty_embedders.py` (find each paper's real references among 30 same-topic papers it does not cite, 18 papers, 12 fields): MAP 0.335 against 0.344 and recall@10 0.256 against 0.283, so it was not adopted. Its query adapter needs the `adapters` package, which pins an older transformers than the detectors use, so only the base model was compared.
- **11, review reuse:** keyed on the paper's words and the review version, so a layout-only change reuses the last review.
- **12, figure placement:** a float more than three paragraphs from its first mention, or after the conclusion, is flagged and moved to just after the paragraph that mentions it.

Not taken: the infrastructure (Postgres, MinIO, a TeX Live service, a separate similarity service), as planned.
