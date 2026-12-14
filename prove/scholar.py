"""Semantic Scholar client: one request per second, retries, disk cache."""
import difflib
import hashlib
import json
import os
import re
import threading
import time
from pathlib import Path

import requests

from . import ROOT, log
from .llm import Reply

BASE = "https://api.semanticscholar.org/graph/v1"
# the key's one request a second is shared by everything that uses it: when it is busy, back off for up to about three
# minutes before giving up on a request (a given-up lookup counts as failed, and enough of them make a check inconclusive)
RETRIES = 4  # one try and 3 retries, waits capped at 8 s: a refused lookup costs seconds, not minutes
FIELDS = "title,authors,venue,year,abstract,citationCount,journal,publicationDate,externalIds"


class RateLimiter:
    def __init__(self, interval, clock=time.monotonic, sleep=time.sleep):
        self.interval, self.clock, self.sleep = interval, clock, sleep
        self.next_at = 0.0
        self.lock = threading.Lock()

    def wait(self):
        with self.lock:
            delay = self.next_at - self.clock()
            if delay > 0:
                self.sleep(delay)
            self.next_at = self.clock() + self.interval


def similarity(a: str, b: str) -> float:
    norm = lambda s: re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()
    return difflib.SequenceMatcher(None, norm(a), norm(b)).ratio()


def _post(url, params, body, headers) -> Reply:
    try:
        rsp = requests.post(url, params=params, json=body, headers=headers, timeout=60)
    except requests.RequestException as exc:
        raise ConnectionError(str(exc)[:200]) from exc
    try:
        data = rsp.json()
    except ValueError:
        data = {}
    return Reply(rsp.status_code, data, dict(rsp.headers))


def _fetch(url, params, headers) -> Reply:
    try:
        rsp = requests.get(url, params=params, headers=headers, timeout=30)
    except requests.RequestException as exc:
        raise ConnectionError(str(exc)[:200]) from exc
    try:
        body = rsp.json()
    except ValueError:
        body = {}
    return Reply(rsp.status_code, body, dict(rsp.headers))


class Scholar:
    def __init__(self, api_key=None, fetch=_fetch, clock=time.monotonic, sleep=time.sleep,
                 cache_dir=ROOT / ".cache" / "s2"):
        self.api_key = api_key or os.environ.get("SEMANTIC_SCHOLAR_API_KEY")
        self.fetch, self.sleep = fetch, sleep
        # a key allows one request a second; without one the shared pool is slower, so keep a margin
        self.limiter = RateLimiter(1.1 if self.api_key else 1.5, clock=clock, sleep=sleep)
        self.cache_dir = Path(cache_dir) if cache_dir else None
        self.failures = 0
        self.clock = clock
        self.streak = 0  # give-ups in a row
        self.resting_until = 0.0  # after several, the service is left alone for a while instead of retried per query

    def _get(self, path, params):
        cache = None
        if self.cache_dir:
            key = hashlib.sha256(json.dumps([path, params], sort_keys=True).encode()).hexdigest()
            cache = self.cache_dir / f"{key}.json"
            if cache.exists():
                return json.loads(cache.read_text(encoding="utf-8"))
        if self.clock() < self.resting_until:  # it kept refusing: count it as failed now instead of waiting minutes
            self.failures += 1
            return None
        headers = {"x-api-key": self.api_key} if self.api_key else {}
        problem, anonymous_tried = "", not headers
        attempt = 0
        while attempt < RETRIES:
            self.limiter.wait()
            reply = None
            try:
                reply = self.fetch(BASE + path, params, headers)
            except ConnectionError as exc:
                problem = str(exc)
            else:
                if reply.status in (200, 404):  # 404 = no title match
                    self.streak = 0
                    body = reply.body if reply.status == 200 else {"data": []}
                    if cache:
                        cache.parent.mkdir(parents=True, exist_ok=True)
                        cache.write_text(json.dumps(body), encoding="utf-8")
                    return body
                problem = f"HTTP {reply.status}"
                if reply.status not in (429, 500, 502, 503, 504):
                    break
            attempt += 1
            if attempt == RETRIES and reply is not None and reply.status == 429 and not anonymous_tried:
                headers, anonymous_tried = {}, True  # the key's allowance is spent: one last try on the anonymous pool
                attempt -= 1
            try:
                wait = float((reply.headers or {}).get("retry-after") or (reply.headers or {}).get("Retry-After"))
            except (AttributeError, TypeError, ValueError):
                wait = 2 ** attempt
            self.sleep(min(max(wait, 1.0), 8.0))
        self.failures += 1
        self.streak += 1
        log(f"   ! Semantic Scholar gave up on {params.get('query', path)!r}: {problem}")
        if self.streak >= 3:
            self.resting_until = self.clock() + 600
            log("   ! Semantic Scholar keeps refusing; skipping it for 10 minutes (a free key at semanticscholar.org avoids this)")
        return None

    def batch(self, ids, fields="title,abstract", post=_post):
        """Records for up to 500 ids ("CorpusId:123", "ARXIV:...", DOIs) in one request, cached; None where unknown,
        and [] when the service would not answer."""
        ids = list(ids)[:500]
        if not ids:
            return []
        cache = None
        if self.cache_dir:
            key = hashlib.sha256(json.dumps(["batch", fields, ids]).encode()).hexdigest()
            cache = self.cache_dir / f"{key}.json"
            if cache.exists():
                return json.loads(cache.read_text(encoding="utf-8"))
        headers = {"x-api-key": self.api_key} if self.api_key else {}
        for attempt in range(4):
            self.limiter.wait()
            try:
                reply = post(BASE + "/paper/batch", {"fields": fields}, {"ids": ids}, headers)
            except ConnectionError:
                reply = None
            if reply is not None and reply.status == 200 and isinstance(reply.body, list):
                if cache:
                    cache.parent.mkdir(parents=True, exist_ok=True)
                    cache.write_text(json.dumps(reply.body), encoding="utf-8")
                return reply.body
            if reply is not None and reply.status not in (429, 500, 502, 503, 504):
                break
            self.sleep(min(2 ** attempt, 20))
        log(f"   ! Semantic Scholar batch lookup of {len(ids)} papers failed")
        return []

    def match_title(self, title: str, threshold=0.75):
        body = self._get("/paper/search/match", {"query": title, "fields": FIELDS})
        for paper in (body or {}).get("data", []):
            if paper.get("title") and similarity(title, paper["title"]) >= threshold:
                return paper
        return None

    def search(self, query: str, limit=8, max_year=None):
        params = {"query": query.replace("-", " "), "limit": limit, "fields": FIELDS}
        if max_year:
            params["year"] = f"-{max_year}"
        return (self._get("/paper/search", params) or {}).get("data", [])
