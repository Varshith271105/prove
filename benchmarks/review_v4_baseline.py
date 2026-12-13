"""Frozen copy of the version 4 venue review (prove/lab/venue_review.py before version 5), kept only so that
review_check.py can measure the old reviewer on the same development and test papers as the new one ("before").
Not used by Prove itself. Imports are made absolute; nothing else is changed."""
import statistics
import hashlib
import json
import re
from pathlib import Path

from prove import ROOT, log, textutil
from prove.llm import get_router
from prove.lab.overlap import embed

BENCHMARK = (ROOT / "prove" / "lab" / "review_check.json")
GENERAL = (ROOT / "prove" / "lab" / "general_form.json")
JOURNAL = (ROOT / "prove" / "lab" / "journal_form.json")
CATEGORIES = ("soundness", "novelty", "clarity", "reproducibility", "literature", "significance", "ethics", "presentation")
SAME_POINT = 0.62
FOCUS = {
    "methods": "You care most about whether the evidence supports the claims: baselines, sample size, ablations, statistics, reproducibility.",
    "novelty": "You know the literature well. You care most about what is new compared with prior work and whether the contribution matters.",
    "reader": "You are an applied researcher. You care most about whether the problem is real, the explanation is clear and you could use the result.",
}
PROMPT = """You are reviewing a submission for {venue}. {about}

{focus}

Review it as a busy, fair and sceptical reviewer for this venue does. Be specific to this paper. Do not be kind by default: at this venue
{bar}

The review form:
{form}

Score each criterion against these anchors: the lowest score means a flaw that alone would sink the paper at this venue, the middle
means acceptable after revision, the highest means as good as the best papers this venue publishes. Justify every score in one
sentence that points at something specific in the paper.

Weaknesses: give the ones that would really drive your score, most serious first, including what a reviewer at this venue would expect
and not find (a baseline, an ablation, statistics, a limitation, a data or code statement). For each one copy a short exact quote
(5 to 20 words) from the paper that shows the problem, or an empty string when the problem is something missing; name the section
it concerns; and say concretely what would resolve it, using only what the authors could do.

Answer with JSON only:
{{"summary": "2-3 sentences", "strengths": ["..."],
 "weaknesses": [{{"point": "...", "severity": "major|minor", "category": "{categories}", "section": "...", "quote": "...", "fix": "what would resolve it"}}],
 "questions": ["..."], {fields}, "justifications": {{{justify}}}, "rating": <one of {scale}>}}

THE SUBMISSION (LaTeX source; figures are not shown, so do not criticise how they look)
{paper}"""


VERSION = 4  # raise when the reviewers' prompts or scoring change, so older reviews are not reused
REUSE_FILE = "review_reuse.json"


def reuse_key(tex, form):
    """Same words, same form, same reviewers: a change of layout alone (spacing, figure size, moved floats) does not
    change what a reviewer reads, so its review can be reused and no model quota is spent."""
    from prove.formatting.check import plain

    words = " ".join(re.findall(r"[a-z0-9]+", plain(body(tex)).lower()))
    return hashlib.sha256(json.dumps([VERSION, form, words], sort_keys=True).encode()).hexdigest()[:20]


def measure_reusing(run_dir, tex, form, **kwargs):
    path = Path(run_dir) / REUSE_FILE
    try:
        saved = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except ValueError:
        saved = {}
    key = reuse_key(tex, form)
    if key in saved:
        log("   same words as an earlier review: reusing it (no model calls)")
        return {**saved[key], "reused": True}
    result = measure(tex, form, **kwargs)
    saved = {k: v for k, v in list(saved.items())[-7:]}  # the last few versions are enough
    saved[key] = result
    path.write_text(json.dumps(saved), encoding="utf-8")
    return result


def form_for(template_dir=None):
    path = Path(template_dir) / "review.json" if template_dir else None
    return json.loads((path if path and path.exists() else GENERAL).read_text(encoding="utf-8"))


def form_of_venue(venue):
    """The venue's own form if it has one, the journal form for a journal, the general (conference) form otherwise."""
    if not venue or not re.fullmatch(r"[\w-]+", venue):
        return form_for(None)
    folder = ROOT / "templates" / venue
    if (folder / "review.json").exists():
        return form_for(folder)
    try:
        from prove.formatting import rules_of

        if rules_of(venue).get("kind") == "journal":
            return json.loads(JOURNAL.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - an unknown venue gets the general form
        pass
    return form_for(None)


def body(tex, limit=64000):
    tex = re.sub(r"(?<!\\)%.*", "", tex)
    tex = tex.split(r"\begin{document}", 1)[-1]
    tex = re.split(r"\\begin\{thebibliography\}|\\bibliography\{|\\printbibliography|\\appendix\b", tex)[0]
    return re.sub(r"\n\s*\n+", "\n\n", re.sub(r"[ \t]+", " ", tex)).strip()[:limit]


CROSS = """You reviewed this submission for {venue}. Below are the weaknesses the OTHER reviewers raised, anonymised. Read each
against the paper and say whether it is a fair criticism of THIS paper as written.

"confirm": the problem is really there and matters at this venue.
"reject": the paper already answers it, the point misreads the paper, or it would not matter to this venue.
Judge each on its own; do not defer to the other reviewers.

{points}

Answer with JSON only: {{"votes": [{{"n": <number>, "vote": "confirm" | "reject", "why": "one short sentence"}}]}}

THE SUBMISSION (LaTeX source)
{paper}"""
LETTERS = "ABCDEFGH"
META = """You are the handling editor for {venue}. Three reviewers reviewed a submission and checked each other's points. Below are the
points that survived that check, numbered, with how many reviewers confirmed them, and the reviewers' scores.

{points}

Scores: {scores}

Write the editor's summary and a revision plan the authors can work through, in order:
- "must": what has to change for the paper to be acceptable here (every major point belongs here unless it cannot be addressed).
- "should": what a careful author would also fix.
- "could": polish.
Each item names the point numbers it answers, the section to change, and a concrete action. Use only these points: add no new
criticism, and do not tell the authors to invent results. Where a point needs new experiments, say so plainly.

Respond with JSON only:
{{"summary": "3-4 sentences on the paper's main contribution and what stands between it and acceptance",
 "plan": [{{"points": [1, 2], "priority": "must|should|could", "section": "...", "action": "..."}}]}}"""


def providers(router):
    """The providers in the reviewers' chain, in its order."""
    seen = []
    for spec in getattr(router, "chains", {}).get("reflection", []):
        provider = getattr(spec, "provider", None)
        if provider and provider not in seen:
            seen.append(provider)
    return seen


def _votes_parser(count):
    def parse(text):
        data = textutil.parse_json(text)
        if not isinstance(data, dict) or not isinstance(data.get("votes"), list):
            return None
        votes = {}
        for v in data["votes"]:
            try:
                n = int(v.get("n"))
            except (AttributeError, TypeError, ValueError):
                continue
            if 1 <= n <= count and str(v.get("vote")).lower() in ("confirm", "reject"):
                votes[n] = {"vote": str(v["vote"]).lower(), "why": str(v.get("why", ""))[:300]}
        return votes or None

    return parse


def cross_review(points, reviews, paper, venue, router, leads):
    """Each reviewer votes on the points it did not raise. Adds "votes" to each point; returns (kept, disputed)."""
    letters = {name: LETTERS[i] for i, name in enumerate(reviews)}
    for p in points:
        p["votes"] = {letters[name]: {"vote": "confirm", "why": "raised it"} for name in p["by"]}
    for name in reviews:
        mine = [p for p in points if name not in p["by"]]
        if not mine:
            continue
        listing = "\n".join(f'{i}. (from Reviewer {", ".join(letters[b] for b in p["by"])}; {p["severity"]}) {p["point"]}'
                            + (f' Quote: "{p["quote"]}"' if p["quote"] else "") for i, p in enumerate(mine, 1))
        try:
            votes = router.generate("reflection", [CROSS.format(venue=venue, points=listing, paper=paper)], temperature=0.2,
                                    parse=_votes_parser(len(mine)), lead=leads.get(name))
        except Exception as exc:  # noqa: BLE001 - a missing vote leaves the point as it was, and says so
            log(f"   ! Reviewer {letters[name]} could not vote: {str(exc)[:120]}")
            continue
        for i, p in enumerate(mine, 1):
            if i in votes:
                p["votes"][letters[name]] = votes[i]
    kept, disputed = [], []
    for p in points:
        confirm = sum(v["vote"] == "confirm" for v in p["votes"].values())
        reject = len(p["votes"]) - confirm
        p["confirmed"], p["rejected"] = confirm, reject
        (disputed if reject > confirm else kept).append(p)
    kept.sort(key=lambda g: (-g["confirmed"], g["severity"] != "major", -len(g["by"])))
    return kept, disputed


def panel_note(reviews, leads):
    """Say so when the reviewers ended up on one model family, so the panel is not mistaken for independent models."""
    families = {str(r.get("model") or "").split(":")[0] for r in reviews.values()} - {"", "cache"}
    if len(families) != 1:
        return None
    family = next(iter(families))
    wanted = sorted(set(leads.values()) - {family})
    if wanted:
        return (f"Every reviewer used {family}: {', '.join(wanted)} could not take this paper (a free tier's request limit is smaller "
                "than the paper, or it was busy). Their views may share one model's blind spots. A key for another provider with a "
                "larger limit gives a mixed panel; see the README.")
    return (f"Every reviewer used {family}, the only provider configured for reviews; their views may share one model's blind spots. "
            "A key for a second provider gives a mixed panel; see the README.")


def spread(ratings, scale):
    """How far apart the reviewers are, in plain numbers."""
    values = list(ratings)
    width = max(scale) - min(scale) or 1
    gap = max(values) - min(values)
    return {"low": min(values), "high": max(values), "sd": round(statistics.pstdev(values), 2),
            "agreement": "close" if gap <= 0.2 * width else "split" if gap >= 0.4 * width else "some disagreement"}


def _plain(text):
    return " ".join(re.findall(r"[a-z0-9]+", re.sub(r"\\[a-zA-Z]+", " ", text.lower())))


def _parser(form):
    scale = [v["value"] for v in form["rating"]]

    def parse(text):
        data = textutil.parse_json(text)
        if not isinstance(data, dict) or not isinstance(data.get("weaknesses"), list):
            return None
        match = re.search(r"-?\d+(?:\.\d+)?", str(data.get("rating", "")))
        if not match:
            return None
        data["rating"] = min(scale, key=lambda s: abs(s - float(match.group())))
        data["weaknesses"] = [w for w in data["weaknesses"] if isinstance(w, dict) and str(w.get("point", "")).strip()]
        return data if data["weaknesses"] else None

    return parse


def merge(reviews, embed_fn=embed):
    """One list of points; the same point from several reviewers counts once, with how many raised it."""
    items = [(name, w) for name, review in reviews.items() for w in review["weaknesses"]]
    if not items:
        return []
    vectors = embed_fn([w["point"] for _, w in items])
    groups = []
    for (name, w), vector in zip(items, vectors):
        home = next((g for g in groups if name not in g["by"] and float(g["vector"] @ vector) >= SAME_POINT), None)
        if home:
            home["by"].append(name)
            if w["severity"] == "major":
                home["severity"] = "major"
            home["quote"] = home["quote"] or w["quote"]
        else:
            groups.append({**w, "by": [name], "vector": vector})
    groups.sort(key=lambda g: (-len(g["by"]), g["severity"] != "major"))
    return [{k: v for k, v in g.items() if k != "vector"} for g in groups]


def measure(tex, form, router=None, embed_fn=embed, focuses=tuple(FOCUS), cross=True, sample=0):
    """sample: a different number asks for fresh reviews instead of the cached ones (for measuring how stable they are)."""
    router = router or get_router()
    found = providers(router)
    leads = {name: found[i % len(found)] for i, name in enumerate(focuses)} if len(found) > 1 else {}
    paper = body(tex)
    plain = _plain(paper)
    scale = [v["value"] for v in form["rating"]]
    fields = ", ".join(f'"{c["key"]}": <{c["low"]}-{c["high"]}>' for c in form["criteria"])
    lines = [f"- {c['key']} ({c['low']} to {c['high']}): {c['question']}" for c in form["criteria"]]
    lines += ["- rating:"] + [f"    {v['value']}: {v['label']}" for v in form["rating"]]
    reviews, invented = {}, 0
    for name in focuses:
        prompt = PROMPT.format(venue=form["venue"], about=form.get("about", ""), focus=FOCUS[name], bar=form["bar"], form="\n".join(lines),
                               fields=fields, scale=scale, paper=paper, categories="|".join(CATEGORIES),
                               justify=", ".join(f'"{c["key"]}": "..."' for c in form["criteria"]))
        review = router.generate("reflection", [prompt], temperature=0.6, parse=_parser(form), sample=sample,
                                 **({"lead": leads[name]} if name in leads else {}))
        answered = getattr(getattr(router, "answered", None), "model", None)
        for w in review["weaknesses"]:
            quote = str(w.get("quote") or "").strip()
            if quote and _plain(quote) not in plain:
                invented += 1
                quote = ""
            category = str(w.get("category") or "").lower().strip()
            w.update(point=str(w["point"]), quote=quote, fix=str(w.get("fix") or ""),
                     severity="major" if str(w.get("severity")).lower() == "major" else "minor",
                     category=category if category in CATEGORIES else "", section=" ".join(str(w.get("section") or "").split())[:80])
        review["model"] = answered
        reviews[name] = review
        log(f"   {name} reviewer ({answered or 'model'}): {review['rating']}")
    ratings = [r["rating"] for r in reviews.values()]
    mean = sum(ratings) / len(ratings)
    criteria = {}
    for c in form["criteria"]:
        values = []
        for r in reviews.values():
            match = re.search(r"\d+(?:\.\d+)?", str(r.get(c["key"], "")))
            if match and c["low"] <= float(match.group()) <= c["high"]:
                values.append(float(match.group()))
        if values:
            why = [" ".join(str((r.get("justifications") or {}).get(c["key"], "")).split())[:300] for r in reviews.values()
                   if isinstance(r.get("justifications"), dict)]
            criteria[c["key"]] = {"mean": round(sum(values) / len(values), 1), "high": c["high"], "low": c["low"],
                                  "scores": values, "why": [w for w in why if w]}
    return {
        "venue": form["venue"], "form_source": form["source"], "rating": round(mean, 2), "ratings": dict(zip(reviews, ratings)),
        "scale": [min(scale), max(scale)], "accept_line": form["accept_line"], "leaning": "accept" if mean >= form["accept_line"] else "reject",
        "criteria": criteria, **_panel(reviews, merge(reviews, embed_fn), paper, form, router, leads, cross, scale),
        "strengths": [str(s) for r in reviews.values() for s in (r.get("strengths") or [])[:2]],
        "questions": [str(q) for r in reviews.values() for q in (r.get("questions") or [])[:2]],
        "quotes_not_in_paper": invented,
        "reviewers": [{"letter": LETTERS[i], "focus": name, "model": r.get("model"), "rating": r["rating"]} for i, (name, r) in enumerate(reviews.items())],
        "panel_note": panel_note(reviews, leads),
        "spread": spread(ratings, scale),
        "benchmark": json.loads(BENCHMARK.read_text(encoding="utf-8")) if BENCHMARK.exists() else None,
    }


def _panel(reviews, points, paper, form, router, leads, cross, scale):
    if not cross or len(reviews) < 2:
        kept, disputed, crossed = points, [], False
    else:
        kept, disputed = cross_review(points, reviews, paper, form["venue"], router, leads)
        crossed = True
    ratings = {LETTERS[i]: r["rating"] for i, r in enumerate(reviews.values())}
    return {"weaknesses": kept, "disputed": disputed, "cross_reviewed": crossed, **meta_review(kept, ratings, form, router)}


def recommendation(rating, form):
    """The form's own label for a rating, by code: the nearest step of its scale."""
    steps = form["rating"]
    return min(steps, key=lambda s: abs(s["value"] - rating))["label"]


def meta_review(points, ratings, form, router):
    """The editor's summary and a prioritised plan. The model may only refer to the points it is given; code checks
    each reference, and every major point that the plan leaves out is added as a must-fix with its reviewers' fix."""
    if not points:
        return {"meta": None}
    listing = "\n".join(
        f'{i}. [{p["severity"]}{", " + p["category"] if p.get("category") else ""}{", section: " + p["section"] if p.get("section") else ""}; '
        f'confirmed by {p.get("confirmed", len(p["by"]))}] {p["point"]}' + (f' Suggested fix: {p["fix"]}' if p.get("fix") else "")
        for i, p in enumerate(points, 1))
    scores = ", ".join(f"Reviewer {k}: {v}" for k, v in ratings.items())

    def parse(text):
        data = textutil.parse_json(text)
        return data if isinstance(data, dict) and isinstance(data.get("plan"), list) else None

    plan, summary = [], ""
    try:
        answer = router.generate("reflection", [META.format(venue=form["venue"], points=listing, scores=scores)], temperature=0.2, parse=parse)
        summary = " ".join(str(answer.get("summary") or "").split())[:1500]
        for item in answer["plan"]:
            if not isinstance(item, dict):
                continue
            refs = sorted({int(n) for n in item.get("points") or [] if str(n).strip().isdigit() and 1 <= int(n) <= len(points)})
            action = " ".join(str(item.get("action") or "").split())
            if not refs or not action:
                continue  # an item that answers no reviewer point is the editor's own criticism: not kept
            priority = str(item.get("priority") or "").lower()
            plan.append({"points": refs, "priority": priority if priority in ("must", "should", "could") else "should",
                         "section": " ".join(str(item.get("section") or "").split())[:80], "action": action[:600]})
    except Exception as exc:  # noqa: BLE001 - the plan is built from the points alone when the editor cannot answer
        log(f"   ! editor's summary not written: {str(exc)[:120]}")
    covered = {n for item in plan for n in item["points"]}
    for i, p in enumerate(points, 1):
        if i not in covered and (p["severity"] == "major" or not plan):
            plan.append({"points": [i], "priority": "must" if p["severity"] == "major" else "should",
                         "section": p.get("section", ""), "action": p.get("fix") or p["point"]})
    order = {"must": 0, "should": 1, "could": 2}
    plan.sort(key=lambda item: (order[item["priority"]], min(item["points"])))
    for item in plan:  # point numbers become the points themselves, so the plan reads on its own
        item["answers"] = [points[n - 1]["point"] for n in item["points"]]
    return {"meta": {"summary": summary, "plan": plan, "recommendation": recommendation(sum(ratings.values()) / len(ratings), form)}}
