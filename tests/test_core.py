import pytest

from prove import latex, textutil
from prove.llm import LLMError, Reply, Router
from prove.scholar import RateLimiter, Scholar


# --- model router ---------------------------------------------------------

def gemini_ok(text):
    return Reply(200, {"candidates": [{"content": {"parts": [{"text": text}]}, "finishReason": "STOP"}]}, {})


def groq_ok(text):
    return Reply(200, {"choices": [{"message": {"content": text}, "finish_reason": "stop"}]}, {})


class Clock:
    def __init__(self):
        self.now, self.slept = 0.0, []

    def __call__(self):
        return self.now

    def sleep(self, s):
        self.slept.append(s)
        self.now += s


def router(replies, chain="gemini:a,groq:b", **kw):
    calls, clock = [], Clock()

    def send(spec, request):
        calls.append(spec.name)
        reply = replies[spec.name].pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    r = Router({"writer": chain}, send=send, sleep=clock.sleep, clock=clock, cache_dir=None, **kw)
    return r, calls, clock


def test_busy_model_falls_back_to_next():
    r, calls, _ = router({"a": [Reply(503, {}, {})], "b": [groq_ok("hi")]})
    assert r.generate("writer", ["q"]) == "hi"
    assert calls == ["a", "b"]


def test_daily_quota_disables_model_for_the_run():
    daily = Reply(429, {"error": {"details": [{"violations": [{"quotaId": "RequestsPerDay-FreeTier"}]}]}}, {})
    r, calls, _ = router({"a": [daily], "b": [groq_ok("1"), groq_ok("2")]})
    r.generate("writer", ["q"])
    r.generate("writer", ["q2"])
    assert calls == ["a", "b", "b"]


def test_waits_for_cooldown_when_every_model_is_limited():
    limited = Reply(429, {"error": {"details": [{"retryDelay": "7s"}]}}, {})
    r, _, clock = router({"a": [limited, gemini_ok("done")]}, chain="gemini:a")
    assert r.generate("writer", ["q"]) == "done"
    assert clock.slept == [7.0]


def test_dropped_connection_is_retried_on_same_model():
    r, calls, _ = router({"a": [ConnectionError("proxy"), gemini_ok("ok")]})
    assert r.generate("writer", ["q"]) == "ok"
    assert calls == ["a", "a"]


def test_a_model_that_hangs_is_skipped_at_once(capsys):
    r, calls, _ = router({"a": [ConnectionError("no answer within 420s (ReadTimeout)")], "b": [groq_ok("ok")]})
    assert r.generate("writer", ["q"]) == "ok"
    assert calls == ["a", "b"]  # not three more 7-minute waits on the same model
    assert "gave no answer in 420s" in capsys.readouterr().out


def test_every_wait_is_limited_and_says_why():
    hang = ConnectionError("no answer within 420s (ReadTimeout)")

    def slow_send(spec, request):
        clock.now += request["_timeout"]
        raise hang

    clock = Clock()
    r = Router({"writer": "gemini:a,gemini:b,gemini:c,gemini:d"}, send=slow_send, sleep=clock.sleep, clock=clock, cache_dir=None)
    with pytest.raises(LLMError, match="within 25 minutes|not answering"):
        r.generate("writer", ["q"])
    assert clock.now <= 1500 + 420  # minutes, not hours


def test_unparseable_answer_is_retried():
    r, calls, _ = router({"a": [gemini_ok("nope"), gemini_ok('{"x": 1}')]})
    assert r.generate("writer", ["q"], parse=textutil.parse_json) == {"x": 1}
    assert calls == ["a", "a"]


def test_large_prompt_skips_groq():
    r, calls, _ = router({"a": [gemini_ok("ok")], "b": []}, chain="groq:b,gemini:a")
    r.generate("writer", ["x" * 100_000])
    assert calls == ["a"]


def test_gives_up_with_clear_error_when_all_models_are_gone():
    r, _, _ = router({"a": [Reply(404, {"error": {"message": "gone"}}, {})]}, chain="gemini:a")
    with pytest.raises(LLMError, match="gone"):
        r.generate("writer", ["q"])


def test_cache_avoids_second_request(tmp_path):
    calls = []

    def send(spec, request):
        calls.append(1)
        return gemini_ok("cached")

    r = Router({"writer": "gemini:a"}, send=send, cache_dir=tmp_path)
    assert r.generate("writer", ["q"]) == r.generate("writer", ["q"]) == "cached"
    assert len(calls) == 1


# --- Semantic Scholar -----------------------------------------------------

def test_rate_limiter_spaces_requests():
    clock = Clock()
    limiter = RateLimiter(1.0, clock=clock, sleep=clock.sleep)
    for _ in range(3):
        limiter.wait()
    assert clock.slept == [1.0, 1.0]


def test_scholar_retries_after_429_instead_of_dropping_the_paper():
    clock = Clock()
    replies = [Reply(429, {}, {}), Reply(200, {"data": [{"title": "Attention is All you Need"}]}, {})]
    s = Scholar("k", fetch=lambda url, params, headers: replies.pop(0),
                clock=clock, sleep=clock.sleep, cache_dir=None)
    assert s.match_title("Attention Is All You Need")["title"] == "Attention is All you Need"


def test_scholar_rejects_a_different_paper():
    s = Scholar("k", fetch=lambda *a: Reply(200, {"data": [{"title": "Cooking with garlic"}]}, {}),
                cache_dir=None, sleep=lambda s: None)
    assert s.match_title("Attention Is All You Need") is None


# --- parsing and LaTeX safety ---------------------------------------------

def test_parse_json_handles_fences_and_latex_backslashes():
    assert textutil.parse_json('x\n```json\n{"a": "\\alpha"}\n```')["a"].endswith("alpha")
    assert textutil.parse_json("no json here") is None


TEMPLATE = r"""\documentclass{article}
\usepackage{venue}
\usepackage{hyperref}
\title{My Title}
\author{Anon}
\begin{document}
\maketitle
body here
\bibliography{references}
\bibliographystyle{venuebst}
\end{document}
"""


def test_template_preamble_and_bibstyle_survive_a_rewrite():
    generated = r"""\documentclass[12pt]{report}
\usepackage{geometry}
\usepackage{booktabs}
\newcommand{\ours}{X}
\title{A {Nested} Title}
\author{Invented Person}
\begin{document}
\maketitle
new body
\bibliographystyle{plain}
\bibliography{references}
\end{document}
"""
    out = latex.enforce_template(TEMPLATE, generated)
    preamble = out.split(r"\begin{document}")[0]
    assert preamble.startswith(r"\documentclass{article}")
    assert "geometry" not in out and "Invented" not in out
    assert r"\usepackage{booktabs}" in preamble and r"\newcommand{\ours}{X}" in preamble
    assert preamble.index("booktabs") < preamble.index("hyperref")
    assert r"\title{A {Nested} Title}" in preamble
    assert r"\bibliographystyle{venuebst}" in out and "{plain}" not in out
    assert "new body" in out


def test_enforce_template_rejects_a_fragment():
    with pytest.raises(ValueError):
        latex.enforce_template(TEMPLATE, "just a paragraph")


def test_unknown_citations_are_removed():
    tex, removed = latex.strip_unknown_citations(r"A~\cite{good,fake}. B~\citep{fake2}.", {"good"})
    assert tex == r"A~\cite{good}. B."
    assert removed == ["fake", "fake2"]


def test_unverified_numbers_flags_only_values_missing_from_log():
    tex = r"\begin{tabular}{ll} Ours & 78.50 \\ Base & 91.3 \end{tabular} text 12.7"
    assert latex.unverified_numbers(tex, "accuracy 78.5 on set") == ["91.3"]
