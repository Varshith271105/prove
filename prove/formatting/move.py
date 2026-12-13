"""Moving a paper to another venue: the same paper, laid out in the new venue's template, as a new paper.

The original is never changed. What moves as it is: title, abstract, keywords, every section, table, figure,
equation, citation and the reference list. What the new venue decides: class, packages, reference style,
author block, page size and columns. Then the template fixer runs on the result (page limit, abstract
length, keywords, anonymity, AI-use statement), and what only the authors can do goes on their list.
"""
import json
import re
import shutil
import time
from pathlib import Path

from ..llm import LLMError
from .. import latex, log
from . import TEMPLATES, check as desk, rules_of, template_dir, template_of, venue_of_run
from .fix import _replace_braced_command

ANONYMOUS = re.compile(r"anonymous|ambitious ai researcher|first author|second author", re.I)
BIB_COMMANDS = re.compile(r"\\bibliographystyle\{|\\bibliography\{|\\begin\{thebibliography\}|\\printbibliography")
CREF_NAMES = {"fig": "Fig.", "tab": "Table", "sec": "Section", "eq": "Eq.", "alg": "Algorithm", "app": "Appendix"}


class MoveError(Exception):
    pass


# --- reading the paper ------------------------------------------------------------

def authors_of(tex):
    """[(name, affiliation)] in the order the paper lists them; [] when the paper is anonymous."""
    tex = desk.uncomment(tex)
    found = []
    names = re.findall(r"\\IEEEauthorblockN\{", tex)
    if names:
        for match in re.finditer(r"\\IEEEauthorblockN\{", tex):
            name = desk.braced(tex, match.end() - 1)
            after = tex[match.end() + len(name):]
            affil = re.match(r"\s*\}?\s*\\IEEEauthorblockA\{", after)
            text = desk.braced(after, affil.end() - 1) if affil else ""
            found.append((_clean(name), _clean(text.replace("\\\\", ", "))))
    elif re.search(r"\\affiliation\s*\[", tex):  # elsarticle: \author[1,2]{Name} and \affiliation[1]{organization={...}}
        places = {}
        for m in re.finditer(r"\\affiliation\s*\[([^\]]*)\]\s*\{", tex):
            inner = desk.braced(tex, m.end() - 1)
            values = re.findall(r"=\s*\{([^{}]*)\}", inner) or [inner]
            places[m.group(1).strip()] = _clean(", ".join(values))
        for m in re.finditer(r"\\author\s*(?:\[([^\]]*)\])?\s*\{", tex):
            label = (m.group(1) or "").split(",")[0].strip()
            name = _clean(desk.braced(tex, m.end() - 1))
            if name:
                found.append((name, places.get(label, "")))
    else:
        block = desk.command_argument(tex, "author") or ""
        institutes = [_clean(i) for i in re.split(r"\\and\b", desk.command_argument(tex, "institute") or "") if _clean(i)]
        if institutes:
            for part in re.split(r"\\and\b", block):
                marks = re.findall(r"\\inst\{([^}]*)\}", part)
                index = int(marks[0].split(",")[0]) - 1 if marks and marks[0].split(",")[0].strip().isdigit() else 0
                name = _clean(re.sub(r"\\inst\{[^}]*\}", "", part))
                if name:
                    found.append((name, institutes[min(index, len(institutes) - 1)]))
        elif block and "\\thanks" in block and not re.search(r"\\[Aa]nd\b|\\\\", block):
            # IEEE journal style: "A, B, and C\thanks{A and B are with X.}"
            where = _clean(" ".join(re.findall(r"\\thanks\{([^}]*)\}", block)))
            names = re.split(r",\s*(?:and\s+)?|\s+and\s+", _clean(re.sub(r"\\thanks\{[^}]*\}", "", block)))
            found += [(n.strip(), where) for n in names if n.strip()]
        elif block:
            for part in re.split(r"\\And\b|\\AND\b|\\and\b", block):
                lines = [_clean(l) for l in part.split("\\\\") if _clean(l)]
                if lines:
                    found.append((lines[0], ", ".join(l for l in lines[1:] if "@" not in l)))
    if not found or all(ANONYMOUS.search(name) for name, _ in found):
        return []
    return found


def _clean(text):
    text = re.sub(r"\\(?:textit|textbf|emph|textrm|small|footnotesize|tt|texttt)\b\s*", "", text)
    text = re.sub(r"\\thanks\{[^}]*\}", "", text)
    return " ".join(re.sub(r"[{}]|\\[a-zA-Z]+|\\\\|~", " ", text).replace(" ,", ",").split()).strip(" ,")


def parts_of(tex):
    """Title, abstract, keywords, main text and anything after the reference list (appendices)."""
    head, body = desk.split(tex)
    title = desk.command_argument(tex, "title")
    abstract = desk.abstract_of(tex)
    keywords = desk.keywords_of(tex) or []
    starts = [m.end() for m in re.finditer(r"\\end\{IEEEkeywords\}|\\end\{abstract\}|\\maketitle", body)]
    start = max(starts) if starts else 0
    end_doc = body.rfind("\\end{document}")
    end_doc = len(body) if end_doc < 0 else end_doc
    bib = BIB_COMMANDS.search(body, start)
    main = body[start:bib.start() if bib else end_doc]
    after = ""
    if bib:
        tail = body[bib.start():end_doc]
        tail = re.sub(r"\\begin\{thebibliography\}.*?\\end\{thebibliography\}", "", tail, flags=re.S)
        tail = re.sub(r"\\bibliographystyle\{[^}]*\}|\\bibliography\{[^}]*\}|\\printbibliography", "", tail)
        after = tail.strip()
    return {"title": (title or "").strip(), "abstract": (abstract or "").strip(), "keywords": keywords,
            "main": main.strip("\n"), "after": after}


def bib_authors(bib):
    """{key: [surnames]} from a .bib file."""
    out = {}
    for entry in re.split(r"\n\s*(?=@)", "\n" + bib):
        key = re.match(r"\s*@\w+\{\s*([^,\s]+)\s*,", entry)
        field = re.search(r"(?<!\w)author\s*=\s*[{\"](.+?)[}\"]\s*,?\s*(?:\n|$)", entry, re.I | re.S)
        if key and field:
            names = [n.strip() for n in re.split(r"\s+and\s+", " ".join(field.group(1).split())) if n.strip()]
            out[key.group(1)] = [re.sub(r"[{}\\]", "", n.split(",")[0] if "," in n else n.split()[-1]) for n in names]
    return out


# --- converting -------------------------------------------------------------------

def defines(venue, package):
    """Whether the venue's template or style files load a package."""
    folder = template_dir(venue)
    for path in list(folder.glob("*.sty")) + list(folder.glob("*.cls")) + list(folder.glob("*.tex")):
        if re.search(r"\\(?:usepackage|RequirePackage)(?:\[[^\]]*\])?\{[^}]*\b" + package + r"\b", path.read_text(encoding="utf-8", errors="replace")):
            return True
    return False


def convert_citations(text, venue, surnames):
    if rules_of(venue).get("citations") == "author-year":
        return re.sub(r"\\cite(\[[^\]]*\])?\{", r"\\citep\1{", text)
    if defines(venue, "natbib"):
        return text

    def narrative(match):
        keys = [k.strip() for k in match.group(2).split(",")]
        people = surnames.get(keys[0], [])
        who = people[0] + " et al." if len(people) > 2 else " and ".join(people) if people else ""
        return (who + "~" if who else "") + f"\\cite{{{match.group(2)}}}"

    text = re.sub(r"\\citet(\[[^\]]*\])?\{([^}]*)\}", narrative, text)
    text = re.sub(r"\\citeauthor\{([^}]*)\}", lambda m: (lambda p: p[0] + " et al." if len(p) > 2 else " and ".join(p))(surnames.get(m.group(1).split(",")[0].strip(), ["?"])), text)
    return re.sub(r"\\cite[pt]\*?(\[[^\]]*\])?\{", r"\\cite\1{", text)


def convert_crefs(text, venue):
    if defines(venue, "cleveref"):
        return text

    def one(match):
        labels = [l.strip() for l in match.group(2).split(",")]
        prefix = labels[0].split(":")[0] if ":" in labels[0] else ""
        name = CREF_NAMES.get(prefix, "")
        refs = ", ".join(f"\\ref{{{l}}}" for l in labels)
        return f"{name}~{refs}" if name else refs

    return re.sub(r"\\(cref|Cref)\{([^}]*)\}", one, text)


def convert_floats(text, two_columns, figures_dir):
    """Figures and tables for the new number of columns."""
    def image_ratio(path):
        for candidate in (figures_dir / Path(path).name, figures_dir.parent / path):
            if candidate.exists():
                try:
                    import pymupdf

                    with pymupdf.open(candidate) as doc:
                        rect = doc[0].rect
                        return rect.width / max(rect.height, 1)
                except Exception:  # noqa: BLE001 - an unreadable image keeps its size
                    return None
        return None

    def figure(match):
        star, inner = match.group(1), match.group(2)
        image = re.search(r"\\includegraphics(?:\[[^\]]*\])?\{([^}]*)\}", inner)
        if two_columns and not star:
            ratio = image_ratio(image.group(1)) if image else None
            if ratio and ratio >= 1.6:
                inner = re.sub(r"(\\includegraphics\[[^\]]*width=)[^,\]]+", r"\1\\textwidth", inner)
                return f"\\begin{{figure*}}{inner}\\end{{figure*}}"
            inner = re.sub(r"(\\includegraphics\[[^\]]*width=)[^,\]]+", r"\1\\linewidth", inner)
            return f"\\begin{{figure}}{inner}\\end{{figure}}"
        if not two_columns and star:
            inner = re.sub(r"(\\includegraphics\[[^\]]*width=)[^,\]]+", r"\1\\textwidth", inner)
            return f"\\begin{{figure}}{inner}\\end{{figure}}"
        if not two_columns and not star:
            inner = re.sub(r"(\\includegraphics\[[^\]]*width=)\\(?:linewidth|columnwidth)", r"\g<1>0.75\\linewidth", inner)
        return f"\\begin{{figure{star}}}{inner}\\end{{figure{star}}}"

    text = re.sub(r"\\begin\{figure(\*?)\}(.*?)\\end\{figure\1\}", figure, text, flags=re.S)
    if not two_columns:
        text = re.sub(r"\\begin\{table\*\}(.*?)\\end\{table\*\}", r"\\begin{table}\1\\end{table}", text, flags=re.S)
    return text


def widen_tables(tex, overfull, limit=40):
    """Tables that overflow a column by more than `limit` points span both columns instead."""
    lines = tex.splitlines(keepends=True)
    starts, at = [], 0
    for line in lines:
        starts.append(at)
        at += len(line)
    spans = []
    for item in overfull:
        if item["points"] < limit:
            continue
        row = min(item["lines"][0], len(starts)) - 1
        position = starts[row]
        begin = tex.rfind("\\begin{table}", 0, position + len(lines[row]))
        end = tex.find("\\end{table}", begin)
        if begin >= 0 and end + 12 >= position and (begin, end) not in spans:
            spans.append((begin, end))
    for begin, end in sorted(spans, reverse=True):
        tex = tex[:begin] + "\\begin{table*}" + tex[begin + len("\\begin{table}"):end] + "\\end{table*}" + tex[end + len("\\end{table}"):]
    return tex, len(spans)


def author_block(venue, people):
    """The venue's author block for these people; the venue's placeholder when anonymous or unknown."""
    rules = rules_of(venue)
    template = template_of(venue)
    if rules.get("anonymous") or not people:
        return None
    cls = latex.split_document(template)[0]
    if "IEEEtran" in cls and re.search(r"\\documentclass\[[^\]]*\bjournal\b", cls):
        # IEEE journals: names in \author, where everyone works in one footnote
        names = [n for n, _ in people]
        listed = names[0] if len(names) == 1 else ", ".join(names[:-1]) + (", and " if len(names) > 2 else " and ") + names[-1]
        groups = {}
        for n, a in people:
            if a:
                groups.setdefault(a, []).append(n)
        where = " ".join(f"{' and '.join(ns)} {'is' if len(ns) == 1 else 'are'} with {a}." for a, ns in groups.items())
        return listed + (f"\n\\thanks{{{where}}}" if where else "")
    if "elsarticle" in cls:
        places = list(dict.fromkeys(a for _, a in people if a))
        authors = "\n".join(f"\\author[{places.index(a) + 1}]{{{n}}}" if a else f"\\author{{{n}}}" for n, a in people)
        return {"elsarticle": authors + "\n" + "\n".join(f"\\affiliation[{i}]{{organization={{{a}}}}}" for i, a in enumerate(places, 1))}
    if "IEEEtran" in cls:
        groups = {}
        for n, a in people:  # people who share an affiliation share a block
            groups.setdefault(a, []).append(n)
        return "\n\\and\n".join(f"\\IEEEauthorblockN{{{', '.join(ns)}}}\n\\IEEEauthorblockA{{{a or ' '}}}" for a, ns in groups.items())
    if "svproc" in cls or "llncs" in cls:
        places = list(dict.fromkeys(a for _, a in people if a)) or ["Institute"]
        names = " \\and ".join(f"{n}\\inst{{{places.index(a) + 1 if a in places else 1}}}" for n, a in people)
        return {"author": names, "institute": " \\and ".join(places),
                "authorrunning": people[0][0].split()[-1] + (" et al." if len(people) > 1 else "")}
    return " \\And ".join(f"{n}\\\\\n{a}" if a else n for n, a in people)


def assemble(parts, venue, people, surnames, figures_dir):
    """The new LaTeX text: the venue's template filled with the paper's parts."""
    rules, template = rules_of(venue), template_of(venue)
    head, body = latex.split_document(template)

    main = convert_floats(convert_crefs(convert_citations(parts["main"], venue, surnames), venue),
                          rules.get("columns") == 2, figures_dir)
    after = convert_citations(parts["after"], venue, surnames)
    abstract = convert_citations(parts["abstract"], venue, surnames)

    # abstract and keywords
    spec = rules.get("keywords") or {}
    keywords = ", ".join(parts["keywords"])
    inner = abstract
    if spec.get("style") == "keywords" and keywords:
        inner += f"\n\\keywords{{{keywords}}}"
    body = re.sub(r"(\\begin\{abstract\}).*?(\\end\{abstract\})", lambda m: f"{m.group(1)}\n{inner}\n{m.group(2)}", body, count=1, flags=re.S)
    if spec.get("style") == "keyword":  # elsarticle: \begin{keyword} a \sep b \end{keyword}
        if parts["keywords"]:
            joined = " \\sep ".join(parts["keywords"])
            body = re.sub(r"(\\begin\{keyword\}).*?(\\end\{keyword\})",
                          lambda m: f"{m.group(1)}\n{joined}\n{m.group(2)}", body, count=1, flags=re.S)
        else:
            body = re.sub(r"\\begin\{keyword\}.*?\\end\{keyword\}\s*", "", body, count=1, flags=re.S)
    if spec.get("style") == "IEEEkeywords":
        body = re.sub(r"(\\begin\{IEEEkeywords\}).*?(\\end\{IEEEkeywords\})", lambda m: f"{m.group(1)}\n{keywords}\n{m.group(2)}", body, count=1, flags=re.S)
    elif "\\begin{IEEEkeywords}" in body and not keywords:
        body = re.sub(r"\\begin\{IEEEkeywords\}.*?\\end\{IEEEkeywords\}\s*", "", body, count=1, flags=re.S)

    # main text replaces the template's sections, up to its reference list
    first = re.search(r"\\section\b", body)
    bib = BIB_COMMANDS.search(body)
    if not first:
        raise MoveError("The venue template has no section to replace.")
    stop = bib.start() if bib else body.rfind("\\end{document}") if "\\end{document}" in body else len(body)
    body = body[:first.start()] + main.strip() + "\n\n" + body[stop:]
    if after:
        body = body.rstrip() + "\n\n" + after + "\n"

    tex = head + "\\begin{document}" + body + "\\end{document}\n"
    tex = _replace_braced_command(tex, "title", parts["title"] or "Untitled")
    if "\\titlerunning" in tex:
        short = re.split(r":", desk.plain(parts["title"]))[0].strip() or "Paper"
        tex = _replace_braced_command(tex, "titlerunning", short)
    block = author_block(venue, people)
    if isinstance(block, dict) and "elsarticle" in block:
        region = re.compile(r"\\author(?:\[[^\]]*\])?\{[^{}]*\}\s*(?:\\(?:author(?:\[[^\]]*\])?\{[^{}]*\}|"
                            r"affiliation(?:\[[^\]]*\])?\{(?:[^{}]|\{[^{}]*\})*\})\s*)*")
        tex = region.sub(lambda m: block["elsarticle"] + "\n\n", tex, count=1)
    elif isinstance(block, dict):
        for name, value in block.items():
            tex = _replace_braced_command(tex, name, value)
    elif block:
        tex = _replace_braced_command(tex, "author", block)
    if "\\url{" in main and not (defines(venue, "url") or defines(venue, "hyperref")):
        tex = tex.replace("\\begin{document}", "\\usepackage{url}\n\\begin{document}", 1)
    for package, used in (("booktabs", r"\\(?:top|mid|bottom)rule"), ("multirow", r"\\multirow"), ("amsmath", r"\\begin\{align|\\text\{"),
                          ("amssymb", r"\\mathbb"), ("graphicx", r"\\includegraphics|\\resizebox")):
        if re.search(used, main) and not defines(venue, package):
            tex = tex.replace("\\begin{document}", f"\\usepackage{{{package}}}\n\\begin{{document}}", 1)
    return tex


# --- the whole move -----------------------------------------------------------------

def new_id(outputs):
    stamp = time.strftime("%Y%m%d_%H%M%S")
    import secrets

    for _ in range(20):
        candidate = f"paper_{stamp}_{secrets.token_hex(2)}"
        if not (outputs / candidate).exists():
            return candidate
    raise MoveError("Could not choose a name for the new paper.")


def move(run_dir, venue, outputs=None, router=None, use_models=True):
    """Lay the paper in `run_dir` out for `venue` as a new run folder. Returns a summary of the move."""
    from ..revise import Paper
    from . import fix

    source_run = Path(run_dir)
    paper = Paper(source_run)
    old_venue = venue_of_run(source_run, paper.tex())
    rules = rules_of(venue)
    if venue == old_venue:
        raise MoveError(f"This paper is already laid out for {rules.get('venue', venue)}.")
    outputs = Path(outputs) if outputs else source_run.parent
    new_run = outputs / new_id(outputs)
    work = new_run / "latex_writeup"
    log(f"Moving the paper to {rules.get('venue', venue)} as {new_run.name}")

    # the new venue's files, then the paper's own figures and references
    shutil.copytree(template_dir(venue), work, ignore=shutil.ignore_patterns("template.tex", "references.bib", "review.json"))
    shutil.copy(template_dir(venue) / "template.tex", work / "template.tex")
    for folder in (paper.source.parent / "figures", source_run / "figures"):
        if folder.exists():
            shutil.copytree(folder, work / "figures", dirs_exist_ok=True)
            break
    if paper.bib_path():
        shutil.copy(paper.bib_path(), work / "references.bib")
    if (source_run / "raw_materials").exists():
        shutil.copytree(source_run / "raw_materials", new_run / "raw_materials")

    tex = paper.tex()
    parts = parts_of(tex)
    people = authors_of(tex)
    surnames = bib_authors(paper.bib())
    assembled = assemble(parts, venue, people, surnames, work / "figures")
    # the paper's own macros and safe packages come along; the venue's preamble wins everything else
    source_head = latex.split_document(tex)[0]
    new = latex.sanitize(latex.enforce_template(assembled, source_head + "\\begin{document}" + latex.split_document(assembled)[1] + "\\end{document}"))

    # compile; tables too wide for a column span both columns
    name = "final_refined_paper"
    (work / f"{name}.tex").write_text(new, encoding="utf-8")
    pdf, error = latex.compile_tex(work, name, lenient=True)
    if rules.get("columns") == 2 and pdf:
        log_path = work / f"{name}.log"
        _, _, overfull = desk.log_problems(log_path.read_text(encoding="utf-8", errors="replace") if log_path.exists() else "", new.splitlines())
        new, widened = widen_tables(new, overfull)
        if widened:
            (work / f"{name}.tex").write_text(new, encoding="utf-8")
            pdf, error = latex.compile_tex(work, name, lenient=True)
    if not pdf:
        raise MoveError(f"The paper did not compile in the new template: {error[:300]}")
    shutil.copy(work / f"{name}.tex", new_run / "final_paper.tex")
    shutil.copy(pdf, new_run / "final_paper.pdf")
    for path in work.glob(f"{name}.*"):
        if path.suffix not in (".tex", ".pdf"):
            path.unlink(missing_ok=True)

    now = time.time()
    job = {"status": "done", "created": now, "heartbeat": now, "args": [
        "--raw_materials_dir", str(new_run / "raw_materials"), "--output_dir", str(new_run),
        "--latex_template_dir", str(TEMPLATES / venue)], "email": "", "started": now, "finished": now,
        "error": None, "notice": f"Moved from {source_run.name}", "pid": None}
    (new_run / "job.json").write_text(json.dumps(job, indent=2), encoding="utf-8")
    moved = {"from": source_run.name, "from_venue": old_venue, "to_venue": venue, "at": int(now),
             "authors": [{"name": n, "affiliation": a} for n, a in people],
             "notes": []}
    if rules.get("anonymous") and people:
        moved["notes"].append("The venue reviews anonymously, so the author names were replaced by its placeholder. "
                              "Put them back for the camera-ready version: " + "; ".join(n for n, _ in people))
    if not rules.get("anonymous") and not people:
        moved["notes"].append("The original paper had no author names (it was anonymous). Add yours before submitting.")
    if (rules.get("keywords") or {}).get("min") and not parts["keywords"]:
        moved["notes"].append("The venue asks for keywords; the original had none.")
    (new_run / "moved.json").write_text(json.dumps(moved, indent=1), encoding="utf-8")

    # the paper is already laid out and compiled for the venue; the fixer only improves it, so a model that is
    # busy or failing leaves a usable paper and a note, never a half-finished move
    try:
        decisions = fix.run(new_run, venue, router=router, use_models=use_models)
    except LLMError as exc:
        decisions = []
        moved["notes"].append(f"The template checker stopped early ({str(exc)[:200]}). The paper is laid out for the venue; "
                              "run the desk check again from its Scores tab when the models are free.")
        log(f"   ! template checker stopped: {exc}")
    moved["decisions"] = decisions
    (new_run / "moved.json").write_text(json.dumps(moved, indent=1), encoding="utf-8")
    log(f"Done: {new_run}")
    return {"id": new_run.name, "dir": str(new_run), **moved}
