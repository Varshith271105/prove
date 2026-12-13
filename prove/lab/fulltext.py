"""The full text of an open-access source, so a sentence can be compared with the whole paper, not a snippet.

Order: the open-access PDF Semantic Scholar knows of, the arXiv PDF, then the publisher's page and the PDF it points to
(citation_pdf_url). Only public http(s) hosts are fetched, on every redirect too: a search result must never make the
server open an address on its own network. Size and time are limited, and answers (including "not available") are
cached, so checking the same source again costs nothing.

Idea from the Sankalan plagiarism checker (K-Rohit-Reddy/Sankalan, MIT); written for Prove.
"""
import hashlib
import time
from html.parser import HTMLParser
from urllib.parse import urljoin

import requests

from .. import netguard, ROOT, log

CACHE = ROOT / ".cache" / "fulltext"
MAX_BYTES = 20 * 1024 * 1024
TIMEOUT = 30
DEADLINE = 90  # seconds for one whole download: a server that trickles data must not hold the check up
MIN_WORDS = 300  # less than this is a landing page or an abstract, not a paper
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; Prove/1.0; academic originality check)"}
FIELDS = "title,openAccessPdf,externalIds,url"


def public_url(url):
    """Only public http(s) hosts (see netguard: every address must be globally routable)."""
    return netguard.is_public(url)


def fetch(url, get=netguard.get, hops=5):
    """(bytes, content type, final url) or None. Redirects are followed by hand, each hop checked."""
    for _ in range(hops):
        if not public_url(url):
            return None
        try:
            rsp = get(url, headers=HEADERS, timeout=TIMEOUT, allow_redirects=False, stream=True)
        except requests.RequestException:
            return None
        if rsp.status_code in (301, 302, 303, 307, 308) and rsp.headers.get("location"):
            url = urljoin(url, rsp.headers["location"])
            continue
        if rsp.status_code != 200:
            return None
        data, started = b"", time.monotonic()
        for chunk in rsp.iter_content(65536):
            data += chunk
            if len(data) > MAX_BYTES or time.monotonic() - started > DEADLINE:
                rsp.close()
                return None
        return data, rsp.headers.get("content-type", ""), url
    return None


class _Page(HTMLParser):
    """Visible text of a page, and the PDF it points to."""

    SKIP = {"script", "style", "nav", "header", "footer", "aside", "form", "noscript", "svg"}

    def __init__(self):
        super().__init__()
        self.parts, self.pdf, self.depth = [], None, 0

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "meta" and attrs.get("name") == "citation_pdf_url" and attrs.get("content"):
            self.pdf = attrs["content"]
        if tag in self.SKIP:
            self.depth += 1

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.depth:
            self.depth -= 1

    def handle_data(self, data):
        if not self.depth and data.strip():
            self.parts.append(data.strip())


def pdf_text(data):
    import pymupdf

    try:
        with pymupdf.open(stream=data, filetype="pdf") as doc:
            return "\n".join(page.get_text() for page in doc)
    except Exception:  # noqa: BLE001 - a damaged or encrypted PDF is "not available"
        return None


def text_of(url, get=requests.get):
    """The full text behind a URL: the PDF itself, or a page and the PDF it names."""
    got = fetch(url, get)
    if not got:
        return None
    data, kind, final = got
    if "pdf" in kind.lower() or data[:5] == b"%PDF-":
        return pdf_text(data)
    page = _Page()
    try:
        page.feed(data.decode("utf-8", errors="replace"))
    except Exception:  # noqa: BLE001
        return None
    if page.pdf:
        linked = fetch(urljoin(final, page.pdf), get)
        if linked and (linked[0][:5] == b"%PDF-" or "pdf" in linked[1].lower()):
            text = pdf_text(linked[0])
            if text and len(text.split()) >= MIN_WORDS:
                return text
    return "\n".join(page.parts)


def urls_for(paper):
    """Where a Semantic Scholar record's full text may be, best first."""
    out = []
    pdf = (paper.get("openAccessPdf") or {}).get("url")
    if pdf:
        out.append(pdf)
    ids = paper.get("externalIds") or {}
    if ids.get("ArXiv"):
        out.append(f"https://arxiv.org/pdf/{ids['ArXiv']}")
    if ids.get("DOI"):
        out.append(f"https://doi.org/{ids['DOI']}")
    return out


def full_text(scholar, title, corpus_id=None, get=requests.get):
    """The open-access full text of a source, or None. Cached by title, failures too."""
    key = hashlib.sha256((str(corpus_id) + "|" + title.lower()).encode()).hexdigest()[:32]
    path = CACHE / f"{key}.txt"
    if path.exists():
        text = path.read_text(encoding="utf-8")
        return text or None
    paper = None
    if corpus_id:
        paper = scholar._get(f"/paper/CorpusId:{corpus_id}", {"fields": FIELDS})
    if not paper:
        found = scholar._get("/paper/search/match", {"query": title, "fields": FIELDS}) or {}
        paper = (found.get("data") or [None])[0]
    text = None
    for url in urls_for(paper or {}):
        text = text_of(url, get)
        if text and len(text.split()) >= MIN_WORDS:
            break
        text = None
    CACHE.mkdir(parents=True, exist_ok=True)
    path.write_text(text or "", encoding="utf-8")
    if text:
        log(f"   read the full text of {title[:70]!r}")
    return text


__all__ = ["full_text", "text_of", "public_url", "fetch", "urls_for"]
