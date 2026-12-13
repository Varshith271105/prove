# Prove and Sanakalan, side by side

Compared on 13 Dec 2026: Prove as in this folder, and https://github.com/shobitsai/Sanakalan at commit c4629e9 (13 Dec
2026), which now includes the K-Rohit-Reddy/Sankalan plagiarism checker. Prove's numbers were measured here; Sanakalan's
are read from its code and README. "Not yet measured" means exactly that, not a win.

## Where Prove is ahead

| | Prove | Sanakalan |
|---|---|---|
| Writes the paper | From notes, data, Word/PDF/PowerPoint/Markdown/text, figures; in the venue's template | No (works on an existing paper) |
| AI-writing signal | Calibrated detector (desklib + writing habits + RoBERTa); held out on 56 papers: 4.9% of human passages flagged (CI 1.3–9.0%), 71% of generic AI text caught, 28% of AI text written from notes | None |
| Journal finder, letters, language check, figure editing | Yes | No |
| Accounts | Optional (`PROVE_AUTH=on`), admins made on the server, sign-up closed by default | None |
| Your own API keys | Entered in the browser, never stored on the server | Server-side keys |
| Sandbox for untrusted LaTeX and generated code | Windows AppContainer / Linux bubblewrap, fresh per run, tested against file-read, file-write and network attacks | None |
| Fetching from documents | Every address must be public; connects to the checked address | Final URL checked only |
| Tests | 511 (446 Python, 65 Node), all passing | 403 |
| Evaluation results committed | Yes (benchmarks/, prove/lab/*.json) | Not committed |

## Now level

Browser LaTeX editor with immutable versions; approve or reject each proposed edit with a word diff, final sign-off and a
decision record (author or autopilot); live updates (Server-Sent Events); dark theme; typed API with OpenAPI docs at
`/api/docs`; hash-locked dependencies and SHA-pinned CI actions; schema migrations; state that survives a restart;
validation ledger per version; DOCX export; Markdown and text import; Anthropic provider with fallbacks.

## Not yet proven, or behind

| | Status |
|---|---|
| Paraphrased plagiarism | New checker and a whole-paper suite that mirrors Sanakalan's groups (held-out split, never tuned on) are built; the run was cut short by free-API quotas. Last measured: 2 of 5 abstract-length LLM paraphrases. Sanakalan reports 5/5, tuned on its own test run. |
| General web search | Sanakalan searches the web (Tavily) with a web agent; Prove searches scholarly databases and Wikipedia only. |
| Review accuracy | Development set (35 ICLR 2026 papers): accept/reject AUC 0.755 (was 0.71), rank agreement 0.58, rating error halved. Held-out test of 40 papers not run (quota). Sanakalan publishes no review accuracy. |
| AI text after humanising or paraphrase | Not measured. |
| Deployment | Native install (by choice, no Docker); SQLite and files, one server. Sanakalan: Docker Compose, Postgres and MinIO. |
| CI | Written; runs once pushed to GitHub. |

To finish the two open measurements once quotas reset:
`python benchmarks/plagiarism_bench.py --split test --variant full` and `python -m prove.lab.review_check evaluate outputs/_exp/iclr_papers.json`.

## Not taken from Sanakalan, on purpose

A model setting the final plagiarism percentage; whole-paper SPECTER2 similarity as evidence; unfound quotes kept in
reviews; checks that only warn.
