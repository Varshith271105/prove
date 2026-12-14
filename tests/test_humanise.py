"""The humaniser changes style only: everything that carries meaning is locked, and every gate must pass."""
import pytest

from prove.revise import humanise

PARA = ("Furthermore, it is crucial to note that our method leverages a robust pipeline \\cite{smith2020}, which notably "
        "achieves 91.2\\% accuracy on $n=500$ documents, as shown in Table~\\ref{tab:main}. Moreover, this pivotal result "
        "underscores the seamless integration of the approach into the realm of practical document processing systems today.")
PLAIN_REWRITE = ("Our method uses a pipeline {T0} that reaches {T1} accuracy on {T2} documents, as Table{T3}{T4} shows. "
                 "The result shows the approach fits into practical document processing systems that people use today, "
                 "and it does so without any extra steps for the people who run it.")


class Router:
    def __init__(self, answers):
        self.answers, self.prompts = list(answers), []

    def generate(self, role, parts, temperature=None, parse=None, **kwargs):
        self.prompts.append(parts[0])
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]  # the last answer repeats
        return parse('{"paragraph": "%s"}' % answer.replace("\\", "\\\\"))


def _tokens(text):
    locked, table = humanise.protect(PARA)
    keys = list(table)
    return text.format(**{f"T{i}": keys[i] for i in range(len(keys))}), table


@pytest.fixture(autouse=True)
def no_model_claim_check(monkeypatch):
    from prove.agents import facts

    monkeypatch.setattr(facts, "unsupported", lambda statements, notes: [])
    monkeypatch.setattr(humanise, "claim_changes", lambda original, rewritten, router: [])


def test_protect_locks_citations_numbers_maths_and_commands():
    locked, table = humanise.protect(PARA)
    assert "\\cite" not in locked and "91.2" not in locked and "$" not in locked and "\\ref" not in locked
    assert humanise.restore(locked, table) == PARA
    assert set(table.values()) >= {"\\cite{smith2020}", "91.2\\%", "$n=500$", "~", "\\ref{tab:main}"}


def test_a_rewrite_that_passes_every_gate_is_kept_with_tokens_restored():
    answer, _ = _tokens(PLAIN_REWRITE)
    text = humanise.plain(PARA)
    new, why = humanise.rewrite(PARA, text, 5.0, "notes", Router([answer]), score=lambda t: 1.0, similar=lambda a, b: 0.95)
    assert why == "" and "\\cite{smith2020}" in new and "91.2\\%" in new and "$n=500$" in new and "Table~\\ref{tab:main}" in new
    assert "crucial" not in new


def test_lost_tokens_are_retried_with_the_reason_then_refused():
    router = Router(["Our method is good and fast.", "Still no tokens here at all."])
    new, why = humanise.rewrite(PARA, humanise.plain(PARA), 5.0, "notes", router, score=lambda t: 1.0, similar=lambda a, b: 0.95)
    assert new is None and "missing" in why and "was not used because tokens missing" in router.prompts[1]


@pytest.mark.parametrize("score, similar, answer, reason", [
    (lambda t: 9.0, lambda a, b: 0.95, PLAIN_REWRITE, "did not score it lower"),
    (lambda t: 1.0, lambda a, b: 0.5, PLAIN_REWRITE, "meaning drifted"),
    (lambda t: 1.0, lambda a, b: 0.95, "Uses {T0} {T1} {T2} Table{T3}{T4}.", "length changed"),
    (lambda t: 1.0, lambda a, b: 0.95, PLAIN_REWRITE + " A t-test confirmed this.", "not in your notes"),
])
def test_each_gate_refuses(score, similar, answer, reason):
    answer, _ = _tokens(answer)
    new, why = humanise.rewrite(PARA, humanise.plain(PARA), 5.0, "notes", Router([answer, answer]), score=score, similar=similar)
    assert new is None and reason in why


def test_added_latex_is_refused():
    answer, _ = _tokens(PLAIN_REWRITE + " See \\cite{{other}}.")
    new, why = humanise.rewrite(PARA, humanise.plain(PARA), 5.0, "notes", Router([answer, answer]), score=lambda t: 1.0, similar=lambda a, b: 0.95)
    assert new is None and "LaTeX" in why


def test_only_flagged_prose_paragraphs_are_candidates():
    tex = ("\\begin{document}\n\\section{Intro}\n" + PARA + "\n\n" + PARA.replace("Furthermore", "Plainly") +
           "\n\n\\begin{figure}\\caption{x}\\end{figure}\n\nShort one.\n\n\\bibliography{refs}\n" + PARA + "\n\\end{document}")
    found = humanise.candidates(tex, lambda t: 9.0 if "Furthermore" in t else 1.0, threshold=2.0)
    # the two intro paragraphs share one detector passage, so both are rewritten; nothing after the bibliography is
    assert [f[0] for f in found] == [PARA, PARA.replace("Furthermore", "Plainly")]


def test_reading_ease_prefers_short_plain_sentences():
    assert humanise.reading_ease("The cat sat. It was warm.") > humanise.reading_ease(
        "Notwithstanding considerable methodological heterogeneity, the investigation substantiated hypothesised relationships.")


def test_plain_pass_removes_filler_but_never_touches_maths_citations_or_references():
    tex = ("\\begin{document}\nFurthermore, we utilize a model \\cite{a} in order to delve into $x_{utilize}$. "
           "It is worth noting that the method leverages data.\n\\bibliography{utilize}\n\\end{document}")
    new, count = humanise.plain_pass(tex)
    assert count == 6  # Furthermore, utilize, in order to, delve into, worth noting, leverages
    assert "We use a model \\cite{a} to examine $x_{utilize}$. The method uses data." in new
    assert "\\bibliography{utilize}" in new


def test_habits_steer_the_rewrite_prompt(monkeypatch):
    from prove.lab import style

    monkeypatch.setattr(style, "model", lambda: {"x": 1})
    monkeypatch.setattr(style, "reasons", lambda text, m, top=4: [{"what": "stock words (crucial)", "fix": "cut them"}])
    answer, _ = _tokens(PLAIN_REWRITE)
    router = Router([answer])
    humanise.rewrite(PARA, humanise.plain(PARA), 5.0, "notes", router, score=lambda t: 1.0, similar=lambda a, b: 0.95,
                     habits=humanise.habits_of(humanise.plain(PARA)))
    assert "stock words (crucial): cut them" in router.prompts[0]
