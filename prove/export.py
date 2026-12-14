"""Helpers the web server calls: page images, LaTeX zip, template upload, email.

  python -m prove.export pages <run_dir>
  python -m prove.export zip <run_dir>
  python -m prove.export unpack <template.zip> <target_dir>
  python -m prove.export notify <email> <run_dir>
  python -m prove.export figures <run_dir>
  python -m prove.export figure-edit <run_dir> <figure_id> <base64 json {"changes": {}, "caption": ""}>
  python -m prove.export figure-undo <run_dir> <figure_id>
"""
import base64
import json
import sys
import os
import zipfile
from pathlib import Path

from .notify import send_notification_email

SOURCES = (".tex", ".bib", ".sty", ".bst", ".cls", ".png", ".jpg", ".jpeg", ".pdf")
MAX_UNPACKED = 50 * 1024 * 1024


def pages(run_dir, dpi=110):
    """One PNG per page in <run>/pages, redone only when the PDF changes."""
    import pymupdf

    run_dir = Path(run_dir)
    pdf, folder = run_dir / "final_paper.pdf", run_dir / "pages"
    folder.mkdir(exist_ok=True)
    with pymupdf.open(pdf) as document:
        images = [folder / f"page-{i + 1}.png" for i in range(document.page_count)]
        if not all(p.exists() and p.stat().st_mtime >= pdf.stat().st_mtime for p in images):
            for page, image in zip(document, images):
                # written aside then swapped in, so a reader or a second renderer never sees a missing or half page
                part = image.with_name(f"{image.stem}.{os.getpid()}.part")
                part.write_bytes(page.get_pixmap(dpi=dpi).tobytes("png"))
                try:
                    os.replace(part, image)
                except PermissionError:  # Windows: the page is open elsewhere; whoever holds it has a whole one
                    part.unlink(missing_ok=True)
            for old in set(folder.glob("page-*.png")) - set(images):
                old.unlink(missing_ok=True)
    return len(images)


def latex_zip(run_dir):
    run_dir = Path(run_dir)
    work, target = run_dir / "latex_writeup", run_dir / "latex.zip"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(work.rglob("*")):
            relative = path.relative_to(work)
            if path.suffix.lower() in SOURCES and "pdf_screenshots" not in relative.parts:
                archive.write(path, relative)
        if (run_dir / "final_paper.tex").exists():
            archive.write(run_dir / "final_paper.tex", "final_paper.tex")
    return target


def unpack(archive_path, target):
    """Flat extraction: no folders or paths from the archive are trusted."""
    target = Path(target)
    target.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(archive_path) as archive:
            items = [i for i in archive.infolist() if not i.is_dir()]
            if sum(i.file_size for i in items) > MAX_UNPACKED:
                raise ValueError("The template zip is too large once unpacked.")
            for item in items:
                name = Path(item.filename.replace("\\", "/")).name
                if name and name not in (".", ".."):
                    (target / name).write_bytes(archive.read(item))
    except zipfile.BadZipFile:
        raise ValueError("That file is not a zip archive.") from None
    missing = [f for f in ("template.tex", "guidelines.md") if not (target / f).exists()]
    if missing:
        raise ValueError(f"The template zip also needs {' and '.join(missing)}.")


def main(argv=None):
    command, *args = sys.argv[1:] if argv is None else argv
    if command == "pages":
        print(pages(args[0]))
    elif command == "zip":
        print(latex_zip(args[0]))
    elif command == "unpack":
        unpack(args[0], args[1])
    elif command == "notify":
        run_dir = Path(args[1])
        try:
            fast = "--fast" in (json.loads((run_dir / "job.json").read_text(encoding="utf-8")).get("args") or [])
        except (OSError, ValueError):
            fast = False
        _, message = send_notification_email(
            args[0], run_dir.name, [run_dir / "final_paper.pdf", run_dir / "final_paper.tex"], fast=fast)
        print(message)
    elif command in ("figures", "figure-edit", "figure-undo"):
        from . import figure_edit
        try:
            if command == "figures":
                result = figure_edit.listing(args[0])
            elif command == "figure-undo":
                result = figure_edit.undo(args[0], args[1])
            else:
                body = json.loads(base64.b64decode(args[2]).decode("utf-8"))
                result = figure_edit.apply(args[0], args[1], body.get("changes"), body.get("caption"))
        except figure_edit.EditError as exc:
            sys.exit(f"Error: {exc}")
        print(json.dumps(result))
    else:
        sys.exit(f"unknown command {command}")


if __name__ == "__main__":
    main()
