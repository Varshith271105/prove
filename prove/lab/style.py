"""The style profile: how far a passage's writing habits sit from human research papers, and which habits.

Commercial AI detectors are closed, and the open neural detector here misses most AI text written from detailed notes
(it catches about a fifth of it). Writing habits catch much more, and they can say why:

  sentence variety   human sentence lengths vary more (a short one, then a long one)
  stock words        "crucial", "furthermore", "leverage", "seamless", "underscore" ...
  long words         a higher share of long, abstract words
  transition starts  sentences opening with "Furthermore", "Moreover", "Additionally"
  first person       human authors say what "we" did
  lexical variety, commas, passive voice, sentence length

A logistic model on these, fitted on human arXiv papers from before ChatGPT against AI passages from the same papers'
facts (.cache/calibration, made by calibrate.py), gives each passage a score; the alarm level is the human papers'
95th percentile. Features that only reflect how the calibration texts were made (parentheses, digits, "e.g.") are
left out on purpose: the humaniser is steered by this, and it must never learn to add parentheses to look human.

  python -m prove.lab.style      refit and store the model in calibration.json, with held-out results
"""
import json
import random
import re
import statistics
import sys

from .. import ROOT, log
from .prose import sentences

STOCK = re.compile(
    r"\b(delve[sd]?|delving|crucial|pivotal|furthermore|moreover|additionally|notably|leverag\w*|seamless\w*|robust|"
    r"comprehensive|intricate|landscape|realm|underscor\w*|showcas\w*|foster\w*|paramount|multifaceted|holistic|nuanced|"
    r"tapestry|testament|meticulous\w*|streamlin\w*|enhanc\w*|facilitat\w*|ensur\w*|utiliz\w*|novel|innovative|"
    r"cutting-edge|state-of-the-art|significantly|effectively|ultimately|thereby|overall|essential|vital|key)\b", re.I)
TRANSITIONS = {"furthermore", "moreover", "additionally", "however", "consequently", "therefore", "thus", "overall",
               "finally", "notably", "specifically", "importantly", "ultimately", "crucially"}
FEATURES = ("variety", "length", "stock", "transitions", "lexical", "long_words", "first_person", "commas", "passive")
# measured in the December 2026 evaluation (benchmarks/ai_detection_eval.py); a fitted model names the ones it uses
EXTRA = ("participle", "nominal", "hedges", "this_start", "ly_adverbs", "the_rate", "short")
HEDGES = re.compile(r"\b(may|might|could|suggests?|appears?|likely|perhaps|possibly|approximately|roughly|seems?)\b", re.I)
# what each feature means to a writer, and which way is more human
ADVICE = {
    "variety": ("sentence lengths are too even", "vary sentence length: some short, some long"),
    "length": ("sentences are long on average", "split the longest sentences"),
    "stock": ("stock words", "replace stock words with plain ones or cut them"),
    "transitions": ("many sentences open with a transition word", "start sentences with the subject, not 'Furthermore' or 'Moreover'"),
    "lexical": ("vocabulary is unusually varied", "repeat the key term instead of cycling synonyms"),
    "long_words": ("many long, abstract words", "use shorter, concrete words"),
    "first_person": ("rarely says what the authors did", "where the paragraph describes the authors' own work, say \"we\" did it; never add \"we\" to other people's work"),
    "commas": ("many commas per sentence", "break up clause chains"),
    "passive": ("much passive voice", "use active voice where the actor is known"),
    "participle": ("sentences trail off into ', enabling ...' or ', ensuring ...' clauses", "end the sentence, or give the consequence its own sentence"),
    "nominal": ("many abstract nouns (-tion, -ment, -ity)", "say what happens with a verb instead of a noun"),
    "hedges": ("few or many hedges", "keep each claim exactly as strong as its evidence"),
    "this_start": ("many sentences open with 'This' or 'These'", "name the thing instead of 'This'"),
    "ly_adverbs": ("many -ly adverbs", "cut adverbs that add no fact"),
    "the_rate": ("few definite articles: generic rather than specific statements", "refer to the specific thing your work used or found"),
    "short": ("few short sentences", "let some points stand as short sentences"),
}
CALIBRATION = ROOT / "prove" / "lab" / "calibration.json"
MIN_WORDS = 60


def features(text):
    sents = [s for s in sentences(text) if len(s.split()) >= 3]
    lengths = [len(s.split()) for s in sents] or [len(text.split()) or 1]
    words = re.findall(r"[A-Za-z][A-Za-z'-]*", text)
    n = max(1, len(words))
    lower = [w.lower() for w in words]
    window = 50
    if len(lower) > window:
        lexical = statistics.mean(len(set(lower[i:i + window])) / window for i in range(0, len(lower) - window, 10))
    else:
        lexical = len(set(lower)) / n
    firsts = [s.split()[0].lower().strip(",;:") for s in sents]
    mean = statistics.mean(lengths)
    return {
        "variety": statistics.pstdev(lengths) / mean if mean else 0.0,
        "length": mean,
        "stock": 100 * len(STOCK.findall(text)) / n,
        "transitions": sum(f in TRANSITIONS for f in firsts) / len(firsts) if firsts else 0.0,
        "lexical": lexical,
        "long_words": sum(len(w) >= 9 for w in words) / n,
        "first_person": 100 * len(re.findall(r"\b(we|our|us)\b", text, re.I)) / n,
        "commas": 100 * text.count(",") / n,
        "passive": 100 * len(re.findall(r"\b(?:is|are|was|were|be|been|being)\s+\w+ed\b", text, re.I)) / n,
        "participle": len(re.findall(r",\s+(?:thereby\s+)?[a-z]+ing\b", text)) / max(1, len(sents)),
        "nominal": 100 * sum(bool(re.search(r"(?:tion|sion|ment|ness|ity|ance|ence)s?$", w)) for w in lower) / n,
        "hedges": 100 * len(HEDGES.findall(text)) / n,
        "this_start": sum(f in ("this", "these") for f in firsts) / len(firsts) if firsts else 0.0,
        "ly_adverbs": 100 * sum(w.endswith("ly") and len(w) > 4 for w in lower) / n,
        "the_rate": 100 * lower.count("the") / n,
        "short": sum(x < 12 for x in lengths) / len(lengths),
    }


def _vector(f, names=FEATURES):
    return [f[name] for name in names]


def _names(m):
    """The features a stored model was fitted on, in its weight order (older models predate the field)."""
    return tuple(m.get("features") or FEATURES)


def model():
    """The stored model, or None before `python -m prove.lab.style` has run."""
    try:
        return json.loads(CALIBRATION.read_text(encoding="utf-8")).get("style")
    except (OSError, ValueError):
        return None


def score(text, m=None):
    """How machine-like the writing habits are: above m["threshold"] is flagged."""
    m = m or model()
    if not m:
        raise ValueError("The style profile is not calibrated; run python -m prove.lab.style")
    f = features(text)
    return sum(w * (f[k] - mu) / sd for k, w, mu, sd in zip(_names(m), m["weights"], m["means"], m["sds"])) + m["bias"]


def reasons(text, m=None, top=3):
    """The habits that push this passage furthest from human papers, as advice a writer can follow."""
    m = m or model()
    f = features(text)
    pushes = []
    for k, w, mu, sd in zip(_names(m), m["weights"], m["means"], m["sds"]):
        push = w * (f[k] - mu) / sd
        human = m["human"].get(k, mu)
        if push > 0.3:
            what, fix = ADVICE[k]
            if k == "stock":
                found = sorted({x.lower() for x in STOCK.findall(text)})[:6]
                what = f"stock words ({', '.join(found)})" if found else what
            pushes.append((push, {"feature": k, "what": what, "fix": fix, "value": round(f[k], 3), "human": round(human, 3)}))
    return [p for _, p in sorted(pushes, key=lambda t: -t[0])[:top]]


def judge(text, m=None):
    m = m or model()
    value = score(text, m)
    return {"score": round(value, 3), "flagged": value > m["threshold"], "reasons": reasons(text, m) if value > m["threshold"] else []}


# --- fitting -------------------------------------------------------------------------------

def _fit(X, y, l2=1.0, steps=4000, rate=0.1):
    import numpy as np

    X = np.array(X, dtype=float)
    mu, sd = X.mean(0), X.std(0) + 1e-9
    Z = (X - mu) / sd
    w, b, y = np.zeros(Z.shape[1]), 0.0, np.array(y, dtype=float)
    for _ in range(steps):
        p = 1 / (1 + np.exp(-(Z @ w + b)))
        w -= rate * (Z.T @ (p - y) / len(y) + l2 * w / len(y))
        b -= rate * float((p - y).mean())
    return {"means": mu.tolist(), "sds": sd.tolist(), "weights": w.tolist(), "bias": b}


def _auroc(human, ai):
    pairs = [(1.0 if a > h else 0.5 if a == h else 0.0) for a in ai for h in human]
    return round(sum(pairs) / len(pairs), 3) if pairs else None


def _quantile(values, q):
    values = sorted(values)
    return values[min(len(values) - 1, int(q * (len(values) - 1)))]


def calibrate(texts, desklib_flags=None, seed=7):
    """Fit on half the papers, report on the other half, then refit on all for use. `desklib_flags` maps
    (kind, paper, n) to whether the neural detector flagged that passage, for the combined numbers."""
    rows = []
    for kind in ("human", "generic", "from_notes"):
        for paper in texts[kind]:
            for n, text in enumerate(paper["passages"]):
                if len(text.split()) >= MIN_WORDS:
                    rows.append({"paper": paper["id"], "kind": kind, "n": n, "x": _vector(features(text))})
    ids = sorted({r["paper"] for r in rows})
    random.Random(seed).shuffle(ids)
    train = set(ids[: len(ids) // 2])
    part = _fit([r["x"] for r in rows if r["paper"] in train], [r["kind"] != "human" for r in rows if r["paper"] in train])

    def value(m, x):
        return sum(w * (v - mu) / sd for v, w, mu, sd in zip(x, m["weights"], m["means"], m["sds"])) + m["bias"]

    cut = _quantile([value(part, r["x"]) for r in rows if r["paper"] in train and r["kind"] == "human"], 0.95)
    test = [r for r in rows if r["paper"] not in train]
    held = {}
    for kind in ("human", "generic", "from_notes"):
        mine = [r for r in test if r["kind"] == kind]
        flagged = [value(part, r["x"]) > cut for r in mine]
        held[kind] = round(sum(flagged) / len(mine), 3) if mine else None
        if desklib_flags is not None:
            either = [f or desklib_flags.get((kind, r["paper"], r["n"]), False) for f, r in zip(flagged, mine)]
            held[kind + "_with_detector"] = round(sum(either) / len(mine), 3) if mine else None
    held["auroc_from_notes"] = _auroc([value(part, r["x"]) for r in test if r["kind"] == "human"],
                                      [value(part, r["x"]) for r in test if r["kind"] == "from_notes"])
    held["auroc_generic"] = _auroc([value(part, r["x"]) for r in test if r["kind"] == "human"],
                                   [value(part, r["x"]) for r in test if r["kind"] == "generic"])
    final = _fit([r["x"] for r in rows], [r["kind"] != "human" for r in rows])
    human_rows = [r for r in rows if r["kind"] == "human"]
    final["threshold"] = _quantile([value(final, r["x"]) for r in human_rows], 0.95)
    final["human"] = {k: round(statistics.mean(r["x"][i] for r in human_rows), 4) for i, k in enumerate(FEATURES)}
    final["features"] = list(FEATURES)
    final["held_out"] = held
    final["papers"] = len(ids)
    return final


def main():
    texts = json.loads((ROOT / ".cache" / "calibration" / "texts.json").read_text(encoding="utf-8"))
    cal = json.loads(CALIBRATION.read_text(encoding="utf-8"))
    desk = cal["detectors"].get("desklib", {})
    flags = {}
    scores = ROOT / ".cache" / "calibration" / "scores.jsonl"
    if scores.exists() and desk.get("used"):
        for line in scores.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            value = (row.get("scores") or {}).get("desklib")
            if value is not None:
                flags[(row["kind"], row["paper"], row["n"])] = value > desk["threshold"]
    cal["style"] = calibrate(texts, flags or None)
    CALIBRATION.write_text(json.dumps(cal, indent=1), encoding="utf-8")
    log(json.dumps(cal["style"]["held_out"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
