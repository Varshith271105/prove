"""Finding the published papers a submission may be built on, when its sentences no longer lead there by themselves.

A paraphrase that renames the method defeats per-sentence lookups: no phrase is left to search, and the title names an
invented method. So the paper is first described in standard terms, then searched for in several free indexes:
  brief           a model reads the paper and returns keyword queries in the field's usual terms, short neutral statements
                  of its contributions, and the names the paper gives its own method (to be made neutral when aligning).
                  Without a model, the title and the opening sentences stand in.
  lanes           Semantic Scholar paper search (queries) and full-text snippet search (statements), arXiv search,
                  OpenAlex search, Crossref. Each answers [] when it finds nothing and None when it could not be asked.
Candidates are merged by title, with the lanes that found each one, and ranked by how close their abstracts are to the
paper; the best few are opened in full and aligned (align.py).

Idea of model-extracted claims and queries, and of Semantic Scholar's snippet search as a lane, from the Sankalan plagiarism
checker (K-Rohit-Reddy/Sankalan, MIT); written for Prove.
"""
import hashlib
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor

import requests

from .. import ROOT, log, textutil
from ..scholar import similarity

HEADERS = {"User-Agent": "Prove/1.0 (research paper originality check)"}
CACHE = ROOT / ".cache" / "discover"
BRIEF = """You help a plagiarism checker find the published papers a submission may be copied or paraphrased from. The
submission may have renamed its method with an invented name. Read it and answer with JSON only:
{{"queries": [5 search queries of 3 to 8 words each, in the standard terminology of the field, that would find earlier papers
  describing the same method, problem and results; if the text plainly describes a well-known published method, one query may
  name it],
 "claims": [4 single sentences, each stating one core technical contribution in neutral standard terms, without the
  submission's own names],
 "names": [the names the submission gives its own method, model or components (they may be invented), at most 6]}}

TITLE: {title}

TEXT:
{text}"""
SEARCH_FIELDS = "title,abstract,externalIds,year"


def _clean_list(value, limit, words=(2, 40)):
    out = []
    for item in value if isinstance(value, list) else []:
        if isinstance(item, str) and words[0] <= len(item.split()) <= words[1] and item.strip() not in out:
            out.append(item.strip())
    return out[:limit]


def brief(title, sents, router=None):
    """{"queries", "claims", "names", "by"}: from the model when one answers, else from the title and opening sentences."""
    opening = " ".join(sents[0].split()[:25]) if sents else ""
    fallback = {"queries": [q for q in [title, opening] if len(q.split()) >= 3], "claims": [s for s in sents[:3]], "names": [], "by": "text"}
    if router is None:
        return fallback
    text = " ".join(sents)[:9000]

    def parse(raw):
        data = textutil.parse_json(raw)
        if not isinstance(data, dict):
            return None
        queries = _clean_list(data.get("queries"), 6, (2, 12))
        return {"queries": queries, "claims": _clean_list(data.get("claims"), 5, (5, 60)),
                "names": _clean_list(data.get("names"), 6, (1, 5))} if queries else None

    try:
        found = router.generate("fast", [BRIEF.format(title=title or "(none)", text=text)], temperature=0, parse=parse)
    except Exception as exc:  # noqa: BLE001 - the model is an aid; without it the title and opening still search
        log(f"   ! the claim extraction did not answer: {str(exc)[:100]}")
        return fallback
    if not found:
        return fallback
    found["by"] = "model"
    found["queries"] = found["queries"] + [q for q in fallback["queries"] if q not in found["queries"]]
    found["claims"] = found["claims"] or fallback["claims"]
    return found


class _Cached:
    """Disk-cached JSON GET for the open indexes (answers to queries do not change within a benchmark)."""

    def __init__(self, folder, get=requests.get, pause=1.0):
        self.cache, self.get, self.pause, self.spent = CACHE / folder, get, pause, False

    def fetch(self, url, params):
        path = self.cache / (hashlib.sha256(json.dumps([url, params], sort_keys=True).encode()).hexdigest()[:32] + ".json")
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
        if self.spent:
            return None
        for attempt in range(3):
            try:
                rsp = self.get(url, params=params, headers=HEADERS, timeout=40)
            except requests.RequestException:
                time.sleep(2 ** attempt)
                continue
            if rsp.status_code == 200:
                body = rsp.json()
                self.cache.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(body), encoding="utf-8")
                time.sleep(self.pause)
                return body
            if rsp.status_code in (402, 403, 429):
                wait = float(rsp.headers.get("retry-after") or 5 * 2 ** attempt)
                if attempt == 2 or wait > 30:  # a long refusal: stop asking for the rest of this check
                    self.spent = True
                    log(f"   {url.split('/')[2]} is refusing searches now (HTTP {rsp.status_code})")
                    return None
                time.sleep(wait)
                continue
            time.sleep(2 ** attempt)
        return None


def _inverted(index):
    """OpenAlex keeps abstracts as {word: [positions]}."""
    if not isinstance(index, dict):
        return ""
    spots = sorted((p, w) for w, ps in index.items() for p in ps)
    return " ".join(w for _, w in spots)


class Lanes:
    """The search lanes. `scholar` is prove.scholar.Scholar (paced at one request a second)."""

    def __init__(self, scholar, get=requests.get, arxiv_search=None, post=requests.post):
        self.scholar = scholar
        self.post = post
        self.openalex = _Cached("openalex", get, pause=0.2)
        self.crossref = _Cached("crossref", get, pause=0.2)
        if arxiv_search is None:
            from . import arxiv

            arxiv_search = arxiv.search
        self.arxiv_search = arxiv_search

    def s2_search(self, query):
        body = self.scholar._get("/paper/search", {"query": query.replace("-", " "), "limit": 10, "fields": SEARCH_FIELDS})
        if body is None:
            return None
        return [{"title": p.get("title") or "", "abstract": p.get("abstract") or "", "corpus_id": (p.get("externalIds") or {}).get("CorpusId"),
                 "arxiv": (p.get("externalIds") or {}).get("ArXiv"), "year": p.get("year")} for p in body.get("data") or []]

    def s2_snippets(self, claim):
        from .overlap import snippet_query

        body = self.scholar._get("/snippet/search", {"query": snippet_query(claim), "limit": 10})
        if body is None:
            return None
        out = []
        for hit in body.get("data") or []:
            paper = hit.get("paper") or {}
            out.append({"title": paper.get("title") or "", "corpus_id": paper.get("corpusId"),
                        "snippet": (hit.get("snippet") or {}).get("text") or ""})
        return out

    def arxiv(self, query):
        words = [w for w in re.findall(r"[A-Za-z0-9]+", query) if len(w) > 2][:8]
        if not words:
            return []
        try:
            found = self.arxiv_search(" AND ".join(f"all:{w}" for w in words), limit=10)
        except Exception as exc:  # noqa: BLE001
            log(f"   ! arXiv search failed: {str(exc)[:80]}")
            return None
        return [{"title": p["title"], "abstract": p.get("abstract") or "", "arxiv": re.sub(r"v\d+$", "", p["id"])} for p in found]

    def openalex_search(self, query):
        body = self.openalex.fetch("https://api.openalex.org/works", {"search": query, "per-page": 10,
                                                                      "select": "title,abstract_inverted_index,ids,locations"})
        if body is None:
            return None
        out = []
        for work in body.get("results") or []:
            links = " ".join(str(loc.get("landing_page_url")) for loc in work.get("locations") or [])
            found = re.search(r"arxiv\.org/abs/(\d{4}\.\d{4,5})", links)
            out.append({"title": work.get("title") or "", "abstract": _inverted(work.get("abstract_inverted_index")),
                        "arxiv": found.group(1) if found else None})
        return out

    def crossref_search(self, query):
        body = self.crossref.fetch("https://api.crossref.org/works", {"query.bibliographic": query, "rows": 10, "select": "title,DOI,abstract"})
        if body is None:
            return None
        return [{"title": (item.get("title") or [""])[0], "abstract": re.sub(r"<[^>]+>", " ", item.get("abstract") or ""),
                 "doi": item.get("DOI")} for item in (body.get("message") or {}).get("items") or []]


    def web(self, query):
        """The open web through Tavily (only with TAVILY_API_KEY): pages, blogs and course notes that no paper index
        holds. A quoted query is an exact-phrase search, for text copied from a web page. Each search costs one credit.
        The page's own text comes back with the answer, so nothing is fetched from the address it names."""
        key = os.environ.get("TAVILY_API_KEY", "").strip()
        if not key:
            return []
        try:
            rsp = self.post("https://api.tavily.com/search", json={"query": query[:400], "max_results": 5,
                                                                    "include_raw_content": "text", "search_depth": "basic"},
                            headers={"Authorization": f"Bearer {key}"}, timeout=40)
        except requests.RequestException as exc:
            log(f"   ! web search failed: {str(exc)[:80]}")
            return None
        if rsp.status_code != 200:
            log(f"   ! web search answered {rsp.status_code}")
            return None
        out = []
        for hit in (rsp.json().get("results") or []):
            url = hit.get("url") or ""
            arxiv_id = re.search(r"arxiv\.org/(?:abs|pdf|html)/(\d{4}\.\d{4,5})", url)
            out.append({"title": hit.get("title") or url, "abstract": hit.get("content") or "", "url": url,
                        "arxiv": arxiv_id.group(1) if arxiv_id else None, "web_text": (hit.get("raw_content") or "")[:200_000]})
        return out


LANES = ("s2_search", "s2_snippets", "arxiv", "openalex", "crossref", "web")


def candidates(brief_, lanes, use=LANES, own=lambda _name: False, max_queries=5, max_claims=4):
    """({title: record with "found_by"}, asked, failed): every lane's answers merged by title."""
    merged, asked, failed = {}, 0, 0

    def add(record, lane):
        title = " ".join((record.get("title") or "").split())
        if not title or own(title):
            return
        key = next((k for k in merged if similarity(k, title) > 0.92), title)
        entry = merged.setdefault(key, {"title": key, "abstract": "", "found_by": [], "snippets": []})
        for field in ("abstract", "corpus_id", "arxiv", "doi", "url", "web_text"):
            if record.get(field) and not entry.get(field):
                entry[field] = record[field]
        if record.get("snippet"):
            entry["snippets"].append(record["snippet"])
        if lane not in entry["found_by"]:
            entry["found_by"].append(lane)

    queries = brief_["queries"][:max_queries]
    jobs = {"s2_search": (lanes.s2_search, queries), "s2_snippets": (lanes.s2_snippets, brief_["claims"][:max_claims]),
            "arxiv": (lanes.arxiv, queries[:3]),  # arXiv asks for one request every three seconds
            "openalex": (lanes.openalex_search, queries), "crossref": (lanes.crossref_search, queries),
            # the web: a few topic searches, and exact phrases of the paper's most distinctive sentences
            "web": (lanes.web, queries[:3] + [f'"{p}"' for p in brief_.get("phrases", [])[:6]])}
    if not os.environ.get("TAVILY_API_KEY", "").strip():
        jobs.pop("web")
    jobs = {lane: job for lane, job in jobs.items() if lane in use}

    def run(lane):
        ask, texts = jobs[lane]
        return [ask(text) for text in texts]

    # every lane in its own thread, each at its own pace (the two Semantic Scholar lanes share one rate limiter);
    # answers are merged in a fixed order, so the result does not depend on which lane answered first
    with ThreadPoolExecutor(max_workers=max(1, len(jobs))) as pool:
        answers = dict(zip(jobs, pool.map(run, list(jobs))))
    for lane in jobs:
        for found in answers[lane]:
            asked += 1
            if found is None:
                failed += 1
                continue
            for record in found:
                add(record, lane)
    return merged, asked, failed
