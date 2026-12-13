"""Letters for submitting: a cover letter, and a point-by-point response to reviewers.

  python -m prove.letters <run_dir> cover [--journal "Name"] [--format docx|md]
  python -m prove.letters <run_dir> response [--reviews reviews.txt] [--format docx|md]

The response letter never claims a change that was not made. Each reviewer comment (pasted from the journal, or Prove's
own review when none is given) is matched by meaning to the changes the agents made and kept (revise_state.json); the
letter quotes the revised text word for word from that record. A comment no kept change answers gets a [TODO] for the
author, never an invented "we have addressed this". The model writes only the courteous framing around those facts.

The cover letter is written from the paper itself (title, contributions, how it differs from the closest prior work),
checked against the paper with the same fact check as every edit; declarations Prove cannot know are left as [TODO].
"""
import argparse
import json
import re
import shutil
import sys
import tempfile
from pathlib import Path

from . import log, textutil
from .llm import get_router

ANSWERED = 0.62  # meaning similarity between a comment and what a change answered, to count it as the reply

SPLIT = """Below are the comments a journal's reviewers sent on a research paper. List each separate comment or request,
in order, copied as closely as possible (merge nothing, invent nothing). Keep which reviewer made it when it is shown.

{reviews}

Respond with JSON only: {{"comments": [{{"reviewer": "Reviewer 1", "comment": "..."}}]}}"""

FRAME = """You are helping the authors of a research paper write their response to one reviewer comment. Write 1-3 polite,
plain sentences addressed to the reviewer that introduce the change listed below. State only what the change shows; do not
claim anything else was done, do not repeat the quoted text, and do not invent results.

Reviewer comment: {comment}
What was changed (from the authors' revision record): {what}

Respond with JSON only: {{"reply": "..."}}"""

COVER = """Write a cover letter submitting this research paper to {journal}. 250-350 words, formal and plain.
Use only facts in the paper below: what problem it addresses, what is new, the main result as the paper states it, and how it
differs from the closest prior work listed. Do not exaggerate. End with the standard declarations, each as a placeholder the
authors fill in: [TODO: confirm the manuscript is original and not under consideration elsewhere], [TODO: competing interests],
[TODO: suggested reviewers, if the journal asks]. Address it to "Dear Editor" and sign as "[TODO: corresponding author]".

Title: {title}
Abstract: {abstract}
Closest prior work and how this paper differs: {prior}

Respond with JSON only: {{"letter": "..."}}"""


def _paper(run_dir):
    from .formatting.check import abstract_of
    from .lab.prose import title_of

    tex = (Path(run_dir) / "final_paper.tex").read_text(encoding="utf-8", errors="replace")
    abstract = " ".join(re.sub(r"\\[a-zA-Z]+\*?(\{[^}]*\})?|[{}$]", " ", abstract_of(tex) or "").split())
    return tex, title_of(tex), abstract


def kept_changes(run_dir):
    """[{what it answered, before, after, version}] of every change the agents kept."""
    state = json.loads((Path(run_dir) / "revise_state.json").read_text(encoding="utf-8")) if (Path(run_dir) / "revise_state.json").exists() else {}
    out = []
    for d in state.get("decisions", []):
        if d.get("kind") != "accepted":
            continue
        for edit in d.get("edits") or []:
            out.append({"answers": edit.get("point") or "; ".join(d.get("points") or []), "before": edit.get("before", ""),
                        "after": edit.get("after", ""), "version": d.get("version_n"), "summary": d.get("text", ""),
                        "reference": d.get("reference")})
    return out


def comments_of(run_dir, reviews_text=None, router=None):
    """The reviewer comments: split from pasted reviews, or Prove's own review's points."""
    if reviews_text and reviews_text.strip():
        router = router or get_router()
        found = router.generate("fast", [SPLIT.format(reviews=reviews_text[:30000])], temperature=0,
                                parse=lambda t: (textutil.parse_json(t) or {}).get("comments"))
        return [{"reviewer": str(c.get("reviewer") or "Reviewer"), "comment": " ".join(str(c.get("comment", "")).split())}
                for c in found if isinstance(c, dict) and str(c.get("comment", "")).strip()]
    from .lab import load

    review = load(run_dir).get("review") or {}
    return [{"reviewer": "Reviewer", "comment": w["point"]} for w in review.get("weaknesses", []) + review.get("disputed", [])]


def match(comments, changes, embed_fn=None):
    """{comment index: [change indexes]} by meaning: a change answers a comment when what it answered is close to it."""
    if not comments or not changes:
        return {}
    if embed_fn is None:
        from .lab.overlap import embed as embed_fn
    a = embed_fn([c["comment"] for c in comments])
    b = embed_fn([c["answers"] or c["summary"] for c in changes])
    sims = a @ b.T
    return {i: [j for j in range(len(changes)) if sims[i, j] >= ANSWERED] for i in range(len(comments))}


def response(run_dir, reviews_text=None, router=None, embed_fn=None):
    """The response letter as Markdown."""
    router = router or get_router()
    _, title, _ = _paper(run_dir)
    comments, changes = comments_of(run_dir, reviews_text, router), kept_changes(run_dir)
    matched = match(comments, changes, embed_fn)
    lines = ["# Response to the reviewers", "", f"**Manuscript:** {title}", "",
             "We thank the reviewers for their careful reading and constructive comments. Each comment is answered below; "
             "revised text is quoted as it now appears in the manuscript.", ""]
    open_items = 0
    for i, c in enumerate(comments, 1):
        lines += [f"## {c['reviewer']}, comment {i}", "", f"> {c['comment']}", ""]
        found = [changes[j] for j in matched.get(i - 1, [])]
        if not found:
            open_items += 1
            lines += ["**Response:** [TODO: answer this comment. No kept change addresses it yet; if it needs new results, "
                      "run them, add them to your notes and revise, or explain why the paper already covers it.]", ""]
            continue
        what = "; ".join(f["summary"] for f in found)[:600]
        try:
            framing = router.generate("fast", [FRAME.format(comment=c["comment"], what=what)], temperature=0.3,
                                      parse=lambda t: (textutil.parse_json(t) or {}).get("reply"))
        except Exception as exc:  # noqa: BLE001 - the quoted changes are the substance; the framing is courtesy
            log(f"   ! reply framing not written: {exc}")
            framing = "Thank you for this comment. We have revised the manuscript as follows."
        lines += [f"**Response:** {' '.join(str(framing).split())}", ""]
        for f in found:
            lines += [f"*Revised text{' (version ' + str(f['version']) + ')' if f.get('version') is not None else ''}:*", "",
                      f"> {f['after']}", ""]
            if f.get("reference"):
                lines += [f"*Added reference:* {f['reference']}", ""]
    lines += ["", f"*{len(comments) - open_items} of {len(comments)} comments are answered by changes in the manuscript; "
                  f"{open_items} are marked [TODO] for the authors.*" if comments else "*No reviewer comments were found.*"]
    return "\n".join(lines) + "\n"


def cover(run_dir, journal=None, router=None):
    """The cover letter as Markdown, checked against the paper."""
    from .agents import facts
    from .lab import load

    router = router or get_router()
    tex, title, abstract = _paper(run_dir)
    novelty = load(run_dir).get("novelty") or {}
    prior = "; ".join(f"{w['title']}: {w.get('different', '')}" for w in novelty.get("works", [])[:3] if w.get("different")) or "not measured"
    venue = journal or "[TODO: journal name]"
    letter = router.generate("writer", [COVER.format(journal=venue, title=title, abstract=abstract, prior=prior)], temperature=0.3,
                             parse=lambda t: (textutil.parse_json(t) or {}).get("letter"))
    problems = facts.problems(tex, letter, abstract + "\n" + tex)  # nothing the paper does not say
    note = (f"\n\n*Check before sending: the fact check could not confirm these from the paper: {'; '.join(problems[:5])}.*"
            if problems else "")
    return f"# Cover letter\n\n{letter.strip()}{note}\n"


def export(run_dir, kind, markdown, fmt="docx"):
    run = Path(run_dir)
    md = run / f"{kind}_letter.md"
    md.write_text(markdown, encoding="utf-8")
    if fmt == "md":
        return md
    from . import sandbox

    target = run / f"{kind}_letter.docx"
    with tempfile.TemporaryDirectory() as temp:  # pasted reviewer text may name files or addresses: sandboxed, offline
        work = Path(temp)
        shutil.copy(md, work / "letter.md")
        result = sandbox.pandoc(["letter.md", "-f", "markdown", "--sandbox", "-o", "letter.docx"], work, timeout=120)
        if result.returncode or not (work / "letter.docx").exists():
            raise RuntimeError(result.stderr[-300:])
        shutil.copy(work / "letter.docx", target)
    return target


def main():
    parser = argparse.ArgumentParser(prog="python -m prove.letters")
    parser.add_argument("run_dir")
    parser.add_argument("kind", choices=("cover", "response"))
    parser.add_argument("--journal")
    parser.add_argument("--reviews", help="a text file with the journal's reviewer comments")
    parser.add_argument("--format", choices=("docx", "md"), default="docx")
    args = parser.parse_args()
    try:
        if args.kind == "cover":
            text = cover(args.run_dir, args.journal)
        else:
            reviews = Path(args.reviews).read_text(encoding="utf-8", errors="replace") if args.reviews else None
            text = response(args.run_dir, reviews)
        path = export(args.run_dir, args.kind, text, args.format)
    except Exception as exc:  # noqa: BLE001
        print(f"Could not write the letter: {type(exc).__name__}: {str(exc)[:300]}", file=sys.stderr)
        return 2
    print(json.dumps({"path": str(path)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
