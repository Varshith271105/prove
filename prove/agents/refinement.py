"""Content refinement (review -> revise -> keep only if better) and format fixing."""
import json
import shutil

from .. import latex, log, textutil
from ..llm import File, LLMBusy, LLMError, get_router
from ..prompts.content_refinement_agent import content_refinement_agent_system_prompt
from . import facts, review

FORMAT_REVIEW = """
Analyze the provided page images of a research paper for formatting issues.
Follow the formatting guidelines below; do not invent rules they do not support.

Report the status of EVERY figure and table, then list other text or layout issues.
Only report overflow when a figure or table clearly crosses into the gutter or margin.

Formatting Guidelines:
{guidelines}

{length}

Respond in JSON:
```json
{{
  "figure_and_tables": {{"Figure 1": {{"detected_issue": "...or None", "suggested_fix": "...or None"}}}},
  "other_issues": [{{"page": 1, "element": "...", "detected_issue": "...", "suggested_fix": "..."}}]
}}
```
"""

FORMAT_FIX = """You are a LaTeX formatting expert. Fix the formatting issues in the feedback below,
strictly following the guidelines. ONLY change formatting, layout and spacing - never content,
claims, data or citations - except that you may condense wording if the paper exceeds its page limit.

--- FORMATTING FEEDBACK ---
{feedback}

--- GUIDELINES ---
{guidelines}

--- LATEX SOURCE ---
{tex}

Output the full revised LaTeX only, inside a ```latex block.
"""


def judge(old, new):
    """The reference's accept/revert rule on two score dicts."""
    if new["Overall"] > old["Overall"]:
        return "ACCEPTED_SCORE_INCREASE"
    if new["Overall"] < old["Overall"]:
        return "REJECTED_SCORE_DECREASE"
    axes = [k for k in new if k not in ("Overall", "Confidence")]
    gain = sum(max(new[k] - old.get(k, 0), 0) for k in axes)
    drop = sum(max(old.get(k, 0) - new[k], 0) for k in axes)
    return "REJECTED_DEGRADATION" if drop > gain else "ACCEPTED_NEUTRAL_IMPROVEMENT"


def has_issues(report):
    def real(value):
        return bool(value) and str(value).strip().lower() != "none"

    items = report.get("figure_and_tables") or {}
    if isinstance(items, dict) and any(isinstance(d, dict) and real(d.get("detected_issue")) for d in items.values()):
        return True
    other = report.get("other_issues") or []
    if isinstance(other, str):
        return real(other)
    return any(real(i.get("detected_issue") if isinstance(i, dict) else i) for i in other)


def parse_revision(text):
    tex = textutil.parse_document(text)
    if not tex:
        return None
    plan = textutil.parse_json(text.split("```latex")[0]) if "```latex" in text else None
    return {"latex": tex, "plan": plan}


class Refiner:
    def __init__(self, builder, experiment_log, citation_map, guidelines, page_limit=None,
                 max_reflections=3, ensemble=3, idea="", gaps=()):
        self.builder = builder
        self.workdir = builder.workdir
        self.experiment_log, self.citation_map, self.guidelines = experiment_log, citation_map, guidelines
        self.page_limit, self.max_reflections, self.ensemble = page_limit, max_reflections, ensemble
        self.worklog = {}
        self.history = []
        self.gaps = list(gaps)
        self.notes = f"{idea}\n\n{experiment_log}"
        self.rejected_claims = []

    def _review(self, pdf, label):
        result = review.run(latex.pdf_text(pdf), self.ensemble, gaps=self.gaps)
        folder = self.workdir / "peer_reviews"
        folder.mkdir(exist_ok=True)
        (folder / f"review_{label}.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
        latex.page_grids(pdf, self.workdir / "pdf_screenshots" / "content_refinement" / label)
        self.history.append({"version": label, **review.scores(result)})
        log(f"   review {label}: overall {result['Overall']}/10")
        return result

    def run(self, tex, pdf):
        try:
            tex, pdf = self._refine_content(tex, pdf)
            tex, pdf = self._fix_format(tex, pdf)
        except LLMBusy:
            raise  # pause the run; finished answers are reused when it resumes
        except LLMError as exc:
            # a paper that compiled is worth keeping even if the quota ran out
            log(f"   ! refinement stopped early: {exc}")
            self.builder.warnings.append(f"Refinement stopped early: {exc}")
            tex, pdf = getattr(self, "best", (tex, pdf))
        final_pdf = self.workdir / "final_refined_paper.pdf"
        shutil.copy(pdf, final_pdf)
        (self.workdir / "final_refined_paper.tex").write_text(tex, encoding="utf-8")
        return tex, final_pdf

    def _refine_content(self, tex, pdf):
        self.best = (tex, pdf)
        current = self._review(pdf, "v0")
        for i in range(1, self.max_reflections + 1):
            log(f"   revision round {i}/{self.max_reflections}")
            prompt = f"""REFLECTION ITERATION {i}.

--- PREVIOUS ITERATION LOG ---
{json.dumps(self.worklog, indent=1) if self.worklog else "None"}

--- CURRENT REVIEWER FEEDBACK (Score: {current['Overall']}) ---
{json.dumps(current, indent=1)}

--- CONFERENCE GUIDELINES ---
{self.guidelines}

--- EXPERIMENTAL LOG (Data Truth) ---
{self.experiment_log}

--- CITATION MAP (Reference Truth) ---
{json.dumps(self.citation_map)}

--- CURRENT LATEX SOURCE ---
{tex}

INSTRUCTION:
1. Your goal is to IMPROVE the reviewer score (Current: {current['Overall']}).
2. Address the 'Weaknesses' and 'Questions' in the Reviewer Feedback above.
3. {facts.RULE}
4. Output the JSON Worklog first, then the Full Revised LaTeX.

--- AUTHORS' METHOD NOTES ---
{self.notes}
"""
            revision = get_router().generate("reflection", [File(str(pdf)), prompt],
                                             system=content_refinement_agent_system_prompt + "\n\n" + facts.STYLE, parse=parse_revision)
            new_tex, new_pdf = self.builder.build(f"refined_paper_v{i}", revision["latex"], lenient_fallback=False)
            if not new_pdf:
                log("   revision did not compile; keeping the previous version")
                continue
            new_tex, new_pdf = self._without_inventions(tex, new_tex, new_pdf, i)
            if not new_pdf:
                self.worklog[f"v{i}"] = {"agent_plan": revision["plan"], "outcome": "REJECTED_UNSUPPORTED_CLAIMS"}
                self._save_worklog()
                continue
            new = self._review(new_pdf, f"v{i}")
            outcome = judge(review.scores(current), review.scores(new))
            self.worklog[f"v{i}"] = {"agent_plan": revision["plan"], "scores_before": review.scores(current),
                                     "scores_after": review.scores(new), "outcome": outcome}
            self._save_worklog()
            log(f"   {outcome}")
            if outcome.startswith("REJECTED"):
                break
            tex, pdf, current = new_tex, new_pdf, new
            self.best = (tex, pdf)
        return tex, pdf

    def _save_worklog(self):
        (self.workdir / "content_refinement_worklog.json").write_text(
            json.dumps(self.worklog, indent=2), encoding="utf-8")

    def _without_inventions(self, old, tex, pdf, i):
        """The revision with unsupported additions taken out, or (None, None) if they will not go."""
        found = facts.problems(old, tex, self.notes)
        if not found:
            return tex, pdf
        log(f"   revision added {len(found)} detail(s) that are not in your notes; removing them")
        self.rejected_claims += [f for f in found if f not in self.rejected_claims]
        prompt = (f"Remove these unsupported details from the LaTeX paper below. Delete or soften only the "
                  f"words that state them; change nothing else.\n\n{json.dumps(found)}\n\n{tex}\n\n"
                  "Output the full document in a ```latex block.")
        fixed = get_router().generate("reflection", [prompt], parse=textutil.parse_document)
        fixed, fixed_pdf = self.builder.build(f"refined_paper_v{i}_checked", fixed, lenient_fallback=False)
        if fixed_pdf and not facts.problems(old, fixed, self.notes):
            return fixed, fixed_pdf
        log("   unsupported details remain; keeping the previous version")
        return None, None

    def _fix_format(self, tex, pdf):
        log("   checking page layout")
        grids = latex.page_grids(pdf, self.workdir / "pdf_screenshots" / "format_refinement" / "v0")
        total, main = latex.page_counts(pdf)
        length = f"The paper has {total} pages; main text runs to page {main}."
        if self.page_limit:
            length += f" The main-text limit is {self.page_limit} pages."
        report = get_router().generate(
            "reflection",
            [FORMAT_REVIEW.format(guidelines=self.guidelines, length=length), *[File(g) for g in grids]],
            parse=textutil.parse_json)
        if not isinstance(report, dict):
            return tex, pdf
        too_long = self.page_limit and main > self.page_limit
        if too_long:
            report.setdefault("other_issues", []).append(
                {"detected_issue": f"Main text is {main} pages; the limit is {self.page_limit}.",
                 "suggested_fix": "Condense wording and tighten layout."})
        if not too_long and not has_issues(report):
            log("   no formatting issues found")
            return tex, pdf
        fixed = get_router().generate(
            "reflection", [FORMAT_FIX.format(feedback=json.dumps(report), guidelines=self.guidelines, tex=tex)],
            parse=textutil.parse_document)
        new_tex, new_pdf = self.builder.build("formatted_candidate_v1", fixed, lenient_fallback=False)
        if new_pdf:
            # a layout fix has no business adding numbers, analyses or claims: the same check as every content edit
            try:
                found = facts.problems(tex, new_tex, self.notes)
            except LLMError:
                found = ["the fact check could not run"]
            if found:
                new_pdf = None
                self.rejected_claims += [f for f in found if f not in self.rejected_claims]
                log(f"   layout fix rejected: it changed what the paper says ({found[0][:120]})")
        if new_pdf and latex.shrank(tex, new_tex):
            new_pdf = None  # "condense" must not become "delete"
            self.builder.warnings.append("A layout fix removed too much of the paper and was rejected; "
                                         "the paper may be over the page limit.")
        outcome = "ACCEPTED_COMPILE_SUCCESS" if new_pdf else "REJECTED_FIX"
        (self.workdir / "format_refinement_worklog.json").write_text(
            json.dumps({"v1": {"outcome": outcome, "formatting_feedback": report}}, indent=2), encoding="utf-8")
        log(f"   formatting fix: {outcome}")
        return (new_tex, new_pdf) if new_pdf else (tex, pdf)
