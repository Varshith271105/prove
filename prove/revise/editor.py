"""The in-browser LaTeX editor: the paper's own text files, saved as drafts, compiled into a new version.

  python -m prove.revise.editor <run_dir> files
  python -m prove.revise.editor <run_dir> read <path>
  python -m prove.revise.editor <run_dir> save <path> --from <file>     the new text is read from a file (any size)
  python -m prove.revise.editor <run_dir> discard [<path>]
  python -m prove.revise.editor <run_dir> compile

Only text files (.tex, .bib, .sty, .cls) inside the paper's LaTeX folder can be read or written; a path that is
absolute, climbs out with "..", hides behind a dot or a link, or names anything else is refused.
Saving never touches the paper: drafts wait in <run>/editor_drafts/. Compiling puts the drafts in place, compiles in
the sandbox (latex.compile_tex), and on success publishes the result and saves it as a numbered version, so it can be
restored and undone like any other. On failure every file is put back as it was and the drafts stay, with the errors
and the lines they point to.
"""
import argparse
import json
import re
import shutil
import sys
from pathlib import Path

from .. import latex
from . import CANDIDATE, Paper, ReviseError, review, snapshot

DRAFTS = "editor_drafts"
EXTENSIONS = (".tex", ".bib", ".sty", ".cls")
SKIP_DIRS = {"versions", "pages", DRAFTS, "raw_materials", "figures", "__pycache__", "node_modules", "_busy"}
MAX_FILE = 1_000_000  # bytes of one file
MAX_DRAFTS = 4_000_000  # bytes of all drafts together
MAX_FILES = 200
MAX_DEPTH = 4
MAX_PATH = 200


def folder(paper):
    """The paper's LaTeX folder: where its main source lives."""
    return paper.source.parent.resolve()


def main_path(paper):
    return paper.source.resolve().relative_to(folder(paper)).as_posix()


def check_path(rel):
    """The normalised relative path, or ReviseError. Pure: does not look at the disk."""
    if not isinstance(rel, str) or not rel or len(rel) > MAX_PATH:
        raise ReviseError("Give the file's path inside the paper's LaTeX folder.")
    if "\x00" in rel or "\\" in rel or rel.startswith("/") or re.match(r"^[A-Za-z]:", rel) or ":" in rel:
        raise ReviseError("Only paths inside the paper's LaTeX folder can be opened.")
    parts = tuple(rel.split("/"))  # split by hand: PurePosixPath would quietly drop "." parts
    if not parts or any(p in ("", ".", "..") or p.startswith(".") for p in parts) or len(parts) > MAX_DEPTH:
        raise ReviseError("Only paths inside the paper's LaTeX folder can be opened.")
    if any(p in SKIP_DIRS for p in parts[:-1]):
        raise ReviseError("That folder is not part of the LaTeX project.")
    if not parts[-1].lower().endswith(EXTENSIONS):
        raise ReviseError("Only .tex, .bib, .sty and .cls files can be edited.")
    if parts[-1].startswith(CANDIDATE + "."):
        raise ReviseError("That file is made by the compiler.")
    return "/".join(parts)


def resolve(paper, rel):
    """The file for a relative path, checked to lie inside the LaTeX folder (links included)."""
    rel = check_path(rel)
    root = folder(paper)
    target = (root / rel).resolve()
    if not target.is_relative_to(root):
        raise ReviseError("Only paths inside the paper's LaTeX folder can be opened.")
    return rel, target


def _drafts(paper):
    return paper.base / DRAFTS


def _draft_file(paper, rel):
    return _drafts(paper) / rel


def drafts(paper):
    """{relative path: text} of every saved draft."""
    root = _drafts(paper)
    if not root.exists():
        return {}
    out = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            rel = path.relative_to(root).as_posix()
            try:
                check_path(rel)
            except ReviseError:
                continue
            out[rel] = path.read_text(encoding="utf-8", errors="replace")
    return out


def files(paper):
    root = folder(paper)
    main = main_path(paper)
    saved = drafts(paper)
    found = {}
    for path in sorted(root.rglob("*")):
        if len(found) >= MAX_FILES:
            break
        try:
            rel = path.relative_to(root).as_posix()
            check_path(rel)
        except (ReviseError, ValueError):
            continue
        if not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(root):
            continue
        size = path.stat().st_size
        found[rel] = {"path": rel, "size": size, "main": rel == main, "draft": rel in saved, "too_big": size > MAX_FILE}
    for rel in saved:  # a draft of a file that was removed still shows, so it is not lost
        found.setdefault(rel, {"path": rel, "size": 0, "main": False, "draft": True, "too_big": False})
    items = sorted(found.values(), key=lambda f: (not f["main"], not f["path"].endswith(".tex"), f["path"]))
    return {"main": main, "files": items, "drafts": len(saved)}


def read(paper, rel):
    rel, target = resolve(paper, rel)
    draft = _draft_file(paper, rel)
    if draft.exists():
        return {"path": rel, "content": draft.read_text(encoding="utf-8", errors="replace"), "draft": True}
    if rel == main_path(paper):  # the paper's text as the app knows it (the version every agent reads)
        return {"path": rel, "content": paper.tex(), "draft": False}
    if not target.is_file():
        raise ReviseError("There is no such file.")
    if target.stat().st_size > MAX_FILE:
        raise ReviseError("That file is too large to edit here.")
    return {"path": rel, "content": target.read_text(encoding="utf-8", errors="replace"), "draft": False}


def save(paper, rel, content):
    rel, target = resolve(paper, rel)
    if not isinstance(content, str):
        raise ReviseError("The file's text is missing.")
    if "\x00" in content:
        raise ReviseError("The text contains a null character.")
    size = len(content.encode("utf-8"))
    if size > MAX_FILE:
        raise ReviseError(f"Keep each file under {MAX_FILE // 1000:,} kB.")
    others = sum(len(t.encode("utf-8")) for r, t in drafts(paper).items() if r != rel)
    if others + size > MAX_DRAFTS:
        raise ReviseError("Too many unsaved changes: compile or discard some drafts first.")
    if not target.exists() and rel != main_path(paper) and not target.parent.is_dir():
        raise ReviseError("New files can only be made in an existing folder.")
    draft = _draft_file(paper, rel)
    draft.parent.mkdir(parents=True, exist_ok=True)
    draft.write_text(content, encoding="utf-8", newline="")
    return {"path": rel, "draft": True, "size": size}


def discard(paper, rel=None):
    if rel is None:
        shutil.rmtree(_drafts(paper), ignore_errors=True)
        return {"discarded": "all"}
    rel, _ = resolve(paper, rel)
    _draft_file(paper, rel).unlink(missing_ok=True)
    return {"discarded": rel}


_FILE_LINE = re.compile(r"(?:error: )?(?:\./)?([\w./-]+\.(?:tex|sty|cls|bib)):(\d+): (.+)")


def parse_errors(text, log_text="", main="main.tex"):
    """[{file, line, message}] from the compiler's output and log, with the trial file named as the main file."""
    found = []

    def add(file, line, message):
        file = main if not file or Path(file).stem == CANDIDATE else file
        item = {"file": file, "line": line, "message": message.strip()[:300]}
        same = (file, line, item["message"].rstrip(". "))  # the output and the log often say the same thing twice
        if item["message"] and all((f["file"], f["line"], f["message"].rstrip(". ")) != same for f in found):
            found.append(item)

    for raw in text.splitlines():
        match = _FILE_LINE.search(raw)
        if match:
            add(match.group(1), int(match.group(2)), match.group(3))
    lines = log_text.splitlines()
    for i, raw in enumerate(lines):
        if raw.startswith("! "):
            line = None
            for nxt in lines[i + 1:i + 12]:
                hit = re.match(r"l\.(\d+)", nxt)
                if hit:
                    line = int(hit.group(1))
                    break
            add(None, line, raw[2:])
    if not found and text.strip():
        for raw in text.splitlines():
            if raw.strip():
                add(None, None, re.sub(r"^(error:|!)\s*", "", raw.strip()))
    return found[:30]


def compile_drafts(paper, compiler=None):
    """Compile the paper with its drafts. Success: a new published version. Failure: nothing changes but the errors."""
    compiler = compiler or latex.compile_tex
    root = folder(paper)
    main = main_path(paper)
    saved = drafts(paper)
    tex = saved.get(main, paper.tex())
    if "\\begin{document}" not in tex:
        return {"ok": False, "errors": [{"file": main, "line": None, "message": "The main file has no \\begin{document}."}]}
    snapshot(paper, "Before editing in the editor", by="author")  # the text it replaces can always be restored
    backups = {}
    try:
        for rel, text in saved.items():
            if rel == main:
                continue
            _, target = resolve(paper, rel)
            backups[target] = target.read_bytes() if target.exists() else None
            target.write_text(text, encoding="utf-8", newline="")
        (root / f"{CANDIDATE}.tex").write_text(tex, encoding="utf-8", newline="")
        pdf, errors = compiler(root, CANDIDATE)
        if not pdf:
            log_file = root / f"{CANDIDATE}.log"
            log_text = log_file.read_text(encoding="utf-8", errors="replace") if log_file.exists() else ""
            restore_files(backups)
            backups = {}
            return {"ok": False, "errors": parse_errors(errors or "", log_text, main) or
                    [{"file": main, "line": None, "message": "The paper did not compile."}]}
        paper.publish(tex, pdf)
        backups = {}  # the edited files are the paper now
        item = snapshot(paper, "Edited by you in the editor", by="author", note=", ".join(sorted(saved)) or "recompiled")
        review.record(paper.base, "author", "edited", f"Edited {', '.join(sorted(saved)) or 'nothing'} and compiled", version_n=item["n"])
        shutil.rmtree(_drafts(paper), ignore_errors=True)
        return {"ok": True, "version_n": item["n"], "pages": item.get("pages"), "errors": []}
    finally:
        restore_files(backups)
        paper.tidy()


def restore_files(backups):
    for target, data in backups.items():
        if data is None:
            target.unlink(missing_ok=True)
        else:
            target.write_bytes(data)


def main():
    parser = argparse.ArgumentParser(prog="python -m prove.revise.editor")
    parser.add_argument("run_dir")
    parser.add_argument("command", choices=("files", "read", "save", "discard", "compile"))
    parser.add_argument("path", nargs="?")
    parser.add_argument("--from", dest="source")
    args = parser.parse_args()
    try:
        paper = Paper(args.run_dir)
        if args.command == "files":
            out = files(paper)
        elif args.command == "read":
            out = read(paper, args.path)
        elif args.command == "save":
            if not args.source:
                parser.error("save needs --from <file>")
            out = save(paper, args.path, Path(args.source).read_text(encoding="utf-8"))
        elif args.command == "discard":
            out = discard(paper, args.path)
        else:
            out = compile_drafts(paper)
    except ReviseError as exc:
        sys.exit(f"Error: {exc}")
    print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
