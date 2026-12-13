"""Make a paper submission-ready: revise in rounds until it meets the targets, stops improving, or the budget is spent.

  python -m prove.revise <run_dir> ready [--rounds 3]

One round is one ordinary revise run (orchestrator.run: every change still passes every gate). Between rounds only the
free instruments are measured again (the AI signal and the desk check run locally; text overlap uses free public
searches); the review, which costs several model calls, is measured once, at the end.

Targets, all measured, none judged by a model:
  desk check     no blockers
  copied text    no sentence that matches published text word for word
  AI signal      no more of the text flagged than in human papers (their share on held-out papers, plus 5 points)
  review         no major point that better writing could answer (points needing new experiments are the author's)

Stop rules, in order: every target met; a round kept no change; the targets did not improve on the round before;
the token budget for the whole loop is spent; the round limit. Each round's scores go on the scoreboard
(ready.json), so the author sees what each round bought.
"""
import time

from .. import log
from ..lab import load as load_report
from ..llm import LLMBusy, LLMError, get_router
from ..scholar import Scholar
from . import Paper, read_json, _write_json

READY = "ready.json"
LOOP_BUDGET = 1_500_000  # live model tokens for the whole loop


SOURCE = {"desk": "template", "copied": "overlap", "similarity": "overlap", "ai": "ai_signal", "review": "review"}


def readiness(report, kinds=None, version=None):
    """The targets and where the paper stands on each. With `version`, a target measured on another version of the
    text (or by an older instrument) says so and does not count as met."""
    kinds = kinds or {}
    out = []

    def target(key, label, value, goal, met, why=""):
        stale = bool(version) and (report.get(SOURCE[key]) or {}).get("version") != version
        out.append({"id": key, "label": label, "value": value, "target": goal, "met": met and not stale, "why": why,
                    **({"stale": True} if stale else {})})

    desk = report.get("template") or {}
    if desk.get("ok") and desk.get("venue"):
        target("desk", "Desk-check blockers", desk.get("blockers", 0), 0, desk.get("blockers", 0) == 0)
    overlap = report.get("overlap") or {}
    if overlap.get("ok"):
        if overlap.get("sources") is not None:
            serious = [v for v in overlap["sources"] if v["verdict"] != "one sentence"]
            target("copied", "Sources with copied or paraphrased passages", len(serious), 0, not serious and not overlap.get("inconclusive"),
                   "most lookups were refused, so this is not shown to be clean: measure again later" if overlap.get("inconclusive") else
                   "a journal's check judges sources and the overall share; a short technical phrase shared with other papers is not plagiarism")
        else:  # a measurement from before verdicts per source: long copied runs only
            long_runs = [m for m in overlap.get("matches", []) if m["words"] >= 12]
            target("copied", "Passages copied word for word (12 words or more)", len(long_runs), 0, not long_runs)
        similarity = next((c for c in (report.get("template") or {}).get("checks", []) if c["id"] == "similarity"), None)
        if similarity and similarity["status"] != "unknown":
            target("similarity", "Overall similarity within the venue's limit", overlap.get("score", 0), similarity.get("detail", ""),
                   similarity["status"] == "pass")
    ai = report.get("ai_signal") or {}
    if ai.get("ok"):
        line = max(10, int((ai.get("baseline") or {}).get("human") or 0) + 5)
        target("ai", "Share of text flagged as AI (%)", ai.get("flagged_share", 0), line, ai.get("flagged_share", 0) <= line,
               "human papers have some passages flagged too; this is their level plus 5 points")
    review = report.get("review") or {}
    if review.get("ok"):
        from .policy import heuristic_kind

        writing = [w for w in review.get("weaknesses", []) if w.get("severity") == "major"
                   and (kinds.get(w["point"]) or heuristic_kind(w["point"])) != "evidence"]
        target("review", "Major review points better writing could answer", len(writing), 0, not writing)
    return out


def _progress(targets):
    """One number to compare rounds by: targets met, then how far the unmet ones are from their goal."""
    met = sum(t["met"] for t in targets)
    gap = sum(max(0, float(t["value"]) - float(t["target"])) for t in targets if not t["met"])
    return met, -gap


def run(run_dir, max_rounds=3, router=None, scholar=None, budget=LOOP_BUDGET):
    from . import orchestrator

    paper = Paper(run_dir)
    router, scholar = router or get_router(), scholar or Scholar()
    record = {"started": int(time.time()), "rounds": [], "stopped": "", "max_rounds": max_rounds}
    save = lambda: _write_json(paper.base / READY, record)  # noqa: E731
    spent_before = getattr(router, "live_tokens", 0)
    previous = None
    try:
        for number in range(1, max_rounds + 1):
            log(f"Round {number} of at most {max_rounds}")
            state = orchestrator.run(paper.base, router=router, scholar=scholar, review_after=False,
                                     review_mode=False)  # the loop always runs on autopilot
            orchestrator.measure(paper, [n for n in ("ai_signal", "template") if not _fresh(paper, n)])
            targets = readiness(load_report(paper.base), state.get("kinds"))
            spent = getattr(router, "live_tokens", 0) - spent_before
            record["rounds"].append({"round": number, "kept": state.get("kept_this_run", 0), "targets": targets,
                                     "tokens": spent, "version": paper.version(), "at": int(time.time())})
            save()
            now = _progress(targets)
            if targets and all(t["met"] for t in targets):
                record["stopped"] = "Every target is met."
                break
            if not state.get("kept_this_run"):
                record["stopped"] = ("This round kept no change: what is left needs you (see What only you can do), "
                                     "or the agents' gates refused every attempt.")
                break
            if previous is not None and now <= previous:
                record["stopped"] = "The targets did not improve on the round before; more rounds would spend tokens for nothing."
                break
            if spent > budget:
                record["stopped"] = f"The loop used its budget of {budget:,} model tokens. Run it again to continue."
                break
            previous = now
        else:
            record["stopped"] = f"Reached the limit of {max_rounds} rounds. Run it again to continue."
        log(record["stopped"])
        if not _fresh(paper, "review"):
            log("Measuring the review once, at the end")
            orchestrator.measure(paper, ["review"])
        final = readiness(load_report(paper.base), orchestrator.load_state(paper).get("kinds"))
        record["final"] = final
    except LLMBusy as exc:
        record["stopped"] = f"Paused: {exc}. Run it again later; every kept version is saved."
    except LLMError as exc:
        record["stopped"] = f"A model call failed: {str(exc)[:300]}"
    finally:
        record["finished"] = int(time.time())
        save()
    return record


def _fresh(paper, name):
    item = load_report(paper.base).get(name) or {}
    return bool(item.get("ok")) and item.get("version") == paper.version()


def status(run_dir):
    return read_json(Paper(run_dir).base / READY, None)


__all__ = ["run", "readiness", "status"]
