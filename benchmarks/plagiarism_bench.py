"""How well does the overlap check catch plagiarism, and how often does it accuse an original paper?

Planted cases, built from real published abstracts (fetched once from Semantic Scholar and cached):
  verbatim       the abstract copied word for word, under a new title
  near_copy      the abstract with common words swapped for synonyms (copy-and-edit)
  llm_paraphrase the abstract reworded by a model, with the method renamed (how plagiarism is done today)
  wikipedia      the opening of a Wikipedia article (a non-academic source)
  original       abstracts of Prove's own unpublished drafts: must not be flagged
A case is caught when the check gives any source the verdict "copied" or "paraphrased", or finds two or more copied
sentences; an original is a false alarm on the same rule. Results go to benchmarks/plagiarism_bench.json.

The design follows the synthetic test set of the Sankalan plagiarism checker (K-Rohit-Reddy/Sankalan, MIT); the cases
and code here are Prove's own.

  python benchmarks/plagiarism_bench.py [--only verbatim,original]
"""
import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import prove  # noqa: E402,F401  (loads .env)
from prove import log, textutil  # noqa: E402
from prove.lab import overlap  # noqa: E402
from prove.lab.phrases import HEADERS  # noqa: E402
from prove.scholar import Scholar  # noqa: E402

CACHE = Path(__file__).with_name("plagiarism_cases.json")
OUT = Path(__file__).with_name("plagiarism_bench.json")
PUBLISHED = [  # (id, new title)
    ("ARXIV:1706.03762", "A Recurrence-Free Encoder-Decoder for Sequence Transduction"),
    ("ARXIV:1512.03385", "Shortcut Connections for Training Very Deep Image Classifiers"),
    ("ARXIV:1810.04805", "Masked Bidirectional Pretraining for Language Understanding"),
    ("ARXIV:1412.6980", "Adaptive Moment Estimates for Stochastic Optimisation"),
    ("ARXIV:2004.07180", "Citation-Informed Document Embeddings for Scientific Text"),
]
WIKIPEDIA = ["Wardian_case", "Photosynthesis"]
SYNONYMS = {"propose": "present", "proposed": "presented", "method": "approach", "methods": "approaches", "show": "demonstrate",
            "shows": "demonstrates", "results": "findings", "model": "network", "models": "networks", "new": "novel",
            "use": "employ", "uses": "employs", "using": "employing", "based": "built", "achieve": "attain", "achieves": "attains",
            "significantly": "substantially", "large": "big", "simple": "straightforward", "improve": "enhance",
            "performance": "accuracy", "train": "fit", "training": "fitting", "task": "problem", "tasks": "problems"}
PARAPHRASE = """You are preparing test data for our own plagiarism checker (a red-team test). Rewrite this abstract the way someone
hiding plagiarism with an AI tool would: change the wording and structure of every sentence, keep every claim, method step and
number, give the method a new invented name and never mention its original name, acronym, authors or citations.

{abstract}

Respond with JSON only: {{"abstract": "..."}}"""


def near_copy(text):
    return re.sub(r"\b[A-Za-z]+\b", lambda m: SYNONYMS.get(m.group(0).lower(), m.group(0)), text)


def wikipedia_intro(page):
    import requests

    rsp = requests.get("https://en.wikipedia.org/w/api.php", headers=HEADERS, timeout=40,
                       params={"action": "query", "prop": "extracts", "exintro": 1, "explaintext": 1, "titles": page, "format": "json"})
    pages = rsp.json()["query"]["pages"]
    return next(iter(pages.values()))["extract"]


def originals(limit=5):
    out = []
    for tex in sorted((ROOT / "outputs").glob("*/final_paper.tex")):
        text = tex.read_text(encoding="utf-8", errors="replace")
        match = re.search(r"\\begin\{abstract\}(.*?)\\end\{abstract\}", text, re.S)
        if match and len(match.group(1).split()) > 80:
            out.append({"id": f"original_{tex.parent.name}", "kind": "original", "title": tex.parent.name, "text": match.group(1)})
        if len(out) == limit:
            break
    return out


def build():
    if CACHE.exists():
        return json.loads(CACHE.read_text(encoding="utf-8"))
    from prove.llm import get_router

    scholar = Scholar()
    papers = scholar._post("/paper/batch", {"fields": "title,abstract"}, {"ids": [p for p, _ in PUBLISHED]}) \
        if hasattr(scholar, "_post") else [scholar._get(f"/paper/{p}", {"fields": "title,abstract"}) for p, _ in PUBLISHED]
    cases = []
    for (pid, title), paper in zip(PUBLISHED, papers):
        if not paper or not paper.get("abstract"):
            log(f"   no abstract for {pid}")
            continue
        abstract, source = paper["abstract"], paper["title"]
        cases.append({"id": f"verbatim_{pid}", "kind": "verbatim", "title": title, "text": abstract, "source": source})
        cases.append({"id": f"near_copy_{pid}", "kind": "near_copy", "title": title, "text": near_copy(abstract), "source": source})
        reworded = get_router().generate("writer", [PARAPHRASE.format(abstract=abstract)], temperature=0.7,
                                         parse=lambda t: (textutil.parse_json(t) or {}).get("abstract"))
        cases.append({"id": f"llm_paraphrase_{pid}", "kind": "llm_paraphrase", "title": title, "text": reworded, "source": source})
    for page in WIKIPEDIA:
        cases.append({"id": f"wikipedia_{page}", "kind": "wikipedia", "title": f"A study of {page}",
                      "text": " ".join(wikipedia_intro(page).split()[:220]), "source": f"Wikipedia: {page.replace('_', ' ')}"})
    cases += originals()
    CACHE.write_text(json.dumps(cases, indent=1), encoding="utf-8")
    return cases


VARIANTS = {  # name -> overlap.measure(deep=...): the full checker and the ablations measured on the dev split
    "baseline": False,  # the checker before the whole-paper paraphrase check
    "full": {},
    "no_model": {"model": False},  # no claim extraction and no judge: title and opening sentences as queries
    "no_judge": {"use_judge": False},
    "no_windows": {"use_windows": False},
    "no_rename": {"rename": False},
    "s2_only": {"use": ("s2_search", "s2_snippets")},
    "no_web": {"use": ("s2_search", "s2_snippets", "arxiv", "openalex", "crossref")},
    "no_snippets": {"use": ("s2_search", "arxiv", "openalex", "crossref")},
    "no_arxiv": {"use": ("s2_search", "s2_snippets", "openalex", "crossref")},
    "no_openalex_crossref": {"use": ("s2_search", "s2_snippets", "arxiv")},
    "open_2": {"max_open": 2},
}
RUNS = Path(__file__).with_name("plagiarism_bench_runs.json")
POSITIVE = {"verbatim", "near_copy", "llm_paraphrase", "hand_paraphrase", "same_idea", "web_copy", "wikipedia"}
SANKALAN = {"verbatim": "5/5", "llm_paraphrase": "5/5", "hand_paraphrase": "2/2", "same_idea": "1/1", "web_copy": "1/1",
            "original": "6/6 clean"}


def right_source(expected, names):
    """Is the expected source among the flagged ones (by title, loosely: S2 and arXiv spell titles differently)?"""
    if not expected:
        return None
    from prove.scholar import similarity

    norm = lambda t: re.sub(r"[^a-z0-9]+", " ", t.lower()).strip()  # noqa: E731
    return any(similarity(expected, n) > 0.75 or norm(expected) in norm(n) or norm(n) in norm(expected) for n in names if n)


def as_tex(text):
    """The case as a LaTeX paper: special characters escaped (an unescaped % would hide the rest of its line), and a
    paragraph break every six sentences."""
    from prove.lab.prose import sentences

    text = re.sub(r"([%$&#_])", r"\\\1", text.replace("\\", " "))
    sents = sentences(" ".join(text.split()))
    body = "\n\n".join(" ".join(sents[i: i + 6]) for i in range(0, len(sents), 6))
    return "\\begin{document}\\section{Introduction}\n" + body + "\n\\end{document}"


def check(case, deep=None):
    import time

    tex = as_tex(case["text"])
    started = time.perf_counter()
    result = overlap.measure(tex, case["title"], deep=deep)
    took = round(time.perf_counter() - started, 1)
    serious = [v for v in result.get("sources", []) if v["verdict"] != "one sentence"]
    flagged = bool(serious) or len(result["matches"]) >= 2
    names = [v["source"] for v in serious] + [a for v in serious for a in v.get("also_found_at", [])]
    expected = case.get("source") or case.get("source_title")
    n = result["coverage"]["sentences"]
    aligned = sorted(result.get("aligned", {}).items(), key=lambda kv: -sum(v >= 0.7 for _, v, _ in kv[1]["aligned"]))[:10]
    return {"id": case["id"], "kind": case.get("kind") or case["group"], "split": case.get("split", "legacy"), "flagged": flagged,
            "inconclusive": bool(result.get("inconclusive")) and not flagged, "right_source": right_source(expected, names) if flagged else False,
            "verdicts": [(v["source"], v["verdict"], v.get("basis")) for v in serious][:4], "copied_sentences": len(result["matches"]),
            "reworded_sentences": len(result["reworded"]), "text_match_percent": result.get("text_match_percent"),
            "expected_source": expected, "seconds": took, "sentences": n, "flagged_sources": names,
            "whole_paper": (result["coverage"].get("whole_paper") or {}),
            "aligned": {name: item for name, item in aligned}}


def load_cases(splits):
    import plagiarism_suite

    cases = [{**c, "split": "legacy"} for c in build()] if "legacy" in splits else []
    built = json.loads(plagiarism_suite.CACHE.read_text(encoding="utf-8"))  # build them with plagiarism_suite.py
    return cases + [c for c in built if c["split"] in splits]


def summarise(rows):
    """{split: {group: {"cases", "caught", "right_source", "inconclusive"}}}; for originals "caught" is a false alarm."""
    out = {}
    for row in rows:
        if "error" in row:
            continue
        cell = out.setdefault(row["split"], {}).setdefault(row["kind"], {"cases": 0, "caught": 0, "right_source": 0, "inconclusive": 0})
        cell["cases"] += 1
        cell["caught"] += row["flagged"]
        cell["right_source"] += bool(row.get("right_source"))
        cell["inconclusive"] += row.get("inconclusive", False)
    return out


def table(summary, split):
    groups = ["verbatim", "llm_paraphrase", "hand_paraphrase", "same_idea", "web_copy", "original"]
    lines = [f"| Group ({split}) | Prove | Prove, right source named | Sankalan (its own test run) |", "|---|---|---|---|"]
    for group in groups:
        cell = summary.get(split, {}).get(group)
        if not cell:
            continue
        if group == "original":
            mine = f"{cell['cases'] - cell['caught']}/{cell['cases']} clean"
            lines.append(f"| original papers (must not be flagged) | **{mine}** | - | {SANKALAN[group]} |")
        else:
            lines.append(f"| {group} | **{cell['caught']}/{cell['cases']}** | {cell['right_source']}/{cell['cases']} | {SANKALAN[group]} |")
    return "\n".join(lines)


def evaluate(runs, params=None, variant="full", base="baseline"):
    """Rows re-decided offline: flagged when the baseline flagged, or when the whole-paper rules (overlap.aligned_rules, with
    `params` overriding its thresholds) flag a stored alignment. Used to set the judge and same-idea thresholds on dev
    without measuring again; the reported tables always come from real runs of the frozen checker."""
    import plagiarism_suite

    texts = {c["id"]: c["text"] for c in json.loads(plagiarism_suite.CACHE.read_text(encoding="utf-8"))}
    baseline = {(r["id"], r["split"]): r for r in runs.get(base, {}).get("rows", []) if "error" not in r}
    saved = {k: getattr(overlap, k) for k in (params or {})}
    out = []
    try:
        for k, v in (params or {}).items():
            setattr(overlap, k, v)
        for row in runs.get(variant, {}).get("rows", []):
            if "error" in row or (row["id"], row["split"]) not in baseline:
                continue
            aligned = {name: {"best": {n: ("", v, pos) for n, v, pos in item["aligned"]}, "profile": item["closeness"],
                              "judge": item.get("judge"), "full_text": item["full_text"]} for name, item in row["aligned"].items()}
            forced, ideas, _ = overlap.aligned_rules([""] * row["sentences"], aligned, {}, texts.get(row["id"], ""))
            out.append({**row, "flagged": baseline[(row["id"], row["split"])]["flagged"] or bool(forced) or bool(ideas),
                        "deep_flags": sorted(forced) + [f"same idea: {k}" for k in ideas]})
    finally:
        for k, v in saved.items():
            setattr(overlap, k, v)
    return out


def calibrate(rows, sentence_floor=None):
    """The whole-paper rule's thresholds, chosen on the dev rows only: every (ALIGN, ALIGN_MIN, ALIGN_SHARE) that flags no
    dev original, ranked by dev paraphrases caught, then by the margin to the closest original."""
    from prove.lab.align import in_order

    dev = [r for r in rows if r.get("split") == "dev" and "error" not in r]
    positives = [r for r in dev if r["kind"] in ("llm_paraphrase", "hand_paraphrase")]
    originals = [r for r in dev if r["kind"] == "original"]

    def strength(row, threshold):
        """max over sources of (in-order count, share) at the threshold"""
        best = (0, 0.0)
        for item in row["aligned"].values():
            hits = [(n, pos) for n, v, pos in item["aligned"] if v >= threshold]
            best = max(best, (in_order(hits), len(hits) / max(1, row["sentences"])))
        return best

    grid = []
    for t in [x / 100 for x in range(70, 93)]:
        pos = [strength(r, t) for r in positives]
        neg = [strength(r, t) for r in originals]
        for k in range(3, 16):
            for share in [x / 100 for x in range(5, 55, 5)]:
                hit = lambda s: s[0] >= k and s[1] >= share  # noqa: E731,B023
                if any(hit(s) for s in neg):
                    continue
                caught = sum(hit(s) for s in pos)
                margin = min((k - s[0] for s in neg if s[1] >= share), default=k)
                grid.append({"ALIGN": t, "ALIGN_MIN": k, "ALIGN_SHARE": share, "dev_caught": caught, "dev_positives": len(pos),
                             "margin_in_sentences": margin})
    grid.sort(key=lambda g: (-g["dev_caught"], -g["margin_in_sentences"], -g["ALIGN"]))
    worst = {r["id"]: {f"{t:.2f}": strength(r, t) for t in (0.75, 0.8, 0.85)} for r in originals}
    return {"best": grid[:15], "originals_strength": worst,
            "positives_strength": {r["id"]: {f"{t:.2f}": strength(r, t) for t in (0.75, 0.8, 0.85)} for r in positives}}


def main():
    import faulthandler

    # if a case hangs, its stack is written to the log every 5 minutes, so the cause can be read
    faulthandler.dump_traceback_later(300, repeat=True, file=sys.stderr)
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", default="", help="groups, e.g. llm_paraphrase,original")
    parser.add_argument("--split", default="dev", help="dev, test, legacy (comma list)")
    parser.add_argument("--variant", default="full", choices=sorted(VARIANTS))
    parser.add_argument("--ids", default="")
    parser.add_argument("--save-as", default="", help="store the rows under this name (e.g. a cached re-run for latency)")
    parser.add_argument("--calibrate", action="store_true", help="choose thresholds from the stored dev rows")
    parser.add_argument("--report", action="store_true", help="write plagiarism_bench.json from the stored runs")
    parser.add_argument("--evaluate", default="", help='re-decide stored rows offline, e.g. {"IDEA_PROFILE": 0.7}')
    args = parser.parse_args()
    runs = json.loads(RUNS.read_text(encoding="utf-8")) if RUNS.exists() else {}
    if args.calibrate:
        print(json.dumps(calibrate(runs.get("full", {}).get("rows", [])), indent=1))
        return 0
    if args.report:
        return report(runs)
    if args.evaluate:
        rows = evaluate(runs, json.loads(args.evaluate))
        for row in rows:
            print(f"{row['split']:5} {row['kind']:16} {row['id']:24} flagged={row['flagged']!s:5} {row['deep_flags']}")
        print(json.dumps(summarise(rows), indent=1))
        return 0
    splits = set(args.split.split(","))
    only, ids = set(filter(None, args.only.split(","))), set(filter(None, args.ids.split(",")))
    cases = [c for c in load_cases(splits) if (not only or (c.get("kind") or c["group"]) in only) and (not ids or c["id"] in ids)]
    name = args.save_as or args.variant
    stored = {(r["id"], r["split"]): r for r in runs.get(name, {}).get("rows", [])}
    for case in cases:
        log(f"Checking {case['id']} ({args.variant})")
        try:
            row = check(case, VARIANTS[args.variant])
        except Exception as exc:  # noqa: BLE001 - one failed case is recorded, not fatal
            row = {"id": case["id"], "kind": case.get("kind") or case["group"], "split": case.get("split", "legacy"), "error": str(exc)[:200]}
        stored[(row["id"], row["split"])] = row
        log(f"   {({k: row.get(k) for k in ('flagged', 'right_source', 'verdicts', 'seconds', 'error')})}")
        runs = json.loads(RUNS.read_text(encoding="utf-8")) if RUNS.exists() else {}  # another variant may have been saved meanwhile
        runs[name] = {"rows": list(stored.values())}
        RUNS.write_text(json.dumps(runs, indent=1), encoding="utf-8")
    print(json.dumps(summarise(list(stored.values())), indent=1))
    return 0


def report(runs):
    """plagiarism_bench.json: the full checker's table per split next to Sankalan's, the baseline, the ablations on dev,
    the dev calibration and latency."""
    out = {"note": "Held-out test split: thresholds were chosen on dev only. Sankalan's numbers are from its own README, measured on "
                   "the run its thresholds were calibrated on.", "sankalan": SANKALAN}
    import plagiarism_suite

    cases = {c["id"]: c for c in json.loads(plagiarism_suite.CACHE.read_text(encoding="utf-8")) + build()}
    for run in runs.values():  # the expected titles may have been filled in after a row was measured
        for row in run["rows"]:
            case = cases.get(row["id"], {})
            expected = case.get("source") or case.get("source_title")
            if "error" not in row and expected:
                row["expected_source"] = expected
                names = row.get("flagged_sources") or [v[0] for v in row.get("verdicts", [])]
                row["right_source"] = bool(row["flagged"]) and right_source(expected, names)
    for variant, run in runs.items():
        out.setdefault("variants", {})[variant] = summarise(run["rows"])
    full = runs.get("full", {}).get("rows", [])
    summary = summarise(full)
    out["summary"] = summary
    out["tables"] = {split: table(summary, split) for split in ("test", "dev", "legacy") if split in summary}
    if "baseline" in runs:
        out["tables_baseline"] = {split: table(summarise(runs["baseline"]["rows"]), split) for split in ("test", "dev", "legacy")
                                  if split in summarise(runs["baseline"]["rows"])}
    out["calibration"] = calibrate(full)
    out["latency_seconds_per_paper"] = {}
    for name in ("full", "full_cached", "baseline"):
        for split in ("dev", "test"):
            times = sorted(r["seconds"] for r in runs.get(name, {}).get("rows", []) if r.get("split") == split and "seconds" in r)
            if times:
                out["latency_seconds_per_paper"][f"{name}/{split}"] = {"median": times[len(times) // 2], "max": times[-1], "papers": len(times)}
    out["cases"] = [{k: v for k, v in r.items() if k != "aligned"} for r in full]
    OUT.write_text(json.dumps(out, indent=1), encoding="utf-8")
    for text in out["tables"].values():
        print(text, "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
