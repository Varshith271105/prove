"""Reproducibility: locked Python dependencies, pinned model revisions and pinned CI actions."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _requirements(name):
    lines = (ROOT / name).read_text(encoding="utf-8").splitlines()
    return {re.split(r"[<>=\[; ]", line.strip())[0].lower().replace("_", "-") for line in lines if line.strip() and not line.startswith("#")}


def _locked(name):
    text = (ROOT / name).read_text(encoding="utf-8")
    entries = re.findall(r"^([A-Za-z0-9_.-]+)==(\S+)((?:\s*;[^\n\\]*)?)\s*\\\n((?:\s+--hash=sha256:[0-9a-f]{64}\s*\\?\n?)+)", text, re.M)
    return {pkg.lower().replace("_", "-"): version for pkg, version, _, _ in entries}, text


def test_every_requirement_is_locked_to_one_version_with_hashes():
    for source, lock in (("requirements.txt", "requirements.lock"), ("requirements-lab.txt", "requirements-lab.lock")):
        locked, text = _locked(lock)
        missing = _requirements(source) - set(locked)
        assert not missing, f"{lock} lacks {missing}"
        pins = re.findall(r"^[A-Za-z0-9_.-]+==", text, re.M)
        hashed = re.findall(r"^[A-Za-z0-9_.-]+==\S+(?:\s*;[^\n\\]*)?\s*\\\n\s+--hash=sha256:[0-9a-f]{64}", text, re.M)
        assert len(pins) == len(hashed)  # no pin without a hash


def test_lab_lock_uses_cpu_torch_and_the_engine_lock_agrees_on_shared_packages():
    lab, text = _locked("requirements-lab.lock")
    engine, _ = _locked("requirements.lock")
    assert "download.pytorch.org/whl/cpu" in text
    assert lab["torch"].startswith("2.")
    shared = set(lab) & set(engine)
    assert shared and all(lab[p] == engine[p] for p in shared)


def test_model_revisions_are_pinned_to_commits():
    from prove.lab import models

    assert set(models.REVISIONS) == set(models.ALL)
    assert all(re.fullmatch(r"[0-9a-f]{40}", sha) for sha in models.REVISIONS.values())


def test_ci_actions_are_pinned_to_commit_shas_and_install_from_the_locks():
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    uses = re.findall(r"uses:\s*(\S+)", ci)
    assert uses and all(re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", u) for u in uses), uses
    assert "--require-hashes" in ci and "requirements.lock" in ci and "requirements-lab.lock" in ci
    assert "permissions:" in ci
