"""Fast drafting: every section is written at the same time, then put into the template.

One model answer for a whole paper takes minutes on free models; one answer per section, all at once, takes as
long as the longest section. Each writer sees the whole outline and is told what the other sections cover, so
they do not repeat each other; a short pass afterwards makes terms consistent across sections.
"""
import json
import re
from concurrent.futures import ThreadPoolExecutor

from .. import log, textutil
from ..figures_in_tex import _score
from ..llm import get_router
from ..prompts.universal import UNIVERSAL_NO_LEAKAGE_PROMPT
from .facts import RULE, STYLE
from .writing import citation_library

WRITTEN_ELSEWHERE = ("abstract", "introduction", "related work", "background and related work", "literature review")
PLACEHOLDER_WORDS = 40  # a template section with fewer words than this is a placeholder to replace
BIB = re.compile(r"\n[ \t]*\{[ \t]*\n[ \t]*\\small|\\bibliographystyle|\\bibliography\{|\\begin\{thebibliography\}|\\appendix\b|\\end\{document\}")
SECTION = re.compile(r"\\section\*?\{((?:[^{}]|\{[^{}]*\})*)\}")

SECTION_PROMPT = """You are writing ONE section of a research paper; other writers are writing the other sections at the same time.

Write the section "{title}" following its plan below, in LaTeX: start with \\section{{{title}}} (keep its label if one is
given) and use \\subsection for its parts. No preamble, no \\begin{{document}}, nothing outside this section.

Rules:
- {rule}
- Numbers come only from the experimental log, copied exactly. Build tables from it with booktabs (\\toprule, \\midrule, \\bottomrule).
- Cite only keys from the reference library, as \\cite{{key}}, and say about a cited paper only what its abstract says.
- {figures}
- Do not repeat what the other sections cover (listed below); refer to them instead ("Section~\\ref{{...}}" only for labels you were given).
- Use the terms of the outline consistently. Dense, objective, technical style; no filler or hype.

--- THE WHOLE OUTLINE (your section is "{title}") ---
{outline}

--- PLAN FOR YOUR SECTION ---
{plan}

--- LABELS OF THE OTHER SECTIONS ---
{labels}

--- METHOD NOTES ---
{idea}

--- EXPERIMENTAL LOG (the only source of numbers) ---
{log}

{library}

Return the section in a ```latex block.
""" + "\n" + UNIVERSAL_NO_LEAKAGE_PROMPT

FRONT_PROMPT = """Write the title and abstract of a research paper from its outline and notes. The abstract is one paragraph
of 150 to 220 words: the problem, what was done, the main results with their exact numbers from the log, and why it matters.
{rule}

--- OUTLINE ---
{outline}

--- METHOD NOTES ---
{idea}

--- EXPERIMENTAL LOG ---
{log}

Respond with JSON only: {{"title": "...", "abstract": "LaTeX text of the abstract, no \\\\begin{{abstract}}"}}"""

CONSISTENCY_PROMPT = """These sections of one paper were written separately. Find only these problems:
1. the same thing called by different names in different sections (choose the name the outline uses);
2. the same sentence or claim stated twice in different sections (shorten the later one).
Do not change numbers, citations, math or meaning. At most 10 edits; none if there is nothing to fix.

--- OUTLINE TERMS ---
{terms}

--- SECTIONS (LaTeX) ---
{body}

Respond with JSON only: {{"edits": [{{"find": "<text copied EXACTLY from the sections>", "replace": "<new text>"}}]}}"""


def norm(title):
    return re.sub(r"[^a-z ]", "", re.sub(r"^[\d.\s]+", "", title.lower())).strip()


def to_write(outline):
    """The sections of the outline that the fast path writes in parallel."""
    return [s for s in outline.get("section_plan", []) if norm(s.get("section_title", "")) not in WRITTEN_ELSEWHERE]


def assign_figures(sections, figures):
    """{section title: [figures]}: each figure goes to the one section it fits best, charts to results-like sections."""
    homes = {s["section_title"]: [] for s in sections}
    if not sections:
        return homes
    results = next((s for s in sections if re.search(r"experiment|result|evaluat", norm(s["section_title"]))), sections[-1])
    method = next((s for s in sections if re.search(r"method|approach|system|design|architecture|framework", norm(s["section_title"]))), sections[0])
    for figure in figures:
        scored = sorted(((_score(json.dumps(s), figure), i) for i, s in enumerate(sections)), reverse=True)
        best = sections[scored[0][1]] if scored and scored[0][0] >= 3 else None
        if best is None:
            diagram = re.search(r"diagram|workflow|architecture|pipeline|overview|design", figure["name"] + " " + figure["caption"], re.I)
            best = method if diagram else results
        homes[best["section_title"]].append(figure)
    return homes


def _labels(tex):
    return [f"{t}: {lab}" for t, lab in re.findall(r"\\section\*?\{([^}]*)\}\s*\\label\{([^}]*)\}", tex)]


def _section_label(template, title):
    found = re.search(r"\\section\*?\{" + re.escape(title) + r"\}\s*(\\label\{[^}]*\})", template, re.I)
    return found.group(1) if found else ""


def _parse_section():
    def parse(text):
        tex = (textutil.parse_latex(text) or text).strip()
        # the venue numbers headings itself: "3. Methodology" would print as "3 3. Methodology"
        tex = re.sub(r"(\\(?:sub)*section\*?\{)\s*\d+(?:\.\d+)*\.?\s+", r"\1", tex)
        if "\\begin{document}" in tex:
            tex = tex.split("\\begin{document}", 1)[1].split("\\end{document}", 1)[0]
        start = SECTION.search(tex)
        if not start or len(re.findall(r"[A-Za-z]{3,}", tex)) < 60:
            return None
        return tex[start.start():].strip()
    return parse


def _parse_front(text):
    data = textutil.parse_json(text)
    if isinstance(data, dict) and str(data.get("title", "")).strip() and len(str(data.get("abstract", "")).split()) >= 60:
        return {"title": " ".join(str(data["title"]).split()), "abstract": str(data["abstract"]).strip()}
    return None


def write_section(section, outline, template, idea, notes, citation_map, figures):
    router = get_router()
    title = section["section_title"]
    label = _section_label(template, title)
    if figures:
        listing = "; ".join(f"figures/{f['name']} (caption: {f['caption']})" for f in figures)
        rule = (f"Include these figures here, each in a figure environment with \\includegraphics[width=\\linewidth] and a caption, "
                f"and refer to each in the text: {listing}")
    else:
        rule = "Do not include any figures; they are placed in other sections."
    prompt = SECTION_PROMPT.format(
        title=title, rule=RULE + "\n" + STYLE, figures=rule, outline=json.dumps(outline.get("section_plan", []), indent=1)[:12000],
        plan=json.dumps(section, indent=1) + (f"\nUse this label after the \\section line: {label}" if label else ""),
        labels="\n".join(_labels(template)) or "(none)", idea=idea, log=notes, library=citation_library(citation_map))
    return router.generate("writer", [prompt], temperature=0.6, parse=_parse_section())


def write_front(outline, idea, notes):
    prompt = FRONT_PROMPT.format(rule=RULE + "\n" + STYLE, outline=json.dumps(outline.get("section_plan", []), indent=1)[:12000], idea=idea, log=notes)
    return get_router().generate("writer", [prompt], temperature=0.4, parse=_parse_front)


def _masked(text):
    """The text with every comment blanked out, same length, so positions still match."""
    return re.sub(r"(?<!\\)%[^\n]*", lambda m: " " * len(m.group(0)), text)


def _blocks(body):
    """[(start, end, title, words, label)] of each \\section in the document body, ending at the next section or the
    bibliography. Commented-out lines never count."""
    plain = _masked(body)
    stops = [m.start() for m in SECTION.finditer(plain)]
    out = []
    for i, start in enumerate(stops):
        limit = stops[i + 1] if i + 1 < len(stops) else len(body)
        bib = BIB.search(plain, start + 1, limit)
        end = bib.start() if bib else limit
        text = SECTION.sub("", plain[start:end], count=1)
        words = len(re.findall(r"[A-Za-z]{2,}", re.sub(r"\\[a-zA-Z]+\*?(\{[^}]*\})?", " ", text)))
        label = re.search(r"\\label\{[^}]*\}", plain[start:end])
        out.append((start, end, SECTION.match(plain, start)[1], words, label.group(0) if label else ""))
    return out


def _with_label(section, label):
    """A written section keeps the template's label, so \\ref from other sections still works."""
    head = SECTION.search(section)
    if not label or re.match(r"\s*\\label\{", section[head.end():]):
        return section
    return section[: head.end()] + "\n" + label + section[head.end():]


def assemble(draft, sections, front=None):
    """The draft with its placeholder sections replaced by the written ones (in outline order) and the front filled in."""
    head, sep, rest = draft.partition("\\begin{document}")
    if not sep:
        raise ValueError("the draft has no \\begin{document}")
    ends = [m.start() for m in re.finditer(r"\\end\{document\}", _masked(rest))]
    body, tail = (rest[: ends[-1]], rest[ends[-1] + len("\\end{document}"):]) if ends else (rest, None)
    blocks = _blocks(body)
    drop = [b for b in blocks if b[3] < PLACEHOLDER_WORDS and norm(b[2]) not in WRITTEN_ELSEWHERE]
    kept_titles = {norm(b[2]) for b in blocks if b not in drop}
    labels = {norm(b[2]): b[4] for b in drop}
    new = [_with_label(s, labels.get(norm(SECTION.search(s)[1]), "")) for s in sections if norm(SECTION.search(s)[1]) not in kept_titles]
    at = drop[0][0] if drop else (blocks[-1][1] if blocks else len(body))
    insert = "\n\n".join(new) + "\n\n"
    pieces, cursor = [], 0
    for start, end, *_ in sorted(drop):
        pieces.append(body[cursor:start])
        if start == at:
            pieces.append(insert)
        cursor = end
    pieces.append(body[cursor:])
    body = "".join(pieces) if drop else body[:at] + "\n" + insert + body[at:]
    if front:
        body = _fill_front(body, front)
        head = _fill_title(head, front)
    return head + sep + body + ("\\end{document}" + tail if tail is not None else "")


def _fill_front(body, front):
    abstract = re.search(r"(\\begin\{abstract\})(.*?)(\\keywords\{.*?\}\s*)?(\\end\{abstract\})", body, re.S)
    if abstract and len(abstract.group(2).split()) < 30:
        body = body[: abstract.start(2)] + "\n" + front["abstract"] + "\n" + body[abstract.end(2):]
    return _fill_title(body, front)


def _fill_title(text, front):
    for command in ("title", "titlerunning"):
        text = re.sub(r"\\" + command + r"\{My Title\}", lambda m, command=command: f"\\{command}{{{front['title']}}}", text)
    return text


def _parse_edits(text):
    data = textutil.parse_json(text)
    return data["edits"] if isinstance(data, dict) and isinstance(data.get("edits"), list) else None


def make_consistent(tex, written, outline):
    """Small exact edits for terms that differ between sections. Numbers and citations may not change."""
    from ..revise.reviser import apply_edits
    from ..revise.sources import cited_keys, numbers

    terms = sorted({t for s in outline.get("section_plan", []) for t in re.findall(r"[A-Z][A-Za-z0-9-]{2,}(?: [A-Z][A-Za-z0-9-]+)*", json.dumps(s))})[:80]
    try:
        edits = get_router().generate("fast", [CONSISTENCY_PROMPT.format(terms=", ".join(terms), body="\n\n".join(written))],
                                      temperature=0, parse=_parse_edits)
    except Exception as exc:  # noqa: BLE001 - consistency is a nicety; the draft stands without it
        log(f"   consistency pass skipped: {str(exc)[:120]}")
        return tex
    safe = [e for e in edits[:10] if isinstance(e, dict) and e.get("find") and e.get("replace")
            and numbers(str(e["find"])) == numbers(str(e["replace"])) and cited_keys(str(e["find"])) == cited_keys(str(e["replace"]))]
    new, applied, _ = apply_edits(tex, safe)
    if applied:
        log(f"   made {len(applied)} term(s) consistent across sections")
    return new


def write_all(outline, draft_job, template, idea, notes, citation_map, figures):
    """(draft with every section, the written sections). `draft_job` is a callable returning the intro/related draft."""
    sections = to_write(outline)
    homes = assign_figures(sections, figures)
    log(f"   writing {len(sections)} section(s), the title and abstract, and the introduction at the same time")
    with ThreadPoolExecutor(max(len(sections) + 2, 2)) as pool:
        intro = pool.submit(draft_job)
        front = pool.submit(write_front, outline, idea, notes)
        jobs = [pool.submit(write_section, s, outline, template, idea, notes, citation_map, homes[s["section_title"]]) for s in sections]
        written = [job.result() for job in jobs]
        draft = intro.result()
        try:
            top = front.result()
        except Exception as exc:  # noqa: BLE001 - the introduction writer usually sets a title; the abstract can be revised later
            log(f"   title and abstract not written separately: {str(exc)[:120]}")
            top = None
    return assemble(draft, written, top), written
