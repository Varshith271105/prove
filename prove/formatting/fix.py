"""The template fixer: repairs desk-check failures without changing what the paper says.

Mechanical repairs (auto) are plain text transformations: restore the template's preamble, remove margin and
spacing hacks, fit wide tables to the column, put captions where the venue wants them, hide authors for
double-blind review, add the AI-use statement a venue requires. Model repairs (agent) shorten text to fit
the page limit or the abstract's word limit, and write missing keywords, under these gates:
  - nothing new: no number, citation or claim that the paper did not already contain
  - nothing lost: every number, citation, label, section, table and figure is still there (trimming only)
  - the result compiles, and no check that passed before fails afterwards
A change that fails any gate is thrown away and the paper stays as it was.
"""
import re

from .. import latex, log, textutil
from ..revise import reviser
from . import check as desk, template_of

NUMBER = re.compile(r"(?<![\w.])\d+(?:[.,]\d+)*(?:\.\d+)?")
CITE = re.compile(r"\\cite[a-z]*\*?(?:\[[^\]]*\])*\{([^}]*)\}")

DISCLOSURE = {
    "heading": "Disclosure of AI Use",
    "text": ("The authors used Prove, a writing tool built on large language models, to draft and revise the text of "
             "this paper from their own notes, results and figures. The authors reviewed every statement, number and "
             "reference, and take full responsibility for the content."),
}


# --- helpers ----------------------------------------------------------------------

def numbers(tex):
    return {n.replace(",", "") for n in NUMBER.findall(desk.plain(desk.split(tex)[1]))}


def cite_keys(tex):
    return {k.strip() for group in CITE.findall(tex) for k in group.split(",") if k.strip()}


def counts(tex):
    body = desk.split(tex)[1]
    return [len(re.findall(p, body)) for p in (r"\\section\b", r"\\subsection\b", r"\\begin\{table", r"\\begin\{figure",
                                                r"\\label\{", r"\\begin\{equation", r"\\includegraphics")]


def lost(old, new):
    """What a change removed that it must not: numbers, citations, labels, sections, tables, figures."""
    problems = []
    gone = numbers(old) - numbers(new)
    if gone:
        problems.append("dropped the numbers " + ", ".join(sorted(gone)[:6]))
    gone = cite_keys(old) - cite_keys(new)
    if gone:
        problems.append("dropped citations " + ", ".join(sorted(gone)[:6]))
    if any(n < o for n, o in zip(counts(new), counts(old))):
        problems.append("removed a section, table, figure, equation or label")
    return problems


def added(old, new):
    problems = []
    extra = numbers(new) - numbers(old)
    if extra:
        problems.append("added the numbers " + ", ".join(sorted(extra)[:6]))
    extra = cite_keys(new) - cite_keys(old)
    if extra:
        problems.append("added citations " + ", ".join(sorted(extra)[:6]))
    return problems


def claim_problem(paper, old, new):
    """Why a model-written layout change says something new, or None. The same check as every content edit: numbers,
    analyses and claims must come from the notes or the paper as it was. A paper without notes (imported) is checked
    against itself, so a change may only restate it."""
    from ..agents import facts
    from ..llm import LLMError

    try:
        found = facts.problems(old, new, (paper.notes() or "") + "\n\n" + old)
    except LLMError:
        return "the fact check could not run"
    return ("it added something not in your notes: " + "; ".join(found[:3])) if found else None


def _replace_braced_command(tex, name, value):
    match = re.search(r"\\" + name + r"\*?(?:\[[^\]]*\])?\s*\{", tex)
    if not match:
        return tex
    inner = desk.braced(tex, match.end() - 1)
    end = match.end() + len(inner) + 1
    return tex[:match.end()] + value + tex[end - 1:]


# --- mechanical repairs -----------------------------------------------------------

def restore_template(tex, venue):
    return latex.enforce_template(template_of(venue), tex)


def remove_layout_hacks(tex):
    head, body = desk.split(tex)
    lines = []
    for line in body.splitlines(keepends=True):
        if desk.LAYOUT_COMMANDS.search(desk.uncomment(line)):
            stripped = desk.LAYOUT_COMMANDS.sub("", line)
            if not stripped.strip() or stripped.strip().startswith("{"):
                continue
        lines.append(line)
    body = "".join(lines)
    body = re.sub(r"\\vspace\*?\{\s*-[^}]*\}", "", body)
    return head + "\\begin{document}" + body if head else body


def fit_wide_tables(tex, overfull):
    """Scale tables whose lines run into the margin down to the column width."""
    if "graphicx" not in desk.split(tex)[0] and "\\usepackage{graphicx}" not in tex:
        return tex, 0
    lines = tex.splitlines(keepends=True)
    offsets, at = [], 0
    for line in lines:
        offsets.append(at)
        at += len(line)
    fixed = 0
    for item in sorted(overfull, key=lambda o: -o["lines"][0]):
        row = min(item["lines"][0], len(offsets)) - 1
        start = offsets[row]
        begin = tex.rfind("\\begin{tabular", 0, start + len(lines[row]))
        if begin < 0:
            continue
        end = tex.find("\\end{tabular", begin)
        if end < 0 or end + 20 < start:  # the long line is not inside this table
            continue
        end = tex.find("}", end) + 1
        before = tex[max(0, begin - 40):begin]
        if "resizebox" in before:
            continue
        table = tex[begin:end]
        tex = tex[:begin] + "\\resizebox{\\linewidth}{!}{%\n" + table + "%\n}" + tex[end:]
        fixed += 1
    return tex, fixed


def one_paragraph_abstract(tex):
    def join(match):
        inner = match.group(2)
        keywords = re.search(r"\\keywords\s*\{", inner)
        text, rest = (inner[:keywords.start()], inner[keywords.start():]) if keywords else (inner, "")
        text = re.sub(r"\n\s*\n+", "\n", text.strip())
        text = re.sub(r"\\par\b", " ", text)
        return match.group(1) + "\n" + text + "\n" + rest + match.group(3)

    return re.sub(r"(\\begin\{abstract\})(.*?)(\\end\{abstract\})", join, tex, count=1, flags=re.S)


def place_captions(tex, rules):
    """Move each float's caption (and the label after it) above or below its content."""
    def move(match):
        kind, star, text = match.group(1), match.group(2), match.group(3)
        want = rules.get("table_captions") if kind == "table" else rules.get("figure_captions")
        caption = re.search(r"\\caption\s*(?:\[[^\]]*\])?\s*\{", text)
        if not want or not caption:
            return match.group(0)
        inner = desk.braced(text, caption.end() - 1)
        end = caption.end() + len(inner) + 1  # past the closing brace
        label = re.match(r"\s*\\label\{[^}]*\}", text[end:])
        if label:
            end += label.end()
        block = text[caption.start():end].strip()
        rest = text[:caption.start()] + text[end:]
        anchors = [i for i in (rest.find("\\begin{tabular"), rest.find("\\includegraphics"), rest.find("\\resizebox")) if i >= 0]
        if not anchors:
            return match.group(0)
        content = min(anchors)
        if want == "above" and caption.start() < content or want == "below" and caption.start() > content:
            return match.group(0)
        if want == "above":
            line_start = rest.rfind("\n", 0, content) + 1
            rest = rest[:line_start] + block + "\n" + rest[line_start:]
        else:
            close = max(rest.rfind("\\end{tabular"), rest.rfind("\\includegraphics"))
            line_end = rest.find("\n", close)
            line_end = len(rest) if line_end < 0 else line_end
            rest = rest[:line_end] + "\n" + block + rest[line_end:]
        rest = re.sub(r"\n\s*\n", "\n", rest)
        return f"\\begin{{{kind}{star}}}{rest}\\end{{{kind}{star}}}"

    head, body = desk.split(tex)
    body = re.sub(r"\\begin\{(table|figure)(\*?)\}(.*?)\\end\{\1\2\}", move, body, flags=re.S)
    return head + "\\begin{document}" + body


def horizontal_rules_only(tex):
    booktabs = "booktabs" in desk.split(tex)[0]

    def table(match):
        spec, inner = match.group(2).replace("|", ""), match.group(4)
        if booktabs:
            rules = list(re.finditer(r"\\hline", inner))
            for n, rule in reversed(list(enumerate(rules))):
                word = "\\toprule" if n == 0 else "\\bottomrule" if n == len(rules) - 1 else "\\midrule"
                inner = inner[:rule.start()] + word + inner[rule.end():]
        return f"{match.group(1)}{{{spec}}}{match.group(3)}{inner}"

    return re.sub(r"(\\begin\{tabular\*?\}(?:\{[^}]*\})?)\{([^}]*)\}(\s*)(.*?)(?=\\end\{tabular)", table, tex, flags=re.S)


def trim_keywords(tex, high):
    found = desk.keywords_of(tex) or []
    keep = ", ".join(found[:high])
    body = desk.split(tex)[1]
    for env in ("IEEEkeywords", "keywords"):
        if f"\\begin{{{env}}}" in body:
            return re.sub(r"(\\begin\{" + env + r"\}).*?(\\end\{" + env + r"\})", lambda m: f"{m.group(1)}\n{keep}\n{m.group(2)}", tex, count=1, flags=re.S)
    return _replace_braced_command(tex, "keywords", keep)


def anonymise_authors(tex, venue):
    want = desk.author_block(template_of(venue))
    if want is None:
        want = "Anonymous Authors"
    return _replace_braced_command(tex, "author", want)


def clear_pdf_author(tex):
    """Empty the PDF's author field, which hyperref fills from \\author or pdfauthor and file viewers show."""
    tex = re.sub(r"pdfauthor\s*=\s*\{(?!Anonymous\})[^{}]*\}\s*,?", "", tex)
    line = "\\AtBeginDocument{\\ifdefined\\hypersetup\\hypersetup{pdfauthor={Anonymous}}\\fi}"
    if line in tex or "\\begin{document}" not in tex:
        return tex
    return tex.replace("\\begin{document}", line + "\n\\begin{document}", 1)


def place_floats(tex):
    """Move each figure or table that sits far from its first mention to just after the paragraph that mentions it."""
    head, sep, body = tex.partition("\\begin{document}")
    if not sep:
        return tex
    for _ in range(12):  # one float per pass: every move shifts the offsets
        cut = re.search(r"\\appendix\b|\\begin\{thebibliography\}|\\bibliography\{|\\printbibliography", body)
        main = body[:cut.start()] if cut else body
        conclusion = re.search(r"\\section\*?\{[^}]*(?:conclu|summary|closing)[^}]*\}", main, re.I)
        breaks = [m.start() for m in re.finditer(r"\n\s*\n", main)]
        para = lambda at, breaks=breaks: sum(1 for b in breaks if b < at)  # noqa: E731
        moved = False
        for match in re.finditer(r"[ \t]*\\begin\{(figure|table)(\*?)\}(.*?)\\end\{\1\2\}[ \t]*\n?", main, re.S):
            labels = re.findall(r"\\label\{([^}]*)\}", match.group(3))
            mentions = [m.start() for label in labels
                        for m in re.finditer(r"\\(?:ref|cref|Cref|autoref)\{[^}]*\b" + re.escape(label) + r"\b[^}]*\}", main)
                        if not match.start() <= m.start() < match.end() and not desk._inside_any_float(main, m.start())]
            if not mentions:
                continue
            first = min(mentions)
            late = conclusion and match.start() > conclusion.start() and first < conclusion.start()
            if not late and -3 <= para(match.start()) - para(first) <= 3:
                continue
            end = next((b for b in breaks if b > first), len(main))
            block = match.group(0).strip() + "\n"
            without = main[:match.start()] + main[match.end():]
            at = end - (len(match.group(0)) if match.start() < end else 0)
            main = without[:at] + "\n\n" + block + without[at:]
            body = main + (body[cut.start():] if cut else "")
            moved = True
            break
        if not moved:
            break
    return head + sep + body


def remove_acknowledgements(tex):
    tex = re.sub(r"\\begin\{ack\}.*?\\end\{ack\}\s*", "", tex, flags=re.S)
    return re.sub(r"\\section\*?\{\s*Acknowledg[^}]*\}.*?(?=\\section|\\bibliography|\\begin\{thebibliography\}|\\appendix|\\end\{document\})",
                  "", tex, flags=re.S | re.I)


def add_disclosure(tex):
    block = f"\\section*{{{DISCLOSURE['heading']}}}\n{DISCLOSURE['text']}\n\n"
    for anchor in (r"\\bibliographystyle\{", r"\\bibliography\{", r"\\begin\{thebibliography\}", r"\\end\{document\}"):
        match = re.search(anchor, tex)
        if match:
            return tex[:match.start()] + block + tex[match.start():]
    return tex


def add_declarations(tex, wanted):
    """A Declarations section with a heading for each missing statement and a placeholder only the authors can fill."""
    have = [h.lower() for h in desk.headings(tex)]
    missing = [w for w in wanted if not any(h.startswith(a.lower()) for a in desk.STATEMENTS.get(w, [w]) for h in have)]
    if not missing:
        return tex
    lines = "\n\n".join(f"\\paragraph{{{desk.STATEMENTS.get(w, [w.replace('_', ' ').capitalize()])[0]}}} "
                         f"[TODO: your {desk.STATEMENTS.get(w, [w])[0].lower()} statement, or 'Not applicable.']" for w in missing)
    block = ("\\section*{Declarations}\n" if not any(h.startswith("declarations") for h in have) else "") + lines + "\n\n"
    for anchor in (r"\\bibliographystyle\{", r"\\bibliography\{", r"\\begin\{thebibliography\}", r"\\end\{document\}"):
        match = re.search(anchor, tex)
        if match:
            return tex[:match.start()] + block + tex[match.start():]
    return tex


def strip_unknown(tex, bib_keys):
    return latex.strip_unknown_citations(tex, set(bib_keys))[0]


def mechanical(tex, venue, rules, checks, bib_keys=(), overfull=()):
    """Apply every mechanical repair the failed checks call for. Returns (tex, what was done)."""
    failed = {c["id"]: c for c in checks if c["status"] == "fail" and c["fix"] == "auto"}
    done = []

    def step(ids, func, what):
        nonlocal tex
        if any(i in failed for i in ids):
            new = func(tex)
            if new != tex:
                tex = new
                done.append(what)

    step(("document_class", "template_preamble", "bibliography_style", "layout_unchanged", "columns", "font_size"), lambda t: restore_template(t, venue),
         "restored the template's class, packages and reference style")
    step(("layout_unchanged", "no_squeezing", "columns", "font_size"), remove_layout_hacks, "removed margin, spacing and negative-space changes")
    if "within_margins" in failed:
        new, n = fit_wide_tables(tex, overfull)
        if n:
            tex = new
            done.append(f"scaled {n} wide table(s) to the column width")
    step(("abstract_one_paragraph",), one_paragraph_abstract, "joined the abstract into one paragraph")
    step(("caption_placement",), lambda t: place_captions(t, rules), "moved captions to where the venue wants them")
    step(("table_rules",), horizontal_rules_only, "replaced vertical table rules with horizontal ones")
    if "keywords" in failed and (rules.get("keywords") or {}).get("max"):
        step(("keywords",), lambda t: trim_keywords(t, rules["keywords"]["max"]), f"kept the first {rules['keywords']['max']} keywords")
    step(("anonymous_authors",), lambda t: anonymise_authors(t, venue), "replaced author names with the venue's anonymous placeholder")
    step(("anonymous_pdf",), clear_pdf_author, "emptied the author field hidden in the PDF file")
    step(("float_placement",), place_floats, "moved figures and tables next to where the text first mentions them")
    step(("no_acknowledgements",), remove_acknowledgements, "removed the acknowledgements (add them back for the camera-ready version)")
    step(("citations_resolve",), lambda t: strip_unknown(t, bib_keys), "removed citations that are not in the reference list")
    step(("ai_disclosure",), add_disclosure, "added an AI-use statement (read it and make sure it is true)")
    step(("declarations",), lambda t: add_declarations(t, rules.get("statements") or []),
         "added a Declarations section with a placeholder for each statement you must write")
    return tex, done


# --- model repairs -------------------------------------------------------------------

TRIM = """This research paper is {over} too long for the venue. Shorten it by tightening wordy sentences:
cut repetition, filler, hedging piled on hedging, and restatements of what a table or figure already shows.

Rules:
- Keep every number, citation (\\cite{{...}}), reference (\\ref{{...}}), label, equation, table and figure.
- Keep every claim and every limitation the paper states; only say them in fewer words.
- Add nothing: no new facts, numbers or claims.
- Never touch the preamble, the title, captions' numbers, or LaTeX environments.
- Each edit replaces one to three whole sentences with a shorter version of the same sentences.

--- PAPER (LaTeX) ---
{tex}

Respond with JSON only:
{{"edits": [{{"find": "<sentences copied EXACTLY from the paper>", "replace": "<the same content, shorter>"}}]}}
Make {count} edits, choosing the sentences where most words can go.
"""

ABSTRACT = """Rewrite this research paper's abstract so it {goal}.
Keep its claims and numbers; add nothing that is not already in the abstract or the paper.
Write plain prose in the paper's voice, one paragraph, no LaTeX commands except math.

--- ABSTRACT NOW ({words} words) ---
{abstract}

--- PAPER (for reference only) ---
{body}

Respond with JSON only: {{"abstract": "<the new abstract>"}}
"""

KEYWORDS = """Choose {low} to {high} keywords for this research paper, as authors would for indexing.
Use only terms that appear in the title, abstract or text. Most specific first.

--- TITLE AND ABSTRACT ---
{front}

Respond with JSON only: {{"keywords": ["...", "..."]}}
"""


def _parse(field):
    def parse(text):
        data = textutil.parse_json(text)
        return data if isinstance(data, dict) and data.get(field) else None
    return parse


def trim(tex, over_pages, router, count=8):
    proposal = router.generate("reflection", [TRIM.format(over=f"{over_pages} page(s)", tex=tex, count=count)],
                               temperature=0.2, parse=_parse("edits"))
    edits = [e for e in proposal["edits"] if isinstance(e, dict)
             and len(str(e.get("replace", ""))) < len(str(e.get("find", "")))]
    new, applied, dropped = reviser.apply_edits(tex, edits)
    return new, applied, dropped


def rewrite_abstract(tex, rules, router, citations=False):
    spec = rules.get("abstract") or {}
    abstract = desk.abstract_of(tex)
    count = len(desk.words(abstract))
    goals = []
    if spec.get("max_words") and count > spec["max_words"]:
        target = spec["max_words"] - 10
        goals.append(f"has between {max(spec.get('min_words') or 0, target - 25)} and {target} words")
    if citations:
        goals.append("contains no citations (name nothing that needs a reference)")
    prompt = ABSTRACT.format(goal=" and ".join(goals), words=count, abstract=abstract.strip(),
                             body=desk.split(tex)[1][:12000])
    text = router.generate("reflection", [prompt], temperature=0.2, parse=_parse("abstract"))["abstract"].strip()
    if "\\cite" in text or re.search(r"\\(?!%|&|_|\$)[a-zA-Z]+", re.sub(r"\$[^$]*\$", "", text)):
        return None, "the new abstract contains LaTeX commands or citations"
    if added(abstract, text):
        return None, "the new abstract " + "; ".join(added(abstract, text))
    words = len(desk.words(text))
    if spec.get("max_words") and words > spec["max_words"] or spec.get("min_words") and words < spec["min_words"]:
        return None, f"the new abstract has {words} words"
    start = tex.find(abstract)
    return tex[:start] + "\n" + text + "\n" + tex[start + len(abstract):], f"rewrote the abstract ({count} to {words} words)"


def write_keywords(tex, rules, router):
    spec = rules["keywords"]
    title = desk.command_argument(tex, "title") or ""
    front = desk.plain(title) + "\n\n" + desk.plain(desk.abstract_of(tex) or "")
    found = router.generate("reflection", [KEYWORDS.format(low=spec.get("min") or 3, high=spec.get("max") or 6, front=front)],
                            temperature=0.2, parse=_parse("keywords"))["keywords"]
    text = " ".join(desk.plain(desk.split(tex)[1]).lower().split())
    keep = [k.strip() for k in found if isinstance(k, str) and k.strip()
            and all(w in text for w in re.findall(r"[a-z0-9]+", k.lower()))][: spec.get("max") or 6]
    if len(keep) < (spec.get("min") or 1):
        return None, "too few of the suggested keywords appear in the paper"
    listing = ", ".join(keep)
    body = desk.split(tex)[1]
    if spec.get("style") == "keyword":
        joined = " \\sep ".join(k.strip() for k in listing.split(","))
        if "\\begin{keyword}" in body:
            return re.sub(r"(\\begin\{keyword\}).*?(\\end\{keyword\})", lambda m: f"{m.group(1)}\n{joined}\n{m.group(2)}", tex, count=1, flags=re.S), f"keywords: {listing}"
        return tex.replace("\\end{abstract}", f"\\end{{abstract}}\n\n\\begin{{keyword}}\n{joined}\n\\end{{keyword}}", 1), f"keywords: {listing}"
    if spec.get("style") == "IEEEkeywords":
        if "\\begin{IEEEkeywords}" in body:
            return re.sub(r"(\\begin\{IEEEkeywords\}).*?(\\end\{IEEEkeywords\})", lambda m: f"{m.group(1)}\n{listing}\n{m.group(2)}", tex, count=1, flags=re.S), f"keywords: {listing}"
        return tex.replace("\\end{abstract}", f"\\end{{abstract}}\n\n\\begin{{IEEEkeywords}}\n{listing}\n\\end{{IEEEkeywords}}", 1), f"keywords: {listing}"
    if desk.command_argument(body, "keywords") is not None:
        return _replace_braced_command(tex, "keywords", listing), f"keywords: {listing}"
    return tex.replace("\\end{abstract}", f"\\keywords{{{listing}}}\n\\end{{abstract}}", 1), f"keywords: {listing}"


REFER = """Some figures and tables of this research paper are never referred to in its text.
For each one, pick the ONE sentence of the main text (not a caption) that discusses what it shows, so a
reference to it can be added at the end of that sentence. Copy the sentence exactly as it is in the paper.
If no sentence discusses it, give an empty sentence.

{items}

--- PAPER (LaTeX) ---
{tex}

Respond with JSON only: {{"refs": [{{"n": <number>, "sentence": "<sentence copied exactly>"}}]}}
"""


def unreferenced(tex):
    """Figures and tables no \\ref points to: [{kind, label, caption, at}]."""
    body = desk.uncomment(desk.split(tex)[1])
    cited = {k.strip() for g in re.findall(r"\\(?:ref|cref|Cref|autoref)\{([^}]*)\}", body) for k in g.split(",")}
    out = []
    for item in desk.floats(tex):
        labels = re.findall(r"\\label\{([^}]*)\}", item["text"])
        caption = desk.command_argument(item["text"], "caption")
        if caption is not None and not set(labels) & cited:
            out.append({"kind": item["kind"], "label": labels[0] if labels else None,
                        "caption": " ".join(desk.plain(caption).split())[:200]})
    return out


def refer_to_floats(tex, router, word_figure="Fig."):
    """Add a reference to each figure or table the text never mentions, at the sentence that discusses it."""
    missing = unreferenced(tex)
    if not missing:
        return None, "nothing to do"
    for n, item in enumerate(missing):
        if not item["label"]:  # give it a label right after its caption
            label = f"{'fig' if item['kind'] == 'figure' else 'tab'}:auto{n + 1}"
            for match in re.finditer(r"\\caption\s*\{", tex):
                if " ".join(desk.plain(desk.braced(tex, match.end() - 1)).split())[:200] == item["caption"]:
                    end = match.end() + len(desk.braced(tex, match.end() - 1)) + 1
                    tex = tex[:end] + f"\\label{{{label}}}" + tex[end:]
                    break
            item["label"] = label
    listing = "\n".join(f"{i + 1}. {m['kind']}: {m['caption']}" for i, m in enumerate(missing))
    answer = router.generate("reflection", [REFER.format(items=listing, tex=desk.split(tex)[1][:60000])],
                             temperature=0.1, parse=_parse("refs"))
    head, body = desk.split(tex)
    placed = []
    for ref in answer["refs"]:
        try:
            item = missing[int(ref.get("n")) - 1]
        except (TypeError, ValueError, IndexError):
            continue
        sentence = str(ref.get("sentence") or "").strip()
        pattern = reviser._pattern(sentence)
        if not pattern or len(sentence) < 20:
            continue
        hits = [h for h in pattern.finditer(body) if not _inside_float(body, h.start())]
        if len(hits) != 1:
            continue
        hit = hits[0]
        name = word_figure if item["kind"] == "figure" else "Table"
        text = hit.group(0)
        stop = re.search(r"[.!?]\s*$", text)
        insert = f" ({name}~\\ref{{{item['label']}}})"
        new_text = text[:stop.start()] + insert + text[stop.start():] if stop else text + insert
        body = body[:hit.start()] + new_text + body[hit.end():]
        placed.append(f"{name.rstrip('.')} '{item['caption'][:50]}'")
    if not placed:
        return None, "no sentence that discusses them could be placed"
    return head + "\\begin{document}" + body, "referred to " + ", ".join(placed) + " in the text"


def _inside_float(body, at):
    begin = max(body.rfind("\\begin{figure", 0, at), body.rfind("\\begin{table", 0, at))
    end = max(body.rfind("\\end{figure", 0, at), body.rfind("\\end{table", 0, at))
    return begin > end


# --- landing a change ---------------------------------------------------------------

def try_change(paper, venue, old, new, before, bib_keys, overlap, check_loss=True, rules=None):
    """Compile and check `new`. Returns ((checks after, pdf), None) when it may be kept, else (None, why not).

    check_loss is off only for the mechanical repairs, which may remove acknowledgements or citations to nothing.
    """
    problems = added(old, new) + (lost(old, new) if check_loss else [])
    if problems:
        return None, "the change " + "; ".join(problems)
    pdf, error = paper.compile(new)
    if not pdf:
        return None, f"the paper did not compile: {error}"
    log_path = pdf.with_suffix(".log")
    log_text = log_path.read_text(encoding="utf-8", errors="replace") if log_path.exists() else ""
    after = desk.check(new, venue, pdf, log_text, bib_keys, overlap, rules)
    was = {c["id"]: c["status"] for c in before}
    # placeholders are added on purpose (declarations, details only the authors know); they stay on the author's list
    broke = [c["rule"] for c in after if c["status"] == "fail" and was.get(c["id"]) == "pass" and c["id"] != "no_placeholders"]
    if broke:
        return None, "it broke: " + "; ".join(broke)
    return (after, pdf), None


def run(run_dir, venue=None, router=None, use_models=True):
    """Fix what can be fixed. Every kept change is published and saved as a version. Returns decisions."""
    from ..lab import load, save
    from ..revise import Paper, snapshot, sources
    from . import venue_of_run
    from .requirements import effective

    paper = Paper(run_dir)
    venue = venue or venue_of_run(run_dir, paper.tex())
    if not venue:
        return [{"kind": "stopped", "text": "This paper does not use a built-in venue template."}]
    rules = effective(run_dir, venue)
    bib_keys = set(sources.entries(paper.bib()))
    decisions = []

    def say(kind, text, **extra):
        decisions.append({"kind": kind, "text": text, **extra})
        log(f"   {kind}: {text}")

    def measure_now():
        report = load(run_dir)
        overlap = report.get("overlap") if (report.get("overlap") or {}).get("version") == paper.version() else None
        checks, pages = desk.compile_and_check(paper.source.parent, paper.tex(), venue, bib_keys, overlap, rules=rules)
        save(run_dir, "template", paper.version(), {"at": 0, "seconds": 0, "ok": True, "venue": venue, "venue_name": rules.get("venue", venue),
                                                     "rules_source": rules.get("source", ""), "layers": rules.get("layers", []), "checks": checks,
                                                     "pages": {"total": pages[0], "main": pages[1]} if pages else None, **desk.summary(checks)})
        return checks, overlap

    def keep(new, label, checks_after_pdf, what):
        _, pdf = checks_after_pdf
        paper.publish(new, pdf)
        snapshot(paper, f"Template checker: {label}", by="formatter", note="; ".join(what))
        say("accepted", "; ".join(what))

    try:
        snapshot(paper, "Before template fixes", by="author")
        checks, overlap = measure_now()
        old = paper.tex()
        _, _, overfull = desk.log_problems(_last_log(paper, old), old.splitlines())
        new, what = mechanical(old, venue, rules, checks, bib_keys, [o for o in overfull if o["points"] >= 10])
        if what:
            result, problem = try_change(paper, venue, old, new, checks, bib_keys, overlap, check_loss=False, rules=rules)
            if problem:
                say("rejected", f"Mechanical repairs not kept: {problem}", attempted=what)
            else:
                keep(new, "layout repairs", result, what)
                checks, overlap = measure_now()
        failed = {c["id"]: c for c in checks if c["status"] == "fail"}
        if use_models and router is None:
            from ..llm import get_router

            router = get_router()
        if use_models and "abstract_length" in failed and failed["abstract_length"]["fix"] == "agent" or \
                use_models and "abstract_no_citations" in failed:
            old = paper.tex()
            new, what = rewrite_abstract(old, rules, router, citations="abstract_no_citations" in failed)
            if new is None:
                say("rejected", f"Abstract not rewritten: {what}")
            else:
                result, problem = (None, "it changed more than the abstract") if lost_beyond_abstract(old, new) else \
                    (None, claim) if (claim := claim_problem(paper, old, new)) else \
                    try_change(paper, venue, old, new, checks, bib_keys, overlap, rules=rules)
                if problem:
                    say("rejected", f"Abstract not rewritten: {problem}")
                else:
                    keep(new, "abstract", result, [what])
                    checks, overlap = measure_now()
            failed = {c["id"]: c for c in checks if c["status"] == "fail"}
        if use_models and "keywords" in failed and failed["keywords"]["fix"] == "agent":
            old = paper.tex()
            new, what = write_keywords(old, rules, router)
            if new is None:
                say("rejected", f"Keywords not written: {what}")
            else:
                result, problem = try_change(paper, venue, old, new, checks, bib_keys, overlap, rules=rules)
                if problem:
                    say("rejected", f"Keywords not written: {problem}")
                else:
                    keep(new, "keywords", result, [what])
                    checks, overlap = measure_now()
            failed = {c["id"]: c for c in checks if c["status"] == "fail"}
        if use_models and "floats_referenced" in failed:
            old = paper.tex()
            cls = latex.split_document(template_of(venue))[0]
            new, what = refer_to_floats(old, router, "Fig." if re.search(r"IEEEtran|svproc|llncs", cls) else "Figure")
            if new is None:
                say("rejected", f"Figures not referred to: {what}")
            else:
                claim = claim_problem(paper, old, new)
                result, problem = (None, claim) if claim else try_change(paper, venue, old, new, checks, bib_keys, overlap, rules=rules)
                if problem:
                    say("rejected", f"Figures not referred to: {problem}")
                else:
                    keep(new, "figure references", result, [what])
                    checks, overlap = measure_now()
            failed = {c["id"]: c for c in checks if c["status"] == "fail"}
        for _ in range(3):
            if not use_models or "page_limit" not in failed:
                break
            pages = rules["pages"]
            total, main = latex.page_counts(paper.pdf_path)
            counted = main if pages.get("counts") == "main" else total
            over = counted - pages["max"]
            old = paper.tex()
            new, applied, _ = trim(old, over, router, count=6 + 6 * over)
            if not applied:
                say("rejected", "Trimming proposed nothing that could be placed in the text")
                break
            claim = claim_problem(paper, old, new)
            result, problem = (None, claim) if claim else try_change(paper, venue, old, new, checks, bib_keys, overlap, rules=rules)
            if problem:
                say("rejected", f"Trim not kept: {problem}")
                break
            saved = len(old) - len(new)
            keep(new, "shortened to fit", result, [f"tightened {len(applied)} passage(s), {saved} characters shorter"])
            checks, overlap = measure_now()
            failed = {c["id"]: c for c in checks if c["status"] == "fail"}
        left = [c for c in checks if c["status"] == "fail"]
        for c in left:
            if c["fix"] == "author" or c["id"] in ("similarity",):
                say("noted", f"For you: {c['rule']}" + (f" ({c['detail']})" if c["detail"] else ""), check=c["id"])
    finally:
        paper.tidy()
    return decisions


def lost_beyond_abstract(old, new):
    return desk.split(old)[1].split("\\end{abstract}", 1)[-1] != desk.split(new)[1].split("\\end{abstract}", 1)[-1]


def _last_log(paper, tex):
    """The LaTeX log of compiling exactly this text (compiles it)."""
    paper.compile(tex)
    path = paper.source.parent / "revise_candidate.log"
    text = path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""
    paper.tidy()
    return text
