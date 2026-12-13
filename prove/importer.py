"""Importing a paper you already have: LaTeX (a .tex file or a .zip of the project), Word (.docx), PDF, Markdown (.md) or
plain text (.txt).

No model is used and nothing is rewritten: the words, numbers, equations, tables, figures and references come
across as written. The result is a new paper that Prove can measure, revise and move to any venue. What could not be
carried across exactly is listed in imported.json and shown with the paper.

  python -m prove.importer <file> [--no-lookup]
"""
import argparse
import json
import re
import secrets
import shutil
import sys
import time
import zipfile
from pathlib import Path

from . import ROOT, latex, log

OUTPUTS = ROOT / "outputs"
SUFFIXES = (".tex", ".zip", ".docx", ".pdf", ".md", ".markdown", ".txt")
KINDS = {".zip": "latex", ".tex": "latex", ".docx": "word", ".pdf": "pdf", ".md": "markdown", ".markdown": "markdown", ".txt": "text"}
# Markdown read as Markdown, with raw TeX, raw HTML and raw blocks off: what the author wrote is text, never LaTeX commands
MARKDOWN_FORMAT = "markdown-raw_tex-raw_html-raw_attribute"
MAX_BYTES = 60 * 1024 * 1024
MAX_UNZIPPED = 300 * 1024 * 1024
MAX_ZIP_FILES = 2000
IMAGE_SUFFIXES = (".pdf", ".png", ".jpg", ".jpeg", ".eps")
SAME_TITLE = 0.9
REFERENCES_HEADING = re.compile(r"^(?:\d+\.?\s*)?(references|bibliography|works cited|literature cited|reference list)\s*$", re.I)
UNICODE = {  # characters the default LaTeX fonts lack, written the LaTeX way
    "²": "$^{2}$", "³": "$^{3}$", "¹": "$^{1}$", "±": "$\\pm$", "×": "$\\times$", "÷": "$\\div$", "≤": "$\\leq$", "≥": "$\\geq$",
    "≈": "$\\approx$", "≠": "$\\neq$", "→": "$\\rightarrow$", "←": "$\\leftarrow$", "∞": "$\\infty$", "∑": "$\\sum$",
    "√": "$\\surd$", "∈": "$\\in$", "∆": "$\\Delta$", "°": "$^{\\circ}$", "µ": "$\\mu$", "·": "$\\cdot$", "−": "$-$",
    "α": "$\\alpha$", "β": "$\\beta$", "γ": "$\\gamma$", "δ": "$\\delta$", "ε": "$\\epsilon$", "η": "$\\eta$", "θ": "$\\theta$",
    "κ": "$\\kappa$", "λ": "$\\lambda$", "μ": "$\\mu$", "π": "$\\pi$", "ρ": "$\\rho$", "σ": "$\\sigma$", "τ": "$\\tau$",
    "φ": "$\\phi$", "χ": "$\\chi$", "ψ": "$\\psi$", "ω": "$\\omega$", "Δ": "$\\Delta$", "Σ": "$\\Sigma$", "Ω": "$\\Omega$",
    "“": "``", "”": "''", "‘": "`", "’": "'", "–": "--", "—": "---", "…": "\\ldots{}", "\u00a0": "~", "\ufb01": "fi", "\ufb02": "fl",
}


class ImportError_(Exception):
    pass


# --- shared text helpers --------------------------------------------------------------

def escape(text):
    """Plain text as LaTeX."""
    text = re.sub(r"([\\{}])", r"\\\1", text).replace("\\\\", "\\textbackslash{}")
    text = re.sub(r"([#$%&_])", r"\\\1", text)
    text = text.replace("^", "\\^{}").replace("~", "\\~{}")
    return unicode_to_latex(text)


def unicode_to_latex(text):
    return "".join(UNICODE.get(ch, ch) for ch in text)


def strip_numbering(title):
    """'2.1 Participants' -> 'Participants'; LaTeX numbers sections itself."""
    return re.sub(r"^\s*(?:(?:\d+|[IVXLC]+|[A-H])(?:\.\d+)*\.?|\d+(?:\.\d+)*)\s+(?=\S)", "", title).strip()


def plain_text(tex):
    tex = re.sub(r"\\[a-zA-Z]+\*?(?:\[[^\]]*\])?", " ", tex)
    return " ".join(re.sub(r"[{}$\\]", " ", tex).split())


# --- references ----------------------------------------------------------------------

def split_reference(raw):
    """{authors, year, title, rest} from one reference as written, in the common styles (IEEE, APA, ACM/plain).
    A part that cannot be found is left out; nothing is guessed."""
    raw = " ".join(raw.split())
    year = re.search(r"\b(1[89]\d\d|20\d\d)[a-z]?\b", raw)
    out = {"year": year.group(1) if year else ""}
    quoted = re.search(r"[\"“](.+?)[,.]?[\"”]", raw)
    apa = re.match(r"(.+?)\s*\((1[89]\d\d|20\d\d)[a-z]?(?:, [^)]*)?\)\.?\s*(.+?[.?!])\s+(.*)", raw)
    if quoted:
        out.update(authors=raw[:quoted.start()].strip(" ,."), title=quoted.group(1).strip(" ,."), rest=raw[quoted.end():].strip(" ,."))
    elif apa:
        out.update(authors=apa.group(1).strip(" ,."), title=apa.group(3).strip(" ."), rest=apa.group(4).strip())
    else:
        # Authors. Title. Venue, year.  The authors end at the first ". " not after an initial
        parts = re.split(r"(?<![A-Z])(?<!\b[A-Z][a-z])\.\s+(?=[A-Z0-9])", raw, maxsplit=2)
        if len(parts) == 3 and len(parts[1].split()) >= 3:
            out.update(authors=parts[0].strip(" ,."), title=parts[1].strip(" ."), rest=parts[2].strip())
    return out


def surnames(authors):
    """First-author surname and all surnames, for matching author-year citations."""
    names = re.split(r",\s*(?:and\s+|&\s*)?|\s+and\s+|\s*&\s*", authors or "")
    found = []
    for name in names:
        words = [w for w in re.findall(r"[A-Z][a-zA-Z'\-]+", name) if len(w) > 1 and not re.fullmatch(r"[A-Z]\.?", w)]
        if words:
            found.append(words[-1] if not re.search(r",", name) else words[0])
    return found


def bib_authors(authors):
    """'A. Smith, B. Lee, and C. Wong' or 'Smith, A., & Lee, B.' -> 'A. Smith and B. Lee and C. Wong' (BibTeX splits on 'and')."""
    pieces = [p.strip(" .") for p in re.split(r",\s*(?:and\s+|&\s*)?|\s+and\s+|\s*&\s*", authors) if p.strip(" .")]
    initials = lambda p: bool(re.fullmatch(r"(?:[A-Z]\.?[\s-]*)+", p + "."))  # noqa: E731
    names, i = [], 0
    while i < len(pieces):
        if i + 1 < len(pieces) and initials(pieces[i + 1]) and not initials(pieces[i]):
            names.append(f"{pieces[i]}, {pieces[i + 1]}.")
            i += 2
        else:
            names.append(pieces[i] if pieces[i] != "others" else "others")
            i += 1
    return " and ".join(re.sub(r"\bet al$", "others", n) for n in names)


def bib_field(value):
    return value.replace("{", "").replace("}", "")


def reference_entry(key, raw, scholar=None):
    """A BibTeX entry for one reference as written. With `scholar`, a published record with the same title
    (and year) replaces it; otherwise the text is kept exactly, so the reference list says what the author wrote."""
    from .agents.literature import to_bibtex, to_record
    from .scholar import similarity

    parts = split_reference(raw)
    if parts.get("rest") and parts["year"]:  # the year has its own field; printed twice otherwise
        parts["rest"] = re.sub(r"[,.;\s]*\(?" + parts["year"] + r"[a-z]?\)?[.\s]*$", "", parts["rest"]).strip(" ,.")
    if scholar and parts.get("title") and len(parts["title"].split()) >= 3:
        try:
            paper = scholar.match_title(parts["title"], SAME_TITLE)
        except Exception:  # noqa: BLE001  a lookup failure only means the text is kept as written
            paper = None
        if paper and similarity(paper.get("title", ""), parts["title"]) >= SAME_TITLE and \
                (not parts["year"] or str(paper.get("year")) == parts["year"]) and paper.get("authors"):
            record = to_record(paper, "")
            record["citation_key"] = key
            return to_bibtex([record]).strip(), True
    raw_tex = unicode_to_latex(bib_field(raw))
    if parts.get("title"):
        fields = [f"  title = {{{unicode_to_latex(bib_field(parts['title']))}}}"]
        if parts.get("authors"):
            fields.insert(0, f"  author = {{{unicode_to_latex(bib_field(bib_authors(parts['authors'])))}}}")
        if parts.get("rest"):
            fields.append(f"  howpublished = {{{unicode_to_latex(bib_field(parts['rest']))}}}")
        if parts["year"]:
            fields.append(f"  year = {{{parts['year']}}}")
        return "@misc{" + key + ",\n" + ",\n".join(fields) + "\n}", False
    return "@misc{" + key + ",\n  note = {" + raw_tex + "}" + (f",\n  year = {{{parts['year']}}}" if parts["year"] else "") + "\n}", False


def number_list(text):
    """'1, 3-5' -> [1, 3, 4, 5]"""
    out = []
    for piece in re.split(r"\s*,\s*", text):
        span = re.fullmatch(r"(\d+)\s*(?:-|–|--|—)\s*(\d+)", piece.strip())
        if span and int(span.group(2)) - int(span.group(1)) < 50:
            out += list(range(int(span.group(1)), int(span.group(2)) + 1))
        elif piece.strip().isdigit():
            out.append(int(piece))
    return out


def link_numeric(body, numbers):
    """[1], [2-4], {[}1, 3{]} -> \\cite{ref1}, ... for references that exist."""
    def one(match):
        cited = number_list(match.group(1))
        if not cited or any(n not in numbers for n in cited):
            return match.group(0)
        return "\\cite{" + ",".join(f"ref{n}" for n in cited) + "}"

    return re.sub(r"(?:\{\[\}|\[)\s*(\d+(?:\s*(?:,|-|–|--|—)\s*\d+)*)\s*(?:\{\]\}|\])", one, body)


def link_author_year(body, refs):
    """(Smith, 2013; Lee & Wong, 2019) and Smith et al. (2013) -> \\citep / \\citet, when exactly one reference matches."""
    index = {}
    for key, raw in refs:
        parts = split_reference(raw)
        names = surnames(parts.get("authors") or raw[:80])
        if names and parts["year"]:
            index.setdefault((names[0].lower(), parts["year"]), []).append(key)

    def find(name, year):
        keys = index.get((name.lower(), year), [])
        return keys[0] if len(keys) == 1 else None

    def parenthetical(match):
        keys = []
        for piece in match.group(1).split(";"):
            found = re.search(r"([A-Z][a-zA-Z'\-]+)(?:\s+et al\.?|\s+(?:and|&|\\&)\s+[A-Z][a-zA-Z'\-]+)?,?\s+(1[89]\d\d|20\d\d)[a-z]?\s*$", piece.strip())
            key = found and find(found.group(1), found.group(2))
            if not key:
                return match.group(0)
            keys.append(key)
        return "\\citep{" + ",".join(keys) + "}"

    body = re.sub(r"\(((?:[^()]*?\b(?:1[89]\d\d|20\d\d)[a-z]?\s*;?\s*)+)\)", parenthetical, body)

    def narrative(match):
        key = find(match.group(1), match.group(2))
        return f"\\citet{{{key}}}" if key else match.group(0)

    return re.sub(r"\b([A-Z][a-zA-Z'\-]+)(?:\s+et al\.?|\s+(?:and|&|\\&)\s+[A-Z][a-zA-Z'\-]+)?\s+\((1[89]\d\d|20\d\d)[a-z]?\)", narrative, body)


def parse_reference_list(paragraphs):
    """[(number or None, raw text)] from the paragraphs under a References heading."""
    out = []
    for para in paragraphs:
        text = " ".join(para.split())
        if not text:
            continue
        numbered = re.match(r"^(?:\{\[\}|\[)\s*(\d+)\s*(?:\{\]\}|\])\s*(.+)", text) or re.match(r"^(\d+)[.)]\s+(.+)", text)
        out.append((int(numbered.group(1)), numbered.group(2)) if numbered else (None, text))
    return out


def build_references(entries, body, scholar=None):
    """(body with citations linked, .bib text, notes). entries: [(number or None, raw)]."""
    numbered = all(n is not None for n, _ in entries) and len({n for n, _ in entries}) == len(entries)
    refs = [(f"ref{n}" if numbered else f"ref{i + 1}", raw) for i, (n, raw) in enumerate(entries)]
    looked_up, bib = 0, []
    for key, raw in refs:
        entry, found = reference_entry(key, raw, scholar)
        looked_up += found
        bib.append(entry)
    if numbered:
        body = link_numeric(body, {n for n, _ in entries})
    else:
        body = link_author_year(body, refs)
    linked = len(set(re.findall(r"\\cite[pt]?\{([^}]*)\}", body)))
    notes = []
    if refs and not linked:
        notes.append("The citations in the text could not be matched to the reference list; they are kept as written.")
    if refs and scholar is not None and looked_up < len(refs):
        notes.append(f"{len(refs) - looked_up} of {len(refs)} references were not found in Semantic Scholar and are kept exactly as written.")
    return body, "\n\n".join(bib) + "\n", notes, {"references": len(refs), "looked_up": looked_up, "numeric": numbered}


# --- assembling a plain article ---------------------------------------------------------

def article(doc, numeric=True):
    authors = " \\and ".join(
        f"{escape(name)}" + (f" \\\\ {escape(affil)}" if affil else "") for name, affil in doc.get("authors") or []) or "Anonymous"
    keywords = ", ".join(escape(k) for k in doc.get("keywords") or [])
    parts = [
        "\\documentclass[11pt]{article}",
        "\\usepackage{graphicx}\n\\usepackage{amsmath}\n\\usepackage{amssymb}\n\\usepackage{booktabs}\n\\usepackage{array}",
        "\\usepackage[" + ("numbers,sort&compress" if numeric else "authoryear") + "]{natbib}",
        "\\usepackage{url}\n\\usepackage{hyperref}",
        "\\providecommand{\\keywords}[1]{\\par\\noindent\\textbf{Keywords:} #1}",
        f"\\title{{{doc['title']}}}", f"\\author{{{authors}}}", "\\date{}",
        "\\begin{document}", "\\maketitle",
    ]
    if doc.get("abstract"):
        parts.append("\\begin{abstract}\n" + doc["abstract"].strip() + "\n\\end{abstract}")
    if keywords:
        parts.append(f"\\keywords{{{keywords}}}")
    parts.append(doc["body"].strip())
    if doc.get("has_references"):
        parts.append("\\bibliographystyle{" + ("unsrtnat" if numeric else "plainnat") + "}\n\\bibliography{references}")
    if doc.get("after"):
        parts.append("\\appendix\n" + doc["after"].strip())
    parts.append("\\end{document}\n")
    return "\n\n".join(parts)


# --- Word ------------------------------------------------------------------------------

def _longtable_to_table(match, counter):
    """pandoc writes every table as a longtable, which breaks in two-column venues: make it a normal table float."""
    text = match.group(0)
    spec = re.match(r"\\begin\{longtable\}\[\]\{(.*?)\}\s*\n", text, re.S)
    columns = len(re.findall(r"p\{|(?<![a-z{])[lcr](?![a-z])", re.sub(r"@\{\}|>\{[^}]*\}|\\real\{[^}]*\}|\\[a-zA-Z]+", "", spec.group(1)))) if spec else 0
    fractions = re.findall(r"\\real\{([\d.]+)\}", spec.group(1)) if spec else []
    caption = re.search(r"\\caption\{(.*?)\}\\tabularnewline", text, re.S)
    text = re.sub(r"\\begin\{minipage\}\[[a-z]\]\{\\linewidth\}\\raggedright\s*(.*?)\s*\\end\{minipage\}", r"\1", text, flags=re.S)
    head = re.search(r"\\toprule\\noalign\{\}\s*(.*?)\\midrule\\noalign\{\}\s*\\endfirsthead", text, re.S)
    rows = re.search(r"\\endlastfoot\s*(.*?)\\end\{longtable\}", text, re.S) or re.search(r"\\endhead\s*(.*?)\\end\{longtable\}", text, re.S)
    if not rows:
        return match.group(0)
    columns = columns or max(1, rows.group(1).split("\\\\")[0].count("&") + 1)
    if fractions and len(fractions) == columns:
        colspec = "".join(f">{{\\raggedright\\arraybackslash}}p{{{float(f) * 0.95:.2f}\\linewidth}}" for f in fractions)
    else:
        colspec = "l" * columns
    label, text_caption = "", ""
    if caption:
        number, words = caption_number(caption.group(1), "Table")
        text_caption = words
        if number:
            counter.append(number)
            label = f"\\label{{tab:{number}}}"
    body = re.sub(r"\\(?:bottomrule|midrule|toprule)\\noalign\{\}\s*", "", rows.group(1)).strip()
    body = re.sub(r"\n\s*\n", "\n", body)
    out = ["\\begin{table}[t]", "\\centering"]
    if text_caption or label:
        out.append(f"\\caption{{{text_caption}}}{label}")
    out += [f"\\begin{{tabular}}{{{colspec}}}", "\\toprule"]
    if head:
        out += [head.group(1).strip(), "\\midrule"]
    out += [body, "\\bottomrule", "\\end{tabular}", "\\end{table}"]
    return "\n".join(out)


def caption_number(caption, kind):
    """'Figure 2: Mean anxiety.' -> ('2', 'Mean anxiety.')"""
    words = {"Figure": r"(?:Figure|Fig\.?)", "Table": r"Table"}[kind]
    match = re.match(r"\s*" + words + r"\s*(\d+)\s*[:.\-–—]?\s*(.*)", caption, re.S | re.I)
    return (match.group(1), match.group(2).strip()) if match else ("", caption.strip())


def link_float_mentions(body, figures, tables):
    """'Figure 2' in the text -> 'Figure~\\ref{fig:2}' for figures and tables that exist."""
    def outside_floats(text, func):
        pieces = re.split(r"(\\begin\{(?:figure|table)\*?\}.*?\\end\{(?:figure|table)\*?\})", text, flags=re.S)
        return "".join(p if i % 2 else func(p) for i, p in enumerate(pieces))

    def fig(match):
        return f"{match.group(1)}~\\ref{{fig:{match.group(2)}}}" if match.group(2) in figures else match.group(0)

    def tab(match):
        return f"{match.group(1)}~\\ref{{tab:{match.group(2)}}}" if match.group(2) in tables else match.group(0)

    body = outside_floats(body, lambda t: re.sub(r"\b(Figure|Fig\.)\s+(\d+)\b", fig, t))
    return outside_floats(body, lambda t: re.sub(r"\b(Table)\s+(\d+)\b", tab, t))


def front_matter(paragraphs, title):
    """Title, authors, abstract and keywords from the paragraphs before the first section."""
    out = {"title": title, "authors": [], "abstract": "", "keywords": [], "rest": []}
    abstract_next = False
    for para in paragraphs:
        flat = " ".join(para.split())
        if not flat:
            continue
        key = re.match(r"^(?:\\textbf\{|\\emph\{|\\textit\{)?(?:Keywords|Key words|Index Terms)\}?\s*[:—\-–.\ufffd]*\s*(.+)", flat, re.I)
        abs_inline = re.match(r"^(?:\\textbf\{|\\emph\{|\\textit\{)?Abstract\}?\s*[:—\-–.\ufffd]+\s*(.+)", flat, re.I)
        if key:
            out["keywords"] = [k.strip(" .") for k in re.split(r"[;,]", key.group(1)) if k.strip(" .")]
        elif abs_inline:
            out["abstract"] = abs_inline.group(1)
        elif re.fullmatch(r"(?:\\textbf\{)?Abstract\}?", flat, re.I):
            abstract_next = True
        elif abstract_next:
            out["abstract"] += ("\n\n" if out["abstract"] else "") + flat
        elif not out["title"] and len(flat.split()) <= 30:
            out["title"] = flat
        elif not out["abstract"] and len(flat.split()) <= 40 and "\\" not in flat.replace("\\&", ""):
            name, _, affiliation = flat.partition(",")
            out["authors"].append((plain_text(name), plain_text(affiliation)))
        else:
            out["rest"].append(para)
    return out


def sections_of(body):
    """[(title or None, text)] split at top-level \\section commands."""
    pieces = re.split(r"(\\section\*?\{(?:[^{}]|\{[^{}]*\})*\}(?:\\label\{[^}]*\})?)", body)
    out = [(None, pieces[0])]
    for i in range(1, len(pieces), 2):
        title = re.match(r"\\section\*?\{((?:[^{}]|\{[^{}]*\})*)\}", pieces[i]).group(1)
        out.append((title, pieces[i + 1]))
    return out


def from_docx(path, work):
    from . import sandbox

    shutil.copy(path, work / "_upload.docx")
    try:  # sandboxed: the document cannot make pandoc read a file from elsewhere or fetch an address
        done = sandbox.pandoc(["_upload.docx", "-t", "latex", "--standalone", "--wrap=none", "--extract-media=_media"], work)
    except sandbox.SandboxError as error:
        raise ImportError_(str(error)) from error
    (work / "_upload.docx").unlink(missing_ok=True)
    if done.returncode:
        raise ImportError_(f"Word could not read it ({done.stderr[-200:].strip()})")
    return _from_pandoc_latex(done.stdout, path, work, work / "_media", "Word file")


def _from_pandoc_latex(raw, path, work, media, origin):
    """The parts of a paper from a standalone LaTeX document pandoc wrote (from Word or Markdown), or one built from plain text."""
    raw = raw.replace("\r\n", "\n")
    title = re.search(r"\\title\{(.*?)\}\n", raw)
    body = raw.split("\\begin{document}", 1)[-1].rsplit("\\end{document}", 1)[0]
    body = body.replace("\\maketitle", "")
    pandoc_abstract = re.search(r"\\begin\{abstract\}(.*?)\\end\{abstract\}", body, re.S)  # from Markdown front matter
    if pandoc_abstract:
        body = body.replace(pandoc_abstract.group(0), "")
    pieces = re.split(r"(\$\$.*?\$\$|\$[^$]*\$|\\\[.*?\\\]|\\\(.*?\\\))", body, flags=re.S)
    body = "".join(p if i % 2 else unicode_to_latex(p) for i, p in enumerate(pieces))  # maths keeps its own symbols
    body = re.sub(r"\\hypertarget\{[^}]*\}\{%?\s*(\\(?:sub)*section\*?\{.*?\}(?:\\label\{[^}]*\})?)\}", r"\1", body, flags=re.S)
    body = re.sub(r"\\pandocbounded\{(\\includegraphics(?:\[[^\]]*\])?\{[^}]*\})\}", r"\1", body)
    body = body.replace("\\tightlist\n", "").replace("\\tightlist", "")
    notes = []

    # figures: copy into figures/ under simple names and size them to the column
    figures_dir = work / "figures"
    figures_dir.mkdir(parents=True, exist_ok=True)

    def image(match):
        source = (work / match.group(1)).resolve()
        try:  # only pictures stored inside the Word file, never a file it merely names
            source.relative_to(media.resolve())
        except ValueError:
            notes.append(f"An image in the {origin} points outside it and was left out: {Path(match.group(1)).name}")
            return "% (image left out)"
        if not source.exists():
            notes.append(f"An image in the {origin} could not be read: {source.name}")
            return "% (image could not be read)"
        name = f"image{len(list(figures_dir.iterdir())) + 1}{source.suffix.lower()}"
        if source.suffix.lower() in (".emf", ".wmf", ".tif", ".tiff"):
            notes.append(f"{source.name} is in a format LaTeX cannot show ({source.suffix}); save it as PNG and replace figures/{name}.")
        shutil.copy(source, figures_dir / name)
        return f"\\includegraphics[width=0.9\\linewidth]{{figures/{name}}}"

    body = re.sub(r"\\includegraphics(?:\[[^\]]*\])?\{([^}]*)\}", image, body)
    shutil.rmtree(media, ignore_errors=True)

    figures, tables = [], []

    def figure_caption(match):
        number, words = caption_number(match.group(1), "Figure")
        if number:
            figures.append(number)
            return f"\\caption{{{words}}}\\label{{fig:{number}}}"
        return match.group(0)

    body = re.sub(r"\\caption\{((?:[^{}]|\{[^{}]*\})*)\}(?=\s*\\end\{figure\})", figure_caption, body)
    body = re.sub(r"\\begin\{longtable\}.*?\\end\{longtable\}", lambda m: _longtable_to_table(m, tables), body, flags=re.S)
    body = re.sub(r"(\\(?:sub)*section\*?\{)([^{}]*)\}", lambda m: m.group(1) + strip_numbering(m.group(2)) + "}", body)

    sections = sections_of(body)
    front = front_matter(re.split(r"\n\s*\n", sections[0][1]), title.group(1).strip() if title else "")
    if pandoc_abstract and not front["abstract"]:
        front["abstract"] = pandoc_abstract.group(1).strip()
    named = re.search(r"\\author\{(.*?)\}\n", raw, re.S)  # Markdown front matter: author: [A, B]
    if named and not front["authors"]:
        front["authors"] = [(plain_text(a), "") for a in re.split(r"\\and", named.group(1)) if plain_text(a)]
    main, references, after, seen_refs = [], [], [], False
    if front["rest"]:
        main.append("\n\n".join(front["rest"]))
    for heading, text in sections[1:]:
        flat = plain_text(heading)
        if re.fullmatch(r"abstract", flat, re.I) and not front["abstract"]:
            front["abstract"] = text.strip()
            continue
        if REFERENCES_HEADING.match(flat):
            references = parse_reference_list(re.split(r"\n\s*\n", text))
            seen_refs = True
            continue
        (after if seen_refs else main).append(f"\\section{{{heading}}}\n{text.strip()}")
    abstract_paras = re.split(r"\n\s*\n", front["abstract"])
    keyword_line = [p for p in abstract_paras if re.match(r"^(?:Keywords|Key words|Index Terms)", p.strip(), re.I)]
    if keyword_line and not front["keywords"]:
        front["keywords"] = [k.strip(" .") for k in re.split(r"[;,]", re.sub(r"^[^:—\-–]*[:—\-–]+", "", keyword_line[0])) if k.strip(" .")]
        front["abstract"] = "\n\n".join(p for p in abstract_paras if p not in keyword_line)
    doc = {"title": front["title"] or path.stem, "authors": front["authors"], "abstract": front["abstract"],
           "keywords": [plain_text(k) for k in front["keywords"]], "body": "\n\n".join(main), "after": "\n\n".join(after),
           "references": references, "figures": figures, "tables": tables, "notes": notes}
    if not front["authors"]:
        notes.append("No author names were found; add them before you submit.")
    return doc


# --- Markdown and plain text ----------------------------------------------------------

def _single_title_heading(text):
    """Whether the Markdown has exactly one top-level '# ' heading (outside code), which is then the paper's title."""
    fenced, count = False, 0
    for line in text.splitlines():
        if re.match(r"^\s*(```|~~~)", line):
            fenced = not fenced
        elif not fenced and re.match(r"^#\s+\S", line):
            count += 1
    return count == 1


def from_markdown(path, work):
    """Markdown through pandoc (sandboxed, raw TeX and HTML off), then the same assembly as Word. YAML front matter's title,
    author and abstract are used when present; otherwise a single '# ' heading is the title."""
    from . import sandbox
    from .intake import read_text_file

    text = read_text_file(path)
    (work / "_upload.md").write_text(text, encoding="utf-8")
    args = ["_upload.md", "-f", MARKDOWN_FORMAT, "-t", "latex", "--standalone", "--wrap=none"]
    if _single_title_heading(text) and not re.match(r"^---\s*\n(?:.*\n)*?title\s*:", text):
        args.append("--shift-heading-level-by=-1")  # '# Title' becomes the title, '## Introduction' a section
    try:
        done = sandbox.pandoc(args, work)
    except sandbox.SandboxError as error:
        raise ImportError_(str(error)) from error
    finally:
        (work / "_upload.md").unlink(missing_ok=True)
    if done.returncode:
        raise ImportError_(f"The Markdown could not be read ({done.stderr[-200:].strip()})")
    doc = _from_pandoc_latex(done.stdout, path, work, work / "_media", "Markdown file")
    if not doc["body"].strip() and not doc["abstract"].strip():
        raise ImportError_(f"{path.name} has no text to import.")
    return doc


KNOWN_HEADINGS = re.compile(r"^(abstract|introduction|background|related work|methods?|methodology|materials and methods|approach|"
                            r"experiments?|experimental setup|results|evaluation|discussion|limitations|conclusions?|future work|"
                            r"acknowledge?ments|references|bibliography|appendix(?:\s+\w+)?)$", re.I)
NUMBERED_HEADING = re.compile(r"^((?:\d+(?:\.\d+)*\.?)|(?:[IVX]+\.))\s+(\S.*)$")
REFERENCE_START = re.compile(r"^\s*(?:\[\d+\]|\d+[.)]\s)")


def _text_heading(lines, in_references=False):
    """(level, title) when this paragraph is a heading: one short line that is numbered, in capitals, a usual section name,
    or underlined with === / ---. Under References only a usual section name (Appendix) ends the list."""
    if len(lines) == 2 and re.fullmatch(r"=+|-+", lines[1].strip()) and lines[0].strip():
        return (1 if lines[1].strip()[0] == "=" else 2), lines[0].strip()
    if len(lines) != 1:
        return None
    line = lines[0].strip()
    if KNOWN_HEADINGS.match(line.rstrip(":").strip()):
        return 1, line.rstrip(":").strip()
    if in_references or not line or len(line.split()) > 12 or re.search(r"[.,;:]$", line) and not NUMBERED_HEADING.match(line):
        return None
    numbered = NUMBERED_HEADING.match(line)
    if numbered and not re.search(r"[.,;]$", numbered.group(2)) and numbered.group(2)[:1].isupper():
        return 1 + numbered.group(1).rstrip(".").count("."), line
    plain = line.rstrip(":")
    if (len(plain) > 3 and plain.upper() == plain and re.search(r"[A-Z]{3}", plain)):
        return 1, plain
    return None


def from_text(path, work):
    """Plain text: the first short line is the title, headings are recognised (numbered, capitals, underlined or a usual
    section name), everything else is kept as written, escaped for LaTeX. Lines wrapped by hand are joined again."""
    from .intake import read_text_file

    text = read_text_file(path).replace("\r\n", "\n").replace("\r", "\n").replace("\t", "    ")
    paragraphs = [p for p in re.split(r"\n\s*\n", text) if p.strip()]
    if not paragraphs:
        raise ImportError_(f"{path.name} has no text to import.")
    title = ""
    first = paragraphs[0].strip().splitlines()
    if len(first) == 1 and len(first[0].split()) <= 30 and not KNOWN_HEADINGS.match(first[0].strip().rstrip(":")):
        title = escape(first[0].strip())
        paragraphs = paragraphs[1:]
    elif len(first) == 2 and re.fullmatch(r"=+", first[1].strip()):
        title = escape(first[0].strip())
        paragraphs = paragraphs[1:]
    out, in_references = [], False
    for para in paragraphs:
        lines = [line for line in para.splitlines() if line.strip()]
        heading = _text_heading(lines, in_references)
        if heading:
            level, words = heading
            in_references = bool(REFERENCES_HEADING.match(words))
            out.append(("\\section{" if level == 1 else "\\subsection{" if level == 2 else "\\subsubsection{") + escape(words) + "}")
            continue
        if in_references:  # one reference a line, or several lines each: a new one starts at [n] or "n."
            refs = []
            for line in lines:
                if REFERENCE_START.match(line) or not refs:
                    refs.append(line.strip())
                else:
                    refs[-1] += " " + line.strip()
            out.extend(escape(r) for r in refs)
            continue
        if all(re.match(r"^\s*(?:[-*\u2022]|\d+[.)])\s+", line) for line in lines) and len(lines) > 1:
            items = [re.sub(r"^\s*(?:[-*\u2022]|\d+[.)])\s+", "", line) for line in lines]
            out.append("\\begin{itemize}\n" + "\n".join(f"\\item {escape(i)}" for i in items) + "\n\\end{itemize}")
            continue
        out.append(escape(" ".join(line.strip() for line in lines)))
    raw = (f"\\title{{{title}}}\n" if title else "") + "\\begin{document}\n" + "\n\n".join(out) + "\n\\end{document}\n"
    return _from_pandoc_latex(raw, path, work, work / "_media", "text file")


# --- PDF -------------------------------------------------------------------------------

def _repeated_lines(doc):
    """Running headers and footers: short lines that recur on most pages, and bare page numbers."""
    from collections import Counter

    seen = Counter()
    for page in doc:
        for line in {" ".join(l.split()) for l in page.get_text().splitlines() if 0 < len(l.split()) <= 12}:
            seen[re.sub(r"\d+", "#", line)] += 1
    # a line must have letters to count as a running header; bare page numbers are dropped separately ("2.1" is a heading)
    return {line for line, count in seen.items() if count >= max(3, len(doc) // 2) and re.search(r"[A-Za-z]", line)} | {"#"}


def from_pdf(path, work, reader=None):
    """Text, headings, figures, tables and references from a PDF. Displayed equations, tables the layout does not
    reveal and scanned pages are read from the page image by `reader` (pdfvision.Reader), and a reading is kept only
    when it matches the PDF's own text; the rest comes across as plain text, and the notes say how much."""
    import pymupdf
    from collections import Counter

    from .pdfvision import equation_blocks, scanned, table_area

    figures_dir = work / "figures"
    figures_dir.mkdir(parents=True, exist_ok=True)
    notes = []
    plain_equations = 0
    with pymupdf.open(path) as doc:
        repeated = _repeated_lines(doc)
        sizes = Counter()
        for page in doc:
            for block in page.get_text("dict")["blocks"]:
                for line in block.get("lines", []):
                    for span in line["spans"]:
                        sizes[round(span["size"], 1)] += len(span["text"])
        body_size = sizes.most_common(1)[0][0] if sizes else 10
        items = []  # (kind, text or path, page)
        figures, tables = [], []
        title_parts, first_page, title_open, seen_abstract = [], True, False, False
        author_lines, affiliation_lines, people = [], [], []
        for number, page in enumerate(doc):
            table_boxes = []
            if scanned(page):
                text = reader.page(page) if reader else None
                items.append(("text", f"[Page {number + 1} was scanned; this text was read from its image. Check it.] {text}"
                              if text else f"[Page {number + 1} is a scanned image and could not be read.]", number, 0))
                continue
            try:
                for found in page.find_tables().tables:
                    rows = [[(c or "").replace("\n", " ").strip() for c in row] for row in found.extract()]
                    if len(rows) >= 2 and len(rows[0]) >= 2:
                        table_boxes.append(pymupdf.Rect(found.bbox))
                        items.append(("table", rows, number, found.bbox[1]))
            except Exception:  # noqa: BLE001  table finding is a best effort
                pass
            blocks = page.get_text("dict")["blocks"]
            equations = equation_blocks(page, blocks) if not first_page or len(doc) == 1 else \
                [e for e in equation_blocks(page, blocks) if e[0].y0 > page.rect.height * 0.35]
            for rect, text in equations:
                found = reader.equation(page, rect, text) if reader else None
                plain_equations += not found
                items.append(("equation", (found, " ".join(re.sub(r"\(\s*\d+\s*\)\s*$", "", text).split())), number, rect.y0))
            for block in blocks:
                box = pymupdf.Rect(block["bbox"])
                if block.get("type") == 1:
                    continue
                if any(box.intersects(t) for t in table_boxes) or any(box.intersects(r) for r, _ in equations):
                    continue
                lines = []
                for line in block.get("lines", []):
                    text = "".join(s["text"] for s in line["spans"])
                    if " ".join(text.split()) and re.sub(r"\d+", "#", " ".join(text.split())) not in repeated:
                        size = max(s["size"] for s in line["spans"])
                        bold = all(("Bold" in s["font"] or s["flags"] & 16) for s in line["spans"] if s["text"].strip())
                        lines.append((text, size, bold))
                if not lines:
                    continue
                text = " ".join(t for t, _, _ in lines)
                text = re.sub(r"(\w)- (\w)", r"\1\2", " ".join(text.split()))
                size = max(s for _, s, _ in lines)
                bold = all(b for _, _, b in lines)
                if first_page and size >= body_size + 3 and (not title_parts or title_open):
                    title_parts.append(text)
                    title_open = True
                    continue
                title_open = False
                if first_page and title_parts and not seen_abstract:
                    if re.match(r"^Abstract\b", text, re.I):
                        seen_abstract = True
                    elif "@" not in text and not re.match(r"^(?:Keywords|Index Terms)", text, re.I):
                        rows = [" ".join(t.split()) for t, _, _ in lines]
                        if size >= body_size - 0.3 and len(rows) > 1 and len(rows[0].split()) <= 5 and "," not in rows[0]:
                            people.append([rows[0], rows[1:]])  # IEEE: one block per person, name on the first line
                        elif people and size < body_size + 0.5:
                            people[-1][1].append(text)
                        else:
                            (author_lines if size >= body_size - 0.3 else affiliation_lines).append(text)
                        continue
                numbered_head = re.match(r"^(?:[IVXL]+|[A-H])\.\s+[A-Z][^.]*$", text) and len(text.split()) <= 14
                heading = bool(REFERENCES_HEADING.match(text)) or (len(text.split()) <= 12 and not text.endswith(".") and (size >= body_size + 0.8 or bold) or numbered_head) \
                    and not re.match(r"^(Figure|Fig\.|Table)\s*\d", text, re.I)
                table_caption = re.match(r"^Table\s*(\d+)\s*[:.]", text)
                if table_caption and reader and not any(min(abs(t.y0 - box.y1), abs(box.y0 - t.y1)) < 60 for t in table_boxes):
                    area = table_area(page, box, blocks)
                    rows = reader.table(page, area) if area else None
                    if rows:
                        table_boxes.append(area)
                        items.append(("text", text, number, box.y0))
                        items.append(("table", rows, number, box.y0 + 0.5))
                        continue
                caption = re.match(r"^(Figure|Fig\.)\s*(\d+)\s*[:.]", text)
                if caption:
                    picture = _figure_above(page, box, blocks, figures_dir, caption.group(2))
                    if picture:
                        figures.append(caption.group(2))
                        items.append(("figure", (picture, text), number, box.y0))
                        continue
                items.append(("heading" if heading else "text", text, number, box.y0))
            first_page = False

    title = " ".join(title_parts) or path.stem
    paragraphs, references, after, in_refs = [], [], [], False
    front, started = [], False
    for kind, value, _, _ in items:
        if kind == "heading" and REFERENCES_HEADING.match(value):
            in_refs = True
            continue
        if in_refs:
            if kind == "heading" and re.match(r"^(?:[A-Z]\.?\s+|Appendix)", value):
                in_refs = False
                after.append(f"\\section{{{escape(strip_numbering(value))}}}")
                continue
            if kind == "text":
                references.append(value)
            continue
        target = after if after else paragraphs
        if kind == "heading":
            if re.fullmatch(r"abstract", value.strip(" .:"), re.I) and not started:
                front.append("Abstract")
                continue
            started = True
            level = "subsection" if re.match(r"^\d+\.\d+|[A-H]\.\s", value) else "section"
            target.append(f"\\{level}{{{escape(strip_numbering(value))}}}")
        elif kind == "text":
            (target if started else front).append(escape(value))
        elif kind == "figure":
            picture, caption = value
            number, words = caption_number(caption, "Figure")
            target.append("\\begin{figure}[t]\n\\centering\n\\includegraphics[width=0.9\\linewidth]{figures/" + picture +
                          "}\n\\caption{" + escape(words) + "}\\label{fig:" + number + "}\n\\end{figure}")
        elif kind == "equation":
            read, printed = value
            if read:  # marked, so a reading that does not compile can fall back to the printed text
                target.append(f"% read from the page image; as printed: {printed}\n\\begin{{equation}}\n{read}\n\\end{{equation}}")
            else:  # plain text with symbols the PDF garbled: kept visible as text, never as broken maths
                target.append("\\begin{center}\n" + escape(printed) + "\n\\end{center}")
        elif kind == "table":
            rows = value
            caption = ""
            if target and re.match(r"^Table\s*\d+", plain_text(target[-1])):
                caption = target.pop()
            number, words = caption_number(plain_text(caption) if caption else "", "Table")
            if number:
                tables.append(number)
            lines = [" & ".join(escape(c) for c in row) + " \\\\" for row in rows]
            target.append("\\begin{table}[t]\n\\centering\n" + (f"\\caption{{{escape(words)}}}\\label{{tab:{number}}}\n" if number else "") +
                          "\\begin{tabular}{" + "l" * len(rows[0]) + "}\n\\toprule\n" + lines[0] + "\n\\midrule\n" +
                          "\n".join(lines[1:]) + "\n\\bottomrule\n\\end{tabular}\n\\end{table}")
    if plain_equations:
        notes.append(f"{plain_equations} equation(s) came across as plain text (no image-reading model was free, or the "
                     "reading did not match the PDF's own text). Check them, or import the Word or LaTeX file instead.")
    if reader:
        from .pdfvision import describe

        said = describe(reader)
        if said:
            notes.append("From the PDF: " + said)
    notes.append("Imported from a PDF: check tables and symbols against the original. The LaTeX source or the Word file "
                 "gives an exact copy; use it if you have it.")
    meta = front_matter(front, escape(title))
    if people:
        meta["authors"] = [(escape(name), escape(" ".join(rest))) for name, rest in people]
        notes.append("Author names and affiliations were read from the PDF layout; check them.")
    elif author_lines:
        names = re.split(r",\s*(?:and\s+)?|\s+and\s+", " ".join(author_lines))
        names = [re.sub(r"[\d*†‡,]+$", "", n).strip() for n in names]
        affiliation = re.sub(r"^\d+\s*", "", " ".join(affiliation_lines))
        meta["authors"] = [(escape(n), escape(affiliation)) for n in names if 1 < len(n.split()) <= 6]
        notes.append("Author names and affiliations were read from the PDF layout; check them.")
    if not paragraphs and meta["rest"]:
        paragraphs = meta["rest"]
    joined = " ".join(references)
    if re.search(r"\[\d+\]\s", joined):
        pieces = re.split(r"(?=\[\d+\]\s)", joined)
    else:  # author-year lists: one block per entry is the best a PDF tells us
        pieces = references
    entries = parse_reference_list([r for r in pieces if r.strip()])
    doc = {"title": meta["title"], "authors": meta["authors"], "abstract": meta["abstract"], "keywords": meta["keywords"],
           "body": "\n\n".join(paragraphs), "after": "\n\n".join(after), "references": entries,
           "figures": figures, "tables": tables, "notes": notes}
    if not meta["authors"]:
        notes.append("No author names were found; add them before you submit.")
    return doc


def _figure_above(page, caption_box, blocks, figures_dir, number):
    """The picture a caption belongs to: the area between the caption and the text above it, in the same column."""
    import pymupdf

    width = page.rect.width
    left_column = caption_box.x1 < width * 0.55
    right_column = caption_box.x0 > width * 0.45
    x0, x1 = (36, width / 2 - 4) if left_column and not right_column else (width / 2 + 4, width - 36) if right_column and not left_column else (36, width - 36)
    above = [pymupdf.Rect(b["bbox"]).y1 for b in blocks if b.get("type") == 0 and pymupdf.Rect(b["bbox"]).y1 <= caption_box.y0 - 2
             and pymupdf.Rect(b["bbox"]).x0 < x1 and pymupdf.Rect(b["bbox"]).x1 > x0 and len(" ".join(
                 "".join(s["text"] for s in l["spans"]) for l in b.get("lines", [])).split()) > 15]
    top = max(above) + 2 if above else 36
    clip = pymupdf.Rect(x0, top, x1, caption_box.y0 - 1)
    if clip.height < 30:
        return None
    name = f"figure{number}.png"
    page.get_pixmap(clip=clip, dpi=200).save(str(figures_dir / name))
    return name


# --- LaTeX -------------------------------------------------------------------------------

def _safe_extract(archive, target):
    with zipfile.ZipFile(archive) as zf:
        members = zf.infolist()
        if len(members) > MAX_ZIP_FILES:
            raise ImportError_(f"The .zip has {len(members)} files; at most {MAX_ZIP_FILES} are read.")
        if sum(m.file_size for m in members) > MAX_UNZIPPED:
            raise ImportError_("The .zip unpacks to more than 300 MB.")
        root = target.resolve()
        for member in members:
            destination = (target / member.filename).resolve()
            if root not in destination.parents and destination != root:
                raise ImportError_(f"The .zip contains a path outside its folder: {member.filename}")
        zf.extractall(target)


def main_tex(folder):
    candidates = []
    for path in folder.rglob("*.tex"):
        text = path.read_text(encoding="utf-8", errors="replace")
        if re.search(r"^\s*\\documentclass", text, re.M) and "\\begin{document}" in text:
            candidates.append(path)
    if not candidates:
        raise ImportError_("No main .tex file (one with \\documentclass and \\begin{document}) was found.")
    named = [p for p in candidates if p.stem.lower() in ("main", "paper", "ms", "manuscript", "article")]
    return (named or sorted(candidates, key=lambda p: -p.stat().st_size))[0]


def flatten(tex, folder, depth=0):
    """Inline \\input and \\include files from inside the project."""
    if depth > 8:
        return tex

    def one(match):
        name = match.group(2).strip()
        for candidate in (folder / name, folder / (name + ".tex")):
            resolved = candidate.resolve()
            if folder.resolve() in resolved.parents and resolved.is_file() and resolved.suffix in (".tex", ".tikz", ""):
                inner = resolved.read_text(encoding="utf-8", errors="replace")
                return flatten(inner, folder, depth + 1) + ("\n\\clearpage\n" if match.group(1) == "include" else "\n")
        return match.group(0)

    return re.sub(r"(?<!\\)\\(input|include)\{([^}]+)\}", one, re.sub(r"(?<!\\)%.*", lambda m: m.group(0), tex))


def bbl_to_bib(bbl):
    """\\bibitem entries (from a .bbl or an embedded thebibliography) as BibTeX that keeps their text."""
    entries = []
    for match in re.finditer(r"\\bibitem(?:\[[^\]]*\])?\{([^}]+)\}(.*?)(?=\\bibitem|\\end\{thebibliography\}|$)", bbl, re.S):
        text = " ".join(re.sub(r"\\newblock\s*", " ", match.group(2)).split())
        entries.append("@misc{" + match.group(1).strip() + ",\n  note = {" + text.replace("{", "{").strip() + "}\n}")
    return "\n\n".join(entries) + "\n"


def from_latex(path, work):
    """The project as it is: flattened into one file, its figures gathered under figures/, its references in references.bib."""
    source = work / "_source"
    source.mkdir(parents=True)
    if path.suffix.lower() == ".zip":
        _safe_extract(path, source)
    else:
        shutil.copy(path, source / path.name)
    main = main_tex(source)
    folder = main.parent
    tex = flatten(main.read_text(encoding="utf-8", errors="replace"), folder)
    notes = []

    # class and style files the paper brings with it
    for extension in ("*.cls", "*.sty", "*.bst", "*.clo", "*.bbx", "*.cbx"):
        for file in folder.glob(extension):
            shutil.copy(file, work / file.name)

    # figures: every \includegraphics resolved and copied to figures/
    paths = re.search(r"\\graphicspath\{(.*?)\}\s*$", tex, re.M)
    search = [folder] + [folder / p for p in re.findall(r"\{([^{}]+)\}", paths.group(1))] if paths else [folder]
    (work / "figures").mkdir(exist_ok=True)
    taken = {}

    def graphic(match):
        name = match.group(2).strip()
        for base in search:
            for candidate in [base / name] + [base / (name + s) for s in IMAGE_SUFFIXES]:
                resolved = candidate.resolve()
                if resolved.is_file() and folder.resolve() in resolved.parents:
                    flat = taken.get(resolved) or re.sub(r"[^\w.\-]", "_", str(resolved.relative_to(folder.resolve())).replace("\\", "/").replace("/", "_"))
                    if resolved not in taken:
                        shutil.copy(resolved, work / "figures" / flat)
                        taken[resolved] = flat
                    return f"\\includegraphics{match.group(1) or ''}{{figures/{flat}}}"
        notes.append(f"Figure file not found in the upload: {name}")
        return match.group(0)

    tex = re.sub(r"\\includegraphics(\[[^\]]*\])?\{([^}]+)\}", graphic, tex)
    tex = re.sub(r"\\graphicspath\{.*?\}\s*$", "", tex, flags=re.M)

    # references
    bib_names = re.search(r"\\bibliography\{([^}]+)\}", tex)
    embedded = re.search(r"\\begin\{thebibliography\}.*?\\end\{thebibliography\}", tex, re.S)
    bib = ""
    if bib_names:
        for name in bib_names.group(1).split(","):
            name = name.strip()
            files = [folder / name, folder / (name + ".bib")]
            found = next((f for f in files if f.is_file()), None)
            if found:
                bib += found.read_text(encoding="utf-8", errors="replace") + "\n"
        if not bib:
            bbl = next(iter(folder.glob(main.stem + ".bbl")), None) or next(iter(folder.glob("*.bbl")), None)
            if bbl:
                bib = bbl_to_bib(bbl.read_text(encoding="utf-8", errors="replace"))
                notes.append("Only the compiled reference list (.bbl) was in the upload, so references are kept as their printed text.")
            else:
                notes.append("The .bib file named by \\bibliography was not in the upload; citations will show as [?].")
        tex = tex.replace(bib_names.group(0), "\\bibliography{references}")
    elif embedded:
        bib = bbl_to_bib(embedded.group(0))
        style = "" if "\\bibliographystyle" in tex else "\\bibliographystyle{plain}\n"
        tex = tex.replace(embedded.group(0), style + "\\bibliography{references}")
    shutil.rmtree(source, ignore_errors=True)
    return {"tex": tex, "bib": bib, "notes": notes}


# --- the import ---------------------------------------------------------------------------

def new_id(outputs):
    stamp = time.strftime("%Y%m%d_%H%M%S")
    for _ in range(20):
        candidate = f"imported_{stamp}_{secrets.token_hex(2)}"
        if not (outputs / candidate).exists():
            return candidate
    raise ImportError_("Could not choose a name for the imported paper.")


def import_paper(path, outputs=OUTPUTS, scholar=None, original_name=None, reader=None):
    """Make a new paper folder from an existing paper. Returns a summary; see imported.json in the folder."""
    path, outputs = Path(path), Path(outputs)
    name = original_name or path.name
    suffix = Path(name).suffix.lower()
    if suffix not in SUFFIXES:
        raise ImportError_(f"{name}: import takes {', '.join(SUFFIXES)} files.")
    if path.stat().st_size > MAX_BYTES:
        raise ImportError_(f"{name} is larger than 60 MB.")
    run = outputs / new_id(outputs)
    work = run / "latex_writeup"
    work.mkdir(parents=True)
    try:
        log(f"Importing {name}")
        stats = {}
        if suffix in (".tex", ".zip"):
            found = from_latex(path, work)
            tex, bib, notes = found["tex"], found["bib"], found["notes"]
        else:
            reader_of = {".docx": from_docx, ".md": from_markdown, ".markdown": from_markdown, ".txt": from_text}
            doc = reader_of[suffix](path, work) if suffix in reader_of else from_pdf(path, work, reader)
            notes = doc["notes"]
            body = doc["body"] + ("\n\n" + doc["after"] if doc["after"] else "")
            linked, bib, ref_notes, stats = build_references(doc["references"], body, scholar)
            notes += ref_notes
            if doc["after"]:
                doc["body"], doc["after"] = linked[:len(linked) - len(doc["after"]) - 2], linked[len(linked) - len(doc["after"]):]
            else:
                doc["body"] = linked
            doc["body"] = link_float_mentions(doc["body"], set(doc["figures"]), set(doc["tables"]))
            doc["abstract"] = link_numeric(doc["abstract"], {n for n, _ in doc["references"] if n}) if stats.get("numeric") else doc["abstract"]
            doc["has_references"] = bool(doc["references"])
            tex = article(doc, numeric=stats.get("numeric", True))
        (work / "references.bib").write_text(bib, encoding="utf-8")
        tex = latex.sanitize(tex)
        target = work / "final_refined_paper.tex"
        target.write_text(tex, encoding="utf-8")
        pdf, error = latex.compile_tex(work, "final_refined_paper", lenient=True)
        if not pdf and "% read from the page image" in tex:
            tex = re.sub(r"% read from the page image; as printed: (.*)\n\\begin\{equation\}\n.*?\n\\end\{equation\}",
                         lambda m: "\\begin{center}\n" + escape(m.group(1)) + "\n\\end{center}", tex, flags=re.S)
            target.write_text(tex, encoding="utf-8")
            pdf, error = latex.compile_tex(work, "final_refined_paper", lenient=True)
            notes.append("Equations read from the page image did not compile, so they came across as plain text; check them.")
        if not pdf:
            raise ImportError_(f"The imported paper did not compile: {(error or '')[:300]}")
        shutil.copy(target, run / "final_paper.tex")
        shutil.copy(pdf, run / "final_paper.pdf")
        from .formatting.check import missing_from_pdf

        missing, checked = missing_from_pdf(tex, latex.pdf_text(pdf))
        if missing:
            notes.append(f"{len(missing)} of {checked} sentences do not appear in the compiled PDF; check: " + " | ".join(missing[:3]))
    except Exception:
        shutil.rmtree(run, ignore_errors=True)
        raise
    now = time.time()
    job = {"status": "done", "created": now, "heartbeat": now, "args": ["--raw_materials_dir", str(run / "raw_materials"), "--output_dir", str(run)],
           "email": "", "started": now, "finished": now, "error": None, "notice": f"Imported from {name}", "pid": None}
    (run / "job.json").write_text(json.dumps(job, indent=2), encoding="utf-8")
    summary = {"id": run.name, "dir": str(run), "from": name, "kind": KINDS[suffix],
               "at": int(now), "notes": notes, **stats}
    (run / "imported.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False), encoding="utf-8")
    log(f"Done: {run}")
    return summary


def main():
    parser = argparse.ArgumentParser(prog="python -m prove.importer")
    parser.add_argument("file")
    parser.add_argument("--name", help="the file's original name, when the upload was saved under another")
    parser.add_argument("--outputs", default=str(OUTPUTS))
    parser.add_argument("--no-lookup", action="store_true", help="keep references as written; do not look them up")
    parser.add_argument("--no-vision", action="store_true", help="never send page images to a model (PDF equations stay plain text)")
    args = parser.parse_args()
    scholar = None
    if not args.no_lookup:
        from .scholar import Scholar

        scholar = Scholar()
    try:
        from .pdfvision import Reader

        reader = None if args.no_vision or not str(args.file).lower().endswith(".pdf") else Reader()
        result = import_paper(args.file, args.outputs, scholar, args.name, reader=reader)
    except (ImportError_, OSError, zipfile.BadZipFile) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
