"""Markdown and plain-text notes and papers: read as notes (intake) and imported as papers (importer)."""
import json
from pathlib import Path

import pytest

from prove import importer, intake, latex

PROSE = "Peer tutoring lowered exam anxiety in all four first-year chemistry sections we followed over two terms"

MARKDOWN = f"""---
title: "Peer Tutoring and Exam Anxiety"
author:
  - Asha Rao
  - Ben Lee
abstract: We study whether peer tutoring lowers exam anxiety in 84 students.
---

# Introduction

{PROSE} [1]. The effect was 12.5% with $p < 0.05$ and costs were about \\$40 per student.

- tutors met weekly
- sessions lasted *one hour*

## Setting

Students & tutors met in a lab_room.

```{{=latex}}
\\input{{/etc/passwd}}
```

<script>alert(1)</script>

![A chart](results/figure1.png)

# References

[1] A. Smith and B. Lee, "Test anxiety in undergraduate science," J. Chem. Educ., 2013.
"""

TEXT = f"""Peer Tutoring and Exam Anxiety

Asha Rao, Department of Chemistry, Example University

Abstract: We study whether peer tutoring lowers exam anxiety in 84 students.

1. Introduction

{PROSE} [1].
This line was wrapped by hand and continues the paragraph.

2. Method

2.1 Participants

Eighty-four students took part; 42 were tutored & 42 were not (50% each).

RESULTS

- anxiety fell in the tutored group
- grades rose slightly

References

[1] A. Smith and B. Lee, "Test anxiety in undergraduate science,"
    J. Chem. Educ., 2013.
[2] C. Wong, "Peer tutoring at scale," in Proc. L@S, 2019.
"""


def _import(tmp_path, name, content):
    source = tmp_path / name
    source.write_text(content, encoding="utf-8")
    result = importer.import_paper(source, tmp_path / "out")
    run = Path(result["dir"])
    return result, run, (run / "final_paper.tex").read_text(encoding="utf-8")


# --- import ------------------------------------------------------------------------------

def test_markdown_paper_imports_with_front_matter_sections_and_references(tmp_path):
    result, run, tex = _import(tmp_path, "paper.md", MARKDOWN)
    assert result["kind"] == "markdown"
    assert "\\title{Peer Tutoring and Exam Anxiety}" in tex
    assert "\\begin{abstract}" in tex and "84 students" in tex
    assert "Asha Rao" in tex and "Ben Lee" in tex
    assert "\\section{Introduction}" in tex and "\\subsection{Setting}" in tex
    assert "\\cite{ref1}" in tex and "\\begin{itemize}" in tex and "\\emph{one hour}" in tex
    bib = (run / "latex_writeup" / "references.bib").read_text(encoding="utf-8")
    assert "Test anxiety in undergraduate science" in bib
    assert (run / "final_paper.pdf").exists() and PROSE.split()[0] in latex.pdf_text(run / "final_paper.pdf")
    assert json.loads((run / "job.json").read_text())["status"] == "done"


def test_markdown_raw_tex_and_html_never_become_latex_commands(tmp_path):
    _, _, tex = _import(tmp_path, "paper.md", MARKDOWN)
    assert "\\input{/etc/passwd}" not in tex  # a raw LaTeX block is text, or dropped, never a command
    assert "<script>" not in tex
    assert "includegraphics{results/figure1.png}" not in tex  # a picture outside the upload is left out, with a note


def test_markdown_with_one_top_heading_uses_it_as_the_title(tmp_path):
    _, _, tex = _import(tmp_path, "notes.markdown",
                        f"# Sparse Attention for Long Documents\n\n## Introduction\n\n{PROSE}.\n\n## Results\n\nIt worked in 3 of 4 runs.\n")
    assert "\\title{Sparse Attention for Long Documents}" in tex
    assert "\\section{Introduction}" in tex and "\\section{Results}" in tex


def test_plain_text_paper_imports_with_headings_lists_and_references(tmp_path):
    result, run, tex = _import(tmp_path, "paper.txt", TEXT)
    assert result["kind"] == "text"
    assert "\\title{Peer Tutoring and Exam Anxiety}" in tex
    assert "\\begin{abstract}" in tex
    assert "\\section{Introduction}" in tex and "\\section{Method}" in tex and "\\subsection{Participants}" in tex
    assert "\\section{RESULTS}" in tex and "\\begin{itemize}" in tex
    assert "wrapped by hand and continues the paragraph" in tex.replace("\n", " ")
    assert "42 were tutored \\& 42" in tex and "50\\%" in tex  # special characters escaped
    bib = (run / "latex_writeup" / "references.bib").read_text(encoding="utf-8")
    assert "Test anxiety in undergraduate science" in bib and "Peer tutoring at scale" in bib
    assert "\\cite{ref1}" in tex
    assert (run / "final_paper.pdf").exists()


def test_text_headings_are_recognised_but_sentences_are_not():
    assert importer._text_heading(["3.2 Ablation Study"]) == (2, "3.2 Ablation Study")
    assert importer._text_heading(["Conclusion:"]) == (1, "Conclusion")
    assert importer._text_heading(["Method", "------"]) == (2, "Method")
    assert importer._text_heading(["We ran 3 seeds."]) is None
    assert importer._text_heading(["1. Smith, J. A study of things."], in_references=True) is None
    assert importer._text_heading(["This is a long line that goes on and on with many words in it today"]) is None


def test_empty_text_and_unknown_suffixes_are_refused(tmp_path):
    (tmp_path / "empty.txt").write_text("\n\n  \n", encoding="utf-8")
    with pytest.raises(importer.ImportError_, match="no text"):
        importer.import_paper(tmp_path / "empty.txt", tmp_path / "out")
    (tmp_path / "paper.rtf").write_text("{\\rtf1}", encoding="utf-8")
    with pytest.raises(importer.ImportError_, match="import takes"):
        importer.import_paper(tmp_path / "paper.rtf", tmp_path / "out")
    assert not list((tmp_path / "out").glob("imported_*")) if (tmp_path / "out").exists() else True


# --- intake (notes) --------------------------------------------------------------------------

def test_markdown_notes_are_kept_as_written_and_linked_pictures_are_named(tmp_path):
    notes = tmp_path / "notes.md"
    notes.write_bytes("# Results\r\n\r\nAccuracy 91.2 vs 88.4.\r\n\r\n![plot](figs/acc.png) ![](https://x.org/b.jpg)\r\n".encode())
    result = intake.read(notes, tmp_path / "out")
    assert result["kind"] == "text"
    assert result["text"].startswith("## From notes.md\n\n# Results\n\nAccuracy 91.2 vs 88.4.")
    assert "\r" not in result["text"]
    assert any("acc.png" in n and "b.jpg" in n for n in result["notes"])


def test_plain_text_notes_in_other_encodings_are_read(tmp_path):
    (tmp_path / "log.txt").write_bytes("Température 21 °C, résultat 0.874".encode("cp1252"))
    assert "Température 21 °C" in intake.read(tmp_path / "log.txt", tmp_path / "out")["text"]
    (tmp_path / "wide.txt").write_bytes("Seeds: 5".encode("utf-16"))
    assert "Seeds: 5" in intake.read(tmp_path / "wide.txt", tmp_path / "out")["text"]


def test_a_binary_file_renamed_to_text_is_refused_with_a_reason(tmp_path):
    (tmp_path / "paper.txt").write_bytes(b"PK\x03\x04\x00\x00binary\x00stuff")
    with pytest.raises(intake.IntakeError, match="not a text file"):
        intake.read(tmp_path / "paper.txt", tmp_path / "out")
