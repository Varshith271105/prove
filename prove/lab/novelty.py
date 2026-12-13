"""The closest published work, and what this paper does that it does not.

This is a search aid, not a novelty score: there is no number that means "new". The search covers titles and
abstracts in Semantic Scholar; a close paper described in other words can be missed.
"""
from .. import textutil
from ..llm import get_router
from ..scholar import Scholar, similarity
from .ai_signal import LabError
from .overlap import embed, words
from .prose import paragraphs

QUERIES = """Read the start of this paper and write five literature-search queries that would find the prior work most likely
to have done the same thing already. Each is 3 to 7 plain keywords, no quotes or operators. Cover each contribution separately;
leave out the system's own name.

Title: {title}
{text}

Answer with JSON only: {{"queries": ["..."]}}"""

COMPARE = """You check a paper's novelty before submission, strictly. For each prior work say what it already did that this paper
also claims, and what this paper does that the abstract does not show. Use only the texts below. If an abstract does not settle a
point, write that it is unclear; never assume in the paper's favour.

THIS PAPER
Title: {title}
{text}

PRIOR WORK
{prior}

Answer with JSON only:
{{"works": [{{"n": 1, "shared": "one sentence", "different": "one sentence", "threat": "high|medium|low"}}],
 "claims_at_risk": ["a contribution claim from this paper that the prior work above already covers, copied word for word from THIS PAPER, 6 to 25 words"],
 "strongest_angle": "the one difference most worth building the paper around, or why there is none"}}
Judge threat by the main idea, not by a list of features: a work is not far away just because it lacks this paper's names or engineering details.
high: a reviewer could say "this was already done". medium: same goal and a similar approach, so the paper must compare with it. low: only the topic is shared."""


def _queries(text):
    data = textutil.parse_json(text)
    items = [str(q) for q in data.get("queries", []) if str(q).strip()] if isinstance(data, dict) else []
    return items[:5] or None


def _comparison(text):
    data = textutil.parse_json(text)
    return data if isinstance(data, dict) and isinstance(data.get("works"), list) and data["works"] else None


def measure(tex, title="", cited=(), scholar=None, router=None, embed_fn=embed, keep=8, own=()):
    from .overlap import Own

    scholar, router = scholar or Scholar(), router or get_router()
    own = Own(title, own)
    text = "\n\n".join(paragraphs(tex)[:8])[:7000]
    if not text:
        raise LabError("No prose was found in this paper.")
    queries = router.generate("fast", [QUERIES.format(title=title, text=text)], parse=_queries)
    found, failures = {}, scholar.failures
    for query in [title, *queries] if title else queries:
        for paper in scholar.search(query, limit=15):
            name = paper.get("title") or ""
            if paper.get("abstract") and not own(name):
                found.setdefault(name, paper)
    if not found:
        raise LabError("The literature search returned nothing. Try again later.")
    names = list(found)
    vectors = embed_fn([f"{title}. {paragraphs(tex)[0]}"] + [f"{n}. {found[n]['abstract']}" for n in names])
    ranked = sorted(zip((float(v @ vectors[0]) for v in vectors[1:]), names), reverse=True)[:keep]
    prior = "\n\n".join(f"[{i}] {n} ({found[n].get('year')})\n{found[n]['abstract'][:1200]}" for i, (_, n) in enumerate(ranked, 1))
    answer = router.generate("reflection", [COMPARE.format(title=title, text=text, prior=prior)], parse=_comparison)
    notes = {}
    for work in answer["works"]:
        try:
            notes[int(work.get("n"))] = work
        except (TypeError, ValueError):
            continue
    works, mine = [], " ".join(words(text))  # a "claim" the paper never makes is dropped
    for i, (value, name) in enumerate(ranked, 1):
        note = notes.get(i, {})
        threat = str(note.get("threat", "")).lower()
        works.append({"title": name, "year": found[name].get("year"), "venue": found[name].get("venue") or "", "similarity": round(value, 2),
                      "cited": any(similarity(name, c) > 0.85 for c in cited), "shared": str(note.get("shared", "")),
                      "different": str(note.get("different", "")), "threat": threat if threat in ("high", "medium", "low") else "unrated"})
    works.sort(key=lambda w: ("high", "medium", "low", "unrated").index(w["threat"]))
    return {"works": works, "claims_at_risk": [c for c in map(str, answer.get("claims_at_risk") or []) if len(words(c)) >= 5 and " ".join(words(c)) in mine],
            "strongest_angle": str(answer.get("strongest_angle", "")), "skipped_own": own.report(),
            "coverage": {"queries": queries, "papers_considered": len(found), "failed_searches": scholar.failures - failures}}
