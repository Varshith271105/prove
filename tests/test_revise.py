import json

import pytest

from prove import revise
from prove.lab import INSTRUMENTS
from prove.revise import orchestrator, policy, reviser

TEX = r"""\documentclass{article}
\begin{document}
\section{Results}
Our method is always correct on every document \cite{a}. It ran on one paper.
\section{Conclusion}
We built a tool.
\end{document}
"""


def make_paper(tmp_path, tex=TEX):
    import pymupdf

    folder = tmp_path / "paper"
    folder.mkdir()
    (folder / "main.tex").write_text(tex, encoding="utf-8")
    with pymupdf.open() as doc:
        doc.new_page()
        doc.save(folder / "main.pdf")
    (folder / "raw_materials").mkdir()
    (folder / "raw_materials" / "notes.md").write_text("We tested the tool on one paper.", encoding="utf-8")
    return revise.Paper(folder)


def test_patches_land_exactly_or_not_at_all():
    edits = [
        {"point": 1, "find": "Our method is always\n correct on every document \\cite{a}.", "replace": "Our method was correct on the one document we tested \\cite{a}."},
        {"point": 2, "find": "a sentence that is not there at all", "replace": "x"},
        {"point": 3, "find": "It ran on one paper.", "replace": "It ran on one paper, as cited."},
        {"point": 4, "find": "\\section{Conclusion}\nWe built", "replace": "We built"},
    ]
    new, applied, dropped = reviser.apply_edits(TEX, edits)
    assert [e["point"] for e in applied] == [1, 3]
    assert {d["point"]: d["reason"] for d in dropped} == {2: "not found in the paper", 4: "crosses a section or environment, or deletes text"}
    assert "one document we tested \\cite{a}" in new and "\\section{Conclusion}" in new
    assert new.split("\\begin{document}")[0] == TEX.split("\\begin{document}")[0]


def test_a_patch_may_not_drop_a_citation():
    _, applied, dropped = reviser.apply_edits(TEX, [{"find": "Our method is always correct on every document \\cite{a}.", "replace": "Our method works."}])
    assert not applied and "citation" in dropped[0]["reason"]


def review(points, version="v1"):
    return {"ok": True, "version": version, "weaknesses": [{"point": p, "severity": s, "quote": "", "fix": ""} for p, s in points]}


def test_plan_follows_the_rule_table():
    report = {
        "review": review([("Terms are not defined.", "minor"), ("No baseline comparison is given.", "major")]),
        "overlap": {"ok": True, "version": "v1", "matches": [{"sentence": "s", "source": "Paper X", "shared": "s", "words": 9}]},
        "novelty": {"ok": True, "version": "v1", "works": [{"title": "Close", "cited": False, "threat": "high"}, {"title": "Far", "cited": False, "threat": "low"}]},
        "ai_signal": {"ok": True, "version": "v1", "flagged_share": 0},
        "template": {"ok": True, "version": "v1", "venue": None, "checks": []},
    }
    steps = policy.plan(report, "v1", kinds={"Terms are not defined.": "writing"}, pages=6, page_limit=4)
    assert [s["rule"] for s in steps] == ["copied_text", "over_page_limit", "writing_weakness", "uncited_close_work",
                                          "acknowledge_limits", "evidence_weakness", "ai_signal"]
    by = {s["rule"]: s for s in steps}
    assert by["copied_text"]["status"] == "ready" and by["over_page_limit"]["status"] == "blocked" and "built-in venue" in by["over_page_limit"]["why"]
    assert by["writing_weakness"]["status"] == "ready" and by["writing_weakness"]["targets"][0]["decided_by"] == "model"
    assert by["evidence_weakness"]["status"] == "todo" and by["evidence_weakness"]["targets"][0]["decided_by"] == "keywords"
    assert [t["title"] for t in by["uncited_close_work"]["targets"]] == ["Close"]


def test_an_old_review_blocks_revision_and_asks_for_measuring():
    steps = policy.plan({"review": review([("Terms are not defined.", "minor")], version="old")}, "new", kinds={"Terms are not defined.": "writing"})
    by = {s["rule"]: s for s in steps}
    assert by["measure"]["status"] == "ready" and by["writing_weakness"]["status"] == "blocked"


def test_tried_points_are_not_handed_over_again():
    report = {"review": review([("Terms are not defined.", "minor")])}
    steps = policy.plan(report, "v1", kinds={"Terms are not defined.": "writing"}, attempted=["Terms are not defined."])
    assert {s["rule"]: s["status"] for s in steps}["writing_weakness"] == "done"


def test_versions_restore_and_can_be_undone(tmp_path):
    paper = make_paper(tmp_path)
    first = revise.snapshot(paper, "As drafted")
    assert revise.snapshot(paper, "again")["n"] == first["n"]  # the same text is one version
    paper.publish(TEX.replace("We built a tool.", "We built a small tool."), paper.pdf_path)
    second = revise.snapshot(paper, "Edited", by="reviser")
    assert second["n"] == 1 and second["by"] == "reviser"
    revise.restore(paper, 0)
    assert paper.tex() == TEX
    revise.restore(paper, 1)
    assert "small tool" in paper.tex()
    assert [v["n"] for v in revise.versions(paper)] == [0, 1]
    with pytest.raises(revise.ReviseError):
        revise.restore(paper, 9)


class Router:
    def __init__(self, replies):
        self.replies = replies

    def generate(self, role, parts, **kwargs):
        prompt = parts[-1]
        for key, reply in self.replies.items():
            if key in prompt:
                return kwargs["parse"](json.dumps(reply))
        raise AssertionError(prompt[:200])


TARGET = [{"point": "Overclaims correctness.", "severity": "major", "quote": "", "fix": ""}]
EDIT = {"edits": [{"point": 1, "find": "Our method is always correct on every document \\cite{a}.",
                   "replace": "Our method was correct on the one document we tested \\cite{a}."}], "skipped": []}


@pytest.fixture
def quiet(monkeypatch):
    monkeypatch.setattr(orchestrator.facts, "problems", lambda old, new, notes: [])
    monkeypatch.setattr(orchestrator, "_ai_share", lambda tex: {"flagged_share": 0})


def test_an_answered_revision_is_kept(tmp_path, quiet, monkeypatch):
    paper = make_paper(tmp_path)
    monkeypatch.setattr(paper, "compile", lambda tex: (paper.pdf_path, None))
    router = Router({"--- REVIEWER POINTS": EDIT, "--- CHANGES": {"verdicts": [{"point": 1, "verdict": "answered", "why": "ok"}]}})
    state = orchestrator.load_state(paper)
    entry = orchestrator.attempt(paper, TARGET, state, router)
    assert entry["kind"] == "accepted" and "one document we tested" in paper.tex()


def test_an_unanswered_revision_leaves_the_paper_alone(tmp_path, quiet, monkeypatch):
    paper = make_paper(tmp_path)
    monkeypatch.setattr(paper, "compile", lambda tex: (paper.pdf_path, None))
    router = Router({"--- REVIEWER POINTS": EDIT, "--- CHANGES": {"verdicts": [{"point": 1, "verdict": "no", "why": "same claim"}]}})
    entry = orchestrator.attempt(paper, TARGET, orchestrator.load_state(paper), router)
    assert entry["kind"] == "rejected" and paper.tex() == TEX


def test_invented_details_are_rejected(tmp_path, monkeypatch):
    paper = make_paper(tmp_path)
    monkeypatch.setattr(orchestrator.facts, "problems", lambda old, new, notes: ["one document we tested"] if new != old else [])
    router = Router({"--- REVIEWER POINTS": EDIT})
    entry = orchestrator.attempt(paper, TARGET, orchestrator.load_state(paper), router)
    assert entry["kind"] == "rejected" and "notes" in entry["text"] and paper.tex() == TEX


def test_a_longer_paper_is_rejected(tmp_path, quiet, monkeypatch):
    paper = make_paper(tmp_path)
    monkeypatch.setattr(paper, "compile", lambda tex: (paper.pdf_path, None))
    pages = iter([1, 2])
    monkeypatch.setattr(paper, "pages", lambda pdf=None: next(pages))
    router = Router({"--- REVIEWER POINTS": EDIT, "--- CHANGES": {"verdicts": [{"point": 1, "verdict": "answered", "why": "ok"}]}})
    entry = orchestrator.attempt(paper, TARGET, orchestrator.load_state(paper), router)
    assert entry["kind"] == "rejected" and "page 2" in entry["text"] and paper.tex() == TEX


def test_more_ai_flagged_text_is_rejected(tmp_path, monkeypatch):
    paper = make_paper(tmp_path)
    monkeypatch.setattr(paper, "compile", lambda tex: (paper.pdf_path, None))
    monkeypatch.setattr(orchestrator.facts, "problems", lambda old, new, notes: [])
    monkeypatch.setattr(orchestrator, "_ai_share", lambda tex: {"flagged_share": 30})
    (paper.base / "lab_report.json").write_text(json.dumps({"ai_signal": {"ok": True, "version": paper.version(), "instrument": INSTRUMENTS["ai_signal"], "flagged_share": 10}}), encoding="utf-8")
    router = Router({"--- REVIEWER POINTS": EDIT, "--- CHANGES": {"verdicts": [{"point": 1, "verdict": "answered", "why": "ok"}]}})
    entry = orchestrator.attempt(paper, TARGET, orchestrator.load_state(paper), router)
    assert entry["kind"] == "rejected" and "30%" in entry["text"] and paper.tex() == TEX


def test_stating_a_limit_must_not_replace_what_the_paper_said():
    edits = [{"point": 1, "find": "It ran on one paper.", "replace": "No baselines were compared."},
             {"point": 2, "find": "We built a tool.", "replace": "We built a tool. It was tested on one paper only."}]
    _, applied, dropped = reviser.apply_edits(TEX, edits, keep_original=True)
    assert [e["point"] for e in applied] == [2] and "instead of adding" in dropped[0]["reason"]
    _, applied, _ = reviser.apply_edits(TEX, edits)
    assert len(applied) == 2  # an ordinary fix may rewrite


def _many_steps(monkeypatch, outcome):
    monkeypatch.setattr(orchestrator, "_need", lambda paper: [])
    monkeypatch.setattr(orchestrator, "current_plan", lambda paper, state=None: [])
    monkeypatch.setattr(orchestrator, "_queue", lambda steps: [("reword", [{"sentence": f"s{i}"}]) for i in range(20)])
    calls = []

    def attempt(paper, target, state, router, scholar):
        calls.append(target["sentence"])
        return outcome(state, router)

    monkeypatch.setattr(orchestrator, "attempt_reword", attempt)
    return calls


class Spender:
    live_tokens = 0


def test_a_run_stops_after_three_refusals_in_a_row(tmp_path, monkeypatch):
    calls = _many_steps(monkeypatch, lambda state, router: orchestrator.decide(state, "rejected", "no"))
    state = orchestrator.run(make_paper(tmp_path).base, router=Spender(), scholar=object())
    assert len(calls) == orchestrator.STALL
    assert any(d["kind"] == "stopped" and "refused changes in a row" in d["text"] for d in state["decisions"])
    assert any("does the first" in d["text"] for d in state["decisions"])  # 20 planned, MAX_STEPS done at most


def test_a_run_stops_when_its_token_budget_is_used(tmp_path, monkeypatch):
    monkeypatch.setattr(orchestrator, "TOKEN_BUDGET", 1000)
    monkeypatch.setattr(orchestrator, "measure", lambda paper, names: None)

    def spend(state, router):
        router.live_tokens += 600
        return orchestrator.decide(state, "accepted", "kept")

    calls = _many_steps(monkeypatch, spend)
    monkeypatch.setattr(orchestrator, "snapshot", lambda paper, label, by="author", note="": {"n": 0})
    state = orchestrator.run(make_paper(tmp_path).base, router=Spender(), scholar=object())
    assert len(calls) == 2  # 600, then 1200 > 1000 stops before the third
    assert any(d["kind"] == "paused" and "budget" in d["text"] for d in state["decisions"])


def _loop(monkeypatch, tmp_path, reports, kept):
    from prove.revise import ready

    seen = {"runs": 0, "measured": []}

    def fake_run(run_dir, router=None, scholar=None, review_after=True, review_mode=None):
        assert review_after is False  # the review is measured once, at the end
        assert review_mode is False  # the submission-ready loop always runs on autopilot
        seen["runs"] += 1
        return {"kept_this_run": kept[min(seen["runs"], len(kept)) - 1], "kinds": {}}

    monkeypatch.setattr(orchestrator, "run", fake_run)
    monkeypatch.setattr(orchestrator, "measure", lambda paper, names: seen["measured"].append(list(names)))
    monkeypatch.setattr(ready, "load_report", lambda base: reports[min(seen["runs"], len(reports)) - 1] if seen["runs"] else reports[0])
    monkeypatch.setattr(ready, "_fresh", lambda paper, name: False)
    record = ready.run(make_paper(tmp_path).base, max_rounds=4, router=Spender(), scholar=object())
    return record, seen


def _report(blockers, copied, flagged):
    return {"template": {"ok": True, "venue": "x", "blockers": blockers},
            "overlap": {"ok": True, "matches": [], "sources": [{"source": f"S{i}", "verdict": "copied", "also_found_at": []} for i in range(copied)]},
            "ai_signal": {"ok": True, "flagged_share": flagged, "baseline": {"human": 15}}}


def test_ready_loop_stops_when_every_target_is_met(tmp_path, monkeypatch):
    record, seen = _loop(monkeypatch, tmp_path, [_report(2, 1, 60), _report(0, 0, 12)], kept=[3, 2])
    assert [r["round"] for r in record["rounds"]] == [1, 2] and record["stopped"] == "Every target is met."
    assert record["rounds"][1]["targets"][2] == {"id": "ai", "label": "Share of text flagged as AI (%)", "value": 12, "target": 20,
                                                 "met": True, "why": record["rounds"][1]["targets"][2]["why"]}
    assert seen["measured"][-1] == ["review"]  # once, at the end


def test_ready_loop_stops_when_a_round_keeps_nothing_or_stops_improving(tmp_path, monkeypatch):
    record, _ = _loop(monkeypatch, tmp_path, [_report(2, 1, 60)], kept=[0])
    assert len(record["rounds"]) == 1 and "kept no change" in record["stopped"]
    (tmp_path / "b").mkdir()
    record, _ = _loop(monkeypatch, tmp_path / "b", [_report(2, 1, 60), _report(2, 1, 61)], kept=[2, 2])
    assert len(record["rounds"]) == 2 and "did not improve" in record["stopped"]


def test_one_broken_step_is_recorded_and_the_run_goes_on(tmp_path, monkeypatch):
    seen = []

    def outcome(state, router):
        seen.append(1)
        if len(seen) == 1:
            raise ValueError("a bug in one agent")
        return orchestrator.decide(state, "rejected", "no")

    _many_steps(monkeypatch, outcome)
    state = orchestrator.run(make_paper(tmp_path).base, router=Spender(), scholar=object())
    assert len(seen) == orchestrator.STALL  # the broken step counted as a refusal; the others still ran
    assert any("This step failed (ValueError: a bug in one agent)" in d["text"] for d in state["decisions"])


def test_the_ai_gate_compares_like_with_like(tmp_path, monkeypatch):
    """A stored AI result from an older instrument is not compared with a new one: the old text is measured again."""
    paper = make_paper(tmp_path)
    monkeypatch.setattr(paper, "compile", lambda tex: (paper.pdf_path, None))
    monkeypatch.setattr(orchestrator.facts, "problems", lambda old, new, notes: [])
    measured = []
    monkeypatch.setattr(orchestrator, "_ai_share", lambda tex: measured.append(tex) or {"flagged_share": 60 if tex == TEX else 50})
    (paper.base / "lab_report.json").write_text(json.dumps({"ai_signal": {"ok": True, "version": paper.version(), "flagged_share": 0}}), encoding="utf-8")
    router = Router({"--- REVIEWER POINTS": EDIT, "--- CHANGES": {"verdicts": [{"point": 1, "verdict": "answered", "why": "ok"}]}})
    entry = orchestrator.attempt(paper, TARGET, orchestrator.load_state(paper), router)
    assert entry["kind"] == "accepted" and TEX in measured  # 60 before, 50 after on the same scale: not a rise


def test_results_from_an_older_instrument_are_measured_again(tmp_path):
    from prove.lab import INSTRUMENTS

    paper = make_paper(tmp_path)
    current = {"ok": True, "version": paper.version()}
    report = {n: {**current, "instrument": INSTRUMENTS[n]} for n in ("ai_signal", "review", "template", "novelty")}
    report["overlap"] = {**current, "instrument": 1}  # measured before verdicts per source existed
    (paper.base / "lab_report.json").write_text(json.dumps(report), encoding="utf-8")
    assert orchestrator._need(paper) == ["overlap"]
