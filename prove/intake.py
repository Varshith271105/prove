"""Any document as notes: Word, PDF, PowerPoint, text, data files and images.

  python -m prove.intake <file> --out <folder> [--no-vision]

Prints JSON on the last line: {"kind", "text", "images": [{"file", "caption"}], "data": bool, "notes": [...]}.
`text` is Markdown, headed with the file's name, so every fact in the notes can be traced to the file it came from.

What each kind gives:
  .docx         text with headings and lists, tables as Markdown tables, equations as $...$ (exact), pictures
  .pdf          text in reading order without running headers, tables, equations read from the page image when
                the text layer garbles them (kept only when they match it; see pdfvision.py), pictures and drawn
                figures with their captions, scanned pages read from the image and marked as such
  .pptx         each slide's title and bullets, tables, the numbers behind charts, speaker notes, pictures
  .md .txt .tex as written (line endings made uniform); pictures a Markdown file only links to are named in the notes
  .csv .tsv .xlsx .json .parquet   data files: analysed by code (analysis.py), never pasted as text
  .png .jpg .jpeg                  figures
Nothing is rewritten or summarised: the notes are the author's own material, and the fact checks treat them so.
"""
import argparse
import json
import re
import shutil
import sys
import tempfile
import zipfile
from html.parser import HTMLParser
from pathlib import Path

from .analysis import SUFFIXES as DATA_SUFFIXES

TEXT_SUFFIXES = (".md", ".txt", ".tex", ".markdown")
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg")
DOC_SUFFIXES = (".docx", ".pdf", ".pptx")
SUFFIXES = TEXT_SUFFIXES + DATA_SUFFIXES + IMAGE_SUFFIXES + DOC_SUFFIXES
OLD_FORMATS = {".doc": ".docx", ".ppt": ".pptx", ".xls": ".xlsx", ".rtf": ".docx", ".odt": ".docx", ".odp": ".pptx"}
MAX_BYTES = 60 * 1024 * 1024
MAX_UNZIPPED = 300 * 1024 * 1024
MAX_IMAGES = 40
MIN_SIDE = 150  # pixels: smaller pictures are logos, icons and bullets
MIN_BYTES = 512  # a simple chart compresses to a few KB, so size on screen decides, not file size


class IntakeError(Exception):
    """A file that cannot be read, with a reason the author can act on."""


def _check(path):
    suffix = path.suffix.lower()
    if suffix in OLD_FORMATS:
        raise IntakeError(f"{path.name}: this older format cannot be read. Save it as {OLD_FORMATS[suffix]} and add it again.")
    if suffix not in SUFFIXES:
        raise IntakeError(f"{path.name}: Prove reads Word (.docx), PDF, PowerPoint (.pptx), text, data files and images.")
    if path.stat().st_size > MAX_BYTES:
        raise IntakeError(f"{path.name} is larger than 60 MB.")
    if suffix in (".docx", ".pptx"):
        try:
            with zipfile.ZipFile(path) as zf:
                if sum(i.file_size for i in zf.infolist()) > MAX_UNZIPPED:
                    raise IntakeError(f"{path.name} unpacks to more than 300 MB.")
        except zipfile.BadZipFile:
            raise IntakeError(f"{path.name} is damaged or is not really a {suffix} file.") from None


def read_text_file(path):
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "utf-16") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else ("utf-8-sig", "cp1252"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


MARKDOWN_IMAGE = re.compile(r"!\[[^\]]*\]\(\s*<?([^)\s>]+)>?(?:\s+[\"'][^)]*)?\)")


def from_text_file(path, notes):
    """A Markdown, plain-text or LaTeX file as written. A file that is really binary (a renamed PDF or Word file) is refused
    with a reason, and pictures a Markdown file links to are listed so the author can add them as figures."""
    raw = path.read_bytes()
    if b"\x00" in raw[:8192] and raw[:2] not in (b"\xff\xfe", b"\xfe\xff"):
        raise IntakeError(f"{path.name} is not a text file. If it is a Word or PDF document, give it its real extension.")
    text = read_text_file(path).replace("\r\n", "\n").replace("\r", "\n")
    if path.suffix.lower() in (".md", ".markdown"):
        linked = []
        for target in MARKDOWN_IMAGE.findall(text):
            name = target.split("?")[0].rstrip("/").rsplit("/", 1)[-1]
            if not target.startswith("data:") and name and name not in linked:
                linked.append(name)
        if linked:
            notes.append(f"{path.name} links to {len(linked)} picture(s) ({', '.join(linked[:5])}{', ...' if len(linked) > 5 else ''}); "
                         "add the picture files too so they become figures.")
    return text


def _keep_image(data, out_dir, name):
    """Save a picture if it is big enough to be a figure. Returns the file name or None."""
    import pymupdf

    if len(data) < MIN_BYTES:
        return None
    try:
        pix = pymupdf.Pixmap(data)
    except Exception:  # noqa: BLE001 - a format pymupdf cannot open (EMF, WMF) is reported by the caller
        return None
    if min(pix.width, pix.height) < MIN_SIDE:
        return None
    if pix.alpha or pix.colorspace is None or pix.colorspace.n not in (1, 3):
        pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
        if pix.alpha:
            pix = pymupdf.Pixmap(pix, 0)
    target = out_dir / f"{name}.png"
    pix.save(str(target))
    return target.name


# --- Word ---------------------------------------------------------------------------------

def from_docx(path, out_dir, notes):
    from . import sandbox

    work = Path(tempfile.mkdtemp(prefix="prove_docx_"))
    shutil.copy(path, work / "upload.docx")
    try:  # pandoc in the sandbox: a document linking to a file or address elsewhere cannot make it read or fetch one
        # pandoc's own Markdown, so a picture with a caption stays ![caption](file) instead of an HTML figure
        result = sandbox.pandoc(["upload.docx", "-t", WORD_MARKDOWN, "--wrap=none", "--extract-media=media"], work)
    except sandbox.SandboxError as error:
        shutil.rmtree(work, ignore_errors=True)
        raise IntakeError(f"{path.name}: {error}") from error
    if result.returncode:
        shutil.rmtree(work, ignore_errors=True)
        raise IntakeError(f"{path.name}: Word could not read it ({result.stderr[-200:].strip()})")
    text = result.stdout.replace("\r\n", "\n")
    media = (work / "media").resolve()
    images, skipped = [], 0

    def picture(match):
        nonlocal skipped
        alt, target = match.group(1), match.group(2)
        source = (work / target).resolve()
        try:  # only pictures stored inside the document, never a file it merely names
            source.relative_to(media)
        except ValueError:
            return f"[Picture: {alt}]" if alt else ""
        if len(images) >= MAX_IMAGES or not source.exists():
            return f"[Picture: {alt}]" if alt else ""
        kept = _keep_image(source.read_bytes(), out_dir, f"{path.stem}_image{len(images) + 1}")
        if not kept:
            skipped += source.suffix.lower() in (".emf", ".wmf")
            return f"[Picture: {alt}]" if alt else ""
        images.append({"file": kept, "caption": alt.strip()})
        return f"[Figure: {kept}{' - ' + alt.strip() if alt.strip() else ''}]"

    text = _html_blocks(text)
    text = re.sub(r"!\[([^\]]*)\]\(([^)]+?)(?:\s+\"[^\"]*\")?\)(?:\{[^}]*\})?", picture, text)
    text = re.sub(r"</?(?:div|span|p|br|col|colgroup|img)\b[^>]*>", "", text)
    text = _unescape(text)
    title = _docx_title(path)
    if title and title not in text[:400]:
        text = f"# {title}\n\n{text}"
    if skipped:
        notes.append(f"{path.name}: {skipped} drawing(s) in Windows metafile format could not be kept; save them as PNG and add them as figures.")
    shutil.rmtree(work, ignore_errors=True)
    return text, images


WORD_MARKDOWN = ("markdown-native_divs-native_spans-fenced_divs-bracketed_spans-header_attributes-link_attributes"
                 "-raw_attribute-grid_tables-multiline_tables-simple_tables-smart-escaped_line_breaks-raw_tex-footnotes"
                 "-citations+pipe_tables")


class _Table(HTMLParser):
    """Rows of an HTML table; a merged cell is repeated across the cells it spans, so no number loses its row."""

    def __init__(self):
        super().__init__()
        self.rows, self.cell, self.span = [], None, 1

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.rows.append([])
        elif tag in ("td", "th"):
            self.cell, self.span = [], int(dict(attrs).get("colspan") or 1)

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self.cell is not None and self.rows:
            self.rows[-1] += [" ".join("".join(self.cell).split())] * max(1, min(self.span, 20))
            self.cell = None

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)


def _html_blocks(text):
    """The two things pandoc writes as HTML because Markdown cannot hold them: a figure with its caption, and a
    table with merged cells."""
    from .pdfvision import to_markdown_table

    def figure(match):
        block = match.group(0)
        src = re.search(r'src="([^"]+)"', block)
        caption = re.search(r"<figcaption>(.*?)</figcaption>", block, re.S)
        words = " ".join(re.sub(r"<[^>]+>", " ", caption.group(1)).split()) if caption else ""
        return f"![{words}]({src.group(1)})" if src else (words or "")

    def table(match):
        parser = _Table()
        parser.feed(match.group(0))
        rows = [r for r in parser.rows if any(c for c in r)]
        if not rows:
            return ""
        width = max(len(r) for r in rows)
        caption = re.search(r"<caption>(.*?)</caption>", match.group(0), re.S)
        lead = (" ".join(re.sub(r"<[^>]+>", " ", caption.group(1)).split()) + "\n\n") if caption else ""
        return "\n" + lead + to_markdown_table([r + [""] * (width - len(r)) for r in rows]) + "\n"

    text = re.sub(r"<figure\b.*?</figure>", figure, text, flags=re.S)
    text = re.sub(r"<table\b.*?</table>", table, text, flags=re.S)
    # a picture with a size and no caption
    return re.sub(r'<img\b[^>]*\bsrc="([^"]+)"[^>]*?(?:\balt="([^"]*)")?[^>]*>', lambda m: f"![{m.group(2) or ''}]({m.group(1)})", text)


def _unescape(text):
    """Markdown escapes ([1] becomes \\[1\\]) make notes harder to read; maths between $ is left alone."""
    pieces = re.split(r"(\$\$.*?\$\$|\$[^$\n]+\$)", text, flags=re.S)
    return "".join(p if p.startswith("$") else re.sub(r"\\([\[\]()*_#<>`'\"|.!-])", r"\1", p) for p in pieces)


def _docx_title(path):
    """The Title paragraph, which pandoc keeps out of the body."""
    try:
        from docx import Document

        for para in Document(str(path)).paragraphs[:8]:
            if para.style is not None and para.style.name in ("Title", "Subtitle") and para.text.strip():
                return " ".join(para.text.split())
    except Exception:  # noqa: BLE001 - the title is a convenience
        return None
    return None


# --- PowerPoint ----------------------------------------------------------------------------

def _chart_table(chart):
    """The numbers behind a chart, as a Markdown table: what the slide shows, so the paper can state it."""
    from .pdfvision import to_markdown_table

    try:
        plot = chart.plots[0]
        categories = [str(c) for c in plot.categories]
        series = [(s.name or f"Series {i + 1}", list(s.values)) for p in chart.plots for i, s in enumerate(p.series)]
    except Exception:  # noqa: BLE001 - a chart type python-pptx cannot read
        return None
    if not series or not categories:
        return None
    rows = [[""] + [name for name, _ in series]]
    for i, category in enumerate(categories):
        rows.append([category] + ["" if i >= len(values) or values[i] is None else f"{values[i]:g}" for _, values in series])
    title = ""
    try:
        if chart.has_title and chart.chart_title.has_text_frame:
            title = chart.chart_title.text_frame.text.strip()
    except Exception:  # noqa: BLE001
        pass
    return f"Chart{': ' + title if title else ''} (the numbers behind it)\n\n" + to_markdown_table(rows)


def _shapes(shapes):
    for shape in shapes:
        if shape.shape_type == 6:  # a group
            yield from _shapes(shape.shapes)
        else:
            yield shape


def from_pptx(path, out_dir, notes):
    from pptx import Presentation

    from .pdfvision import to_markdown_table

    deck = Presentation(str(path))
    parts, images = [], []
    for number, slide in enumerate(deck.slides, 1):
        title = ""
        if slide.shapes.title is not None and slide.shapes.title.has_text_frame:
            title = " ".join(slide.shapes.title.text_frame.text.split())
        parts.append(f"### Slide {number}" + (f": {title}" if title else ""))
        ordered = sorted(_shapes(slide.shapes), key=lambda s: ((s.top or 0) // 20, s.left or 0))
        for shape in ordered:
            if slide.shapes.title is not None and shape.shape_id == slide.shapes.title.shape_id:
                continue
            if getattr(shape, "has_text_frame", False) and shape.has_text_frame:
                for para in shape.text_frame.paragraphs:
                    line = " ".join("".join(r.text for r in para.runs).split())
                    if line:
                        parts.append("  " * para.level + ("- " if para.level or len(shape.text_frame.paragraphs) > 1 else "") + line)
            if getattr(shape, "has_table", False) and shape.has_table:
                rows = [[" ".join(cell.text.split()) for cell in row.cells] for row in shape.table.rows]
                if rows and len(rows[0]) >= 2:
                    parts.append("\n" + to_markdown_table(rows) + "\n")
            if getattr(shape, "has_chart", False) and shape.has_chart:
                table = _chart_table(shape.chart)
                if table:
                    parts.append("\n" + table + "\n")
            if shape.shape_type == 13 and len(images) < MAX_IMAGES:  # a picture
                try:
                    blob = shape.image.blob
                except Exception:  # noqa: BLE001 - a linked picture that is not in the file
                    continue
                kept = _keep_image(blob, out_dir, f"{path.stem}_slide{number}_{len(images) + 1}")
                if kept:
                    alt = shape._element.xpath("./p:nvPicPr/p:cNvPr/@descr")
                    caption = (alt[0] if alt else "") or title
                    images.append({"file": kept, "caption": " ".join(caption.split())})
                    parts.append(f"[Figure: {kept}{' - ' + caption if caption else ''}]")
        if slide.has_notes_slide:
            spoken = " ".join(slide.notes_slide.notes_text_frame.text.split()) if slide.notes_slide.notes_text_frame else ""
            if spoken:
                parts.append(f"Speaker notes: {spoken}")
        parts.append("")
    return "\n".join(parts).strip(), images


# --- PDF -----------------------------------------------------------------------------------

def from_pdf(path, out_dir, notes, reader):
    import pymupdf

    from .importer import _figure_above, _repeated_lines
    from .pdfvision import equation_blocks, scanned, table_area, to_markdown_table

    parts, images = [], []
    marked_scans = 0
    with pymupdf.open(path) as doc:
        if doc.needs_pass:
            raise IntakeError(f"{path.name} is password-protected. Save a copy without the password and add that.")
        repeated = _repeated_lines(doc) if len(doc) >= 3 else {"#"}
        for number, page in enumerate(doc, 1):
            if scanned(page):
                text = reader.page(page) if reader else None
                if text:
                    marked_scans += 1
                    parts.append(f"[Page {number} was a scanned image; this text was read from it. Check every number.]\n\n{text}")
                else:
                    parts.append(f"[Page {number} is a scanned image and could not be read.]")
                continue
            blocks = page.get_text("dict")["blocks"]
            items = []  # (y, x, markdown)
            tables = []
            try:
                for found in page.find_tables().tables:
                    rows = [[" ".join((c or "").split()) for c in row] for row in found.extract()]
                    if len(rows) >= 2 and len(rows[0]) >= 2:
                        tables.append(pymupdf.Rect(found.bbox))
                        items.append((found.bbox[1], found.bbox[0], to_markdown_table(rows)))
            except Exception:  # noqa: BLE001 - table finding is a best effort; the text still comes through
                pass
            equations = equation_blocks(page, blocks)
            for rect, text in equations:
                latex = reader.equation(page, rect, text) if reader else None
                items.append((rect.y0, rect.x0, f"$${latex}$$" if latex else f"Equation (as printed, symbols may be garbled): {' '.join(text.split())}"))
            for block in blocks:
                box = pymupdf.Rect(block["bbox"])
                if block.get("type") == 1:
                    if len(images) < MAX_IMAGES:
                        kept = None
                        try:
                            kept = _keep_image(block["image"], out_dir, f"{path.stem}_p{number}_{len(images) + 1}")
                        except Exception:  # noqa: BLE001
                            kept = None
                        if kept:
                            images.append({"file": kept, "caption": ""})
                            items.append((box.y0, box.x0, f"[Figure: {kept}]"))
                    continue
                if any(box.intersects(t) for t in tables) or any(box.intersects(r) for r, _ in equations):
                    continue
                lines = [" ".join("".join(s["text"] for s in l["spans"]).split()) for l in block.get("lines", [])]
                lines = [l for l in lines if l and re.sub(r"\d+", "#", l) not in repeated]
                if not lines:
                    continue
                text = re.sub(r"(\w)- (\w)", r"\1\2", " ".join(lines))
                figure = re.match(r"^(Figure|Fig\.)\s*(\d+)\s*[:.]", text)
                if figure and not any(i["caption"] == text for i in images) and len(images) < MAX_IMAGES:
                    picture = _figure_above(page, box, blocks, out_dir, f"{path.stem}_fig{figure.group(2)}_p{number}")
                    if picture:
                        images.append({"file": picture, "caption": text})
                        items.append((box.y0, box.x0, f"[Figure: {picture} - {text}]"))
                        continue
                table_caption = re.match(r"^Table\s*(\d+)\s*[:.]", text)
                near = any(min(abs(t.y0 - box.y1), abs(box.y0 - t.y1)) < 60 for t in tables)
                if table_caption and reader and not near:
                    area = table_area(page, box, blocks)
                    rows = reader.table(page, area) if area else None
                    if rows:
                        tables.append(area)
                        items.append((box.y0, box.x0, text + "\n\n" + to_markdown_table(rows)))
                        continue
                items.append((box.y0, box.x0, text))
            # reading order: by column, then down the page
            middle = page.rect.width / 2
            two_columns = sum(1 for y, x, t in items if x > middle - 10 and len(t) > 80) >= 3
            items.sort(key=lambda i: ((i[1] > middle - 10) if two_columns else 0, i[0], i[1]))
            parts.append("\n\n".join(text for _, _, text in items))
    if marked_scans:
        notes.append(f"{path.name}: {marked_scans} scanned page(s) were read from the image; there is no text to check them "
                     "against, so check their numbers.")
    return "\n\n".join(p for p in parts if p.strip()), images


# --- one file ------------------------------------------------------------------------------

def read(path, out_dir, use_vision=True, reader=None):
    path, out_dir = Path(path), Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    _check(path)
    suffix = path.suffix.lower()
    notes = []
    if suffix in DATA_SUFFIXES:
        return {"kind": "data", "text": "", "images": [], "data": True, "notes": []}
    if suffix in IMAGE_SUFFIXES:
        target = out_dir / path.name
        shutil.copy(path, target)
        return {"kind": "image", "text": "", "images": [{"file": target.name, "caption": ""}], "data": False, "notes": []}
    if suffix in TEXT_SUFFIXES:
        text, images, kind = from_text_file(path, notes), [], "text"
    elif suffix == ".docx":
        text, images, kind = *from_docx(path, out_dir, notes), "word"
    elif suffix == ".pptx":
        text, images, kind = *from_pptx(path, out_dir, notes), "slides"
    else:
        from .pdfvision import Reader, describe

        reader = reader if reader is not None else (Reader() if use_vision else None)
        text, images, kind = *from_pdf(path, out_dir, notes, reader), "pdf"
        said = describe(reader) if reader else None
        if said:
            notes.append(f"{path.name}: {said}")
    text = text.strip()
    if not text and not images:
        raise IntakeError(f"{path.name} has no text or pictures that could be read.")
    if images and len(images) >= MAX_IMAGES:
        notes.append(f"{path.name}: only the first {MAX_IMAGES} pictures were kept.")
    return {"kind": kind, "text": f"## From {path.name}\n\n{text}\n" if text else "", "images": images, "data": False, "notes": notes}


def main():
    parser = argparse.ArgumentParser(prog="python -m prove.intake")
    parser.add_argument("file")
    parser.add_argument("--out", required=True)
    parser.add_argument("--no-vision", action="store_true", help="never send page images to a model")
    parser.add_argument("--name", help="the file's original name, for the notes")
    args = parser.parse_args()
    path = Path(args.file)
    if args.name and args.name != path.name:
        named = Path(args.out) / "_named" / Path(args.name).name
        named.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(path, named)
        path = named
    try:
        result = read(path, args.out, use_vision=not args.no_vision)
    except IntakeError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 - a broken file must give a message, not a stack trace
        print(f"{path.name} could not be read: {type(exc).__name__}: {str(exc)[:200]}", file=sys.stderr)
        return 2
    finally:
        shutil.rmtree(Path(args.out) / "_named", ignore_errors=True)
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
