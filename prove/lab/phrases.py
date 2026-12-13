"""More free places to look for a sentence copied word for word, next to OpenAlex.

  Europe PMC   full text of the open-access life-science and medical literature (PubMed Central and more)
  Wikipedia    the most copied-from site there is; a sentence lifted from it reads as plagiarism to any checker

Both are public APIs with no key. Each answers like OpenAlex.phrase: [{title, arxiv}] of the works that contain the exact
phrase, [] when none or so many do that it is a stock phrase, None when it could not be asked. Answers are cached by
phrase, so measuring an unchanged sentence again costs nothing.
"""
import hashlib
import json
import time

import requests

from .. import ROOT, log
from .openalex import COMMON

MAX_STALLED = 3
HEADERS = {"User-Agent": "Prove/1.0 (research paper originality check)"}  # no personal details, as the APIs ask


class _Source:
    name = ""
    folder = ""

    def __init__(self, get=requests.get, pause=0.3):
        self.get, self.pause, self.spent, self.cache = get, pause, False, ROOT / ".cache" / self.folder
        self.stalled = 0  # phrases in a row the service did not answer at all

    def _request(self, text):  # pragma: no cover - implemented by each source
        raise NotImplementedError

    @staticmethod
    def _hits(body):  # pragma: no cover - implemented by each source
        """(how many works contain the phrase, [{title, arxiv}] of the first few)"""
        raise NotImplementedError

    def phrase(self, text):
        path = self.cache / (hashlib.sha256(text.lower().encode()).hexdigest()[:32] + ".json")
        if path.exists():
            hits = json.loads(path.read_text(encoding="utf-8"))
            return hits if len(hits) <= COMMON else []
        if self.spent:
            return None
        for attempt in range(3):
            try:
                rsp = self._request(text)
            except requests.RequestException:
                time.sleep(2 ** attempt)
                continue
            self.stalled = 0
            if rsp.status_code == 200:
                count, hits = self._hits(rsp.json())
                hits = hits if count <= COMMON else hits[: COMMON + 1]
                self.cache.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(hits), encoding="utf-8")
                time.sleep(self.pause)
                return hits if count <= COMMON else []
            if rsp.status_code in (403, 429):
                self.spent = True
                log(f"   {self.name} is not answering phrase searches now (HTTP {rsp.status_code})")
                return None
            time.sleep(2 ** attempt)
        else:
            # a service that stops answering would otherwise hold every remaining phrase for minutes: three phrases in a row
            # without any answer and it is not asked again in this check (the phrases count as not searched)
            self.stalled += 1
            if self.stalled >= MAX_STALLED:
                self.spent = True
                log(f"   {self.name} is not answering phrase searches now (no answer)")
        return None


class EuropePMC(_Source):
    name, folder = "Europe PMC", "europepmc"

    def _request(self, text):
        return self.get("https://www.ebi.ac.uk/europepmc/webservices/rest/search", headers=HEADERS, timeout=20,
                        params={"query": f'"{text}"', "format": "json", "resultType": "lite", "pageSize": 5, "synonym": "false"})

    @staticmethod
    def _hits(body):
        found = (body.get("resultList") or {}).get("result") or []
        return int(body.get("hitCount") or 0), [{"title": r.get("title") or "Untitled", "arxiv": None} for r in found]


class Wikipedia(_Source):
    name, folder = "Wikipedia", "wikipedia"

    def _request(self, text):
        return self.get("https://en.wikipedia.org/w/api.php", headers=HEADERS, timeout=20,
                        params={"action": "query", "list": "search", "srsearch": f'"{text}"', "srwhat": "text",
                                "srlimit": 5, "format": "json"})

    @staticmethod
    def _hits(body):
        query = body.get("query") or {}
        found = query.get("search") or []
        return int((query.get("searchinfo") or {}).get("totalhits") or 0), [
            {"title": f"Wikipedia: {r.get('title', 'article')}", "arxiv": None} for r in found]


def free_sources():
    return [EuropePMC(), Wikipedia()]
