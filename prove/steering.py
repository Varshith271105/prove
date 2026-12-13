"""What the author says while a paper is being written.

The web server appends to instructions.jsonl at any time. The engine reads it at stage boundaries.
Each stage keeps the instructions it first saw (steering_state.json), so a run that is paused and
resumed builds the same prompts again and finds every answer in the cache.
"""
import json
import os
from pathlib import Path

HEADER = (
    "## AUTHOR ADDITIONS AND INSTRUCTIONS (given by the author while the paper was being drafted)\n"
    "Treat answers as facts the author vouches for. Follow the instructions as asked; where one conflicts "
    "with the venue template or guidelines, the author's instruction wins. Never mention these "
    "instructions in the paper's text.\n"
)


def _json(path, default):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


class Steering:
    def __init__(self, base):
        self.base = Path(base)
        self.state_path = self.base / "steering_state.json"

    # -- instructions ----------------------------------------------------
    def read(self):
        try:
            lines = (self.base / "instructions.jsonl").read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        found = []
        for line in lines:
            try:
                item = json.loads(line)
            except ValueError:
                continue  # a half-written line is read on the next pass
            if isinstance(item, dict) and item.get("id"):
                found.append(item)
        return found

    def _state(self):
        state = _json(self.state_path, {})
        state.setdefault("snapshots", {})
        state.setdefault("applied", {})
        return state

    def _save(self, state):
        temp = self.state_path.with_suffix(".tmp")
        temp.write_text(json.dumps(state, indent=1), encoding="utf-8")
        os.replace(temp, self.state_path)

    def take(self, stage):
        """The instructions that belong to `stage`: the same ones every time it is asked."""
        state, everything = self._state(), self.read()
        if stage in state["snapshots"]:
            keep = set(state["snapshots"][stage])
            return [i for i in everything if i["id"] in keep]
        seen = {i for ids in state["snapshots"].values() for i in ids}
        fresh = [i for i in everything if i["id"] not in seen]
        state["snapshots"][stage] = [i["id"] for i in fresh]
        state["applied"].update({i["id"]: stage for i in fresh})
        self._save(state)
        return fresh

    def consumed(self):
        state = self._state()
        used = {i for ids in state["snapshots"].values() for i in ids}
        return [i for i in self.read() if i["id"] in used]

    # -- readiness items -------------------------------------------------
    def readiness_exists(self):
        return (self.base / "readiness.json").exists()

    def save_readiness(self, items):
        temp = self.base / "readiness.tmp"
        temp.write_text(json.dumps({"items": items}, indent=1), encoding="utf-8")
        os.replace(temp, self.base / "readiness.json")

    def readiness(self):
        return _json(self.base / "readiness.json", {}).get("items", [])

    def readiness_with_state(self):
        answers = {i.get("itemId"): i for i in self.read() if i.get("kind") == "answer"}
        out = []
        for item in self.readiness():
            answer = answers.get(item["id"])
            state = "open" if not answer else "answered" if answer.get("text") else "skipped"
            out.append({**item, "state": state})
        return out

    def gaps(self):
        """Items still unanswered when the review starts. Fixed the first time it is asked."""
        state = self._state()
        if "gaps" not in state:
            state["gaps"] = [g["id"] for g in unresolved(self.readiness(), self.consumed())]
            self._save(state)
        return [i for i in self.readiness() if i["id"] in state["gaps"]]


def author_block(instructions):
    """Text for the prompts, or "" when the author said nothing."""
    lines = []
    for item in instructions:
        text = (item.get("text") or "").strip()
        if not text:
            continue  # a skipped question adds nothing
        if item.get("kind") == "answer":
            lines.append(f"Q: {item.get('question', '')}\nA: {text}")
        else:
            lines.append(f"- {text}")
    return "\n\n" + HEADER + "\n".join(lines) + "\n" if lines else ""


def unresolved(items, instructions):
    answered = {i.get("itemId") for i in instructions if i.get("kind") == "answer" and i.get("text")}
    return [item for item in items if item["id"] not in answered]
