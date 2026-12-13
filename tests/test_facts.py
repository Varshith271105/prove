"""Guards against the three defects found in the first real paper."""
from prove import latex
from prove.agents import facts, review

DOC = r"\begin{document}" + "\n"


def test_percent_after_a_number_no_longer_swallows_the_line():
    body = r"Jaccard drops from 43.43% to 33.05\% here." + "\n% a real comment\n"
    fixed = r"Jaccard drops from 43.43\% to 33.05\% here." + "\n% a real comment\n"
    assert latex.sanitize(DOC + body) == DOC + fixed


def test_circled_digits_the_font_cannot_draw_become_plain_numbers():
    assert "Settings (1) to (10)" in latex.sanitize(DOC + "Settings ① to ⑩")


def test_new_numbers_finds_invented_measurements_but_not_layout_values():
    tex = DOC + r"\includegraphics[width=0.9\linewidth]{a}\vspace{-1.5em}" + "\n" \
        + r"We reach 43.43\% with 12.4M parameters at 28.4 FPS."
    assert latex.new_numbers(tex, "Seen J: 43.43") == ["12.4", "28.4"]


def test_added_sentences_are_only_the_ones_the_revision_wrote():
    old = DOC + "We freeze SAM. It works well."
    new = DOC + "We freeze SAM. We use a Whisper audio encoder. It works well."
    assert facts.added_sentences(old, new) == ["We use a Whisper audio encoder."]


def test_review_scores_given_as_words_are_not_zero():
    got = review.scores({"Originality": "high", "Soundness": "Good", "Quality": "3 (high)",
                         "Clarity": "very high", "Overall": 8})
    assert [got[k] for k in ("Originality", "Soundness", "Quality", "Clarity", "Overall")] == [3, 3, 3, 4, 8]


def test_layout_fix_that_deletes_content_is_detected():
    from prove import latex
    full = "\\begin{document}\n" + "\\section{A}\n" + "word " * 400 + "\\section{B}\n" + "word " * 400
    assert latex.shrank(full, "\\begin{document}\n\\section{A}\nword word\n")
    assert latex.shrank(full, full.replace(r"\section{B}", ""))
    assert not latex.shrank(full, full.replace("word word ", "", 10))
