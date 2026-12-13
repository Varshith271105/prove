"""The rules a paper is checked against: its venue's profile plus what the venue's own guidelines
and the author add or change, with every disagreement shown and the author's choice remembered.

Kept in <run>/venue_requirements.json:
  {"sources": [{"id", "origin": "guidelines"|"author", "kind": "url"|"pdf"|"text", "label", "added",
                "rules": [{"setting", "value", "quote", "origin"}], "dropped": [...]}],
   "choices": {"<fingerprint>": {"value": ..., "at": "..."}}}

Disagreements are decided by code, not a model. A conflict's fingerprint is its setting and the values
in play, so a choice is re-applied until the values change.
"""
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from . import merge, rules_of
from .guidelines import SETTINGS, SourceError, extract, fetch, pdf_text

FILE = "venue_requirements.json"
LIMIT_MAX = {"max_pages", "abstract_max_words", "keywords_max", "similarity_max", "max_figures", "max_tables",
             "max_references", "title_max_words"}
LIMIT_MIN = {"min_pages", "abstract_min_words", "keywords_min"}


def load(run_dir):
    path = Path(run_dir) / FILE
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    data.setdefault("sources", [])
    data.setdefault("choices", {})
    return data


def save(run_dir, data):
    (Path(run_dir) / FILE).write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def _get(rules, path):
    value = rules
    for key in path:
        if not isinstance(value, dict):
            return None
        value = value.get(key)
    return value


def _set(rules, path, value):
    target = rules
    for key in path[:-1]:
        if not isinstance(target.get(key), dict):
            target[key] = {"style": "keywords"} if key == "keywords" else {}
        target = target[key]
    target[path[-1]] = value


def fingerprint(setting, values):
    text = setting + "|" + "|".join(sorted(json.dumps(v) for v in values))
    return hashlib.sha1(text.encode()).hexdigest()[:12]


def _within(setting, value, limit):
    """value is at least as strict as limit."""
    return value <= limit if setting in LIMIT_MAX else value >= limit if setting in LIMIT_MIN else value == limit


def _strictest(setting, values):
    if setting in LIMIT_MAX:
        return min(values)
    if setting in LIMIT_MIN:
        return max(values)
    return values[0]


def compare(profile, rules, choices=None):
    """Each setting a source mentions: confirmed (agrees with the profile), adds (fills a gap), stricter (the
    author asks for a tighter limit than the venue's, which satisfies both) or conflict.

    The venue's guidelines are recommended over the profile and over a looser wish of the author's (the venue
    decides what it accepts); guidelines that disagree with each other give the stricter value.
    """
    choices = choices or {}
    out = []
    by_setting = {}
    for rule in rules:
        by_setting.setdefault(rule["setting"], []).append(rule)
    for setting, found in by_setting.items():
        path = SETTINGS[setting][0]
        current = _get(profile, path)
        if setting == "statement":
            for rule in found:
                status = "confirmed" if rule["value"] in (current or []) else "adds"
                out.append({"setting": setting, "status": status, "profile": None, "value": rule["value"],
                            "options": [], "sources": [rule], "fingerprint": None, "chosen": rule["value"], "resolved": True})
            continue
        values = []
        for value in [r["value"] for r in found] + ([current] if current is not None else []):
            if value not in values:
                values.append(value)
        guideline = [r["value"] for r in found if r["origin"] == "guidelines"]
        author = [r["value"] for r in found if r["origin"] == "author"]
        venue_side = guideline or ([current] if current is not None else [])
        limit = _strictest(setting, venue_side) if venue_side else None
        fits = [a for a in author if limit is None or _within(setting, a, limit)]
        recommended = _strictest(setting, venue_side + fits) if venue_side or fits else author[0]
        venue_agrees = len(set(map(json.dumps, venue_side))) <= 1 and (current is None or all(g == current for g in guideline))
        if len(values) == 1:
            status, fp = ("confirmed" if current is not None else "adds"), None
        elif venue_agrees and len(fits) == len(author) and (setting in LIMIT_MAX or setting in LIMIT_MIN):
            status, fp = "stricter", None
        else:
            status, fp = "conflict", fingerprint(setting, values)
        chosen = recommended
        if fp and fp in choices and choices[fp]["value"] in values:
            chosen = choices[fp]["value"]
        out.append({"setting": setting, "status": status, "profile": current, "value": recommended, "options": values,
                    "sources": found, "fingerprint": fp, "chosen": chosen,
                    "resolved": status != "conflict" or fp in choices})
    order = {"conflict": 0, "stricter": 1, "adds": 2, "confirmed": 3}
    return sorted(out, key=lambda item: (order[item["status"]], item["setting"]))


def state(run_dir, venue):
    data = load(run_dir)
    rules = [r for source in data["sources"] for r in source["rules"]]
    profile = rules_of(venue)
    items = compare(profile, rules, data["choices"])
    return {"venue": venue, "sources": data["sources"], "items": items,
            "unresolved": sum(1 for item in items if not item["resolved"])}


def effective(run_dir, venue):
    """The venue's rules with this paper's accepted guideline and author rules applied."""
    rules = rules_of(venue)
    items = state(run_dir, venue)["items"] if (Path(run_dir) / FILE).exists() else []
    if not items:
        return rules
    rules = merge(rules, {})
    for item in items:
        path = SETTINGS[item["setting"]][0]
        if item["setting"] == "statement":
            have = list(rules.get("statements") or [])
            if item["chosen"] not in have:
                rules["statements"] = have + [item["chosen"]]
        else:
            _set(rules, path, item["chosen"])
    origins = {s["origin"] for s in load(run_dir)["sources"] if s["rules"]}
    rules["layers"] = rules.get("layers", []) + [o for o in ("guidelines", "author") if o in origins]
    return rules


def add_source(run_dir, origin, url=None, pdf=None, text=None, label=None, router=None, get=None):
    """Read one source's rules into the paper's requirements. Returns the stored source."""
    if origin not in ("guidelines", "author"):
        raise SourceError("origin must be guidelines or author")
    if url:
        body, kind, label = (fetch(url, get) if get else fetch(url)), "url", label or url
    elif pdf:
        body, kind, label = pdf_text(Path(pdf).read_bytes()), "pdf", label or Path(pdf).name
    elif text and text.strip():
        body, kind, label = text, "text", label or ("pasted guidelines" if origin == "guidelines" else "your requirements")
    else:
        raise SourceError("Give a web address, a PDF or some text.")
    rules, dropped = extract(body, origin, router)
    data = load(run_dir)
    source = {"id": f"s{len(data['sources']) + 1}", "origin": origin, "kind": kind, "label": label,
              "added": datetime.now(timezone.utc).isoformat(timespec="seconds"), "rules": rules, "dropped": dropped}
    data["sources"].append(source)
    save(run_dir, data)
    return source


def remove_source(run_dir, source_id):
    data = load(run_dir)
    data["sources"] = [s for s in data["sources"] if s["id"] != source_id]
    save(run_dir, data)


def choose(run_dir, venue, fp, value):
    """Remember the author's answer to a conflict."""
    item = next((i for i in state(run_dir, venue)["items"] if i["fingerprint"] == fp), None)
    if not item:
        raise SourceError("That conflict no longer exists.")
    parsed = SETTINGS[item["setting"]][1](value)
    if parsed not in item["options"]:
        raise SourceError(f"Choose one of: {', '.join(map(str, item['options']))}.")
    data = load(run_dir)
    data["choices"][fp] = {"value": parsed, "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    save(run_dir, data)
