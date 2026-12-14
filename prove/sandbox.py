"""Run untrusted programs (LaTeX, model-written figure and analysis code) where they cannot reach the rest of the machine.

Windows: an AppContainer, the sandbox Windows gives browsers and Store apps. The process runs under a token that can
open only what was granted to the container's SID: the folders passed as `read`/`write`, plus the system folders
Windows grants every container. It cannot read the user's files (so not Prove's .env or other papers), cannot write
anywhere else, and has no network unless `network=True` (internet only; the local network and this machine's own
ports stay closed to it). A job object caps memory and the number of processes, and kills everything on timeout.

Linux: bubblewrap (`bwrap`) with the system read-only, only the granted folders visible, and no network unless asked.

Anywhere else, or if the sandbox cannot start, `run` refuses unless PROVE_SANDBOX=off, which runs the program
unconfined: only for a single person on their own machine who trusts every document they open.
"""
import ctypes
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import uuid
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODE = os.environ.get("PROVE_SANDBOX", "on").strip().lower()  # on | off


class SandboxError(RuntimeError):
    """The sandbox could not run the program; nothing ran unconfined."""


@dataclass
class Result:
    returncode: int
    stdout: str
    stderr: str
    timed_out: bool = False


def available():
    """Which sandbox this machine offers: "appcontainer", "bwrap", or None."""
    if os.name == "nt":
        return "appcontainer"
    if shutil.which("bwrap"):
        return "bwrap"
    return None


def run(command, cwd, *, read=(), write=(), shared=(), network=False, env=None, timeout=600, memory_mb=2048, stdin_file=None):
    """Run `command` (a list) in `cwd` with access to only the given folders.

    `read`: folders it may read (programs, libraries; `programs()` lists Prove's). `write`: folders only this run may
    change; `cwd` is always one. `shared`: folders every sandboxed run may change, such as a package cache holding
    nothing private."""
    cwd = Path(cwd).resolve()
    write = [cwd, *[Path(p).resolve() for p in write]]
    read = [Path(p).resolve() for p in read]
    shared = [Path(p).resolve() for p in shared]
    env = dict(env or {})
    if MODE == "off":
        return _plain(command, cwd, env, timeout, stdin_file)
    kind = available()
    if kind == "appcontainer":
        return _appcontainer(command, cwd, read, write, shared, network, env, timeout, memory_mb, stdin_file)
    if kind == "bwrap":
        return _bwrap(command, cwd, read, write + shared, network, env, timeout, stdin_file)
    raise SandboxError("No sandbox is available on this machine (Linux needs bubblewrap). Untrusted documents and code are "
                       "not run unconfined; set PROVE_SANDBOX=off only for a single trusted user.")


def programs():
    """Folders the sandboxed programs need to read: this Python and its packages, and the bundled LaTeX engine."""
    places = {Path(sys.base_prefix), Path(sys.prefix), ROOT / "tools" / "tectonic"}
    return [p.resolve() for p in places if p.exists()]


def _plain(command, cwd, env, timeout, stdin_file=None):
    base = {k: v for k, v in os.environ.items() if k.upper() in ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "HOME",
                                                                 "USERPROFILE", "LOCALAPPDATA", "APPDATA", "LANG")}
    try:
        done = subprocess.run(command, cwd=cwd, env={**base, **env}, capture_output=True, text=True, encoding="utf-8",
                              input=Path(stdin_file).read_text(encoding="utf-8") if stdin_file else None,
                              errors="replace", timeout=timeout)
        return Result(done.returncode, done.stdout, done.stderr)
    except subprocess.TimeoutExpired:
        return Result(-1, "", "", timed_out=True)


# ---------------------------------------------------------------- Linux

def _bwrap(command, cwd, read, write, network, env, timeout, stdin_file=None):
    args = ["bwrap", "--die-with-parent", "--new-session", "--unshare-all", "--clearenv",
            "--ro-bind", "/usr", "/usr", "--ro-bind-try", "/lib", "/lib", "--ro-bind-try", "/lib64", "/lib64",
            "--ro-bind-try", "/bin", "/bin", "--ro-bind-try", "/etc/ssl", "/etc/ssl", "--ro-bind-try", "/etc/fonts",
            "/etc/fonts", "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp"]
    if network:
        args += ["--share-net", "--ro-bind-try", "/etc/resolv.conf", "/etc/resolv.conf"]
    for path in read:
        args += ["--ro-bind", str(path), str(path)]
    for path in write:
        args += ["--bind", str(path), str(path)]
    for key, value in {"PATH": "/usr/bin:/bin", "HOME": str(cwd), "LANG": "C.UTF-8", **env}.items():
        args += ["--setenv", key, value]
    args += ["--chdir", str(cwd), "--", *command]
    try:
        done = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                              input=Path(stdin_file).read_text(encoding="utf-8") if stdin_file else None)
    except subprocess.TimeoutExpired:
        return Result(-1, "", "", timed_out=True)
    if done.returncode != 0 and "bwrap:" in done.stderr[:200]:
        raise SandboxError("The sandbox (bubblewrap) could not start: " + done.stderr.strip()[:200])
    return Result(done.returncode, done.stdout, done.stderr)


# ---------------------------------------------------------------- Windows

if os.name == "nt":
    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _adv = ctypes.WinDLL("advapi32", use_last_error=True)
    _env = ctypes.WinDLL("userenv")

    class _SidAndAttributes(ctypes.Structure):
        _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", wintypes.DWORD)]

    class _SecurityCapabilities(ctypes.Structure):
        _fields_ = [("AppContainerSid", ctypes.c_void_p), ("Capabilities", ctypes.POINTER(_SidAndAttributes)),
                    ("CapabilityCount", wintypes.DWORD), ("Reserved", wintypes.DWORD)]

    class _StartupInfo(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("lpReserved", wintypes.LPWSTR), ("lpDesktop", wintypes.LPWSTR),
                    ("lpTitle", wintypes.LPWSTR), ("dwX", wintypes.DWORD), ("dwY", wintypes.DWORD),
                    ("dwXSize", wintypes.DWORD), ("dwYSize", wintypes.DWORD), ("dwXCountChars", wintypes.DWORD),
                    ("dwYCountChars", wintypes.DWORD), ("dwFillAttribute", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                    ("wShowWindow", wintypes.WORD), ("cbReserved2", wintypes.WORD), ("lpReserved2", ctypes.c_void_p),
                    ("hStdInput", wintypes.HANDLE), ("hStdOutput", wintypes.HANDLE), ("hStdError", wintypes.HANDLE)]

    class _StartupInfoEx(ctypes.Structure):
        _fields_ = [("StartupInfo", _StartupInfo), ("lpAttributeList", ctypes.c_void_p)]

    class _ProcessInformation(ctypes.Structure):
        _fields_ = [("hProcess", wintypes.HANDLE), ("hThread", wintypes.HANDLE), ("dwProcessId", wintypes.DWORD),
                    ("dwThreadId", wintypes.DWORD)]

    class _BasicLimits(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD)]

    class _ExtendedLimits(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", _BasicLimits), ("IoInfo", ctypes.c_uint64 * 6),
                    ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

    _env.CreateAppContainerProfile.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p,
                                               wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p)]
    _env.CreateAppContainerProfile.restype = ctypes.c_long
    _env.DeleteAppContainerProfile.argtypes = [wintypes.LPCWSTR]
    _env.DeleteAppContainerProfile.restype = ctypes.c_long
    _k32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    _adv.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
    _adv.ConvertStringSidToSidW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p)]
    _k32.InitializeProcThreadAttributeList.argtypes = [ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD,
                                                       ctypes.POINTER(ctypes.c_size_t)]
    _k32.UpdateProcThreadAttribute.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.c_size_t, ctypes.c_void_p,
                                               ctypes.c_size_t, ctypes.c_void_p, ctypes.c_void_p]
    _k32.CreateProcessW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.c_void_p, ctypes.c_void_p, wintypes.BOOL,
                                    wintypes.DWORD, ctypes.c_void_p, wintypes.LPCWSTR, ctypes.c_void_p,
                                    ctypes.POINTER(_ProcessInformation)]
    _k32.CreateJobObjectW.restype = wintypes.HANDLE
    _k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    _k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    _k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    _k32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    _k32.ResumeThread.argtypes = [wintypes.HANDLE]
    _k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    _k32.WaitForSingleObject.restype = wintypes.DWORD
    _k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    _k32.CloseHandle.argtypes = [wintypes.HANDLE]
    _k32.LocalFree.argtypes = [ctypes.c_void_p]
    _adv.FreeSid.argtypes = [ctypes.c_void_p]

_lock = threading.Lock()
_granted = set()
HOMES = ROOT / ".cache" / "sandbox-homes"
EVERY_CONTAINER = "S-1-15-2-1"  # ALL APPLICATION PACKAGES: for folders that hold nothing private


def _new_container():
    """A fresh container for one run, so no run can reach another run's folders. Returns (name, SID, SID text)."""
    name = f"prove.sbx.{uuid.uuid4().hex[:16]}"
    sid = ctypes.c_void_p()
    hr = _env.CreateAppContainerProfile(name, "Prove sandbox", "One sandboxed run of Prove", None, 0, ctypes.byref(sid))
    if hr != 0:
        raise SandboxError(f"could not create the Windows sandbox (error {hr & 0xFFFFFFFF:#x})")
    text = wintypes.LPWSTR()
    _adv.ConvertSidToStringSidW(sid, ctypes.byref(text))
    sid_text = text.value
    _k32.LocalFree(text)
    return name, sid, sid_text


def _icacls(path, *args):
    return subprocess.run(["icacls", str(path), *args, "/Q"], capture_output=True, text=True)


def _grant_every(path, access):
    """Give every container `access` (RX or M) on a folder, unless Windows already shows the grant. Checked once per
    process against the folder itself, so a recreated folder (.venv, a cleared cache) is granted again."""
    key = f"{access}:{str(path).lower()}"
    if key in _granted:
        return
    with _lock:
        listed = _icacls(path).stdout
        if EVERY_CONTAINER not in listed and "ALL APPLICATION PACKAGES" not in listed.upper():
            result = _icacls(path, "/grant", f"*{EVERY_CONTAINER}:(OI)(CI){access}")
            if result.returncode != 0:
                raise SandboxError(f"could not give the sandbox access to {path.name}: {result.stdout.strip()[:200]}")
        _granted.add(key)


def _quote(arg):
    if arg and not any(c in arg for c in ' \t"'):
        return arg
    out, slashes = '"', 0
    for c in arg:
        if c == "\\":
            slashes += 1
        elif c == '"':
            out += "\\" * (slashes * 2 + 1) + '"'
            slashes = 0
        else:
            out += "\\" * slashes + c
            slashes = 0
    return out + "\\" * (slashes * 2) + '"'


def _appcontainer(command, cwd, read, write, shared, network, env, timeout, memory_mb, stdin_file=None):
    for path in read:
        _grant_every(path, "RX")
    for path in shared:
        path.mkdir(parents=True, exist_ok=True)
        _grant_every(path, "M")
    HOMES.mkdir(parents=True, exist_ok=True)
    home = Path(tempfile.mkdtemp(prefix="home_", dir=HOMES))  # a private home: Windows builds AppData paths from it
    for sub_dir in ("AppData/Local", "AppData/Roaming", "Temp"):
        (home / sub_dir).mkdir(parents=True)
    name, sid, sid_text = _new_container()
    granted = []
    try:
        (home / "AppData" / "Local" / "Packages" / name / "AC" / "Temp").mkdir(parents=True)  # where Windows points a container
        for path in [*write, home]:
            path.mkdir(parents=True, exist_ok=True)
            result = _icacls(path, "/grant", f"*{sid_text}:(OI)(CI)M")
            if result.returncode != 0:
                raise SandboxError(f"could not give the sandbox access to {path.name}: {result.stdout.strip()[:200]}")
            granted.append(path)
        return _launch(command, cwd, sid, home, network, env, timeout, memory_mb, stdin_file)
    finally:
        for path in granted:
            _icacls(path, "/remove", f"*{sid_text}")
        _env.DeleteAppContainerProfile(name)
        _adv.FreeSid(sid)
        shutil.rmtree(home, ignore_errors=True)


def _launch(command, cwd, sid, home, network, env, timeout, memory_mb, stdin_file=None):
    import msvcrt

    caps = (_SidAndAttributes * 1)()
    cap_sid = ctypes.c_void_p()
    if network:  # internetClient: the internet only, not the local network or this machine
        _adv.ConvertStringSidToSidW("S-1-15-3-1", ctypes.byref(cap_sid))
        caps[0].Sid, caps[0].Attributes = cap_sid, 0x4
    security = _SecurityCapabilities(sid, caps if network else None, 1 if network else 0, 0)

    with tempfile.TemporaryDirectory(prefix="prove_sbx_") as tmp:  # outside the sandbox: written through handles
        out_path, err_path, nul_path = (Path(tmp) / n for n in ("out", "err", "in"))
        nul_path.write_bytes(Path(stdin_file).read_bytes() if stdin_file else b"")
        with open(out_path, "wb") as out, open(err_path, "wb") as err, open(nul_path, "rb") as nul:
            handles = [msvcrt.get_osfhandle(f.fileno()) for f in (nul, out, err)]
            for h in handles:
                os.set_handle_inheritable(h, True)
            size = ctypes.c_size_t()
            _k32.InitializeProcThreadAttributeList(None, 2, 0, ctypes.byref(size))
            attrs = ctypes.create_string_buffer(size.value)
            if not _k32.InitializeProcThreadAttributeList(attrs, 2, 0, ctypes.byref(size)):
                raise SandboxError("could not prepare the Windows sandbox")
            inherit = (wintypes.HANDLE * 3)(*handles)  # only these handles reach the program, nothing else of ours
            _k32.UpdateProcThreadAttribute(attrs, 0, 0x00020009, ctypes.byref(security), ctypes.sizeof(security), None, None)
            _k32.UpdateProcThreadAttribute(attrs, 0, 0x00020002, inherit, ctypes.sizeof(inherit), None, None)

            info = _StartupInfoEx()
            info.StartupInfo.cb = ctypes.sizeof(_StartupInfoEx)
            info.StartupInfo.dwFlags = 0x100  # STARTF_USESTDHANDLES
            info.StartupInfo.hStdInput, info.StartupInfo.hStdOutput, info.StartupInfo.hStdError = handles
            info.lpAttributeList = ctypes.cast(attrs, ctypes.c_void_p)

            system = os.environ.get("SystemRoot", r"C:\Windows")
            base = {"SystemRoot": system, "PATH": system + r"\System32", "TEMP": str(home / "Temp"),
                    "TMP": str(home / "Temp"), "USERPROFILE": str(home), "HOME": str(home),
                    "LOCALAPPDATA": str(home / "AppData" / "Local"), "APPDATA": str(home / "AppData" / "Roaming")}
            block = "".join(f"{k}={v}\0" for k, v in {**base, **env}.items()) + "\0"
            env_buf = ctypes.create_unicode_buffer(block, len(block))
            line = ctypes.create_unicode_buffer(" ".join(_quote(str(a)) for a in command), 32768)
            process = _ProcessInformation()
            flags = 0x00080000 | 0x00000400 | 0x08000000 | 0x00000004  # extended info, unicode env, no window, suspended
            if not _k32.CreateProcessW(None, line, None, None, True, flags, env_buf, str(cwd), ctypes.byref(info),
                                       ctypes.byref(process)):
                raise SandboxError(f"the Windows sandbox could not start {Path(str(command[0])).name} "
                                   f"(error {ctypes.get_last_error()})")
            job = _k32.CreateJobObjectW(None, None)
            limits = _ExtendedLimits()
            limits.BasicLimitInformation.LimitFlags = 0x100 | 0x8 | 0x2000  # memory, process count, kill on close
            limits.BasicLimitInformation.ActiveProcessLimit = 4
            limits.ProcessMemoryLimit = memory_mb * 1024 * 1024
            _k32.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits))
            if not _k32.AssignProcessToJobObject(job, process.hProcess):
                _k32.TerminateProcess(process.hProcess, 1)
                raise SandboxError("could not limit the sandboxed program")
            _k32.ResumeThread(process.hThread)
            timed_out = _k32.WaitForSingleObject(process.hProcess, int(timeout * 1000)) == 0x102
            if timed_out:
                _k32.TerminateJobObject(job, 1)
                _k32.WaitForSingleObject(process.hProcess, 5000)
            code = wintypes.DWORD()
            _k32.GetExitCodeProcess(process.hProcess, ctypes.byref(code))
            for h in (process.hThread, process.hProcess, job):
                _k32.CloseHandle(h)
            if cap_sid:
                _k32.LocalFree(cap_sid)
        decode = lambda p: p.read_bytes().decode("utf-8", errors="replace")  # noqa: E731
        return Result(-1 if timed_out else ctypes.c_int32(code.value).value, decode(out_path), decode(err_path), timed_out)


def pandoc(args, work, timeout=300):
    """Run pandoc in the sandbox on files inside `work` (pass their names relative to it). It can read and write only
    that folder and has no network, so a document cannot make it fetch an address or embed a file from elsewhere."""
    import pypandoc

    return run([pypandoc.get_pandoc_path(), *args], work, read=programs(), timeout=timeout, memory_mb=3072)
