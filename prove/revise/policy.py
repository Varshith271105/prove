"""The rule table: what the scores say, and who should act on it.

Deterministic on purpose: the same scores always give the same plan, and every step says which rule
chose it. A model never decides what to do next; models only do the step they are handed.

Each step has
  rule      the row of RULES that produced it
  agent     who acts: an agent of this program, "lab" (measure again) or "author" (only you can)
  status    ready | blocked (with why) | todo (for the author) | done
  targets   what exactly it is about
"""
import re

from ..lab import ai_signal
from ..lab.prose import paragraphs
from ..scholar import similarity

# what each agent is, and whether it exists yet
AGENTS = {
    "lab": {"name": "Measurement lab", "built": True},
    "reviser": {"name": "Reviser", "built": True,
                "does": "edits the sentences a reviewer criticised, using only facts already in your notes or paper"},
    "humaniser": {"name": "Humaniser", "built": True,
                  "does": "rewrites the paragraphs the AI detector flags in plainer style, with citations, numbers and maths locked "
                          "and every claim kept as strong as it was"},
    "rewording": {"name": "Rewording agent", "built": True,
                  "does": "rewrites or quotes text that matches a published paper, and cites the source when the idea is theirs"},
    "citer": {"name": "Citation agent", "built": True,
              "does": "confirms a close paper's published record, adds the reference and says how your work differs"},
    "formatter": {"name": "Template checker", "built": True,
                  "does": "checks the paper against the venue's rules and fixes the layout without changing what it says"},
    "author": {"name": "You", "built": True},
}

# rule id, what it watches, agent, priority (lower first)
RULES = [
    ("measure", "Scores missing, failed, or measured on an older version of the text", "lab", 0),
    ("copied_text", "Sentences that match a published paper word for word", "rewording", 1),
    ("copied_by_hand", "Matching sentences the rewording agent could not fix", "author", 1.5),
    ("over_page_limit", "Main text longer than the venue allows", "formatter", 2),
    ("template", "Desk-check failures the template checker can fix", "formatter", 2),
    ("template_by_hand", "Desk-check failures only you can fix", "author", 2.5),
    ("writing_weakness", "Reviewer criticism that better writing can answer", "reviser", 3),
    ("uncited_close_work", "Close published work the paper does not cite", "citer", 4),
    ("cite_by_hand", "Close work the citation agent could not add", "author", 4.5),
    ("acknowledge_limits", "Limits a reviewer found that the paper does not admit", "reviser", 5),
    ("evidence_weakness", "Reviewer criticism that needs new experiments, data or comparisons", "author", 6),
    ("ai_signal", "Passages the AI detectors flag", "humaniser", 7),
]
PRIORITY = {r[0]: r[3] for r in RULES}
LONG_RUN = 12  # words in one copied run that need rewording whatever the source
WATCHES = {r[0]: r[1] for r in RULES}

EVIDENCE_WORDS = re.compile(
    r"\b(baseline|ablation|experiment|benchmark|dataset|data set|statistical|significance|variance|sample size|"
    r"user study|participants|evaluat|compare|comparison|empirical|measure|runs?\b|seeds?|generaliz|"
    r"real[- ]world|more (documents|papers|domains)|single (document|paper|draft|case))", re.I)

CLASSIFY = """Each item below is a reviewer's criticism of a research paper.
For each, decide whether the authors can answer it by rewriting the paper with facts they ALREADY have,
or only by doing new work (new experiments, data, baselines, comparisons, user studies, more test cases).

Answer "writing" for: unclear explanation, missing definitions, overclaiming, a missing limitations or
threats-to-validity discussion, structure, missing discussion of related work, inconsistent terms.
Answer "evidence" when a satisfying answer needs results the paper does not have.

{items}

Respond with JSON only: {{"kinds": ["writing" | "evidence", ...]}} in the same order.
"""


def heuristic_kind(point):
    return "evidence" if EVIDENCE_WORDS.search(point) else "writing"


def classify(points, router=None):
    """'writing' or 'evidence' for each criticism. A model decides; a keyword rule stands in if it cannot."""
    if not points:
        return []
    from ..llm import LLMError, get_router
    from .. import textutil

    def parse(text):
        data = textutil.parse_json(text)
        kinds = data.get("kinds") if isinstance(data, dict) else None
        if isinstance(kinds, list) and len(kinds) == len(points) and all(k in ("writing", "evidence") for k in kinds):
            return kinds
        return None

    items = "\n".join(f"{i + 1}. {p}" for i, p in enumerate(points))
    try:
        return (router or get_router()).generate("fast", [CLASSIFY.format(items=items)], temperature=0, parse=parse)
    except LLMError:
        return [heuristic_kind(p) for p in points]


def detector_trust():
    """Whether any voting detector can see AI text written from detailed notes, as Prove writes."""
    try:
        detectors = ai_signal.calibration().get("detectors") or {}
    except ai_signal.LabError:
        detectors = {}
    used = [d for d in detectors.values() if d.get("used")]
    auroc = max([float((d.get("auroc") or {}).get("from_notes") or 0) for d in used] + [0.0])
    caught = max([float((d.get("caught") or {}).get("from_notes") or 0) for d in used] + [0.0])
    return {"auroc": round(auroc, 3), "caught": round(caught, 3), "trusted": auroc >= 0.9 and caught >= 0.6}


def _fresh(report, name, version):
    item = report.get(name)
    return bool(item and item.get("ok") and item.get("version") == version)


def _still_there(sentence, tex):
    """Whether a measured sentence is still in the paper, so an older measurement cannot ask for a fix twice."""
    if tex is None:
        return True
    plain = lambda t: " ".join(re.findall(r"[a-z0-9]+", t.lower()))  # noqa: E731
    return plain(sentence) in plain(re.sub(r"\"[^\"]{20,400}\"", " ", "\n".join(paragraphs(tex))))


def plan(report, version, kinds=None, attempted=(), pages=None, page_limit=None, tex=None, cited=(), reasons=None):
    """Every step the scores call for, in the order they should happen.

    kinds      {criticism text: "writing" | "evidence"}; criticisms not in it are sorted by keyword
    attempted  what the agents already tried on this paper (not handed to them again)
    tex, cited the paper now and the titles it cites, so a fix counts before everything is measured again
    reasons    {what was tried: why it failed}, shown to the author
    """
    kinds, reasons = kinds or {}, reasons or {}
    attempted = set(attempted)
    steps = []

    def add(rule, title, targets=(), status=None, why=""):
        agent = next(r[2] for r in RULES if r[0] == rule)
        info = AGENTS[agent]
        if status is None:
            status = "todo" if agent == "author" else "ready" if info["built"] else "blocked"
        if status == "blocked" and not why and not info["built"]:
            why = f"The {info['name'].lower()} is planned for phase {info['phase']} and not built yet."
        steps.append({"rule": rule, "watches": WATCHES[rule], "agent": agent, "agent_name": info["name"], "title": title,
                      "status": status, "why": why, "targets": list(targets)})

    stale = [n for n in ("ai_signal", "overlap", "novelty", "review", "template") if not _fresh(report, n, version)]
    if stale:
        missing = [n for n in stale if n not in report]
        add("measure", "Measure " + ", ".join(n.replace("_", " ") for n in stale),
            targets=stale, why=("Never measured: " + ", ".join(missing)) if missing else "Measured on an older version")

    overlap = report.get("overlap") or {}
    if overlap.get("ok"):
        matches = {}  # a sentence found in several papers is one job, for its longest match
        # what a journal's check would hold against the paper: sources with copied or paraphrased passages, a near copy,
        # or a long run. A short technical phrase shared with other papers ("using the AdamW optimizer with an initial
        # learning rate of") stays visible in Scores but is not rewritten.
        serious = {v["source"] for v in overlap.get("sources") or [] if v["verdict"] != "one sentence"}
        serious |= {a for v in overlap.get("sources") or [] for a in v.get("also_found_at", [])}
        judged = overlap.get("sources") is not None  # a measurement from before verdicts per source rewords every match
        worth = lambda m: not judged or m["source"] in serious or m.get("near_copy") or m["words"] >= LONG_RUN  # noqa: E731
        for m in overlap.get("matches", []):
            if worth(m) and _still_there(m["sentence"], tex) and m["words"] > matches.get(m["sentence"], {"words": 0})["words"]:
                matches[m["sentence"]] = {k: m[k] for k in ("sentence", "source", "shared", "words")}
        ready = [m for s, m in matches.items() if "copied:" + s not in attempted]
        left = [{**m, "problem": reasons.get("copied:" + s, "")} for s, m in matches.items() if "copied:" + s in attempted]
        if ready:
            add("copied_text", f"Reword or credit {len(ready)} sentence(s) that match published text", targets=ready)
        if left:
            add("copied_by_hand", f"{len(left)} matching sentence(s) to rewrite yourself", targets=left)

    desk = report.get("template") or {}
    if _fresh(report, "template", version) and desk.get("venue"):
        failed = [c for c in desk.get("checks", []) if c["status"] == "fail" and c["id"] != "similarity"]
        fixable = [{"check": c["id"], "rule": c["rule"], "detail": c["detail"], "severity": c["severity"]}
                   for c in failed if c["fix"] in ("auto", "agent") and "format:" + c["id"] not in attempted]
        by_hand = [{"check": c["id"], "rule": c["rule"], "detail": c["detail"], "severity": c["severity"], "where": c.get("where", []),
                    "problem": reasons.get("format:" + c["id"], "")}
                   for c in failed if c["fix"] == "author" or "format:" + c["id"] in attempted]
        if fixable:
            add("template", f"Fix {len(fixable)} desk-check failure(s) for {desk.get('venue_name') or desk['venue']}", targets=fixable,
                why="Editors check these before a paper reaches reviewers.")
        if by_hand:
            add("template_by_hand", f"{len(by_hand)} desk-check item(s) for you", targets=by_hand,
                why="These need content or decisions only the authors have.")
    elif page_limit and pages and pages > page_limit:
        add("over_page_limit", f"Main text runs to page {pages}; the limit is {page_limit}", targets=[{"pages": pages, "limit": page_limit}], status="blocked",
            why="This paper does not use a built-in venue, so the template checker has no rules for it. Shorten it yourself, or move it to a built-in venue.")

    review = report.get("review") or {}
    if review.get("ok"):
        writing, evidence = [], []
        for w in review.get("weaknesses", []):
            kind = kinds.get(w["point"]) or heuristic_kind(w["point"])
            target = {"point": w["point"], "severity": w.get("severity"), "quote": w.get("quote", ""), "fix": w.get("fix", ""),
                      "decided_by": "model" if w["point"] in kinds else "keywords"}
            (evidence if kind == "evidence" else writing).append(target)
        order = {"major": 0, "minor": 1}
        writing.sort(key=lambda t: order.get(t["severity"], 2))
        evidence.sort(key=lambda t: order.get(t["severity"], 2))
        todo = [t for t in writing if t["point"] not in attempted]
        if todo:
            add("writing_weakness", f"Revise for {len(todo)} reviewer point(s)", targets=todo,
                status="ready" if _fresh(report, "review", version) else "blocked",
                why="" if _fresh(report, "review", version) else "The review is of an older version; measure again first.")
        elif writing:
            add("writing_weakness", "Every writing point has been tried once", targets=writing, status="done",
                why="Points the reviser could not fix stay in the review; edit those by hand.")
        if evidence:
            fresh = _fresh(report, "review", version)
            unsaid = [t for t in evidence if "limits:" + t["point"] not in attempted]
            if unsaid:
                add("acknowledge_limits", f"State {len(unsaid)} limit(s) plainly in the paper", targets=unsaid,
                    status="ready" if fresh else "blocked",
                    why=("Saying it before a reviewer does reads as rigour, and stops the text from implying more than "
                         "you measured. It does not replace the missing results." if fresh
                         else "The review is of an older version; measure again first."))
            add("evidence_weakness", f"{len(evidence)} point(s) need new results from you", targets=evidence,
                why="Rewriting cannot answer these honestly. Run the experiment or comparison, add it to your notes, then revise.")

    novelty = report.get("novelty") or {}
    if novelty.get("ok"):
        close = [{"title": w["title"], "year": w.get("year"), "threat": w["threat"], "different": w.get("different", "")}
                 for w in novelty.get("works", []) if not w.get("cited") and w.get("threat") in ("high", "medium")
                 and not any(similarity(w["title"], c) > 0.85 for c in cited)]
        ready = [w for w in close if "cite:" + w["title"] not in attempted]
        left = [{**w, "problem": reasons.get("cite:" + w["title"], "")} for w in close if "cite:" + w["title"] in attempted]
        if ready:
            add("uncited_close_work", f"Cite and contrast {len(ready)} close paper(s)", targets=ready,
                why="Reviewers who know these papers will ask why they are missing. Read each one yourself before you submit.")
        if left:
            add("cite_by_hand", f"{len(left)} close paper(s) to cite yourself", targets=left,
                why="Add them to the references and say how your work differs.")

    ai = report.get("ai_signal") or {}
    # human papers get some passages flagged too (the baseline); act only on clearly more than they do
    ai_line = max(10, int((ai.get("baseline") or {}).get("human") or 0) + 5)
    if ai.get("ok") and (ai.get("flagged_share") or 0) > ai_line:
        tried = "humanise:" + version in attempted
        add("ai_signal", f"{ai['flagged_share']}% of passages flagged", targets=[{"flagged_share": ai["flagged_share"], "version": version}],
            status="done" if tried else None,
            why=reasons.get("humanise:" + version, "") if tried else
            "Only style changes: citations, numbers and maths are locked, and a paragraph is kept only if it says the same thing.")
    elif ai.get("ok"):
        trust = detector_trust()
        if not trust["trusted"]:
            add("ai_signal", "AI signal looks low, but the detector cannot be trusted on this kind of text", status="blocked",
                why=(f"On test papers the open detector caught only {round(trust['caught'] * 100)}% of AI text written from "
                     "detailed notes, so a low score here does not mean a commercial detector will pass the paper. "
                     "A commercial detector key is needed before the humaniser can be steered."))

    steps.sort(key=lambda s: PRIORITY[s["rule"]])
    return steps
