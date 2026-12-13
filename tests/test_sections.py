import json
import threading
import time

import pytest

from prove import ROOT, latex
from prove.agents import sections

VENUES = sorted(p.parent.name for p in (ROOT / "templates").glob("*/template.tex"))
OUTLINE = {"section_plan": [
    {"section_title": "Abstract", "subsections": []},
    {"section_title": "Introduction", "subsections": []},
    {"section_title": "Related Work", "subsections": []},
    {"section_title": "Methodology", "subsections": [{"subsection_title": "System design", "content_bullets": ["architecture overview"]}]},
    {"section_title": "Experiments", "subsections": [{"subsection_title": "Results", "content_bullets": ["accuracy table"]}]},
    {"section_title": "Conclusion", "subsections": []},
]}
WORDS = " ".join(["The method checks each claim against the notes."] * 12)


def written(title, label=""):
    return f"\\section{{{title}}}\n{label}\n{WORDS}"


def intro_draft(template):
    """What the introduction writer returns: the template with Introduction and Related Work filled in."""
    return (template.replace("Introduction here.", "Intro text. " + WORDS)
            .replace("Related work here.", "Related text. " + WORDS))


@pytest.mark.parametrize("venue", VENUES)
def test_every_venue_template_takes_the_parallel_sections(venue):
    template = (ROOT / "templates" / venue / "template.tex").read_text(encoding="utf-8")
    done = sections.assemble(intro_draft(template), [written("Methodology"), written("Experiments"), written("Conclusion")],
                             {"title": "Checked Drafting", "abstract": "We check drafts. " + WORDS})
    for gone in ("Methodology here.", "Conclusion here.", "Abstract here."):
        assert gone not in done
    order = [done.index(f"\\section{{{t}}}") for t in ("Introduction", "Related Work", "Methodology", "Experiments", "Conclusion")]
    assert order == sorted(order)
    assert done.count("\\section{Methodology}") == 1
    assert done.index("\\section{Conclusion}") < done.index("\\bibliography")
    assert done.count("{") == done.count("}")  # the bibliography group in cvpr is intact
    head = template.split("\\begin{document}")[0].replace("\\title{My Title}", "\\title{Checked Drafting}")
    assert done.startswith(head) and "We check drafts." in done
    if "My Title" in template:
        assert "My Title" not in done and "Checked Drafting" in done
    if "\\keywords{" in template:
        assert "\\keywords{" in done


def test_sections_the_template_lacks_are_added_and_written_ones_kept():
    template = (ROOT / "templates" / "cvpr2025" / "template.tex").read_text(encoding="utf-8")
    draft = intro_draft(template).replace("Methodology here.", "A real method section. " + WORDS)
    done = sections.assemble(draft, [written("Methodology"), written("Limitations"), written("Conclusion")])
    assert done.count("\\section{Methodology}") == 1 and "A real method section." in done
    assert done.index("\\section{Limitations}") < done.index("\\section{Conclusion}")


def test_figures_go_to_one_section_each():
    plan = sections.to_write(OUTLINE)
    assert [s["section_title"] for s in plan] == ["Methodology", "Experiments", "Conclusion"]
    homes = sections.assign_figures(plan, [{"name": "system_architecture.png", "caption": "System design overview"},
                                           {"name": "accuracy_by_model.png", "caption": "Accuracy by model"},
                                           {"name": "weird.png", "caption": "Something"}])
    names = {t: [f["name"] for f in fs] for t, fs in homes.items()}
    assert names["Methodology"] == ["system_architecture.png"]
    assert set(names["Experiments"]) == {"accuracy_by_model.png", "weird.png"}
    assert sum(len(v) for v in names.values()) == 3


def test_a_section_answer_must_be_a_real_section():
    parse = sections._parse_section()
    assert parse("```latex\n\\section{Method}\n" + WORDS + "\n```").startswith("\\section{Method}")
    assert parse("```latex\nsome words only\n```") is None
    assert parse("```latex\n\\section{Method}\nToo short.\n```") is None


class Router:
    """Answers each kind of request after a delay, and records how many ran at the same time."""

    def __init__(self, delay=0.3):
        self.delay, self.running, self.most, self.lock = delay, 0, 0, threading.Lock()

    def generate(self, role, parts, **kw):
        with self.lock:
            self.running += 1
            self.most = max(self.most, self.running)
        time.sleep(self.delay)
        with self.lock:
            self.running -= 1
        prompt = parts[-1]
        if "title and abstract" in prompt:
            answer = json.dumps({"title": "Checked Drafting", "abstract": "We check drafts. " + WORDS})
        elif "ONE section" in prompt:
            title = prompt.split('Write the section "', 1)[1].split('"', 1)[0]
            answer = f"```latex\n{written(title)}\n```"
        else:
            answer = '{"edits": []}'
        return kw["parse"](answer)


def test_all_sections_are_written_at_the_same_time(monkeypatch):
    router = Router()
    monkeypatch.setattr(sections, "get_router", lambda: router)
    template = (ROOT / "templates" / "cvpr2025" / "template.tex").read_text(encoding="utf-8")

    def intro():
        time.sleep(0.3)
        return intro_draft(template)

    started = time.time()
    tex, parts = sections.write_all(OUTLINE, intro, template, "idea", "log", {}, [])
    assert time.time() - started < 1.0  # five answers of 0.3 s each, at once
    assert router.most >= 4 and len(parts) == 3
    assert "Methodology here." not in tex and sections.make_consistent(tex, parts, OUTLINE) == tex


def test_consistency_edits_may_not_touch_numbers_or_citations(monkeypatch):
    tex = "\\begin{document}\n\\section{A}\nThe Fact Guard caught 8 numbers \\cite{k}. The fact-checker is fast.\n\\end{document}"
    edits = {"edits": [{"find": "The fact-checker is fast.", "replace": "The Fact Guard is fast."},
                       {"find": "caught 8 numbers", "replace": "caught 9 numbers"},
                       {"find": "numbers \\cite{k}.", "replace": "numbers."}]}

    class One:
        def generate(self, role, parts, **kw):
            return kw["parse"](json.dumps(edits))

    monkeypatch.setattr(sections, "get_router", lambda: One())
    out = sections.make_consistent(tex, [tex], {"section_plan": []})
    assert "The Fact Guard is fast." in out and "caught 8 numbers \\cite{k}" in out


def test_a_fast_draft_compiles_for_every_venue(tmp_path):
    for venue in VENUES:
        folder = ROOT / "templates" / venue
        work = tmp_path / venue
        work.mkdir()
        for f in folder.iterdir():
            if f.is_file():
                (work / f.name).write_bytes(f.read_bytes())
        template = (folder / "template.tex").read_text(encoding="utf-8")
        for bib in work.glob("*.bib"):  # a run always fills the references; some templates ship an empty file
            if "@" not in bib.read_text(encoding="utf-8"):
                bib.write_text("@article{Doe2020,\n  title={A Study},\n  author={Jane Doe},\n  journal={J},\n  year={2020}\n}\n", encoding="utf-8")
        cite = "\\nocite{*}" if list(work.glob("*.bib")) else ""
        done = sections.assemble(intro_draft(template), [written("Methodology"), written("Experiments"), written("Conclusion", cite)],
                                 {"title": "Checked Drafting", "abstract": "We check drafts. " + WORDS})
        (work / "fast.tex").write_text(done, encoding="utf-8")
        pdf, errors = latex.compile_tex(work, "fast")
        assert pdf, f"{venue}: {errors}"
        assert "Methodology" in latex.pdf_text(pdf)


def test_labels_survive_and_comments_are_ignored():
    template = (ROOT / "templates" / "cvpr2025" / "template.tex").read_text(encoding="utf-8")
    done = sections.assemble(intro_draft(template), [written("Methodology"), written("Conclusion", "\\label{sec:mine}")])
    assert "\\section{Methodology}\n\\label{sec:method}" in done and "\\label{sec:mine}" in done
    assert done.rstrip().endswith("\\end{document}") and "% \\section{xxx}" in done


def test_heading_numbers_written_by_the_model_are_removed():
    out = sections._parse_section()("```latex\n\\section{3. Methodology}\n\\subsection{3.1 System Overview}\n" + WORDS + "\n```")
    assert out.startswith("\\section{Methodology}") and "\\subsection{System Overview}" in out
