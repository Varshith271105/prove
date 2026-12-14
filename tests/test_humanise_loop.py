"""The humaniser's search: several versions per call, the lowest-scoring gated one kept, tried again until the detector
reads the paragraph as human, every flagged paragraph in one pass and a few at a time. The model is mocked."""
import json
import threading
import time

import pytest

from prove.llm import LLMError
from prove.revise import humanise

claim_changes = humanise.claim_changes  # the real check, before the fixture stubs it

PARA = ("Furthermore, it is crucial to note that our method leverages a robust pipeline \\cite{smith2020}, which notably "
        "achieves 91.2\\% accuracy on $n=500$ documents, as shown in Table~\\ref{tab:main}. Moreover, this pivotal result "
        "underscores the seamless integration of the approach into the realm of practical document processing systems today.")
REWRITE = ("Our method uses a pipeline {T0} that reaches {T1} accuracy on {T2} documents, as Table{T3}{T4} shows. "
           "The result shows the approach fits into practical document processing systems that people use today, "
           "and it does so without any extra steps for the people who {word} it.")


def version(word):
    keys = list(humanise.protect(PARA)[1])
    return REWRITE.format(word=word, **{f"T{i}": k for i, k in enumerate(keys)})


def score_by_word(scores):
    """A detector that scores a version by the marker word it contains."""
    return lambda text: next((v for w, v in scores.items() if f" {w} it" in text), 9.0)


class Router:
    """Answers each call with the next list of versions; thread-safe, and records the prompts."""

    def __init__(self, calls, delay=0.0):
        self.calls, self.prompts, self.delay, self.lock = list(calls), [], delay, threading.Lock()
        self.active = self.most = 0

    def generate(self, role, parts, temperature=None, parse=None, **kwargs):
        with self.lock:
            self.prompts.append(parts[0])
            answers = self.calls.pop(0) if len(self.calls) > 1 else self.calls[0]
            self.active += 1
            self.most = max(self.most, self.active)
        time.sleep(self.delay)
        with self.lock:
            self.active -= 1
        if isinstance(answers, Exception):
            raise answers
        return parse(json.dumps({"paragraphs": answers}))


@pytest.fixture(autouse=True)
def no_model_claim_check(monkeypatch):
    from prove.agents import facts

    monkeypatch.setattr(facts, "unsupported", lambda statements, notes: [])
    monkeypatch.setattr(humanise, "claim_changes", lambda original, rewritten, router: [])


def run(router, scores, target=None, tries=humanise.TRIES, similar=lambda a, b: 0.95):
    return humanise.rewrite(PARA, humanise.plain(PARA), 5.0, "notes", router, score_by_word(scores), similar,
                            tries=tries, target=target)


def test_parse_takes_a_list_of_versions_or_a_single_paragraph():
    assert humanise._parse('{"paragraphs": ["a", " ", "b"]}') == ["a", "b"]
    assert humanise._parse('{"paragraph": "one"}') == ["one"]
    assert humanise._parse('{"paragraphs": []}') is None


def test_the_prompt_asks_for_several_versions_and_steers_by_style():
    router = Router([[version("run")]])
    run(router, {"run": 1.0})
    assert f"Write {humanise.VERSIONS} different versions" in router.prompts[0]
    assert "mix sentence lengths" in router.prompts[0] and '"we"' in router.prompts[0]


def test_the_lowest_scoring_version_that_passes_every_gate_is_kept():
    new, why = run(Router([[version("run"), version("use"), version("operate")]]), {"run": 3.0, "use": 0.5, "operate": 2.0})
    assert why == "" and " use it" in new and "\\cite{smith2020}" in new and "91.2\\%" in new


def test_it_tries_again_until_under_the_target_then_stops():
    router = Router([[version("run")], [version("use")], [version("operate")]])
    new, why = run(router, {"run": 3.0, "use": 0.5, "operate": 0.1}, target=1.0)
    assert " use it" in new and len(router.prompts) == 2


def test_the_next_try_rewrites_the_best_version_so_far_and_says_so():
    router = Router([[version("run")], [version("use")]])
    run(router, {"run": 3.0, "use": 0.5}, target=1.0)
    assert "people who run it" in router.prompts[1] and "best version so far" in router.prompts[1]


def test_tries_are_capped_and_the_best_so_far_is_kept():
    router = Router([[version("run")], [version("use")], [version("operate")], [version("manage")]])
    new, why = run(router, {"run": 4.0, "use": 3.0, "operate": 3.5, "manage": 0.1}, target=1.0, tries=3)
    assert len(router.prompts) == 3 and " use it" in new and why == ""


def test_a_version_the_fact_check_refuses_falls_back_to_the_next_best(monkeypatch):
    from prove.agents import facts

    monkeypatch.setattr(facts, "problems", lambda old, new, notes: ["a claim"] if "use it" in new else [])
    new, why = run(Router([[version("use"), version("run")]]), {"use": 0.5, "run": 2.0})
    assert " run it" in new


def test_gates_always_compare_with_the_original_so_meaning_cannot_drift_in_steps():
    original = humanise.plain(PARA)
    seen = []

    def similar(a, b):
        seen.append(a)
        return 0.95

    run(Router([[version("run")], [version("use")]]), {"run": 3.0, "use": 2.0}, target=1.0, similar=similar)
    assert seen and all(a == original for a in seen)


def test_no_version_scoring_lower_than_the_original_means_the_paragraph_stays():
    new, why = run(Router([[version("run")]]), {"run": 7.0})
    assert new is None and "did not score it lower" in why


def tex_with(n):
    paras = [PARA.replace("documents", f"documents of kind {chr(97 + i)}") for i in range(n)]
    return "\\begin{document}\n\\section{Intro}\n" + "\n\n".join(paras) + "\n\n\\end{document}", paras


def test_every_flagged_paragraph_is_rewritten_in_one_pass_a_few_at_a_time():
    tex, paras = tex_with(10)
    router = Router([[version("use")]], delay=0.05)
    score = lambda t: 0.1 if " use it" in t else 5.0  # noqa: E731
    new, kept, refused, _ = humanise.humanise(tex, "notes", router, score=score, threshold=1.0, similar=lambda a, b: 0.95,
                                             plain_first=False)
    assert len(kept) == 10 and not refused and 1 < router.most <= humanise.WORKERS


def test_a_failed_model_call_leaves_only_that_paragraph_as_it_was():
    tex, paras = tex_with(2)

    class Flaky(Router):
        def generate(self, role, parts, **kwargs):
            if "kind a" in parts[0]:
                raise LLMError("quota")
            return super().generate(role, parts, **kwargs)

    score = lambda t: 0.1 if " use it" in t else 5.0  # noqa: E731
    new, kept, refused, _ = humanise.humanise(tex, "notes", Flaky([[version("use")]]), score=score, threshold=1.0,
                                             similar=lambda a, b: 0.95, plain_first=False)
    assert len(kept) == 1 and "a model call failed" in refused[0]["why"] and paras[0] in new


def test_typographic_characters_from_the_model_come_back_as_plain_ascii():
    assert humanise._parse('{"paragraphs": ["Ref\\u2011AVS and the model\\u2019s \\u201cmask\\u201d"]}') == ['Ref-AVS and the model\'s "mask"']


def test_the_abstract_and_prose_leading_into_a_list_are_candidates_but_a_mid_sentence_lead_in_is_not():
    lead = PARA + " The parts are:"
    tex = ("\\begin{document}\n\\begin{abstract}\n" + PARA + "\n\\end{abstract}\n\n" + lead + "\n\\begin{itemize}\n\\item one\n"
           "\\end{itemize}\n\n" + PARA.replace("today.", "today, given by") + "\n\\begin{equation}x\\end{equation}\n\n\\end{document}")
    found = [f[0] for f in humanise.candidates(tex, lambda t: 5.0, threshold=1.0)]
    assert found == [PARA, lead]


def test_a_lead_in_whose_last_character_changes_is_left_as_it_was():
    lead = PARA + " The parts are:"
    tex = "\\begin{document}\n" + lead + "\n\\begin{itemize}\n\\item one\n\\end{itemize}\n\n\\end{document}"
    keys = list(humanise.protect(lead)[1])
    answer = REWRITE.format(word="use", **{f"T{i}": k for i, k in enumerate(keys)}) + " The parts are."
    score = lambda t: 0.1 if " use it" in t else 5.0  # noqa: E731
    new, kept, refused, _ = humanise.humanise(tex, "notes", Router([[answer]]), score=score, threshold=1.0,
                                             similar=lambda a, b: 0.95, plain_first=False)
    assert not kept and new == tex and "last character" in refused[0]["why"]


def test_a_short_paragraph_is_scored_inside_the_passage_the_detector_reads():
    short = "This short paragraph reads like a model wrote every single word of it here."
    tex = "\\begin{document}\n\\section{A}\n" + short + "\n\n" + PARA + "\n\n\\end{document}"
    found = humanise.candidates(tex, lambda t: 5.0 if "Furthermore" in t else -3.0, threshold=1.0)
    assert [f[0] for f in found] == [short, PARA]  # alone it scores -3, but its passage holds the flagged paragraph


def test_item_text_and_prose_between_comment_lines_are_units_and_the_structure_is_kept():
    item = "the text of a list item that is long enough to read as prose for the detector."
    tex = ("\\begin{document}\nSome lead in sentence that says what follows in this list here:\n\\begin{itemize}\n"
           "    \\item \\textbf{One:} " + item + "\n    \\item[b] " + item.replace("list", "second list") + "\n\\end{itemize}\n\n"
           "A paragraph of prose before a comment line goes here and is long enough.\n% a comment: leave me\n"
           "Then more prose after the comment line, also long enough to be a unit.\n\n\\end{document}")
    found = humanise.units(tex)
    assert found == ["Some lead in sentence that says what follows in this list here:", "\\textbf{One:} " + item,
                     item.replace("list", "second list"),
                     "A paragraph of prose before a comment line goes here and is long enough.",
                     "Then more prose after the comment line, also long enough to be a unit."]
    assert not any("%" in u or "\\item" in u for u in found)


def test_in_context_scores_the_joined_passage_not_the_paragraph_alone():
    tex, paras = tex_with(3)
    seen = []
    humanise.in_context(tex, paras[1], lambda t: seen.append(t) or 0.0)
    assert len(seen) == 1 and humanise.plain(paras[1]) in seen[0] and len(seen[0].split()) >= 120


def test_a_rewrite_whose_passage_stays_flagged_is_undone():
    tex, paras = tex_with(2)
    # both paragraphs share one passage; each rewrite lowers it, but "kind b" gets no usable version, so it stays flagged
    score = lambda t: 5.0 - 2.4 * t.count(" use it")  # noqa: E731

    class Picky(Router):
        def generate(self, role, parts, **kwargs):
            return [] if "kind b" in parts[0] else super().generate(role, parts, **kwargs)

    router = Picky([[version("use")]])
    new, kept, refused, _ = humanise.humanise(tex, "notes", router, score=score, threshold=1.0, similar=lambda a, b: 0.95,
                                             plain_first=False)
    assert not kept and new == tex
    assert any("passage is still flagged" in r["why"] for r in refused)


def test_each_version_is_scored_with_its_neighbours_best_rewrites_in_place():
    tex, paras = tex_with(2)
    scored = []

    def score(t):
        scored.append(t)
        return 5.0 - 2.4 * t.count(" use it")  # the shared passage clears only once both are rewritten

    new, kept, refused, _ = humanise.humanise(tex, "notes", Router([[version("use")]]), score=score, threshold=1.0,
                                             similar=lambda a, b: 0.95, plain_first=False)
    assert len(kept) == 2 and not refused and any(t.count(" use it") == 2 for t in scored)


def test_a_version_that_changes_a_claim_is_refused_and_the_next_best_kept(monkeypatch):
    monkeypatch.setattr(humanise, "claim_changes", lambda a, b, router: ["the comparison is reversed"] if "use it" in b else [])
    new, why = run(Router([[version("use"), version("run")]]), {"use": 0.5, "run": 2.0})
    assert " run it" in new


def test_the_claim_check_reads_both_versions_and_reports_differences():
    class Checker:
        def generate(self, role, parts, temperature=None, parse=None, **kwargs):
            self.role, self.prompt = role, parts[0]
            return parse('{"differences": ["B says 0.017 is lower than 0.007"]}')

    checker = Checker()
    found = claim_changes("TSAM scores 0.017, behind EEMC at 0.007.", "TSAM scores 0.017, lower than EEMC's 0.007.", checker)
    assert found == ["B says 0.017 is lower than 0.007"] and checker.role == "fast"
    assert "behind EEMC" in checker.prompt and "lower than EEMC" in checker.prompt
