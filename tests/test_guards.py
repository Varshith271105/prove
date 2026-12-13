"""Reviser guards taken from the Sanakalan review: placeholders, invented analyses, and the undo offer."""
from prove.agents import facts
from prove.revise.orchestrator import got_worse
from prove.revise.reviser import strip_flagged

OLD = "\\begin{document}\nWe evaluate on 40 papers. The checker rejects changes that break a passing rule.\n\\end{document}"


def test_invented_analyses_are_flagged():
    new = OLD.replace("40 papers.", "40 papers. The gain is statistically significant under a paired t-test.")
    assert set(facts.new_analyses(OLD, new, "notes: 40 papers")) == {"significance test", "t-test"}
    assert facts.new_analyses(OLD, new, "we ran a paired t-test, statistically significant") == []
    assert facts.new_analyses(OLD, OLD.replace("40 papers.", "40 papers, averaged over 5 runs."), "") == ["random seeds"]


def test_placeholders_are_not_claims(monkeypatch):
    monkeypatch.setattr(facts, "unsupported", lambda statements, notes: [s for s in statements if "encoder" in s])
    new = OLD.replace("40 papers.", "40 papers. [TODO: report the encoder used and its 12 layers]")
    assert facts.problems(OLD, new, "40 papers") == []
    bad = OLD.replace("40 papers.", "40 papers reaching 0.87 accuracy with bootstrap intervals.")
    found = facts.problems(OLD, bad, "40 papers")
    assert "number 0.87" in found and "analysis not in your notes: bootstrap" in found


def test_strip_flagged_removes_edits_with_invented_analyses():
    applied = [{"find": "a", "replace": "We ran a grid search over learning rates."}, {"find": "b", "replace": "Clearer wording."}]
    keep, removed = strip_flagged(applied, ["analysis not in your notes: grid search"])
    assert keep == [applied[1]] and removed == [applied[0]]


def test_undo_is_offered_when_the_review_gets_worse():
    before = {"rating": 6.0, "scale": [1, 10], "leaning": "accept", "weaknesses": [{"severity": "major"}]}
    assert got_worse(before, {**before, "rating": 5.8}) is None                       # within noise
    worse = got_worse(before, {"rating": 5.2, "scale": [1, 10], "leaning": "reject",
                               "weaknesses": [{"severity": "major"}, {"severity": "major"}]})
    assert "leans to reject" in worse and "6.0 to 5.2" in worse and "1 to 2" in worse
    assert got_worse({}, before) is None and got_worse(before, {"ok": False}) is None


def test_rounded_notes_numbers_are_not_new():
    from prove import latex
    doc = lambda body: "\\begin{document} " + body + " \\end{document}"
    assert latex.new_numbers(doc("gain 6.80, p = 8.87 \\times 10^{-13}, p = 1.09 \\times 10^{-3}"),
                             "gain 6.795 p 8.874e-13 p 0.001086") == []
    # a rounding needs a more precise source: 0.8 does not become 0.81 or 0.95
    assert latex.new_numbers(doc("0.81 and 0.95"), "acc 0.8 and 0.9") == ["0.81", "0.95"]


def test_cref_loads_cleveref_once():
    from prove import latex
    tex = "\\documentclass{article}\n\\begin{document}See \\cref{fig:a}.\\end{document}"
    fixed = latex.sanitize(tex)
    assert fixed.count("{cleveref}") == 1 and latex.sanitize(fixed) == fixed
    assert "cleveref" not in latex.sanitize(tex.replace("\\cref", "\\ref"))


def test_chart_code_may_plot_only_numbers_from_the_notes():
    from prove.agents.plotting import invented_data

    notes = "Accuracy was 0.912 for ours and 0.874 for the baseline over 5 seeds."
    honest = "plt.bar([0, 1], [0.91, 0.874], alpha=0.7, width=0.35)\nplt.figure(figsize=(6.5, 4))"
    made_up = "plt.plot([1, 2, 3], [0.91, 0.874, 0.95])"
    assert invented_data(honest, notes) == []
    assert invented_data(made_up, notes) == ["0.95"]
