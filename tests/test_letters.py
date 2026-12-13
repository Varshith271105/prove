"""Letters never claim a change that was not made: revised text is quoted from the record, the rest is [TODO]."""
import json

import numpy as np

from prove import letters


class Router:
    def __init__(self):
        self.prompts = []

    def generate(self, role, parts, parse=None, **_):
        self.prompts.append(parts[0])
        return parse(json.dumps({"reply": "Thank you; we clarified this.", "comments": [
            {"reviewer": "Reviewer 1", "comment": "The baselines are not described."},
            {"reviewer": "Reviewer 2", "comment": "Please add a user study."}]}))


def embed(texts):  # "baseline" texts point one way, everything else another
    return np.array([[1.0, 0.0] if "baseline" in t.lower() else [0.0, 1.0] for t in texts])


def test_response_quotes_kept_changes_and_marks_the_rest_todo(tmp_path):
    (tmp_path / "final_paper.tex").write_text("\\title{A Study}\\begin{document}\\begin{abstract}We study it.\\end{abstract}\\end{document}", encoding="utf-8")
    (tmp_path / "revise_state.json").write_text(json.dumps({"decisions": [
        {"kind": "accepted", "text": "1 edit kept", "version_n": 3, "points": ["Baselines are unclear"],
         "edits": [{"point": "Baselines are unclear", "before": "We compare.", "after": "We compare with BM25 and DPR baselines."}]},
        {"kind": "rejected", "text": "refused", "edits": [{"point": "user study", "after": "We ran a user study."}]}]}), encoding="utf-8")
    text = letters.response(tmp_path, "Reviewer 1: The baselines are not described. Reviewer 2: Please add a user study.",
                            router=Router(), embed_fn=embed)
    assert "> We compare with BM25 and DPR baselines." in text and "version 3" in text
    assert "We ran a user study." not in text  # a refused change is never quoted as done
    assert text.count("[TODO: answer this comment") == 1 and "1 of 2 comments are answered" in text
