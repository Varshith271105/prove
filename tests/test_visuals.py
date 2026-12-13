import json

from prove import visuals
from prove.visuals import charts, diagrams, style

NOTES = "The first call used 1,873 live tokens and the second reused 2,168 tokens. There were 131 sentences."

DIAGRAM = {"kind": "diagram", "direction": "LR", "nodes": [
    {"id": "a", "label": "Outline", "group": "engine"}, {"id": "b", "label": "Literature", "group": "engine"},
    {"id": "c", "label": "Writing", "group": "engine"}, {"id": "x", "label": "Ghost"}],
    "edges": [{"from": "a", "to": "b"}, {"from": "b", "to": "c", "label": "papers"}, {"from": "c", "to": "nowhere"},
              {"from": "c", "to": "a", "label": "revise"}]}


def test_diagram_is_drawn_and_unknown_arrows_are_dropped(tmp_path):
    spec = diagrams.clean(DIAGRAM)
    assert all(e["to"] != "nowhere" for e in spec["edges"])
    ok, why = diagrams.render(DIAGRAM, tmp_path / "d.png", 3.4)
    assert ok, why
    assert (tmp_path / "d.png").stat().st_size > 2000


def test_a_diagram_without_arrows_is_refused(tmp_path):
    ok, why = diagrams.render({"nodes": [{"id": "a", "label": "A"}, {"id": "b", "label": "B"}], "edges": []}, tmp_path / "d.png", 3.4)
    assert not ok and "arrow" in why


def test_cycles_do_not_hang_the_layout():
    nodes = [{"id": k, "label": k} for k in "abc"]
    edges = [{"from": "a", "to": "b"}, {"from": "b", "to": "c"}, {"from": "c", "to": "a"}]
    depth, back = diagrams.layers_of(nodes, edges)
    assert depth == {"a": 0, "b": 1, "c": 2} and back == {("c", "a")}


def test_chart_with_numbers_from_the_notes_is_drawn(tmp_path):
    spec = {"kind": "bar", "categories": ["First", "Second"], "series": [{"name": "Live", "values": [1873, 0]},
                                                                     {"name": "Reused", "values": [0, 2168]}]}
    ok, why = charts.render(spec, NOTES, tmp_path / "c.png", 3.4)
    assert ok, why


def test_chart_with_an_invented_number_is_refused(tmp_path):
    spec = {"kind": "bar", "categories": ["a", "b"], "series": [{"name": "x", "values": [1873, 4000]}]}
    ok, why = charts.render(spec, NOTES, tmp_path / "c.png", 3.4)
    assert not ok and "4000" in why and not (tmp_path / "c.png").exists()


def test_numbers_are_compared_by_value_not_spelling():
    assert charts.norm("13,214") == "13214" and charts.norm("0.50") == "0.5"


def test_column_width_follows_the_template():
    assert style.widths("\\documentclass[conference]{IEEEtran}")[0] == 3.4
    assert style.widths("\\documentclass{svproc}")[0] == 5.0


class Planner:
    def __init__(self, figures):
        self.figures = figures

    def generate(self, role, parts, **kw):
        return kw["parse"](json.dumps({"figures": self.figures}))


def test_planner_draws_good_figures_and_skips_invented_ones(tmp_path, monkeypatch):
    good_chart = {"id": "tokens", "kind": "bar", "caption": "Tokens in 2 calls.", "title": "Token use", "categories": ["one", "two"],
                  "series": [{"name": "Live", "values": [1873, 0]}]}
    bad_chart = {"id": "made_up", "kind": "bar", "title": "Made up", "categories": ["a", "b"], "series": [{"name": "s", "values": [99, 98]}]}
    diagram = {**DIAGRAM, "id": "flow", "title": "Workflow", "caption": "The stages of the pipeline."}
    monkeypatch.setattr(visuals, "get_router", lambda: Planner([good_chart, bad_chart, diagram]))
    made = visuals.run("idea", NOTES, tmp_path / "figs", tmp_path / "specs")
    assert [m["figure_id"] for m in made] == ["tokens", "flow"]
    assert made[0]["caption"] == "Token use"  # the caption had a number of its own, so the title is used
    assert made[1]["caption"] == "The stages of the pipeline."
    assert (tmp_path / "specs" / "flow.json").exists() and not (tmp_path / "figs" / "made_up.png").exists()


DRAFT = r"""\documentclass{article}
\begin{document}
\section{Method}
\begin{figure}[h]
\centering
\rule{\linewidth}{4cm}
\caption{Architectural pipeline of the system.}
\label{fig:arch}
\end{figure}
\section{Conclusion}
Done.
\begin{thebibliography}{1}
\bibitem{x} Invented.
\end{thebibliography}
\bibliography{references}
\end{document}
"""


def test_placeholder_boxes_are_replaced_by_the_real_figures(tmp_path):
    from prove import figures_in_tex
    (tmp_path / "system_architecture.png").write_bytes(b"x")
    (tmp_path / "token_usage.png").write_bytes(b"x")
    figures = [{"name": "token_usage.png", "caption": "Token use."},
               {"name": "system_architecture.png", "caption": "The system architecture."}]
    out = figures_in_tex.place_figures(DRAFT, figures, tmp_path)
    assert r"\rule" not in out and "thebibliography" not in out
    assert out.index("system_architecture.png") < out.index(r"\section{Conclusion}")  # matched by meaning, not order
    assert r"\label{fig:arch}" in out and "The system architecture." in out
    assert "token_usage.png" in out and out.index("token_usage.png") < out.index(r"\section{Conclusion}")
    assert figures_in_tex.place_figures(out, figures, tmp_path) == out  # a second pass changes nothing
