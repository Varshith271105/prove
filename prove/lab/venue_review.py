"""A review on the venue's own form.

Each template may carry a review.json describing the venue's form; without one a general form is used and the
result says so. Three reviewers with different concerns read the paper separately, each led by a different model
provider where more than one is configured, so one model's blind spots are not repeated three times. A weakness has
to quote the paper, and a quote that is not in the paper is dropped, so invented criticism is visible. Points raised
by more than one reviewer are merged and ranked first.

Then each reviewer reads the merged points of the others, anonymised as Reviewer A, B and C, against the paper, and
confirms or rejects each one. A point most of its readers reject is moved to "disputed" and shown apart, not
deleted. All arithmetic (the mean, the spread, the votes) is done here, never by a model.

Version 5 makes the numbers mean something. Every criterion is scored against concrete anchors (what a 1, a 3 and a 5
look like), each reviewer answers a fixed checklist of evidence questions and estimates the chance of acceptance, and
the paper is compared, two at a time and in both orders, with reference papers of known outcome on the same topic.
A small logistic model fitted on development papers (never on the test papers) turns these signals into a chance of
acceptance and a rating on the venue's scale; the raw panel mean is kept beside it. review_check.py measures it all.
"""
import statistics
import hashlib
import json
import re
from pathlib import Path

from .. import ROOT, log, textutil
from ..llm import get_router
from .overlap import embed

BENCHMARK = Path(__file__).with_name("review_check.json")
GENERAL = Path(__file__).with_name("general_form.json")
JOURNAL = Path(__file__).with_name("journal_form.json")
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

Score each criterion against its anchors below; a score between two anchors means between them. Justify every score in one
sentence that points at something specific in the paper.
{anchors}

Then answer each evidence check with "yes", "partly", "no" or "n/a" (n/a only when the check cannot apply to this kind of paper),
and for "yes" or "partly" copy a short exact quote (5 to 20 words) from the paper that shows it:
{checks}

Weaknesses: give the ones that would really drive your score, most serious first, including what a reviewer at this venue would expect
and not find (a baseline, an ablation, statistics, a limitation, a data or code statement). For each one copy a short exact quote
(5 to 20 words) from the paper that shows the problem, or an empty string when the problem is something missing; name the section
it concerns; and say concretely what would resolve it, using only what the authors could do.

Answer with JSON only:
{{"summary": "2-3 sentences", "strengths": ["..."],
 "weaknesses": [{{"point": "...", "severity": "major|minor", "category": "{categories}", "section": "...", "quote": "...", "fix": "what would resolve it"}}],
 "questions": ["..."], {fields}, "justifications": {{{justify}}},
 "checks": {{{check_fields}}},
 "digest": "80-120 neutral words for someone who has not read the paper: the problem, the method, the main evidence (datasets, baselines, key numbers) and the main claim. No opinion.",
 "accept_probability": <0-100: the chance that this venue accepts the paper, given the bar above>,
 "rating": <one of {scale}>}}

THE SUBMISSION (LaTeX source; figures are not shown, so do not criticise how they look)
{paper}"""


# Concrete anchors per criterion, lowest to highest. The idea of anchoring every level of a criterion with a description,
# so "3" means the same to every reviewer and on every run, comes from Sanakalan's review rubric; the anchors are Prove's.
ANCHORS = {
    "soundness": (
        "a central claim is wrong or untested: a flawed derivation, test data leaking into training, or no experiment that tests it",
        "the main claim rests on thin evidence: weak or missing baselines, one small setting, no ablation of the key component",
        "claims mostly supported, but important controls, baselines or statistics are missing, so part of the result could have another cause",
        "claims supported by fitting experiments or proofs, strong recent baselines and ablations; only minor gaps",
        "every claim backed by thorough, controlled evidence (several settings, variance reported, ablations); obvious objections anticipated"),
    "presentation": (
        "the method cannot be understood or reproduced from the text",
        "key parts (method, setup, notation) unclear or missing; prior work barely discussed",
        "understandable with effort; some details or the positioning against prior work are missing",
        "clear and well organised; method and setup can be followed and the work is placed in context",
        "exceptionally clear; a reader could re-implement it, and the relation to prior work is precise"),
    "contribution": (
        "nothing beyond existing work, or a problem no one at this venue needs solved",
        "incremental: a small variation of known methods with small gains, or a narrow niche",
        "real but modest: useful to part of the community; novelty limited or gains moderate",
        "a clear, original contribution that many at this venue would use or build on",
        "a significant advance: a new idea, capability or insight likely to change how others work"),
    "originality": (
        "already done: the same idea appears in prior work, cited or not",
        "a combination or small change of known techniques; differences from prior work minor or unstated",
        "some new elements, but close prior work does most of it",
        "a clearly new method, analysis or finding, precisely distinguished from prior work",
        "a genuinely new idea or perspective with no close precedent"),
    "reproducibility": (
        "impossible to reproduce: data, method details and settings are missing",
        "key details (data, hyperparameters, procedure) missing",
        "reproducible with effort; several details must be guessed",
        "reproducible; only minor details missing",
        "fully reproducible: code, data and every setting given"),
    "relevance": (
        "outside the venue's scope",
        "weak fit; matters to few of its readers",
        "acceptable fit for part of its readership",
        "a good fit that many readers care about",
        "central to what the venue is for"),
}
ANCHORS.update(novelty=ANCHORS["originality"], significance=ANCHORS["contribution"], clarity=ANCHORS["presentation"],
               rigour=ANCHORS["soundness"], rigor=ANCHORS["soundness"], validity=ANCHORS["soundness"])
GENERIC_ANCHORS = ("a flaw on this criterion that alone would sink the paper at this venue", "serious problems that need major revision",
                   "acceptable after revision", "good, with minor issues", "as good as the best papers this venue publishes")
# Evidence a reviewer at a selective venue looks for. Answers are scored yes 1, partly 0.5, no 0; n/a is left out.
CHECKS = {
    "claims_supported": "Is every main claim tested by an experiment or proved?",
    "baselines": "Is the method compared with strong, recent baselines (or the state of the art) under the same conditions?",
    "ablations": "Do ablations or controls isolate what each part of the method contributes?",
    "statistics": "Are results reported with variance, several seeds, confidence intervals or significance tests?",
    "breadth": "Is it evaluated on more than one dataset, task or setting of realistic scale?",
    "limitations": "Are limitations and failure cases discussed honestly?",
    "reproducibility": "Are there enough details (hyperparameters, data, code) to reproduce the results?",
}
ANSWER = {"yes": 1.0, "partly": 0.5, "no": 0.0}
PAIR = """Two submissions to {venue}, each described neutrally by someone who read it. Which one is more likely to be accepted there?
Judge substance: how much the problem matters, what is new, and how convincing the evidence is. The order in which they appear and
the length of a description mean nothing.

Paper 1: {a}

Paper 2: {b}

Answer with JSON only: {{"better": 1 or 2, "confidence": "low" | "medium" | "high"}}"""
CONFIDENCE = {"low": 0.6, "medium": 0.75, "high": 0.9}
PAIRS = 6  # reference papers per review: half accepted, half rejected, the closest in topic

VERSION = 5  # raise when the reviewers' prompts or scoring change, so older reviews are not reused
REUSE_FILE = "review_reuse.json"


def reuse_key(tex, form):
    """Same words, same form, same reviewers: a change of layout alone (spacing, figure size, moved floats) does not
    change what a reviewer reads, so its review can be reused and no model quota is spent."""
    from ..formatting.check import plain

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
        from ..formatting import rules_of

        if rules_of(venue).get("kind") == "journal":
            return json.loads(JOURNAL.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - an unknown venue gets the general form
        pass
    return form_for(None)


IDENTITY = ("author", "thanks", "affiliation", "affil", "institute", "email", "icmlauthor", "icmlaffiliation", "icmlcorrespondingauthor")


def drop_command(tex, name):
    """Remove every \\name[..]{...} with its (nested) braces."""
    out, i = [], 0
    pattern = re.compile(r"\\" + name + r"\*?\s*(?:\[[^\]]*\])?\s*\{")
    while True:
        match = pattern.search(tex, i)
        if not match:
            return "".join(out) + tex[i:]
        out.append(tex[i:match.start()])
        depth, j = 1, match.end()
        while j < len(tex) and depth:
            depth += {"{": 1, "}": -1}.get(tex[j], 0) if tex[j - 1] != "\\" else 0
            j += 1
        i = j


def anonymise(tex):
    """What a double-blind reviewer sees: no authors, affiliations, thanks or acknowledgements. Names and
    institutions sway a model as they sway people (prestige bias), and acknowledgements can carry the outcome."""
    for name in IDENTITY:
        tex = drop_command(tex, name)
    tex = re.sub(r"\\(?:sub)*section\*?\{\s*Acknowledge?ments?\s*\}.*?(?=\\(?:sub)*section|\\end\{document\}|$)", "", tex, flags=re.S | re.I)
    tex = re.sub(r"\\begin\{ack\}.*?\\end\{ack\}", "", tex, flags=re.S)
    return tex


def body(tex, limit=64000):
    tex = re.sub(r"(?<!\\)%.*", "", tex)
    tex = tex.split(r"\begin{document}", 1)[-1]
    tex = re.split(r"\\begin\{thebibliography\}|\\bibliography\{|\\printbibliography|\\appendix\b", tex)[0]
    tex = anonymise(tex)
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


def cross_review(points, reviews, paper, venue, router, leads, members=None):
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
            votes = (members or {}).get(name, router).generate("reflection", [CROSS.format(venue=venue, points=listing, paper=paper)], temperature=0.2,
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


def quoted(quote, plain):
    """Is the quote in the paper? A quote shortened with an ellipsis counts when every part of it (three words or more)
    is in the paper, in order; anything else not found word for word is not a quote."""
    parts = [_plain(p) for p in re.split(r"\.\.\.|\u2026|\[\.\.\.\]", quote)]
    parts = [p for p in parts if p]
    if not parts or any(len(p.split()) < 3 for p in parts) and len(parts) > 1:
        return bool(parts) and len(parts) == 1 and parts[0] in plain
    at = 0
    for part in parts:
        at = plain.find(part, at)
        if at < 0:
            return False
        at += len(part)
    return True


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
        data["checks"] = data["checks"] if isinstance(data.get("checks"), dict) else {}
        data["accept_probability"] = probability(data.get("accept_probability"))
        data["digest"] = " ".join(str(data.get("digest") or "").split())[:1200]
        return data if data["weaknesses"] else None

    return parse


def anchors_for(key):
    """The five anchors (lowest to highest) for a criterion, by its key or a word in it."""
    key = str(key).lower()
    return ANCHORS.get(key) or next((a for k, a in ANCHORS.items() if k in key), GENERIC_ANCHORS)


def anchor_lines(form):
    """Each criterion with an anchor for every whole score on its own scale, spread over the five levels."""
    lines = []
    for c in form["criteria"]:
        low, high, anchors = int(c["low"]), int(c["high"]), anchors_for(c["key"])
        lines.append(f"- {c['key']}:")
        for v in range(low, high + 1):
            lines.append(f"    {v}: {anchors[round((v - low) / ((high - low) or 1) * (len(anchors) - 1))]}")
    return "\n".join(lines)


def probability(value):
    """A model's chance as a fraction: 35, "35%", "0.35" all give 0.35. None when there is no number."""
    match = re.search(r"\d+(?:\.\d+)?", str(value if value is not None else ""))
    if not match:
        return None
    x = float(match.group())
    if x <= 1 and "." in match.group():  # already a fraction
        return x
    return min(max(x / 100, 0.0), 1.0)


def ground_checks(raw, plain):
    """The checklist, kept only where it is grounded: a quote not found in the paper is dropped, and a "yes" whose
    evidence is not shown in the paper's own words counts as "partly". Returns (checks, quotes not in the paper)."""
    out, invented = {}, 0
    raw = raw if isinstance(raw, dict) else {}
    for key in CHECKS:
        item = raw.get(key)
        answer, quote = (item.get("answer"), item.get("quote")) if isinstance(item, dict) else (item, "")
        answer = str(answer or "").lower().strip().replace("partially", "partly")
        answer = next((a for a in (*ANSWER, "n/a") if answer.startswith(a)), None)
        if answer is None:
            continue
        quote = " ".join(str(quote or "").split())
        if quote and not quoted(quote, plain):
            invented, quote = invented + 1, ""
        if answer == "yes" and not quote:
            answer = "partly"
        out[key] = {"answer": answer, "quote": quote}
    return out, invented


def check_score(checks):
    """Share of the evidence a careful reviewer looks for that the paper shows (n/a left out); None when unanswered."""
    values = [ANSWER[c["answer"]] for c in checks.values() if c["answer"] in ANSWER]
    return sum(values) / len(values) if values else None


def member(router, index):
    """The router as panel member `index` sees it: within each provider the models are rotated, so the reviewers lead
    with different models of one family when several are available (a more diverse panel at no extra cost). Rate
    limits, the cache and the token ledger stay shared."""
    import copy

    chain = list(getattr(router, "chains", {}).get("reflection") or [])
    if index == 0 or len(chain) < 2:
        return router
    by = {}
    for spec in chain:
        by.setdefault(getattr(spec, "provider", None), []).append(spec)
    rotated = {p: specs[index % len(specs):] + specs[:index % len(specs)] for p, specs in by.items()}
    taken = {p: 0 for p in by}
    order = []
    for spec in chain:
        p = getattr(spec, "provider", None)
        order.append(rotated[p][taken[p]])
        taken[p] += 1
    clone = copy.copy(router)
    clone.chains = {**router.chains, "reflection": order}
    return clone


def _pair_parse(text):
    data = textutil.parse_json(text)
    if not isinstance(data, dict) or str(data.get("better")).strip() not in ("1", "2"):
        return None
    return {"better": int(str(data["better"]).strip()), "confidence": str(data.get("confidence") or "medium").lower()}


def pair_chance(first, second, mine_first):
    """P(this paper is the stronger) from the two orders' answers. Asking in both orders and averaging cancels a
    judge's preference for whichever paper comes first (position bias)."""
    chances = []
    for answer, mine_is in ((first, 1 if mine_first else 2), (second, 2 if mine_first else 1)):
        if answer:
            p = CONFIDENCE.get(answer["confidence"], 0.75)
            chances.append(p if answer["better"] == mine_is else 1 - p)
    return sum(chances) / len(chances) if chances else None


def pick_references(digest, bank, embed_fn=embed, k=PAIRS, exclude=()):
    """The k reference papers closest in topic, half accepted and half rejected, so the comparison is balanced."""
    bank = [r for r in bank if r.get("digest") and r.get("title") not in exclude]
    if not bank or not digest:
        return []
    vectors = embed_fn([digest] + [r["digest"] for r in bank])
    sims = [float(vectors[0] @ v) for v in vectors[1:]]
    out = []
    for accepted in (True, False):
        side = sorted((i for i, r in enumerate(bank) if bool(r.get("accepted")) == accepted), key=lambda i: -sims[i])
        out += [bank[i] for i in side[: k // 2]]
    return out


def relative(digest, bank, venue, router, embed_fn=embed, k=PAIRS, exclude=()):
    """Pairwise judgement against reference papers of known outcome on the same topic. The idea of judging relative
    to known papers rather than on an absolute scale is a standard remedy for drifting absolute LLM scores."""
    refs = pick_references(digest, bank, embed_fn, k, exclude)
    pairs, first_won = [], []
    for ref in refs:
        answers = []
        for a, b in ((digest, ref["digest"]), (ref["digest"], digest)):
            try:
                answers.append(router.generate("fast", [PAIR.format(venue=venue, a=a, b=b)], temperature=0, parse=_pair_parse))
            except Exception as exc:  # noqa: BLE001 - a comparison that cannot be made is left out, not guessed
                log(f"   ! comparison not made: {str(exc)[:100]}")
                answers.append(None)
        first_won += [ans["better"] == 1 for ans in answers if ans]
        chance = pair_chance(answers[0], answers[1], mine_first=True)
        if chance is not None:
            pairs.append({"title": ref["title"], "accepted": bool(ref.get("accepted")), "chance": round(chance, 3)})
    if not pairs:
        return None
    side = lambda acc: [p["chance"] for p in pairs if p["accepted"] == acc]  # noqa: E731
    mean = lambda xs: round(sum(xs) / len(xs), 3) if xs else None  # noqa: E731
    return {"score": mean([p["chance"] for p in pairs]), "vs_accepted": mean(side(True)), "vs_rejected": mean(side(False)),
            "pairs": pairs, "first_position_won": mean([float(x) for x in first_won])}


def signals(result):
    """The numbers the calibration reads, each on a 0-1 scale so one model can read any form."""
    low, high = result["scale"]
    width = (high - low) or 1
    out = {"rating": (result["panel_rating"] - low) / width}
    if result.get("accept_probability") is not None:
        out["accept_probability"] = result["accept_probability"]
    if result.get("checks_score") is not None:
        out["checks"] = result["checks_score"]
    for key, c in result.get("criteria", {}).items():
        out[f"criterion:{key}"] = (c["mean"] - c["low"]) / ((c["high"] - c["low"]) or 1)
    out["majors"] = float(sum(w["severity"] == "major" for w in result.get("weaknesses", [])))
    if (result.get("relative") or {}).get("score") is not None:
        out["relative"] = result["relative"]["score"]
    return out


def fit_logistic(X, y, l2=1.0, iters=60):
    """L2-penalised logistic regression by Newton's method (the intercept is not penalised). Returns (weights, bias)."""
    import numpy as np

    X, y = np.asarray(X, dtype=float), np.asarray(y, dtype=float)
    A = np.hstack([X, np.ones((len(X), 1))])
    w = np.zeros(A.shape[1])
    penalty = np.eye(A.shape[1]) * l2
    penalty[-1, -1] = 0.0
    for _ in range(iters):
        p = 1 / (1 + np.exp(-np.clip(A @ w, -30, 30)))
        grad = A.T @ (p - y) + penalty @ w
        hess = A.T @ (A * (p * (1 - p))[:, None]) + penalty + np.eye(A.shape[1]) * 1e-9
        step = np.linalg.solve(hess, grad)
        w -= step
        if np.abs(step).max() < 1e-8:
            break
    return w[:-1].tolist(), float(w[-1])


def fit_calibration(rows, names, accepted, real_ratings, l2=1.0, base_rate=None, venue=None, note=""):
    """Fit the calibration on development rows (dicts of signals). Features are standardised; the rating map is a
    straight line from the fitted log-odds to the real mean rating, so the rating lands on the venue's own scale."""
    import numpy as np

    X = np.array([[r[n] for n in names] for r in rows], dtype=float)
    mean, sd = X.mean(0), X.std(0)
    sd = sd.round(6)
    sd[sd == 0] = 1.0  # a signal that does not vary carries no information (and must not divide by zero)
    weights, bias = fit_logistic((X - mean) / sd, accepted, l2)
    logits = ((X - mean) / sd) @ np.array(weights) + bias
    slope, intercept = np.polyfit(logits, np.asarray(real_ratings, dtype=float), 1) if len(set(logits.round(9))) > 1 else (0.0, float(np.mean(real_ratings)))
    return {"venue": venue, "features": list(names), "mean": mean.round(6).tolist(), "sd": sd.round(6).tolist(),
            "weights": [round(w, 6) for w in weights], "bias": round(bias, 6), "l2": l2,
            "rating": {"slope": round(float(slope), 6), "intercept": round(float(intercept), 6)},
            "train_rate": round(float(np.mean(accepted)), 4), "base_rate": base_rate, "note": note}


def logit_of(model, feats):
    """The model's log-odds for one paper, or None when a signal it needs is missing."""
    if not model or any(feats.get(n) is None for n in model["features"]):
        return None
    z = [(feats[n] - m) / s for n, m, s in zip(model["features"], model["mean"], model["sd"])]
    return sum(w * v for w, v in zip(model["weights"], z)) + model["bias"]


def calibrate(model, feats, form):
    """The calibrated chance of acceptance (balanced, and at the venue's real acceptance rate) and, on the form the
    model was fitted on, the calibrated rating. None when the model cannot read this review."""
    import math

    z = logit_of(model, feats)
    if z is None:
        return None
    sigmoid = lambda t: 1 / (1 + math.exp(-max(min(t, 30), -30)))  # noqa: E731
    out = {"accept_probability": round(sigmoid(z), 3), "fitted_on": model.get("note", ""), "same_venue": model.get("venue") == form["venue"]}
    rate, train = model.get("base_rate"), model.get("train_rate") or 0.5
    if rate:  # move from the balanced training set to the venue's own acceptance rate (a prior shift of the log-odds)
        out["at_base_rate"] = round(sigmoid(z + math.log(rate / (1 - rate)) - math.log(train / (1 - train))), 3)
    if out["same_venue"] and form.get("rating"):
        scale = [v["value"] for v in form["rating"]]
        rating = model["rating"]["intercept"] + model["rating"]["slope"] * z
        out["rating"] = round(min(max(rating, min(scale)), max(scale)), 2)
    return out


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


def measure(tex, form, router=None, embed_fn=embed, focuses=tuple(FOCUS), cross=True, sample=0, references=None, calibration=None,
            exclude=()):
    """sample: a different number asks for fresh reviews instead of the cached ones (for measuring how stable they are).
    references: papers of known outcome to compare with ([] for none; by default the development papers saved with the
    benchmark). calibration: the fitted model (False for none; by default the saved one). exclude: reference titles to
    leave out (a development paper is never compared with itself)."""
    router = router or get_router()
    found = providers(router)
    leads = {name: found[i % len(found)] for i, name in enumerate(focuses)} if len(found) > 1 else {}
    members = {name: member(router, i) for i, name in enumerate(focuses)}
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
                               justify=", ".join(f'"{c["key"]}": "..."' for c in form["criteria"]), anchors=anchor_lines(form),
                               checks="\n".join(f"- {k}: {q}" for k, q in CHECKS.items()),
                               check_fields=", ".join(f'"{k}": {{"answer": "yes|partly|no|n/a", "quote": "..."}}' for k in CHECKS))
        review = members[name].generate("reflection", [prompt], temperature=0.6, parse=_parser(form), sample=sample,
                                        **({"lead": leads[name]} if name in leads else {}))
        answered = getattr(getattr(router, "answered", None), "model", None)
        for w in review["weaknesses"]:
            quote = str(w.get("quote") or "").strip()
            if quote and not quoted(quote, plain):
                invented += 1
                quote = ""
            category = str(w.get("category") or "").lower().strip()
            w.update(point=str(w["point"]), quote=quote, fix=str(w.get("fix") or ""),
                     severity="major" if str(w.get("severity")).lower() == "major" else "minor",
                     category=category if category in CATEGORIES else "", section=" ".join(str(w.get("section") or "").split())[:80])
        review["checks"], unfound = ground_checks(review.get("checks"), plain)
        invented += unfound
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
            criteria[c["key"]] = {"mean": round(sum(values) / len(values), 2), "high": c["high"], "low": c["low"],
                                  "scores": values, "why": [w for w in why if w]}
    chances = [r["accept_probability"] for r in reviews.values() if r.get("accept_probability") is not None]
    scores = [s for s in (check_score(r["checks"]) for r in reviews.values()) if s is not None]
    checks = {}
    for key, question in CHECKS.items():
        answers = [r["checks"][key] for r in reviews.values() if key in r["checks"]]
        if answers:
            checks[key] = {"question": question, "answers": [a["answer"] for a in answers],
                           "quotes": [a["quote"] for a in answers if a["quote"]][:2]}
    digest = next((r["digest"] for r in reviews.values() if r.get("digest")), "")
    benchmark = json.loads(BENCHMARK.read_text(encoding="utf-8")) if BENCHMARK.exists() else {}
    bank = benchmark.get("references", []) if references is None else references
    result = {
        "venue": form["venue"], "form_source": form["source"], "rating": round(mean, 2), "panel_rating": round(mean, 2),
        "ratings": dict(zip(reviews, ratings)), "scale": [min(scale), max(scale)], "accept_line": form["accept_line"],
        "leaning": "accept" if mean >= form["accept_line"] else "reject",
        "criteria": criteria, **_panel(reviews, merge(reviews, embed_fn), paper, form, router, leads, cross, scale, members),
        "strengths": [str(s) for r in reviews.values() for s in (r.get("strengths") or [])[:2]],
        "questions": [str(q) for r in reviews.values() for q in (r.get("questions") or [])[:2]],
        "quotes_not_in_paper": invented,
        "reviewers": [{"letter": LETTERS[i], "focus": name, "model": r.get("model"), "rating": r["rating"],
                       "accept_probability": r.get("accept_probability")} for i, (name, r) in enumerate(reviews.items())],
        "panel_note": panel_note(reviews, leads),
        "spread": spread(ratings, scale),
        "accept_probability": round(sum(chances) / len(chances), 3) if chances else None,
        "checks": checks, "checks_score": round(sum(scores) / len(scores), 3) if scores else None,
        "digest": digest,
        "relative": relative(digest, bank, form["venue"], router, embed_fn, exclude=exclude) if bank and digest else None,
        "benchmark": {k: v for k, v in benchmark.items() if not isinstance(v, (list, dict))} or None,  # the summary only
    }
    result["signals"] = signals(result)
    model = benchmark.get("calibration") if calibration is None else calibration
    result["calibrated"] = calibrate(model, result["signals"], form) if model else None
    if result["calibrated"]:
        if result["calibrated"].get("rating") is not None:
            result["rating"] = result["calibrated"]["rating"]
            if result.get("meta"):
                result["meta"]["recommendation"] = recommendation(result["rating"], form)
        result["leaning"] = "accept" if result["calibrated"]["accept_probability"] >= 0.5 else "reject"
    return result


def _panel(reviews, points, paper, form, router, leads, cross, scale, members=None):
    if not cross or len(reviews) < 2:
        kept, disputed, crossed = points, [], False
    else:
        kept, disputed = cross_review(points, reviews, paper, form["venue"], router, leads, members)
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
