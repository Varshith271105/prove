"""OpenAlex exact-phrase search over the full text of open papers.

Without a key everyone on one network shares about 100 lookups a day; a free key (OPENALEX_API_KEY) allows about 1000.
Answers are cached, so measuring an unchanged sentence again costs nothing.
"""
import hashlib
import json
import os
import re
import time

import requests

from .. import ROOT, log

CACHE = ROOT / ".cache" / "openalex"
COMMON = 3  # a phrase in more papers than this is a stock phrase, not a copy; a preprint and its published version are two


def phrase_of(sentence, size=8, least=6):
    """The middle of the sentence's longest stretch of plain words, or "" if it has none worth searching."""
    stretch = max((s.split() for s in re.findall(r"[A-Za-z]+(?:[ -][A-Za-z]+)+", sentence)), key=len, default=[])
    start = max(0, (len(stretch) - size) // 2)
    return " ".join(stretch[start: start + size]) if len(stretch) >= least else ""


class OpenAlex:
    def __init__(self, get=requests.get, cache=CACHE):
        self.get, self.cache, self.spent = get, cache, False

    def phrase(self, text):
        """[{title, arxiv}] of papers containing the phrase; [] when none or too many do; None when it could not be asked."""
        path = self.cache / (hashlib.sha256(text.lower().encode()).hexdigest()[:32] + ".json")
        if path.exists():
            hits = json.loads(path.read_text(encoding="utf-8"))
            return hits if len(hits) <= COMMON else []
        if self.spent:
            return None
        params = {"filter": f'fulltext.search:"{text}"', "per-page": 5, "select": "title,locations"}
        if os.environ.get("OPENALEX_API_KEY"):
            params["api_key"] = os.environ["OPENALEX_API_KEY"]
        for attempt in range(3):
            try:
                rsp = self.get("https://api.openalex.org/works", params=params, timeout=40)
            except requests.RequestException:
                time.sleep(2 ** attempt)
                continue
            if rsp.status_code == 200:
                body = rsp.json()
                hits = []
                if body["meta"]["count"] <= COMMON:
                    for work in body["results"]:
                        links = " ".join(str(loc.get("landing_page_url")) for loc in work.get("locations") or [])
                        found = re.search(r"arxiv\.org/abs/(\d{4}\.\d{4,5})|arxiv\.(\d{4}\.\d{4,5})", links, re.I)
                        hits.append({"title": work.get("title") or "Untitled", "arxiv": (found.group(1) or found.group(2)) if found else None})
                self.cache.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(hits), encoding="utf-8")
                return hits
            if rsp.status_code in (402, 403, 429):
                self.spent = True
                log("   the free daily budget for phrase search is used up")
                return None
            time.sleep(2 ** attempt)
        return None
