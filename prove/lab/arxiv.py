"""arXiv: paper lists and LaTeX sources, politely (one request every three seconds) and cached.
Downloaded archives are only ever read in memory as text; nothing from them is written out or run."""
import gzip
import hashlib
import io
import re
import tarfile
import time
import xml.etree.ElementTree as ET
import zlib

import requests

from .. import ROOT
from ..scholar import RateLimiter

CACHE = ROOT / ".cache" / "arxiv"
LIMIT = RateLimiter(3.0)
MAX_BYTES, MAX_TEXT = 40_000_000, 4_000_000
ATOM = {"a": "http://www.w3.org/2005/Atom"}


def _get(url, params=None, tries=4):
    for attempt in range(tries):
        LIMIT.wait()
        try:
            rsp = requests.get(url, params=params, timeout=90, stream=True)
            if rsp.status_code not in (429, 500, 502, 503, 504):
                rsp.raise_for_status()
                data = b""
                for chunk in rsp.iter_content(1 << 16):
                    data += chunk
                    if len(data) > MAX_BYTES:
                        raise ValueError("source is too large")
                return data
        except (requests.ConnectionError, requests.Timeout, requests.exceptions.ChunkedEncodingError):
            if attempt == tries - 1:
                raise
        time.sleep(5 * 2 ** attempt)
    raise ConnectionError("arXiv is busy")


def search(query, limit=10, start=0):
    """[{id, title, abstract, published}] newest rules of the arXiv query language apply."""
    key = CACHE / ("q_" + hashlib.sha256(f"{query}|{limit}|{start}".encode()).hexdigest()[:24] + ".xml")
    if key.exists():
        data = key.read_bytes()
    else:
        data = _get("https://export.arxiv.org/api/query", {"search_query": query, "max_results": limit, "start": start})
        CACHE.mkdir(parents=True, exist_ok=True)
        key.write_bytes(data)
    if b"<!DOCTYPE" in data or b"<!ENTITY" in data:  # a feed never needs one; entity tricks do
        raise ValueError("unexpected XML from arXiv")
    out = []
    for entry in ET.fromstring(data).findall("a:entry", ATOM):
        text = lambda tag: " ".join((entry.findtext(f"a:{tag}", "", ATOM)).split())  # noqa: B023, E731
        out.append({"id": text("id").rsplit("/abs/", 1)[-1], "title": text("title"), "abstract": text("summary"), "published": text("published")[:10],
                    "updated": text("updated")[:10]})
    return out


def _members(data):
    """{name: text} of the .tex files in an e-print, which is a tar, a lone gzipped file, or a PDF."""
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as archive:
            out, size = {}, 0
            for item in archive:
                if item.isfile() and item.name.lower().endswith(".tex") and item.size < MAX_TEXT:
                    size += item.size
                    if size > MAX_TEXT:
                        break
                    out[item.name.removeprefix("./")] = archive.extractfile(item).read().decode("utf-8", "replace")
            return out
    except tarfile.TarError:
        pass
    try:
        with gzip.open(io.BytesIO(data)) as single:
            return {"main.tex": single.read(MAX_TEXT).decode("utf-8", "replace")}
    except (OSError, EOFError, zlib.error):
        return {}


def join(files):
    """One document: the main file with its \\input files put in place."""
    main = max((t for t in files.values() if r"\begin{document}" in t), key=len, default="")

    def include(match, depth):
        name = match.group(1).strip().removeprefix("./")
        text = files.get(name) or files.get(name + ".tex") or ""
        return expand(text, depth + 1)

    def expand(text, depth=0):
        if depth > 4:
            return text
        text = re.sub(r"(?<!\\)%.*", "", text)
        return re.sub(r"\\(?:input|include|subfile)\s*\{([^}]*)\}", lambda m: include(m, depth), text)

    return expand(main)


def source(arxiv_id):
    """The paper's LaTeX, or "" when arXiv only has a PDF."""
    path = CACHE / (re.sub(r"[^\w.]", "_", arxiv_id) + ".tex")
    if path.exists():
        return path.read_text(encoding="utf-8")
    tex = join(_members(_get(f"https://export.arxiv.org/e-print/{arxiv_id}")))
    CACHE.mkdir(parents=True, exist_ok=True)
    path.write_text(tex, encoding="utf-8")
    return tex
