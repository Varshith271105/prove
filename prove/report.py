"""The full report on a paper, as one document: the peer review, every measurement, the desk check, what only the
author can do, and the version history.

  python -m prove.report <run_dir> [--format docx|md]

Everything comes from what was measured and decided, written down by code: no model is called, so the report
says nothing that is not already in the paper's records. A measurement of an older version says so.
"""
import argparse
import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

from . import log


def _when(stamp):
    return time.strftime("%d %b %Y %H:%M", time.localtime(stamp)) if stamp else "unknown"


def _cell(text):
    return " ".join(str(text).replace("|", "/").split())


def _table(rows):
    if not rows:
        return ""
    out = ["| " + " | ".join(_cell(c) for c in rows[0]) + " |", "|" + "---|" * len(rows[0])]
    out += ["| " + " | ".join(_cell(c) for c in row) + " |" for row in rows[1:]]
    return "\n".join(out)


def _stale(item, version):
    if item and item.get("version") and version and item["version"] != version:
        return "\n\n*Measured on an earlier version of the text; measure again for the current one.*"
    return ""


def review_section(review, version):
    if not review or not review.get("ok"):
        return ["## Peer review", "", "Not measured yet." if not review else f"Could not be measured: {review.get('error', '')}"]
    out = ["## Peer review", ""]
    meta = review.get("meta") or {}
    out.append(f"Reviewed as {review['venue']}. {review.get('form_source', '')}")
    out.append("")
    rows = [["", "Value"], ["Mean rating", f"{review['rating']} of {review['scale'][1]}"]]
    if meta.get("recommendation"):
        rows.append(["Panel recommendation", meta["recommendation"]])
    if review.get("spread"):
        rows.append(["Reviewers ranged", f"{review['spread']['low']} to {review['spread']['high']} ({review['spread']['agreement']})"])
    for name, c in review.get("criteria", {}).items():
        rows.append([name.capitalize(), f"{c['mean']} of {c['high']}" + (f" (scores {', '.join(f'{s:g}' for s in c['scores'])})" if c.get("scores") else "")])
    out += [_table(rows), ""]
    out.append("The rating is not a prediction: on papers with public reviews it did not tell accepted from rejected papers. "
               "Use the criticism.")
    if review.get("reviewers"):
        out += ["", "Panel: " + "; ".join(f"Reviewer {r['letter']} ({r['focus']}{', ' + r['model'] if r.get('model') and r['model'] != 'cache' else ''}) "
                                          f"gave {r['rating']}" for r in review["reviewers"]) + "."]
    if review.get("panel_note"):
        out += ["", f"*{review['panel_note']}*"]
    if meta.get("summary"):
        out += ["", "### The editor's summary", "", meta["summary"]]
    if meta.get("plan"):
        out += ["", "### Revision plan", ""]
        for i, item in enumerate(meta["plan"], 1):
            where = f"**{item['section']}**: " if item.get("section") else ""
            out.append(f"{i}. **{item['priority'].upper()}** {where}{item['action']}  \n   Answers: {'; '.join(item['answers'])}")
    why = [(name, c) for name, c in review.get("criteria", {}).items() if c.get("why")]
    if why:
        out += ["", "### Why each score", ""]
        for name, c in why:
            out.append(f"- **{name.capitalize()}**: " + " / ".join(c["why"]))
    out += ["", "### Weaknesses" + (", most confirmed first" if review.get("cross_reviewed") else ""), ""]
    for i, w in enumerate(review.get("weaknesses", []), 1):
        tags = ", ".join(t for t in (w["severity"], w.get("category"), w.get("section")) if t)
        out.append(f"{i}. ({tags}) {w['point']}")
        if w.get("quote"):
            out.append(f"   - In the paper: \"{w['quote']}\"")
        if w.get("fix"):
            out.append(f"   - To fix: {w['fix']}")
        if w.get("confirmed") is not None:
            out.append(f"   - Panel: {w['confirmed']} confirmed, {w.get('rejected', 0)} rejected")
    if review.get("disputed"):
        out += ["", "### Points the other reviewers rejected", ""]
        for w in review["disputed"]:
            reasons = [f"Reviewer {k}: {v['why']}" for k, v in (w.get("votes") or {}).items() if v.get("vote") == "reject"]
            out.append(f"- {w['point']}" + (f" ({'; '.join(reasons)})" if reasons else ""))
    if review.get("strengths"):
        out += ["", "### Strengths", ""] + [f"- {s}" for s in review["strengths"]]
    if review.get("questions"):
        out += ["", "### Questions for the authors", ""] + [f"- {q}" for q in review["questions"]]
    return out + [_stale(review, version).strip()]


def measurements_section(report, version):
    out = ["## Measurements", ""]
    ai = report.get("ai_signal") or {}
    if ai.get("ok"):
        out += ["### AI signal", "", f"{ai['flagged_share']}% of passages flagged by the calibrated open detector "
                f"(human papers from before ChatGPT: {ai.get('baseline', {}).get('human', '?')}%). It does not predict commercial detectors."
                + _stale(ai, version), ""]
    overlap = report.get("overlap") or {}
    if overlap.get("ok"):
        out += ["### Text overlap with published work", "",
                f"Overlap score {overlap['score']}%; {len(overlap.get('matches', []))} sentence(s) match published text word for word."
                + (f" Largest source: {overlap['largest_source']['source']} ({overlap['largest_source']['share']}%)." if overlap.get("largest_source") else "")
                + (f" {overlap['text_match_percent']}% of the words are in sentences matching a source judged copied or paraphrased."
                   if overlap.get("text_match_percent") is not None else "")
                + " Searched public sources (OpenAlex, Europe PMC, Wikipedia, Semantic Scholar, open-access full texts); a journal's "
                "similarity check also searches private databases."
                + _stale(overlap, version), ""]
        for v in [v for v in overlap.get("sources") or [] if v["verdict"] != "one sentence"]:
            out.append(f"**{v['verdict'].upper()}: {v['source']}**, {v['copied']} copied and {v['reworded']} reworded sentence(s)"
                       + (" (full text compared)" if v.get("full_text") else " (snippets only)")
                       + (f"; also found at {'; '.join(v['also_found_at'])}" if v.get("also_found_at") else "") + ".")
            for e in v["evidence"][:5]:
                out.append(f"- Ours: \"{e['ours'][:220]}\"  \n  Theirs ({e['kind']}, {round(e['score'] * 100)}%): \"{e['theirs'][:220]}\"")
            out.append("")
        for m in overlap.get("matches", [])[:15]:
            out.append(f"- \"{m['sentence'][:200]}\" matches {m['source']} ({m['words']} words)")
        out.append("")
    novelty = report.get("novelty") or {}
    if novelty.get("ok"):
        out += ["### Closest prior work", ""]
        rows = [["Paper", "Year", "Threat", "Cited", "How this paper differs"]]
        rows += [[w["title"], w.get("year") or "", w["threat"], "yes" if w.get("cited") else "no", w.get("different", "")]
                 for w in novelty.get("works", [])[:12]]
        out += [_table(rows), _stale(novelty, version).strip(), ""]
        if novelty.get("claims_at_risk"):
            out += ["Claims at risk from this prior work:", ""] + [f"- {c}" for c in novelty["claims_at_risk"]] + [""]
    desk = report.get("template") or {}
    if desk.get("ok") and desk.get("venue"):
        out += [f"### Desk check for {desk.get('venue_name') or desk['venue']}", "",
                f"{desk['blockers']} blocker(s), {desk['warnings']} warning(s), {desk['passed']} passed, {desk['unknown']} could not be checked."
                + _stale(desk, version), ""]
        rows = [["Check", "Status", "Severity", "Who fixes it", "Detail"]]
        order = {"fail": 0, "unknown": 1, "pass": 2}
        for c in sorted(desk.get("checks", []), key=lambda c: (order.get(c["status"], 3), c["severity"] != "blocker")):
            rows.append([c["rule"], c["status"], c["severity"], {"auto": "automatic", "agent": "a model", "author": "you"}.get(c["fix"], c["fix"]), c.get("detail", "")])
        out += [_table(rows), ""]
    return out


def todo_section(state):
    """What only the author can do, from the revise plan."""
    plan = state.get("plan") or []
    mine = [s for s in plan if s.get("agent") == "author" or s.get("status") == "todo"]
    out = ["## What only you can do", ""]
    if not mine:
        return out + ["Nothing is waiting on you in the current plan. Read every claim against your notes before submitting."]
    for step in mine:
        out.append(f"- **{step['title']}**" + (f": {step['why']}" if step.get("why") else ""))
        for target in (step.get("targets") or [])[:8]:
            if isinstance(target, dict):
                text = target.get("point") or target.get("rule") or target.get("sentence") or target.get("title") or ""
                detail = target.get("problem") or target.get("detail") or ""
                out.append(f"  - {text}" + (f" ({detail})" if detail else ""))
    return out + ["", "Before submitting: read every claim against your notes, fill every [TODO], and say how AI tools were used if the journal asks."]


def history_section(state):
    out = ["## Versions and changes", ""]
    versions = state.get("versions") or []
    if versions:
        rows = [["Version", "When", "Made by", "What", "Pages", "Major points", "AI flagged %", "Overlap %"]]
        for v in versions:
            sc = v.get("scores") or {}
            rows.append([v["n"], _when(v.get("at")), v.get("by", ""), v.get("label", ""), v.get("pages", ""),
                         sc.get("major_weaknesses", ""), sc.get("ai_flagged", ""), sc.get("overlap", "")])
        out += [_table(rows), ""]
    decisions = [d for d in state.get("decisions") or [] if d.get("kind") in ("accepted", "rejected", "undo_offered")]
    if decisions:
        out += ["Changes tried by the agents, and why each was kept or refused:", ""]
        for d in decisions[-40:]:
            out.append(f"- {_when(d.get('at'))}, {d['kind']}: {d['text']}")
    return out


def build(run_dir):
    """The report as Markdown."""
    from .lab import load as load_report
    from .lab.prose import title_of
    from .revise.orchestrator import status as revise_status

    run = Path(run_dir)
    tex = (run / "final_paper.tex").read_text(encoding="utf-8", errors="replace")
    report = load_report(run)
    try:
        state = revise_status(run)
    except Exception as exc:  # noqa: BLE001 - a paper that was never revised still gets a report
        log(f"   ! revise state not read: {exc}")
        state = {}
    version = state.get("version")
    title = title_of(tex) or run.name
    lines = [f"# Review report: {title}", "", f"Made {_when(time.time())} for version {version or 'unknown'} of the paper ({run.name}).", ""]
    lines += review_section(report.get("review"), version) + [""]
    lines += todo_section(state) + [""]
    lines += measurements_section(report, version) + [""]
    lines += history_section(state)
    return "\n".join(lines).replace("\n\n\n", "\n\n") + "\n"


def export(run_dir, kind="docx"):
    run = Path(run_dir)
    text = build(run)
    md = run / "review_report.md"
    md.write_text(text, encoding="utf-8")
    if kind == "md":
        return md
    from . import sandbox

    target = run / "review_report.docx"
    with tempfile.TemporaryDirectory() as temp:  # quoted reviews and sources are untrusted: sandboxed, offline
        work = Path(temp)
        shutil.copy(md, work / "report.md")
        result = sandbox.pandoc(["report.md", "-f", "markdown", "--sandbox", "-o", "report.docx", "--standalone",
                                 "--metadata", "title=Review report"], work)
        if result.returncode or not (work / "report.docx").exists():
            raise RuntimeError(result.stderr[-300:])
        shutil.copy(work / "report.docx", target)
    return target


def main():
    parser = argparse.ArgumentParser(prog="python -m prove.report")
    parser.add_argument("run_dir")
    parser.add_argument("--format", choices=("docx", "md"), default="docx")
    args = parser.parse_args()
    try:
        path = export(args.run_dir, args.format)
    except Exception as exc:  # noqa: BLE001
        print(f"Could not make the report: {type(exc).__name__}: {str(exc)[:300]}", file=sys.stderr)
        return 2
    print(json.dumps({"path": str(path)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
