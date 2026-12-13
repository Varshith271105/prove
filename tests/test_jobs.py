import json
import os
import subprocess
import sys
import time

from prove import jobs


def make(tmp_path, name, status, created, heartbeat):
    run = tmp_path / name
    run.mkdir()
    (run / "job.json").write_text(json.dumps(
        {"status": status, "created": created, "heartbeat": heartbeat, "args": []}), encoding="utf-8")
    return run


def test_dead_worker_shows_as_interrupted_not_running(tmp_path):
    alive = make(tmp_path, "a", "running", 1, time.time())
    dead = make(tmp_path, "b", "running", 2, time.time() - 600)
    assert jobs.read(alive)["status"] == "running"
    assert jobs.read(dead)["status"] == "interrupted"


def test_only_live_earlier_jobs_block_the_queue(tmp_path):
    make(tmp_path, "dead", "running", 1, time.time() - 600)
    make(tmp_path, "finished", "done", 2, time.time())
    second = make(tmp_path, "second", "queued", 4, time.time())
    assert not jobs.blocked(second)
    first = make(tmp_path, "first", "running", 3, time.time())
    assert jobs.blocked(second)
    assert not jobs.blocked(first)


def test_stage_comes_from_the_log(tmp_path):
    run = make(tmp_path, "a", "running", 1, time.time())
    (run / "run.log").write_text("[1/5] Outline\n  x\n[2/5] Literature review\n   9 tasks\n", encoding="utf-8")
    job = jobs.read(run)
    assert (job["step"], job["stage"]) == (2, "Literature review")


def test_worker_records_success_and_failure(tmp_path):
    good = make(tmp_path, "good", "queued", 1, time.time())
    jobs.work(good, run=lambda args: None)
    assert jobs.read(good)["status"] == "done"

    def boom(args):
        raise RuntimeError("quota gone")

    bad = make(tmp_path, "bad", "queued", 2, time.time())
    jobs.work(bad, run=boom)
    job = jobs.read(bad)
    assert job["status"] == "failed" and "quota gone" in job["error"]


def test_submitted_job_runs_in_its_own_process(tmp_path):
    run = tmp_path / "real"
    jobs.submit(run, ["--raw_materials_dir", str(tmp_path / "missing"), "--latex_template_dir", "x"])
    deadline = time.time() + 90
    while jobs.read(run)["status"] in ("queued", "running") and time.time() < deadline:
        time.sleep(0.5)
    job = jobs.read(run)
    assert job["status"] == "failed", (run / "run.log").read_text(encoding="utf-8")
    assert "does not exist" in job["error"]


def test_job_survives_when_whatever_started_it_is_killed_with_all_its_children(tmp_path):
    make(tmp_path, "ahead", "running", 1, time.time() + 3600)  # keeps the new job waiting in the queue
    run = tmp_path / "survivor"
    script = "import sys, time\nfrom prove import jobs\njobs.submit(sys.argv[1], [])\nprint('up', flush=True)\ntime.sleep(60)"
    parent = subprocess.Popen([sys.executable, "-c", script, str(run)], cwd=jobs.ROOT,
                              stdout=subprocess.PIPE, text=True)
    try:
        assert parent.stdout.readline().strip() == "up"
        time.sleep(3)
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(parent.pid), "/T", "/F"], capture_output=True)
        else:
            parent.kill()
        parent.wait(timeout=30)
        before = jobs.read(run)["heartbeat"]
        time.sleep(jobs.HEARTBEAT * 2 + 1)
        assert jobs.read(run)["heartbeat"] > before, "the worker died with its parent"
    finally:
        jobs.cancel(run)
