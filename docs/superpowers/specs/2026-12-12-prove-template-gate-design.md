# Phase 6: template compliance gate and venue moves

Why: a paper can be desk-rejected for format before anyone reads it, and moving a rejected paper to another venue costs days of re-templating.

What was built
- `templates/<venue>/rules.json`: the machine-checkable rules each venue states. Everything else comes from its `template.tex`.
- `prove/formatting/check.py`: the desk check, run as the lab instrument `template` on the compiled PDF and LaTeX log. Each check reports pass, fail or unknown, a severity (blocker or warning) and who can fix it (auto, agent or author).
- `prove/formatting/fix.py`: mechanical repairs (deterministic text transforms) and model repairs (trim to the page limit, abstract, keywords, figure references), gated: nothing new, nothing lost when trimming, compiles, no passing check breaks. Every kept change is a version.
- `prove/formatting/move.py`: re-lays a paper in another venue's template as a new run, converting authors, citations, cross-references and floats, then runs the fixer.
- The rule table gained `template` (formatter) and `template_by_hand` (author); `over_page_limit` remains for papers without a built-in venue.

Approaches considered
- Ask a model to re-template the whole paper: rejected, since it rewrites content and cannot be verified.
- Deterministic templating plus narrow, gated model edits (chosen): every change is checkable, and the content is preserved by construction.
- Checking only the LaTeX source: rejected, since page counts, margin overruns and fonts can only be seen in the PDF and log.

Decisions made without the user (delegated)
- ICIPTM's page limit is assumed to be 6 and marked as assumed. Its paper size is not checked, because no venue file states it.
- The AI-use statement is inserted with wording the author must confirm.
- A move to a double-blind venue drops the author names and keeps them in `moved.json`.
