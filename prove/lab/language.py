"""Language: grammar, punctuation, spelling and style issues in the prose, from LanguageTool's free public API.

Academic text trips generic checkers, so an issue is dropped when it is about a word the paper uses two or more times (a
technical term), an acronym, a word with digits, or what is left of LaTeX. Nothing is changed: the issues and their
suggestions are listed for the author. The prose is sent to api.languagetool.org in a few requests (the free API allows
about 20 a minute and 20 KB each); answers are cached by text.
"""
import hashlib
import json
import re
import time
from collections import Counter

import requests

from .. import ROOT, log
from .ai_signal import LabError
from .prose import paragraphs

API = "https://api.languagetool.org/v2/check"
CACHE = ROOT / ".cache" / "languagetool"
CHUNK = 18_000  # characters per request, under the free API's 20 KB
PAUSE = 3.5  # seconds between requests: about 17 a minute, under the free limit
KEEP = ("GRAMMAR", "PUNCTUATION", "TYPOS", "CONFUSED_WORDS", "REDUNDANCY", "STYLE", "TYPOGRAPHY", "CASING", "SEMANTICS")
SKIP_RULES = {"WHITESPACE_RULE", "COMMA_PARENTHESIS_WHITESPACE", "EN_QUOTES", "DASH_RULE", "UPPERCASE_SENTENCE_START",
              "MORFOLOGIK_RULE_EN_GB", "EN_UNPAIRED_BRACKETS", "PUNCTUATION_PARAGRAPH_END", "ARROWS", "MULTIPLICATION_SIGN"}


def chunks(paras, size=CHUNK):
    out, current = [], ""
    for para in paras:
        if current and len(current) + len(para) + 2 > size:
            out.append(current)
            current = ""
        current = (current + "\n\n" + para) if current else para[:size]
    return out + ([current] if current else [])


def _check(text, language, post=requests.post):
    key = hashlib.sha256((language + "|" + text).encode("utf-8")).hexdigest()[:32]
    path = CACHE / f"{key}.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    for attempt in range(3):
        try:
            rsp = post(API, data={"text": text, "language": language, "enabledOnly": "false"}, timeout=60,
                       headers={"User-Agent": "Prove/1.0 (research paper language check)"})
        except requests.RequestException:
            time.sleep(2 ** attempt)
            continue
        if rsp.status_code == 200:
            body = rsp.json()
            CACHE.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(body), encoding="utf-8")
            time.sleep(PAUSE)
            return body
        if rsp.status_code in (413, 429):
            time.sleep(15 * (attempt + 1))
            continue
        if rsp.status_code == 403 and "text/html" in rsp.headers.get("content-type", ""):
            raise LabError("This network blocks LanguageTool (a firewall or web filter answered instead); "
                           "the language check runs on a network that allows api.languagetool.org.")
        break
    raise LabError("LanguageTool is not answering now (its free API is shared); measure again later.")


def measure(tex, language="en-US", post=requests.post):
    # inline maths would reach the checker flattened ("vtt=1T", "Psparse"): a neutral word keeps the sentence readable
    tex = re.sub(r"(?<!\\)\$[^$]+\$|\\\(.+?\\\)", "x", tex)
    paras = paragraphs(tex)
    if not paras:
        raise LabError("No prose was found in this paper.")
    vocabulary = Counter(w.lower() for p in paras for w in re.findall(r"[A-Za-z][A-Za-z-]+", p))
    issues, checked = [], 0
    for text in chunks(paras):
        body = _check(text, language, post)
        checked += len(text.split())
        for m in body.get("matches", []):
            rule = m.get("rule") or {}
            category = (rule.get("category") or {}).get("id", "")
            word = text[m["offset"]: m["offset"] + m["length"]]
            if category not in KEEP or rule.get("id") in SKIP_RULES:
                continue
            if category == "TYPOS" and (vocabulary[word.lower()] >= 2 or re.search(r"\d|[A-Z]{2,}|[a-z][A-Z]|\\|_", word)):
                continue  # a technical term the paper uses repeatedly, an acronym or CamelCase name, or LaTeX residue
            before = text[max(0, m["offset"] - 2): m["offset"]]
            after = text[m["offset"] + m["length"]: m["offset"] + m["length"] + 12]
            if category == "TYPOS" and word[:1].isupper() and (
                    (before and not re.search(r"[.!?]\s*$|^\s*$", before)) or re.match(r"\s+(et al|and [A-Z])", after)):
                continue  # a capitalised word mid-sentence, or "Name et al." / "Name and Name", is a name
            start = max(0, m["offset"] - 50)
            issues.append({"category": category.lower().replace("_", " "), "message": m.get("message", ""), "text": word,
                           "context": text[start: m["offset"] + m["length"] + 50].replace("\n", " "),
                           "suggestions": [r["value"] for r in (m.get("replacements") or [])[:3]], "rule": rule.get("id", "")})
    by = Counter(i["category"] for i in issues)
    log(f"   {len(issues)} language issue(s) in {checked} words")
    return {"issues": issues[:200], "count": len(issues), "by_category": dict(by), "words": checked,
            "per_1000_words": round(1000 * len(issues) / max(1, checked), 1), "language": language,
            "not_measured": ["meaning and argument (the review covers those)"]}
