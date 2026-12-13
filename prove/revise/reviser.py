"""The reviser: answers reviewer criticism by editing only the sentences concerned.

It never rewrites the whole paper. The model returns small patches (exact text to find, text to put in its
place); a patch whose text is not found exactly once is dropped, so everything outside the patches stays
byte for byte as it was. A separate check then asks whether each criticism is really answered.
"""
import json
import re

from .. import textutil
from ..agents import facts

PROMPT = """You are revising a research paper to answer specific reviewer criticism.

Make the smallest edits that answer each point: clarify, define, qualify an overclaim, add a sentence
stating a limitation honestly, or tie a claim to evidence the paper already reports.
{rule}
If a point cannot be answered without new facts or results, do not edit for it: list it under "skipped".
Keep LaTeX commands, citations (\\cite{{...}}), labels and math exactly as they are. Do not touch the preamble.
Write in the paper's own voice and register; do not add filler, hype or signposting phrases.

--- REVIEWER POINTS ---
{points}

--- AUTHORS' NOTES (the only source of facts besides the paper) ---
{notes}

--- PAPER (LaTeX) ---
{tex}

Respond with JSON only:
{{"edits": [{{"point": <number>, "find": "<text copied EXACTLY from the paper, one to three sentences>",
             "replace": "<the new text for that span>"}}],
  "skipped": [{{"point": <number>, "why": "<one sentence>"}}]}}
At most {max_edits} edits. "find" must be unique in the paper and must not span a \\section or environment boundary.
"""

ACKNOWLEDGE = """You are revising a research paper. Reviewers found limits in its evidence that new work would be
needed to remove. Do NOT pretend to remove them. Instead make sure the paper states each limit plainly and
accurately, so no sentence implies more than the evidence shows:
- qualify any sentence that overclaims on these points (e.g. "shows" -> "suggests in one case");
- add or extend ONE short limitations passage (in an existing Limitations, Discussion or Conclusion section)
  naming the limits concretely, in two to four sentences, without promising future results.
{rule}
Keep LaTeX commands, citations (\\cite{{...}}), labels and math exactly as they are. Do not touch the preamble.
Write in the paper's own voice; no apology, filler or hype.

--- LIMITS FOUND BY REVIEWERS ---
{points}

--- AUTHORS' NOTES (the only source of facts besides the paper) ---
{notes}

--- PAPER (LaTeX) ---
{tex}

Respond with JSON only:
{{"edits": [{{"point": <number>, "find": "<text copied EXACTLY from the paper, one to three sentences>",
             "replace": "<the new text for that span: the original sentences, qualified or followed by the new ones>"}}],
  "skipped": [{{"point": <number>, "why": "<one sentence>"}}]}}
At most {max_edits} edits. "find" must be unique in the paper and must not span a \\section or environment boundary.
"""

CHECK_ACKNOWLEDGE = """A reviewer found limits in a research paper's evidence. The authors changed some sentences.
For each point, judge only from the changes shown: does the paper now state this limit plainly and accurately?

"answered": the limit is stated concretely and no changed sentence implies more than the evidence shows.
"partly": mentioned, but vaguely, or a changed sentence still overclaims.
"no": not stated, or the change hides, excuses or misstates the limit, or promises results.

--- POINTS ---
{points}

--- CHANGES (before -> after) ---
{changes}

Respond with JSON only: {{"verdicts": [{{"point": <number>, "verdict": "answered" | "partly" | "no", "why": "<one sentence>"}}]}}
"""

CHECK = """A reviewer criticised a research paper. The authors changed some sentences in response.
For each point, judge only from the changes shown: is the criticism now answered?

"answered": a fair reviewer would drop the point.
"partly": better, but a fair reviewer would still raise it.
"no": not addressed, or the change makes the paper worse (less clear, overclaiming, wrong).

--- POINTS ---
{points}

--- CHANGES (before -> after) ---
{changes}

Respond with JSON only: {{"verdicts": [{{"point": <number>, "verdict": "answered" | "partly" | "no", "why": "<one sentence>"}}]}}
"""


def _body_start(tex):
    at = tex.find("\\begin{document}")
    return at + len("\\begin{document}") if at >= 0 else 0


def _pattern(find):
    """Whitespace-tolerant exact match: models often re-wrap lines."""
    words = find.split()
    return re.compile(r"\s+".join(re.escape(w) for w in words)) if words else None


def _kept_share(old, new):
    """Share of the original's content words still present in the replacement."""
    words = {w.lower() for w in re.findall(r"[A-Za-z]{4,}", old)}
    have = {w.lower() for w in re.findall(r"[A-Za-z]{4,}", new)}
    return len(words & have) / len(words) if words else 1.0


def apply_edits(tex, edits, keep_original=False):
    """Apply patches to the document body. Returns (new tex, applied, dropped with reasons).

    keep_original: the replacement must keep the original text (qualify or extend it, not replace it).
    """
    start = _body_start(tex)
    head, body = tex[:start], tex[start:]
    applied, dropped = [], []
    for edit in edits:
        find, replace = str(edit.get("find") or ""), str(edit.get("replace") or "")
        pattern = _pattern(find)
        if not pattern or len(find) < 12:
            dropped.append({**edit, "reason": "too short to place safely"})
            continue
        hits = list(pattern.finditer(body))
        if len(hits) != 1:
            dropped.append({**edit, "reason": "not found in the paper" if not hits else "found more than once"})
            continue
        old = hits[0].group(0)
        if re.search(r"\\(section|subsection|begin|end)\b", old) or not replace.strip():
            dropped.append({**edit, "reason": "crosses a section or environment, or deletes text"})
            continue
        if keep_original and _kept_share(old, replace) < 0.7:
            dropped.append({**edit, "reason": "would remove what the paper said instead of adding to it"})
            continue
        if set(re.findall(r"\\(?:cite[a-z]*|ref|label|eqref)\{[^}]*\}", old)) - set(re.findall(r"\\(?:cite[a-z]*|ref|label|eqref)\{[^}]*\}", replace)):
            dropped.append({**edit, "reason": "would remove a citation, reference or label"})
            continue
        body = body[: hits[0].start()] + replace + body[hits[0].end():]
        applied.append({**edit, "find": old})
    return head + body, applied, dropped


def _parse_edits(text):
    data = textutil.parse_json(text)
    if not isinstance(data, dict) or not isinstance(data.get("edits"), list):
        return None
    edits = [e for e in data["edits"] if isinstance(e, dict) and e.get("find") and e.get("replace")]
    skipped = [s for s in data.get("skipped") or [] if isinstance(s, dict)]
    return {"edits": edits, "skipped": skipped}


def propose(tex, points, notes, router, max_edits=6, mode="fix"):
    listing = "\n".join(f"{i + 1}. [{p.get('severity', 'minor')}] {p['point']}"
                        + (f"\n   where: \"{p['quote']}\"" if p.get("quote") else "")
                        + (f"\n   reviewer's suggestion: {p['fix']}" if p.get("fix") else "") for i, p in enumerate(points))
    prompt = (ACKNOWLEDGE if mode == "acknowledge" else PROMPT).format(rule=facts.RULE, points=listing, notes=notes or "(none provided; use only what the paper says)",
                           tex=tex, max_edits=max_edits)
    return router.generate("reflection", [prompt], temperature=0.3, parse=_parse_edits)


def _parse_verdicts(text):
    data = textutil.parse_json(text)
    items = data.get("verdicts") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return None
    out = {}
    for item in items:
        if isinstance(item, dict) and item.get("verdict") in ("answered", "partly", "no"):
            try:
                out[int(item["point"])] = {"verdict": item["verdict"], "why": str(item.get("why", ""))}
            except (TypeError, ValueError):
                continue
    return out


def check(points, applied, router, mode="fix"):
    """{point number: verdict} judged from the changes alone."""
    listing = "\n".join(f"{i + 1}. {p['point']}" for i, p in enumerate(points))
    changes = "\n\n".join(f"[point {e.get('point')}]\nBEFORE: {e['find']}\nAFTER: {e['replace']}" for e in applied)
    return router.generate("fast", [(CHECK_ACKNOWLEDGE if mode == "acknowledge" else CHECK).format(points=listing, changes=changes)], temperature=0, parse=_parse_verdicts)


def strip_flagged(applied, flagged):
    """Patches that do not contain any of the unsupported details the fact check found."""
    from ..agents.facts import ANALYSES

    def contains(edit, item):
        if item.startswith("analysis not in your notes: "):
            pattern = ANALYSES.get(item.split(": ", 1)[1])
            return bool(pattern and re.search(pattern, edit["replace"], re.I))
        detail = re.sub(r"^number\s+", "", item).strip().strip("\"'").lower()
        return bool(detail) and detail[:40] in edit["replace"].lower()

    keep = [e for e in applied if not any(contains(e, f) for f in flagged)]
    return keep, [e for e in applied if e not in keep]


def describe(edit):
    return json.dumps({"before": edit["find"][:300], "after": edit["replace"][:400]}, ensure_ascii=False)
