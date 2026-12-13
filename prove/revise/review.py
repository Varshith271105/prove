"""Review mode: an agent's gated change becomes a proposal the author approves or rejects, edit by edit.

On autopilot (the default, and always for the submission-ready loop) a change that passes every gate is kept at once,
as before. In review mode the same gates run, but the change is stored as a proposal instead of being published:

  <run>/proposals.json        the proposals, each a list of edits (exact text before -> after) with a status
  <run>/decision_record.json  who decided what and when: the author or the autopilot, and the version it produced
  <run>/revise_settings.json  {"mode": "autopilot" | "review"}

Approved edits are placed in the paper as it is now, then land through the same gates (compile, page limit, AI signal)
and become a numbered version, so they can be restored and undone like any other. An edit whose text is no longer in
the paper (the author edited it since, or another approved edit overlapped it) is marked as a conflict, not forced in.
"""
import difflib
import re
import time
import uuid

from . import ReviseError, read_json, snapshot, _write_json

PROPOSALS = "proposals.json"
RECORD = "decision_record.json"
SETTINGS = "revise_settings.json"
MODES = ("autopilot", "review")
WHO = ("author", "autopilot")
MAX_RECORD = 500
MAX_PROPOSALS = 200
_TOKEN = re.compile(r"\s+|[^\s]+")


# --- settings ---------------------------------------------------------------

def mode(base):
    value = (read_json(base / SETTINGS, {}) or {}).get("mode")
    return value if value in MODES else "autopilot"


def set_mode(base, value):
    if value not in MODES:
        raise ReviseError(f"Choose a revision mode: {' or '.join(MODES)}.")
    settings = read_json(base / SETTINGS, {}) or {}
    settings["mode"] = value
    _write_json(base / SETTINGS, settings)
    return value


# --- diffs ------------------------------------------------------------------

def word_diff(before, after):
    """[[op, text]] with op "=" (same), "-" (removed) or "+" (added), word by word; whitespace stays with its words."""
    a, b = _TOKEN.findall(before), _TOKEN.findall(after)
    out = []

    def add(op, text):
        if not text:
            return
        if out and out[-1][0] == op:
            out[-1][1] += text
        else:
            out.append([op, text])

    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "equal":
            add("=", "".join(a[i1:i2]))
        else:
            add("-", "".join(a[i1:i2]))
            add("+", "".join(b[j1:j2]))
    return out


def _section_at(tex, offset):
    """The title of the \\section (or subsection) a position falls in, or "Front matter"."""
    found = "Front matter"
    for match in re.finditer(r"\\(?:sub)*section\*?\{([^{}]*)\}", tex[:offset]):
        found = match.group(1).strip() or found
    return found


def _unique(tex, text):
    first = tex.find(text)
    return first >= 0 and tex.find(text, first + 1) < 0


def hunks(old, new):
    """The changes from `old` to `new` as edits that can each be placed on their own: whole changed lines, widened by
    neighbouring lines until the text before is found exactly once in `old`. Overlapping edits are merged."""
    a, b = old.splitlines(keepends=True), new.splitlines(keepends=True)
    spans = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        while True:
            before = "".join(a[i1:i2])
            if before.strip() and _unique(old, before):
                break
            if i1 > 0 and j1 > 0:  # widen upwards; the line above is unchanged, so it is the same on both sides
                i1, j1 = i1 - 1, j1 - 1
            elif i2 < len(a) and j2 < len(b):
                i2, j2 = i2 + 1, j2 + 1
            else:
                break
        if spans and i1 <= spans[-1][1]:  # touches the previous edit: one edit
            p1, _, q1, _ = spans[-1]
            spans[-1] = (p1, max(i2, spans[-1][1]), q1, max(j2, spans[-1][3]))
        else:
            spans.append((i1, i2, j1, j2))
    edits = []
    offsets = [0]
    for line in a:
        offsets.append(offsets[-1] + len(line))
    for i1, i2, j1, j2 in spans:
        before, after = "".join(a[i1:i2]), "".join(b[j1:j2])
        if before == after:
            continue
        edits.append({"before": before, "after": after, "section": _section_at(old, offsets[i1])})
    return edits


def place(tex, edits):
    """Apply edits to `tex`, each only where its text before is found exactly once. Returns (tex, placed, conflicts)."""
    placed, conflicts = [], []
    for edit in edits:
        before = edit["before"]
        if not before or not _unique(tex, before):
            conflicts.append(edit)
            continue
        tex = tex.replace(before, edit["after"], 1)
        placed.append(edit)
    return tex, placed, conflicts


# --- storage ----------------------------------------------------------------

def proposals(base):
    return read_json(base / PROPOSALS, []) or []


def _save(base, items):
    _write_json(base / PROPOSALS, items[-MAX_PROPOSALS:])


def record_of(base):
    return read_json(base / RECORD, []) or []


def record(base, who, action, summary, **extra):
    """Add one decision to the record: who decided (the author or the autopilot), what, and when."""
    if who not in WHO:
        raise ReviseError("A decision is made by the author or the autopilot.")
    items = record_of(base)
    entry = {"id": uuid.uuid4().hex[:12], "at": int(time.time()), "who": who, "action": action, "summary": str(summary)[:600],
             **{k: v for k, v in extra.items() if v is not None}}
    items.append(entry)
    _write_json(base / RECORD, items[-MAX_RECORD:])
    return entry


def store(paper, old, new, ref=None, **meta):
    """Save the change from `old` to `new` as a proposal (nothing in the paper changes). Returns it, or None if empty."""
    edits = hunks(old, new)
    if not edits:
        return None
    pid = uuid.uuid4().hex[:10]
    for number, edit in enumerate(edits):
        edit.update(id=f"{pid}-{number}", status="pending", diff=word_diff(edit["before"], edit["after"]))
    item = {"id": pid, "at": int(time.time()), "status": "open", "base_version": _version(old), "ref": ref,
            "label": meta.get("label") or "Proposed change", "agent": meta.get("agent") or "", "mode": meta.get("mode") or "",
            "points": meta.get("points") or [], "summary": meta.get("summary") or "", "edits": edits}
    items = proposals(paper.base)
    items.append(item)
    _save(paper.base, items)
    return item


def update(base, pid, **fields):
    items = proposals(base)
    for item in items:
        if item["id"] == pid:
            item.update({k: v for k, v in fields.items() if v is not None})
            _save(base, items)
            return item
    return None


def _version(tex):
    from ..lab import version_of

    return version_of(tex)


def _close_if_done(item):
    if all(e["status"] != "pending" for e in item["edits"]):
        item["status"] = "closed"


# --- deciding ---------------------------------------------------------------

def parse_decisions(raw):
    """{edit id: "approve" | "reject"} from untrusted input; anything else raises ReviseError."""
    if not isinstance(raw, dict) or not raw:
        raise ReviseError("Say which edits to approve or reject.")
    if len(raw) > 500:
        raise ReviseError("Decide at most 500 edits at once.")
    out = {}
    for key, value in raw.items():
        if not isinstance(key, str) or not re.fullmatch(r"[0-9a-f]{10}-\d{1,4}", key):
            raise ReviseError("Unknown edit.")
        if value not in ("approve", "reject"):
            raise ReviseError('Each edit is "approve" or "reject".')
        out[key] = value
    return out


def decide(paper, decisions, who="author", lander=None):
    """Apply the author's decisions. Approved edits of each proposal land together through the shared gates and make a
    new version; rejected edits are recorded and leave the paper alone. Returns a summary per proposal."""
    from .orchestrator import land

    decisions = parse_decisions(decisions)
    lander = lander or land
    items = proposals(paper.base)
    known = {e["id"]: (item, e) for item in items for e in item["edits"]}
    unknown = [k for k in decisions if k not in known]
    if unknown:
        raise ReviseError("Some of those edits do not exist (they may have been decided already).")
    if any(known[k][1]["status"] != "pending" for k in decisions):
        raise ReviseError("Some of those edits were already decided.")
    results = []
    for item in items:
        mine = [e for e in item["edits"] if e["id"] in decisions]
        if not mine:
            continue
        approved = [e for e in mine if decisions[e["id"]] == "approve"]
        rejected = [e for e in mine if decisions[e["id"]] == "reject"]
        result = {"proposal": item["id"], "approved": [], "rejected": [e["id"] for e in rejected], "conflicts": [],
                  "problem": None, "version_n": None}
        for edit in rejected:
            edit["status"] = "rejected"
        if rejected:
            record(paper.base, who, "rejected", f"{item['label']}: rejected {len(rejected)} edit(s)", proposal=item["id"],
                   edits=[e["id"] for e in rejected], sections=sorted({e["section"] for e in rejected}))
        if approved:
            old = paper.tex()
            new, placed, conflicts = place(old, approved)
            for edit in conflicts:
                edit["status"] = "conflict"
                edit["why"] = "The text it changes is no longer in the paper exactly once."
            result["conflicts"] = [e["id"] for e in conflicts]
            if placed:
                problem = lander(paper, new, item.get("ref") if item.get("ref") else None)
                if problem:
                    for edit in placed:
                        edit["status"] = "failed"
                        edit["why"] = problem
                    result["problem"] = problem
                    record(paper.base, who, "approved_refused", f"{item['label']}: approved, but the gates refused it: {problem}",
                           proposal=item["id"], edits=[e["id"] for e in placed])
                else:
                    snap = snapshot(paper, f"Approved by you: {item['label']}"[:200], by="author",
                                    note="; ".join(item.get("points") or [])[:600])
                    for edit in placed:
                        edit["status"] = "approved"
                    result["approved"] = [e["id"] for e in placed]
                    result["version_n"] = snap["n"]
                    record(paper.base, who, "approved", f"{item['label']}: approved {len(placed)} edit(s)", proposal=item["id"],
                           edits=[e["id"] for e in placed], sections=sorted({e["section"] for e in placed}), version_n=snap["n"])
        _close_if_done(item)
        _save(paper.base, items)  # after each proposal, so a failure later keeps what was already decided
        results.append(result)
    return results


def sign_off(paper, note=""):
    """The author's final approval of the paper as it is now. Refused while proposals still wait for a decision."""
    waiting = sum(1 for item in proposals(paper.base) for e in item["edits"] if e["status"] == "pending")
    if waiting:
        raise ReviseError(f"{waiting} proposed edit(s) still wait for your decision. Approve or reject them first.")
    item = snapshot(paper, "Approved for submission by you", by="author", note=str(note)[:600])
    return record(paper.base, "author", "signed_off", "Approved this version for submission" + (f": {note}" if note else ""),
                  version_n=item["n"], version=item["version"])


def status(paper):
    items = proposals(paper.base)
    pending = sum(1 for item in items for e in item["edits"] if e["status"] == "pending")
    entries = record_of(paper.base)
    signed = next((e for e in reversed(entries) if e["action"] == "signed_off"), None)
    current = signed is not None and signed.get("version") == paper.version()
    open_items = [item for item in items if item["status"] == "open"]
    closed = [item for item in items if item["status"] != "open"][-20:]
    for item in open_items + closed:  # the author sees what a change would cite, not the raw record
        ref = item.pop("ref", None)
        if ref:
            from .sources import describe

            try:
                item["reference"] = describe(ref)
            except (KeyError, IndexError, TypeError):
                item["reference"] = str(ref.get("title", ""))[:300] if isinstance(ref, dict) else ""
    return {"mode": mode(paper.base), "pending": pending, "proposals": open_items, "closed": closed,
            "record": entries[-100:], "signed_off": signed if current else None}
