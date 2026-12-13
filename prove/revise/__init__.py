"""Revising a finished paper safely: every change is a numbered version that can be restored.

A paper lives in one of two layouts:
  a Prove run     latex_writeup/final_refined_paper.tex is compiled; final_paper.tex/.pdf are what the app shows
  a plain folder  main.tex is compiled in place to main.pdf
Versions are kept in <run>/versions/<n>/ with the LaTeX, the PDF and the scores measured on that text.
"""
import json
import re
import shutil
import time
from pathlib import Path

from .. import latex
from ..lab import REPORT, version_of

INDEX = "index.json"
CANDIDATE = "revise_candidate"
BIB = "references.bib"


class ReviseError(Exception):
    pass


def _write_json(path, data):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    for attempt in range(8):
        try:
            temp.replace(path)
            return
        except PermissionError:  # a reader can hold the file for a moment on Windows
            if attempt == 7:
                raise
            time.sleep(0.25 * 2 ** attempt)


def read_json(path, default=None):
    path = Path(path)
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return default


class Paper:
    def __init__(self, run_dir):
        self.base = Path(run_dir)
        refined = self.base / "latex_writeup" / "final_refined_paper.tex"
        if refined.exists():
            self.source = refined
            self.tex_path, self.pdf_path = self.base / "final_paper.tex", self.base / "final_paper.pdf"
        elif (self.base / "main.tex").exists():
            self.source = self.tex_path = self.base / "main.tex"
            self.pdf_path = self.base / "main.pdf"
        else:
            raise ReviseError("This folder has no finished paper.")
        if not self.pdf_path.exists():
            raise ReviseError("The paper has no PDF yet.")

    def tex(self):
        return self.tex_path.read_text(encoding="utf-8", errors="replace")

    def version(self):
        return version_of(self.tex())

    def notes(self):
        """The author's own notes, the only source new facts may come from."""
        folder = self.base / "raw_materials"
        if not folder.exists():
            return ""
        return "\n\n".join(p.read_text(encoding="utf-8", errors="replace") for p in sorted(folder.glob("*.md")))

    def guidelines(self):
        for path in (self.source.parent / "guidelines.md", self.base / "guidelines.md"):
            if path.exists():
                return path.read_text(encoding="utf-8", errors="replace")
        return ""

    def page_limit(self):
        from ..pipeline import guideline_page_limit

        return guideline_page_limit(self.guidelines()) or None

    def pages(self, pdf=None):
        """Main-text pages: up to and including the page where the references start."""
        return latex.page_counts(pdf or self.pdf_path)[1]

    def bib_path(self):
        """The .bib file the paper reads, or None (a hand-written thebibliography, say)."""
        match = re.search(r"\\bibliography\{([^},]+)", self.tex())
        path = self.source.parent / (match.group(1).strip().removesuffix(".bib") + ".bib") if match else None
        return path if path and path.exists() else None

    def bib(self):
        path = self.bib_path()
        return path.read_text(encoding="utf-8", errors="replace") if path else ""

    def compile(self, tex):
        """Compile `tex` beside the paper without touching it. Returns (pdf path, None) or (None, error)."""
        (self.source.parent / f"{CANDIDATE}.tex").write_text(tex, encoding="utf-8")
        pdf, errors = latex.compile_tex(self.source.parent, CANDIDATE)
        return (pdf, None) if pdf else (None, (errors or "the paper did not compile").splitlines()[0])

    def tidy(self):
        """Remove the trial compile's files, so they do not end up in the LaTeX download."""
        for path in self.source.parent.glob(f"{CANDIDATE}.*"):
            path.unlink(missing_ok=True)

    def publish(self, tex, pdf):
        """Make a compiled text the paper."""
        if self.source != self.tex_path:
            self.source.write_text(tex, encoding="utf-8")
        self.tex_path.write_text(tex, encoding="utf-8")
        if Path(pdf) != self.pdf_path:
            shutil.copy(pdf, self.pdf_path)
        shutil.rmtree(self.base / "pages", ignore_errors=True)
        (self.base / "latex.zip").unlink(missing_ok=True)


# --- versions -------------------------------------------------------------

def _folder(paper):
    return paper.base / "versions"


def versions(paper):
    return read_json(_folder(paper) / INDEX, [])


def _summary(report, version):
    """The headline of each score measured on exactly this text."""
    out = {}
    ai, ov, nv, rv = (report.get(k) for k in ("ai_signal", "overlap", "novelty", "review"))
    if ai and ai.get("ok") and ai.get("version") == version:
        out["ai_flagged"] = ai.get("flagged_share")
    if ov and ov.get("ok") and ov.get("version") == version:
        out["overlap"] = ov.get("score")
    if nv and nv.get("ok") and nv.get("version") == version:
        out["close_uncited"] = sum(1 for w in nv.get("works", []) if not w.get("cited") and w.get("threat") in ("high", "medium"))
    if rv and rv.get("ok") and rv.get("version") == version:
        out["major_weaknesses"] = sum(1 for w in rv.get("weaknesses", []) if w.get("severity") == "major")
    return out


def snapshot(paper, label, by="author", note=""):
    """Save the paper as it is now. Saving the same text twice returns the existing version."""
    folder = _folder(paper)
    folder.mkdir(exist_ok=True)
    index = versions(paper)
    tex, version = paper.tex(), paper.version()
    report = read_json(paper.base / REPORT, {})
    for item in index:
        if item["version"] == version:
            return record_scores(paper)
    n = max([i["n"] for i in index] + [-1]) + 1
    target = folder / str(n)
    target.mkdir()
    (target / "paper.tex").write_text(tex, encoding="utf-8")
    shutil.copy(paper.pdf_path, target / "paper.pdf")
    if paper.bib_path():
        shutil.copy(paper.bib_path(), target / BIB)
    if report:
        _write_json(target / REPORT, report)
    item = {"n": n, "at": int(time.time()), "label": label[:200], "by": by, "note": note[:600], "version": version,
            "words": len(re.findall(r"[A-Za-z]{2,}", tex.split("\\begin{document}")[-1])),
            "pages": paper.pages(), "scores": _summary(report, version)}
    index.append(item)
    _write_json(folder / INDEX, index)
    return item


def record_scores(paper):
    """Copy freshly measured scores into the version they belong to."""
    version = paper.version()
    index = versions(paper)
    for item in index:
        if item["version"] == version:
            report = read_json(paper.base / REPORT, {})
            if report:
                _write_json(_folder(paper) / str(item["n"]) / REPORT, report)
            item["scores"] = _summary(report, version)
            _write_json(_folder(paper) / INDEX, index)
            return item
    return None


def restore(paper, n):
    """Make version n the paper again. The text it replaces is saved first, so a restore can be undone."""
    target = _folder(paper) / str(int(n))
    if not (target / "paper.tex").exists():
        raise ReviseError("There is no such version.")
    snapshot(paper, "Before restoring an earlier version", by="author")
    tex = (target / "paper.tex").read_text(encoding="utf-8")
    paper.publish(tex, target / "paper.pdf")
    if (target / BIB).exists() and paper.bib_path():
        shutil.copy(target / BIB, paper.bib_path())
    saved = read_json(target / REPORT)
    if saved is not None:  # its scores come back with it; each still names the text it measured
        _write_json(paper.base / REPORT, saved)
    return {"n": int(n), "version": paper.version()}
