"""The AI-writing detector: features, the combined model, the operating point and uncertain band, the stored
calibration that callers read, and the humaniser's gate on top of it. No model is loaded here."""
import json
import math

import numpy as np
import pytest

from prove.lab import INSTRUMENTS, ai_signal, style

AI_LIKE = ("Furthermore, the proposed framework leverages a robust and comprehensive pipeline, enabling seamless integration. "
           "Moreover, this approach significantly enhances overall performance, ensuring crucial improvements. "
           "Additionally, the framework facilitates effective analysis, highlighting its pivotal role. "
           "This design ultimately underscores the essential value of the method, fostering innovative applications.")
HUMAN_LIKE = ("We ran it twice. The first run failed because the cache was cold, so we added a warm-up pass of ten queries "
              "and measured again on the same machine with the same data. It helped. Our second run took 41 seconds, "
              "close to what we had expected from the profile, though the variance across the five trials was larger "
              "than we liked and we do not fully understand why.")
TEX = "\\begin{document}\\section{Intro}\n" + " ".join(["We measured the thing carefully and wrote it down."] * 20) + "\n\\end{document}"


def combined_cal(threshold=0.0, band=-1.0, min_words=60, features=("s:stock", "n:desklib", "len"), weights=(1.0, 2.0, 0.5)):
    model = {"features": list(features), "means": [0.0] * len(features), "sds": [1.0] * len(features),
             "weights": list(weights), "bias": -1.0}
    detectors = {n: {"threshold": 9.0, "used": False, "human_quantiles": [0.0, 1.0]} for n in ai_signal.DETECTORS}
    detectors["combined"] = {"threshold": threshold, "uncertain_above": band, "min_words": min_words, "used": True,
                             "human_quantiles": [-3.0, -1.0, 0.0, 1.0], "auroc": {"from_notes": 0.95}, "caught": {"from_notes": 0.7},
                             "model": model}
    profile = {"features": list(style.FEATURES), "means": [0.0] * 9, "sds": [1.0] * 9, "weights": [0.0] * 9, "bias": -5.0,
               "threshold": 0.0, "human": {f: 0.0 for f in style.FEATURES}, "vote": False, "held_out": {}}
    return {"detectors": detectors, "votes_needed": 1, "style": profile,
            "held_out": {"papers": 40, "human": 4, "generic": 95, "from_notes": 70, "humanised": 50, "paraphrased": 20}}


# --- writing-habit features -----------------------------------------------------------------------

def test_features_cover_every_stored_and_extra_habit():
    f = style.features(HUMAN_LIKE)
    assert set(style.FEATURES) | set(style.EXTRA) <= set(f)
    assert all(isinstance(v, float) or isinstance(v, int) for v in f.values())


def test_stock_words_and_transition_openers_are_higher_in_machine_like_text():
    ai, human = style.features(AI_LIKE), style.features(HUMAN_LIKE)
    assert ai["stock"] > 10 * max(human["stock"], 0.1)
    assert ai["transitions"] >= 0.5 and human["transitions"] == 0


def test_trailing_participle_clauses_are_counted_per_sentence():
    assert style.features("The model runs fast, enabling reuse. It is small, making it cheap.")["participle"] == 1.0
    assert style.features("The model runs fast. It is small and cheap to run.")["participle"] == 0.0


def test_this_openers_short_sentences_and_first_person():
    f = style.features("This works well. This helps a great deal in practice for most of the users we spoke with. These are small. We tried it.")
    assert f["this_start"] == 0.75 and f["short"] == 0.75 and f["first_person"] > 0


def test_sentence_variety_is_low_for_even_sentences():
    even = " ".join(["The method reads every record and writes one summary line."] * 6)
    assert style.features(even)["variety"] < 0.05 < style.features(HUMAN_LIKE)["variety"]


def test_score_follows_the_feature_names_a_model_was_fitted_on():
    old = {"means": [0.0] * 9, "sds": [1.0] * 9, "weights": [0.0, 0.0, 1.0] + [0.0] * 6, "bias": 0.0}  # no "features": the 9 originals
    new = {"features": ["participle"], "means": [0.0], "sds": [1.0], "weights": [2.0], "bias": 0.0}
    assert style.score(AI_LIKE, old) == pytest.approx(style.features(AI_LIKE)["stock"])
    assert style.score(AI_LIKE, new) == pytest.approx(2 * style.features(AI_LIKE)["participle"])


def test_reasons_explain_only_the_habits_that_push_toward_machine_text():
    m = {"features": ["stock", "first_person"], "means": [0.3, 1.5], "sds": [1.0, 1.0], "weights": [1.0, -1.0], "bias": 0.0,
         "threshold": 0.0, "human": {"stock": 0.3}}
    found = style.reasons(AI_LIKE, m)
    assert [r["feature"] for r in found] == ["stock", "first_person"]
    assert "crucial" in found[0]["what"] and found[1]["human"] == 1.5  # a habit without a stored human mean falls back


# --- the combined detector ------------------------------------------------------------------------

def test_combined_value_is_the_stored_linear_model():
    model = combined_cal()["detectors"]["combined"]["model"]
    value = ai_signal.combined_value(model, {"stock": 2.0}, {"desklib": 1.5}, 100)
    assert value == pytest.approx(-1.0 + 2.0 + 3.0 + 0.5 * math.log(100))


def test_combined_score_loads_only_the_models_it_needs(monkeypatch):
    calls = []
    monkeypatch.setattr(ai_signal, "likelihood_scores", lambda text: calls.append("likelihood") or {})
    monkeypatch.setattr(ai_signal, "desklib_score", lambda text: calls.append("desklib") or 1.0)
    monkeypatch.setattr(ai_signal, "roberta_score", lambda text: calls.append("roberta") or 0.0)
    out = ai_signal.combined_score(AI_LIKE, combined_cal())
    assert calls == ["desklib"] and set(out) == {"combined", "desklib"}


def test_perplexity_features_need_only_the_base_model_not_the_four_gigabyte_pair(monkeypatch):
    monkeypatch.setattr(ai_signal, "likelihood_scores", lambda text: pytest.fail("the observer-performer pair was loaded"))
    monkeypatch.setattr(ai_signal, "observer_scores", lambda text: {"fast_detectgpt": 0.2, "lik_logp": -2.0})
    cal = combined_cal(features=("n:lik_logp", "n:fast_detectgpt"), weights=(1.0, 1.0))
    assert ai_signal.combined_score("words " * 80, cal)["combined"] == pytest.approx(-2.8)


def test_typographic_characters_are_scored_as_plain_text():
    assert ai_signal.plain_text("Internet\u2011of\u2011Things \u201cworks\u201d \u2014 well") == 'Internet-of-Things "works" - well'


def test_score_by_name_returns_the_combined_value_and_its_parts(monkeypatch):
    monkeypatch.setattr(ai_signal, "calibration", combined_cal)
    monkeypatch.setattr(ai_signal, "desklib_score", lambda text: 1.0)
    out = ai_signal.score(AI_LIKE, ["combined"])
    assert set(out) == {"combined", "desklib"} and out["combined"] > 0


def test_combined_score_without_a_fitted_model_says_how_to_make_one():
    cal = combined_cal()
    del cal["detectors"]["combined"]["model"]
    with pytest.raises(ai_signal.LabError, match="ai_detection_eval"):
        ai_signal.combined_score(AI_LIKE, cal)


# --- operating point and uncertain band ------------------------------------------------------------

@pytest.mark.parametrize("value,words,expected", [
    (5.0, 40, "uncertain"),   # too short to call, however high
    (0.5, 120, "ai"),
    (-0.5, 120, "uncertain"),  # just under the alarm level
    (-2.0, 120, "human"),
])
def test_verdict(value, words, expected):
    assert ai_signal.verdict(value, words, combined_cal()["detectors"]["combined"]) == expected


def test_judge_marks_the_band_under_the_line_uncertain_but_never_flags_it():
    cal = combined_cal()
    assert ai_signal.judge({"combined": -0.5}, cal) == {"percentile": {"combined": 50}, "over": [], "flagged": False, "uncertain": True}
    flagged = ai_signal.judge({"combined": 0.5}, cal)
    assert flagged["flagged"] and "uncertain" not in flagged
    assert "uncertain" not in ai_signal.judge({"combined": -2.0}, cal)


def test_unused_detectors_and_components_do_not_vote():
    assert not ai_signal.judge({"combined": -2.0, "desklib": 99.0}, combined_cal())["flagged"]


def test_measure_never_calls_a_short_paper_ai_and_reports_the_uncertain_share():
    cal = combined_cal(min_words=500)
    result = ai_signal.measure(TEX, score_fn=lambda t: {"combined": 3.0}, cal=cal)
    assert result["flagged_share"] == 0 and result["uncertain_share"] == 100


def test_measure_with_the_combined_detector_does_not_count_habits_as_a_second_vote():
    result = ai_signal.measure(TEX, score_fn=lambda t: {"combined": 3.0}, cal=combined_cal())
    assert result["flagged_share"] == 100 and list(result["by_detector"]) == ["combined"]
    assert result["baseline"] == {"papers": 40, "human": 4, "generic": 95, "from_notes": 70, "humanised": 50, "paraphrased": 20}
    assert "reasons" in result["passages"][0]["style"]


def test_an_older_calibration_still_lets_the_habits_profile_vote():
    cal = combined_cal()
    del cal["style"]["vote"]
    cal["style"]["bias"] = 5.0  # flags everything on its own
    result = ai_signal.measure(TEX, score_fn=lambda t: {"combined": -9.0}, cal=cal)
    assert result["flagged_share"] == 100 and "style" in result["by_detector"]


# --- the stored calibration and the humaniser gate ------------------------------------------------

def test_stored_calibration_keeps_every_field_callers_read_and_the_new_metrics():
    cal = ai_signal.calibration()
    assert cal["votes_needed"] >= 1 and {"papers", "human", "generic", "from_notes"} <= set(cal["held_out"])
    for d in cal["detectors"].values():
        assert {"threshold", "used", "human_quantiles", "auroc", "caught"} <= set(d)
    used = [n for n, d in cal["detectors"].items() if d["used"]]
    assert used == ["combined"]
    combined = cal["detectors"]["combined"]
    assert len(combined["model"]["features"]) == len(combined["model"]["weights"]) == len(combined["model"]["means"])
    assert combined["uncertain_above"] < combined["threshold"] and combined["min_words"] > 0
    prof = cal["style"]
    assert len(prof["features"]) == len(prof["weights"]) == len(prof["means"]) == len(prof["sds"]) and prof["vote"] is False
    metrics = cal["held_out_metrics"]
    assert metrics["sizes"]["human"]["passages"] >= 50 and len(metrics["false_alarm_ci"]) == 2
    assert {"auroc", "tpr_at_5fpr", "auroc_ci", "tpr_at_5fpr_ci", "caught"} <= set(metrics["from_notes"])


def test_ai_signal_instrument_was_bumped_for_the_new_detector():
    assert INSTRUMENTS["ai_signal"] >= 3


def test_humaniser_gate_steers_by_the_combined_detector_and_the_habits(monkeypatch):
    from prove.revise import humanise

    cal = combined_cal(threshold=0.5)
    monkeypatch.setattr(ai_signal, "calibration", lambda: cal)
    monkeypatch.setattr(ai_signal, "score", lambda text, names: {names[0]: 2.0, "desklib": 1.0})
    margin, line = humanise.detector()
    assert line == 0.0 and margin(AI_LIKE) == pytest.approx(1.5)  # combined 2.0 over its 0.5 line beats the habits' -5


def test_policy_trusts_the_detector_only_by_its_from_notes_record(monkeypatch):
    from prove.revise import policy

    monkeypatch.setattr(ai_signal, "calibration", combined_cal)
    assert policy.detector_trust() == {"auroc": 0.95, "caught": 0.7, "trusted": True}


# --- the evaluation's own arithmetic ---------------------------------------------------------------

def test_auroc_and_catch_rate_at_a_false_alarm_level():
    from benchmarks import ai_detection_eval as ev

    assert ev.auroc([0, 1, 2], [3, 4]) == 1.0 and ev.auroc([3, 4], [0, 1]) == 0.0 and ev.auroc([1, 1], [1, 1]) == 0.5
    human = list(range(100))  # at 5%, the line sits at 94: five human passages are above it
    assert ev.tpr_at_fpr(human, [95, 96, 50, 10]) == 0.5


def test_logistic_fit_separates_and_bootstrap_intervals_bracket_the_estimate():
    from benchmarks import ai_detection_eval as ev

    rng = np.random.default_rng(0)
    X = np.vstack([rng.normal(0, 1, (200, 2)), rng.normal(2, 1, (200, 2))])
    y = np.array([0] * 200 + [1] * 200, dtype=float)
    m = ev.fit(X, y)
    s = ev.apply(m, X)
    assert ev.auroc(s[:200], s[200:]) > 0.9
    test = [{"paper": f"p{i // 4}", "kind": "human" if i < 200 else ("generic", "from_notes", "humanised", "paraphrased")[i % 4]}
            for i in range(400)]
    out = ev.metrics(test, s, float(np.quantile(s[:200], 0.95)), reps=50)
    lo, hi = out["generic"]["auroc_ci"]
    assert lo <= out["generic"]["auroc"] <= hi and 0 <= out["false_alarm"] <= 0.1


def test_development_and_test_papers_never_overlap(monkeypatch):
    from benchmarks import ai_detection_eval as ev

    fake = [{"paper": f"p{i % 30}", "kind": "human" if i % 2 else "generic", "section": "intro", "text": f"t{i}", "old": i % 30 < 5,
             "writer": "", "words": 100, "key": f"k{i}"} for i in range(300)]
    monkeypatch.setattr(ev, "rows", lambda: [dict(r) for r in fake])
    monkeypatch.setattr(ev, "cached_scores", lambda: {r["key"]: {} for r in fake})
    rs = ev.table()
    dev = {r["paper"] for r in rs if r["split"] == "dev"}
    test = {r["paper"] for r in rs if r["split"] == "test"}
    assert dev and test and not dev & test
    assert all(r["split"] == "dev" for r in rs if r["old"])  # the old calibration papers measured the old detector


def test_human_passages_are_labelled_by_section():
    from benchmarks import ai_detection_data as data

    assert [data.kind_of(h) for h in ("Introduction", "Related Work", "Proposed Method", "Experimental Results", "Conclusions")] == \
        ["intro", "related", "method", "results", "discussion"]
    para = " ".join(["We describe the setting in plain words and say why it matters to the reader here."] * 8)
    tex = (f"\\begin{{document}}\\begin{{abstract}}{para}\\end{{abstract}}\\section{{Introduction}}{para}\n\n"
           f"\\section{{Method}}{para}\\section{{References}}\\end{{document}}")
    found = data.sections(tex)
    assert [k for k, _ in found] == ["abstract", "intro", "method"]
    assert json.dumps(data.pick("x", found))  # serialisable, distinct kinds first
    assert {k for k, _ in data.pick("x", found)} == {"abstract", "intro", "method"}
