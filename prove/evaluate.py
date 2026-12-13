"""Evaluators ported from the reference's autoraters.

  python -m prove.evaluate citation_f1 --original GT.pdf --generated OURS.pdf
  python -m prove.evaluate lit_review  --papers FILE_OR_FOLDER [--avg_citations 58]
  python -m prove.evaluate sxs_lit_review --paper_a A --paper_b B
  python -m prove.evaluate sxs_paper      --paper_a A --paper_b B

For the side-by-side modes A and B may be two PDFs or two folders with
matching file names. Peer review is `python -m prove.evaluate review --papers X`.
"""
import argparse
import json
import re
from pathlib import Path

from . import latex, log, textutil
from .agents import review
from .llm import File, get_router
from .prompts.lit_review_quality import lit_review_quality_system_prompt
from .prompts.sxs_quality import sxs_lit_review_quality_system_prompt, sxs_paper_quality_system_prompt
from .scholar import Scholar

PRIORITY_PROMPT = """You are an expert academic reviewer. Read the paper text and categorize its references.
- P0 (Must-Have): baselines compared against, datasets used, core methods built upon, borrowed metrics.
- P1 (Good-To-Have): general background, non-competing related work, tools mentioned in passing.

PAPER TEXT:
{paper}

REFERENCES LIST:
{references}

Return ONLY JSON mapping reference numbers to "P0" or "P1", e.g. ```json
{{"1": "P0", "2": "P1"}}
```"""


# --- citation F1 -----------------------------------------------------------

def references_text(paper_text):
    parts = re.split(r"^\s*(?:References|REFERENCES)\s*$", paper_text, flags=re.MULTILINE)
    return parts[-1] if len(parts) > 1 else ""


def reference_titles(pdf):
    section = references_text(latex.pdf_text(pdf))
    if not section.strip():
        raise ValueError(f"No References section found in {pdf}")
    prompt = ("List the title of every work in this reference section, in order.\n"
              'Return only JSON: {"titles": ["..."]}\n\n' + section[:60000])
    data = get_router().generate("fast", [prompt], temperature=0.0, parse=textutil.parse_json)
    return [t for t in data.get("titles", []) if isinstance(t, str) and t.strip()]


def reference_data(pdf, scholar, with_priorities=False):
    titles = reference_titles(pdf)
    ids = []
    for title in titles:
        paper = scholar.match_title(title)
        ids.append(paper.get("paperId") if paper else None)
    log(f"{pdf}: matched {sum(bool(i) for i in ids)}/{len(titles)} references")
    data = {"titles": titles, "all_ids": [i for i in ids if i]}
    if with_priorities:
        listing = "\n".join(f"[{n}] {t}" for n, t in enumerate(titles, 1))
        priorities = get_router().generate(
            "writer", [PRIORITY_PROMPT.format(paper=latex.pdf_text(pdf), references=listing)],
            temperature=0.0, parse=textutil.parse_json)
        p0 = {i for n, i in enumerate(ids, 1) if i and priorities.get(str(n)) == "P0"}
        data["p0_ids"] = sorted(p0)
        data["p1_ids"] = sorted({i for i in ids if i} - p0)
    return data


def citation_metrics(gt, generated):
    truth, p0, p1 = (set(gt.get(k, [])) for k in ("all_ids", "p0_ids", "p1_ids"))
    ours = {i for i in generated.get("all_ids", []) if i}
    ratio = lambda a, b: a / b if b else 0.0
    precision = ratio(len(ours & truth), len(ours))
    recall = ratio(len(ours & truth), len(truth))
    return {
        "overall_precision": precision,
        "overall_recall": recall,
        "overall_f1": ratio(2 * precision * recall, precision + recall),
        "p0_recall": ratio(len(ours & p0), len(p0)),
        "p1_recall": ratio(len(ours & p1), len(p1)),
        "counts": {"ground_truth": len(truth), "generated": len(ours), "matches": len(ours & truth)},
    }


# --- quality ratings -------------------------------------------------------

def rate_lit_review(pdf, avg_citations=58):
    system = lit_review_quality_system_prompt.format(avg_citation_count=avg_citations)
    return get_router().generate("writer", [File(str(pdf)), "Rate this paper."], system=system,
                                 temperature=0.0, parse=textutil.parse_json)


def combine(first, swapped):
    """Merge verdicts from (A, B) and (B, A). five_point is A's score out of 2."""
    score = {"paper_1": 1.0, "tie": 0.5, "paper_2": 0.0}
    points = score.get(first, 0.5) + (1 - score.get(swapped, 0.5))
    winner = "paper_a" if points > 1 else "paper_b" if points < 1 else "tie"
    return {"five_point": points, "three_point": winner}


def compare(paper_a, paper_b, mode):
    system = sxs_lit_review_quality_system_prompt if mode == "sxs_lit_review" else sxs_paper_quality_system_prompt
    verdicts = []
    for one, two in ((paper_a, paper_b), (paper_b, paper_a)):
        parts = ["Paper 1:", File(str(one)), "Paper 2:", File(str(two)), "Compare the two papers."]
        verdicts.append(get_router().generate("writer", parts, system=system, temperature=0.0,
                                              parse=textutil.parse_json))
    return {**combine(verdicts[0].get("winner"), verdicts[1].get("winner")), "ratings": verdicts}


# --- command line ----------------------------------------------------------

def pdfs(path):
    path = Path(path)
    return sorted(path.glob("*.pdf")) if path.is_dir() else [path]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("mode", choices=["citation_f1", "lit_review", "sxs_lit_review", "sxs_paper", "review"])
    parser.add_argument("--original")
    parser.add_argument("--generated")
    parser.add_argument("--papers")
    parser.add_argument("--paper_a")
    parser.add_argument("--paper_b")
    parser.add_argument("--avg_citations", type=int, default=58)
    parser.add_argument("--output", help="write the JSON result here")
    args = parser.parse_args(argv)

    needed = {"citation_f1": ("original", "generated"), "lit_review": ("papers",), "review": ("papers",),
              "sxs_lit_review": ("paper_a", "paper_b"), "sxs_paper": ("paper_a", "paper_b")}[args.mode]
    missing = [f"--{n}" for n in needed if not getattr(args, n)]
    if missing:
        parser.error(f"{args.mode} needs {' '.join(missing)}")

    if args.mode == "citation_f1":
        scholar = Scholar()
        result = citation_metrics(reference_data(args.original, scholar, with_priorities=True),
                                  reference_data(args.generated, scholar))
    elif args.mode == "lit_review":
        result = {p.name: rate_lit_review(p, args.avg_citations) for p in pdfs(args.papers)}
        totals = [r["overall_score"] for r in result.values() if "overall_score" in r]
        result["_average_overall_score"] = sum(totals) / len(totals) if totals else None
    elif args.mode == "review":
        result = {p.name: review.run(latex.pdf_text(p)) for p in pdfs(args.papers)}
    else:
        a, b = pdfs(args.paper_a), pdfs(args.paper_b)
        if Path(args.paper_a).is_dir():
            names = {p.name: p for p in b}
            pairs = [(p, names[p.name]) for p in a if p.name in names]
        else:
            pairs = [(a[0], b[0])]
        result = {x.name: compare(x, y, args.mode) for x, y in pairs}

    text = json.dumps(result, indent=2, ensure_ascii=False)
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
