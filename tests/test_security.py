"""The sandbox and the network guard, tried with the attacks they exist to stop."""
import pytest

from prove import latex, netguard, sandbox

pytestmark = pytest.mark.skipif(sandbox.available() is None and sandbox.MODE != "off",
                                reason="no sandbox on this machine")
SECRET = "SANDBOX-CANARY-7731"


@pytest.fixture
def secret_beside(tmp_path):
    """A secret file one folder above the work folder, as .env is above a paper's folder."""
    (tmp_path / "secret.txt").write_text(SECRET)
    work = tmp_path / "work"
    work.mkdir()
    return work


def _compile(work, body):
    (work / "t.tex").write_text("\\documentclass{article}\\begin{document}\n" + body + "\n\\end{document}\n")
    return latex.compile_tex(work, "t", lenient=True)


@pytest.mark.skipif(sandbox.MODE == "off", reason="sandbox turned off")
@pytest.mark.parametrize("body", [
    r"X\input{../secret.txt}X",
    r"\def\p{../sec}\def\q{ret.txt}\expandafter\input\expandafter{\p\q}",
    r"\newread\r\openin\r=SECRET_PATH \read\r to\x \x",
])
def test_latex_cannot_read_outside_its_folder(secret_beside, body):
    body = body.replace("SECRET_PATH", str(secret_beside.parent / "secret.txt").replace("\\", "/"))
    pdf, _ = _compile(secret_beside, body)
    if pdf:
        import pymupdf
        assert SECRET not in pymupdf.open(pdf)[0].get_text()
    assert not any(SECRET in p.read_text(errors="ignore") for p in secret_beside.iterdir() if p.is_file())


@pytest.mark.skipif(sandbox.MODE == "off", reason="sandbox turned off")
def test_latex_cannot_write_outside_its_folder(secret_beside):
    _compile(secret_beside, r"\newwrite\w\immediate\openout\w=../planted.txt \immediate\write\w{x}\immediate\closeout\w X")
    assert not (secret_beside.parent / "planted.txt").exists()


def test_ordinary_latex_still_compiles(tmp_path):
    pdf, error = _compile(tmp_path, r"Hello $x^2$")
    assert pdf and not error


@pytest.mark.skipif(sandbox.MODE == "off", reason="sandbox turned off")
def test_sandboxed_code_cannot_read_files_or_reach_the_network(secret_beside):
    import sys
    secret = str(secret_beside.parent / "secret.txt")
    (secret_beside / "attack.py").write_text(
        "import socket\n"
        f"try:\n    print(open({secret!r}).read())\nexcept OSError:\n    print('read blocked')\n"
        "try:\n    socket.create_connection(('1.1.1.1', 80), timeout=3); print('network open')\n"
        "except OSError:\n    print('network blocked')\n")
    result = sandbox.run([sys.executable, "-I", "attack.py"], secret_beside, read=sandbox.programs(), timeout=60)
    assert SECRET not in result.stdout and "read blocked" in result.stdout and "network blocked" in result.stdout


@pytest.mark.parametrize("url", ["http://127.0.0.1:8600/", "http://169.254.169.254/latest/", "http://10.1.2.3/",
                                 "http://100.64.0.1/", "http://[::1]/", "file:///etc/passwd"])
def test_internal_addresses_are_never_fetched(url):
    assert not netguard.is_public(url)
    with pytest.raises(netguard.Blocked):
        netguard.get(url)


def test_sandbox_refuses_rather_than_running_unconfined(monkeypatch, tmp_path):
    monkeypatch.setattr(sandbox, "MODE", "on")
    monkeypatch.setattr(sandbox, "available", lambda: None)
    with pytest.raises(sandbox.SandboxError):
        sandbox.run(["python", "-c", "pass"], tmp_path)
