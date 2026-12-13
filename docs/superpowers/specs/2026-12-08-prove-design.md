# Prove — design (phase 1: PaperOrchestra parity)

## Intent
Turn a researcher's notes, results and metrics plus a target venue template into a
journal-ready LaTeX paper. Team Macrocycles. Phase 1 ports every feature of
[google-research/paper-orchestra](https://github.com/google-research/paper-orchestra)
(Apache-2.0); later phases add the rest of the handwritten plan.

## Approaches considered
1. **Own package, ported from the repo (chosen by the user).** Swappable model layer,
   runs on Windows, clean seams for later agents. More work now.
2. Patched copy of the repo. Fast, but stays tied to Gemini SDK features the free key
   does not have.

## Constraints (measured 2026-12-08)
- Gemini free key: Flash / Flash-Lite only. No Pro, search grounding or image models.
- Groq free key: 8,000 tokens/minute per model, 1,000 requests/day.
- Semantic Scholar: 1 request/second across all endpoints.
- Outbound traffic goes through a proxy that occasionally drops connections.
- No system LaTeX; Tectonic is installed under `tools/` (user approved).

## Phase 1 scope (repo parity)
| Repo feature | Here |
|---|---|
| Outline, literature review, section writing agents | `prove/agents/` |
| Plotting agent (plan, style, draw, critique, caption) | plots by matplotlib in a subprocess; diagrams by image model if the key has one, else matplotlib |
| Content refinement with AgentReview ensemble + meta review, accept/revert rule | same rule |
| Format review from page images and fix loop | same |
| Autoraters: citation F1, lit-review quality, side-by-side (lit review, paper) | `prove/evaluate/` |
| Single-paper CLI, batch writer, Streamlit demo, completion email | `prove/cli.py`, `prove/batch.py`, `app.py` |
| CVPR 2025 and ICLR 2025 templates, custom template folders | `templates/` |

## Deliberate differences
- **Template safety:** the model's output is merged back so the original preamble and
  bibliography style survive unchanged; unknown `\cite` keys are removed.
- **Paper discovery:** Semantic Scholar search plus model-proposed titles, every one
  verified against Semantic Scholar. Search grounding is not used on the free key.
- **Honesty:** the repo's reviser is told never to state a limitation. That line is
  removed. Table numbers not found in the experiment log are listed in the run report.
- **LaTeX errors** are fed back to the model for repair before giving up.
- Model responses and S2 responses are cached on disk so a rerun does not spend quota.

## Not in phase 1
Free-form intake of unstructured notes, plagiarism checking, humanising, novelty
scoring, journal-requirement web lookup, journal suggestions, collaboration
suggestions, DOCX output, enforced page limits (phase 1 reports the page count and
passes it to the format fixer).
