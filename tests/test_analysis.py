"""Results from the author's data files: computed by sandboxed code, never typed by a model."""
import json

import pytest

from prove import analysis
from prove.visuals import charts

CSV = "method,seed,accuracy\nours,1,0.912\nours,2,0.905\nours,3,0.918\nbase,1,0.871\nbase,2,0.866\nbase,3,0.879\n"

GOOD = '''df = pd.read_csv("data/runs.csv")
m = df.groupby("method")["accuracy"].mean()
finding("mean accuracy, ours", m["ours"], "", "mean over 3 seeds")
from scipy import stats
t = stats.ttest_ind(df[df.method == "ours"].accuracy, df[df.method == "base"].accuracy, equal_var=False)
finding("Welch t-test p-value", t.pvalue, "", "ours vs base")
table("by method", m.reset_index(), "Mean accuracy by method")
chart("acc", "bar", "Accuracy", "Mean accuracy by method", list(m.index), [{"name": "accuracy", "values": list(m.values)}])
'''


@pytest.fixture
def data(tmp_path):
    folder = tmp_path / "data"
    folder.mkdir()
    (folder / "runs.csv").write_text(CSV, encoding="utf-8")
    (folder / "notes.txt").write_text("not data", encoding="utf-8")
    return folder


class FakeRouter:
    def __init__(self, replies):
        self.replies, self.prompts = list(replies), []

    def generate(self, role, parts, temperature=None, parse=None, **kw):
        self.prompts.append(parts[0])
        return parse(self.replies.pop(0))


def test_files_and_profile(data):
    assert [p.name for p in analysis.data_files(data)] == ["runs.csv"]
    text = analysis.profile(data / "runs.csv")
    assert "6 rows, 3 columns" in text and "`accuracy` (float64): min 0.866" in text and "(base, ours)" in text


def test_code_results_become_notes_that_charts_accept(data):
    results, error = analysis.execute(GOOD, [data / "runs.csv"])
    assert error is None
    kept, dropped = analysis.screen(results, GOOD, [data / "runs.csv"])
    assert not dropped and kept["findings"][0]["value"] == 0.9117
    notes = analysis.summary(kept, [data / "runs.csv"])
    assert notes.startswith(analysis.HEADING) and "| ours | 0.9117 |" in notes
    spec, why = charts.clean(kept["charts"][0], notes)  # the same numbers pass the chart's own check
    assert spec and why is None


def test_a_typed_result_is_dropped(data):
    code = GOOD + 'finding("gain", 0.0397)\nchart("x", "bar", "t", "c", ["a", "b"], [{"name": "s", "values": [0.93, 0.88]}])\n'
    results, _ = analysis.execute(code, [data / "runs.csv"])
    kept, dropped = analysis.screen(results, code, [data / "runs.csv"])
    assert [f["name"] for f in kept["findings"]] == ["mean accuracy, ours", "Welch t-test p-value"]
    assert len(dropped) == 2 and all("written in the code" in d for d in dropped)
    # a typed number hidden in a text cell is caught too
    code = GOOD + 'table("t", [{"m": "ours", "acc": "0.9530 (0.01)"}])\n'
    results, _ = analysis.execute(code, [data / "runs.csv"])
    kept, dropped = analysis.screen(results, code, [data / "runs.csv"])
    assert len(kept["tables"]) == 1 and "0.953" in dropped[0]
    # a number that is in the data itself may appear in the code (a filter, a threshold)
    assert not analysis.typed(0.912, analysis.code_literals("x = 0.912"), analysis.data_numbers([data / "runs.csv"]))


def test_the_sandbox_blocks_network_programs_and_outside_changes(data, tmp_path):
    decoy = tmp_path / "decoy.txt"
    decoy.write_text("keep", encoding="utf-8")
    probes = {
        'import socket; socket.create_connection(("127.0.0.1", 9))': "socket",
        'import subprocess, sys; subprocess.run([sys.executable, "-c", "pass"])': "subprocess",
        f'open(r"{(tmp_path / "out.txt").as_posix()}", "w").write("x")': "writing outside",
        f'import os; os.remove(r"{decoy.as_posix()}")': "os.remove outside",
    }
    for code, blocked in probes.items():
        results, error = analysis.execute(code, [data / "runs.csv"], timeout=90)
        assert results is None and blocked in error, code
    assert decoy.exists() and not (tmp_path / "out.txt").exists()
    results, _ = analysis.execute('import os\nfinding("keys", sum(k.endswith("_API_KEY") for k in os.environ))',
                                  [data / "runs.csv"], timeout=90)
    assert results["findings"][0]["value"] == 0


def test_run_retries_with_the_error_and_reuses_its_result(data, tmp_path):
    router = FakeRouter(["```python\ndf = pd.read_csv('data/missing.csv')\nfinding('x', 1)\n```", f"```python\n{GOOD}```"])
    record = analysis.run(data, "notes", tmp_path / "out", router)
    assert len(router.prompts) == 2 and "YOUR PREVIOUS CODE FAILED" in router.prompts[1] and "missing.csv" in router.prompts[1]
    assert record["files"] == ["runs.csv"] and len(record["results"]["charts"]) == 1
    assert (tmp_path / "out" / "analysis.py").read_text(encoding="utf-8").startswith("df = pd.read_csv")
    assert json.loads((tmp_path / "out" / "analysis.json").read_text(encoding="utf-8"))["fingerprint"] == record["fingerprint"]
    again = analysis.run(data, "notes", tmp_path / "out", FakeRouter([]))  # same data and notes: no model call
    assert again["summary"] == record["summary"]


def test_run_gives_up_after_three_attempts(data, tmp_path):
    bad = "```python\nfinding('x', undefined_name)\n```"
    with pytest.raises(analysis.AnalysisError, match="did not produce usable results"):
        analysis.run(data, "notes", tmp_path / "out", FakeRouter([bad, bad, bad]))


def test_no_data_files_means_no_analysis(tmp_path):
    assert analysis.run(tmp_path / "nothing", "notes", tmp_path / "out", FakeRouter([])) is None
