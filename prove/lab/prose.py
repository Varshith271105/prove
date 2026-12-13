"""LaTeX to plain prose. The same code reads our papers and the human papers used for calibration,
so a detector never gets to tell them apart by leftover markup."""
import re

DROP_ENVS = ("figure", "table", "equation", "align", "eqnarray", "gather", "multline", "algorithm", "algorithmic",
             "lstlisting", "verbatim", "tabular", "thebibliography", "tikzpicture", "displaymath", "wrapfigure", "minipage",
             "IEEEkeywords", "keywords", "CCSXML", "proof", "comment")
BREAK = r"\\(?:chapter|section|subsection|subsubsection|paragraph|subparagraph)\*?\s*(?:\[[^\]]*\])?\{[^{}]*(?:\{[^{}]*\}[^{}]*)*\}"
BACK_MATTER = r"\\(?:bibliography|printbibliography|appendix)\b|\\section\*?\{\s*(?:Acknowledg|References|Appendi)"
ACCENTS = {"---": " - ", "--": "-", "``": '"', "''": '"', "~": " ", r"\&": "&", r"\%": "%", r"\_": "_", r"\#": "#", r"\$": "$"}


def title_of(tex):
    match = re.search(r"\\title\s*(?:\[[^\]]*\])?\{", tex)
    if not match:
        return ""
    depth, i = 1, match.end()
    while i < len(tex) and depth:
        depth += {"{": 1, "}": -1}.get(tex[i], 0) if tex[i - 1] != "\\" else 0
        i += 1
    raw = re.sub(r"\\(?:thanks|footnote)\{.*", "", tex[match.end(): i - 1], flags=re.S)
    return " ".join(re.sub(r"\\\\|\\[a-zA-Z]+\*?|[{}]", " ", raw).split())


def paragraphs(tex):
    """The body's prose paragraphs, without headings, floats, display maths, citations or back matter."""
    tex = re.sub(r"(?<!\\)%.*", "", tex)
    body = tex.split(r"\begin{document}", 1)[-1].split(r"\end{document}", 1)[0]
    cut = re.search(BACK_MATTER, body)
    if cut and cut.start() > len(body) * 0.3:
        body = body[: cut.start()]
    start = re.search(r"\\begin\{abstract\}|\\abstract\{|\\section\*?\{", body)
    if start:
        body = body[start.start():]  # skips the author block
    for env in DROP_ENVS:
        body = re.sub(r"\\begin\{%s\*?\}.*?\\end\{%s\*?\}" % (env, env), " ", body, flags=re.S)
    body = re.sub(r"\$\$.*?\$\$|\\\[.*?\\\]", " ", body, flags=re.S)
    body = re.sub(BREAK, "\n\n", body)
    body = re.sub(r"\\item\b(?:\[[^\]]*\])?", "\n\n", body)
    body = re.sub(r"\\(?:begin|end)\{[^}]*\}(?:\[[^\]]*\])?", "\n\n", body)
    body = re.sub(r"\s*[~ ]?\\[a-zA-Z]*cite[a-zA-Z]*\*?(?:\[[^\]]*\])*\{[^}]*\}", "", body)
    body = re.sub(r"\\(?:eq|auto|c|C)?ref\*?\{[^}]*\}", "1", body)
    body = re.sub(r"\\(?:label|vspace|hspace|includegraphics|input|footnotetext|url|pagestyle|thispagestyle)\*?(?:\[[^\]]*\])?\{[^}]*\}", " ", body)
    body = re.sub(r"\$([^$]{0,200})\$", lambda m: " " + re.sub(r"\\[a-zA-Z]+|[{}_^\\]", "", m.group(1)).strip() + " ", body)
    for old, new in ACCENTS.items():
        body = body.replace(old, new)
    for _ in range(3):
        body = re.sub(r"\\[a-zA-Z]+\*?(?:\[[^\]]*\])?\{([^{}]*)\}", r"\1", body)
    body = re.sub(r"\\[a-zA-Z]+\*?|[{}\\]", " ", body)
    out = []
    for block in re.split(r"\n\s*\n", body):
        text = re.sub(r"\s+([,.;:)])", r"\1", " ".join(block.split()))
        text = re.sub(r"\(\s*\)|\[\s*\]", "", text).strip()
        letters = sum(c.isalpha() or c == " " for c in text)
        if len(text.split()) >= 8 and letters / len(text) > 0.8:
            out.append(text)
    return out


def sentences(text):
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z\"(])", text)
    joined = []
    for part in parts:  # "et al. The" and "Fig. 3" are not sentence ends
        if joined and re.search(r"(?:\bet al|\bFig|\bSec|\bEq|\be\.g|\bi\.e|\bvs|\bcf|\bDr|\b[A-Z])\.$", joined[-1]):
            joined[-1] += " " + part
        else:
            joined.append(part)
    return [p.strip() for p in joined if p.strip()]


def passages(paras, low=120, high=260):
    """Neighbouring paragraphs joined, long ones split, to the length detectors need to say anything useful."""
    out, current = [], []
    for para in paras:
        for sentence in sentences(para):
            current.append(sentence)
            if sum(len(s.split()) for s in current) >= high:
                out.append(" ".join(current))
                current = []
        if sum(len(s.split()) for s in current) >= low:
            out.append(" ".join(current))
            current = []
    if current:
        tail = " ".join(current)
        if len(tail.split()) >= low // 2 or not out:
            out.append(tail)
        else:
            out[-1] += " " + tail
    return out
