"""Reading a venue's rules out of its own guidelines (a web page, a PDF or pasted text).

The model only proposes rules: a setting from the list below, its value, and the sentence that
states it. `ground` keeps a rule only if
  * the setting is one this checker knows and its value parses,
  * the quoted sentence really occurs in the source text, and
  * for a number, the number itself is in that sentence.
So every rule shown to the author can be traced to the venue's own words. The same reader is used
for the author's own requirements ("keep the abstract under 180 words").
"""
import json
import re
import time
import unicodedata
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

import requests

from .. import textutil
from ..llm import LLMBusy, LLMError, get_router

MAX_BYTES = 8 * 1024 * 1024
MAX_REDIRECTS = 5
CHUNK = 12000


def _int(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value) if value > 0 else None
    match = re.search(r"\d+", str(value or ""))
    return int(match.group()) if match else None


def _bool(value):
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    return True if text in ("true", "yes", "required", "1") else False if text in ("false", "no", "not required", "0") else None


def _choice(*allowed, aliases=None):
    aliases = aliases or {}

    def parse(value):
        text = str(value or "").strip().lower()
        text = aliases.get(text, text)
        return text if text in allowed else None
    return parse


STATEMENT_NAMES = ("funding", "competing_interests", "ethics_approval", "consent",
                   "data_availability", "code_availability", "author_contributions")

# setting: (where it goes in rules.json, how its value parses, what the model is told)
SETTINGS = {
    "max_pages": (("pages", "max"), _int, "page limit (number)"),
    "min_pages": (("pages", "min"), _int, "minimum number of pages (number)"),
    "pages_counted": (("pages", "counts"), _choice("all", "main", aliases={"main text": "main", "excluding references": "main",
                                                                            "including references": "all", "total": "all"}),
                      "'all' if the limit includes references and appendices, 'main' if it excludes them"),
    "paper": (("paper",), _choice("a4", "letter", aliases={"us letter": "letter", "letter size": "letter", "a4 paper": "a4"}), "paper size: a4 or letter"),
    "columns": (("columns",), lambda v: _int(v) if _int(v) in (1, 2) else None, "1 or 2 columns"),
    "font_size": (("font_size",), lambda v: _int(v) if _int(v) in range(8, 15) else None, "body text font size in points"),
    "line_numbers": (("line_numbers",), _bool, "true if the submission must have line numbers, false if they are not allowed"),
    "abstract_min_words": (("abstract", "min_words"), _int, "minimum abstract length in words"),
    "abstract_max_words": (("abstract", "max_words"), _int, "maximum abstract length in words"),
    "keywords_min": (("keywords", "min"), _int, "minimum number of keywords"),
    "keywords_max": (("keywords", "max"), _int, "maximum number of keywords"),
    "double_blind": (("anonymous",), _bool, "true if submissions must be anonymous (double-blind)"),
    "table_captions": (("table_captions",), _choice("above", "below"), "table captions above or below the table"),
    "figure_captions": (("figure_captions",), _choice("above", "below"), "figure captions above or below the figure"),
    "ai_disclosure": (("disclosure",), _bool, "true if use of AI tools must be disclosed in the paper"),
    "similarity_max": (("similarity_max",), _int, "highest allowed plagiarism/similarity score, in percent"),
    "citation_style": (("citations",), _choice("numeric", "author-year", aliases={
        "ieee": "numeric", "vancouver": "numeric", "numbered": "numeric", "number": "numeric", "acm": "numeric",
        "apa": "author-year", "harvard": "author-year", "chicago": "author-year", "author year": "author-year",
        "authoryear": "author-year", "natbib": "author-year"}), "numeric or author-year (APA, Harvard)"),
    "max_figures": (("limits", "figures"), _int, "maximum number of figures"),
    "max_tables": (("limits", "tables"), _int, "maximum number of tables"),
    "max_references": (("limits", "references"), _int, "maximum number of references"),
    "title_max_words": (("limits", "title_words"), _int, "maximum title length in words"),
    "statement": (("statements",), _choice(*STATEMENT_NAMES, aliases={
        "conflict of interest": "competing_interests", "conflicts of interest": "competing_interests",
        "competing interests": "competing_interests", "data availability": "data_availability",
        "code availability": "code_availability", "author contributions": "author_contributions",
        "ethics": "ethics_approval", "ethics approval": "ethics_approval", "informed consent": "consent"}),
        "a declaration the paper must contain, one of: " + ", ".join(STATEMENT_NAMES) + " (one rule per declaration)"),
}
NUMERIC = {name for name, (_, parse, _) in SETTINGS.items() if parse is _int} | {"columns"}
WORD_NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
                "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20, "single": 1, "double": 2}

PROMPT = """You read {what} and list the formatting rules it states, for these settings only:
{settings}

Rules:
- Only rules the text states. Never guess, never use general knowledge of the publisher.
- "quote" is the exact sentence (or clause) from the text that states the rule, copied word for word.
- One rule per setting and value. For declarations, one rule per declaration.
- If the text states no rule for a setting, leave it out.

--- TEXT ---
{text}

Respond with JSON only: {{"rules": [{{"setting": "<setting>", "value": <value>, "quote": "<exact words>"}}]}}
"""


class SourceError(ValueError):
    """The guidelines could not be read."""


# ---------- reading the source ----------

class _Text(HTMLParser):
    SKIP = {"script", "style", "nav", "header", "footer", "noscript", "svg", "form"}
    BLOCK = {"p", "div", "li", "tr", "br", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article", "table", "dt", "dd"}

    def __init__(self):
        super().__init__()
        self.parts, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip:
            self.skip -= 1
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def html_text(html):
    parser = _Text()
    parser.feed(html)
    text = "".join(parser.parts)
    return "\n".join(" ".join(line.split()) for line in text.splitlines() if line.strip())


def pdf_text(data):
    import pymupdf

    with pymupdf.open(stream=data, filetype="pdf") as doc:
        text = "\n".join(page.get_text() for page in doc)
    if len(text.split()) < 30:
        raise SourceError("The PDF has no readable text (it may be scanned).")
    return text


def _public(host):
    from .. import netguard

    try:
        netguard.public_address(host)
    except netguard.Blocked as exc:
        raise SourceError("Only public web addresses can be read." if "public" in str(exc) else f"Could not find {host}.") from exc


def fetch(url, get=None):
    """The text of a public web page or PDF. Every redirect is checked again, each connection goes to the address
    that was checked, and the whole read stops after two minutes."""
    from .. import netguard

    get = get or netguard.get
    started = time.monotonic()
    for _ in range(MAX_REDIRECTS + 1):
        parts = urlparse(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise SourceError("Give a web address starting with http:// or https://.")
        _public(parts.hostname)
        try:
            rsp = get(url, timeout=30, stream=True, allow_redirects=False,
                      headers={"User-Agent": "prove-guidelines-reader/1.0"})
        except requests.RequestException as exc:
            raise SourceError(f"Could not read the page: {str(exc)[:120]}") from exc
        if rsp.status_code in (301, 302, 303, 307, 308) and rsp.headers.get("Location"):
            url = urljoin(url, rsp.headers["Location"])
            continue
        if rsp.status_code != 200:
            raise SourceError(f"The page answered {rsp.status_code}.")
        data = b""
        for block in rsp.iter_content(65536):
            data += block
            if len(data) > MAX_BYTES:
                raise SourceError("The page is too large to read.")
            if time.monotonic() - started > 120:
                raise SourceError("The page took too long to read.")
        kind = rsp.headers.get("Content-Type", "").lower()
        if "pdf" in kind or data[:5] == b"%PDF-":
            return pdf_text(data)
        return html_text(data.decode(rsp.encoding or "utf-8", errors="replace"))
    raise SourceError("The page redirects too many times.")


# ---------- grounding ----------

def normalise(text):
    text = unicodedata.normalize("NFKC", text or "")
    text = re.sub(r"[‘’‚′`]", "'", text)
    text = re.sub(r"[“”„″]", '"', text)
    text = re.sub(r"[‐-―−]", "-", text)
    return " ".join(text.lower().split())


def letters(text):
    return re.sub(r"[^a-z0-9]", "", normalise(text))


def _found(piece, source):
    return normalise(piece) in normalise(source) or (len(letters(piece)) >= 10 and letters(piece) in letters(source))


def occurs(quote, source):
    """The quote is in the source. A short quote counts only as a whole line ("Single column.");
    a quote shortened with "..." counts if every piece is there."""
    pieces = [p.strip(" .,;:") for p in re.split(r"\.\.\.|…", quote) if p.strip(" .,;:")]
    if not pieces or len(re.sub(r"[^A-Za-z]", "", quote)) < 10:
        return False
    if len(pieces) == 1 and len(quote.split()) < 3:
        lines = {normalise(line).strip(" .") for line in source.splitlines()}
        return normalise(quote).strip(" .") in lines
    return len(" ".join(pieces).split()) >= 3 and all(_found(p, source) for p in pieces)


def _states(quote, number):
    found = {int(n) for n in re.findall(r"\d+", quote)}
    found |= {v for w, v in WORD_NUMBERS.items() if re.search(rf"\b{w}\b", quote, re.I)}
    return number in found


def ground(proposed, source, origin):
    """Keep the proposed rules that are traceable; say why each other one was dropped."""
    kept, dropped, seen = [], [], set()
    for item in proposed:
        if not isinstance(item, dict):
            continue
        setting, quote = str(item.get("setting", "")), str(item.get("quote", "")).strip()
        if setting in STATEMENT_NAMES:  # a declaration named as the setting itself
            setting, item = "statement", {**item, "value": setting}
        if setting not in SETTINGS:
            dropped.append({"setting": setting, "why": "not a setting this checker knows"})
            continue
        value = SETTINGS[setting][1](item.get("value"))
        if value is None:
            dropped.append({"setting": setting, "why": f"could not read the value {item.get('value')!r}"})
        elif not occurs(quote, source):
            dropped.append({"setting": setting, "why": "the quoted sentence is not in the text", "quote": quote[:160]})
        elif setting in NUMERIC and not _states(quote, value):
            dropped.append({"setting": setting, "why": f"the quote does not state {value}", "quote": quote[:160]})
        elif (setting, json.dumps(value)) not in seen:
            seen.add((setting, json.dumps(value)))
            kept.append({"setting": setting, "value": value, "quote": quote, "origin": origin})
    return kept, dropped


def chunks(text, size=CHUNK):
    out, current = [], ""
    for para in re.split(r"\n\s*\n|\n", text):
        if current and len(current) + len(para) > size:
            out.append(current)
            current = ""
        current += para + "\n"
    if current.strip():
        out.append(current)
    return out[:8]


def _parse(text):
    data = textutil.parse_json(text)
    return data if isinstance(data, dict) and isinstance(data.get("rules"), list) else None


def extract(text, origin, router=None):
    """Rules stated in `text`. origin: "guidelines" (the venue's) or "author" (the author's own)."""
    router = router or get_router()
    what = ("a conference's or journal's author guidelines" if origin == "guidelines"
            else "an author's own requirements for their paper")
    settings = "\n".join(f"- {name}: {hint}" for name, (_, _, hint) in SETTINGS.items())
    proposed = []
    for part in chunks(text):
        try:
            found = router.generate("fast", [PROMPT.format(what=what, settings=settings, text=part)], temperature=0, parse=_parse)
        except LLMBusy:
            raise
        except LLMError as exc:
            raise SourceError(f"The rules could not be read: {str(exc)[:120]}") from exc
        proposed += found["rules"]
    return ground(proposed, text, origin)
