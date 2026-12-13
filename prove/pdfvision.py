"""Read what a PDF's text layer garbles (equations, complex tables, scanned pages) from the rendered page,
and keep a reading only when it can be checked against the text layer.

A model transcribes the picture; code decides whether to trust it:
  equation  its letters, digits and Greek symbols must match the text layer's (both ways, 80% or more), and
            every digit must agree exactly, so a misread subscript or exponent is refused
  table     every number in the table must be in the text layer of that area, and nearly every number of
            the area must be in the table, so nothing is invented or dropped
  scanned   a page with no text layer has nothing to check against: its text is kept and marked as such
Anything refused stays as the plain text the PDF gives, and the caller says so.
Only Gemini models read images here; when none is available the plain text is kept.
"""
import re
import tempfile
import unicodedata
from collections import Counter
from pathlib import Path

from . import log, textutil
from .llm import File, LLMBusy, LLMError, get_router

MATH_FONT = re.compile(r"CMMI|CMSY|CMEX|MSAM|MSBM|Math|Symbol|STIX|txmi|txsy|pxmi|pxsy|rsfs|esint|MTMI|MTSY|LMMono", re.I)
EQUATION_NUMBER = re.compile(r"^\(\s*\d+(?:\.\d+)?[a-z]?\s*\)$")
AGREE = 0.8
MAX_IMAGES = 60  # model readings per document, so one long PDF cannot use up a day's quota
GREEK = {"α": "alpha", "β": "beta", "γ": "gamma", "δ": "delta", "ε": "epsilon", "ϵ": "epsilon", "ζ": "zeta", "η": "eta",
         "θ": "theta", "ι": "iota", "κ": "kappa", "λ": "lambda", "μ": "mu", "ν": "nu", "ξ": "xi", "π": "pi", "ρ": "rho",
         "σ": "sigma", "τ": "tau", "υ": "upsilon", "φ": "phi", "ϕ": "phi", "χ": "chi", "ψ": "psi", "ω": "omega",
         "Γ": "Gamma", "Δ": "Delta", "Θ": "Theta", "Λ": "Lambda", "Ξ": "Xi", "Π": "Pi", "Σ": "Sigma", "Φ": "Phi",
         "Ψ": "Psi", "Ω": "Omega"}
NUMBER = re.compile(r"(?<![\w.])-?\d+(?:[.,]\d+)*%?")

EQUATION_PROMPT = """This image is one displayed equation from a research paper. Transcribe it to LaTeX exactly as printed:
every symbol, subscript, superscript and operator. Leave out the equation number. Do not simplify or complete it.
Respond with JSON only: {"latex": "<the equation, without $ or equation environments>"}"""
TABLE_PROMPT = """This image is a table from a research paper. Transcribe every cell exactly as printed, row by row, including the
header rows. Copy numbers character for character; leave a cell empty when it is empty. Do not compute, round or add anything.
Respond with JSON only: {"rows": [["cell", "cell", ...], ...]}"""
PAGE_PROMPT = """This image is a scanned page of a document. Transcribe all of its text in reading order, as Markdown: headings
with #, lists with -, tables as Markdown tables, equations in $...$. Copy every number exactly. Add nothing that is not on the page.
Respond with JSON only: {"markdown": "..."}"""


class Reader:
    """Model readings for one document, with a budget. `router` is injectable for tests."""

    def __init__(self, router=None, budget=MAX_IMAGES):
        self.router, self.budget, self.used, self.refused, self.unavailable = router, budget, 0, 0, None

    def _ask(self, image_path, prompt, key):
        if self.unavailable or self.used >= self.budget:
            return None
        self.used += 1
        router = self.router or get_router()
        try:
            return router.generate("fast", [prompt, File(str(image_path))], temperature=0,
                                   parse=lambda t: (lambda d: d if isinstance(d, dict) and key in d else None)(textutil.parse_json(t)))[key]
        except LLMBusy as exc:
            self.unavailable = f"no image-reading model is free ({str(exc)[:120]})"
        except LLMError as exc:
            self.unavailable = f"no image-reading model answered ({str(exc)[:120]})"
        except (TypeError, KeyError):
            return None
        log(f"   ! page images not read: {self.unavailable}")
        return None

    def _render(self, page, clip, dpi=250):
        folder = Path(tempfile.mkdtemp(prefix="prove_vision_"))
        path = folder / "region.png"
        area = (clip or page.rect)
        inches = max(area.width, 1) * max(area.height, 1) / 72 / 72
        dpi = int(min(dpi, (25_000_000 / inches) ** 0.5))  # a crafted page size cannot demand billions of pixels
        page.get_pixmap(clip=clip, dpi=max(dpi, 20)).save(str(path))
        return path

    def equation(self, page, clip, text):
        """LaTeX for a displayed equation, or None when the reading does not match the text layer."""
        latex = self._ask(self._render(page, clip), EQUATION_PROMPT, "latex")
        if not isinstance(latex, str) or not latex.strip():
            return None
        latex = latex.strip().strip("$").strip()
        if equation_agrees(latex, text):
            return latex
        self.refused += 1
        return None

    def table(self, page, clip):
        """Rows of a table, or None when its numbers do not match the text layer of that area."""
        rows = self._ask(self._render(page, clip), TABLE_PROMPT, "rows")
        if not isinstance(rows, list) or len(rows) < 2:
            return None
        rows = [[" ".join(str(c).split()) for c in row] for row in rows if isinstance(row, list)]
        width = max(len(r) for r in rows)
        rows = [r + [""] * (width - len(r)) for r in rows]
        if width < 2 or not table_agrees(rows, page.get_text(clip=clip)):
            self.refused += 1
            return None
        return rows

    def page(self, page):
        """Markdown for a page that has no text layer. Unchecked by nature; the caller marks it."""
        text = self._ask(self._render(page, page.rect, dpi=200), PAGE_PROMPT, "markdown")
        return text.strip() if isinstance(text, str) and text.strip() else None


# --- checks ------------------------------------------------------------------------------

def _symbols_of_text(text):
    text = unicodedata.normalize("NFKC", text)
    text = re.sub(r"\(\s*\d+(?:\.\d+)?[a-z]?\s*\)\s*$", "", text.strip())  # the equation number
    out = []
    for ch in text:
        if ch in GREEK:
            out.append(GREEK[ch])
        elif ch.isalnum() and ch.isascii():
            out.append(ch)
    return out


def _symbols_of_latex(latex):
    out = []
    for token in re.findall(r"\\[A-Za-z]+|[A-Za-z0-9]", latex):
        if token.startswith("\\"):
            name = token[1:]
            plain = name.removeprefix("var")  # \varphi, \varepsilon
            if plain in GREEK.values():
                out.append(plain)
            elif name in ("mathrm", "text", "operatorname", "mathbf", "mathit", "mathcal", "mathbb", "boldsymbol"):
                continue
            elif name in ("log", "exp", "max", "min", "sin", "cos", "tan", "arg", "lim", "sup", "inf", "det", "ln"):
                out.extend(name)  # printed as letters, so the text layer has them as letters
        else:
            out.append(token)
    return out


def equation_agrees(latex, text):
    """Whether a LaTeX reading carries the same letters, digits and Greek symbols as the PDF's text for that area."""
    mine, theirs = Counter(_symbols_of_latex(latex)), Counter(_symbols_of_text(text))
    if not theirs or not mine:
        return False
    common = sum((mine & theirs).values())
    recall, precision = common / sum(theirs.values()), common / sum(mine.values())
    # digits and Greek letters come through the text layer reliably, so they must agree exactly: a misread exponent,
    # subscript or symbol changes the equation even when everything else matches
    exact = lambda c: Counter({k: v for k, v in c.items() if k.isdigit() or k in GREEK.values()})  # noqa: E731
    return recall >= AGREE and precision >= AGREE and exact(mine) == exact(theirs)


def numbers_in(text):
    return [n.rstrip("%").replace(",", "") for n in NUMBER.findall(unicodedata.normalize("NFKC", text).replace("−", "-"))]


def table_agrees(rows, area_text):
    """Every number in the reading is in the area's text, and the reading has nearly all of the area's numbers."""
    found = Counter(n.lstrip("-") for row in rows for cell in row for n in numbers_in(cell))
    there = Counter(n.lstrip("-") for n in numbers_in(area_text))
    if not found:
        return bool(rows) and not there
    invented = found - there
    missed = there - found
    return not invented and sum(missed.values()) <= max(1, sum(there.values()) // 20)


# --- finding regions ---------------------------------------------------------------------

def _line_text(line):
    return "".join(s["text"] for s in line["spans"])


def math_share(block):
    """Share of a text block's characters set in maths fonts."""
    total = math = 0
    for line in block.get("lines", []):
        for span in line["spans"]:
            n = len(span["text"].strip())
            total += n
            if MATH_FONT.search(span.get("font", "")):
                math += n
    return math / total if total else 0.0


def equation_blocks(page, blocks=None):
    """[(rect, text)] of displayed equations: short blocks set mostly in maths fonts, with the equation number
    beside them joined in."""
    import pymupdf

    blocks = blocks if blocks is not None else page.get_text("dict")["blocks"]
    found = []
    for block in blocks:
        if block.get("type") != 0:
            continue
        text = " ".join(_line_text(l) for l in block.get("lines", []))
        words = len(text.split())
        if not words or words > 60 or EQUATION_NUMBER.match(text.strip()):
            continue
        if math_share(block) >= 0.35 or (re.search(r"[=≤≥≈∑∏∫]", text) and re.search(r"\(\d+\)\s*$", text) and words <= 30):
            found.append([pymupdf.Rect(block["bbox"]), text])
    for block in blocks:  # an equation number set as its own block, level with an equation
        text = " ".join(_line_text(l) for l in block.get("lines", [])).strip() if block.get("type") == 0 else ""
        if EQUATION_NUMBER.match(text):
            box = pymupdf.Rect(block["bbox"])
            for item in found:
                if abs((item[0].y0 + item[0].y1) / 2 - (box.y0 + box.y1) / 2) < max(6, item[0].height / 2):
                    item[0] |= box
                    item[1] += " " + text
                    break
    # a sum with limits, a fraction or a matrix is often several blocks: join pieces that touch
    merged = True
    while merged:
        merged = False
        for i in range(len(found)):
            for j in range(i + 1, len(found)):
                a, b = found[i][0], found[j][0]
                if pymupdf.Rect(a.x0 - 4, a.y0 - 6, a.x1 + 4, a.y1 + 6).intersects(b):
                    ordered = sorted([found[i], found[j]], key=lambda item: (item[0].y0, item[0].x0))
                    found[i] = [a | b, " ".join(t for _, t in ordered)]
                    del found[j]
                    merged = True
                    break
            if merged:
                break
    # the rest of a line that starts as maths ("E = {" then the cases, written partly in words) sits right beside it
    for item in found:
        for block in blocks:
            if block.get("type") != 0:
                continue
            box = pymupdf.Rect(block["bbox"])
            if box in item[0] or box.intersects(item[0]) and box.width < 2:
                continue
            text = " ".join(_line_text(l) for l in block.get("lines", []))
            overlap = min(box.y1, item[0].y1) - max(box.y0, item[0].y0)
            middle = page.rect.width / 2
            same_column = (item[0].x0 < middle) == (box.x0 < middle) or item[0].x0 >= middle - 40 and item[0].x1 <= middle + 40
            if item[0].x1 - 2 <= box.x0 <= item[0].x1 + 12 and overlap >= 0.5 * min(box.height, item[0].height) \
                    and same_column and len(text.split()) <= 40:
                item[0] |= box
                item[1] += " " + text
    return [(rect, text) for rect, text in found if len(text.split()) >= 2 or re.search(r"[=<>≤≥]", text)]


def table_area(page, caption_box, blocks):
    """The area a table caption belongs to: below it (most venues) or above it, in the same column, up to the next
    paragraph of prose."""
    import pymupdf

    width = page.rect.width
    left, right = caption_box.x1 < width * 0.55, caption_box.x0 > width * 0.45
    x0, x1 = (30, width / 2 - 4) if left and not right else (width / 2 + 4, width - 30) if right and not left else (30, width - 30)
    prose = []
    for b in blocks:
        if b.get("type") != 0:
            continue
        box = pymupdf.Rect(b["bbox"])
        text = " ".join(_line_text(l) for l in b.get("lines", []))
        if box.x0 < x1 and box.x1 > x0 and len(text.split()) > 25 and re.search(r"[a-z]{4,} [a-z]{3,} [a-z]{3,}", text):
            prose.append(box)
    below = [p.y0 for p in prose if p.y0 >= caption_box.y1 + 2]
    area = pymupdf.Rect(x0, caption_box.y1 + 1, x1, min(below) - 1 if below else page.rect.height - 30)
    if area.height >= 25 and numbers_in(page.get_text(clip=area)):
        return area
    above = [p.y1 for p in prose if p.y1 <= caption_box.y0 - 2]
    area = pymupdf.Rect(x0, max(above) + 1 if above else 30, x1, caption_box.y0 - 1)
    return area if area.height >= 25 else None


def scanned(page):
    """A page with images and almost no text layer."""
    return len(page.get_text("text").strip()) < 30 and bool(page.get_images())


def to_markdown_table(rows):
    clean = [[c.replace("|", "\\|") for c in row] for row in rows]
    lines = ["| " + " | ".join(clean[0]) + " |", "|" + "---|" * len(clean[0])]
    lines += ["| " + " | ".join(r) + " |" for r in clean[1:]]
    return "\n".join(lines)


def describe(reader):
    """One note for the user about what was read from images, or None."""
    parts = []
    if reader.used:
        parts.append(f"{reader.used} equation(s), table(s) or page(s) were read from the page image")
    if reader.refused:
        parts.append(f"{reader.refused} reading(s) did not match the PDF's own text and were left as plain text")
    if reader.unavailable:
        parts.append(f"some were left as plain text because {reader.unavailable}")
    return ("; ".join(parts) + ".") if parts else None


__all__ = ["Reader", "equation_agrees", "table_agrees", "equation_blocks", "table_area", "scanned", "to_markdown_table",
           "describe", "math_share", "numbers_in"]
