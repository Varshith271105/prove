"""The language check keeps real issues and drops what academic text trips: repeated technical terms, acronyms, LaTeX."""
import pytest

from prove.lab import ai_signal, language


class Reply:
    def __init__(self, status, body=None, kind="application/json"):
        self.status_code, self._body, self.headers = status, body or {}, {"content-type": kind}

    def json(self):
        return self._body


TEX = ("\\begin{document}\\section{A}We trains the Transformerish encoder on the corpus and it reach good results here. "
       "The Transformerish encoder uses BERT tokens and the GPU budget stays small for every single experiment.\\end{document}")


def fake(url, data=None, **_):
    text = data["text"]
    def at(word, category, rule="R", replacements=()):
        i = text.index(word)
        return {"offset": i, "length": len(word), "message": f"about {word}", "rule": {"id": rule, "category": {"id": category}},
                "replacements": [{"value": r} for r in replacements]}
    return Reply(200, {"matches": [at("trains", "GRAMMAR", replacements=["train"]), at("Transformerish", "TYPOS"),
                                   at("BERT", "TYPOS"), at("reach", "GRAMMAR", replacements=["reaches"])]})


def test_keeps_grammar_and_drops_technical_terms(tmp_path, monkeypatch):
    monkeypatch.setattr(language, "CACHE", tmp_path)
    monkeypatch.setattr(language, "PAUSE", 0)
    result = language.measure(TEX, post=fake)
    assert [i["text"] for i in result["issues"]] == ["trains", "reach"]  # the repeated term and the acronym are dropped
    assert result["issues"][0]["suggestions"] == ["train"] and result["by_category"] == {"grammar": 2}


def test_a_network_that_blocks_the_service_is_named(tmp_path, monkeypatch):
    monkeypatch.setattr(language, "CACHE", tmp_path)
    with pytest.raises(ai_signal.LabError, match="network blocks LanguageTool"):
        language.measure(TEX, post=lambda *a, **k: Reply(403, kind="text/html; charset=UTF-8"))
