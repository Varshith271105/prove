"""The desk check: every rule a venue's editors check before a paper reaches reviewers.

Each check says what rule it applies, whether the paper passes, where it fails, and who can fix it:
  auto    the template fixer repairs it without changing what the paper says
  agent   a model can do it under the reviser's gates (shorten text to fit, write keywords)
  author  only the authors can (add results to reach a page minimum, a figure no sentence refers to, ...)
A check that could not be run is "unknown", never "pass".
"""
import re
import unicodedata
from collections import Counter
from pathlib import Path

from .. import latex
from . import document_class, rules_of, template_of

LAYOUT_PACKAGES = {"geometry", "fullpage", "savetrees", "setspace", "titlesec", "vmargin", "anysize", "a4wide", "layout"}
LAYOUT_COMMANDS = re.compile(
    r"\\(?:geometry\{|linespread\{|enlargethispage|renewcommand\{?\\baselinestretch|"
    r"(?:setlength|addtolength)\{?\\(?:textheight|textwidth|topmargin|oddsidemargin|evensidemargin|columnsep|"
    r"headsep|footskip|baselineskip|parskip|abovecaptionskip|belowcaptionskip|textfloatsep|floatsep|intextsep|"
    r"dbltextfloatsep|abovedisplayskip|belowdisplayskip)\b)")
NEGATIVE_SPACE = re.compile(r"\\vspace\*?\{\s*-")
PAPER_SIZES = {"a4": (595, 842), "letter": (612, 792)}
DISCLOSURE_TITLE = re.compile(r"disclos|declaration|use of (?:ai|generative|large language|llm)|ai[- ]?(?:use|assist|statement)|statement on", re.I)
STATEMENTS = {  # what each declaration may be headed, most usual first
    "funding": ["Funding", "Funding information", "Funding statement", "Financial support"],
    "competing_interests": ["Competing interests", "Conflict of interest", "Conflicts of interest", "Declaration of competing interest"],
    "ethics_approval": ["Ethics approval", "Ethics statement", "Ethical approval", "Ethics approval and consent to participate"],
    "consent": ["Consent to participate", "Consent for publication", "Informed consent", "Consent"],
    "data_availability": ["Data availability", "Availability of data and materials", "Data availability statement"],
    "code_availability": ["Code availability", "Software availability"],
    "author_contributions": ["Author contributions", "Authors' contributions", "CRediT authorship contribution statement"],
}
PLACEHOLDER = re.compile(r"\[TODO[:\]][^\]]*\]?", re.I)
AI_WORDS = re.compile(r"large language model|\bLLMs?\b|generative ai|ai[- ]assist|language model", re.I)


def uncomment(tex):
    return re.sub(r"(?<!\\)%.*", "", tex)


def split(tex):
    head, sep, body = tex.partition("\\begin{document}")
    return (head, body) if sep else ("", tex)


def environment(tex, name):
    """Contents of each \\begin{name} ... \\end{name}."""
    return re.findall(r"\\begin\{" + re.escape(name) + r"\}(.*?)\\end\{" + re.escape(name) + r"\}", tex, re.S)


def braced(tex, start):
    """Text inside the braces opening at tex[start] == '{'."""
    depth = 0
    for i in range(start, len(tex)):
        if tex[i] == "{" and tex[i - 1] != "\\":
            depth += 1
        elif tex[i] == "}" and tex[i - 1] != "\\":
            depth -= 1
            if not depth:
                return tex[start + 1:i]
    return tex[start + 1:]


def command_argument(tex, name):
    match = re.search(r"\\" + name + r"\*?(?:\[[^\]]*\])?\s*\{", tex)
    return braced(tex, match.end() - 1) if match else None


def plain(tex):
    """Readable words of a LaTeX fragment: layout arguments (spacing, sizes, file names, column specs) left out."""
    tex = re.sub(r"\\(?:[vh]space|setlength|addtolength|enlargethispage)\*?\s*(?:\{[^}]*\}){1,2}", " ", tex)
    tex = re.sub(r"\\(?:includegraphics|resizebox|scalebox)\*?(?:\[[^\]]*\])?\{[^}]*\}(?:\{[^}]*\})?", " ", tex)
    tex = re.sub(r"\\begin\{[^}]*\}(?:\[[^\]]*\])?(?:\{[^}]*\})*", " ", tex)
    text = re.sub(r"\\(?:cite[a-z]*|ref|cref|Cref|eqref|label|autoref)\*?(?:\[[^\]]*\])*\{[^}]*\}", " ", tex)
    text = re.sub(r"\$[^$]*\$", " x ", text)
    text = re.sub(r"\\[a-zA-Z]+\*?", " ", text)
    return re.sub(r"[{}~]", " ", text)


def words(tex):
    return re.findall(r"[A-Za-z0-9][A-Za-z0-9'\-.]*", plain(tex))


def abstract_of(tex):
    found = environment(uncomment(split(tex)[1]), "abstract")
    if not found:
        return None
    text = found[0]
    keywords = re.search(r"\\keywords\s*\{", text)
    return text[:keywords.start()] if keywords else text


def keywords_of(tex):
    body = uncomment(split(tex)[1])
    found = environment(body, "IEEEkeywords") or environment(body, "keywords") or environment(body, "keyword")
    if not found:
        argument = command_argument(body, "keywords")
        found = [argument] if argument is not None else []
    if not found:
        return None
    parts = re.split(r",|;|\\and\b|\\sep\b|\u00b7", found[0])
    return [" ".join(plain(p).split()) for p in parts if plain(p).strip()]


def author_block(tex):
    return command_argument(uncomment(tex), "author")


def preamble_lines(tex):
    """Lines of the preamble that load something: packages, inputs, the class."""
    head = uncomment(split(tex)[0])
    return [" ".join(l.split()) for l in head.splitlines()
            if re.match(r"\s*\\(?:documentclass|usepackage|input|RequirePackage)\b", l)]


def floats(tex):
    """Each table and figure: kind, text, start offset."""
    body = split(tex)[1]
    out = []
    for match in re.finditer(r"\\begin\{(table|figure)(\*?)\}(.*?)\\end\{\1\2\}", body, re.S):
        out.append({"kind": match.group(1), "text": match.group(3), "at": match.start()})
    return out


def section_titles(tex):
    return [" ".join(plain(t).split()) for t in re.findall(r"\\section\*?\s*\{([^}]*)\}", uncomment(split(tex)[1]))]


def log_problems(log_text, tex_lines):
    """Undefined references and citations, and lines that run into the margin, from a LaTeX log."""
    undefined_refs = sorted(set(re.findall(r"Reference `([^']+)' on page \d+ undefined", log_text)))
    undefined_cites = sorted(set(re.findall(r"Citation `([^']+)' on page \d+ undefined", log_text)))
    overfull = []
    for points, first, last in re.findall(r"Overfull \\hbox \(([\d.]+)pt too wide\) (?:in paragraph |in alignment |detected )?at lines? (\d+)(?:--(\d+))?", log_text):
        first, last = int(first), int(last or first)
        snippet = " ".join(" ".join(tex_lines[first - 1:last]).split())[:160] if tex_lines else ""
        overfull.append({"points": float(points), "lines": [first, last], "text": snippet})
    return undefined_refs, undefined_cites, overfull


def _check(out, id, rule, ok, severity="blocker", detail="", where=(), fix="author", unknown=False):
    out.append({"id": id, "rule": rule, "status": "unknown" if unknown else "pass" if ok else "fail",
                "severity": severity, "detail": detail, "where": [str(w)[:200] for w in list(where)[:8]], "fix": fix})


def headings(tex):
    """Every heading-like title in the body: sections, paragraphs, sn-jnl's \\bmhead and bold run-in heads."""
    body = uncomment(split(tex)[1])
    found = re.findall(r"\\(?:section|subsection|subsubsection|paragraph|bmhead)\*?\s*\{([^}]*)\}", body)
    found += re.findall(r"\\(?:textbf|noindent\\textbf)\{([^}]{3,80})\}", body)
    return [" ".join(plain(h).split()).rstrip(".:") for h in found]


def pdf_layout(pdf):
    """Columns, body font size and line numbers, read from the PDF itself (pages after the title page where possible)."""
    import pymupdf

    columns, sizes, numbered = [], Counter(), []
    with pymupdf.open(pdf) as doc:
        # the first half of the paper: the references at the end are set smaller than the body
        pages = [doc[i] for i in range(min(len(doc), max(2, (len(doc) + 1) // 2), 6))]
        for page in pages:
            width, lines = page.rect.width, []
            for block in page.get_text("dict")["blocks"]:
                for line in block.get("lines", []):
                    text = "".join(span["text"] for span in line["spans"]).strip()
                    for span in line["spans"]:
                        if len(span["text"].strip()) > 1:
                            sizes[round(span["size"] * 2) / 2] += len(span["text"])
                    lines.append((line["bbox"], text))
            prose = [box for box, text in lines if len(text) >= 25]
            left = sum(1 for box in prose if box[2] < width * 0.53)
            right = sum(1 for box in prose if box[0] > width * 0.47)
            columns.append(2 if left >= 6 and right >= 6 else 1)
            margin = [t for box, t in lines if re.fullmatch(r"\d{1,4}", t) and (box[2] < width * 0.13 or box[0] > width * 0.87)]
            numbered.append(len(margin) >= 15)
        author = (doc.metadata or {}).get("author") or ""
    return {"columns": Counter(columns).most_common(1)[0][0] if columns else None,
            "font_size": sizes.most_common(1)[0][0] if sizes else None,
            "line_numbers": sum(numbered) * 2 > len(numbered) if numbered else None, "author": author.strip()}


def _letters(text):
    text = unicodedata.normalize("NFKC", text)
    return re.sub(r"[^a-z]+", " ", text.lower())


def missing_from_pdf(tex, pdf_text):
    """Sentences of the source whose words never reach the PDF (eaten by a stray %, an unclosed environment, ...)."""
    body = uncomment(split(tex)[1])
    body = re.split(r"\\begin\{thebibliography\}|\\bibliography\{|\\printbibliography", body)[0]
    body = re.sub(r"\\begin\{(equation|align|table|figure|tabular)\*?\}.*?\\end\{\1\*?\}", " ", body, flags=re.S)
    # references, citations and maths print differently from their source, so they only split the text into runs
    body = re.sub(r"\\(?:cite[a-z]*|ref|cref|Cref|eqref|autoref|url|href)\*?(?:\[[^\]]*\])*\{[^}]*\}", " QQ ", body)
    shown = " ".join(_letters(re.sub(r"-\n", "", pdf_text)).split())
    sentences = [s for s in re.split(r"(?<=[.!?])\s+", " ".join(plain(body).split())) if len(s.split()) >= 10]
    missing, checked = [], 0
    for sentence in sentences:
        runs = [r.split() for r in re.split(r"\bqq\b|\bx\b", _letters(sentence))]
        run = max(runs, key=len)
        if len(run) < 6:
            continue
        checked += 1
        if " ".join(run[:6]) not in shown and " ".join(run[-6:]) not in shown:
            missing.append(sentence[:140])
    return missing, checked


def _inside_any_float(body, at):
    return any(m.start() <= at < m.end() for m in re.finditer(r"\\begin\{(figure|table)\*?\}.*?\\end\{\1\*?\}", body, re.S))


def float_placement(tex):
    """Figures and tables far from where the text first mentions them, or placed after the conclusion."""
    body = uncomment(split(tex)[1])
    end = re.search(r"\\appendix\b|\\begin\{thebibliography\}|\\bibliography\{|\\printbibliography", body)
    body = body[:end.start()] if end else body
    conclusion = re.search(r"\\section\*?\{[^}]*(?:conclu|summary|closing)[^}]*\}", body, re.I)
    breaks = [m.start() for m in re.finditer(r"\n\s*\n", body)]
    para = lambda at: sum(1 for b in breaks if b < at)  # noqa: E731
    problems = []
    for match in re.finditer(r"\\begin\{(figure|table)(\*?)\}(.*?)\\end\{\1\2\}", body, re.S):
        labels = re.findall(r"\\label\{([^}]*)\}", match.group(3))
        name = " ".join(plain(command_argument(match.group(3), "caption") or "")[:60].split()) or match.group(1)
        if conclusion and match.start() > conclusion.start():
            problems.append(f"{match.group(1)} '{name}' comes after the conclusion")
            continue
        mentions = [m.start() for label in labels for m in re.finditer(r"\\(?:ref|cref|Cref|autoref)\{[^}]*\b" + re.escape(label) + r"\b[^}]*\}", body)
                    if not match.start() <= m.start() < match.end() and not _inside_any_float(body, m.start())]
        if not mentions:
            continue
        gap = para(match.start()) - para(min(mentions))
        if gap < -3 or gap > 3:
            problems.append(f"{match.group(1)} '{name}' is {abs(gap)} paragraphs {'before' if gap < 0 else 'after'} its first mention")
    return problems


def check(tex, venue, pdf=None, log_text="", bib_keys=None, overlap=None, rules=None):
    """Every check for `venue` on this LaTeX text. pdf/log_text come from compiling exactly this text.

    rules: the venue's rules with this paper's accepted guideline and author layers on top (default: the venue's own).
    """
    rules, template = rules or rules_of(venue), template_of(venue)
    out = []
    head, body = split(tex)
    clean_body = uncomment(body)

    # --- the template itself -------------------------------------------------
    want_cls, have_cls = document_class(template), document_class(tex)
    _check(out, "document_class", "Uses the venue's document class and options", want_cls == have_cls,
           detail=f"needs \\documentclass[{','.join(want_cls[1])}]{{{want_cls[0]}}}" if want_cls != have_cls else "", fix="auto")
    missing = [l for l in preamble_lines(template) if l not in preamble_lines(tex) and not l.startswith("\\documentclass")]
    _check(out, "template_preamble", "Keeps every package and style file the template loads", not missing,
           detail=f"{len(missing)} line(s) of the template's preamble are missing" if missing else "", where=missing, fix="auto")
    template_packages = {p for l in preamble_lines(template) for p in re.findall(r"\{([^}]*)\}", l)}
    hacks = []
    for line in uncomment(tex).splitlines():
        package = re.match(r"\s*\\usepackage(?:\[[^\]]*\])?\{([^}]*)\}", line)
        if package and ({n.strip() for n in package.group(1).split(",")} & LAYOUT_PACKAGES) - template_packages:
            hacks.append(line.strip())
        elif LAYOUT_COMMANDS.search(line) and line.strip() not in uncomment(template):
            hacks.append(line.strip())
    _check(out, "layout_unchanged", "Does not change margins, spacing or fonts set by the template", not hacks,
           detail="Papers with altered margins or spacing can be rejected without review." if hacks else "", where=hacks, fix="auto")
    squeezes = NEGATIVE_SPACE.findall(clean_body)
    _check(out, "no_squeezing", "No negative spacing to squeeze text in", not squeezes, severity="warning",
           detail=f"{len(squeezes)} negative \\vspace" if squeezes else "", fix="auto")
    want_style = re.search(r"\\bibliographystyle\{[^}]*\}", template)
    have_style = re.search(r"\\bibliographystyle\{[^}]*\}", clean_body)
    if want_style:
        _check(out, "bibliography_style", "Uses the venue's reference style",
               bool(have_style) and have_style.group(0) == want_style.group(0),
               detail=f"needs {want_style.group(0)}" if not have_style or have_style.group(0) != want_style.group(0) else "", fix="auto")

    # --- length and page --------------------------------------------------------
    pages = rules.get("pages") or {}
    if pdf and Path(pdf).exists():
        total, main = latex.page_counts(pdf)
        counted = main if pages.get("counts") == "main" else total
        what = "pages before the references" if pages.get("counts") == "main" else "pages in all, references included"
        if pages.get("max"):
            over = counted > pages["max"]
            _check(out, "page_limit", f"At most {pages['max']} {what}" + (" (assumed)" if pages.get("assumed") else ""),
                   not over, detail=(f"{counted} {what}" + (f"; {pages['note']}" if pages.get("note") else "")),
                   fix="agent" if over else "author")
        if pages.get("min"):
            _check(out, "page_minimum", f"At least {pages['min']} {what}", counted >= pages["min"],
                   detail=f"{counted} {what}. Only new content from you can add length honestly.", fix="author")
        if rules.get("paper"):
            import pymupdf

            with pymupdf.open(pdf) as doc:
                size = (round(doc[0].rect.width), round(doc[0].rect.height))
            want = PAPER_SIZES[rules["paper"]]
            _check(out, "paper_size", f"{rules['paper'].upper()} paper", all(abs(a - b) <= 3 for a, b in zip(size, want)),
                   detail=f"page is {size[0]} x {size[1]} points", fix="auto")
        if rules.get("fonts_embedded"):
            import pymupdf

            loose = set()
            with pymupdf.open(pdf) as doc:
                for page in doc:
                    loose.update(f[3] for f in page.get_fonts() if f[1] == "n/a")
            _check(out, "fonts_embedded", "Every font is embedded in the PDF", not loose, where=sorted(loose),
                   detail="Submission systems such as IEEE PDF eXpress refuse PDFs with fonts that are not embedded." if loose else "")
        layout = pdf_layout(pdf)
        if rules.get("columns") and layout["columns"]:
            _check(out, "columns", f"{rules['columns']} column{'s' if rules['columns'] > 1 else ''}", layout["columns"] == rules["columns"],
                   detail=f"the PDF has {layout['columns']}" if layout["columns"] != rules["columns"] else "", fix="auto")
        if rules.get("font_size") and layout["font_size"]:
            _check(out, "font_size", f"Body text in {rules['font_size']}pt", abs(layout["font_size"] - rules["font_size"]) <= 0.5,
                   detail=f"body text is {layout['font_size']}pt", fix="auto")
        if rules.get("line_numbers") is not None and layout["line_numbers"] is not None:
            want = rules["line_numbers"]
            _check(out, "line_numbers", "Line numbers in the margin" if want else "No line numbers", layout["line_numbers"] == want,
                   detail=("Reviewers at this venue refer to line numbers; use the template's review option." if want else
                           "Line numbers belong to the review version only.") if layout["line_numbers"] != want else "", fix="author")
        if rules.get("anonymous") and layout["author"] and "anonym" not in layout["author"].lower():
            _check(out, "anonymous_pdf", "The PDF's hidden author field is empty", False, where=[layout["author"]],
                   detail="The PDF file itself names the authors (pdfauthor); reviewers can see it in the file's properties.", fix="auto")
        missing, total = missing_from_pdf(tex, latex.pdf_text(pdf))
        _check(out, "content_in_pdf", "Everything written in the source appears in the PDF", len(missing) <= max(1, total // 50),
               severity="blocker" if len(missing) > max(3, total // 10) else "warning", where=missing,
               detail=f"{len(missing)} of {total} sentences are not in the PDF; a stray % or an unclosed environment can hide text." if missing else "")
    else:
        _check(out, "page_limit", "Page limit", False, unknown=True, detail="The paper did not compile, so pages could not be counted.")

    # --- compiling cleanly ------------------------------------------------------
    refs, cites, overfull = log_problems(log_text, tex.splitlines()) if log_text else ([], [], [])
    if log_text:
        _check(out, "references_resolve", "Every \\ref points to a label", not refs, where=refs,
               detail="These show as ?? in the PDF." if refs else "")
        known = set(bib_keys or ())
        fixable = bool(known) and all(c not in known for c in cites)
        _check(out, "citations_resolve", "Every citation is in the reference list", not cites, where=cites,
               detail="These show as [?] in the PDF." if cites else "", fix="auto" if fixable else "author")
        wide = [o for o in overfull if o["points"] >= 10]
        _check(out, "within_margins", "No line or table runs into the margin", not wide, severity="blocker" if any(o["points"] >= 30 for o in wide) else "warning",
               detail=f"{len(wide)} place(s), widest {max(o['points'] for o in wide):.0f}pt" if wide else "",
               where=[f"{'table' if 'tabular' in o['text'] else 'text'}, line {o['lines'][0]}: {' '.join(plain(o['text']).split())[:120]}" for o in wide],
               fix="auto" if any("tabular" in o["text"] for o in wide) else "author")
    else:
        _check(out, "references_resolve", "References and citations resolve", False, unknown=True, detail="No LaTeX log to read.")

    # --- front matter -----------------------------------------------------------
    spec = rules.get("abstract") or {}
    abstract = abstract_of(tex)
    if abstract is None:
        _check(out, "abstract", "Has an abstract", False, detail="No abstract environment found.")
    else:
        count = len(words(abstract))
        low, high = spec.get("min_words"), spec.get("max_words")
        if low or high:
            ok = (not low or count >= low) and (not high or count <= high)
            span = f"{low}-{high}" if low and high else f"at most {high}" if high else f"at least {low}"
            _check(out, "abstract_length", f"Abstract of {span} words", ok, detail=f"{count} words",
                   fix="agent" if high and count > high else "author")
        if spec.get("citations") is False:
            cited = re.findall(r"\\cite[a-z]*\*?(?:\[[^\]]*\])*\{[^}]*\}", abstract)
            _check(out, "abstract_no_citations", "No citations in the abstract", not cited, where=cited, fix="agent")
        if spec.get("one_paragraph"):
            paragraphs = [p for p in re.split(r"\n\s*\n|\\par\b", abstract.strip()) if p.strip()]
            _check(out, "abstract_one_paragraph", "Abstract is one paragraph", len(paragraphs) <= 1, severity="warning",
                   detail=f"{len(paragraphs)} paragraphs" if len(paragraphs) > 1 else "", fix="auto")
    spec = rules.get("keywords")
    if spec:
        found = keywords_of(tex)
        low, high = spec.get("min") or 1, spec.get("max")
        if found is None:
            _check(out, "keywords", f"{low}{'-' + str(high) if high else '+'} keywords", False, detail="No keywords found.", fix="agent")
        else:
            ok = len(found) >= low and (not high or len(found) <= high)
            _check(out, "keywords", f"{low}{'-' + str(high) if high else '+'} keywords", ok, detail=f"{len(found)}: " + ", ".join(found),
                   fix="auto" if high and len(found) > high else "agent")

    # --- anonymity --------------------------------------------------------------
    if rules.get("anonymous"):
        want, have = author_block(template), author_block(tex)
        named = have is not None and " ".join((have or "").split()) != " ".join((want or "").split()) and "anonymous" not in (have or "").lower()
        _check(out, "anonymous_authors", "Author names hidden for double-blind review", not named,
               detail="The author block names people; reviewers must not see who wrote the paper." if named else "",
               where=[" ".join(plain(have or "").split())[:160]] if named else [], fix="auto")
        thanks = [t for t in section_titles(tex) if re.search(r"acknowledg", t, re.I)] + (["ack environment"] if environment(clean_body, "ack") else [])
        _check(out, "no_acknowledgements", "No acknowledgements in the review version", not thanks, where=thanks,
               detail="Acknowledgements can identify the authors; add them back for the camera-ready version." if thanks else "", fix="auto")
        links = re.findall(r"(?:github|gitlab)\.com/[A-Za-z0-9_.-]+", clean_body)
        links = [l for l in links if not re.search(r"anonymous", l, re.I)]
        _check(out, "anonymous_links", "No links that identify the authors", not links, where=links, severity="warning",
               detail="Use an anonymised repository (for example anonymous.4open.science) for review." if links else "")
        own = re.findall(r"[^.]*\b(?:our|my) (?:previous|prior|earlier) (?:work|paper|study)[^.]*\\cite[^.]*\.", plain_sentences(clean_body))
        _check(out, "third_person_self_citation", "Own earlier work cited in the third person", not own, severity="warning", where=own,
               detail="'Our previous work [3]' tells reviewers who you are." if own else "")

    else:
        have = " ".join(plain(author_block(tex) or "").split())
        placeholder = not have or have == " ".join(plain(author_block(template) or "").split()) or \
            re.search(r"\b(first|second) author\b|anonymous|ambitious ai researcher", have, re.I)
        _check(out, "authors_named", "Names the authors and their affiliations", not placeholder, severity="warning",
               detail=("The author block is still a placeholder: " + have[:120] + ". Ignore this if the venue reviews anonymously.")
               if placeholder else "")

    # --- tables and figures -----------------------------------------------------
    items = floats(tex)
    wrong_place, vertical, uncaptioned, unreferenced = [], [], [], []
    references = set(re.findall(r"\\(?:ref|cref|Cref|autoref|eqref)\{([^}]*)\}", clean_body))
    references = {k.strip() for group in references for k in group.split(",")}
    for item in items:
        text = uncomment(item["text"])
        caption = text.find("\\caption")
        content = min([i for i in (text.find("\\begin{tabular"), text.find("\\includegraphics"), text.find("\\begin{tabularx"),
                                   text.find("\\resizebox")) if i >= 0] or [-1])
        name = " ".join(plain(command_argument(text, "caption") or "")[:70].split()) or item["kind"]
        if caption < 0:
            uncaptioned.append(f"{item['kind']}: {name}")
        elif content >= 0:
            want = rules.get("table_captions") if item["kind"] == "table" else rules.get("figure_captions")
            if want == "above" and caption > content or want == "below" and caption < content:
                wrong_place.append(f"{item['kind']} '{name}': caption should be {want}")
        if item["kind"] == "table" and rules.get("vertical_rules") is False:
            for spec_text in re.findall(r"\\begin\{tabular\*?\}(?:\{[^}]*\})?\{([^}]*)\}", text):
                if "|" in spec_text:
                    vertical.append(f"table '{name}'")
        labels = re.findall(r"\\label\{([^}]*)\}", text)
        if labels and not set(labels) & references:
            unreferenced.append(f"{item['kind']} '{name}'")
        elif not labels:
            unreferenced.append(f"{item['kind']} '{name}' (no label)")
    _check(out, "captions", "Every table and figure has a caption", not uncaptioned, where=uncaptioned)
    if rules.get("table_captions") or rules.get("figure_captions"):
        _check(out, "caption_placement", "Table captions above, figure captions below" if rules.get("table_captions") == "above" else "Figure captions below",
               not wrong_place, severity="warning", where=wrong_place, fix="auto")
    if rules.get("vertical_rules") is False:
        _check(out, "table_rules", "Tables use horizontal rules only", not vertical, severity="warning", where=vertical, fix="auto")
    _check(out, "floats_referenced", "Every table and figure is referred to in the text", not unreferenced, severity="warning",
           where=unreferenced, fix="agent" if unreferenced else "author", detail="Reviewers notice figures the text never mentions." if unreferenced else "")
    misplaced = float_placement(tex)
    _check(out, "float_placement", "Each table and figure sits near its first mention, before the conclusion", not misplaced,
           severity="warning", where=misplaced, fix="auto",
           detail="Reviewers should not have to page back and forth for a figure." if misplaced else "")
    if rules.get("figures_folder"):
        outside = [p for p in re.findall(r"\\includegraphics(?:\[[^\]]*\])?\{([^}]*)\}", clean_body) if not p.startswith("figures/")]
        _check(out, "figures_folder", "Figures are in the figures/ folder", not outside, severity="warning", where=outside, fix="author")

    # --- structure and statements -----------------------------------------------
    titles = section_titles(tex)
    absent = [s.split("|")[0] for s in rules.get("sections") or [] if not any(re.search(s, t, re.I) for t in titles)]
    _check(out, "sections", "Has the sections reviewers expect", not absent, severity="warning",
           detail="Missing: " + ", ".join(absent) if absent else "", where=titles if absent else [])
    order = [next((i for i, t in enumerate(titles) if re.search(s, t, re.I)), None) for s in rules.get("sections") or []]
    order = [(i, s.split("|")[0]) for i, s in zip(order, rules.get("sections") or []) if i is not None]
    swapped = [f"{b[1]} comes before {a[1]}" for a, b in zip(order, order[1:]) if b[0] < a[0]]
    _check(out, "section_order", "Sections in the usual order", not swapped, severity="warning", where=swapped, fix="author",
           detail="Reviewers expect " + " → ".join(s.split("|")[0] for s in rules.get("sections") or []) + "." if swapped else "")
    if rules.get("disclosure"):
        stated = any(DISCLOSURE_TITLE.search(t) for t in titles) or bool(re.search(
            r"\\(?:section|paragraph|subsection)\*?\{[^}]*(?:disclos|declaration|use of ai|generative ai)", clean_body, re.I))
        stated = stated and bool(AI_WORDS.search(clean_body))
        _check(out, "ai_disclosure", "States how AI tools were used", stated, fix="auto",
               detail="" if stated else "The venue asks authors to describe any use of large language models.")
    wanted = rules.get("statements") or []
    if wanted:
        have = [h.lower() for h in headings(tex)]
        missing = [STATEMENTS.get(w, [w.replace("_", " ").capitalize()])[0] for w in wanted
                   if not any(h.startswith(a.lower()) for a in STATEMENTS.get(w, [w.replace("_", " ")]) for h in have)]
        _check(out, "declarations", "Has every declaration the venue requires", not missing, where=missing, fix="auto",
               detail=("Missing: " + ", ".join(missing) + ". Journals return papers without them. Write 'Not applicable' where one does not apply.")
               if missing else "")
    todo = PLACEHOLDER.findall(clean_body)
    _check(out, "no_placeholders", "No [TODO] placeholders left", not todo, where=todo,
           detail=f"{len(todo)} placeholder(s) mark details only you can give." if todo else "")
    limits = rules.get("limits") or {}
    counted = {"figures": len([f for f in items if f["kind"] == "figure"]), "tables": len([f for f in items if f["kind"] == "table"]),
               "references": len({k.strip() for g in re.findall(r"\\cite[a-z]*\*?(?:\[[^\]]*\])*\{([^}]*)\}", clean_body) for k in g.split(",")}),
               "title_words": len(words(command_argument(tex, "title") or ""))}
    for name, limit in limits.items():
        if limit and name in counted:
            label = name.replace("_", " ")
            _check(out, f"max_{name}", f"At most {limit} {label}", counted[name] <= limit, detail=f"{counted[name]} {label}")
    if rules.get("similarity_max"):
        if overlap and overlap.get("ok"):
            score = overlap.get("score") or 0
            _check(out, "similarity", f"Similarity below {rules['similarity_max']}%", score < rules["similarity_max"],
                   detail=f"Prove's overlap check: {score}%. The venue uses its own checker (often iThenticate), which can report more.",
                   fix="agent", severity="blocker")
        else:
            _check(out, "similarity", f"Similarity below {rules['similarity_max']}%", False, unknown=True,
                   detail="Not measured on this version yet: run the text overlap check.")
    return out


def plain_sentences(body):
    return " ".join(body.split())


def summary(checks):
    failed = [c for c in checks if c["status"] == "fail"]
    return {"blockers": sum(1 for c in failed if c["severity"] == "blocker"),
            "warnings": sum(1 for c in failed if c["severity"] == "warning"),
            "unknown": sum(1 for c in checks if c["status"] == "unknown"),
            "passed": sum(1 for c in checks if c["status"] == "pass")}


def compile_and_check(source_dir, tex, venue, bib_keys=None, overlap=None, name="format_check", rules=None):
    """Compile this exact text beside the paper, then check it. The trial files are removed afterwards."""
    source_dir = Path(source_dir)
    (source_dir / f"{name}.tex").write_text(tex, encoding="utf-8")
    try:
        pdf, error = latex.compile_tex(source_dir, name, lenient=True)
        log_path = source_dir / f"{name}.log"
        log_text = log_path.read_text(encoding="utf-8", errors="replace") if log_path.exists() else ""
        checks = check(tex, venue, pdf, log_text, bib_keys, overlap, rules)
        if not pdf:
            _check(checks, "compiles", "The paper compiles", False, detail=(error or "")[:300])
        pages = latex.page_counts(pdf) if pdf else None
        return checks, pages
    finally:
        for path in source_dir.glob(f"{name}.*"):
            path.unlink(missing_ok=True)


def measure(run_dir, venue=None):
    """The lab instrument: check the paper a run folder holds against its venue."""
    from ..lab import load, version_of
    from ..revise import Paper, sources
    from . import venue_of_run

    paper = Paper(run_dir)
    tex = paper.tex()
    venue = venue or venue_of_run(run_dir, tex)
    if not venue:  # nothing to check against; recorded as such so nobody waits for it
        return {"venue": None, "venue_name": "", "checks": [], "pages": None, "blockers": 0, "warnings": 0, "unknown": 0, "passed": 0,
                "note": "This paper does not use a built-in venue template, so there are no rules to check it against."}
    overlap = load(run_dir).get("overlap")
    if overlap and overlap.get("version") != version_of(tex):
        overlap = None
    from .requirements import effective
    rules = effective(run_dir, venue)
    checks, pages = compile_and_check(paper.source.parent, tex, venue, set(sources.entries(paper.bib())), overlap, rules=rules)
    return {"venue": venue, "venue_name": rules.get("venue", venue), "rules_source": rules.get("source", ""), "layers": rules.get("layers", []),
            "pages": {"total": pages[0], "main": pages[1]} if pages else None, "checks": checks, **summary(checks)}
