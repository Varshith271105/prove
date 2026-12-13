"""LaTeX compilation, template protection and PDF inspection."""
import os
import re
import shutil
from pathlib import Path

from . import ROOT

SAFE_PACKAGES = {
    "booktabs", "amsmath", "amssymb", "amsfonts", "multirow", "graphicx", "subcaption",
    "algorithm", "algpseudocode", "algorithmic", "tabularx", "xcolor", "bm", "makecell",
}


# --- compiling -------------------------------------------------------------

def find_engine():
    configured = os.environ.get("PROVE_TEX")
    local = ROOT / "tools" / "tectonic" / ("tectonic.exe" if os.name == "nt" else "tectonic")
    for candidate in (configured, str(local) if local.exists() else None,
                      shutil.which("tectonic"), shutil.which("latexmk")):
        if candidate:
            return candidate
    raise RuntimeError("No LaTeX engine. Put Tectonic in tools/tectonic/ or install latexmk.")


TEX_CACHE = ROOT / ".cache" / "tectonic"


def _tex_cache():
    """The package cache the sandboxed engine may write: its own folder, first filled from the user's Tectonic cache."""
    if not TEX_CACHE.exists():
        TEX_CACHE.mkdir(parents=True)
        user = Path(os.environ.get("LOCALAPPDATA", Path.home() / ".cache")) / "TectonicProject" / "Tectonic"
        if user.is_dir():
            shutil.copytree(user, TEX_CACHE, dirs_exist_ok=True)
    return TEX_CACHE


def _reads_outside(rules, workdir):
    """Files the engine read from outside the paper's folder, from Tectonic's dependency list."""
    if not rules.exists():
        return []
    text = rules.read_text(encoding="utf-8", errors="replace").replace("\\\n", " ")
    _, _, deps = text.partition(":")
    outside = []
    for dep in deps.split():
        path = Path(dep) if Path(dep).is_absolute() else workdir / dep
        try:
            path.resolve().relative_to(workdir.resolve())
        except ValueError:
            outside.append(dep)
    return outside


def compile_tex(workdir, name, lenient=False, timeout=600):
    """Compile `<workdir>/<name>.tex` in the sandbox. Returns (pdf path or None, error text).

    A paper's LaTeX is untrusted (an upload, or model output steered by one): the engine runs where it can read only
    this folder, its package cache and its own program, write only this folder and the cache, and reach only the
    internet (for packages). As a second line, a compile that read any file from outside the folder is thrown away."""
    from . import sandbox

    workdir = Path(workdir).resolve()
    pdf = workdir / f"{name}.pdf"
    pdf.unlink(missing_ok=True)
    engine = find_engine()
    rules = workdir / f".{name}.deps"
    rules.unlink(missing_ok=True)
    env = {}
    if "tectonic" in Path(engine).name:
        command = [engine, "--untrusted", "--keep-logs", "--makefile-rules", rules.name] + \
                  (["-Z", "continue-on-errors"] if lenient else [])
        cache = _tex_cache()
        env.update(TECTONIC_CACHE_DIR=str(cache), TECTONIC_UNTRUSTED_MODE="1")
        reads, shared = [Path(engine).resolve().parent], [cache]
    else:
        command = [engine, "-pdf", "-interaction=nonstopmode", "-no-shell-escape"] + (["-f"] if lenient else ["-halt-on-error"])
        env.update(openin_any="p", openout_any="p", PATH=os.environ.get("PATH", ""))
        reads, shared = [Path(engine).resolve().parent.parent], []
    try:
        result = sandbox.run(command + [f"{name}.tex"], workdir, read=reads, shared=shared, network=True, env=env,
                             timeout=timeout)
    except sandbox.SandboxError as error:
        return None, str(error)
    if result.timed_out:
        return None, f"LaTeX timed out after {timeout}s"
    outside = _reads_outside(rules, workdir)
    rules.unlink(missing_ok=True)
    if outside:
        for made in workdir.glob(f"{name}.*"):
            if made.suffix.lower() in (".pdf", ".log", ".aux", ".out", ".toc", ".bbl", ".blg", ".xdv"):
                made.unlink(missing_ok=True)
        return None, "The LaTeX tried to read files from outside the paper's folder, so it was not compiled."
    if pdf.exists() and (result.returncode == 0 or lenient):
        return pdf, ""
    lines = (result.stdout + result.stderr).splitlines()
    errors = [l for l in lines if l.startswith(("error:", "!"))]
    return None, "\n".join(errors[:15] or lines[-30:])


# --- keeping the template intact -------------------------------------------

def split_document(tex):
    head, sep, tail = tex.partition(r"\begin{document}")
    if not sep or r"\end{document}" not in tail:
        raise ValueError("not a complete LaTeX document")
    return head, tail.rsplit(r"\end{document}", 1)[0]


def _braced(tex, command):
    """Span of `\\command{...}` with balanced braces, or None."""
    match = re.search(r"^[ \t]*\\" + command + r"(?:\[[^\]]*\])?\{", tex, re.MULTILINE)
    if not match:
        return None
    depth, i = 1, match.end()
    while i < len(tex) and depth:
        if tex[i] == "{" and tex[i - 1] != "\\":
            depth += 1
        elif tex[i] == "}" and tex[i - 1] != "\\":
            depth -= 1
        i += 1
    return (match.start(), i) if not depth else None


def _packages(preamble):
    found = set()
    for names in re.findall(r"^[ \t]*\\usepackage(?:\[[^\]]*\])?\{([^}]*)\}", preamble, re.MULTILINE):
        found.update(n.strip() for n in names.split(","))
    return found


def enforce_template(template, generated):
    """Template preamble + generated body, so the venue style cannot drift."""
    preamble, template_body = split_document(template)
    new_preamble, body = split_document(generated)

    new_title, old_title = _braced(new_preamble, "title"), _braced(preamble, "title")
    if new_title and old_title:
        preamble = preamble[: old_title[0]] + new_preamble[new_title[0] : new_title[1]] + preamble[old_title[1] :]

    extra = []
    have = _packages(preamble)
    for line in new_preamble.splitlines():
        stripped = line.strip()
        package = re.match(r"\\usepackage(?:\[[^\]]*\])?\{([^}]*)\}", stripped)
        if package:
            names = {n.strip() for n in package.group(1).split(",")}
            if names <= SAFE_PACKAGES and not names & have:
                extra.append(stripped)
        define = re.match(r"\\(?:newcommand|DeclareMathOperator|newtheorem)\*?\{?\\?(\w+)", stripped)
        if define and not re.search(r"\\?\b" + define.group(1) + r"\b", preamble):
            if stripped.count("{") == stripped.count("}"):
                extra.append(stripped)
    if extra:
        block = "\n".join(extra) + "\n"
        anchor = re.search(r"^[ \t]*\\usepackage(?:\[[^\]]*\])?\{hyperref\}", preamble, re.MULTILINE)
        at = anchor.start() if anchor else len(preamble)
        preamble = preamble[:at] + block + preamble[at:]

    for command in ("bibliographystyle", "bibliography"):
        wanted = re.search(r"\\" + command + r"\{[^}]*\}", template_body)
        if not wanted:
            continue
        pattern = r"\\" + command + r"\{[^}]*\}"
        if re.search(pattern, body):
            body = re.sub(pattern, lambda m, wanted=wanted: wanted.group(0), body, count=1)
        else:
            body = body.rstrip() + "\n" + wanted.group(0) + "\n"

    return preamble + r"\begin{document}" + body + r"\end{document}" + "\n"


def strip_unknown_citations(tex, known):
    removed = []

    def fix(match):
        keys = [k.strip() for k in match.group(3).split(",") if k.strip()]
        keep = [k for k in keys if k in known]
        removed.extend(k for k in keys if k not in known)
        if not keep:
            return ""
        return f"{match.group(1)}{match.group(2)}{{{','.join(keep)}}}"

    pattern = r"([~ ]?)(\\cite[a-z]*\*?(?:\[[^\]]*\])*)\{([^}]*)\}"
    return re.sub(pattern, fix, tex), removed


def sanitize(tex):
    """Repair two things models write that LaTeX silently drops from the page."""
    head, sep, body = tex.partition("\\begin{document}")
    if not sep:
        head, body = "", tex
    body = re.sub(r"(?<=\d)%", r"\\%", body)  # 43% would comment out the rest of the line
    body = re.sub("[\u2460-\u2473]", lambda m: f"({ord(m.group()) - 0x245F})", body)
    # \cref without cleveref is an "Undefined control sequence"; loading it twice is harmless
    if sep and re.search(r"\\[cC]ref\{", body) and not re.search(r"\{[^}]*\bcleveref\b", head):
        head = head.rstrip() + "\n\\usepackage[capitalize,noabbrev]{cleveref}\n"
    return head + sep + body


def shrank(old, new, keep=0.75):
    """True when a "layout only" rewrite threw away content: much shorter, or fewer sections, tables or figures."""
    def size(tex):
        return len(re.sub(r"%.*", "", tex.split(r"\begin{document}")[-1]))

    def parts(tex):
        return [len(re.findall(p, tex)) for p in (r"\\section\b", r"\\begin\{table", r"\\begin\{figure")]

    return size(new) < keep * size(old) or any(n < o for n, o in zip(parts(new), parts(old)))


def _source_numbers(text):
    from decimal import Decimal

    numbers = re.findall(r"\d+(?:\.\d+)?", text.replace(",", ""))
    # 0.001086 is written as 1.09 \times 10^{-3} in a paper: its leading digits count too
    small = [str(Decimal(n).scaleb(-Decimal(n).adjusted())) for n in numbers if 0 < float(n) < 0.1]
    return numbers + small


def _mentioned(number, source):
    """`number` is in `source` as written, or is a rounding of a more precise number there (6.795 -> 6.80)."""
    places = len(number.split(".")[1]) if "." in number else 0
    value = float(number)
    for known in source:
        if float(known) == value:
            return True
        more = len(known.split(".")[1]) if "." in known else 0
        if more > places and abs(float(known) - value) <= 0.5 * 10 ** -places + 1e-9:
            return True
    return False


def new_numbers(tex, source_text):
    """Decimal values in the text of `tex` that `source_text` never mentions (a rounding of one counts)."""

    body = tex.split("\\begin{document}", 1)[-1]
    body = re.sub(r"(?<!\\)%.*", "", body)
    # layout values are not claims
    body = re.sub(r"\\(?:vspace|hspace|setlength|renewcommand|resizebox|cmidrule|includegraphics)\*?"
                  r"(?:\[[^\]]*\]|\([^)]*\)|\{[^}]*\})*", " ", body)
    body = re.sub(r"\d*\.?\d+\s*(?:\\(?:linewidth|textwidth|columnwidth|textheight|baselineskip)"
                  r"|(?:pt|em|ex|cm|mm|in|bp)\b)", " ", body)
    known = set(_source_numbers(source_text))
    found = []
    for number in re.findall(r"(?<![\w.])\d+\.\d+", body):
        if number not in found and not _mentioned(number, known):
            found.append(number)
    return found


def unverified_numbers(tex, source_text):
    """Decimal values in tables that never appear in the experiment log (a rounding of one counts)."""
    known = set(_source_numbers(source_text))
    missing = []
    for table in re.findall(r"\\begin\{tabular[x*]?\}(.*?)\\end\{tabular[x*]?\}", tex, re.DOTALL):
        table = re.sub(r"\\(cmidrule|cline|multicolumn|multirow|resizebox)\S*", " ", table)
        for number in re.findall(r"(?<![\w.{])\d+\.\d+", table):
            if number not in missing and not _mentioned(number, known):
                missing.append(number)
    return missing


# --- PDF inspection --------------------------------------------------------

def pdf_text(path):
    import pymupdf

    with pymupdf.open(path) as doc:
        return "\n".join(page.get_text() for page in doc)


def page_counts(path):
    """(total pages, pages of main text counting the page where references start)."""
    import pymupdf

    with pymupdf.open(path) as doc:
        for number, page in enumerate(doc, 1):
            if re.search(r"^\s*R\s?(?:eferences|EFERENCES)\s*$", page.get_text(), re.MULTILINE):
                return doc.page_count, number
        return doc.page_count, doc.page_count


def page_grids(path, out_dir, scale=1.5):
    """Render pages as 2x2 grid PNGs for visual review."""
    import pymupdf
    from PIL import Image

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    with pymupdf.open(path) as doc:
        pages = []
        for page in doc:
            pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
            pages.append(Image.frombytes("RGB", (pix.width, pix.height), pix.samples))
    paths = []
    for i in range(0, len(pages), 4):
        w, h = pages[i].size
        grid = Image.new("RGB", (w * 2, h * 2), "white")
        for j, img in enumerate(pages[i : i + 4]):
            grid.paste(img, ((j % 2) * w, (j // 2) * h))
        target = out_dir / f"grid_{i // 4 + 1}.png"
        grid.save(target)
        paths.append(str(target))
    return paths
