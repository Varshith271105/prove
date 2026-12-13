import json

import pytest

from prove import figure_edit, latex

TEX = r"""\documentclass[conference]{IEEEtran}
\begin{document}
\begin{figure}[t]
\centering
\includegraphics[width=\linewidth]{figures/tokens.png}
\caption{Tokens used.}
\label{fig:tokens}
\end{figure}
\end{document}
"""
SPEC = {"id": "tokens", "kind": "bar", "title": "Tokens", "categories": ["a", "b"], "series": [{"name": "s", "values": [1873, 2168]}]}


STATE = {"ok": True}


@pytest.fixture()
def run(tmp_path, monkeypatch):
    work = tmp_path / "latex_writeup"
    (work / "figures").mkdir(parents=True)
    (tmp_path / "figure_specs").mkdir()
    (tmp_path / "raw_materials").mkdir()
    (tmp_path / "raw_materials" / "notes.md").write_text("We used 1,873 and 2,168 tokens.", encoding="utf-8")
    (tmp_path / "figure_specs" / "tokens.json").write_text(json.dumps(SPEC), encoding="utf-8")
    (work / "figures" / "tokens.png").write_bytes(b"old image")
    (work / "final_refined_paper.tex").write_text(TEX, encoding="utf-8")
    STATE["ok"] = True

    def fake_compile(workdir, name, lenient=False, timeout=600):
        if not STATE["ok"]:
            return None, "error: boom"
        pdf = workdir / f"{name}.pdf"
        pdf.write_bytes(b"%PDF fake")
        return pdf, ""

    monkeypatch.setattr(latex, "compile_tex", fake_compile)
    return tmp_path


def test_a_look_change_redraws_the_figure_and_the_caption_and_can_be_undone(run):
    figure_edit.apply(run, "tokens", {"kind": "hbar", "palette": "grayscale"}, "Tokens in two calls.")
    tex = (run / "latex_writeup" / "final_refined_paper.tex").read_text(encoding="utf-8")
    assert r"\caption{Tokens in two calls.}" in tex
    assert (run / "latex_writeup" / "figures" / "tokens.png").read_bytes() != b"old image"
    assert json.loads((run / "figure_specs" / "tokens.json").read_text())["kind"] == "hbar"
    assert (run / "final_paper.pdf").exists() and (run / "final_paper.tex").read_text(encoding="utf-8") == tex
    figure_edit.undo(run, "tokens")
    assert (run / "latex_writeup" / "figures" / "tokens.png").read_bytes() == b"old image"
    assert (run / "latex_writeup" / "final_refined_paper.tex").read_text(encoding="utf-8") == TEX
    assert json.loads((run / "figure_specs" / "tokens.json").read_text())["kind"] == "bar"


def test_the_data_of_a_chart_cannot_be_changed(run):
    with pytest.raises(figure_edit.EditError):
        figure_edit.apply(run, "tokens", {"series": [{"name": "s", "values": [9, 9]}]})
    with pytest.raises(figure_edit.EditError):
        figure_edit.apply(run, "tokens", {"kind": "pie"})
    assert (run / "latex_writeup" / "figures" / "tokens.png").read_bytes() == b"old image"


def test_a_change_that_breaks_the_paper_is_rolled_back(run):
    STATE["ok"] = False
    with pytest.raises(figure_edit.EditError):
        figure_edit.apply(run, "tokens", {"palette": "warm"}, "New caption.")
    assert (run / "latex_writeup" / "figures" / "tokens.png").read_bytes() == b"old image"
    assert (run / "latex_writeup" / "final_refined_paper.tex").read_text(encoding="utf-8") == TEX
    assert json.loads((run / "figure_specs" / "tokens.json").read_text()) == SPEC
    assert figure_edit.listing(run)[0]["versions"] == 0


def test_listing_says_what_can_be_changed(run):
    item = figure_edit.listing(run)[0]
    assert item["kind"] == "bar" and item["caption"] == "Tokens used." and "palette" in item["options"]
