"""Measure a finished paper.

  python -m prove.lab <run_dir> [--only ai_signal,overlap,novelty,review,template] [--venue iclr2025]

Writes <run_dir>/lab_report.json after every instrument, so a stop half-way keeps what was measured.
An instrument that fails is recorded as failed; it never counts as a good score.
"""
import argparse
import json
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .. import log
from ..llm import LLMError
from . import load, paper_files, save, version_of
from .ai_signal import LabError

NAMES = ("ai_signal", "overlap", "novelty", "review", "template", "language")


def cited_titles(run_dir, tex):
    """Titles of the references the text really cites."""
    keys = {k.strip() for group in re.findall(r"\\[a-zA-Z]*cite[a-zA-Z]*\*?(?:\[[^\]]*\])*\{([^}]*)\}", tex) for k in group.split(",")}
    for bib in (Path(run_dir) / "latex_writeup" / "references.bib", Path(run_dir) / "references.bib"):
        if bib.exists():
            entries = re.split(r"\n\s*@", "\n" + bib.read_text(encoding="utf-8", errors="replace"))
            out = []
            for entry in entries:
                key = re.match(r"\w+\{\s*([^,\s]+)", entry.lstrip("@"))
                title = re.search(r"(?<!\w)title\s*=\s*[{\"](.+?)[}\"]\s*,?\s*(?:\n|$)", entry, re.I | re.S)
                if key and title and key.group(1) in keys:
                    out.append(" ".join(re.sub(r"[{}\\]", "", title.group(1)).split()))
            return out
    return []


OWN_FILE = "own_versions.json"


def own_versions(run_dir):
    """Titles of the author's earlier versions of this paper (a preprint under another title), from <run>/own_versions.json."""
    path = Path(run_dir) / OWN_FILE
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return []
    return [str(t).strip() for t in data.get("titles", []) if str(t).strip()][:10]


def set_own_versions(run_dir, titles):
    clean = [" ".join(str(t).split()) for t in titles if str(t).strip()][:10]
    (Path(run_dir) / OWN_FILE).write_text(json.dumps({"titles": clean}, indent=2, ensure_ascii=False), encoding="utf-8")
    return clean


def _instrument(name):
    """The instrument's module, imported only when it runs, so one missing dependency (torch for the detectors)
    fails that instrument alone."""
    import importlib

    return importlib.import_module("prove.formatting.check" if name == "template" else f"prove.lab.{name}")


SEARCHES = ("overlap", "novelty")


def run(run_dir, only=NAMES, venue=None):
    tex, title = paper_files(run_dir)
    own = own_versions(run_dir)
    version, cited = version_of(tex), cited_titles(run_dir, tex)

    def review():
        venue_review = _instrument("venue_review")
        return venue_review.measure_reusing(run_dir, tex, venue_review.form_of_venue(venue))

    steps = {
        "ai_signal": lambda: _instrument("ai_signal").measure(tex),
        "overlap": lambda: _instrument("overlap").measure(tex, title, cited, own=own),
        "novelty": lambda: _instrument("novelty").measure(tex, title, cited, own=own),
        "review": review,
        "template": lambda: _instrument("template").measure(run_dir, venue),
        "language": lambda: _instrument("language").measure(tex),
    }
    saving = threading.Lock()

    def measure(names):
        for name in names:
            started = time.time()
            log(f"Measuring: {name}")
            try:
                result = {"ok": True, **steps[name]()}
            except (LabError, LLMError) as exc:  # a busy quota included: recorded as not measured, never as a score
                result = {"ok": False, "error": str(exc)[:400]}
                log(f"   ! {exc}")
            except ImportError as exc:
                result = {"ok": False, "error": f"Not installed: {exc.name or exc}. Install the requirements to use this measurement."}
                log(f"   ! {name} needs {exc.name or exc}")
            except Exception as exc:  # noqa: BLE001 - one broken instrument must not lose the others' results
                result = {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:360]}"}
                log(f"   ! {name} failed: {type(exc).__name__}: {exc}")
            with saving:
                save(run_dir, name, version, {"at": int(time.time()), "seconds": round(time.time() - started), **result})

    # The literature searches share Semantic Scholar's one request a second, so they run one after the other; the rest
    # (detector, review, venue rules, language) run alongside them: the whole check takes as long as the slower group.
    searching = [n for n in only if n in SEARCHES]
    with ThreadPoolExecutor(max_workers=2) as pool:
        for job in [pool.submit(measure, searching), pool.submit(measure, [n for n in only if n not in SEARCHES])]:
            job.result()
    return load(run_dir)


def main():
    parser = argparse.ArgumentParser(prog="python -m prove.lab")
    parser.add_argument("run_dir")
    parser.add_argument("--only", default=",".join(NAMES))
    parser.add_argument("--venue")
    args = parser.parse_args()
    only = [n for n in args.only.split(",") if n]
    if set(only) - set(NAMES):
        parser.error(f"--only takes {', '.join(NAMES)}")
    report = run(args.run_dir, only, args.venue)
    failed = [n for n in only if not report[n]["ok"]]
    log("Done" + (f"; could not measure {', '.join(failed)}" if failed else ""))
    return 1 if len(failed) == len(only) else 0


if __name__ == "__main__":
    sys.exit(main())
