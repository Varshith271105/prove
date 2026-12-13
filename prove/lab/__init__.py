"""The measurement lab: what a paper scores today, with evidence, and what could not be measured.

Four independent instruments, none of which changes the paper:
  ai_signal     how machine-like the prose looks to open detectors, against real human papers
  overlap       text shared word for word (or nearly) with published papers
  novelty       the closest published work and how this paper differs
  venue_review  a review on the venue's own form
Each result carries the hash of the text it measured, so a score never outlives the version it belongs to.
"""
import hashlib
import json
import time
from pathlib import Path

from .. import ROOT

MODELS = ROOT / ".cache" / "models"
REPORT = "lab_report.json"
# safetensors only: the pickle formats can run code when loaded
MODEL_FILES = {"allow_patterns": ["*.json", "*.txt", "*.model", "model.safetensors"], "ignore_patterns": ["onnx/*", "openvino/*", "1_Pooling/*"]}


# Raise an instrument's number when what it measures changes, so results of the older instrument count as out of date
# and are measured again, instead of being compared with new ones (a gate comparing them would compare two scales).
INSTRUMENTS = {
    "ai_signal": 3,   # 2: the writing-habits profile votes too; 3: one combined detector, an uncertain band (Dec 2026)
    "overlap": 3,     # 3: whole-paper paraphrase check (claim search, full-text alignment), "same idea", basis per verdict
    "novelty": 1,
    "review": 5,      # follows venue_review.VERSION; 5: anchored rubric, evidence checks, calibrated chance of acceptance
    "template": 2,    # 2: columns, font size, line numbers, content kept, float placement, section order
    "language": 1,
}


def version_of(tex: str) -> str:
    return hashlib.sha256(tex.encode("utf-8")).hexdigest()[:16]


def paper_files(run_dir):
    """(tex text, title) of the paper a run folder currently holds."""
    from .prose import title_of

    run_dir = Path(run_dir)
    for candidate in (run_dir / "final_paper.tex", run_dir / "main.tex"):
        if candidate.exists():
            tex = candidate.read_text(encoding="utf-8", errors="replace")
            return tex, title_of(tex)
    raise FileNotFoundError("This folder has no finished paper.")


def load(run_dir):
    """The report; a result from an older instrument keeps its numbers but not its claim to the current text."""
    path = Path(run_dir) / REPORT
    report = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    for name, item in report.items():
        if isinstance(item, dict) and name in INSTRUMENTS and item.get("instrument", 1) < INSTRUMENTS[name] and item.get("version"):
            item["measured_version"] = item["version"]
            item["version"] = "older-instrument"
    return report


def save(run_dir, name, version, result):
    """Merge one instrument's result. A result for an older version is kept but marked by its own hash."""
    report = load(run_dir)
    for item in report.values():  # load() hid the text version of older results; keep the file as it was measured
        if isinstance(item, dict) and item.get("version") == "older-instrument":
            item["version"] = item.pop("measured_version", "")
    report[name] = {"version": version, "instrument": INSTRUMENTS.get(name, 1), **result}
    path = Path(run_dir) / REPORT
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(report, indent=1), encoding="utf-8")
    for attempt in range(8):
        try:
            temp.replace(path)
            break
        except PermissionError:  # a virus scanner or a reader can hold the file for a moment on Windows
            if attempt == 7:
                raise
            time.sleep(0.25 * 2 ** attempt)
    from ..ledger import record  # the validation ledger (prove/ledger.py): append-only, never raises

    record(run_dir, name, version, report[name]["instrument"], report[name])
    return report
