"""Reading venue rules from guidelines, grounding them, and the conflicts between rule sources."""
import json

import pytest

from prove.formatting import guidelines, merge, profile, requirements, rules_of
from prove.formatting.check import check

GUIDE = """Submission guidelines
Papers must not exceed 12 pages including references.
The abstract should be between 150 and 200 words.
Authors must include a Data Availability statement and a Conflict of Interest statement.
Use of generative AI tools must be disclosed in the acknowledgements.
Submissions with a similarity index above 15% will be rejected without review.
"""


class FakeRouter:
    def __init__(self, rules):
        self.rules, self.calls = rules, 0

    def generate(self, role, parts, temperature=None, parse=None, **kw):
        self.calls += 1
        return parse(json.dumps({"rules": self.rules}))


def test_profiles_layer_and_append():
    springer = profile("springer-nature")
    assert springer["layers"] == ["base", "springer-nature"]
    assert "data_availability" in springer["statements"] and springer["columns"] == 1
    assert merge({"a": [1], "b": {"x": 1, "y": 2}}, {"a+": [2], "b": {"y": 3}}) == {"a": [1, 2], "b": {"x": 1, "y": 3}}
    iccct = rules_of("iccct2027")
    assert iccct["layers"] == ["base", "springer-lncs", "iccct2027"] and iccct["keywords"]["max"] == 6


def test_grounding_keeps_only_traceable_rules():
    proposed = [
        {"setting": "max_pages", "value": 12, "quote": "Papers must not exceed 12 pages including references."},
        {"setting": "abstract_max_words", "value": 250, "quote": "The abstract should be between 150 and 200 words."},
        {"setting": "abstract_max_words", "value": 200, "quote": "The abstract should be between 150 and 200 words"},
        {"setting": "columns", "value": 2, "quote": "Papers use a two column layout."},
        {"setting": "margin_cm", "value": 10, "quote": "Use 10 point Times for the body."},
        {"setting": "similarity_max", "value": "15%", "quote": "similarity index above 15% will be rejected"},
        {"setting": "statement", "value": "Conflict of Interest", "quote": "a Conflict of Interest statement"},
        {"setting": "citation_style", "value": "Harvard", "quote": "too short"},
    ]
    kept, dropped = guidelines.ground(proposed, GUIDE, "guidelines")
    assert [(r["setting"], r["value"]) for r in kept] == [
        ("max_pages", 12), ("abstract_max_words", 200), ("similarity_max", 15), ("statement", "competing_interests")]
    why = {d["setting"] + ":" + d["why"][:20] for d in dropped}
    assert "abstract_max_words:the quote does not s" in why        # 250 is not in its quote
    assert "columns:the quoted sentence " in why                   # invented sentence
    assert "margin_cm:not a setting this c" in why
    assert "citation_style:the quoted sentence " in why            # quote too short to trust


def test_quote_matching_survives_typography():
    assert guidelines.occurs("Papers must not exceed 12 pages", "Papers  must not\nexceed 12 pages.")
    assert guidelines.occurs("authors’ “own” work - only", "authors' \"own\" work – only")
    assert not guidelines.occurs("must not exceed 14 pages", GUIDE)


def test_html_text_skips_navigation():
    html = "<html><nav>Home | About</nav><script>x=1</script><h1>Guide</h1><p>Abstract up to <b>200</b> words.</p><footer>(c)</footer></html>"
    assert guidelines.html_text(html) == "Guide\nAbstract up to 200 words."


def test_fetch_refuses_private_addresses():
    with pytest.raises(guidelines.SourceError):
        guidelines.fetch("http://127.0.0.1/guide", get=lambda *a, **k: None)
    with pytest.raises(guidelines.SourceError):
        guidelines.fetch("file:///etc/passwd")


def test_conflicts_recommend_the_venue_and_remember_choices(tmp_path):
    router = FakeRouter([
        {"setting": "max_pages", "value": 12, "quote": "Papers must not exceed 12 pages including references."},
        {"setting": "abstract_max_words", "value": 200, "quote": "The abstract should be between 150 and 200 words."},
        {"setting": "statement", "value": "data availability", "quote": "Authors must include a Data Availability statement"},
        {"setting": "similarity_max", "value": 15, "quote": "similarity index above 15% will be rejected"},
    ])
    requirements.add_source(tmp_path, "guidelines", text=GUIDE, router=router)
    author = FakeRouter([{"setting": "abstract_max_words", "value": 180, "quote": "keep the abstract under 180 words"}])
    requirements.add_source(tmp_path, "author", text="Please keep the abstract under 180 words.", router=author)

    state = requirements.state(tmp_path, "iccct2027")
    items = {i["setting"]: i for i in state["items"]}
    assert items["max_pages"]["status"] == "confirmed"                          # ICCCT already says 12
    assert items["statement"]["status"] == "adds"
    abstract = items["abstract_max_words"]                                     # guideline 200 vs built-in 250
    assert abstract["status"] == "conflict" and sorted(abstract["options"]) == [180, 200, 250]
    assert abstract["chosen"] == 180 and not abstract["resolved"]               # the stricter wish fits the venue's 200
    assert items["similarity_max"]["status"] == "conflict" and items["similarity_max"]["chosen"] == 15
    assert state["unresolved"] == 2

    rules = requirements.effective(tmp_path, "iccct2027")
    assert rules["abstract"]["max_words"] == 180 and rules["similarity_max"] == 15
    assert "data_availability" in rules["statements"] and rules["layers"][-2:] == ["guidelines", "author"]

    requirements.choose(tmp_path, "iccct2027", abstract["fingerprint"], "200")
    assert requirements.effective(tmp_path, "iccct2027")["abstract"]["max_words"] == 200
    with pytest.raises(guidelines.SourceError):
        requirements.choose(tmp_path, "iccct2027", abstract["fingerprint"], "300")


def test_a_stricter_wish_is_not_a_conflict_but_a_looser_one_is(tmp_path):
    profile = rules_of("iccct2027")                                              # 12 pages, abstract up to 250
    tighter = [{"setting": "max_pages", "value": 11, "quote": "q", "origin": "author"},
               {"setting": "abstract_max_words", "value": 200, "quote": "q", "origin": "author"}]
    items = {i["setting"]: i for i in requirements.compare(profile, tighter)}
    assert items["max_pages"]["status"] == "stricter" and items["max_pages"]["chosen"] == 11 and items["max_pages"]["resolved"]
    assert items["abstract_max_words"]["chosen"] == 200
    looser = requirements.compare(profile, [{"setting": "max_pages", "value": 14, "quote": "q", "origin": "author"}])[0]
    assert looser["status"] == "conflict" and looser["chosen"] == 12 and not looser["resolved"]
    # the venue's own guideline overrides a built-in assumption, but the author confirms it
    found = requirements.compare(rules_of("iciptm2027"), [{"setting": "max_pages", "value": 8, "quote": "q", "origin": "guidelines"}])[0]
    assert found["status"] == "conflict" and found["chosen"] == 8


DECL = r"""\documentclass{article}
\begin{document}
\title{T}\maketitle
\begin{abstract}A short abstract.\end{abstract}
\section{Introduction} Text.
\section*{Declarations}
\paragraph{Funding} None.
\paragraph{Conflict of interest} The authors declare none.
\end{document}
"""


def test_declarations_check_and_fix():
    rules = merge(rules_of("iclr2025"), {"statements": ["funding", "competing_interests", "data_availability"]})
    found = {c["id"]: c for c in check(DECL, "iclr2025", rules=rules)}
    assert found["declarations"]["status"] == "fail" and found["declarations"]["where"] == ["Data availability"]
    from prove.formatting.fix import add_declarations
    fixed = add_declarations(DECL, rules["statements"])
    assert "\\paragraph{Data availability} [TODO:" in fixed and fixed.count("\\section*{Declarations}") == 1
    after = {c["id"]: c for c in check(fixed, "iclr2025", rules=rules)}
    assert after["declarations"]["status"] == "pass" and after["no_placeholders"]["status"] == "fail"
    assert {c["id"] for c in check(DECL, "iclr2025")} >= {"no_placeholders"}
    assert "declarations" not in {c["id"] for c in check(DECL, "iclr2025")}


def test_short_lines_and_shortened_quotes():
    source = "Format\nSingle column.\nAll authors are requested to include information regarding sources of funding, " \
             "financial interests and study-specific approval by the appropriate ethics committee."
    assert guidelines.occurs("Single column.", source)
    assert not guidelines.occurs("column layout", source)                       # short and not a whole line
    assert guidelines.occurs("All authors are requested to include information regarding ... study-specific approval by", source)
    assert not guidelines.occurs("All authors are requested ... approval by the university", source)
    kept, _ = guidelines.ground([{"setting": "ethics_approval", "value": True,
                                  "quote": "requested to include information regarding ... approval by the appropriate ethics committee"}],
                                source, "guidelines")
    assert kept and kept[0]["setting"] == "statement" and kept[0]["value"] == "ethics_approval"


def test_own_copies_are_skipped_and_listed(tmp_path):
    from prove.lab import overlap
    from prove.lab.__main__ import own_versions, set_own_versions

    own = overlap.Own("Prove: Paper Review and Editing", ["A Buddy for Researchers (preprint)"])
    assert own("PROVE: paper review and editing") and own("A buddy for researchers (preprint)")
    assert not own("Attention Is All You Need")
    assert {s["why"] for s in own.report()} == {"same title as this paper", "an earlier version you listed"}

    assert own_versions(tmp_path) == []
    assert set_own_versions(tmp_path, ["  An  arXiv title ", ""]) == ["An arXiv title"]
    assert own_versions(tmp_path) == ["An arXiv title"]


def test_overlap_does_not_count_a_listed_preprint():
    from prove.lab import overlap

    text = ("Our method aligns the draft with the venue template before any reviewer reads it. "
            "The checker compiles every candidate version and rejects changes that break a passing rule.")
    tex = ("\\documentclass{article}\n\\begin{document}\n\\section{Introduction}\n" + text +
           "\n\n\\end{document}\n")

    class Phrases:
        def phrase(self, phrase):
            return [{"title": "My earlier arXiv preprint", "arxiv": None}]

    class Scholar:
        failures = 0

        def _get(self, path, params):
            return {"data": [{"paper": {"title": "My earlier arXiv preprint"}, "snippet": {"text": text}},
                             {"paper": {"title": "Someone else"}, "snippet": {"text": "unrelated words only here today"}}]}

        def match_title(self, name):
            return None

    fake_embed = lambda texts: [__import__("numpy").zeros(4) for _ in texts]
    counted = overlap.measure(tex, "Title", scholar=Scholar(), phrases=Phrases(), embed_fn=fake_embed)
    skipped = overlap.measure(tex, "Title", scholar=Scholar(), phrases=Phrases(), embed_fn=fake_embed, own=["My earlier arXiv preprint"])
    assert counted["score"] > 50 and skipped["score"] == 0
    assert skipped["skipped_own"] == [{"source": "My earlier arXiv preprint", "why": "an earlier version you listed"}]
