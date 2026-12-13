from prove.agents import literature, plotting, refinement, review


def metrics(overall, quality=2, clarity=2):
    return {"Overall": overall, "Quality": quality, "Clarity": clarity}


def test_revision_accept_rule_matches_reference():
    assert refinement.judge(metrics(5), metrics(6)) == "ACCEPTED_SCORE_INCREASE"
    assert refinement.judge(metrics(6), metrics(5)) == "REJECTED_SCORE_DECREASE"
    assert refinement.judge(metrics(5, 3, 2), metrics(5, 2, 2)) == "REJECTED_DEGRADATION"
    assert refinement.judge(metrics(5, 2, 2), metrics(5, 3, 1)) == "ACCEPTED_NEUTRAL_IMPROVEMENT"


def test_formatting_issue_detection():
    clean = {"figure_and_tables": {"Table 1": {"detected_issue": "None"}}, "other_issues": []}
    broken = {"figure_and_tables": {"Figure 1": {"detected_issue": "spills into margin"}}}
    assert not refinement.has_issues(clean)
    assert refinement.has_issues(broken)
    assert refinement.has_issues({"other_issues": ["text overlaps"]})


def test_review_scores_are_averaged_and_out_of_range_ignored():
    out = review.average_scores([{"Overall": 4}, {"Overall": 7}, {"Overall": 99}])
    assert out["Overall"] == 5.5


def test_search_tasks_come_from_all_three_parts_of_the_outline():
    outline = {
        "intro_related_work_plan": {
            "introduction_strategy": {"search_directions": ["surveys of X"]},
            "related_work_strategy": {"subsections": [{"subsection_title": "A", "limitation_search_queries": ["q"]}]},
        },
        "section_plan": [{"section_title": "Exp", "subsections": [
            {"subsection_title": "Setup", "citation_hints": ["Vaswani et al. (Attention Is All You Need)"]}]}],
    }
    tasks = literature.collect_search_tasks(outline)
    assert [t["targeted"] for t in tasks] == [False, False, True]
    assert literature.hint_title(tasks[2]["focus"]) == "Attention Is All You Need"


def test_cutoff_date():
    assert literature.allowed_by_date({"publicationDate": "2024-10-31"}, "2024-10")
    assert not literature.allowed_by_date({"publicationDate": "2024-11-02"}, "2024-10")
    assert not literature.allowed_by_date({"year": 2026}, "2024-10")


def test_bibtex_escapes_and_keys_are_unique():
    paper = {"title": "R&D in 100% of cases", "authors": [{"name": "Jane Doe"}], "year": 2020, "venue": "V"}
    records = [literature.to_record(paper, "Introduction"), literature.to_record(paper, "Introduction")]
    literature.unique_keys(records)
    assert records[0]["citation_key"] != records[1]["citation_key"]
    assert r"R\&D in 100\% of cases" in literature.to_bibtex(records)


def test_plot_code_runs_isolated_without_api_keys(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "secret")
    code = ("```python\nimport os, matplotlib.pyplot as plt\n"
            "assert 'GEMINI_API_KEY' not in os.environ\nplt.plot([1, 2])\n```")
    assert plotting.run_plot_code(code, tmp_path / "f.png") is None
    assert (tmp_path / "f.png").stat().st_size > 1000
    assert "boom" in plotting.run_plot_code("raise ValueError('boom')", tmp_path / "g.png")


def test_literature_lookups_overlap_but_keep_their_order():
    import threading
    import time

    class Slow:
        def __init__(self):
            self.running = self.most = 0
            self.lock = threading.Lock()

        def _wait(self):
            with self.lock:
                self.running += 1
                self.most = max(self.most, self.running)
            time.sleep(0.2)
            with self.lock:
                self.running -= 1

        def search(self, query, limit=8, max_year=None):
            self._wait()
            return [{"title": f"Paper on {query}", "year": 2020, "abstract": "a", "authors": []}]

        def match_title(self, title, threshold=0.75):
            self._wait()
            return None

    tasks = [{"section": "Introduction", "focus": f"topic {i}", "targeted": False} for i in range(6)]
    scholar = Slow()
    original = literature.plan_queries
    literature.plan_queries = lambda tasks, cutoff: {}
    try:
        started = time.time()
        records = literature.retrieve(tasks, scholar, "2024-11", titles_per_topic=0)
    finally:
        literature.plan_queries = original
    assert time.time() - started < 6 * 0.2 * 0.75 and scholar.most > 1
    assert [r["title"] for r in records] == [f"Paper on topic {i}" for i in range(6)]
