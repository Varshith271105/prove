"""Before drafting: what would make this paper stronger, asked of the author, never invented."""
import re

from .. import textutil
from ..llm import get_router

KINDS = ("baseline", "ablation", "statistics", "data", "compute", "reproducibility", "limitations",
         "ethics", "related_work", "other")
MAX_ITEMS = 6

PROMPT = """You are a careful peer reviewer reading an author's raw notes before they are turned into a paper
for the venue below. List what is missing or thin that a reviewer at this venue would ask about, and that
the author may well be able to supply (a test they could run, a number they have, a detail they forgot).

Be specific to THIS paper. At most {max_items} items, most valuable first. Do not praise. Do not invent facts.
Each item is a question for the author, answerable in a few sentences or by pasting numbers.

Respond with JSON only:
{{"items": [{{"id": "snake_case_short_id", "kind": "one of {kinds}", "title": "at most 10 words",
  "why": "at most 25 words: why a reviewer would care", "question": "a direct question to the author",
  "severity": "high | medium | low"}}]}}
If the notes already cover everything, return {{"items": []}}.

--- VENUE GUIDELINES ---
{guidelines}

--- IDEA AND METHOD NOTES ---
{idea}

--- EXPERIMENT NOTES ---
{log}
"""


def parse(text):
    data = textutil.parse_json(text)
    if isinstance(data, dict):
        data = data.get("items")
    if not isinstance(data, list):
        return None
    items, seen = [], set()
    for raw in data:
        if not isinstance(raw, dict):
            continue
        key = re.sub(r"[^a-z0-9_]+", "_", str(raw.get("id", "")).lower()).strip("_")[:40]
        title, question = str(raw.get("title", "")).strip(), str(raw.get("question", "")).strip()
        if not key or key in seen or not title or not question:
            continue
        seen.add(key)
        kind = str(raw.get("kind", "other")).lower()
        severity = str(raw.get("severity", "medium")).lower()
        items.append({"id": key, "kind": kind if kind in KINDS else "other", "title": title[:120],
                      "why": str(raw.get("why", "")).strip()[:240], "question": question[:400],
                      "severity": severity if severity in ("high", "medium", "low") else "medium"})
    return items[:MAX_ITEMS]


def run(idea, experiment_log, guidelines):
    prompt = PROMPT.format(max_items=MAX_ITEMS, kinds=", ".join(KINDS), guidelines=guidelines[:6000],
                           idea=idea, log=experiment_log)
    return get_router().generate("fast", [prompt], temperature=0.2, parse=parse)
