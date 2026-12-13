"""The paper as a Word document, for venues and co-authors that work in Word.

The same paper, not a rewrite: the title, authors, abstract, keywords, sections, tables, figures, equations and
references are converted by pandoc from the LaTeX the PDF is built from. Numbers that LaTeX would fill in (Figure 2,
Section 3.1, equation (4)) are filled in here first, figures are turned into images Word can show, and references
are formatted in the venue's kind of style (numbered, or author-year). Afterwards every sentence of the paper is looked
for in the Word text, and what is missing is reported.

  python -m prove.word <run_dir>
"""
import json
import re
import shutil
import sys
import tempfile
from pathlib import Path

from . import latex, log, sandbox

CSL = Path(__file__).with_name("csl") / "numeric.csl"
KIND_NAMES = {"figure": "Figure", "table": "Table", "section": "Section", "equation": "Eq.", "algorithm": "Algorithm"}
PREFIX_KIND = {"fig": "figure", "tab": "table", "sec": "section", "eq": "equation", "alg": "algorithm", "app": "section"}


class WordError(Exception):
    pass


def numbers_of(body):
    """{label: (kind, number)} in the order LaTeX would number them."""
    counters = {"section": 0, "subsection": 0, "subsubsection": 0, "figure": 0, "table": 0, "equation": 0, "algorithm": 0}
    appendix, current, out = False, ("section", ""), {}
    pattern = re.compile(r"\\(section|subsection|subsubsection)(\*?)\{|\\begin\{(figure|table|equation|align|algorithm)(\*?)\}|"
                         r"\\label\{([^}]+)\}|\\appendix\b|\\\\(?!\s*\\end)|\\end\{(?:equation|align)\*?\}")
    in_align = False
    for match in pattern.finditer(body):
        level, star, env, env_star, label = match.group(1), match.group(2), match.group(3), match.group(4), match.group(5)
        if match.group(0).startswith("\\end{"):
            in_align = False
        elif match.group(0) == "\\appendix":
            appendix, counters["section"] = True, 0
        elif level and not star:
            counters[level] += 1
            for deeper in ("subsection", "subsubsection")[("section", "subsection", "subsubsection").index(level):]:
                if deeper != level:
                    counters[deeper] = 0
            top = chr(64 + counters["section"]) if appendix else str(counters["section"])
            number = ".".join([top] + [str(counters[l]) for l in ("subsection", "subsubsection")[:("section", "subsection", "subsubsection").index(level)]])
            current = ("section", number)
        elif env in ("figure", "table", "algorithm"):
            counters[env] += 1
            current = (env, str(counters[env]))
        elif env in ("equation", "align") and not env_star:
            counters["equation"] += 1
            current = ("equation", str(counters["equation"]))
            in_align = env == "align"
        elif match.group(0).startswith("\\\\") and in_align:
            counters["equation"] += 1  # each line of an align is numbered
            current = ("equation", str(counters["equation"]))
        elif label:
            out[label.strip()] = current
    return out


def fill_references(body, numbers):
    """\\ref, \\cref, \\eqref and \\autoref replaced by the numbers LaTeX would print."""
    def name_of(label):
        kind = numbers.get(label, ("", ""))[0] or PREFIX_KIND.get(label.split(":")[0], "")
        return KIND_NAMES.get(kind, "")

    def num(label):
        return numbers.get(label.strip(), ("", "??"))[1]

    def cref(match):
        labels = [l.strip() for l in match.group(2).split(",")]
        name = name_of(labels[0])
        listed = ", ".join(num(l) for l in labels)
        if name and len(labels) > 1:
            name += "s" if not name.endswith(".") else ""
        return f"{name} {listed}".strip()

    body = re.sub(r"\\(cref|Cref|autoref)\{([^}]*)\}", cref, body)
    body = re.sub(r"\\eqref\{([^}]*)\}", lambda m: f"({num(m.group(1))})", body)
    return re.sub(r"\\ref\*?\{([^}]*)\}", lambda m: num(m.group(1)), body)


def number_captions_and_headings(body, numbers):
    """'Figure 2: ...' on captions and '3.1 ' on headings, since the Word file has no LaTeX to number them."""
    counters = {"figure": 0, "table": 0}

    def float_env(match):
        kind = match.group(1)
        counters[kind] += 1
        prefix = f"{KIND_NAMES[kind]} {counters[kind]}: "
        return re.sub(r"\\caption\{", lambda _: "\\caption{" + prefix, match.group(0), count=1)

    body = re.sub(r"\\begin\{(figure|table)\*?\}.*?\\end\{\1\*?\}", float_env, body, flags=re.S)
    section_numbers = iter(n for kind, n in sorted_sections(body))

    def heading(match):
        if match.group(2):
            return match.group(0)
        return match.group(0) + next(section_numbers, "") + " "

    return re.sub(r"\\(section|subsection|subsubsection)(\*?)\{", heading, body)


def sorted_sections(body):
    appendix, counters, out = False, [0, 0, 0], []
    for match in re.finditer(r"\\(section|subsection|subsubsection)(\*?)\{|\\appendix\b", body):
        if match.group(0) == "\\appendix":
            appendix, counters = True, [0, 0, 0]
            continue
        if match.group(2):
            continue
        depth = ("section", "subsection", "subsubsection").index(match.group(1))
        counters[depth] += 1
        counters[depth + 1:] = [0] * (2 - depth)
        top = chr(64 + counters[0]) if appendix else str(counters[0])
        out.append(("section", ".".join([top] + [str(c) for c in counters[1:depth + 1]])))
    return out


def word_figures(body, source_dir, work):
    """Figures as PNG: Word cannot show PDF or EPS images."""
    import pymupdf

    def one(match):
        options, name = match.group(1) or "", match.group(2).strip()
        for candidate in [source_dir / name] + [source_dir / (name + s) for s in (".png", ".jpg", ".jpeg", ".pdf")]:
            if candidate.is_file():
                target = work / ("fig_" + re.sub(r"[^\w.\-]", "_", candidate.relative_to(source_dir).as_posix()))
                if candidate.suffix.lower() == ".pdf":
                    target = target.with_suffix(".png")
                    with pymupdf.open(candidate) as doc:
                        doc[0].get_pixmap(dpi=200).save(str(target))
                else:
                    shutil.copy(candidate, target)
                width = "width=6in" if "textwidth" in options or "linewidth" in options or not options else options.strip("[]")
                return f"\\includegraphics[{width}]{{{target.name}}}"
        return match.group(0)

    return re.sub(r"\\includegraphics(\[[^\]]*\])?\{([^}]+)\}", one, body)


def unwrap(body):
    """Layout wrappers pandoc does not know: their contents are kept."""
    body = re.sub(r"\\resizebox\*?\{[^{}]*\}\{[^{}]*\}\{", "{", body)  # the contents stay as a plain group
    body = re.sub(r"\\scalebox\{[^{}]*\}(?:\[[^\]]*\])?\{", "{", body)
    body = re.sub(r"\\(?:vspace|hspace)\*?\{[^}]*\}", "", body)
    return body


def document(tex, source_dir, work):
    from .formatting import move

    parts = move.parts_of(tex)
    people = move.authors_of(tex)
    head = latex.split_document(tex)[0]
    macros = "\n".join(l for l in head.splitlines() if re.match(r"\s*\\(?:newcommand|renewcommand|providecommand|DeclareMathOperator|def)\b", l))
    main = parts["main"] + ("\n\\appendix\n" + parts["after"] if parts["after"] else "")
    main = re.sub(r"\\begin\{(IEEEkeywords|keywords)\}.*?\\end\{\1\}", "", main, flags=re.S)
    main = re.sub(r"\\keywords\s*\{[^{}]*\}", "", main)
    numbers = numbers_of(main)
    main = number_captions_and_headings(fill_references(main, numbers), numbers)
    main = unwrap(word_figures(main, source_dir, work))
    authors = " \\and ".join(n + (f" ({a})" if a else "") for n, a in people) if people else ""
    abstract = parts["abstract"]
    keywords = ", ".join(parts["keywords"])
    return ("\\documentclass{article}\n" + macros + f"\n\\title{{{parts['title']}}}\n\\author{{{authors}}}\n\\begin{{document}}\n\\maketitle\n"
            + (f"\\begin{{abstract}}\n{abstract}\n\\end{{abstract}}\n" if abstract else "")
            + (f"\\noindent\\textbf{{Keywords:}} {keywords}\n\n" if keywords else "")
            + main + "\n\\end{document}\n")


def export(run_dir):
    """Write <run>/paper.docx. Returns {path, missing: [sentences not found in the Word text]}."""
    from .formatting import rules_of, venue_of_run
    from .formatting.check import missing_from_pdf
    from .revise import Paper

    run_dir = Path(run_dir)
    paper = Paper(run_dir)
    tex = paper.tex()
    venue = venue_of_run(run_dir, tex)
    numeric = (rules_of(venue).get("citations") if venue else "numeric") != "author-year"
    target = run_dir / "paper.docx"
    with tempfile.TemporaryDirectory() as temp:
        work = Path(temp)
        source = document(tex, paper.source.parent, work)
        (work / "paper.tex").write_text(source, encoding="utf-8")
        args = ["--standalone", "--resource-path=.", "--citeproc"]
        if paper.bib_path():
            shutil.copy(paper.bib_path(), work / "references.bib")
            args.append("--bibliography=references.bib")
        if numeric:
            shutil.copy(CSL, work / "style.csl")
            args.append("--csl=style.csl")
        args += ["--metadata", "reference-section-title=References", "--metadata", "link-citations=false"]
        try:  # in the sandbox: the paper's LaTeX cannot make pandoc read files from elsewhere or fetch addresses
            done = sandbox.pandoc(["paper.tex", "-o", "paper.docx", *args], work, timeout=600)
            if done.returncode != 0 or not (work / "paper.docx").exists():
                raise WordError(done.stderr.strip().splitlines()[-1] if done.stderr.strip() else "pandoc failed")
            text = sandbox.pandoc(["paper.docx", "-t", "plain", "--wrap=none"], work).stdout
        except sandbox.SandboxError as error:
            raise WordError(str(error)) from error
        shutil.copy(work / "paper.docx", target)
    as_tex = done.stderr.count("Could not convert TeX math")
    missing, checked = missing_from_pdf(tex, text)
    log(f"Wrote {target.name}: {checked - len(missing)} of {checked} sentences found in the Word text")
    return {"path": str(target), "missing": missing, "checked": checked, "equations_as_text": as_tex}


def main():
    if len(sys.argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    try:
        result = export(sys.argv[1])
    except Exception as exc:  # noqa: BLE001  the server shows the reason
        print(f"Could not make the Word file: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
