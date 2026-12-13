"""How close is the venue reviewer to real reviewers? Checked on ICLR 2026 papers with public reviews and decisions.

For each paper: our mean rating against the real mean, and how many of the points real reviewers raised we raised too.
The fair yardstick is how well one real reviewer predicts the others on the same papers, so that is measured the same way.

  python -m prove.lab.review_check <iclr_papers.json> [papers]
"""
import json
import os
import random
import re
import sys
import time
from pathlib import Path

from .. import ROOT, log, textutil
from ..llm import LLMError, Router, get_router
from ..scholar import similarity
from . import arxiv, venue_review

OUT = ROOT / ".cache" / "calibration" / "review_check.json"
JUDGE = """List A holds the weaknesses one set of reviewers found in a paper. List B holds points from other reviewers of the same paper.
For every point in B decide whether A raises the same concern about the same part of the work. A shared general theme ("needs more experiments")
is not enough; the concrete concern must match.

A:
{a}

B:
{b}

Answer with JSON only: {{"matched": [numbers of the points in B that A also raises]}}"""
SPLIT = """Split this reviewer's weaknesses into separate concrete points, one short sentence each, at most 8, in order of weight. Add nothing.

{text}

Answer with JSON only: {{"points": ["..."]}}"""


def ranks(values):
    order = sorted(range(len(values)), key=values.__getitem__)
    out = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        for k in range(i, j + 1):
            out[order[k]] = (i + j) / 2
        i = j + 1
    return out


def spearman(a, b):
    a, b = ranks(a), ranks(b)
    ma, mb = sum(a) / len(a), sum(b) / len(b)
    top = sum((x - ma) * (y - mb) for x, y in zip(a, b))
    low = (sum((x - ma) ** 2 for x in a) * sum((y - mb) ** 2 for y in b)) ** 0.5
    return top / low if low else 0.0


def weaknesses_of(text):
    part = text.split("[Weaknesses]:", 1)[-1]
    return part.split("[Questions]", 1)[0].strip()[:5000]


def sample(papers, count):
    """Half accepted, half rejected, at random, keeping those whose LaTeX is on arXiv."""
    rng = random.Random(11)
    out = []
    for accepted in (True, False):
        pool = [p for p in papers if len(p["reviews"]) >= 3 and (p["decision"].startswith("Accept") if accepted else p["decision"] == "Reject")]
        rng.shuffle(pool)
        found = 0
        for paper in pool[: count * 6]:
            if found == count // 2:
                break
            words = " ".join(w for w in "".join(c if c.isalnum() else " " for c in paper["title"]).split() if len(w) > 2)
            try:
                hit = next((h for h in arxiv.search(f"ti:({' AND '.join(words.split()[:8])})", 3) if similarity(h["title"], paper["title"]) > 0.9), None)
                tex = arxiv.source(hit["id"]) if hit else ""
            except Exception as exc:  # noqa: BLE001
                log(f"   skipped {paper['title'][:50]!r}: {str(exc)[:60]}")
                continue
            if len(venue_review.body(tex)) > 15000:
                out.append({**paper, "accepted": accepted, "tex": tex})
                found += 1
    return out


SETS = ROOT / ".cache" / "calibration" / "review_sets.json"
# ICLR 2026 decisions came out on 22 January 2026. Only papers whose first arXiv version was posted by December 2025
# are used (an arXiv id starts with the year and month of its first version), and that first version (v1) is what is
# read: a later version of an accepted paper is the camera-ready, which carries the reviewers' requested changes (and
# sometimes "accepted at ICLR"), so it would leak the outcome.
LAST_MONTH = "2512"


def fetch_source(arxiv_id):
    """The LaTeX of one arXiv version, from arxiv.org/src (the export API is often overloaded), read in memory only
    and cached where arxiv.source looks for it."""
    import requests

    path = arxiv.CACHE / (re.sub(r"[^\w.]", "_", arxiv_id) + ".tex")
    if path.exists():
        return path.read_text(encoding="utf-8")
    for attempt in range(4):
        arxiv.LIMIT.wait()
        rsp = requests.get(f"https://arxiv.org/src/{arxiv_id}", timeout=90, stream=True)
        if rsp.status_code == 200:
            data = b""
            for chunk in rsp.iter_content(1 << 16):
                data += chunk
                if len(data) > arxiv.MAX_BYTES:
                    raise ValueError("source is too large")
            tex = arxiv.join(arxiv._members(data))
            arxiv.CACHE.mkdir(parents=True, exist_ok=True)
            path.write_text(tex, encoding="utf-8")
            return tex
        if rsp.status_code not in (429, 500, 502, 503, 504):
            rsp.raise_for_status()
        time.sleep(5 * 2 ** attempt)
    raise ConnectionError("arXiv is busy")


def find_tex(paper, scholar=None):
    """(arxiv id, LaTeX of its first version) when the paper was on arXiv before the decision, else None. The arXiv id
    comes from Semantic Scholar's title match."""
    from ..scholar import Scholar

    scholar = scholar or Scholar()
    hit = scholar.match_title(paper["title"], threshold=0.9)
    found = ((hit or {}).get("externalIds") or {}).get("ArXiv")
    if not found or not re.fullmatch(r"\d{4}\.\d{4,5}", found) or found[:4] > LAST_MONTH:
        return None
    tex = fetch_source(found + "v1")
    return (found + "v1", tex) if len(venue_review.body(tex)) > 15000 else None


def build_sets(source, dev=36, test=40, seed=2026):
    """A development set (for choosing and fitting) and a held-out test set (only measured), each half accepted and
    half rejected, drawn at random from all ICLR 2026 papers with three or more public reviews. Saved to SETS; a paper
    already looked up is never looked up again. The 16 papers of the first check go to development, never to test."""
    saved = json.loads(SETS.read_text(encoding="utf-8")) if SETS.exists() else {"looked": {}}
    looked = saved["looked"]
    old = set()
    if OUT.exists():
        old = {r["title"] for r in json.loads(OUT.read_text(encoding="utf-8")).get("rows", [])}
    papers = json.load(open(source, encoding="utf-8"))
    rng = random.Random(seed)
    sets = {"dev": [], "test": []}
    for accepted in (True, False):
        pool = [p for p in papers if len(p["reviews"]) >= 3 and (p["decision"].startswith("Accept") if accepted else p["decision"] == "Reject")]
        rng.shuffle(pool)
        want = {"dev": dev // 2, "test": test // 2}
        for paper in pool:
            if all(len([p for p in sets[k] if p["accepted"] == accepted]) >= want[k] for k in want):
                break
            if paper["id"] not in looked:
                try:
                    found = find_tex(paper)
                except Exception as exc:  # noqa: BLE001 - one unreachable paper is skipped, not fatal
                    log(f"   skipped {paper['title'][:50]!r}: {str(exc)[:60]}")
                    continue
                looked[paper["id"]] = found[0] if found else None
                SETS.parent.mkdir(parents=True, exist_ok=True)
                SETS.write_text(json.dumps({**saved, "looked": looked}), encoding="utf-8")
            if not looked[paper["id"]]:
                continue
            row = {"id": paper["id"], "title": paper["title"], "decision": paper["decision"], "accepted": accepted,
                   "arxiv": looked[paper["id"]], "reviews": paper["reviews"]}
            have = lambda k, acc=accepted: len([p for p in sets[k] if p["accepted"] == acc])  # noqa: E731
            target = "dev" if paper["title"] in old or have("test") >= want["test"] else "test" if have("dev") >= want["dev"] else rng.choice(["dev", "test"])
            if have(target) < want[target]:
                sets[target].append(row)
                log(f"   {target} {'accept' if accepted else 'reject'} {len(sets[target])}: {paper['title'][:60]}")
    saved.update(sets, looked=looked, rule=f"ICLR 2026, >=3 reviews, arXiv v1 posted by 20{LAST_MONTH[:2]}-{LAST_MONTH[2:]}, seed {seed}")
    SETS.write_text(json.dumps(saved), encoding="utf-8")
    return sets


def load_sets():
    """{"dev": [...], "test": [...]} with each paper's LaTeX read from the arXiv cache."""
    saved = json.loads(SETS.read_text(encoding="utf-8"))
    return {k: [{**p, "tex": fetch_source(p["arxiv"])} for p in saved[k]] for k in ("dev", "test")}


def coverage(router, mine, theirs):
    parse = lambda t: (d := textutil.parse_json(t)) and isinstance(d, dict) and isinstance(d.get("matched"), list) and {"m": d["matched"]} or None  # noqa: E731
    listing = lambda items: "\n".join(f"{i}. {p}" for i, p in enumerate(items, 1))  # noqa: E731
    matched = router.generate("fast", [JUDGE.format(a=listing(mine), b=listing(theirs))], temperature=0, parse=parse)["m"]
    return len({int(m) for m in matched if str(m).isdigit() and 1 <= int(m) <= len(theirs)}) / len(theirs)


def check(paper, form, router):
    ours = venue_review.measure(paper["tex"], form, router=router)
    split = lambda t: (d := textutil.parse_json(t)) and isinstance(d, dict) and [str(p) for p in d.get("points") or []] or None  # noqa: E731
    points = [router.generate("fast", [SPLIT.format(text=weaknesses_of(r["text"]))], temperature=0, parse=split) for r in paper["reviews"][:4]]
    ratings = [r["rating"] for r in paper["reviews"]]
    others = [p for group in points[1:] for p in group]
    return {
        "title": paper["title"], "accepted": paper["accepted"], "real": sum(ratings) / len(ratings), "ours": ours["rating"],
        "one_human": ratings[0], "other_humans": sum(ratings[1:]) / (len(ratings) - 1),
        # same target for both: the points of reviewers 2..n
        "we_cover": coverage(router, [w["point"] for w in ours["weaknesses"]], others), "our_points": len(ours["weaknesses"]),
        "human_covers": coverage(router, points[0], others), "human_points": len(points[0]),
        "invented_quotes": ours["quotes_not_in_paper"],
    }


def summary(rows):
    mean = lambda key: sum(r[key] for r in rows) / len(rows)  # noqa: E731
    pairs = [(a["ours"], r["ours"]) for a in rows if a["accepted"] for r in rows if not r["accepted"]]
    return {
        "papers": len(rows), "rating_gap": round(mean("ours") - mean("real"), 2),
        "rating_error": round(sum(abs(r["ours"] - r["real"]) for r in rows) / len(rows), 2),
        "rank_agreement": round(spearman([r["ours"] for r in rows], [r["real"] for r in rows]), 2),
        "human_rank_agreement": round(spearman([r["one_human"] for r in rows], [r["other_humans"] for r in rows]), 2),
        "accept_vs_reject": round(sum((a > b) + 0.5 * (a == b) for a, b in pairs) / len(pairs), 2) if pairs else None,
        "points_covered": round(mean("we_cover"), 2), "human_points_covered": round(mean("human_covers"), 2),
        "our_points": round(mean("our_points"), 1), "human_points": round(mean("human_points"), 1),
    }


RUNS = ROOT / ".cache" / "calibration" / "review_runs"
RESULT = Path(__file__).with_name("review_check.json")
VENUE = "iclr2025"  # its form is the ICLR 2026 form
WORKERS = 3
# Signals the calibration may read, by idea, so each idea is measured on its own and in combination.
IDEAS = {
    "panel rating (anchored rubric)": ["rating"],
    "reviewers' chance of acceptance": ["accept_probability"],
    "criterion scores": ["criterion:soundness", "criterion:presentation", "criterion:contribution"],
    "evidence checks": ["checks"],
    "confirmed major weaknesses": ["majors"],
    "pairwise vs reference papers": ["relative"],
}


def baseline():
    """The frozen version 4 reviewer, for the "before" numbers."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("review_v4_baseline", ROOT / "benchmarks" / "review_v4_baseline.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def human_points(paper, router):
    split = lambda t: (d := textutil.parse_json(t)) and isinstance(d, dict) and [str(p) for p in d.get("points") or []] or None  # noqa: E731
    return [router.generate("fast", [SPLIT.format(text=weaknesses_of(r["text"]))], temperature=0, parse=split) for r in paper["reviews"][:4]]


def run_paper(paper, version, form):
    """One paper reviewed by one version; saved, so a rerun costs nothing. Cost is every call's tokens, cached or not:
    what a fresh review of this paper would spend."""
    from ..usage import Ledger

    folder = RUNS / version
    path = folder / f"{paper['id']}.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    folder.mkdir(parents=True, exist_ok=True)
    usage = folder / f"{paper['id']}.usage.json"
    usage.unlink(missing_ok=True)
    router = Router()
    router.ledger = Ledger(usage)
    if version == "v4":
        result = baseline().measure(paper["tex"], form, router=router)
        result["panel_rating"] = result["rating"]
    else:
        result = venue_review.measure(paper["tex"], form, router=router, references=[], calibration=False)
    cost = dict(router.ledger.totals)
    points = human_points(paper, router)
    ratings = [r["rating"] for r in paper["reviews"]]
    others = [p for group in points[1:] for p in group]
    row = {
        "id": paper["id"], "title": paper["title"], "accepted": paper["accepted"], "real": sum(ratings) / len(ratings),
        "one_human": ratings[0], "other_humans": sum(ratings[1:]) / (len(ratings) - 1), "panel": result["panel_rating"],
        "we_cover": coverage(router, [w["point"] for w in result["weaknesses"]], others), "our_points": len(result["weaknesses"]),
        "human_covers": coverage(router, points[0], others), "human_points": len(points[0]),
        "invented_quotes": result["quotes_not_in_paper"], "length": len(venue_review.body(paper["tex"])),
        "tokens": cost["live_tokens"] + cost["reused_tokens"], "calls": cost["live_calls"] + cost["reused_calls"],
        "signals": result.get("signals") or {"rating": (result["rating"] - result["scale"][0]) / (result["scale"][1] - result["scale"][0])},
        "digest": result.get("digest", ""), "result": {k: v for k, v in result.items() if k != "benchmark"},
    }
    path.write_text(json.dumps(row), encoding="utf-8")
    return row


def run_all(version, papers, form):
    from concurrent.futures import ThreadPoolExecutor

    def one(paper):
        try:
            row = run_paper(paper, version, form)
            log(f"   {version} {'accept' if row['accepted'] else 'reject'} real {row['real']:.1f} panel {row['panel']:.2f} cover {row['we_cover']:.0%}: {row['title'][:50]}")
            return row
        except LLMError as exc:
            log(f"   ! {version} stopped on {paper['title'][:50]!r}: {str(exc)[:160]}")
            return None

    from .overlap import embed

    embed(["load the embedding model once, before the threads (its import is not thread-safe)"])
    with ThreadPoolExecutor(WORKERS) as pool:
        return [r for r in pool.map(one, papers) if r]


def add_relative(dev, test, form):
    """Pairwise comparison with the development papers (a development paper is never compared with itself). Cached."""
    from ..usage import Ledger

    bank = [{"title": r["title"], "digest": r["digest"], "accepted": r["accepted"]} for r in dev if r["digest"]]
    for row in dev + test:
        path = RUNS / "v5" / f"{row['id']}.relative.json"
        if path.exists():
            saved = json.loads(path.read_text(encoding="utf-8"))
        else:
            router = Router()
            usage = RUNS / "v5" / f"{row['id']}.relative.usage.json"
            usage.unlink(missing_ok=True)
            router.ledger = Ledger(usage)
            try:
                rel = venue_review.relative(row["digest"], bank, form["venue"], router, exclude={row["title"]}) if row["digest"] else None
            except LLMError as exc:
                log(f"   ! pairwise stopped on {row['title'][:50]!r}: {str(exc)[:120]}")
                continue
            saved = {"relative": rel, "tokens": router.ledger.totals["live_tokens"] + router.ledger.totals["reused_tokens"],
                     "calls": router.ledger.totals["live_calls"] + router.ledger.totals["reused_calls"]}
            path.write_text(json.dumps(saved), encoding="utf-8")
        row["relative"] = saved["relative"]
        row["pair_tokens"], row["pair_calls"] = saved["tokens"], saved["calls"]
        if saved["relative"] and saved["relative"].get("score") is not None:
            row["signals"]["relative"] = saved["relative"]["score"]
    return bank


def auc(scores, labels):
    """Chance that a random accepted paper scores above a random rejected one (ties count half)."""
    pairs = [(a, b) for a, la in zip(scores, labels) if la for b, lb in zip(scores, labels) if not lb]
    return round(sum((a > b) + 0.5 * (a == b) for a, b in pairs) / len(pairs), 3) if pairs else None


def metrics(rows, score, rating, accept):
    """The same numbers for any predictor: score ranks papers, rating is on the venue's scale, accept is the call."""
    n = len(rows)
    labels = [r["accepted"] for r in rows]
    mean = lambda xs: round(sum(xs) / len(xs), 3)  # noqa: E731
    return {
        "papers": n, "accepted": sum(labels),
        "accept_vs_reject": auc(score, labels), "accuracy": mean([a == y for a, y in zip(accept, labels)]),
        "rank_agreement": round(spearman(score, [r["real"] for r in rows]), 3),
        "human_rank_agreement": round(spearman([r["one_human"] for r in rows], [r["other_humans"] for r in rows]), 3),
        "human_accept_vs_reject": auc([r["one_human"] for r in rows], labels),
        "human_accuracy": mean([(r["one_human"] >= 6) == y for r, y in zip(rows, labels)]),
        "rating_error": mean([abs(a - r["real"]) for a, r in zip(rating, rows)]),
        "rating_gap": round(mean(rating) - mean([r["real"] for r in rows]), 3),
        "points_covered": mean([r["we_cover"] for r in rows]), "human_points_covered": mean([r["human_covers"] for r in rows]),
        "our_points": round(mean([r["our_points"] for r in rows]), 1), "human_points": round(mean([r["human_points"] for r in rows]), 1),
        "quotes_not_in_paper": round(mean([r["invented_quotes"] for r in rows]), 2),
    }


def loo(rows, names, l2=1.0):
    """Leave-one-out chances on the development set: each paper predicted by a model fitted on all the others."""
    out = []
    for i in range(len(rows)):
        rest = rows[:i] + rows[i + 1:]
        model = venue_review.fit_calibration([r["signals"] for r in rest], names, [r["accepted"] for r in rest], [r["real"] for r in rest], l2)
        out.append(venue_review.calibrate(model, rows[i]["signals"], {"venue": None, "rating": []})["accept_probability"])
    return out


def usable(rows, names):
    return all(all(r["signals"].get(n) is not None for n in names) for r in rows)


def choose(dev, test, form, l2=1.0):
    """Every single idea and every combination of up to three, scored by leave-one-out on development only; the best
    is fitted on all development papers. The test papers are scored after the choice, for the record only."""
    from itertools import combinations

    keys = list(IDEAS)
    trials = []
    for size in (1, 2, 3, len(keys)):
        for combo in combinations(keys, size):
            names = [n for k in combo for n in IDEAS[k]]
            if not usable(dev, names) or not usable(test, names):
                continue
            chances = loo(dev, names, l2)
            trials.append({"ideas": list(combo), "features": names, "dev_auc": auc(chances, [r["accepted"] for r in dev]),
                           "dev_accuracy": round(sum((c >= 0.5) == r["accepted"] for c, r in zip(chances, dev)) / len(dev), 3)})
    # best leave-one-out AUC, then accuracy; fewer signals win a tie (less to overfit)
    best = max(trials, key=lambda t: (t["dev_auc"], t["dev_accuracy"], -len(t["features"])))
    for t in trials:  # the record: what each choice would have scored on test (not used to choose)
        model = venue_review.fit_calibration([r["signals"] for r in dev], t["features"], [r["accepted"] for r in dev], [r["real"] for r in dev], l2)
        p = [venue_review.calibrate(model, r["signals"], form)["accept_probability"] for r in test]
        t["test_auc"] = auc(p, [r["accepted"] for r in test])
        t["test_accuracy"] = round(sum((c >= 0.5) == r["accepted"] for c, r in zip(p, test)) / len(test), 3)
    return best, trials


def self_preference(rows):
    """How often a reviewer confirms a point raised by a reviewer on the same model, against a different model."""
    same, other = [], []
    for row in rows:
        result = row["result"]
        model = {r["letter"]: r.get("model") for r in result.get("reviewers", [])}
        letter = {r["focus"]: r["letter"] for r in result.get("reviewers", [])}
        for point in result.get("weaknesses", []) + result.get("disputed", []):
            raisers = {model.get(letter.get(b)) for b in point.get("by", [])}
            for voter, vote in (point.get("votes") or {}).items():
                if vote.get("why") == "raised it" or not model.get(voter) or model.get(voter) == "cache":
                    continue
                (same if model[voter] in raisers else other).append(vote["vote"] == "confirm")
    rate = lambda xs: round(sum(xs) / len(xs), 3) if xs else None  # noqa: E731
    return {"same_model_confirm": rate(same), "same_model_votes": len(same), "other_model_confirm": rate(other), "other_model_votes": len(other)}


def evaluate(source=None):
    """Build (or load) the sets, review every paper with both versions, fit on development, score test, write RESULT."""
    if not SETS.exists():
        build_sets(source)
    sets = load_sets()
    form = venue_review.form_of_venue(VENUE)
    accept_line = form["accept_line"]
    out = {"version": venue_review.VERSION, "before": {}, "after": {}, "raw_v5": {}}
    rows = {}
    for version in ("v5", "v4"):
        rows[version] = {k: run_all(version, sets[k], form) for k in ("dev", "test")}
    # both versions on the same papers only
    done = {k: {r["id"] for r in rows["v5"][k]} & {r["id"] for r in rows["v4"][k]} for k in ("dev", "test")}
    for version in rows:
        for k in rows[version]:
            rows[version][k] = sorted((r for r in rows[version][k] if r["id"] in done[k]), key=lambda r: r["id"])
    dev, test = rows["v5"]["dev"], rows["v5"]["test"]
    bank = add_relative(dev, test, form)
    for k in ("dev", "test"):
        v4 = rows["v4"][k]
        out["before"][k] = metrics(v4, [r["panel"] for r in v4], [r["panel"] for r in v4], [r["panel"] >= accept_line for r in v4])
        v5 = rows["v5"][k]
        out["raw_v5"][k] = metrics(v5, [r["panel"] for r in v5], [r["panel"] for r in v5], [r["panel"] >= accept_line for r in v5])
    best, trials = choose(dev, test, form)
    base = json.load(open(source, encoding="utf-8")) if source else None
    rate = round(sum(p["decision"].startswith("Accept") for p in base) / len(base), 3) if base else 0.28
    model = venue_review.fit_calibration([r["signals"] for r in dev], best["features"], [r["accepted"] for r in dev], [r["real"] for r in dev],
                                         base_rate=rate, venue=form["venue"], note=f"fitted on {len(dev)} ICLR 2026 development papers")
    chances = loo(dev, best["features"])
    dev_model_rating = [model["rating"]["intercept"] + model["rating"]["slope"] * venue_review.logit_of(model, r["signals"]) for r in dev]
    out["after"]["dev"] = {**metrics(dev, chances, dev_model_rating, [c >= 0.5 for c in chances]), "note": "chances leave-one-out; rating in-sample"}
    cal = [venue_review.calibrate(model, r["signals"], form) for r in test]
    out["after"]["test"] = metrics(test, [c["accept_probability"] for c in cal], [c["rating"] for c in cal], [c["accept_probability"] >= 0.5 for c in cal])
    every = dev + test
    tokens = [r["tokens"] + r.get("pair_tokens", 0) for r in every]
    calls = [r["calls"] + r.get("pair_calls", 0) for r in every]
    first = [r["relative"]["first_position_won"] for r in every if r.get("relative") and r["relative"].get("first_position_won") is not None]
    out.update(
        chosen=best, ideas=trials, calibration=model, references=bank,
        cost={"tokens_per_paper": round(sum(tokens) / len(tokens)), "calls_per_paper": round(sum(calls) / len(calls), 1),
              "v4_tokens_per_paper": round(sum(r["tokens"] for r in rows["v4"]["dev"] + rows["v4"]["test"]) / len(every)),
              "models": os.environ.get("PROVE_REFLECTION_MODELS", "default chain"),
              "note": "every call counted, cached or not; tokens estimated at four characters each where the service does not say"},
        debias={"length_vs_panel_rating": round(spearman([r["length"] for r in dev], [r["panel"] for r in dev]), 3),
                "length_vs_calibrated_chance": round(spearman([r["length"] for r in dev], chances), 3),
                "length_vs_real_rating": round(spearman([r["length"] for r in dev], [r["real"] for r in dev]), 3),
                "pairwise_first_position_won": round(sum(first) / len(first), 3) if first else None,
                **self_preference(every)},
        sets={k: {"papers": len(rows["v5"][k]), "accepted": sum(r["accepted"] for r in rows["v5"][k])} for k in ("dev", "test")},
        source=f"ICLR 2026 public reviews and decisions (OpenReview, via the JerMa88/ICLR_Peer_Reviews_2026 mirror); LaTeX of each paper's "
               f"first arXiv version posted before the decision; development set {len(dev)} papers, held-out test set {len(test)} papers",
    )
    # the top level is what the review shows beside each result: the held-out test numbers
    out.update({k: v for k, v in out["after"]["test"].items()})
    RESULT.write_text(json.dumps(out, indent=1), encoding="utf-8")
    log(json.dumps({k: out[k] for k in ("before", "raw_v5", "after", "chosen", "cost", "debias")}, indent=1))
    return out


def main(source, count=16):
    papers = sample(json.load(open(source, encoding="utf-8")), int(count))
    log(f"{len(papers)} papers with LaTeX")
    form, router = venue_review.form_of_venue("iclr2025"), get_router()
    rows = []
    for paper in papers:
        try:
            rows.append(check(paper, form, router))
        except LLMError as exc:
            log(f"   stopped on {paper['title'][:50]!r}: {str(exc)[:160]}")
            continue
        r = rows[-1]
        log(f"{'accept' if r['accepted'] else 'reject'} real {r['real']:.1f} ours {r['ours']:.1f} cover {r['we_cover']:.0%} (human {r['human_covers']:.0%})")
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text(json.dumps({"summary": summary(rows), "rows": rows}, indent=1), encoding="utf-8")
    if rows:
        log(json.dumps(summary(rows), indent=1))


if __name__ == "__main__":
    if sys.argv[1:2] == ["evaluate"]:
        evaluate(*sys.argv[2:])
    else:
        main(*sys.argv[1:])
