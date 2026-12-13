"""Importing a paper the author already has: Word, PDF and LaTeX come across as written."""
import json
import zipfile
from pathlib import Path

import pymupdf
import pytest

from prove import importer, latex
from prove.formatting import move

PROSE = "Exam anxiety is common in first-year courses and affects how well students perform in every subject they take"


def _docx(path):
    import docx

    d = docx.Document()
    d.add_paragraph("Peer Tutoring and Exam Anxiety", style="Title")
    d.add_paragraph("Asha Rao, Department of Chemistry, Example University")
    d.add_heading("Abstract", 1)
    d.add_paragraph("We study whether peer tutoring lowers exam anxiety in 84 students [1].")
    d.add_paragraph("Keywords: peer tutoring, anxiety")
    d.add_heading("1. Introduction", 1)
    d.add_paragraph(f"{PROSE} [1], [2-3]. Table 1 lists the groups and x² matters.")
    d.add_paragraph("Table 1: Groups.", style="Caption")
    table = d.add_table(rows=2, cols=2)
    for i, row in enumerate([("Group", "N"), ("Tutored", "42")]):
        for j, value in enumerate(row):
            table.cell(i, j).text = value
    d.add_heading("References", 1)
    for ref in ['[1] A. Smith and B. Lee, "Test anxiety in undergraduate science," J. Chem. Educ., 2013.',
                '[2] C. Wong, "Peer tutoring at scale," in Proc. L@S, 2019.', "[3] D. Patel. Anxiety and performance. Ed. Psych. Rev., 2020."]:
        d.add_paragraph(ref)
    d.save(path)


def test_word_paper_comes_across_and_moves_to_a_venue(tmp_path):
    _docx(tmp_path / "paper.docx")
    result = importer.import_paper(tmp_path / "paper.docx", tmp_path)
    run = Path(result["dir"])
    tex = (run / "final_paper.tex").read_text(encoding="utf-8")
    assert "\\title{Peer Tutoring and Exam Anxiety}" in tex and "\\begin{abstract}" in tex
    assert move.authors_of(tex) == [("Asha Rao", "Department of Chemistry, Example University")]
    assert "\\cite{ref1}, \\cite{ref2,ref3}" in tex and "Table~\\ref{tab:1}" in tex and "x$^{2}$" in tex
    assert "\\begin{longtable}" not in tex and "\\section{Introduction}" in tex
    bib = (run / "latex_writeup" / "references.bib").read_text(encoding="utf-8")
    assert "author = {A. Smith and B. Lee}" in bib and "title = {Test anxiety in undergraduate science}" in bib
    assert json.loads((run / "job.json").read_text())["status"] == "done" and (run / "final_paper.pdf").exists()
    assert PROSE.split()[0] in latex.pdf_text(run / "final_paper.pdf")
    moved = move.move(run, "iciptm2027", outputs=tmp_path, use_models=False)
    new = (Path(moved["dir"]) / "final_paper.tex").read_text(encoding="utf-8")
    assert "IEEEtran" in new and "\\cite{ref2,ref3}" in new and "begin{IEEEkeywords}" in new


def test_moves_into_journal_templates_keep_authors_and_keywords(tmp_path):
    from prove.formatting import move

    _docx(tmp_path / "paper.docx")
    run = Path(importer.import_paper(tmp_path / "paper.docx", tmp_path)["dir"])
    els = move.move(run, "elsevier-journal", outputs=tmp_path, use_models=False)
    tex = (Path(els["dir"]) / "final_paper.tex").read_text(encoding="utf-8")
    assert "\\author[1]{Asha Rao}" in tex and "\\affiliation[1]{organization={Department of Chemistry, Example University}}" in tex
    assert "First Author" not in tex and "\\sep" in tex and (Path(els["dir"]) / "final_paper.pdf").exists()
    ieee = move.move(run, "ieee-transactions", outputs=tmp_path, use_models=False)
    tex = (Path(ieee["dir"]) / "final_paper.tex").read_text(encoding="utf-8")
    assert "\\thanks{Asha Rao is with Department of Chemistry, Example University.}" in tex and "IEEEauthorblockN" not in tex
    back = move.move(els["dir"], "iciptm2027", outputs=tmp_path, use_models=False)  # out of elsarticle again
    assert back["authors"] == [{"name": "Asha Rao", "affiliation": "Department of Chemistry, Example University"}]
    assert move.move(ieee["dir"], "iciptm2027", outputs=tmp_path, use_models=False)["authors"][0]["name"] == "Asha Rao"


def _pdf(path):
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    page.insert_text((72, 80), "A Study of Tutoring", fontsize=18)
    page.insert_text((72, 110), "Asha Rao", fontsize=10)
    page.insert_text((72, 124), "Example University", fontsize=8)
    page.insert_text((72, 150), "Abstract. We study tutoring and find that it helps students a lot here.", fontsize=9)
    page.insert_text((72, 180), "1 Introduction", fontsize=12, fontname="hebo")
    page.insert_text((72, 200), PROSE[:70], fontsize=10)
    page.insert_text((72, 214), PROSE[70:] + " [1].", fontsize=10)
    page.insert_text((72, 240), "References", fontsize=12, fontname="hebo")
    page.insert_text((72, 260), "[1] A. Smith. Test anxiety in undergraduate science. J. Chem. Educ., 2013.", fontsize=9)
    doc.save(path)


def test_pdf_paper_keeps_its_text_structure_and_references(tmp_path):
    _pdf(tmp_path / "paper.pdf")
    result = importer.import_paper(tmp_path / "paper.pdf", tmp_path)
    tex = (Path(result["dir"]) / "final_paper.tex").read_text(encoding="utf-8")
    assert "\\title{A Study of Tutoring}" in tex and "\\section{Introduction}" in tex
    assert "\\begin{abstract}" in tex and "\\cite{ref1}" in tex and result["references"] == 1
    assert ("Asha Rao", "Example University") in move.authors_of(tex)
    assert any("PDF" in n for n in result["notes"])


def test_latex_project_zip_is_flattened_with_figures_and_bib(tmp_path):
    project = tmp_path / "zipped"
    (project / "img").mkdir(parents=True)
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 20, 20), 0)
    pix.save(str(project / "img" / "plot.png"))
    (project / "intro.tex").write_text(f"\\section{{Introduction}}\n{PROSE} \\cite{{smith}}.\n", encoding="utf-8")
    (project / "refs.bib").write_text("@article{smith, title={Test anxiety}, author={Smith, A.}, journal={J}, year={2013}}\n", encoding="utf-8")
    (project / "main.tex").write_text(
        "\\documentclass{article}\n\\usepackage{graphicx}\n\\graphicspath{{img/}}\n\\title{T}\n\\begin{document}\n\\maketitle\n"
        "\\input{intro}\n\\includegraphics[width=2cm]{plot}\n\\bibliographystyle{plain}\n\\bibliography{refs}\n\\end{document}\n", encoding="utf-8")
    archive = tmp_path / "paper.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        for file in project.rglob("*"):
            zf.write(file, file.relative_to(project).as_posix())
    result = importer.import_paper(archive, tmp_path)
    run = Path(result["dir"])
    tex = (run / "final_paper.tex").read_text(encoding="utf-8")
    assert PROSE in tex and "\\includegraphics[width=2cm]{figures/img_plot.png}" in tex and "\\bibliography{references}" in tex
    assert (run / "latex_writeup" / "figures" / "img_plot.png").exists()
    assert "@article{smith" in (run / "latex_writeup" / "references.bib").read_text(encoding="utf-8")
    assert result["notes"] == []


def test_zip_with_a_path_outside_its_folder_is_refused(tmp_path):
    archive = tmp_path / "bad.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("../escape.tex", "x")
    with pytest.raises(importer.ImportError_, match="outside"):
        importer.import_paper(archive, tmp_path)
    assert not (tmp_path.parent / "escape.tex").exists() and not list(tmp_path.glob("imported_*"))


def test_reference_parsing_and_citation_linking():
    assert importer.split_reference('A. Smith and B. Lee, "Test anxiety," J. Chem., 2013.')["title"] == "Test anxiety"
    apa = importer.split_reference("Smith, A., & Lee, B. (2013). Test anxiety in science. Journal of X, 4, 1-9.")
    assert apa["title"] == "Test anxiety in science" and apa["year"] == "2013" and importer.bib_authors(apa["authors"]) == "Smith, A. and Lee, B."
    assert importer.link_numeric("as in [1, 3-4] and [9]", {1, 3, 4}) == "as in \\cite{ref1,ref3,ref4} and [9]"
    refs = [("ref1", "Smith, A., & Lee, B. (2013). Test anxiety. J."), ("ref2", "Wong, C. (2019). Tutoring at scale. P.")]
    body = importer.link_author_year("Prior work (Smith & Lee, 2013; Wong, 2019) and Wong (2019) agree; (Nobody, 2001) not.", refs)
    assert body == "Prior work \\citep{ref1,ref2} and \\citet{ref2} agree; (Nobody, 2001) not."


def test_word_export_keeps_every_sentence_numbers_and_references(tmp_path):
    from prove import word

    _docx(tmp_path / "paper.docx")
    run = Path(importer.import_paper(tmp_path / "paper.docx", tmp_path)["dir"])
    result = word.export(run)
    assert result["missing"] == [] and result["checked"] > 0
    import pypandoc

    import subprocess

    text = subprocess.run([pypandoc.get_pandoc_path(), result["path"], "-t", "plain", "--wrap=none"], capture_output=True).stdout.decode("utf-8").replace("\u00a0", " ")
    assert "Table 1 lists" in text and "Table 1: Groups" in text and "[1], [2, 3]" in text and text.count("Keywords") == 1
    assert "A. Smith and B. Lee" in text and "2013, 2013" not in text
    assert "Test anxiety in undergraduate science" in text and "??" not in text


def test_word_numbers_match_latex():
    from prove import word

    body = (r"\section{A}\label{sec:a} \begin{equation}x\label{eq:1}\end{equation} a \\ b "
            r"\begin{align}y\\z\label{eq:2}\end{align}\begin{figure}\caption{c}\label{fig:x}\end{figure}"
            r"\subsection{B}\label{sec:b}\appendix\section{C}\label{sec:c}")
    numbers = word.numbers_of(body)
    assert word.fill_references(r"\cref{fig:x}, \ref{sec:b}, \eqref{eq:2}, \Cref{sec:c}", numbers) == "Figure 1, 1.1, (3), Section A"
