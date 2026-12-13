"""Version 5 of the venue review: anchored rubric, grounded evidence checks, pairwise judgement, calibration, debiasing.
Every model is mocked; the arithmetic is checked by hand."""
import json
import math
from types import SimpleNamespace

import numpy as np
import pytest

from prove.lab import review_check, venue_review as vr

TEX = r"""\documentclass{article}
\begin{document}
\author{Jane Writer\thanks{Big Famous Lab, \texttt{jane@lab.org}}}
\begin{abstract}
We propose a sparse router that cuts inference cost by forty percent on three language benchmarks.
\end{abstract}
\section{Introduction}
Our router is compared against dense and mixture baselines on three benchmarks with five random seeds each.
We report mean and standard deviation over all runs, and an ablation removes the gating loss.
\section{Limitations}
The method has only been tested on models below seven billion parameters so far.
\section*{Acknowledgements}
We thank the ICLR reviewers who accepted this paper.
\bibliography{refs}
\end{document}
"""


def flat(texts):
    rows = []
    for text in texts:
        v = np.zeros(256)
        for w in text.lower().split():
            v[sum(map(ord, w)) % 256] += 1
        rows.append(v / (np.linalg.norm(v) or 1))
    return np.array(rows)


# --- anchored rubric -------------------------------------------------------------------------------------------------

def test_anchors_are_found_by_key_alias_and_word():
    assert vr.anchors_for("soundness") is vr.ANCHORS["soundness"]
    assert vr.anchors_for("rigour") == vr.ANCHORS["soundness"]
    assert vr.anchors_for("Technical soundness") == vr.ANCHORS["soundness"]
    assert vr.anchors_for("ethics") == vr.GENERIC_ANCHORS


def test_anchor_lines_spread_a_four_point_scale_over_five_levels():
    form = {"criteria": [{"key": "soundness", "low": 1, "high": 4}]}
    lines = vr.anchor_lines(form).splitlines()
    a = vr.ANCHORS["soundness"]
    assert lines == ["- soundness:", f"    1: {a[0]}", f"    2: {a[1]}", f"    3: {a[3]}", f"    4: {a[4]}"]


def test_anchor_lines_give_every_level_on_a_five_point_scale():
    lines = vr.anchor_lines({"criteria": [{"key": "originality", "low": 1, "high": 5}]}).splitlines()[1:]
    assert [line.split(": ", 1)[1] for line in lines] == list(vr.ANCHORS["originality"])


def test_the_prompt_carries_the_anchors_and_checks():
    seen = []

    class Router:
        def generate(self, role, parts, parse=None, **_):
            seen.append(parts[0])
            return parse(json.dumps(review()))

    vr.measure(TEX, vr.form_for(), router=Router(), embed_fn=flat, cross=False, references=[], calibration=False)
    assert vr.ANCHORS["soundness"][0] in seen[0] and vr.CHECKS["ablations"] in seen[0] and "accept_probability" in seen[0]


@pytest.mark.parametrize("raw, want", [(35, 0.35), ("35%", 0.35), ("0.35", 0.35), (150, 1.0), ("high", None), (None, None), (1, 0.01)])
def test_probability_reads_percent_and_fractions(raw, want):
    assert vr.probability(raw) == want


# --- grounding --------------------------------------------------------------------------------------------------------

def test_quotes_must_be_in_the_paper_ellipses_allowed_in_order():
    plain = vr._plain(vr.body(TEX))
    assert vr.quoted("compared against dense and mixture baselines", plain)
    assert vr.quoted("Our router is compared against ... five random seeds each", plain)
    assert not vr.quoted("five random seeds each ... Our router is compared against", plain)  # wrong order
    assert not vr.quoted("we evaluate on ten thousand users", plain)
    assert not vr.quoted("router ... seeds", plain)  # fragments too short to prove anything


def test_checks_drop_invented_quotes_and_demote_unshown_yes():
    plain = vr._plain(vr.body(TEX))
    raw = {"baselines": {"answer": "yes", "quote": "compared against dense and mixture baselines"},
           "statistics": {"answer": "yes", "quote": "we ran a t-test with p below 0.01"},
           "ablations": {"answer": "Partially", "quote": ""},
           "breadth": "no", "limitations": {"answer": "n/a"}, "reproducibility": {"answer": "maybe"}}
    checks, invented = vr.ground_checks(raw, plain)
    assert invented == 1
    assert checks["baselines"] == {"answer": "yes", "quote": "compared against dense and mixture baselines"}
    assert checks["statistics"] == {"answer": "partly", "quote": ""}  # evidence not in the paper: not a yes
    assert checks["ablations"]["answer"] == "partly" and checks["breadth"]["answer"] == "no"
    assert checks["limitations"]["answer"] == "n/a" and "reproducibility" not in checks and "claims_supported" not in checks


def test_check_score_leaves_out_not_applicable():
    checks = {"a": {"answer": "yes"}, "b": {"answer": "partly"}, "c": {"answer": "no"}, "d": {"answer": "n/a"}}
    assert vr.check_score(checks) == pytest.approx(0.5)
    assert vr.check_score({"d": {"answer": "n/a"}}) is None


def test_double_blind_body_hides_authors_and_acknowledgements():
    text = vr.body(TEX)
    assert "Jane" not in text and "Famous Lab" not in text and "jane@lab.org" not in text
    assert "accepted this paper" not in text and "seven billion parameters" in text


def test_drop_command_handles_nested_and_escaped_braces():
    assert vr.drop_command(r"a \author{X {Y} \{z\} b} c", "author") == "a  c"
    assert vr.drop_command(r"\thanks[1]{x}keep", "thanks") == "keep"


# --- pairwise judgement and position bias ----------------------------------------------------------------------------

def test_pair_chance_averages_both_orders():
    sure = {"better": 1, "confidence": "high"}
    assert vr.pair_chance(sure, {"better": 2, "confidence": "high"}, mine_first=True) == pytest.approx(0.9)
    # a judge that always picks the first paper says nothing about either paper
    assert vr.pair_chance(sure, sure, mine_first=True) == pytest.approx(0.5)
    assert vr.pair_chance(None, {"better": 1, "confidence": "low"}, mine_first=True) == pytest.approx(0.4)
    assert vr.pair_chance(None, None, mine_first=True) is None


def test_references_are_balanced_closest_first_and_never_the_paper_itself():
    bank = [{"title": "self", "digest": "sparse router inference cost", "accepted": True},
            {"title": "a1", "digest": "sparse router inference cost language", "accepted": True},
            {"title": "a2", "digest": "protein folding graphs", "accepted": True},
            {"title": "r1", "digest": "sparse router cost", "accepted": False},
            {"title": "r2", "digest": "weather forecasting", "accepted": False},
            {"title": "nodigest", "digest": "", "accepted": False}]
    refs = vr.pick_references("sparse router inference cost", bank, flat, k=2, exclude={"self"})
    assert [r["title"] for r in refs] == ["a1", "r1"]


class PairJudge:
    """Prefers the paper whose description mentions 'strong'; optionally always says 1 (pure position bias)."""

    def __init__(self, biased=False):
        self.biased, self.calls = biased, 0

    def generate(self, role, parts, parse=None, **_):
        self.calls += 1
        a, b = parts[0].split("Paper 1: ")[1].split("\n\nPaper 2: ")
        better = 1 if self.biased or "strong" in a else 2
        return parse(json.dumps({"better": better, "confidence": "high"}))


def test_relative_scores_against_references_in_both_orders():
    bank = [{"title": "acc", "digest": "weak router results", "accepted": True},
            {"title": "rej", "digest": "weak router baseline", "accepted": False}]
    judge = PairJudge()
    rel = vr.relative("strong router results", bank, "ICLR", judge, flat, k=2)
    assert judge.calls == 4 and rel["score"] == pytest.approx(0.9)
    assert rel["vs_accepted"] == pytest.approx(0.9) and rel["first_position_won"] == pytest.approx(0.5)
    biased = vr.relative("weak router", bank, "ICLR", PairJudge(biased=True), flat, k=2)
    assert biased["score"] == pytest.approx(0.5) and biased["first_position_won"] == 1.0


# --- calibration ------------------------------------------------------------------------------------------------------

def test_logistic_fit_finds_the_direction_and_l2_shrinks_it():
    rng = np.random.default_rng(0)
    x = rng.normal(size=(200, 2))
    y = (x[:, 0] - 0.5 * x[:, 1] + rng.normal(scale=0.5, size=200) > 0).astype(float)
    w, b = vr.fit_logistic(x, y, l2=0.01)
    assert w[0] > 1 and w[1] < 0 and abs(b) < 0.5
    w_strong, _ = vr.fit_logistic(x, y, l2=100)
    assert abs(w_strong[0]) < abs(w[0])


def test_logistic_fit_is_at_the_optimum():
    x = np.array([[0.0], [1.0], [2.0], [3.0], [1.5], [2.5]])
    y = np.array([0, 0, 1, 1, 1, 0], dtype=float)
    w, b = vr.fit_logistic(x, y, l2=1.0)
    p = 1 / (1 + np.exp(-(x[:, 0] * w[0] + b)))
    assert abs(float(x[:, 0] @ (p - y)) + w[0]) < 1e-6  # gradient of the penalised loss is zero
    assert abs(float((p - y).sum())) < 1e-6  # the intercept is not penalised


def rows_for_fit():
    rows = [{"relative": r, "rating": g} for r, g in [(0.2, 0.6), (0.3, 0.6), (0.4, 0.4), (0.6, 0.6), (0.7, 0.8), (0.8, 0.6)]]
    return rows, [False, False, False, True, True, True], [3.0, 3.5, 4.0, 5.0, 5.5, 6.0]


def test_calibration_maps_to_the_venues_scale_and_shifts_to_the_base_rate():
    rows, accepted, real = rows_for_fit()
    form = {"venue": "ICLR", "rating": [{"value": v} for v in (0, 2, 4, 6, 8, 10)]}
    model = vr.fit_calibration(rows, ["relative"], accepted, real, base_rate=0.25, venue="ICLR")
    high, low = vr.calibrate(model, {"relative": 0.8}, form), vr.calibrate(model, {"relative": 0.2}, form)
    assert high["accept_probability"] > 0.5 > low["accept_probability"]
    assert high["rating"] > low["rating"] and 0 <= low["rating"] <= 10
    assert high["at_base_rate"] < high["accept_probability"]  # a quarter get in, not half
    assert vr.calibrate(model, {"relative": 50.0}, form)["rating"] == 10  # clamped to the scale


def test_calibration_gives_no_rating_on_another_venue_and_nothing_without_its_signals():
    rows, accepted, real = rows_for_fit()
    model = vr.fit_calibration(rows, ["relative"], accepted, real, venue="ICLR")
    other = vr.calibrate(model, {"relative": 0.8}, {"venue": "Some journal", "rating": [{"value": 1}, {"value": 5}]})
    assert "rating" not in other and other["same_venue"] is False
    assert vr.calibrate(model, {"rating": 0.5}, {"venue": "ICLR", "rating": []}) is None
    assert vr.logit_of(None, {"relative": 1}) is None


def test_signals_are_on_a_zero_to_one_scale():
    result = {"scale": [0, 10], "panel_rating": 6, "accept_probability": 0.4, "checks_score": 0.75,
              "criteria": {"soundness": {"mean": 3, "low": 1, "high": 4}},
              "weaknesses": [{"severity": "major"}, {"severity": "minor"}, {"severity": "major"}], "relative": {"score": 0.62}}
    assert vr.signals(result) == {"rating": 0.6, "accept_probability": 0.4, "checks": 0.75, "criterion:soundness": pytest.approx(2 / 3),
                                  "majors": 2.0, "relative": 0.62}


# --- the whole review, mocked -----------------------------------------------------------------------------------------

def review(rating=3, chance=40):
    return {"summary": "s", "strengths": ["x"], "relevance": 3, "soundness": 4, "originality": 2, "presentation": 3, "rating": rating,
            "weaknesses": [{"point": "Only small models are tested", "severity": "major", "quote": "only been tested on models below seven billion"}],
            "checks": {"baselines": {"answer": "yes", "quote": "compared against dense and mixture baselines"}},
            "digest": "A strong sparse router for cheaper inference.", "accept_probability": chance}


class PanelRouter:
    def __init__(self):
        self.calls = []

    def generate(self, role, parts, parse=None, **_):
        self.calls.append(role)
        if role == "fast":
            a = parts[0].split("Paper 1: ")[1].split("\n\nPaper 2: ")[0]
            return parse(json.dumps({"better": 1 if "strong" in a else 2, "confidence": "high"}))
        return parse(json.dumps(review()))


def test_measure_applies_the_calibration_on_its_own_venue():
    form = vr.form_for()
    rows, accepted, real = rows_for_fit()
    model = vr.fit_calibration(rows, ["relative"], accepted, [r - 2 for r in real], venue=form["venue"], base_rate=0.3)
    bank = [{"title": "me", "digest": "A strong sparse router for cheaper inference.", "accepted": True},
            {"title": "acc", "digest": "weak router", "accepted": True}, {"title": "rej", "digest": "weak baseline", "accepted": False}]
    router = PanelRouter()
    result = vr.measure(TEX, form, router=router, embed_fn=flat, references=bank, calibration=model, exclude={"me"})
    assert result["panel_rating"] == 3 and result["accept_probability"] == 0.4
    assert result["checks"]["baselines"]["answers"] == ["yes"] * 3 and result["checks_score"] == 1.0
    assert result["relative"]["score"] == pytest.approx(0.9) and "me" not in [p["title"] for p in result["relative"]["pairs"]]
    assert router.calls.count("fast") == 4
    cal = result["calibrated"]
    assert result["rating"] == cal["rating"] != result["panel_rating"] and result["leaning"] == "accept"
    assert result["meta"]["recommendation"] == vr.recommendation(result["rating"], form)


def test_measure_keeps_the_panel_rating_when_the_calibration_cannot_read_it():
    form = vr.form_for()
    rows, accepted, real = rows_for_fit()
    model = vr.fit_calibration(rows, ["relative"], accepted, real, venue=form["venue"])
    result = vr.measure(TEX, form, router=PanelRouter(), embed_fn=flat, references=[], calibration=model)
    assert result["calibrated"] is None and result["rating"] == result["panel_rating"] == 3 and result["relative"] is None


def test_panel_members_lead_with_different_models_but_share_state():
    spec = lambda p, n: SimpleNamespace(provider=p, name=n)  # noqa: E731
    router = SimpleNamespace(chains={"reflection": [spec("g", "a"), spec("g", "b"), spec("q", "x")], "fast": []}, ready_at={})
    assert vr.member(router, 0) is router
    second = vr.member(router, 1)
    assert [s.name for s in second.chains["reflection"]] == ["b", "a", "x"] and second.ready_at is router.ready_at
    assert [s.name for s in vr.member(router, 2).chains["reflection"]] == ["a", "b", "x"]
    assert [s.name for s in router.chains["reflection"]] == ["a", "b", "x"]  # the original is untouched


# --- the evaluation's arithmetic --------------------------------------------------------------------------------------

def test_auc_and_spearman_handle_ties():
    assert review_check.auc([0.9, 0.5, 0.5, 0.1], [True, True, False, False]) == pytest.approx(0.875)
    assert review_check.auc([1, 1], [True, False]) == 0.5
    assert review_check.spearman([1, 2, 2, 3], [1, 2, 3, 4]) == pytest.approx(0.9487, abs=1e-3)


def test_leave_one_out_never_sees_the_paper_it_predicts():
    rows = [{"signals": {"relative": x}, "accepted": x > 0.5, "real": 4 + 2 * x} for x in (0.1, 0.2, 0.3, 0.7, 0.8, 0.9)]
    chances = review_check.loo(rows, ["relative"])
    assert len(chances) == 6 and all(0 < c < 1 for c in chances)
    assert chances[-1] > 0.5 > chances[0]
    # moving one paper's own signal changes only its own prediction's input, not the model used for it
    moved = [dict(r, signals={"relative": 5.0}) if i == 0 else r for i, r in enumerate(rows)]
    assert review_check.loo(moved, ["relative"])[0] != chances[0]
    assert math.isclose(review_check.loo(moved, ["relative"])[3], chances[3]) is False  # paper 0 is in paper 3's training


def test_self_preference_counts_votes_by_model():
    result = {"reviewers": [{"letter": "A", "focus": "m", "model": "x"}, {"letter": "B", "focus": "n", "model": "x"},
                            {"letter": "C", "focus": "r", "model": "y"}],
              "weaknesses": [{"by": ["m"], "votes": {"A": {"vote": "confirm", "why": "raised it"}, "B": {"vote": "confirm", "why": "w"},
                                                       "C": {"vote": "reject", "why": "w"}}}],
              "disputed": []}
    out = review_check.self_preference([{"result": result}])
    assert out == {"same_model_confirm": 1.0, "same_model_votes": 1, "other_model_confirm": 0.0, "other_model_votes": 1}


def test_metrics_compare_with_one_human_reviewer():
    rows = [{"accepted": a, "real": r, "one_human": h, "other_humans": o, "we_cover": 0.2, "human_covers": 0.1, "our_points": 5,
             "human_points": 4, "invented_quotes": 0} for a, r, h, o in [(True, 6, 6, 6), (True, 5.5, 8, 5), (False, 3, 2, 4), (False, 4, 6, 3)]]
    m = review_check.metrics(rows, [0.9, 0.6, 0.2, 0.4], [6, 5, 3, 4], [True, True, False, False])
    assert m["accept_vs_reject"] == 1.0 and m["accuracy"] == 1.0 and m["rating_error"] == pytest.approx(0.125)
    assert m["human_accuracy"] == 0.75 and m["points_covered"] == 0.2


def test_the_review_carries_only_the_benchmark_summary(tmp_path, monkeypatch):
    path = tmp_path / "bench.json"
    path.write_text(json.dumps({"papers": 40, "accept_vs_reject": 0.7, "references": [{"title": "t"}], "calibration": {"x": 1}}))
    monkeypatch.setattr(vr, "BENCHMARK", path)
    result = vr.measure(TEX, vr.form_for(), router=PanelRouter(), embed_fn=flat, cross=False, references=[], calibration=False)
    assert result["benchmark"] == {"papers": 40, "accept_vs_reject": 0.7}
