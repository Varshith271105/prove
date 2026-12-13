"""Pausing on quota, the token ledger, readiness items and live instructions."""
import json

import pytest

from prove import cli
from prove.agents import readiness
from prove.agents.facts import unsupported
from prove.llm import LLMBusy, LLMError, Reply, Router
from prove.steering import Steering, author_block, unresolved
from prove.usage import Ledger
from tests.test_core import router

DAILY = Reply(429, {"error": {"details": [{"violations": [{"quotaId": "RequestsPerDay-FreeTier"}]}]}}, {})


# --- pausing --------------------------------------------------------------

def test_daily_quota_on_every_model_pauses_instead_of_failing():
    r, _, _ = router({"a": [DAILY]}, chain="gemini:a")
    with pytest.raises(LLMBusy) as caught:
        r.generate("writer", ["q"])
    assert caught.value.retry_after >= 600
    assert "quota" in caught.value.reason


def test_an_outage_pauses_but_a_bad_request_still_fails():
    r, _, _ = router({"a": [Reply(503, {}, {})] * 8}, chain="gemini:a", max_wait=50)
    with pytest.raises(LLMBusy):
        r.generate("writer", ["q"])
    r, _, _ = router({"a": [Reply(400, {"error": {"message": "too long"}}, {})]}, chain="gemini:a")
    with pytest.raises(LLMError) as caught:
        r.generate("writer", ["q"])
    assert not isinstance(caught.value, LLMBusy)


def test_a_pause_is_not_swallowed_by_the_fact_check():
    r, _, _ = router({"a": [DAILY]}, chain="gemini:a")
    r.chains["fast"] = r.chains["writer"]
    import prove.agents.facts as facts

    old, facts.get_router = facts.get_router, lambda: r
    try:
        with pytest.raises(LLMBusy):
            unsupported(["We use X."], "notes")
    finally:
        facts.get_router = old


def test_the_cli_turns_a_pause_into_exit_code_75(tmp_path, monkeypatch):
    def pause(*args, **kwargs):
        raise LLMBusy("free quota used up", 3600)

    monkeypatch.setattr(cli, "write_paper", pause)
    raw = tmp_path / "raw"
    raw.mkdir()
    with pytest.raises(SystemExit) as caught:
        cli.main(["--raw_materials_dir", str(raw), "--latex_template_dir", str(raw), "--output_dir", str(tmp_path / "o")])
    assert caught.value.code == 75
    assert json.loads((tmp_path / "o" / "pause.json").read_text())["retry_after"] == 3600


# --- ledger ---------------------------------------------------------------

def test_ledger_counts_live_and_reused_tokens_across_attempts(tmp_path):
    first = Ledger(tmp_path / "usage.json")
    first.record("live", 1000, "gemini:a")
    first.record("cached", 400)
    second = Ledger(tmp_path / "usage.json")  # a resumed attempt picks the totals up
    second.record("cached", 1000)
    totals = json.loads((tmp_path / "usage.json").read_text())
    assert (totals["live_tokens"], totals["reused_tokens"], totals["live_calls"], totals["reused_calls"]) == (1000, 1400, 1, 2)


def test_router_records_real_usage_and_cache_hits(tmp_path):
    body = {"candidates": [{"content": {"parts": [{"text": "answer"}]}, "finishReason": "STOP"}],
            "usageMetadata": {"totalTokenCount": 321}}
    r = Router({"writer": "gemini:a"}, send=lambda s, q: Reply(200, body, {}), cache_dir=tmp_path / "cache")
    r.ledger = Ledger(tmp_path / "usage.json")
    r.generate("writer", ["same question"])
    r.generate("writer", ["same question"])
    totals = json.loads((tmp_path / "usage.json").read_text())
    assert totals["live_tokens"] == 321 and totals["live_calls"] == 1 and totals["reused_calls"] == 1


# --- readiness and steering -----------------------------------------------

ITEMS = {"items": [
    {"id": "baseline", "kind": "baseline", "title": "No stronger baseline", "why": "w", "question": "q1", "severity": "high"},
    {"id": "stats", "kind": "statistics", "title": "No variance", "why": "w", "question": "q2", "severity": "medium"},
    {"id": "", "title": "no id"},
]}


def test_readiness_items_are_cleaned_and_capped():
    items = readiness.parse(json.dumps(ITEMS))
    assert [i["id"] for i in items] == ["baseline", "stats"]
    assert readiness.parse("not json") is None


def write_lines(path, *entries):
    with open(path, "a", encoding="utf-8") as f:
        for e in entries:
            f.write(json.dumps(e) + "\n")


def test_each_stage_keeps_the_instructions_it_first_saw(tmp_path):
    steer = Steering(tmp_path)
    write_lines(tmp_path / "instructions.jsonl", {"id": "a", "kind": "note", "text": "Use British spelling"})
    assert [i["id"] for i in steer.take("2")] == ["a"]
    write_lines(tmp_path / "instructions.jsonl", {"id": "b", "kind": "note", "text": "Shorter abstract"})
    # a rerun after a pause rebuilds exactly the same prompt for stage 2 ...
    again = Steering(tmp_path)
    assert [i["id"] for i in again.take("2")] == ["a"]
    # ... and the newer instruction goes to the next stage that runs
    assert [i["id"] for i in again.take("4")] == ["b"]
    applied = json.loads((tmp_path / "steering_state.json").read_text())["applied"]
    assert applied == {"a": "2", "b": "4"}


def test_answers_become_facts_and_skips_become_gaps(tmp_path):
    (tmp_path / "readiness.json").write_text(json.dumps({"items": readiness.parse(json.dumps(ITEMS))}))
    write_lines(tmp_path / "instructions.jsonl",
                {"id": "x", "kind": "answer", "itemId": "baseline", "question": "q1", "text": "We beat ResNet-50 by 2 points."},
                {"id": "y", "kind": "answer", "itemId": "stats", "question": "q2", "text": None})
    steer = Steering(tmp_path)
    taken = steer.take("4")
    block = author_block(taken)
    assert "We beat ResNet-50" in block and "q1" in block and "q2" not in block
    gaps = unresolved(steer.readiness(), steer.read())
    assert [g["id"] for g in gaps] == ["stats"]  # skipped, not answered
    assert [g["state"] for g in steer.readiness_with_state()] == ["answered", "skipped"]
