"""The template checker: desk checks, the mechanical fixer, and moving a paper between venues."""
from prove.formatting import check as desk
from prove.formatting import detect, fix, move, rules_of, template_of
from prove.revise import policy

IEEE_BODY = r"""
\begin{abstract}
%s
\end{abstract}

\begin{IEEEkeywords}
alpha, beta, gamma
\end{IEEEkeywords}

\section{Introduction}
We study things \cite{a}. Results are in Table~\ref{tab:one}.

\begin{table}[t]
\centering
\begin{tabular}{|l|c|}
\hline
A & 1.5 \\
\hline
B & 2.5 \\
\hline
\end{tabular}
\caption{Numbers.}
\label{tab:one}
\end{table}

\begin{figure}[t]
\centering
\includegraphics[width=\linewidth]{figures/x.png}
\caption{A picture nobody mentions.}
\label{fig:x}
\end{figure}

\section{Related Work}
Others \citet{b} did this.
\section{Method}
\vspace{-3mm}
Method text.
\section{Experiments}
Experiment text.
\section{Conclusion}
Done.
\section*{Acknowledgments}
We thank the XYZ grant 12345.

\bibliographystyle{IEEEtran}
\bibliography{references}
"""


def ieee_paper(abstract_words=170, extra_preamble=""):
    template = template_of("iciptm2027")
    head = template.split("\\begin{document}")[0] + extra_preamble
    abstract = " ".join(["word"] * abstract_words)
    front = ("\\begin{document}\n\\title{A Title}\n\\author{\\IEEEauthorblockN{Ada Lovelace}\n"
             "\\IEEEauthorblockA{Analytical Society, London}\n\\and\n\\IEEEauthorblockN{Charles Babbage}\n"
             "\\IEEEauthorblockA{Analytical Society, London}}\n\\maketitle\n")
    return head + front + IEEE_BODY % abstract + "\\end{document}\n"


def by_id(checks):
    return {c["id"]: c for c in checks}


def test_rules_exist_for_every_venue_and_say_what_they_check():
    for venue in ("iciptm2027", "iccct2027", "cvpr2025", "iclr2025"):
        rules = rules_of(venue)
        assert rules["pages"]["max"] and rules["citations"] in ("numeric", "author-year")
    assert rules_of("cvpr2025")["anonymous"] and not rules_of("iciptm2027")["anonymous"]
    assert rules_of("iccct2027")["disclosure"] and rules_of("iccct2027")["pages"]["min"] == 10


def test_desk_check_finds_layout_hacks_and_venue_rule_breaks():
    tex = ieee_paper(abstract_words=230, extra_preamble="\\usepackage[margin=1cm]{geometry}\n")
    checks = by_id(desk.check(tex, "iciptm2027"))
    assert checks["layout_unchanged"]["status"] == "fail" and checks["layout_unchanged"]["fix"] == "auto"
    assert checks["no_squeezing"]["status"] == "fail"
    assert checks["abstract_length"]["status"] == "fail" and checks["abstract_length"]["fix"] == "agent"
    assert checks["caption_placement"]["status"] == "fail"
    assert checks["table_rules"]["status"] == "fail"
    assert checks["floats_referenced"]["status"] == "fail" and "picture nobody" in checks["floats_referenced"]["where"][0]
    assert checks["keywords"]["status"] == "pass" and checks["document_class"]["status"] == "pass"
    assert checks["page_limit"]["status"] == "unknown"  # no PDF: never a pass


def test_a_check_that_cannot_run_is_unknown_not_passed():
    checks = by_id(desk.check(ieee_paper(), "iccct2027"))
    assert checks["similarity"]["status"] == "unknown"
    assert checks["ai_disclosure"]["status"] == "fail"


def test_double_blind_venue_flags_names_and_acknowledgements():
    tex = ieee_paper()
    checks = by_id(desk.check(tex, "cvpr2025"))
    assert checks["anonymous_authors"]["status"] == "fail"
    assert checks["no_acknowledgements"]["status"] == "fail"


def test_log_problems_reads_undefined_references_and_margin_overruns():
    log = ("LaTeX Warning: Reference `fig:gone' on page 2 undefined on input line 40.\n"
           "LaTeX Warning: Citation `nobody' on page 1 undefined on input line 12.\n"
           "Overfull \\hbox (42.5pt too wide) in alignment at lines 3--5\n")
    refs, cites, wide = desk.log_problems(log, ["a", "b", "\\begin{tabular}{ll}", "x & y", "\\end{tabular}"])
    assert refs == ["fig:gone"] and cites == ["nobody"]
    assert wide[0]["points"] == 42.5 and wide[0]["lines"] == [3, 5] and "tabular" in wide[0]["text"]


def test_mechanical_fixes_change_layout_not_content():
    tex = ieee_paper(extra_preamble="\\usepackage[margin=1cm]{geometry}\n")
    checks = desk.check(tex, "iciptm2027")
    new, done = fix.mechanical(tex, "iciptm2027", rules_of("iciptm2027"), checks)
    after = by_id(desk.check(new, "iciptm2027"))
    for name in ("layout_unchanged", "no_squeezing", "caption_placement", "table_rules"):
        assert after[name]["status"] == "pass", name
    assert "\\toprule" in new and "\\bottomrule" in new and "|" not in new.split("\\begin{tabular}{")[1].split("}")[0]
    assert new.index("\\caption{Numbers.}") < new.index("\\begin{tabular}")
    assert "\\caption{Numbers.}\n\\label{tab:one}\n\\begin{tabular}" in new
    assert not fix.added(tex, new) and fix.numbers(tex) == fix.numbers(new) and len(done) >= 3


def test_anonymising_and_disclosure():
    tex = ieee_paper()
    anon = fix.anonymise_authors(tex, "cvpr2025")
    assert "Ada Lovelace" not in anon and "Ambitious AI Researcher" in anon
    gone = fix.remove_acknowledgements(tex)
    assert "XYZ grant" not in gone and "\\bibliography{references}" in gone
    stated = fix.add_disclosure(tex)
    assert stated.index("Disclosure of AI Use") < stated.index("\\bibliographystyle")
    assert by_id(desk.check(stated, "iccct2027"))["ai_disclosure"]["status"] == "pass"


def test_wide_tables_are_scaled_only_where_the_log_says():
    tex = "\\usepackage{graphicx}\n\\begin{document}\ntext\n\\begin{table}\n\\begin{tabular}{ll}\na & b\n\\end{tabular}\n\\end{table}\nlong line\n\\end{document}"
    lines = tex.splitlines()
    row = next(i for i, l in enumerate(lines) if l.startswith("\\begin{tabular")) + 1
    new, n = fix.fit_wide_tables(tex, [{"points": 50, "lines": [row, row + 2]}])
    assert n == 1 and "\\resizebox{\\linewidth}{!}{%\n\\begin{tabular}" in new
    after = next(i for i, l in enumerate(lines) if l == "long line") + 1
    assert fix.fit_wide_tables(tex, [{"points": 50, "lines": [after, after]}])[1] == 0


def test_trimming_gates_refuse_lost_or_new_facts():
    old = "\\begin{document}We measured 4.5 seconds \\cite{a}.\\end{document}"
    assert fix.lost(old, "\\begin{document}We measured it \\cite{a}.\\end{document}")
    assert fix.lost(old, "\\begin{document}We measured 4.5 seconds.\\end{document}")
    assert fix.added(old, "\\begin{document}We measured 4.5 seconds in 9 runs \\cite{a}.\\end{document}")
    assert not fix.lost(old, "\\begin{document}It took 4.5 seconds \\cite{a}.\\end{document}")


def test_reading_a_paper_for_a_move():
    tex = ieee_paper()
    parts = move.parts_of(tex)
    assert parts["title"] == "A Title" and parts["keywords"] == ["alpha", "beta", "gamma"]
    assert parts["main"].lstrip().startswith("\\section{Introduction}") and "\\bibliography" not in parts["main"]
    assert move.authors_of(tex) == [("Ada Lovelace", "Analytical Society, London"), ("Charles Babbage", "Analytical Society, London")]
    springer = "\\author{A One\\inst{1} \\and B Two\\inst{2}}\n\\institute{Uni X \\and Uni Y}"
    assert move.authors_of(springer) == [("A One", "Uni X"), ("B Two", "Uni Y")]
    assert move.authors_of("\\author{Ambitious AI Researcher\\\\ AI Research Institute}") == []


def test_citations_follow_the_new_venue():
    surnames = {"b": ["Smith", "Jones", "Wu"], "c": ["Lee"]}
    numeric = move.convert_citations("As \\citet{b} and \\citet{c} show \\citep{b}.", "iciptm2027", surnames)
    assert numeric == "As Smith et al.~\\cite{b} and Lee~\\cite{c} show \\cite{b}."
    assert move.convert_citations("see \\cite{b}", "iclr2025", surnames) == "see \\citep{b}"
    assert move.convert_citations("\\citet{b}", "cvpr2025", surnames) == "\\citet{b}"  # cvpr loads natbib
    assert move.convert_crefs("see \\cref{fig:a}", "iciptm2027") == "see Fig.~\\ref{fig:a}"


def test_a_moved_paper_has_the_new_venues_frame_and_all_the_content():
    tex = ieee_paper()
    new = move.assemble(move.parts_of(tex), "iccct2027", move.authors_of(tex), {"b": ["Smith"]}, __import__("pathlib").Path("."))
    assert "\\documentclass{svproc}" in new and "IEEEtran" not in new
    assert "\\keywords{alpha, beta, gamma}" in new and "\\title{A Title}" in new
    assert "Ada Lovelace\\inst{1} \\and Charles Babbage\\inst{1}" in new and "\\institute{Analytical Society, London}" in new
    for piece in ("We study things", "\\label{tab:one}", "\\citet{b}", "\\section{Conclusion}"):  # svproc loads natbib
        assert piece in new
    assert new.count("\\section{Introduction}") == 1 and "Introduction here." not in new
    anonymous = move.assemble(move.parts_of(tex), "cvpr2025", move.authors_of(tex), {}, __import__("pathlib").Path("."))
    assert "Ada Lovelace" not in anonymous and "Ambitious AI Researcher" in anonymous


def test_tables_too_wide_for_a_column_span_both():
    tex = "a\n\\begin{table}[t]\n\\begin{tabular}{lll}\nx & y & z\n\\end{tabular}\n\\end{table}\n"
    new, n = move.widen_tables(tex, [{"points": 80, "lines": [3, 5]}])
    assert n == 1 and "\\begin{table*}[t]" in new and "\\end{table*}" in new
    assert move.widen_tables(tex, [{"points": 12, "lines": [3, 5]}])[1] == 0


def test_venue_is_detected_from_its_own_class_or_style_only():
    assert detect(template_of("iciptm2027")) == "iciptm2027"
    assert detect(template_of("iccct2027")) == "iccct2027"
    assert detect("\\documentclass{article}\n\\usepackage{natbib}\n\\begin{document}\\end{document}") is None


def test_the_rule_table_hands_desk_failures_to_the_right_agent():
    checks = [
        {"id": "table_rules", "rule": "Horizontal rules", "status": "fail", "severity": "warning", "detail": "", "where": [], "fix": "auto"},
        {"id": "page_minimum", "rule": "At least 10 pages", "status": "fail", "severity": "blocker", "detail": "8 pages", "where": [], "fix": "author"},
        {"id": "similarity", "rule": "Similarity", "status": "fail", "severity": "blocker", "detail": "", "where": [], "fix": "agent"},
        {"id": "captions", "rule": "Captions", "status": "pass", "severity": "blocker", "detail": "", "where": [], "fix": "author"},
    ]
    report = {"template": {"ok": True, "version": "v1", "venue": "iccct2027", "venue_name": "ICCCT 2027", "checks": checks}}
    by = {s["rule"]: s for s in policy.plan(report, "v1")}
    assert [t["check"] for t in by["template"]["targets"]] == ["table_rules"] and by["template"]["status"] == "ready"
    assert [t["check"] for t in by["template_by_hand"]["targets"]] == ["page_minimum"]
    tried = {s["rule"]: s for s in policy.plan(report, "v1", attempted=["format:table_rules"], reasons={"format:table_rules": "broke X"})}
    assert "template" not in tried and tried["template_by_hand"]["targets"][0]["problem"] == "broke X"
