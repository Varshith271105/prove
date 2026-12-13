import json

import pytest

from prove import revise
from prove.revise import orchestrator, policy, sources

TEX = r"""\documentclass{article}
\title{Our Tool}
\begin{document}
\begin{abstract}
We present a tool that checks numbers in drafts.
\end{abstract}
\section{Related Work}
No existing system keeps the author involved while drafting \cite{Old2020Thing}. Our tool checks every number against the notes.
The attention mechanism relates different positions of a single sequence in order to compute a representation in 12 layers.
\section{Conclusion}
We built a tool.
\bibliography{references}
\end{document}
"""
BIB = "@article{Old2020Thing,\n  title={{An Old Thing}},\n  author={A. Person},\n  year={2020}\n}\n"
ABSTRACT = "We describe an expert system in which the manuscript owner approves every claim before it enters the draft."
RECORD = {"title": "Paper Pilot: An Expert System", "authors": [{"name": "Nia Jones"}], "year": 2026, "venue": "arXiv.org",
          "abstract": ABSTRACT, "externalIds": {"ArXiv": "2608.1"}, "journal": {"name": "ArXiv", "volume": "abs/2608.1"}}
SHARED = "relates different positions of a single sequence in order to compute a representation"
TARGET = {"sentence": f"The attention mechanism {SHARED} in 12 layers.", "source": "Paper Pilot: An Expert System", "shared": SHARED, "words": 13}


class Scholar:
    def __init__(self, record=RECORD, down=False):
        self.record, self.down, self.failures = record, down, 0

    def match_title(self, title, threshold=0.75):
        self.failures += self.down
        return None if self.down else self.record


class Router:
    """Answers by a phrase in the prompt; a list is used up one answer per call."""
    def __init__(self, **replies):
        self.replies, self.prompts = replies, []
        self.keys = {"add": "does not cite a closely related", "support": "Check new sentences", "reword": "shares a run of words", "same": "Judge the rewrite strictly"}

    def generate(self, role, parts, **kwargs):
        self.prompts.append(parts[-1])
        for name, phrase in self.keys.items():
            if phrase in parts[-1]:
                reply = self.replies[name]
                reply = reply.pop(0) if isinstance(reply, list) else reply
                return kwargs["parse"](json.dumps(reply))
        raise AssertionError(parts[-1][:100])


ADD = {"after": "Our tool checks every number against the notes.",
       "add": r"Paper Pilot \cite{Jones2026PaperPilot} asks the owner of a manuscript to approve claims, whereas our tool checks numbers.",
       "conflicts": [{"find": r"No existing system keeps the author involved while drafting \cite{Old2020Thing}.",
                      "replace": r"Few existing systems keep the author involved while drafting \cite{Old2020Thing}."}]}
FINE = {"unsupported": []}
SAME = {"same_meaning": True, "real_rewrite": True, "needs_citation": True, "why": ""}


@pytest.fixture
def paper(tmp_path, monkeypatch):
    import pymupdf

    (tmp_path / "main.tex").write_text(TEX, encoding="utf-8")
    (tmp_path / "references.bib").write_text(BIB, encoding="utf-8")
    with pymupdf.open() as doc:
        doc.new_page().insert_text((50, 50), RECORD["title"])
        doc.save(tmp_path / "main.pdf")
    item = revise.Paper(tmp_path)
    monkeypatch.setattr(item, "compile", lambda tex: (item.pdf_path, None))
    monkeypatch.setattr(orchestrator, "_ai_share", lambda tex: {"flagged_share": 0})
    monkeypatch.setattr(sources, "source_texts", lambda title, scholar: [])
    return item


def state():
    return {"kinds": {}, "attempted": [], "decisions": [], "reasons": {}}


def test_a_reference_needs_a_confirmed_record():
    ref = sources.reference(RECORD["title"], BIB, Scholar())
    assert ref["key"] == "Jones2026PaperPilot" and "Nia Jones" in ref["entry"] and ref["id"] == "arXiv:2608.1"
    for broken in ({**RECORD, "externalIds": {}}, {**RECORD, "authors": []}, {**RECORD, "year": None}, None):
        with pytest.raises(revise.ReviseError):
            sources.reference(RECORD["title"], BIB, Scholar(broken))
    with pytest.raises(sources.Unavailable):
        sources.reference(RECORD["title"], BIB, Scholar(down=True))


def test_a_work_already_in_the_bibliography_is_not_added_twice():
    bib = BIB + "\n@misc{Mine,\n  title={Paper Pilot: An Expert System},\n}\n"
    ref = sources.reference(RECORD["title"], bib, Scholar())
    assert ref["key"] == "Mine" and sources.with_entry(bib, ref) == bib


def test_citing_adds_the_reference_and_corrects_what_it_contradicts(paper):
    entry = orchestrator.attempt_cite(paper, {"title": RECORD["title"]}, state(), Router(add=ADD, support=FINE), Scholar())
    assert entry["kind"] == "accepted" and "corrected 1" in entry["text"] and "arXiv:2608.1" in entry["reference"]
    assert "Few existing systems" in paper.tex() and r"\cite{Jones2026PaperPilot}" in paper.tex()
    assert set(sources.entries(paper.bib())) == {"Old2020Thing", "Jones2026PaperPilot"}


@pytest.mark.parametrize("change, support, reason", [
    ({"add": "Paper Pilot is similar to our tool."}, FINE, "does not cite"),
    ({"add": r"Paper Pilot \cite{Jones2026PaperPilot,Made2024Up} is similar."}, FINE, "not in the bibliography"),
    ({"add": r"In it \cite{Jones2026PaperPilot} \textit{the manuscript owner} approves every claim before it enters the draft."}, FINE, "copies the abstract"),
    ({"add": r"It \cite{Jones2026PaperPilot} reaches 97.3\% accuracy."}, FINE, "adds numbers"),
    ({"add": r"Jones et al. \cite{Jones2026PaperPilot} ask owners to approve claims."}, FINE, "1 author"),
    ({"after": "We present a tool that checks numbers in drafts."}, FINE, "abstract"),
    ({}, {"unsupported": ["says Paper Pilot cannot check numbers"]}, "cannot check numbers"),
])
def test_bad_citations_leave_the_paper_and_bibliography_alone(paper, change, support, reason):
    entry = orchestrator.attempt_cite(paper, {"title": RECORD["title"]}, state(), Router(add={**ADD, **change}, support=support), Scholar())
    assert entry["kind"] == "rejected" and reason in entry["text"]
    assert paper.tex() == TEX and paper.bib() == BIB


def test_a_refused_draft_is_tried_again_with_the_reason(paper):
    router = Router(add=[{**ADD, "add": "No citation here."}, ADD], support=FINE)
    entry = orchestrator.attempt_cite(paper, {"title": RECORD["title"]}, state(), router, Scholar())
    assert entry["kind"] == "accepted" and "does not cite" in router.prompts[1]


def test_the_bibliography_is_put_back_when_the_paper_fails_a_gate(paper, monkeypatch):
    for fail in (lambda tex: (None, "error: bad"), lambda tex: 1 / 0):
        monkeypatch.setattr(paper, "compile", fail)
        try:
            orchestrator.attempt_cite(paper, {"title": RECORD["title"]}, state(), Router(add=ADD, support=FINE), Scholar())
        except ZeroDivisionError:
            pass
        assert paper.bib() == BIB and paper.tex() == TEX


def test_restoring_a_version_restores_its_bibliography(paper):
    revise.snapshot(paper, "As drafted")
    orchestrator.attempt_cite(paper, {"title": RECORD["title"]}, state(), Router(add=ADD, support=FINE), Scholar())
    revise.snapshot(paper, "Cited")
    revise.restore(paper, 0)
    assert paper.bib() == BIB
    revise.restore(paper, 1)
    assert "Jones2026PaperPilot" in paper.bib() and "Jones2026PaperPilot" in paper.tex()


GOOD = {"find": TARGET["sentence"], "replace": r"Across 12 layers, attention builds each token's encoding by weighing the other tokens of that input \cite{Jones2026PaperPilot}."}


def test_copied_text_is_reworded_and_credited(paper):
    entry = orchestrator.attempt_reword(paper, TARGET, state(), Router(reword=GOOD, same=SAME), Scholar())
    assert entry["kind"] == "accepted" and "cited it" in entry["text"]
    assert SHARED not in paper.tex() and "Jones2026PaperPilot" in paper.bib()


@pytest.mark.parametrize("replace, same, reason", [
    (GOOD["replace"].replace(r" \cite{Jones2026PaperPilot}", ""), SAME, "has to be cited"),
    (GOOD["replace"].replace("12", "six"), SAME, "numbers changed"),
    (r"In 12 layers it relates \emph{different} positions of a single sequence in order to act \cite{Jones2026PaperPilot}.", SAME, "still shares"),
    (GOOD["replace"], {**SAME, "same_meaning": False, "why": "it claims more"}, "claims more"),
    (GOOD["replace"], {**SAME, "real_rewrite": False, "why": "synonyms only"}, "synonyms only"),
])
def test_bad_rewrites_are_refused(paper, replace, same, reason):
    entry = orchestrator.attempt_reword(paper, TARGET, state(), Router(reword={**GOOD, "replace": replace}, same=same), Scholar())
    assert entry["kind"] == "rejected" and reason in entry["text"] and paper.tex() == TEX and paper.bib() == BIB


def test_an_unconfirmed_source_allows_only_a_common_phrase(paper):
    plain = {**GOOD, "replace": GOOD["replace"].replace(r" \cite{Jones2026PaperPilot}", "")}
    refused = orchestrator.attempt_reword(paper, TARGET, state(), Router(reword=plain, same=SAME), Scholar(None))
    assert refused["kind"] == "rejected" and "could not be confirmed" in refused["text"]
    kept = orchestrator.attempt_reword(paper, TARGET, state(), Router(reword=plain, same={**SAME, "needs_citation": False}), Scholar(None))
    assert kept["kind"] == "accepted" and paper.bib() == BIB


def test_a_marked_quotation_may_keep_the_words(paper):
    quote = {**GOOD, "replace": rf"In 12 layers, attention ``{SHARED}'' \cite{{Jones2026PaperPilot}}."}
    assert orchestrator.attempt_reword(paper, TARGET, state(), Router(reword=quote, same=SAME), Scholar())["kind"] == "accepted"


def test_the_plan_drops_what_is_fixed_and_hands_over_what_failed():
    match = {**TARGET, "source": "S"}
    report = {"overlap": {"ok": True, "version": "old", "matches": [match, {**match, "source": "T", "words": 9}]},
              "novelty": {"ok": True, "version": "old", "works": [{"title": "Close Work", "cited": False, "threat": "high"}]}}
    rules = lambda **kw: {s["rule"]: s for s in policy.plan(report, "new", **kw)}  # noqa: E731
    now = rules(tex=TEX)
    assert len(now["copied_text"]["targets"]) == 1 and now["copied_text"]["targets"][0]["source"] == "S"
    assert now["uncited_close_work"]["status"] == "ready"
    fixed = rules(tex=TEX.replace(SHARED, "does something else"), cited=["Close work"])
    assert "copied_text" not in fixed and "uncited_close_work" not in fixed
    tried = ["copied:" + match["sentence"], "cite:Close Work"]
    failed = rules(tex=TEX, attempted=tried, reasons={"cite:Close Work": "no record"})
    assert failed["copied_by_hand"]["status"] == "todo" and failed["cite_by_hand"]["targets"][0]["problem"] == "no record"


def test_a_step_cut_short_is_tried_again_next_time(paper, monkeypatch):
    def busy(*args):
        raise orchestrator.LLMBusy("quota", 60)

    from prove.lab import INSTRUMENTS

    report = {n: {"ok": True, "version": paper.version(), "instrument": INSTRUMENTS[n]} for n in ("ai_signal", "overlap", "review")}
    report["ai_signal"]["flagged_share"], report["review"]["weaknesses"] = 0, []
    report["novelty"] = {"ok": True, "version": paper.version(), "instrument": INSTRUMENTS["novelty"],
                         "works": [{"title": RECORD["title"], "cited": False, "threat": "high"}]}
    (paper.base / "lab_report.json").write_text(json.dumps(report), encoding="utf-8")
    monkeypatch.setattr(orchestrator, "attempt_cite", busy)
    result = orchestrator.run(paper.base, router=Router(), scholar=Scholar())
    assert result["decisions"][-1]["kind"] == "paused" and result["attempted"] == []


def test_authors_are_named_as_the_record_has_them():
    three = ["Andreas Köpf", "B Two", "C Three"]
    assert not sources.wrong_authors(r"Kopf et al. \cite{k} and Köpf~\textit{et al.} agree.", three)
    assert "first author" in sources.wrong_authors("Two et al. say so.", three)
    assert "2 author" in sources.wrong_authors("Köpf et al. say so.", three[:2])


def test_source_texts_reads_a_source_without_an_own_versions_check():
    from prove.revise import sources as src

    class OneAbstract:
        def match_title(self, title):
            return {"abstract": "An abstract of the matching paper."}

    assert src.source_texts("A matching paper", OneAbstract()) == ["An abstract of the matching paper."]
