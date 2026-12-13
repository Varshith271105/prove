"""Desk checks read from the PDF, section order, figure placement and the fixes that go with them."""
import pymupdf

from prove.formatting import check as desk, fix

PARA = "This paragraph is ordinary prose about the method and nothing else at all.\n\n"


def _paper(body):
    return "\\documentclass{article}\n\\usepackage{hyperref}\n\\begin{document}\n" + body + "\\end{document}\n"


def _figure(label):
    return f"\\begin{{figure}}\n\\includegraphics{{a.png}}\n\\caption{{A figure.}}\\label{{{label}}}\n\\end{{figure}}\n\n"


def test_float_far_from_its_mention_is_moved_next_to_it():
    tex = _paper(_figure("fig:a") + PARA * 6 + "As \\cref{fig:a} shows, it works.\n\n" + PARA + "\\section{Conclusion}\nDone.\n\n")
    assert desk.float_placement(tex) == ["figure 'A figure.' is 7 paragraphs before its first mention"]
    fixed = fix.place_floats(tex)
    assert desk.float_placement(fixed) == []
    assert fixed.index("As \\cref{fig:a}") < fixed.index("\\begin{figure}") < fixed.index("\\section{Conclusion}")
    assert fixed.count("\\begin{figure}") == 1 and fix.place_floats(fixed) == fixed


def test_float_after_the_conclusion_is_flagged_and_moved_back():
    tex = _paper("See \\ref{fig:b}.\n\n" + PARA + "\\section{Conclusion}\nDone.\n\n" + _figure("fig:b"))
    assert "comes after the conclusion" in desk.float_placement(tex)[0]
    fixed = fix.place_floats(tex)
    assert desk.float_placement(fixed) == [] and fixed.index("\\begin{figure}") < fixed.index("\\section{Conclusion}")


def test_a_float_mentioned_only_in_another_caption_is_left_alone():
    tex = _paper(_figure("fig:c") + PARA * 6 + "\\begin{table}\\caption{Compare \\ref{fig:c}.}\\label{tab:x}\\end{table}\n\nSee \\ref{tab:x}.\n\n")
    assert fix.place_floats(tex) == tex


def test_pdf_author_field_is_cleared_once():
    tex = _paper("Text.\n").replace("\\usepackage{hyperref}", "\\usepackage[pdfauthor={Jane Doe}]{hyperref}")
    once = fix.clear_pdf_author(tex)
    assert "Jane Doe" not in once and fix.clear_pdf_author(once) == once


def test_section_order_and_missing_content():
    tex = _paper("\\section{Introduction}\nA.\n\\section{Conclusion}\nB.\n\\section{Method}\nC.\n")
    checks = {c["id"]: c for c in desk.check(tex, "iclr2025")}
    assert checks["section_order"]["status"] == "fail" and "Method comes before Conclusion" not in checks["section_order"]["where"]
    assert checks["section_order"]["where"] == ["Conclusion comes before Method"] or checks["section_order"]["where"][0].startswith("Method")
    body = _paper("Results improve by a wide margin on every benchmark we tried, with $x=3$ and \\cite{a} too.\n")
    assert desk.missing_from_pdf(body, "results improve by a wide margin on every benchmark we tried with x 3 and [1] too")[0] == []
    assert desk.missing_from_pdf(body, "an unrelated page")[0]


def test_pdf_layout_reads_columns_font_and_line_numbers(tmp_path):
    pdf = tmp_path / "p.pdf"
    doc = pymupdf.open()
    for _ in range(2):
        page = doc.new_page(width=612, height=792)
        for row in range(30):
            y = 80 + row * 20
            page.insert_text((60, y), "left column prose that is long enough here", fontsize=10)
            page.insert_text((330, y), "right column prose that is long enough too", fontsize=10)
            page.insert_text((20, y), str(row + 1), fontsize=7)
    doc.set_metadata({"author": "Jane Doe"})
    doc.save(pdf)
    layout = desk.pdf_layout(pdf)
    assert layout == {"columns": 2, "font_size": 10.0, "line_numbers": True, "author": "Jane Doe"}


def test_review_is_reused_only_when_the_words_are_unchanged(tmp_path, monkeypatch):
    from prove.lab import venue_review

    calls = []
    monkeypatch.setattr(venue_review, "measure", lambda tex, form, **k: calls.append(tex) or {"rating": len(calls)})
    form = {"venue": "X"}
    tex = _paper("We show it works.\n\n" + _figure("fig:a"))
    layout_only = tex.replace("\\includegraphics{a.png}", "\\includegraphics[width=0.5\\linewidth]{a.png}").replace("works.\n\n", "works.\n\n\\vspace{2pt}\n")
    assert venue_review.measure_reusing(tmp_path, tex, form)["rating"] == 1
    again = venue_review.measure_reusing(tmp_path, layout_only, form)
    assert again["rating"] == 1 and again["reused"] and len(calls) == 1
    assert venue_review.measure_reusing(tmp_path, tex.replace("works", "fails"), form)["rating"] == 2
    assert venue_review.measure_reusing(tmp_path, tex, {"venue": "Y"})["rating"] == 3
