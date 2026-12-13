from prove import evaluate


def test_citation_metrics():
    gt = {"all_ids": ["a", "b", "c", "d"], "p0_ids": ["a", "b"], "p1_ids": ["c", "d"]}
    out = evaluate.citation_metrics(gt, {"all_ids": ["a", "c", "x", None]})
    assert out["overall_precision"] == 2 / 3
    assert out["overall_recall"] == 0.5
    assert out["p0_recall"] == 0.5 and out["p1_recall"] == 0.5


def test_side_by_side_combines_both_orderings():
    # second rating saw the papers swapped, so its "paper_2" is our first paper
    assert evaluate.combine("paper_1", "paper_2") == {"five_point": 2.0, "three_point": "paper_a"}
    assert evaluate.combine("paper_1", "paper_1") == {"five_point": 1.0, "three_point": "tie"}
    assert evaluate.combine("tie", "paper_1") == {"five_point": 0.5, "three_point": "paper_b"}


def test_reference_section_is_extracted():
    text = "intro cites [1]\nReferences\n[1] A. Title. 2020.\n"
    assert evaluate.references_text(text).strip().startswith("[1] A. Title")
