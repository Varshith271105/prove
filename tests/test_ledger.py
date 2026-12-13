"""The validation ledger: every finished measurement is appended, per paper version, with its instrument and verdict."""
import hashlib
import json

from prove import ledger
from prove.lab import INSTRUMENTS, save

DESK = {"ok": True, "venue": "cvpr2025", "blockers": 0, "warnings": 1, "passed": 26, "checks": []}


def test_a_lab_save_appends_a_ledger_line_with_instrument_version_and_verdict(tmp_path):
    save(tmp_path, "template", "v1", {"at": 1, "seconds": 2, **DESK})
    entries = ledger.read(tmp_path)
    assert len(entries) == 1
    entry = entries[0]
    assert entry["check"] == "desk_check" and entry["instrument"] == "template"
    assert entry["instrument_version"] == INSTRUMENTS["template"]
    assert entry["paper_version"] == "v1" and entry["ran"] is True and entry["passed"] is True
    assert entry["result"] == {"blockers": 0, "warnings": 1, "passed_checks": 26, "venue": "cvpr2025"}
    assert entry["seq"] == 1 and entry["prev"] == ledger.GENESIS and entry["at"].endswith("Z")


def test_ledger_is_append_only_and_keeps_earlier_versions(tmp_path):
    save(tmp_path, "template", "v1", {**DESK, "blockers": 2})
    save(tmp_path, "template", "v2", DESK)
    entries = ledger.read(tmp_path)
    assert [(e["paper_version"], e["passed"]) for e in entries] == [("v1", False), ("v2", True)]
    first_line = (tmp_path / ledger.LEDGER).read_bytes().splitlines()[0]
    assert entries[1]["prev"] == hashlib.sha256(first_line).hexdigest()
    latest = ledger.latest(tmp_path)
    assert latest["v1"]["desk_check"]["passed"] is False and latest["v2"]["desk_check"]["passed"] is True


def test_each_check_has_its_pass_rule():
    def verdict(instrument, result):
        return ledger.entry_for(instrument, "v", 1, {"ok": True, **result})["passed"]

    assert verdict("overlap", {"score": 2.5, "sources": [{"verdict": "one sentence"}]}) is True
    assert verdict("overlap", {"sources": [{"verdict": "paraphrased"}]}) is False
    assert verdict("overlap", {"sources": [], "inconclusive": True}) is False
    assert verdict("overlap", {"matches": [{"words": 14}]}) is False  # an older result: copied runs only
    assert verdict("ai_signal", {"flagged_share": 8, "baseline": {"human": 2}}) is True
    assert verdict("ai_signal", {"flagged_share": 30, "baseline": {"human": 12}}) is False
    assert verdict("review", {"rating": 4.0, "accept_line": 3.5}) is True
    assert verdict("review", {"rating": 3.0, "accept_line": 3.5, "leaning": "accept"}) is False
    assert verdict("review", {"leaning": "accept"}) is True
    assert verdict("language", {"count": 3, "per_1000_words": 1.2}) is True
    assert verdict("language", {"count": 90, "per_1000_words": 18.0}) is False
    assert verdict("novelty", {"works": [1, 2]}) is None  # informative: no pass line


def test_a_failed_instrument_is_recorded_as_not_run_never_as_passed(tmp_path):
    save(tmp_path, "ai_signal", "v1", {"ok": False, "error": "Not installed: torch"})
    entry = ledger.read(tmp_path)[0]
    assert entry["ran"] is False and entry["passed"] is None and "torch" in entry["error"]


def test_tampering_is_detected(tmp_path):
    for version in ("v1", "v2", "v3"):
        save(tmp_path, "language", version, {"ok": True, "count": 1, "per_1000_words": 0.5})
    assert ledger.verify(tmp_path) == (True, None)
    path = tmp_path / ledger.LEDGER
    lines = path.read_bytes().splitlines()
    edited = json.loads(lines[1])
    edited["passed"] = False
    lines[1] = json.dumps(edited, separators=(",", ":")).encode()
    path.write_bytes(b"\n".join(lines) + b"\n")
    assert ledger.verify(tmp_path) == (False, 3)  # line 3 no longer follows line 2
    path.write_bytes(b"\n".join([lines[0], lines[2]]) + b"\n")  # a line removed
    assert ledger.verify(tmp_path)[0] is False


def test_an_unexpected_result_shape_is_recorded_not_lost(tmp_path):
    entry = ledger.record(tmp_path, "language", "v1", 1, {"ok": True, "per_1000_words": "many"})
    assert entry["ran"] is True and entry["passed"] is None and "unreadable" in entry["result"]
    assert ledger.read(tmp_path)[0]["seq"] == 1


def test_a_missing_ledger_reads_as_empty_and_intact(tmp_path):
    assert ledger.read(tmp_path) == [] and ledger.verify(tmp_path) == (True, None) and ledger.latest(tmp_path) == {}
