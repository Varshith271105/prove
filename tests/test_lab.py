import io
import json
import tarfile

import numpy as np

from prove import lab
from prove.lab import ai_signal, arxiv, calibrate, novelty, openalex, overlap, prose, venue_review

TEX = r"""\documentclass{article}
\title{A Small \textbf{Study}\thanks{Funded}}
\begin{document}
\author{Jane Writer}
\begin{abstract}
We study how drafts change when a writer checks every number against the notes before submission. % hidden comment
\end{abstract}
\section{Introduction}
Prior work by others \cite{a,b} shows that careful checking finds about 12\% more errors in long documents.
\begin{figure}\caption{This caption should never be read as prose in the paper at all.}\end{figure}
We use $x_{i}$ for the score, as shown in Fig.~\ref{f}. The second sentence of this paragraph follows the first one directly.
\begin{equation} a = b \end{equation}
\bibliography{refs}
\end{document}
"""


def flat(texts):
    """Word-count vectors: enough for an embedding stand-in."""
    rows = []
    for text in texts:
        v = np.zeros(512)
        for w in overlap.words(text):
            v[sum(map(ord, w)) % 512] += 1
        rows.append(v / (np.linalg.norm(v) or 1))
    return np.array(rows)


def test_prose_keeps_sentences_and_drops_markup():
    text = "\n".join(prose.paragraphs(TEX))
    assert "12% more errors" in text and "We study how drafts change" in text
    for gone in ("caption", "cite", "hidden", "Jane", "a = b", "\\", "{"):
        assert gone not in text
    assert prose.title_of(TEX) == "A Small Study"
    assert len(prose.sentences("Shown by Smith et al. The result holds. It is in Fig. 3 here.")) == 2


def test_passages_lose_no_words():
    paras = [" ".join(f"word{i}" for i in range(n)) + "." for n in (30, 200, 15, 90, 40)]
    assert sum(len(p.split()) for p in prose.passages(paras)) == 375


def fake_calibration():
    return {"detectors": {n: {"threshold": 1.0, "used": n != "roberta", "human_quantiles": [0.0, 0.5, 1.0]} for n in ai_signal.DETECTORS},
            "votes_needed": 2, "held_out": {"human": 3, "generic": 90, "from_notes": 10}}


def test_one_detector_alone_does_not_flag_and_useless_ones_do_not_vote():
    cal = fake_calibration()
    low = {"binoculars": 0, "fast_detectgpt": 0, "desklib": 2, "roberta": 9}
    assert not ai_signal.judge(low, cal)["flagged"]
    assert ai_signal.judge({**low, "binoculars": 2}, cal)["flagged"]
    result = ai_signal.measure(TEX, score_fn=lambda t: {**low, "binoculars": 2}, cal=cal)
    assert result["flagged_share"] == 100 and result["by_detector"]["fast_detectgpt"] == 0 and "roberta" not in result["by_detector"]


def test_calibration_tests_on_papers_it_was_not_set_on_and_drops_a_random_detector():
    rng = np.random.default_rng(1)
    rows = [{"paper": f"p{p}", "kind": "generic" if ai else "human", "n": n, "words": 100, "scores": {"good": rng.normal(4 * ai), "also": rng.normal(4 * ai), "noise": rng.normal()}}
            for p in range(30) for ai in (False, True) for n in range(4)]
    cal = calibrate.fit(rows)
    assert cal["detectors"]["good"]["used"] and not cal["detectors"]["noise"]["used"]
    assert cal["held_out"]["papers"] == 15 and cal["held_out"]["generic"] > 80 and cal["held_out"]["human"] < 15


def test_runs_finds_the_longest_shared_run_only():
    ours = "we say that the quick brown fox jumps over the lazy dog every day".split()
    theirs = "once the quick brown fox jumps over the lazy dog slept".split()
    assert overlap.runs(ours, theirs, 5) == [(3, 9)]
    assert overlap.runs(ours, "nothing in common here at all really".split(), 5) == []


class FakeScholar:
    failures = 0

    def __init__(self, snippets=(), papers=(), down=False):
        self.snippets, self.papers, self.down = snippets, papers, down

    def _get(self, path, params):
        return None if self.down else {"data": [{"paper": {"title": t}, "snippet": {"text": s}} for t, s in self.snippets]}

    def match_title(self, title):
        return None

    def search(self, query, limit=8):
        return list(self.papers)


class NoPhrases:
    def phrase(self, text):
        return None


def test_an_exact_phrase_hit_counts_and_stock_phrases_and_spent_budgets_do_not(tmp_path):
    class Reply:
        def __init__(self, status, count=1):
            self.status_code, self.count = status, count

        def json(self):
            return {"meta": {"count": self.count}, "results": [{"title": "Source", "locations": [{"landing_page_url": "http://arxiv.org/abs/1904.07969"}]}]}

    asked = []
    index = openalex.OpenAlex(get=lambda url, params, timeout: asked.append(params) or Reply(200), cache=tmp_path / "a")
    assert index.phrase("one two three") == [{"title": "Source", "arxiv": "1904.07969"}]
    index.phrase("One two three")
    assert len(asked) == 1  # cached
    assert openalex.OpenAlex(get=lambda *a, **k: Reply(200, 300), cache=tmp_path / "b").phrase("in this paper we") == []
    spent = openalex.OpenAlex(get=lambda *a, **k: Reply(429), cache=tmp_path / "c")
    assert spent.phrase("x y z") is None and spent.spent
    assert openalex.phrase_of("We set x = 3 and the model was then trained on all of the data.") == "the model was then trained on all of"

    class Found:
        def phrase(self, text):
            return [{"title": "Source", "arxiv": None}]

    result = overlap.measure(TEX, scholar=FakeScholar(), phrases=Found(), embed_fn=flat)
    assert result["score"] > 0 and result["matches"][0]["source"] == "Source" and result["coverage"]["exact"] > 0


def test_copied_text_is_scored_with_its_source_and_own_paper_is_ignored():
    copied = "shows that careful checking finds about 12 percent more errors in long documents. careful checking finds about 12% more errors in long documents"
    result = overlap.measure(TEX, "A Small Study", scholar=FakeScholar([("Their Paper", copied)]), phrases=NoPhrases(), embed_fn=flat)
    assert result["score"] > 10 and result["matches"][0]["source"] == "Their Paper" and result["largest_source"]["source"] == "Their Paper"
    own = overlap.measure(TEX, "A Small Study", scholar=FakeScholar([("A small study", copied)]), phrases=NoPhrases(), embed_fn=flat)
    assert own["score"] == 0 and own["matches"] == []


def test_a_dead_search_is_never_a_clean_score():
    long = TEX.replace(r"\begin{equation}", " ".join(f"Sentence number {i} says something new about the topic." for i in range(12)) + r"\begin{equation}")
    result = overlap.measure(long, scholar=FakeScholar(down=True), phrases=NoPhrases(), embed_fn=flat)
    assert result["inconclusive"] is True  # finished with the other sources, but it says it proves nothing


class FakeRouter:
    def __init__(self, *answers):
        self.answers = list(answers)

    def generate(self, role, parts, parse=None, **_):
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        return parse(json.dumps(answer))


def test_novelty_lists_close_work_and_says_whether_it_is_cited():
    papers = [{"title": "Checking numbers in drafts", "abstract": "We study how drafts change when a writer checks numbers.", "year": 2024},
              {"title": "A small study", "abstract": "the paper itself", "year": 2026}]
    router = FakeRouter({"queries": ["draft checking"]}, {"works": [{"n": 1, "shared": "s", "different": "d", "threat": "HIGH"}], "claims_at_risk": ["'careful checking finds about 12% more errors'", "a claim this paper never makes anywhere"], "strongest_angle": "a"})
    result = novelty.measure(TEX, "A Small Study", cited=["Checking Numbers in Drafts"], scholar=FakeScholar(papers=papers), router=router, embed_fn=flat)
    assert [w["title"] for w in result["works"]] == ["Checking numbers in drafts"]
    assert result["works"][0]["threat"] == "high" and result["works"][0]["cited"]
    assert len(result["claims_at_risk"]) == 1


def test_review_drops_invented_quotes_merges_points_and_stays_on_the_scale():
    answer = {"summary": "s", "strengths": ["x"], "soundness": 2, "relevance": 9, "rating": "3.4",
              "weaknesses": [{"point": "The evaluation uses a single document", "severity": "major", "quote": "careful checking finds about"},
                             {"point": "No statistics anywhere", "severity": "minor", "quote": "we tested on ten thousand users"}]}
    result = venue_review.measure(TEX, venue_review.form_for(), router=FakeRouter(answer), embed_fn=flat)
    assert result["rating"] == 3 and result["leaning"] == "reject"
    assert len(result["weaknesses"]) == 2 and len(result["weaknesses"][0]["by"]) == 3 and result["weaknesses"][0]["severity"] == "major"
    assert result["weaknesses"][0]["quote"] and not result["weaknesses"][1]["quote"] and result["quotes_not_in_paper"] == 3
    assert result["criteria"]["soundness"]["mean"] == 2 and "relevance" not in result["criteria"]


def test_arxiv_source_is_joined_in_memory_and_odd_archives_are_harmless():
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name, text in (("main.tex", r"\begin{document}\input{sec/a}\end{document}"), ("sec/a.tex", "Hello"), ("../../evil.tex", "bad")):
            info = tarfile.TarInfo(name)
            info.size = len(text)
            archive.addfile(info, io.BytesIO(text.encode()))
    assert "Hello" in arxiv.join(arxiv._members(buffer.getvalue()))
    assert arxiv._members(b"%PDF-1.5 not an archive") == {}


def test_a_result_remembers_which_version_it_measured(tmp_path):
    lab.save(tmp_path, "overlap", lab.version_of("old"), {"score": 4})
    lab.save(tmp_path, "novelty", lab.version_of("new"), {"works": []})
    report = lab.load(tmp_path)
    assert report["overlap"]["version"] != report["novelty"]["version"] and report["overlap"]["score"] == 4


def test_a_briefly_locked_report_does_not_lose_the_measurement(tmp_path, monkeypatch):
    real, calls = lab.Path.replace, []

    def locked_twice(self, target):
        calls.append(1)
        if len(calls) < 3:
            raise PermissionError("in use")
        return real(self, target)

    monkeypatch.setattr(lab.Path, "replace", locked_twice)
    monkeypatch.setattr(lab.time, "sleep", lambda s: None)
    lab.save(tmp_path, "overlap", "v", {"score": 1})
    assert lab.load(tmp_path)["overlap"]["score"] == 1


def test_panel_uses_different_providers_votes_anonymously_and_shows_the_spread():
    from types import SimpleNamespace

    def review(point, rating):
        return {"summary": "s", "strengths": [], "rating": rating,
                "weaknesses": [{"point": point, "severity": "major", "quote": ""}]}

    class PanelRouter:
        chains = {"reflection": [SimpleNamespace(provider="gemini"), SimpleNamespace(provider="gemini"), SimpleNamespace(provider="groq")]}

        def __init__(self):
            self.leads, self.cross = [], []
            self.answered = SimpleNamespace(model=None)

        def generate(self, role, parts, parse=None, lead=None, **_):
            self.leads.append(lead)
            self.answered.model = f"{lead}:m"
            if "OTHER reviewers" in parts[0]:
                self.cross.append(parts[0])
                count = parts[0].count("(from Reviewer")
                # every voter rejects the point about colour and confirms the rest
                votes = [{"n": i, "vote": "reject" if "colour" in parts[0].split(f"\n{i}. ")[1].split("\n")[0] else "confirm", "why": "w"}
                         for i in range(1, count + 1)]
                return parse(json.dumps({"votes": votes}))
            n = len(self.leads)
            return parse(json.dumps([review("No baseline is compared", 3), review("The figures use poor colour", 7),
                                     review("Only one dataset is used", 5)][n - 1]))

    vectors = {"No baseline is compared": [1, 0, 0], "The figures use poor colour": [0, 1, 0], "Only one dataset is used": [0, 0, 1]}
    import numpy as np

    router = PanelRouter()
    result = venue_review.measure(TEX, venue_review.form_for(), router=router,
                                  embed_fn=lambda texts: np.array([vectors[t] for t in texts], dtype=float))
    assert router.leads[:3] == ["gemini", "groq", "gemini"]
    assert [r["model"] for r in result["reviewers"]] == ["gemini:m", "groq:m", "gemini:m"]
    assert all("Reviewer A" in c or "Reviewer B" in c or "Reviewer C" in c for c in router.cross)
    assert not any("methods" in c.split("THE SUBMISSION")[0] for c in router.cross)  # anonymised
    assert [w["point"] for w in result["disputed"]] == ["The figures use poor colour"]
    assert {w["point"] for w in result["weaknesses"]} == {"No baseline is compared", "Only one dataset is used"}
    assert result["weaknesses"][0]["confirmed"] == 3 and result["cross_reviewed"]
    assert result["spread"]["low"] == min(result["ratings"].values()) and result["spread"]["agreement"] in ("split", "some disagreement")


def test_editor_plan_uses_only_reviewer_points_and_keeps_every_major_one():
    points = [{"point": "No baseline", "severity": "major", "fix": "Compare with X", "by": ["methods"], "confirmed": 3, "section": "Experiments"},
              {"point": "Typos", "severity": "minor", "fix": "Proofread", "by": ["reader"], "confirmed": 2},
              {"point": "No statistics", "severity": "major", "fix": "Report variance over seeds", "by": ["methods"], "confirmed": 2}]
    answer = {"summary": "Promising but thin.",
              "plan": [{"points": [2], "priority": "could", "section": "all", "action": "Proofread the paper."},
                       {"points": [9], "priority": "must", "section": "Intro", "action": "Rewrite the introduction."},  # no such point
                       {"points": [], "priority": "must", "section": "", "action": "Add a user study."},  # the editor's own idea
                       {"points": [1], "priority": "must", "section": "Experiments", "action": "Add the X baseline."}]}
    meta = venue_review.meta_review(points, {"A": 2, "B": 3, "C": 2}, venue_review.form_for(), FakeRouter(answer))["meta"]
    actions = [p["action"] for p in meta["plan"]]
    assert "Rewrite the introduction." not in actions and "Add a user study." not in actions
    assert actions[:2] == ["Add the X baseline.", "Report variance over seeds"]  # the skipped major point comes back as a must
    assert meta["plan"][-1]["priority"] == "could" and meta["plan"][0]["answers"] == ["No baseline"]
    assert meta["recommendation"] == "reject" and meta["summary"] == "Promising but thin."


def test_journal_venues_get_the_journal_form():
    assert "journal" in venue_review.form_of_venue("elsevier-journal")["venue"]
    assert "major revision" in [r["label"] for r in venue_review.form_of_venue("ieee-transactions")["rating"]]
    assert venue_review.form_of_venue("iciptm2027")["venue"] == venue_review.form_for()["venue"]
    assert venue_review.form_of_venue("iclr2025")["venue"] != venue_review.form_for()["venue"]  # its own form


def test_a_panel_on_one_model_family_says_so():
    one = {"a": {"model": "gemini:x"}, "b": {"model": "gemini:y"}, "c": {"model": "gemini:x"}}
    assert "groq could not take this paper" in venue_review.panel_note(one, {"a": "gemini", "b": "groq", "c": "gemini"})
    assert "only provider configured" in venue_review.panel_note(one, {})
    assert venue_review.panel_note({"a": {"model": "gemini:x"}, "b": {"model": "groq:z"}}, {"a": "gemini", "b": "groq"}) is None


def test_free_phrase_sources_skip_stock_phrases_cache_and_report_refusals(tmp_path, monkeypatch):
    from prove.lab import phrases

    class Reply:
        def __init__(self, status, body):
            self.status_code, self._body = status, body

        def json(self):
            return self._body

    calls = []

    def get(url, params=None, **_):
        calls.append(params["srsearch"])
        count = {'"rare words here"': 1, '"very common words"': 40}.get(params["srsearch"], 0)
        return Reply(200, {"query": {"searchinfo": {"totalhits": count}, "search": [{"title": "Photosynthesis"}] * min(count, 5)}})

    wiki = phrases.Wikipedia(get=get, pause=0)
    wiki.cache = tmp_path
    assert wiki.phrase("rare words here") == [{"title": "Wikipedia: Photosynthesis", "arxiv": None}]
    assert wiki.phrase("very common words") == []
    assert wiki.phrase("rare words here") and len(calls) == 2  # the second answer came from the cache
    refusing = phrases.Wikipedia(get=lambda *a, **k: Reply(429, {}), pause=0)
    refusing.cache = tmp_path / "other"
    assert refusing.phrase("anything at all") is None and refusing.spent


def test_a_paraphrase_of_a_cited_paper_is_caught():
    class CitedScholar(FakeScholar):
        def match_title(self, title):
            return {"abstract": "Careful checking of drafts finds roughly twelve percent more errors than a single read."}

    tex = "\\begin{document}\\section{A}Careful draft checking finds roughly twelve more percent errors than a single read of drafts. " \
          "We then describe a completely unrelated method for building bridges out of paper and glue.\\end{document}"
    result = overlap.measure(tex, "T", cited=["Draft checking"], scholar=CitedScholar(), phrases=NoPhrases(), embed_fn=flat)
    found = [r for r in result["reworded"] if r.get("cited")]
    assert len(found) == 1 and found[0]["source"] == "Draft checking" and "bridges" not in found[0]["sentence"]
    assert result["coverage"]["paraphrase_checked_against_cited"] == 1 and found[0]["cited"]


def test_near_copies_full_texts_and_per_source_verdicts():
    """Copy-and-swap-a-few-words is caught, a source opened in full is compared sentence by sentence, two matching
    sentences make a verdict, one is a coincidence, and a mirror is listed under its original."""
    source = ("Our framework trains a small encoder on unlabeled clinical notes and transfers it to rare disease coding. "
              "The encoder reaches high accuracy on the held out hospital while using far fewer labeled notes than before. "
              "We release the code and the trained weights for others to reproduce every experiment we report here.")
    def swap(sentence):  # a word changed every eighth word: no 8-word run is left
        ws = sentence.split()
        return " ".join("varied" if i % 8 == 7 else w for i, w in enumerate(ws))

    first, second = [x.strip() + "." for x in source.split(".")[:2]]
    # an unrelated sentence between them, so no 8-word run can cross from one copied sentence into the next
    tex = ("\\begin{document}\\section{A}" + swap(first) + " Bridges made of paper and glue can carry surprising loads when "
           "the folds are arranged in careful triangles. " + swap(second) + "\\end{document}")

    class Snippets(FakeScholar):
        def _get(self, path, params):
            return {"data": [{"paper": {"title": "Clinical encoders", "corpusId": 7}, "snippet": {"text": "transfers it to rare disease coding"}}]}

    opened = []
    result = overlap.measure(tex, "T", scholar=Snippets(), phrases=NoPhrases(), embed_fn=flat,
                             open_full_text=lambda name: opened.append(name) or source)
    assert opened == ["Clinical encoders"]
    verdict = result["sources"][0]
    assert verdict["source"] == "Clinical encoders" and verdict["verdict"] == "copied" and verdict["copied"] == 2 and verdict["full_text"]
    assert all("Bridges" not in e["ours"] for e in verdict["evidence"])
    assert any(m.get("near_copy") for m in result["matches"])  # handed to the rewording agent like any copy
    assert 0 < result["text_match_percent"] < 100


def test_a_mirror_is_folded_under_its_original():
    sents = ["one two three four five six", "seven eight nine ten eleven twelve", "thirteen fourteen fifteen sixteen seventeen"]
    copied = {(0, "Original"): 1.0, (1, "Original"): 1.0, (2, "Original"): 0.8, (0, "Mirror site"): 1.0, (1, "Mirror site"): 1.0}
    out = overlap.verdicts(sents, copied, [], set(), {"Original": [" ".join(sents)], "Mirror site": [" ".join(sents[:2])]})
    assert [v["source"] for v in out] == ["Original"] and out[0]["also_found_at"] == ["Mirror site"]


def test_full_text_fetching_never_reaches_a_private_address(monkeypatch):
    import socket

    from prove.lab import fulltext

    addresses = {"journal.example": "93.184.216.34", "inside.example": "10.0.0.5"}
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, port: [(0, 0, 0, "", (addresses.get(host, host), 0))])
    assert fulltext.public_url("https://journal.example/paper")
    for bad in ("http://127.0.0.1/x", "http://inside.example/x", "file:///etc/passwd", "ftp://journal.example/x", "http://169.254.169.254/"):
        assert not fulltext.public_url(bad), bad

    import pymupdf

    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), "Full text of the paper " * 3)
    pdf = doc.tobytes()

    class Reply:
        def __init__(self, status, body=b"", kind="text/html", location=None):
            self.status_code, self.body, self.headers = status, body, {"content-type": kind}
            if location:
                self.headers["location"] = location

        def iter_content(self, size):
            yield self.body

    pages = {"https://journal.example/paper": Reply(200, b'<html><head><meta name="citation_pdf_url" content="/paper.pdf"></head>'
                                                         b"<body><nav>menu</nav><article>Abstract only</article></body></html>"),
             "https://journal.example/paper.pdf": Reply(200, pdf, "application/pdf"),
             "https://journal.example/sneaky": Reply(302, location="http://inside.example/secret")}
    get = lambda url, **_: pages[url]  # noqa: E731
    monkeypatch.setattr(fulltext, "MIN_WORDS", 5)
    assert "Full text of the paper" in fulltext.text_of("https://journal.example/paper", get)
    assert fulltext.fetch("https://journal.example/sneaky", get) is None  # the redirect pointed inside
    assert fulltext.urls_for({"openAccessPdf": {"url": "https://oa.example/p.pdf"}, "externalIds": {"ArXiv": "2101.00001", "DOI": "10.1/x"}}) == [
        "https://oa.example/p.pdf", "https://arxiv.org/pdf/2101.00001", "https://doi.org/10.1/x"]


def test_three_close_sentences_make_a_paraphrase_one_related_work_line_does_not():
    sents = [f"sentence number {i} about the method" for i in range(6)]
    paraphrase = {"Source A": {0: ("theirs 0", 0.86), 1: ("theirs 1", 0.8), 2: ("theirs 2", 0.77)}}
    related = {"Source B": {3: ("they propose X", 0.92), 4: ("theirs 4", 0.76)}}
    out = overlap.verdicts(sents, {}, [], set(), {"Source A": ["a"], "Source B": ["b"]}, {**paraphrase, **related})
    assert [(v["source"], v["verdict"]) for v in out] == [("Source A", "paraphrased")]
    assert len(out[0]["evidence"]) == 3 and all(e["kind"] == "reworded" for e in out[0]["evidence"])


def test_a_copied_abstract_is_found_by_topic_even_when_sentence_lookups_find_nothing():
    abstract = ("We introduce a new language representation model which pre-trains deep bidirectional representations from "
                "unlabeled text by jointly conditioning on both left and right context in all layers. The pre-trained model can be "
                "fine-tuned with just one additional output layer to create state-of-the-art models for a wide range of tasks.")
    scholar = FakeScholar(papers=[{"title": "BERT", "abstract": abstract}])
    tex = "\\begin{document}\\section{A}" + abstract + "\\end{document}"
    result = overlap.measure(tex, "Masked Bidirectional Pretraining", scholar=scholar, phrases=NoPhrases(), embed_fn=flat)
    assert [(v["source"], v["verdict"]) for v in result["sources"]] == [("BERT", "copied")]
    assert result["coverage"]["topic_papers"] == 1 and not result["inconclusive"]


def test_lookups_run_in_parallel_so_a_check_takes_as_long_as_the_slowest_service():
    import time

    delay = 0.03

    class Slow:
        def __init__(self, name):
            self.name = name

        def phrase(self, text):
            time.sleep(delay)
            return []

    class SlowScholar(FakeScholar):
        def _get(self, path, params):
            time.sleep(delay)
            return {"data": []}

    sentences_ = " ".join(f"Sentence number {i} describes a different part of the method in plain words here." for i in range(12))
    tex = "\\begin{document}\\section{A}" + sentences_ + "\\end{document}"
    started = time.perf_counter()
    result = overlap.measure(tex, "", scholar=SlowScholar(), phrases=Slow("OpenAlex"), extra=[Slow("Europe PMC"), Slow("Wikipedia")],
                             embed_fn=flat, topic_search=False)
    took = time.perf_counter() - started
    one_after_another = 4 * 12 * delay  # four services, twelve sentences each
    assert took < 0.6 * one_after_another, (took, one_after_another)
    assert result["coverage"]["also_searched"] == {"Europe PMC": 12, "Wikipedia": 12} and result["coverage"]["exact"] == 12


def test_a_source_found_by_one_sentence_is_compared_with_every_sentence():
    abstract = ("Residual networks learn residual functions with reference to the layer inputs. "
                "This reformulation makes very deep networks much easier to optimize in practice. "
                "Deeper residual networks gain accuracy from considerably increased depth on image benchmarks.")
    ours = ("Layer inputs serve as the reference from which residual networks learn their residual functions. "
            "Very deep networks become much easier to optimize in practice with this reformulation. "
            "On image benchmarks deeper residual networks gain accuracy from considerably increased depth.")

    class Leads(FakeScholar):
        def _get(self, path, params):  # only the first sentence leads to the source
            first = "Layer inputs" in params.get("query", "")
            return {"data": [{"paper": {"title": "Deep Residual Learning", "corpusId": 9}, "snippet": {"text": "residual functions"}}] if first else []}

        def batch(self, ids, fields="title,abstract"):
            assert ids == ["CorpusId:9"]
            return [{"title": "Deep Residual Learning", "abstract": abstract}]

    tex = "\\begin{document}\\section{A}" + ours + "\\end{document}"
    result = overlap.measure(tex, "Shortcut Connections", scholar=Leads(), phrases=NoPhrases(), embed_fn=flat, open_full_text=lambda n: None)
    assert [(v["source"], v["verdict"]) for v in result["sources"]] == [("Deep Residual Learning", "paraphrased")]


def test_scholar_batch_is_one_request_and_cached(tmp_path):
    from prove.scholar import Reply, Scholar

    calls = []

    def post(url, params, body, headers):
        calls.append(body["ids"])
        return Reply(200, [{"title": "A", "abstract": "x"}, None], {})

    scholar = Scholar(api_key="k", cache_dir=tmp_path, sleep=lambda s: None)
    assert scholar.batch(["CorpusId:1", "CorpusId:2"], post=post) == [{"title": "A", "abstract": "x"}, None]
    assert scholar.batch(["CorpusId:1", "CorpusId:2"], post=post) and calls == [["CorpusId:1", "CorpusId:2"]]


def test_measurements_run_in_two_groups_and_all_results_are_saved(tmp_path, monkeypatch):
    import threading
    import types

    from prove.lab import __main__ as lab_main

    seen = {}

    def fake(name):
        def measure(*_a, **_k):
            seen[name] = threading.current_thread().name
            return {"value": name}
        module = types.SimpleNamespace(measure=measure, measure_reusing=lambda *a, **k: measure(), form_of_venue=lambda v: None)
        return module

    monkeypatch.setattr(lab_main, "_instrument", fake)
    monkeypatch.setattr(lab_main, "paper_files", lambda d: ("\\section{A} Text.", "Title"))
    monkeypatch.setattr(lab_main, "own_versions", lambda d: [])
    monkeypatch.setattr(lab_main, "cited_titles", lambda d, tex: [])
    report = lab_main.run(tmp_path, ["ai_signal", "overlap", "novelty", "review", "template", "language"])
    assert all(report[n]["ok"] for n in ("ai_signal", "overlap", "novelty", "template", "language"))
    assert seen["overlap"] == seen["novelty"]  # the literature searches share one thread (one request a second)
    assert seen["overlap"] != seen["ai_signal"]  # and run alongside the rest
