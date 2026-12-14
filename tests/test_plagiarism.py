"""The whole-paper paraphrase check: alignment, discovery, the advisory judge and the verdict rules (no network)."""
import json
import sys
from pathlib import Path

import numpy as np
import pytest

from prove.lab import align, discover, overlap, paraphrase


def flat(texts):
    """Word-count vectors: an embedding stand-in where shared words mean similar sentences."""
    rows = []
    for text in texts:
        v = np.zeros(512)
        for w in overlap.words(text):
            v[sum(map(ord, w)) % 512] += 1
        rows.append(v / (np.linalg.norm(v) or 1))
    return np.array(rows)


SOURCE = [f"The source paper states fact number {w} about layers, gradients and {w} training curves." for w in
          ("alpha", "beta", "gamma", "delta", "epsilon", "zeta", "eta", "theta", "iota", "kappa")]
UNRELATED = [f"Bridges of paper and glue carry loads when folds number {w} are arranged in triangles." for w in
             ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten")]


class FakeRouter:
    def __init__(self, *answers, error=None):
        self.answers, self.error, self.prompts = list(answers), error, []

    def generate(self, role, parts, parse=None, **_):
        self.prompts.append(parts[0])
        if self.error:
            raise self.error
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        return parse(answer if isinstance(answer, str) else json.dumps(answer))


# ---------------------------------------------------------------- align.py

def test_names_are_camel_case_acronyms_and_hyphenated_not_ordinary_capitalised_words():
    found = align.names(["We present DuoLex, unlike BERT and Sentence-BERT, trained on GPUs. The model works."])
    assert {"DuoLex", "BERT", "Sentence-BERT", "GPUs"} <= found
    assert "We" not in found and "The" not in found


def test_a_name_only_one_side_uses_is_made_neutral_and_a_shared_one_is_kept():
    ours, theirs = align.renamed(["DuoLex beats the baseline on GLUE."], ["BERT beats the baseline on GLUE."])
    assert ours == ["the method beats the baseline on GLUE."] and theirs == ["the method beats the baseline on GLUE."]


def test_extracted_multiword_names_are_neutralised_and_the_longest_name_goes_whole():
    ours, _ = align.renamed(["Bypass Learning adds the input back."], ["Residual learning adds the input back."], extra=["Bypass Learning"])
    assert ours == ["the method adds the input back."]
    assert align.neutralise(["Sentence-BERT is fast"], {"BERT", "Sentence-BERT"}) == ["the method is fast"]
    kept, _ = align.renamed(["The Transformer adds the input back."], ["The Transformer adds it back."], extra=["Transformer"])
    assert kept == ["The Transformer adds the input back."]  # the source uses the name too: it is not an invented one


def test_windows_hold_every_sentence_and_every_neighbouring_pair():
    units = align.windows(["a", "b", "c"])
    assert units == [(0, 0, "a"), (1, 1, "b"), (2, 2, "c"), (0, 1, "a b"), (1, 2, "b c")]
    assert align.windows(["a", "b"], size=1) == [(0, 0, "a"), (1, 1, "b")]


def test_in_order_counts_the_longest_run_that_follows_the_source():
    assert align.in_order([(0, 1), (1, 5), (2, 2), (3, 3), (4, 9)]) == 4  # 1, 2, 3, 9
    assert align.in_order([(0, 9), (1, 8), (2, 7)]) == 1
    assert align.in_order([]) == 0


def test_a_sentence_merged_from_two_source_sentences_aligns_better_with_windows():
    theirs = ["Training curves of deep plain networks flatten early.", "Adding identity shortcuts removes this flattening entirely."]
    ours = ["Training curves of deep plain networks flatten early, and adding identity shortcuts removes this flattening entirely."]
    single = align.align(ours, theirs, flat, use_windows=False)[0][1]
    paired = align.align(ours, theirs, flat, use_windows=True)[0][1]
    assert paired > single + 0.15


def test_renaming_raises_the_similarity_of_a_sentence_that_only_differs_by_the_name():
    ours, theirs = ["We train DuoLex on books."], ["We train BERT on books."]
    assert align.align(ours, theirs, flat, rename=True)[0][1] > align.align(ours, theirs, flat, rename=False)[0][1]


def test_summary_counts_aligned_sentences_and_those_in_order():
    best = {0: ("x", 0.9, 0), 1: ("y", 0.85, 3), 2: ("z", 0.95, 1), 3: ("w", 0.5, 2)}
    assert align.summary(best, 0.8) == (3, 2)


# ---------------------------------------------------------------- discover.py

def test_without_a_model_the_title_and_opening_sentences_are_the_queries():
    out = discover.brief("Bypass Learning for Deep Nets", ["First sentence here.", "Second one.", "Third.", "Fourth."])
    assert out["by"] == "text" and out["queries"] == ["Bypass Learning for Deep Nets", "First sentence here."] and len(out["claims"]) == 3
    assert discover.brief("Short", ["Too short"])["queries"] == []


def test_the_model_brief_is_cleaned_and_keeps_the_title_query():
    router = FakeRouter({"queries": ["deep residual learning image recognition", "x", 7], "names": ["Bypass Learning"],
                         "claims": ["Layers learn a residual function with reference to the layer inputs."]})
    out = discover.brief("Bypass Learning for Deep Nets", ["s"], router)
    assert out["by"] == "model" and out["queries"] == ["deep residual learning image recognition", "Bypass Learning for Deep Nets"]
    assert "Bypass Learning for Deep Nets" in router.prompts[0]
    assert out["names"] == ["Bypass Learning"] and len(out["claims"]) == 1


@pytest.mark.parametrize("router", [FakeRouter("not json at all"), FakeRouter(error=RuntimeError("quota"))])
def test_a_silent_or_broken_model_falls_back_to_the_text(router):
    assert discover.brief("Bypass Learning for Deep Nets", ["s"], router)["by"] == "text"


class FakeLanes:
    def __init__(self, answers=None, down=()):
        self.answers, self.down, self.asked = answers or {}, set(down), []

    def _answer(self, lane, text):
        self.asked.append((lane, text))
        return None if lane in self.down else self.answers.get(lane, [])

    def s2_search(self, q):
        return self._answer("s2_search", q)

    def s2_snippets(self, q):
        return self._answer("s2_snippets", q)

    def arxiv(self, q):
        return self._answer("arxiv", q)

    def openalex_search(self, q):
        return self._answer("openalex", q)

    def crossref_search(self, q):
        return self._answer("crossref", q)


def test_candidates_are_merged_by_title_across_lanes_and_the_paper_itself_is_skipped():
    lanes = FakeLanes({"s2_search": [{"title": "Deep Residual Learning for Image Recognition", "abstract": "We present ...", "corpus_id": 1}],
                       "arxiv": [{"title": "Deep residual learning for image recognition.", "arxiv": "1512.03385"}],
                       "crossref": [{"title": "Bypass Learning for Deep Nets", "doi": "10.1/own"}]})
    brief = {"queries": ["q1", "q2"], "claims": ["c1"]}
    found, asked, failed = discover.candidates(brief, lanes, own=lambda t: t.startswith("Bypass"))
    assert list(found) == ["Deep Residual Learning for Image Recognition"]
    record = found["Deep Residual Learning for Image Recognition"]
    assert record["found_by"] == ["s2_search", "arxiv"] and record["arxiv"] == "1512.03385" and record["corpus_id"] == 1
    assert failed == 0 and asked == 2 + 1 + 2 + 2 + 2  # s2 search, snippets, arXiv, OpenAlex, Crossref


def test_failed_lanes_are_counted_and_arxiv_gets_at_most_three_queries():
    lanes = FakeLanes(down={"openalex"})
    found, asked, failed = discover.candidates({"queries": ["a", "b", "c", "d", "e"], "claims": []}, lanes)
    assert failed == 5 and sum(lane == "arxiv" for lane, _ in lanes.asked) == 3
    discover.candidates({"queries": ["a"], "claims": ["c"]}, lanes, use=("s2_snippets",))
    assert lanes.asked[-1] == ("s2_snippets", "c")


def test_open_index_answers_are_cached_and_a_long_refusal_stops_further_requests(tmp_path, monkeypatch):
    monkeypatch.setattr(discover, "CACHE", tmp_path)
    monkeypatch.setattr(discover.time, "sleep", lambda s: None)

    class Reply:
        def __init__(self, status, body=None, headers=None):
            self.status_code, self._body, self.headers = status, body or {}, headers or {}

        def json(self):
            return self._body

    calls = []
    good = discover._Cached("x", get=lambda url, **k: calls.append(url) or Reply(200, {"results": [1]}), pause=0)
    assert good.fetch("https://api.example/works", {"q": 1}) == {"results": [1]}
    assert good.fetch("https://api.example/works", {"q": 1}) == {"results": [1]} and len(calls) == 1
    refused = discover._Cached("y", get=lambda url, **k: calls.append(url) or Reply(429, headers={"retry-after": "40"}), pause=0)
    assert refused.fetch("https://api.example/works", {"q": 2}) is None and refused.spent
    assert refused.fetch("https://api.example/works", {"q": 3}) is None and len(calls) == 2


def test_openalex_abstracts_are_rebuilt_and_arxiv_ids_read_from_locations():
    assert discover._inverted({"learning": [1], "Deep": [0], "residual": [2]}) == "Deep learning residual"

    class Lanes(discover.Lanes):
        def __init__(self):
            self.openalex = type("C", (), {"fetch": lambda self, url, params: {"results": [
                {"title": "ResNet", "abstract_inverted_index": {"We": [0], "go": [1]},
                 "locations": [{"landing_page_url": "https://arxiv.org/abs/1512.03385"}]}]}})()

    assert Lanes().openalex_search("deep") == [{"title": "ResNet", "abstract": "We go", "arxiv": "1512.03385"}]


# ---------------------------------------------------------------- paraphrase.py

def test_profile_is_the_mean_of_the_best_sentence_matches():
    mine = np.eye(6)[:6]
    abstract = np.eye(6)[:2]
    assert paraphrase.profile(mine, abstract, top=2) == 1.0
    assert paraphrase.profile(mine, abstract, top=4) == 0.5
    assert paraphrase.profile(mine, np.zeros((0, 6))) == 0.0


def test_a_paper_that_names_its_source_is_building_on_it_not_passing_it_off():
    assert paraphrase.named_in("We extend LoRA to vision.", "LoRA: Low-Rank Adaptation of Large Language Models")
    assert not paraphrase.named_in("We adapt models cheaply with low-rank updates.", "LoRA: Low-Rank Adaptation of Large Language Models")
    assert paraphrase.named_in("Unlike SPECTER we use text only.", "Document-level Representation Learning using SPECTER")


def test_the_judge_label_is_parsed_and_anything_else_is_no_label():
    best = {0: ("their sentence", 0.9, 0)}
    assert paraphrase.judge(FakeRouter({"label": "same_idea", "reason": "r"}), "T", ["ours"], [], "S", "A", best)["label"] == "same_idea"
    assert paraphrase.judge(FakeRouter({"label": "guilty"}), "T", ["ours"], [], "S", "A", best) is None
    assert paraphrase.judge(FakeRouter(error=RuntimeError("busy")), "T", ["ours"], [], "S", "A", best) is None
    assert paraphrase.judge(None, "T", ["ours"], [], "S", "A", best) is None


def test_check_opens_the_closest_candidates_in_full_and_aligns_them():
    lanes = FakeLanes({"s2_search": [{"title": "The Source", "abstract": " ".join(SOURCE[:3])},
                                     {"title": "Bridges", "abstract": " ".join(UNRELATED[:3])},
                                     {"title": "Nothing known"}]})
    opened = []
    result = paraphrase.check(SOURCE[:8], "Layer facts and gradients", scholar=None, embed_fn=flat, lanes=lanes, max_open=1,
                              open_full_text=lambda record: opened.append(record["title"]) or "\n".join(SOURCE))
    assert opened == ["The Source"]  # only the best-ranked candidate is opened
    source = result["sources"]["The Source"]
    assert source["full_text"] and source["compared"] == 10 and source["profile"] > result["sources"]["Bridges"]["profile"]
    assert all(value > 0.99 for _, value, _ in source["best"].values())
    assert "Nothing known" not in result["sources"]  # no abstract and not opened: nothing to compare
    assert result["coverage"] == {"asked": 2 + 3 + 2 + 2 + 2, "failed": 0, "candidates": 3, "opened": 1, "brief_by": "text"}


# ---------------------------------------------------------------- overlap verdict rules

def aligned_item(pairs, profile=0.5, judge=None, full=True):
    return {"best": {n: (f"their {n}", v, pos) for n, v, pos in pairs}, "profile": profile, "judge": judge, "full_text": full, "found_by": ["s2_search"]}


SENTS = [f"Our sentence number {i} about the method." for i in range(20)]


def test_a_source_aligned_in_order_across_the_paper_is_paraphrased_with_its_basis():
    item = aligned_item([(n, 0.86, n) for n in range(8)])
    out = overlap.verdicts(SENTS, {}, [], set(), {}, aligned={"Source": item})
    assert [(v["source"], v["verdict"], v["basis"]) for v in out] == [("Source", "paraphrased", "reworded passages across the paper")]
    assert out[0]["reworded"] == 8 and out[0]["full_text"] and all(e["kind"] == "reworded" for e in out[0]["evidence"])


def test_the_same_number_of_close_sentences_out_of_order_or_too_few_is_not_a_paraphrase():
    scattered = aligned_item([(n, 0.86, 7 - n) for n in range(8)])
    few = aligned_item([(n, 0.86, n) for n in range(3)])
    out = overlap.verdicts(SENTS, {}, [], set(), {}, aligned={"Scattered": scattered, "Few": few})
    assert all(v["verdict"] == "one sentence" for v in out) or out == []


def test_the_judge_alone_never_flags_but_tips_weaker_evidence():
    weak = [(n, 0.77, n) for n in range(5)]
    agreed = overlap.verdicts(SENTS, {}, [], set(), {}, aligned={"S": aligned_item(weak, judge={"label": "paraphrased", "reason": ""})})
    assert agreed[0]["verdict"] == "paraphrased" and "judge" in agreed[0]["basis"]
    nothing = overlap.verdicts(SENTS, {}, [], set(), {}, aligned={"S": aligned_item([(0, 0.6, 0)], judge={"label": "paraphrased", "reason": ""})})
    assert all(v["verdict"] == "one sentence" for v in nothing)
    unjudged = overlap.verdicts(SENTS, {}, [], set(), {}, aligned={"S": aligned_item(weak)})
    assert all(v["verdict"] == "one sentence" for v in unjudged)


def test_same_idea_is_a_labelled_judgement_without_sentences():
    item = aligned_item([(0, 0.6, 0)], profile=0.7, judge={"label": "same_idea", "reason": "the core method is the same"})
    out = overlap.verdicts(SENTS, {}, [], set(), {}, aligned={"LoRA: Low-Rank Adaptation": item}, text=" ".join(SENTS))
    assert [(v["verdict"], v["basis"], v["evidence"], v["reason"]) for v in out] == [("same idea", "judgement", [], "the core method is the same")]


@pytest.mark.parametrize("profile,text", [(0.4, ""), (0.7, "We extend LoRA to images.")])
def test_same_idea_needs_a_close_abstract_and_a_paper_that_does_not_name_the_source(profile, text):
    item = aligned_item([], profile=profile, judge={"label": "same_idea", "reason": ""})
    out = overlap.verdicts(SENTS, {}, [], set(), {}, aligned={"LoRA: Low-Rank Adaptation": item}, text=text)
    assert out == []


def test_same_idea_goes_only_to_the_closest_candidate():
    idea = {"label": "same_idea", "reason": ""}
    aligned = {"Closest paper": aligned_item([], profile=0.8, judge={"label": "related", "reason": ""}),
               "Neighbour": aligned_item([], profile=0.7, judge=idea)}
    assert overlap.verdicts(SENTS, {}, [], set(), {}, aligned=aligned) == []


def test_copied_beats_same_idea_and_a_mirror_of_an_aligned_source_is_folded_under_it():
    copied = {(0, "Original"): 1.0, (1, "Original"): 1.0}
    item = aligned_item([], profile=0.9, judge={"label": "same_idea", "reason": ""})
    out = overlap.verdicts(SENTS, copied, [], set(), {"Original": ["x"]}, aligned={"Original": item})
    assert [(v["source"], v["verdict"], v["basis"]) for v in out] == [("Original", "copied", "copied text")]
    both = {"Paper": aligned_item([(n, 0.9, n) for n in range(8)]), "Paper mirror site": aligned_item([(n, 0.9, n) for n in range(7)])}
    folded = overlap.verdicts(SENTS, {}, [], set(), {}, aligned=both)
    assert [v["source"] for v in folded] == ["Paper"] and folded[0]["also_found_at"] == ["Paper mirror site"]


# ---------------------------------------------------------------- overlap.measure with the whole-paper check

class QuietScholar:
    failures = 0

    def _get(self, path, params):
        return {"data": []}

    def match_title(self, title):
        return None

    def search(self, query, limit=8):
        return []


class NoPhrases:
    def phrase(self, text):
        return []


def tex_of(sents):
    return "\\begin{document}\\section{A}" + " ".join(sents) + "\\end{document}"


def test_measure_flags_a_whole_paper_paraphrase_found_only_by_the_new_lanes():
    lanes = FakeLanes({"s2_search": [{"title": "The Source", "abstract": SOURCE[0]}]})
    deep = {"lanes": lanes, "open_full_text": lambda record: "\n".join(SOURCE), "model": False}
    ours = SOURCE + UNRELATED[:4]
    result = overlap.measure(tex_of(ours), "Layer facts and gradients", scholar=QuietScholar(), phrases=NoPhrases(), embed_fn=flat,
                             topic_search=False, deep=deep)
    found = [(v["source"], v["verdict"]) for v in result["sources"] if v["verdict"] != "one sentence"]
    assert ("The Source", "paraphrased") in found or ("The Source", "copied") in found
    assert result["text_match_percent"] > 50 and result["coverage"]["whole_paper"]["candidates"] == 1
    assert result["aligned"]["The Source"]["full_text"] and not result["inconclusive"]


def test_measure_is_inconclusive_when_the_whole_paper_lanes_are_refused():
    lanes = FakeLanes(down={"s2_search", "s2_snippets", "arxiv", "openalex", "crossref"})
    result = overlap.measure(tex_of(UNRELATED), "Bridges of paper", scholar=QuietScholar(), phrases=NoPhrases(), embed_fn=flat,
                             topic_search=False, deep={"lanes": lanes, "model": False})
    assert result["inconclusive"] and result["sources"] == []


def test_an_original_beside_its_topic_is_not_flagged_and_the_check_is_off_with_test_doubles():
    lanes = FakeLanes({"s2_search": [{"title": "The Source", "abstract": SOURCE[0]}]})
    ours = UNRELATED + [SOURCE[2]]  # one related-work line describing the source
    result = overlap.measure(tex_of(ours), "Paper bridges", scholar=QuietScholar(), phrases=NoPhrases(), embed_fn=flat, topic_search=False,
                             deep={"lanes": lanes, "open_full_text": lambda r: "\n".join(SOURCE), "model": False})
    assert all(v["verdict"] == "one sentence" for v in result["sources"])
    off = overlap.measure(tex_of(ours), "Paper bridges", scholar=QuietScholar(), phrases=NoPhrases(), embed_fn=flat, topic_search=False)
    assert off["coverage"]["whole_paper"] is None and off["aligned"] == {}


# ---------------------------------------------------------------- the benchmark's own logic

@pytest.fixture
def bench():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "benchmarks"))
    import plagiarism_bench

    return plagiarism_bench


def test_the_right_source_is_matched_loosely_by_title(bench):
    assert bench.right_source("Deep Residual Learning for Image Recognition", ["Deep residual learning for image recognition."])
    assert not bench.right_source("Attention Is All You Need", ["Deep residual learning for image recognition"])
    assert bench.right_source(None, ["x"]) is None


def test_calibration_uses_dev_only_and_never_picks_thresholds_that_flag_a_dev_original(bench):
    def row(rid, split, kind, sims):
        return {"id": rid, "split": split, "kind": kind, "sentences": 20, "aligned": {"S": {"aligned": [[n, v, n] for n, v in enumerate(sims)]}}}

    rows = [row("p", "dev", "llm_paraphrase", [0.85] * 10), row("o", "dev", "original", [0.9] * 4 + [0.72] * 6),
            row("t", "test", "original", [0.99] * 20)]  # a test row must not influence the choice
    best = bench.calibrate(rows)["best"]
    assert best and best[0]["dev_caught"] == 1
    assert all(not (g["ALIGN"] <= 0.72 and g["ALIGN_MIN"] <= 10) and not (g["ALIGN"] <= 0.9 and g["ALIGN_MIN"] <= 4 and g["ALIGN_SHARE"] <= 0.2)
               for g in best)


def test_a_phrase_service_that_stops_answering_is_dropped_after_three_phrases(tmp_path, monkeypatch):
    import requests

    from prove.lab import phrases

    monkeypatch.setattr(phrases.time, "sleep", lambda s: None)
    calls = []

    def hang(*a, **k):
        calls.append(1)
        raise requests.Timeout("no answer")

    source = phrases.EuropePMC(get=hang, pause=0)
    source.cache = tmp_path
    assert [source.phrase(f"phrase number {i}") for i in range(5)] == [None] * 5
    assert source.spent and len(calls) == 3 * phrases.MAX_STALLED  # three tries for each of three phrases, then no more


def test_a_slow_phrase_service_stops_at_its_budget_and_answers_from_its_cache_after(monkeypatch):
    monkeypatch.setattr(overlap, "PHRASE_BUDGET", 0)

    class Slow:
        name, spent = "Slow", False

        def __init__(self):
            self.live = 0

        def phrase(self, text):
            if self.spent:
                return [{"title": "Cached source", "arxiv": None}] if "fact" in text else None
            self.live += 1
            return []

    slow = Slow()
    result = overlap.measure(tex_of(SOURCE[:4] + UNRELATED[:4]), "", scholar=QuietScholar(), phrases=NoPhrases(), extra=[slow],
                             embed_fn=flat, topic_search=False)
    assert slow.live == 0 and not slow.spent  # never asked live, and its state is left as it was
    assert result["coverage"]["also_searched"]["Slow"] == 4  # the cached answers still count as searched


def test_snippet_queries_lose_the_characters_the_search_refuses():
    assert overlap.snippet_query('a prior p* and likelihood p*(x|z) [3] "quoted"') == "a prior p and likelihood p (x z) 3 quoted"
    assert overlap.snippet_query("Plain sentence, unchanged.") == "Plain sentence, unchanged."


def test_semantic_scholar_is_rested_after_repeated_refusals():
    from prove.scholar import Scholar
    from prove import scholar as s2

    calls, now = [], [0.0]

    class Reply:
        status, body = 429, {}

    sc = Scholar(api_key="k", fetch=lambda *a: calls.append(a) or Reply(), clock=lambda: now[0],
                 sleep=lambda t: now.__setitem__(0, now[0] + t), cache_dir=None)
    for q in "abc":
        assert sc._get("/paper/search", {"query": q}) is None
    made = len(calls)
    assert sc._get("/paper/search", {"query": "d"}) is None and len(calls) == made  # resting: no request at all
    assert sc.failures == 4
    now[0] += 601
    sc._get("/paper/search", {"query": "e"})
    assert len(calls) > made and s2.RETRIES  # tried again after the rest


def test_web_lane_searches_only_with_a_key_and_keeps_the_page_text(monkeypatch):
    from prove.lab import discover

    asked = []

    class Reply:
        status_code = 200

        def json(self):
            return {"results": [{"title": "Kalman filter - Wikipedia", "url": "https://en.wikipedia.org/wiki/Kalman_filter",
                                 "content": "In statistics, Kalman filtering is an algorithm...", "raw_content": "Full page text."},
                                {"title": "A paper", "url": "https://arxiv.org/abs/1706.03762v7", "content": "abstract"}]}

    lanes = discover.Lanes(scholar=None, arxiv_search=lambda *a, **k: [], post=lambda url, **k: asked.append(k["json"]["query"]) or Reply())
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    assert lanes.web("kalman filter") == [] and asked == []  # no key: no request, no credit spent
    monkeypatch.setenv("TAVILY_API_KEY", "tvly-test")
    found = lanes.web('"an algorithm that uses a series of measurements"')
    assert found[0]["web_text"] == "Full page text." and found[0]["url"].startswith("https://en.wikipedia.org")
    assert found[1]["arxiv"] == "1706.03762"
    brief = {"queries": ["kalman filter estimation"], "claims": [], "phrases": ["an algorithm that uses a series of measurements"]}
    merged, n, failed = discover.candidates(brief, lanes, use=("web",))
    assert any(q.startswith('"') for q in asked)  # exact-phrase searches are quoted
    assert "Kalman filter - Wikipedia" in merged and merged["Kalman filter - Wikipedia"]["web_text"] == "Full page text."
