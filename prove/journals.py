"""Where to submit: journals that publish work like this paper, across every publisher, with the facts that decide.

  python -m prove.journals <run_dir> [--open-access] [--max-apc 2000] [--conferences]

Publishers' own journal finders cover only their own titles. This one searches OpenAlex (free, every publisher):
  1. the recent articles closest to the paper's title and abstract (OpenAlex search, then re-ranked by meaning with the
     local sentence model, so a shared buzzword is not enough)
  2. the journals that published them, weighted by how close each article is
  3. each journal's facts from OpenAlex: publisher, open access, APC in USD, h-index, and mean citations per article over
     two years (an impact-factor-like figure; OpenAlex publishes no quartiles, so none are claimed)
A journal's fit is its share of the weighted closest articles. Results are cached; nothing is sent but the title and the
abstract's text.
"""
import argparse
import hashlib
import json
import math
import os
import re
import sys
import time
from datetime import date
from pathlib import Path

import requests

from . import ROOT, log

CACHE = ROOT / ".cache" / "openalex_journals"
API = "https://api.openalex.org"
CANDIDATES = 60
KEEP = 12
YEARS = 6
TEMPLATES = {  # a publisher whose journals Prove has a template for -> the venue to move the paper to
    "IEEE": "ieee-transactions", "Institute of Electrical and Electronics Engineers": "ieee-transactions",
    "Elsevier": "elsevier-journal", "Elsevier BV": "elsevier-journal",
}


def _get(path, params, get=requests.get):
    params = {k: v for k, v in params.items() if v is not None}
    if os.environ.get("OPENALEX_API_KEY"):
        params["api_key"] = os.environ["OPENALEX_API_KEY"]
    key = hashlib.sha256(json.dumps([path, {k: v for k, v in params.items() if k != "api_key"}], sort_keys=True).encode()).hexdigest()[:32]
    cache = CACHE / f"{key}.json"
    if cache.exists():
        return json.loads(cache.read_text(encoding="utf-8"))
    for attempt in range(3):
        try:
            rsp = get(API + path, params=params, timeout=40)
        except requests.RequestException:
            time.sleep(2 ** attempt)
            continue
        if rsp.status_code == 200:
            body = rsp.json()
            CACHE.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps(body), encoding="utf-8")
            return body
        if rsp.status_code in (403, 429):
            raise RuntimeError("OpenAlex's free daily limit is used up; try again tomorrow, or set OPENALEX_API_KEY")
        time.sleep(2 ** attempt)
    raise RuntimeError("OpenAlex is not answering; try again later")


def query_of(title, abstract):
    """A search query: the title and the abstract's distinctive words (OpenAlex search ranks on words)."""
    words = re.findall(r"[A-Za-z][A-Za-z-]{3,}", f"{title} {abstract}")
    stop = {"this", "that", "with", "from", "which", "these", "their", "there", "using", "based", "paper", "propose",
            "proposed", "show", "results", "method", "approach", "also", "into", "than", "over", "such", "more", "while"}
    seen, out = set(), []
    for w in words:
        low = w.lower()
        if low not in stop and low not in seen:
            seen.add(low)
            out.append(w)
    return " ".join(out[:30])


def close_articles(title, abstract, embed_fn=None, get=requests.get, conferences=False):
    """[(similarity, work)] of recent articles closest to the paper, most similar first."""
    since = f"{date.today().year - YEARS}-01-01"
    kinds = "type:article" + ("|proceedings-article" if conferences else "")
    body = _get("/works", {"search": query_of(title, abstract), "per-page": CANDIDATES, "filter": f"{kinds},from_publication_date:{since}",
                           "select": "id,title,publication_year,primary_location,cited_by_count"}, get)
    works = [w for w in body.get("results", []) if (w.get("primary_location") or {}).get("source") and w.get("title")]
    if not works:
        return []
    if embed_fn is None:
        from .lab.overlap import embed as embed_fn
    vectors = embed_fn([f"{title}. {abstract}"[:2000]] + [w["title"] for w in works])
    scored = [(float(vectors[0] @ v), w) for v, w in zip(vectors[1:], works)]
    return sorted(scored, key=lambda t: -t[0])


def close_articles_s2(title, abstract, embed_fn=None, scholar=None):
    """The same from Semantic Scholar, when OpenAlex is out: venues without OpenAlex's facts."""
    from .scholar import Scholar

    scholar = scholar or Scholar()
    # its search wants every word to match, so several short queries rather than one long one
    words = query_of(title, abstract).split()
    queries = [title, " ".join(words[:8]), " ".join(query_of("", abstract).split()[:5])]
    found, seen = [], set()
    for q in [q for q in queries if len(q.split()) >= 2]:
        for paper in scholar.search(q[:300], limit=40) or []:
            if paper.get("title") and paper["title"] not in seen:
                seen.add(paper["title"])
                found.append(paper)
    since = date.today().year - YEARS
    works = []
    for paper in found:
        venue = paper.get("journal") or {}
        name = venue.get("name") or paper.get("venue") or ""
        if re.search(r"arxiv|biorxiv|medrxiv|ssrn|preprint|research square", name, re.I):
            continue  # a preprint server is not a place to submit
        if name and paper.get("title") and (paper.get("year") or 0) >= since:
            works.append({"title": paper["title"], "publication_year": paper.get("year"),
                          "primary_location": {"source": {"id": "s2:" + name.lower(), "display_name": name, "type": "journal"}}})
    if not works:
        return []
    if embed_fn is None:
        from .lab.overlap import embed as embed_fn
    vectors = embed_fn([f"{title}. {abstract}"[:2000]] + [w["title"] for w in works])
    return sorted(((float(vectors[0] @ v), w) for v, w in zip(vectors[1:], works)), key=lambda t: -t[0])


def suggest(title, abstract, open_access=False, max_apc=None, conferences=False, embed_fn=None, get=requests.get, scholar=None):
    fallback = None
    try:
        articles = close_articles(title, abstract, embed_fn, get, conferences)
    except RuntimeError as exc:  # OpenAlex out (its free daily limit): Semantic Scholar finds the journals, without their facts
        fallback = str(exc)
        log(f"   {exc}; using Semantic Scholar")
        articles = close_articles_s2(title, abstract, embed_fn, scholar)
    venues = {}
    for rank, (similarity, work) in enumerate(articles):
        source = work["primary_location"]["source"]
        if source.get("type") not in ("journal", "conference" if conferences else "journal"):
            continue
        weight = max(0.0, similarity) ** 2 / math.log2(rank + 2)  # close articles near the top count most
        item = venues.setdefault(source["id"], {"id": source["id"], "name": source.get("display_name") or "", "weight": 0.0,
                                                "examples": [], "type": source.get("type")})
        item["weight"] += weight
        if len(item["examples"]) < 3:
            item["examples"].append({"title": work["title"], "year": work.get("publication_year"), "similarity": round(similarity, 2)})
    if not venues:
        return {"journals": [], "considered": len(articles), "note": "No journal publishes articles close enough to this paper."}
    top = sorted(venues.values(), key=lambda v: -v["weight"])[: KEEP * 2]
    facts = {}
    if not fallback:
        ids = "|".join(v["id"].rsplit("/", 1)[-1] for v in top)
        try:
            facts = {s["id"]: s for s in _get("/sources", {"filter": f"openalex:{ids}", "per-page": len(top),
                                                            "select": "id,display_name,host_organization_name,is_oa,apc_usd,summary_stats,homepage_url,type,works_count"}, get).get("results", [])}
        except RuntimeError as exc:
            fallback = str(exc)
    total = sum(v["weight"] for v in top) or 1.0
    out = []
    for v in top:
        f = facts.get(v["id"], {})
        stats = f.get("summary_stats") or {}
        apc, oa = f.get("apc_usd"), bool(f.get("is_oa"))
        if open_access and not oa and not fallback:
            continue
        if max_apc is not None and apc is not None and apc > max_apc:
            continue
        publisher = f.get("host_organization_name") or ""
        out.append({"name": f.get("display_name") or v["name"], "publisher": publisher, "fit": round(100 * v["weight"] / total),
                    "open_access": oa, "apc_usd": apc, "h_index": stats.get("h_index"),
                    "mean_citations_2y": round(stats.get("2yr_mean_citedness") or 0, 2), "homepage": f.get("homepage_url"),
                    "type": f.get("type") or v["type"], "examples": v["examples"],
                    "template": next((venue for name, venue in TEMPLATES.items() if name.lower() in publisher.lower()), None)})
    return {"journals": out[:KEEP], "considered": len(articles), "facts_missing": fallback,
            "note": ("OpenAlex was not available, so open access, APC and h-index are missing this time. " if fallback else "") + "Fit is the share of the closest recent articles each journal published; check each journal's scope and "
                    "requirements yourself. Quartiles are not shown because OpenAlex does not publish them."}


def of_run(run_dir, **kwargs):
    from .formatting.check import abstract_of
    from .lab.prose import title_of

    tex = (Path(run_dir) / "final_paper.tex").read_text(encoding="utf-8", errors="replace")
    abstract = re.sub(r"\\[a-zA-Z]+\*?(\{[^}]*\})?|[{}$]", " ", abstract_of(tex) or "")
    return suggest(title_of(tex), " ".join(abstract.split()), **kwargs)


def main():
    parser = argparse.ArgumentParser(prog="python -m prove.journals")
    parser.add_argument("run_dir")
    parser.add_argument("--open-access", action="store_true")
    parser.add_argument("--max-apc", type=float)
    parser.add_argument("--conferences", action="store_true")
    args = parser.parse_args()
    try:
        result = of_run(args.run_dir, open_access=args.open_access, max_apc=args.max_apc, conferences=args.conferences)
    except Exception as exc:  # noqa: BLE001
        print(f"Could not suggest journals: {exc}", file=sys.stderr)
        return 2
    log(f"{len(result['journals'])} journal(s) suggested from {result['considered']} close articles")
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
