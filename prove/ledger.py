"""The validation ledger: which checks ran on which version of a paper, with which instrument, and whether they passed.

One JSON object a line in <run>/validation_ledger.jsonl, only ever appended to. Each line carries the SHA-256 of the line
before it (`prev`), so a line edited or removed afterwards breaks the chain and `verify` says where.

A line:
  {"seq": 3, "at": "2026-12-13T11:02:03Z", "paper_version": "67bd9cfa4f925dbe", "check": "desk_check",
   "instrument": "template", "instrument_version": 2, "ran": true, "passed": false,
   "result": {"blockers": 2, "warnings": 0, "passed_checks": 26, "venue": "cvpr2025"}, "error": null, "prev": "<sha256>"}

`passed` is true or false by the rule in RULES for that check, or null when the check ran but has no pass line (novelty)
or did not run (`ran` false, `error` says why).
"""
import hashlib
import json
import os
import time
from pathlib import Path

LEDGER = "validation_ledger.jsonl"
GENESIS = "0" * 64

# lab instrument -> the check it records (the desk check is the template instrument)
CHECKS = {"template": "desk_check", "overlap": "overlap", "ai_signal": "ai_signal", "review": "review",
          "language": "language", "novelty": "novelty"}
LANGUAGE_LIMIT = 5.0  # language issues per 1000 words at or under which the language check passes


def _desk(r):
    return r.get("blockers", 0) == 0, {"blockers": r.get("blockers", 0), "warnings": r.get("warnings", 0),
                                       "passed_checks": r.get("passed", 0), "venue": r.get("venue")}


def _overlap(r):
    if r.get("sources") is not None:
        serious = [s for s in r["sources"] if s.get("verdict") != "one sentence"]
        passed = not serious and not r.get("inconclusive")
        return passed, {"score": r.get("score"), "serious_sources": len(serious), "inconclusive": bool(r.get("inconclusive"))}
    long_runs = [m for m in r.get("matches", []) if m.get("words", 0) >= 12]
    return not long_runs, {"score": r.get("score"), "copied_runs_12_words": len(long_runs)}


def _ai(r):
    line = max(10, int((r.get("baseline") or {}).get("human") or 0) + 5)
    share = r.get("flagged_share", 0)
    return share <= line, {"flagged_share": share, "limit": line, "words": r.get("words")}


def _review(r):
    rating, line = r.get("rating"), r.get("accept_line")
    passed = rating >= line if isinstance(rating, (int, float)) and isinstance(line, (int, float)) else r.get("leaning") == "accept"
    return passed, {"rating": rating, "accept_line": line, "leaning": r.get("leaning"),
                    "major_weaknesses": sum(1 for w in r.get("weaknesses", []) if isinstance(w, dict) and w.get("severity") == "major")}


def _language(r):
    rate = r.get("per_1000_words", 0) or 0
    return rate <= LANGUAGE_LIMIT, {"issues": r.get("count", 0), "per_1000_words": rate, "limit": LANGUAGE_LIMIT,
                                    "language": r.get("language")}


def _novelty(r):
    return None, {"works": len(r.get("works", [])), "claims_at_risk": len(r.get("claims_at_risk", []))}


RULES = {"desk_check": _desk, "overlap": _overlap, "ai_signal": _ai, "review": _review, "language": _language, "novelty": _novelty}


def _path(run_dir):
    return Path(run_dir) / LEDGER


def _last_line(path):
    if not path.exists():
        return None
    with open(path, "rb") as f:
        lines = [line for line in f.read().splitlines() if line.strip()]
    return lines[-1] if lines else None


def entry_for(instrument, paper_version, instrument_version, result):
    """The ledger fields for one instrument's result as the lab saved it (without seq, prev and time)."""
    check = CHECKS.get(instrument, instrument)
    ran = bool(result.get("ok"))
    passed, summary = (None, {})
    if ran and check in RULES:
        try:
            passed, summary = RULES[check](result)
        except (TypeError, ValueError, AttributeError) as exc:  # a result of an unexpected shape is recorded, not lost
            passed, summary = None, {"unreadable": f"{type(exc).__name__}: {str(exc)[:120]}"}
    return {"paper_version": paper_version, "check": check, "instrument": instrument, "instrument_version": instrument_version,
            "ran": ran, "passed": passed if ran else None, "result": summary,
            "error": None if ran else str(result.get("error") or "did not run")[:400]}


def append(run_dir, fields, now=None):
    """Append one line. Returns the line as written."""
    path = _path(run_dir)
    last = _last_line(path)
    seq = 1
    if last:
        try:
            seq = int(json.loads(last).get("seq", 0)) + 1
        except ValueError:
            seq = sum(1 for line in path.read_bytes().splitlines() if line.strip()) + 1
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now if now is not None else time.time()))
    line = {"seq": seq, "at": stamp, **fields, "prev": hashlib.sha256(last).hexdigest() if last else GENESIS}
    data = json.dumps(line, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)  # append only: earlier lines are never rewritten
    try:
        os.write(fd, data)
    finally:
        os.close(fd)
    return line


def record(run_dir, instrument, paper_version, instrument_version, result, now=None):
    """Record one finished measurement. Never raises: the ledger must not lose a measurement it fails to note."""
    try:
        return append(run_dir, entry_for(instrument, paper_version, instrument_version, result), now)
    except OSError:
        return None


def read(run_dir):
    """Every line, oldest first (a line that is not JSON is skipped; verify reports it)."""
    path = _path(run_dir)
    if not path.exists():
        return []
    out = []
    for raw in path.read_bytes().splitlines():
        if raw.strip():
            try:
                out.append(json.loads(raw))
            except ValueError:
                continue
    return out


def verify(run_dir):
    """(intact, seq of the first broken line or None): each line's `prev` must be the hash of the line before it."""
    path = _path(run_dir)
    if not path.exists():
        return True, None
    previous = None
    for number, raw in enumerate((line for line in path.read_bytes().splitlines() if line.strip()), 1):
        try:
            entry = json.loads(raw)
        except ValueError:
            return False, number
        expected = hashlib.sha256(previous).hexdigest() if previous is not None else GENESIS
        if entry.get("prev") != expected:
            return False, entry.get("seq", number)
        previous = raw
    return True, None


def latest(run_dir):
    """{paper_version: {check: the latest line for it}}: where each version of the paper stands."""
    out = {}
    for entry in read(run_dir):
        out.setdefault(entry.get("paper_version", ""), {})[entry.get("check", "")] = entry
    return out
