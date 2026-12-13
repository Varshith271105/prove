"""Counts tokens spent on live model calls and tokens saved by reusing earlier answers.

The totals live in the run folder, so a resumed attempt carries on from the last one.
"""
import json
import os
import threading
import time
from pathlib import Path


class Ledger:
    def __init__(self, path):
        self.path = Path(path)
        self.lock = threading.Lock()
        try:
            self.totals = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.totals = {}
        for key in ("live_tokens", "reused_tokens", "live_calls", "reused_calls"):
            self.totals.setdefault(key, 0)
        self.totals.setdefault("by_model", {})

    def record(self, kind, tokens, model=None):
        """kind is "live" (a model was asked) or "cached" (an earlier answer was reused)."""
        name = "live" if kind == "live" else "reused"
        with self.lock:
            self.totals[f"{name}_tokens"] += int(tokens)
            self.totals[f"{name}_calls"] += 1
            if model and kind == "live":
                self.totals["by_model"][model] = self.totals["by_model"].get(model, 0) + int(tokens)
            self._save()

    def _save(self):
        temp = self.path.with_suffix(".tmp")
        try:
            temp.write_text(json.dumps(self.totals, indent=1), encoding="utf-8")
            for attempt in range(10):  # Windows refuses while a reader has the file open
                try:
                    os.replace(temp, self.path)
                    return
                except PermissionError:
                    time.sleep(0.05 * (attempt + 1))
        except OSError:
            pass  # a lost count must never stop a paper
