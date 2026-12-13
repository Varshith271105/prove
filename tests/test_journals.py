"""The journal finder: journals that publish close work, across publishers, with OpenAlex's facts; never a quartile."""
import numpy as np

from prove import journals


class Reply:
    def __init__(self, body, status=200):
        self.status_code, self._body = status, body

    def json(self):
        return self._body


def works(*items):
    return {"results": [{"id": f"W{i}", "title": t, "publication_year": 2024,
                         "primary_location": {"source": {"id": f"https://openalex.org/{s}", "display_name": s, "type": "journal"}}}
                        for i, (t, s) in enumerate(items)]}


SOURCES = {"results": [
    {"id": "https://openalex.org/S1", "display_name": "IEEE Transactions on Multimedia", "host_organization_name": "IEEE",
     "is_oa": False, "apc_usd": None, "summary_stats": {"h_index": 150, "2yr_mean_citedness": 8.4}},
    {"id": "https://openalex.org/S2", "display_name": "Open Vision Letters", "host_organization_name": "Some OA Publisher",
     "is_oa": True, "apc_usd": 3200, "summary_stats": {"h_index": 20, "2yr_mean_citedness": 1.1}}]}


def fake_get(url, params=None, **_):
    if url.endswith("/works"):
        return Reply(works(("audio visual segmentation with sam", "S1"), ("referring segmentation in video", "S1"),
                           ("an open benchmark for segmentation", "S2"), ("cooking recipes", "S2")))
    return Reply(SOURCES)


def embed(texts):  # the paper is close to the segmentation titles, far from the recipe
    return np.array([[1.0, 0.0] if ("segment" in t or t.startswith("TSAM")) else [0.0, 1.0] for t in texts])


def test_journals_are_ranked_by_close_work_with_their_facts(tmp_path, monkeypatch):
    monkeypatch.setattr(journals, "CACHE", tmp_path)
    found = journals.suggest("TSAM: segmenting sounding objects", "We segment objects in video.", embed_fn=embed, get=fake_get)
    top = found["journals"][0]
    assert top["name"] == "IEEE Transactions on Multimedia" and top["fit"] > found["journals"][1]["fit"]
    assert top["h_index"] == 150 and top["mean_citations_2y"] == 8.4 and top["template"] == "ieee-transactions"
    assert "quartile" not in str(found).replace("Quartiles are not shown", "")
    open_only = journals.suggest("TSAM: segmenting sounding objects", "We segment objects in video.", open_access=True, embed_fn=embed, get=fake_get)
    assert [j["name"] for j in open_only["journals"]] == ["Open Vision Letters"]
    cheap = journals.suggest("TSAM: segmenting sounding objects", "We segment objects in video.", max_apc=1000, embed_fn=embed, get=fake_get)
    assert [j["name"] for j in cheap["journals"]] == ["IEEE Transactions on Multimedia"]


def test_when_openalex_is_out_semantic_scholar_finds_the_journals_without_facts(tmp_path, monkeypatch):
    monkeypatch.setattr(journals, "CACHE", tmp_path)

    class S2:
        def search(self, query, limit=40, max_year=None):
            return [{"title": "audio visual segmentation", "year": 2025, "journal": {"name": "IEEE Transactions on Multimedia"}},
                    {"title": "segmentation preprint", "year": 2025, "venue": "ArXiv"}]

    out = journals.suggest("TSAM", "We segment objects.", embed_fn=embed, get=lambda *a, **k: Reply({}, 429), scholar=S2())
    assert [j["name"] for j in out["journals"]] == ["IEEE Transactions on Multimedia"]  # the preprint server is left out
    assert out["facts_missing"] and out["journals"][0]["h_index"] is None
