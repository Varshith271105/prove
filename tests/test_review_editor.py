"""Review mode (proposals the author approves or rejects, and the decision record) and the in-browser editor."""
import json
import os

import pytest

from prove import revise
from prove.revise import editor, orchestrator, review

TEX = r"""\documentclass{article}
\begin{document}
\section{Results}
Our method is always correct on every document \cite{a}.
It ran on one paper.
\section{Conclusion}
We built a tool.
It is small.
\end{document}
"""


def make_paper(tmp_path, tex=TEX, bib=None):
    import pymupdf

    folder = tmp_path / "paper"
    folder.mkdir()
    (folder / "main.tex").write_text(tex, encoding="utf-8")
    if bib is not None:
        (folder / "references.bib").write_text(bib, encoding="utf-8")
    with pymupdf.open() as doc:
        doc.new_page()
        doc.save(folder / "main.pdf")
    return revise.Paper(folder)


def make_run(tmp_path):
    """A paper in the Prove run layout: latex_writeup/final_refined_paper.tex, final_paper.tex/.pdf beside it."""
    import pymupdf

    base = tmp_path / "run"
    (base / "latex_writeup" / "sections").mkdir(parents=True)
    (base / "latex_writeup" / "final_refined_paper.tex").write_text(TEX, encoding="utf-8")
    (base / "latex_writeup" / "sections" / "intro.tex").write_text("Intro.", encoding="utf-8")
    (base / "latex_writeup" / "cvpr.sty").write_text("% style", encoding="utf-8")
    (base / "latex_writeup" / "notes.txt").write_text("not editable", encoding="utf-8")
    (base / "final_paper.tex").write_text(TEX, encoding="utf-8")
    with pymupdf.open() as doc:
        doc.new_page()
        doc.save(base / "final_paper.pdf")
    return revise.Paper(base)


@pytest.fixture
def compiles(monkeypatch):
    """Every compile succeeds and no detector runs: only the review logic is under test."""
    monkeypatch.setattr(revise.Paper, "compile", lambda self, tex: (self.pdf_path, None))
    monkeypatch.setattr(orchestrator, "_ai_share", lambda tex: {"flagged_share": 0})
    monkeypatch.setattr(orchestrator.facts, "problems", lambda old, new, notes: [])


def joined(diff, keep):
    return "".join(text for op, text in diff if op in keep)


# --- word diffs and edits ---------------------------------------------------------------------------------------

def test_word_diff_of_identical_text_is_one_unchanged_run():
    assert review.word_diff("a b  c", "a b  c") == [["=", "a b  c"]]


def test_word_diff_marks_only_the_changed_words():
    diff = review.word_diff("Our method is always correct.", "Our method is often correct.")
    assert ["-", "always"] in diff and ["+", "often"] in diff
    assert all(op == "=" for op, text in diff if "method" in text)


@pytest.mark.parametrize("before,after", [
    ("one two three", "one 2 three four"),
    ("line one\nline two\n", "line one\n\nline 2 extra\n"),
    ("", "all new"),
    ("all gone", ""),
])
def test_word_diff_rebuilds_both_sides_exactly(before, after):
    diff = review.word_diff(before, after)
    assert joined(diff, "=-") == before and joined(diff, "=+") == after


def test_one_changed_line_is_one_edit_with_its_section():
    new = TEX.replace("We built a tool.", "We built a small tool.")
    edits = review.hunks(TEX, new)
    assert len(edits) == 1
    assert edits[0]["before"] == "We built a tool.\n" and edits[0]["after"] == "We built a small tool.\n"
    assert edits[0]["section"] == "Conclusion"


def test_separate_changes_are_separate_edits_in_their_sections():
    new = TEX.replace("It ran on one paper.", "It ran on one paper only.").replace("It is small.", "It is quite small.")
    edits = review.hunks(TEX, new)
    assert [e["section"] for e in edits] == ["Results", "Conclusion"]


def test_an_inserted_line_is_anchored_to_unique_text():
    new = TEX.replace("It is small.\n", "It is small.\nIt is open source.\n")
    edits = review.hunks(TEX, new)
    assert len(edits) == 1 and edits[0]["before"].strip()
    assert review.place(TEX, edits)[0] == new


def test_a_repeated_line_is_widened_until_it_is_unique():
    tex = TEX.replace("It is small.", "Same line.\nMiddle.\nSame line.")
    new = tex.replace("Middle.\nSame line.", "Middle.\nChanged line.")
    edits = review.hunks(tex, new)
    assert all(tex.count(e["before"]) == 1 for e in edits)
    assert review.place(tex, edits)[0] == new


def test_adjacent_changes_merge_into_one_edit():
    new = TEX.replace("We built a tool.\nIt is small.", "We made a tool.\nIt is tiny.")
    assert len(review.hunks(TEX, new)) == 1


@pytest.mark.parametrize("change", [
    lambda t: t.replace("\\section{Results}\n", "\\section{Results}\nA new first sentence.\n"),
    lambda t: t.replace("It ran on one paper.\n", ""),
    lambda t: t.replace("always", "usually").replace("tool", "system"),
])
def test_placing_every_edit_rebuilds_the_new_text(change):
    new = change(TEX)
    assert review.place(TEX, review.hunks(TEX, new))[0] == new


def test_an_edit_whose_text_is_gone_is_a_conflict():
    edits = review.hunks(TEX, TEX.replace("We built a tool.", "We built a small tool."))
    result, placed, conflicts = review.place(TEX.replace("We built a tool.", "We wrote a tool."), edits)
    assert not placed and conflicts == edits and "small tool" not in result


# --- proposals, decisions and the record --------------------------------------------------------------------------

def propose(paper, new, **meta):
    return review.store(paper, paper.tex(), new, **{"label": "Reviser: answered points", "agent": "reviser", **meta})


def test_a_proposal_is_stored_and_the_paper_is_untouched(tmp_path):
    paper = make_paper(tmp_path)
    item = propose(paper, TEX.replace("We built a tool.", "We built a small tool."))
    assert paper.tex() == TEX and item["status"] == "open"
    assert [e["status"] for e in item["edits"]] == ["pending"]
    assert ["+", "small "] in item["edits"][0]["diff"] or any(op == "+" and "small" in t for op, t in item["edits"][0]["diff"])
    assert review.proposals(paper.base)[0]["id"] == item["id"]


def test_no_change_makes_no_proposal(tmp_path):
    paper = make_paper(tmp_path)
    assert propose(paper, TEX) is None and review.proposals(paper.base) == []


def test_approving_lands_the_edit_as_a_new_version_and_records_the_author(tmp_path, compiles):
    paper = make_paper(tmp_path)
    revise.snapshot(paper, "As drafted")
    item = propose(paper, TEX.replace("We built a tool.", "We built a small tool."))
    [result] = review.decide(paper, {item["edits"][0]["id"]: "approve"})
    assert "small tool" in paper.tex() and result["version_n"] == 1
    assert revise.versions(paper)[-1]["by"] == "author"
    entry = review.record_of(paper.base)[-1]
    assert (entry["who"], entry["action"], entry["version_n"]) == ("author", "approved", 1)
    assert review.proposals(paper.base)[0]["status"] == "closed"


def test_rejecting_leaves_the_paper_and_versions_alone(tmp_path, compiles):
    paper = make_paper(tmp_path)
    revise.snapshot(paper, "As drafted")
    item = propose(paper, TEX.replace("We built a tool.", "We built a small tool."))
    review.decide(paper, {item["edits"][0]["id"]: "reject"})
    assert paper.tex() == TEX and len(revise.versions(paper)) == 1
    assert review.record_of(paper.base)[-1]["action"] == "rejected"
    assert review.proposals(paper.base)[0]["edits"][0]["status"] == "rejected"


def test_only_the_approved_edits_of_a_proposal_are_applied(tmp_path, compiles):
    paper = make_paper(tmp_path)
    item = propose(paper, TEX.replace("It ran on one paper.", "It ran on one paper only.").replace("It is small.", "It is tiny."))
    first, second = (e["id"] for e in item["edits"])
    review.decide(paper, {first: "approve", second: "reject"})
    assert "one paper only" in paper.tex() and "It is small." in paper.tex()


def test_humaniser_rewrites_can_be_decided_section_by_section(tmp_path, compiles):
    paper = make_paper(tmp_path)
    item = propose(paper, TEX.replace("It ran on one paper.", "It was run on one paper.").replace("It is small.", "It stays small."),
                   label="Humaniser: rewrote flagged passages", agent="humaniser")
    conclusion = {e["id"]: "approve" for e in item["edits"] if e["section"] == "Conclusion"}
    review.decide(paper, conclusion)
    assert "It stays small." in paper.tex() and "It ran on one paper." in paper.tex()
    assert review.record_of(paper.base)[-1]["sections"] == ["Conclusion"]
    assert review.status(paper)["pending"] == 1


def test_unknown_or_already_decided_edits_are_refused(tmp_path, compiles):
    paper = make_paper(tmp_path)
    item = propose(paper, TEX.replace("We built a tool.", "We built a small tool."))
    with pytest.raises(revise.ReviseError):
        review.decide(paper, {"0123456789-0": "approve"})
    review.decide(paper, {item["edits"][0]["id"]: "reject"})
    with pytest.raises(revise.ReviseError):
        review.decide(paper, {item["edits"][0]["id"]: "approve"})


@pytest.mark.parametrize("raw", [None, {}, [], {"x": "approve"}, {"0123456789-0": "maybe"}, {"0123456789-0": 1},
                                 {f"0123456789-{i}": "approve" for i in range(501)}])
def test_decisions_from_outside_are_validated(raw):
    with pytest.raises(revise.ReviseError):
        review.parse_decisions(raw)


def test_an_approved_edit_the_gates_refuse_changes_nothing(tmp_path):
    paper = make_paper(tmp_path)
    item = propose(paper, TEX.replace("We built a tool.", "We built a small tool."))
    [result] = review.decide(paper, {item["edits"][0]["id"]: "approve"}, lander=lambda p, new, ref: "The revision runs to page 9")
    assert paper.tex() == TEX and result["problem"].startswith("The revision runs")
    assert review.proposals(paper.base)[0]["edits"][0]["status"] == "failed"
    assert review.record_of(paper.base)[-1]["action"] == "approved_refused"


def test_an_approved_edit_the_author_has_since_changed_is_a_conflict(tmp_path, compiles):
    paper = make_paper(tmp_path)
    item = propose(paper, TEX.replace("We built a tool.", "We built a small tool."))
    paper.publish(TEX.replace("We built a tool.", "We wrote a tool."), paper.pdf_path)
    [result] = review.decide(paper, {item["edits"][0]["id"]: "approve"})
    assert result["conflicts"] == [item["edits"][0]["id"]] and "We wrote a tool." in paper.tex()


def test_the_mode_defaults_to_autopilot_and_only_takes_known_values(tmp_path):
    paper = make_paper(tmp_path)
    assert review.mode(paper.base) == "autopilot"
    review.set_mode(paper.base, "review")
    assert review.mode(paper.base) == "review"
    with pytest.raises(revise.ReviseError):
        review.set_mode(paper.base, "yolo")


def test_the_record_only_names_the_author_or_the_autopilot(tmp_path):
    paper = make_paper(tmp_path)
    with pytest.raises(revise.ReviseError):
        review.record(paper.base, "someone", "approved", "x")


def test_in_review_mode_a_gated_revision_becomes_a_proposal(tmp_path, compiles):
    from tests.test_revise import EDIT, TARGET, Router

    paper = revise.Paper(make_paper(tmp_path, TEX.replace("document \\cite{a}.\nIt ran", "document \\cite{a}. It ran")).base)
    paper.review = True
    router = Router({"--- REVIEWER POINTS": EDIT, "--- CHANGES": {"verdicts": [{"point": 1, "verdict": "answered", "why": "ok"}]}})
    before = paper.tex()
    entry = orchestrator.attempt(paper, TARGET, orchestrator.load_state(paper), router)
    assert entry["kind"] == "accepted" and paper.tex() == before
    assert paper.proposal and "one document we tested" in paper.proposal["edits"][0]["after"]


def _one_step_run(monkeypatch, change):
    monkeypatch.setattr(orchestrator, "_need", lambda paper: [])
    monkeypatch.setattr(orchestrator, "current_plan", lambda paper, state=None: [])
    monkeypatch.setattr(orchestrator, "_queue", lambda steps: [("reword", [{"sentence": "We built a tool."}])])

    def attempt(paper, target, state, router, scholar):
        problem = orchestrator.land(paper, change(paper.tex()))
        return orchestrator.decide(state, "rejected" if problem else "accepted", problem or "Reworded a sentence",
                                   points=[target["sentence"]])

    monkeypatch.setattr(orchestrator, "attempt_reword", attempt)


class Spender:
    live_tokens = 0


def test_a_run_in_review_mode_proposes_instead_of_keeping(tmp_path, compiles, monkeypatch):
    paper = make_paper(tmp_path)
    _one_step_run(monkeypatch, lambda tex: tex.replace("We built a tool.", "We built a small tool."))
    state = orchestrator.run(paper.base, router=Spender(), scholar=object(), review_mode=True)
    assert paper.tex() == TEX and state["proposed_this_run"] == 1 and state["kept_this_run"] == 0
    assert state["decisions"][-1]["kind"] == "proposed"
    assert review.proposals(paper.base)[0]["label"].startswith(orchestrator.policy.AGENTS["rewording"]["name"])


def test_a_run_follows_the_saved_mode(tmp_path, compiles, monkeypatch):
    paper = make_paper(tmp_path)
    review.set_mode(paper.base, "review")
    _one_step_run(monkeypatch, lambda tex: tex.replace("We built a tool.", "We built a small tool."))
    orchestrator.run(paper.base, router=Spender(), scholar=object())
    assert paper.tex() == TEX and len(review.proposals(paper.base)) == 1


def test_on_autopilot_the_record_says_the_autopilot_kept_it(tmp_path, compiles, monkeypatch):
    paper = make_paper(tmp_path)
    monkeypatch.setattr(orchestrator, "measure", lambda paper, names: None)
    _one_step_run(monkeypatch, lambda tex: tex.replace("We built a tool.", "We built a small tool."))
    orchestrator.run(paper.base, router=Spender(), scholar=object(), review_mode=False, review_after=False)
    assert "small tool" in paper.tex()
    entry = review.record_of(paper.base)[-1]
    assert entry["who"] == "autopilot" and entry["action"] == "kept" and entry["version_n"] >= 1


def test_a_proposed_citation_leaves_the_bib_as_it_was_until_approved(tmp_path, compiles, monkeypatch):
    bib = "@article{a,\n  title={A}\n}\n"
    paper = make_paper(tmp_path, TEX.replace("\\end{document}", "\\bibliography{references}\n\\end{document}"), bib=bib)
    paper.review = True
    ref = {"entry": "@article{b,\n  title={B}\n}", "title": "B", "authors": ["N. Jha"], "year": 2026, "id": "x"}
    monkeypatch.setattr(orchestrator, "norm_title", lambda title: "")  # the new reference "appears" in the PDF
    assert orchestrator.land(paper, paper.tex().replace("We built a tool.", "We built a tool \\cite{b}."), ref) is None
    assert paper.bib() == bib and "cite{b}" not in paper.tex()
    del paper.review
    item_id = review.proposals(paper.base)[0]["edits"][0]["id"]
    review.decide(paper, {item_id: "approve"})
    assert "@article{b" in paper.bib() and "cite{b}" in paper.tex()
    assert review.status(paper)["closed"][0]["reference"].startswith("N. Jha (2026)")


def test_sign_off_waits_for_every_decision_and_belongs_to_one_version(tmp_path, compiles):
    paper = make_paper(tmp_path)
    item = propose(paper, TEX.replace("We built a tool.", "We built a small tool."))
    with pytest.raises(revise.ReviseError):
        review.sign_off(paper)
    review.decide(paper, {item["edits"][0]["id"]: "approve"})
    entry = review.sign_off(paper, "ready")
    assert entry["who"] == "author" and entry["action"] == "signed_off"
    assert review.status(paper)["signed_off"]["id"] == entry["id"]
    paper.publish(paper.tex().replace("small", "tiny"), paper.pdf_path)
    assert review.status(paper)["signed_off"] is None  # a later change needs a new approval


def test_status_reports_the_review_alongside_the_plan(tmp_path, monkeypatch):
    paper = make_paper(tmp_path)
    propose(paper, TEX.replace("We built a tool.", "We built a small tool."))
    monkeypatch.setattr(orchestrator, "current_plan", lambda paper, state=None: [])
    data = orchestrator.status(paper.base)
    assert data["review"]["pending"] == 1 and data["review"]["mode"] == "autopilot"
    json.dumps(data)


# --- the editor ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("rel", ["/etc/passwd", "C:/Windows/win.ini", "c:x.tex", "..\\main.tex", "../main.tex", "a/../../main.tex",
                                 "./main.tex", ".hidden.tex", "main.pdf", "figures/plot.tex", "versions/0/paper.tex",
                                 "revise_candidate.tex", "", "a/b/c/d/e.tex", "x" * 201 + ".tex", "main.tex\x00.png", None])
def test_paths_outside_the_project_or_of_other_kinds_are_refused(rel):
    with pytest.raises(revise.ReviseError):
        editor.check_path(rel)


@pytest.mark.parametrize("rel", ["main.tex", "sections/intro.tex", "references.bib", "cvpr.sty", "IEEEtran.cls"])
def test_text_files_inside_the_project_are_allowed(rel):
    assert editor.check_path(rel) == rel


def test_the_file_list_holds_only_the_projects_text_files_main_first(tmp_path):
    paper = make_run(tmp_path)
    listed = editor.files(paper)
    assert listed["main"] == "final_refined_paper.tex"
    assert [f["path"] for f in listed["files"]] == ["final_refined_paper.tex", "sections/intro.tex", "cvpr.sty"]
    assert listed["files"][0]["main"]


def test_a_plain_folder_lists_no_versions_or_drafts(tmp_path, compiles):
    paper = make_paper(tmp_path)
    revise.snapshot(paper, "As drafted")
    editor.save(paper, "main.tex", TEX + "%")
    assert [f["path"] for f in editor.files(paper)["files"]] == ["main.tex"]


@pytest.mark.skipif(os.name == "nt" and not os.environ.get("PROVE_TEST_SYMLINKS"), reason="symlinks need privileges on Windows")
def test_a_link_out_of_the_project_is_refused(tmp_path):
    paper = make_paper(tmp_path)
    (tmp_path / "secret.tex").write_text("secret", encoding="utf-8")
    (paper.base / "link.tex").symlink_to(tmp_path / "secret.tex")
    with pytest.raises(revise.ReviseError):
        editor.read(paper, "link.tex")
    assert "link.tex" not in [f["path"] for f in editor.files(paper)["files"]]


def test_saving_makes_a_draft_and_leaves_the_paper_alone(tmp_path):
    paper = make_run(tmp_path)
    assert editor.read(paper, "final_refined_paper.tex") == {"path": "final_refined_paper.tex", "content": TEX, "draft": False}
    editor.save(paper, "final_refined_paper.tex", TEX.replace("tool", "system"))
    assert paper.tex() == TEX and (paper.base / "latex_writeup" / "final_refined_paper.tex").read_text(encoding="utf-8") == TEX
    assert editor.read(paper, "final_refined_paper.tex")["draft"] is True
    assert editor.files(paper)["drafts"] == 1


def test_saving_refuses_huge_or_binary_text(tmp_path):
    paper = make_paper(tmp_path)
    with pytest.raises(revise.ReviseError):
        editor.save(paper, "main.tex", "x" * (editor.MAX_FILE + 1))
    with pytest.raises(revise.ReviseError):
        editor.save(paper, "main.tex", "a\x00b")
    with pytest.raises(revise.ReviseError):
        editor.save(paper, "new/folder/file.tex", "x")


def test_discarding_drops_the_drafts(tmp_path):
    paper = make_paper(tmp_path)
    editor.save(paper, "main.tex", TEX + "%")
    editor.discard(paper, "main.tex")
    assert editor.read(paper, "main.tex")["draft"] is False
    editor.save(paper, "main.tex", TEX + "%")
    editor.discard(paper)
    assert editor.drafts(paper) == {}


def test_a_compile_publishes_the_drafts_as_a_new_version(tmp_path):
    paper = make_run(tmp_path)
    editor.save(paper, "final_refined_paper.tex", TEX.replace("We built a tool.", "We built a better tool."))
    editor.save(paper, "cvpr.sty", "% new style")
    seen = {}

    def compiler(folder, name):
        seen["sty"] = (folder / "cvpr.sty").read_text(encoding="utf-8")
        seen["tex"] = (folder / f"{name}.tex").read_text(encoding="utf-8")
        return paper.pdf_path, ""

    result = editor.compile_drafts(paper, compiler)
    assert result["ok"] and seen["sty"] == "% new style" and "better tool" in seen["tex"]
    assert "better tool" in paper.tex() and "better tool" in paper.source.read_text(encoding="utf-8")
    versions = revise.versions(paper)
    assert [v["label"] for v in versions] == ["Before editing in the editor", "Edited by you in the editor"]
    assert result["version_n"] == versions[-1]["n"] and editor.drafts(paper) == {}
    assert review.record_of(paper.base)[-1]["action"] == "edited"
    revise.restore(paper, 0)  # and it can be undone like any other version
    assert paper.tex() == TEX


def test_a_failed_compile_changes_nothing_and_points_to_the_line(tmp_path):
    paper = make_run(tmp_path)
    editor.save(paper, "final_refined_paper.tex", TEX.replace("We built", "\\oops We built"))
    editor.save(paper, "cvpr.sty", "% broken style")

    def compiler(folder, name):
        (folder / f"{name}.log").write_text("! Undefined control sequence.\n<argument> \\oops\nl.7 \\oops\n We built", encoding="utf-8")
        return None, "error: revise_candidate.tex:7: Undefined control sequence"

    result = editor.compile_drafts(paper, compiler)
    assert not result["ok"] and result["errors"][0] == {"file": "final_refined_paper.tex", "line": 7, "message": "Undefined control sequence"}
    assert paper.tex() == TEX and (paper.base / "latex_writeup" / "cvpr.sty").read_text(encoding="utf-8") == "% style"
    assert len(editor.drafts(paper)) == 2 and not list((paper.base / "latex_writeup").glob("revise_candidate.*"))
    assert [v["label"] for v in revise.versions(paper)] == ["Before editing in the editor"]


def test_compiler_errors_are_read_from_output_and_log():
    log = "! LaTeX Error: File `missing.sty' not found.\n\nl.3 \\usepackage\n{missing}\n! Missing $ inserted.\nl.12 x^2\n"
    errors = editor.parse_errors("", log, "main.tex")
    assert [(e["line"], e["message"]) for e in errors] == [(3, "LaTeX Error: File `missing.sty' not found."), (12, "Missing $ inserted.")]
    assert editor.parse_errors("error: sections/intro.tex:4: Runaway argument?")[0] == {"file": "sections/intro.tex", "line": 4, "message": "Runaway argument?"}
    assert editor.parse_errors("something odd happened")[0]["line"] is None


def test_a_main_file_without_a_document_is_not_compiled(tmp_path):
    paper = make_paper(tmp_path)
    editor.save(paper, "main.tex", "\\documentclass{article}")
    result = editor.compile_drafts(paper, lambda folder, name: pytest.fail("compiled"))
    assert not result["ok"] and paper.tex() == TEX
