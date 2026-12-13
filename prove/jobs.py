"""Background paper runs that outlive the web page (or terminal) that started them.

Each run folder holds job.json (status, heartbeat) and run.log. A separate worker
process does the writing. Jobs run one at a time, in submission order, because the
free model quotas and the Semantic Scholar 1 request/second limit are shared.

  python -m prove.jobs list
"""
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

from . import ROOT, log
from .notify import send_notification_email

HEARTBEAT = 5  # seconds
STALE = 90  # no heartbeat for this long means the worker is gone
ACTIVE = ("queued", "running")
_lock = threading.Lock()


def _load(run_dir):
    for _ in range(5):
        try:
            return json.loads((Path(run_dir) / "job.json").read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError):  # caught mid-write
            time.sleep(0.05)
    return None


def _update(run_dir, **changes):
    with _lock:
        path = Path(run_dir) / "job.json"
        job = {**(_load(run_dir) or {}), **changes}
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(job, indent=2), encoding="utf-8")
        for attempt in range(20):  # Windows refuses while a reader has the file open
            try:
                os.replace(temp, path)
                return job
            except PermissionError:
                time.sleep(0.05 * (attempt + 1))
        raise PermissionError(f"could not update {path}")


def read(run_dir):
    """The job's current state, or None if the folder is not a job."""
    job = _load(run_dir)
    if job is None:
        return None
    if job["status"] in ACTIVE and time.time() - job.get("heartbeat", 0) > STALE:
        job["status"] = "interrupted"
    try:
        text = (Path(run_dir) / "run.log").read_text(encoding="utf-8", errors="replace")
    except OSError:
        text = ""
    stages = re.findall(r"^\[(\d)/5\] (.+)$", text, re.MULTILINE)
    job["step"], job["stage"] = (int(stages[-1][0]), stages[-1][1]) if stages else (0, "Starting")
    job["log_tail"] = "\n".join([l for l in text.splitlines() if not l.startswith("      + ")][-25:])
    return job


def blocked(run_dir):
    """True while an earlier live job is still queued or running."""
    run_dir = Path(run_dir)
    mine = (_load(run_dir)["created"], run_dir.name)
    for other in run_dir.parent.iterdir():
        if other == run_dir or not (other / "job.json").exists():
            continue
        job = read(other)
        if job and job["status"] in ACTIVE and (job["created"], other.name) < mine:
            return True
    return False


def _spawn(run_dir):
    """Start the worker through a middle process that exits at once.

    That leaves the worker with no living parent, so stopping the web server
    together with its child processes does not take the paper run with it.
    """
    subprocess.run([sys.executable, "-m", "prove.jobs", "launch", str(run_dir)], cwd=ROOT,
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, check=True, timeout=60)


def _launch(run_dir):
    run_dir = Path(run_dir)
    command = [sys.executable, "-u", "-m", "prove.jobs", "work", str(run_dir)]
    with open(run_dir / "run.log", "w", encoding="utf-8") as output:  # one log per attempt
        common = dict(cwd=ROOT, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT)
        if os.name != "nt":
            return subprocess.Popen(command, start_new_session=True, **common)
        # a hidden console of its own, so closing the app's window does not end it
        flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
        try:
            return subprocess.Popen(command, creationflags=flags | subprocess.CREATE_BREAKAWAY_FROM_JOB, **common)
        except OSError:  # the parent's job object does not allow breaking away
            return subprocess.Popen(command, creationflags=flags, **common)


def submit(run_dir, args, email=""):
    """Queue `python -m prove.cli <args>` to run in the background."""
    run_dir = Path(run_dir).resolve()
    run_dir.mkdir(parents=True, exist_ok=True)
    now = time.time()
    _update(run_dir, status="queued", created=now, heartbeat=now, args=[str(a) for a in args], email=email,
            started=None, finished=None, error=None, notice=None, pid=None)
    _spawn(run_dir)
    return run_dir


def resume(run_dir):
    """Start a stopped job again; cached model and search answers are reused."""
    job = read(run_dir)
    if job and job["status"] not in ACTIVE:
        submit(run_dir, job["args"], job.get("email", ""))


def cancel(run_dir):
    job = read(run_dir)
    if not job or job["status"] not in ACTIVE:
        return
    if job.get("pid"):  # a fresh heartbeat means the pid is still our worker
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(job["pid"]), "/T", "/F"], capture_output=True)
        else:
            os.killpg(job["pid"], signal.SIGTERM)
    _update(run_dir, status="cancelled", finished=time.time())


def _run_cli(args):
    from .cli import main

    main(args)


def work(run_dir, run=_run_cli):
    """Worker process body: wait for the queue, write the paper, record the outcome."""
    run_dir = Path(run_dir).resolve()
    _update(run_dir, pid=os.getpid(), heartbeat=time.time())
    stop = threading.Event()

    def beat():
        while not stop.wait(HEARTBEAT):
            try:
                _update(run_dir, heartbeat=time.time())
            except OSError:
                pass

    pulse = threading.Thread(target=beat, daemon=True)
    pulse.start()
    outcome = {"status": "failed", "error": "stopped unexpectedly"}
    try:
        while blocked(run_dir):
            time.sleep(HEARTBEAT)
        job = _update(run_dir, status="running", started=time.time(), heartbeat=time.time())
        run(job["args"])
        outcome = {"status": "done", "error": None}
    except SystemExit as exc:
        outcome = {"status": "done", "error": None} if not exc.code else {"status": "failed", "error": str(exc.code)}
    except BaseException as exc:
        traceback.print_exc()
        outcome = {"status": "failed", "error": f"{type(exc).__name__}: {exc}"[:600]}
    finally:
        stop.set()
        pulse.join()
        job = _update(run_dir, finished=time.time(), **outcome)

    if job.get("email") and outcome["status"] == "done":
        sent, message = send_notification_email(
            job["email"], run_dir.name, [run_dir / "final_paper.pdf", run_dir / "final_paper.tex"])
        log(message)
        _update(run_dir, notice=message)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["launch"]:
        _launch(argv[1])
        return
    if argv[:1] == ["work"]:
        work(argv[1])
        return
    outputs = ROOT / "outputs"
    for run_dir in sorted(outputs.iterdir()) if outputs.exists() else []:
        job = read(run_dir) if run_dir.is_dir() else None
        if job:
            print(f"{run_dir.name:32} {job['status']:12} step {job['step']}/5 {job['stage']}")


if __name__ == "__main__":
    main()
