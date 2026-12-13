"""Make sure the paper contains the figures that were actually drawn.

Weaker models often write a placeholder box (\\rule, \\fbox) where a figure belongs, or forget a figure
altogether, and sometimes add a hand-typed reference list next to the real bibliography. This puts the
real figure files in, with the captions the figures were made with, and removes the second list.
"""
import re
from pathlib import Path

ENV = re.compile(r"\\begin\{(figure\*?)\}(.*?)\\end\{\1\}", re.DOTALL)
PLACEHOLDER = re.compile(r"^[ \t]*\\(?:rule|fbox|framebox|vbox|rule\[)[^\n]*\n?", re.MULTILINE)
WORDS = re.compile(r"[a-z]{4,}")


def _width_in(path):
    try:
        from PIL import Image
        with Image.open(path) as image:
            return image.size[0] / 300
    except Exception:  # noqa: BLE001 - an unreadable image is simply treated as column width
        return 3.4


def _include(figure, figures_dir, two_column, starred):
    wide = two_column and _width_in(Path(figures_dir) / figure["name"]) > 5.5
    width = "\\textwidth" if (wide or starred) and two_column else "\\linewidth"
    return wide, f"\\includegraphics[width={width}]{{figures/{figure['name']}}}"


def _score(text, figure):
    mine = set(WORDS.findall(text.lower()))
    theirs = set(WORDS.findall((figure["name"].rsplit(".", 1)[0].replace("_", " ") + " " + figure["caption"]).lower()))
    return len(mine & theirs)


def drop_second_bibliography(tex):
    """A hand-typed thebibliography next to \\bibliography{...} lists papers the model made up."""
    if "\\bibliography{" in tex and "\\begin{thebibliography}" in tex:
        tex = re.sub(r"\\begin\{thebibliography\}.*?\\end\{thebibliography\}\s*", "", tex, flags=re.DOTALL)
    return tex


def place_figures(tex, figures, figures_dir, two_column=False):
    """Fill placeholder figure boxes with the real files and add any figure the writer left out."""
    tex = drop_second_bibliography(tex)
    real = [f for f in figures if (Path(figures_dir) / f["name"]).exists()]
    if not real:
        return tex
    used = {name for name in re.findall(r"\\includegraphics(?:\[[^\]]*\])?\{(?:figures/)?([^}]+)\}", tex)}
    unused = [f for f in real if f["name"] not in used]

    def fill(match):
        kind, body = match.group(1), match.group(2)
        if "\\includegraphics" in body or not unused:
            return match.group(0)
        figure = max(unused, key=lambda f: (_score(body, f), -real.index(f)))
        unused.remove(figure)
        wide, include = _include(figure, figures_dir, two_column, kind.endswith("*"))
        kind = "figure*" if wide else kind
        body = PLACEHOLDER.sub("", body)
        body = re.sub(r"\\caption\{.*?\}\s*(?=\\label|\\end|$)", "", body, flags=re.DOTALL)
        label = re.search(r"\\label\{[^}]*\}", body)
        label = label.group(0) if label else f"\\label{{fig:{figure['name'].rsplit('.', 1)[0]}}}"
        return (f"\\begin{{{kind}}}[t]\n\\centering\n{include}\n\\caption{{{figure['caption']}}}\n{label}\n"
                f"\\end{{{kind}}}")

    tex = ENV.sub(fill, tex)
    if unused:
        extra = ""
        for figure in unused:
            wide, include = _include(figure, figures_dir, two_column, False)
            kind = "figure*" if wide else "figure"
            extra += (f"\\begin{{{kind}}}[t]\n\\centering\n{include}\n\\caption{{{figure['caption']}}}\n"
                      f"\\label{{fig:{figure['name'].rsplit('.', 1)[0]}}}\n\\end{{{kind}}}\n\n")
        anchor = re.search(r"\\section\{Conclusions?\}", tex) or re.search(r"\\bibliographystyle|\\end\{document\}", tex)
        if anchor:
            tex = tex[: anchor.start()] + extra + tex[anchor.start():]
    return tex
