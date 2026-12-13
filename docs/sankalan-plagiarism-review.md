# The Sankalan plagiarism checker: what Prove took

Reviewed: https://github.com/K-Rohit-Reddy/Sankalan (`PlagiarismChecker/`, commit 08bfe26, 13 Dec 2026). Its README states
the MIT licence; the repo has no licence file. Nothing was copied: the ideas below are written in Prove's own code, credited
in the files that use them.

## Taken

| Idea | Why | In Prove |
|---|---|---|
| Open the full text of the top candidate sources (open-access PDF, publisher page and the PDF it names), with every redirect checked against private addresses | Prove compared non-arXiv sources only with short snippets | `prove/lab/fulltext.py`; up to 8 sources per check |
| A near-copy measure: the share of a sentence's 5-word sequences found in a source | Catches copy-and-edit that leaves no 8-word run | `overlap.near_copies`, at 35% with 3 or more shared sequences (their 50% can only be reached by sentences that already share an 8-word run, so it adds nothing next to Prove's run check) |
| A verdict per source, decided by code: two or more copied sentences, or two or more copied or reworded ones; mirrors folded under the original | Readers want "which source, how bad, show me" | `overlap.verdicts`; Scores card and review report show the passages side by side |
| A share of words in sentences matching a flagged source | A plain headline number | `text_match_percent` |
| A planted-case benchmark with original controls | Detection rates measured, not claimed | `benchmarks/plagiarism_bench.py` |

## Not taken, and why

- **Signing in with a personal Claude subscription** for a multi-user service: a personal subscription is for one person's own use.
- **A model setting the final plagiarism percentage**: Prove's numbers are measured, never estimated by a model.
- **SPECTER2 whole-paper similarity as support for a flag**: their test (0.956 vs 0.957) and Prove's own benchmark both show it does not separate copies from originals.
- **A paid web-search key as a requirement**: Prove searches OpenAlex, Europe PMC, Wikipedia and Semantic Scholar for free.
- **A model's "same idea" judgement as a flag**: idea-level overlap is handled by Prove's prior-work instrument, which lists close papers and adds citations, rather than by an accusation.
