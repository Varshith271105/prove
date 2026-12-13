"""Any document as notes: read, never rewritten, and every reading from an image checked against the text."""
import json

import pytest

from prove import intake, pdfvision


def _deck(path, picture):
    from pptx import Presentation
    from pptx.chart.data import CategoryChartData
    from pptx.enum.chart import XL_CHART_TYPE
    from pptx.util import Inches

    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[1])
    slide.shapes.title.text = "Results"
    slide.placeholders[1].text_frame.text = "Accuracy 91.2 vs 88.4"
    slide.notes_slide.notes_text_frame.text = "Five seeds were used."
    second = prs.slides.add_slide(prs.slide_layouts[5])
    second.shapes.title.text = "Ablation"
    data = CategoryChartData()
    data.categories = ["Full", "No attention"]
    data.add_series("Accuracy", (91.2, 87.5))
    second.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(1), Inches(1.5), Inches(4), Inches(3), data)
    table = second.shapes.add_table(2, 2, Inches(6), Inches(1.5), Inches(3), Inches(1)).table
    for r, row in enumerate([["Model", "F1"], ["Ours", "0.874"]]):
        for c, value in enumerate(row):
            table.cell(r, c).text = value
    second.shapes.add_picture(str(picture), Inches(1), Inches(5), Inches(3))
    prs.save(path)


def _picture(path):
    import pymupdf

    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 300, 200), 0)
    pix.clear_with(200)
    pix.save(str(path))


def test_slides_give_text_chart_numbers_tables_notes_and_pictures(tmp_path):
    _picture(tmp_path / "chart.png")
    _deck(tmp_path / "talk.pptx", tmp_path / "chart.png")
    result = intake.read(tmp_path / "talk.pptx", tmp_path / "out")
    text = result["text"]
    assert text.startswith("## From talk.pptx") and "### Slide 1: Results" in text and "Accuracy 91.2 vs 88.4" in text
    assert "| Full | 91.2 |" in text and "| No attention | 87.5 |" in text  # the numbers behind the chart
    assert "| Ours | 0.874 |" in text and "Speaker notes: Five seeds were used." in text
    assert len(result["images"]) == 1 and (tmp_path / "out" / result["images"][0]["file"]).exists()


def test_word_keeps_title_figure_captions_and_merged_tables(tmp_path):
    from docx import Document
    from docx.shared import Inches

    _picture(tmp_path / "plot.png")
    doc = Document()
    doc.add_heading("A Study of Tutoring", 0)
    doc.add_paragraph("Anxiety fell by 12% [1].")
    doc.add_picture(str(tmp_path / "plot.png"), width=Inches(3))
    table = doc.add_table(rows=3, cols=3)
    table.cell(0, 0).merge(table.cell(0, 1)).text = "Accuracy"
    table.cell(0, 2).text = "F1"
    for r, row in enumerate([["Ours", "91.2", "0.87"], ["Base", "88.4", "0.85"]], 1):
        for c, value in enumerate(row):
            table.cell(r, c).text = value
    doc.save(tmp_path / "paper.docx")
    result = intake.read(tmp_path / "paper.docx", tmp_path / "out")
    text = result["text"]
    assert "# A Study of Tutoring" in text and "fell by 12% [1]" in text and "\\[" not in text
    assert "| Accuracy | Accuracy | F1 |" in text and "| Ours | 91.2 | 0.87 |" in text
    assert len(result["images"]) == 1 and "[Figure: paper_image1.png" in text


def test_pdf_text_and_data_and_old_formats(tmp_path):
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), "We reached 87.4% accuracy on 1200 manuscripts.", fontsize=10)
    doc.save(tmp_path / "report.pdf")
    result = intake.read(tmp_path / "report.pdf", tmp_path / "out", use_vision=False)
    assert "87.4% accuracy on 1200 manuscripts" in result["text"] and result["kind"] == "pdf"
    (tmp_path / "runs.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    assert intake.read(tmp_path / "runs.csv", tmp_path / "out")["data"] is True
    (tmp_path / "old.doc").write_bytes(b"x")
    with pytest.raises(intake.IntakeError, match="docx"):
        intake.read(tmp_path / "old.doc", tmp_path / "out")


def test_equation_reading_must_match_the_text_layer():
    printed = "L = ∑ N i=1 α i x 2 i (3)"
    assert pdfvision.equation_agrees(r"L = \sum_{i=1}^{N} \alpha_i x_i^2", printed)
    assert not pdfvision.equation_agrees(r"L = \sum_{i=1}^{N} \alpha_i x_i^3", printed)  # a misread exponent
    assert not pdfvision.equation_agrees(r"L = \sum_{i=1}^{N} \beta_i x_i^2", printed)  # a misread symbol
    assert pdfvision.equation_agrees(r"\varphi(x) = \log x", "φ(x) = log x")


def test_table_reading_may_not_invent_or_drop_numbers():
    area = "Model Acc F1 Ours 91.2 0.87 Base 88.4 0.85"
    assert pdfvision.table_agrees([["Model", "Acc", "F1"], ["Ours", "91.2", "0.87"], ["Base", "88.4", "0.85"]], area)
    assert not pdfvision.table_agrees([["Model", "Acc"], ["Ours", "91.3"], ["Base", "88.4"]], area)  # invented
    assert not pdfvision.table_agrees([["Model", "Acc"], ["Ours", "91.2"]], area)  # three numbers dropped


class _Router:
    def __init__(self, answer):
        self.answer = answer

    def generate(self, role, parts, parse=None, **_):
        return parse(json.dumps(self.answer))


def test_reader_keeps_a_matching_equation_and_refuses_a_wrong_one(tmp_path):
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page()
    rect = pymupdf.Rect(72, 72, 300, 100)
    good = pdfvision.Reader(router=_Router({"latex": r"E = m c^2"}))
    assert good.equation(page, rect, "E = mc 2") == "E = m c^2"
    bad = pdfvision.Reader(router=_Router({"latex": r"E = m c^3"}))
    assert bad.equation(page, rect, "E = mc 2") is None and bad.refused == 1
    assert "did not match" in pdfvision.describe(bad)
