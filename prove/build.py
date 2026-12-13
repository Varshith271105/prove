"""Turn a model-written draft into a PDF that still follows the template."""
import re
from pathlib import Path

from . import figures_in_tex, latex, log, textutil
from .llm import get_router

REPAIR = """This LaTeX document fails to compile. Fix only what causes the errors; keep all text,
numbers, citations and the preamble as they are. Return the full document in a ```latex block.

--- ERRORS ---
{errors}

--- DOCUMENT ---
{tex}
"""


class Builder:
    def __init__(self, workdir, template, known_keys, repairs=2):
        self.workdir, self.template, self.known_keys = Path(workdir), template, set(known_keys)
        self.repairs = repairs
        self.removed_citations = []
        self.warnings = []
        self.figures, self.figures_dir = [], None  # set by the pipeline once the figures exist

    def clean(self, tex):
        tex = latex.sanitize(latex.enforce_template(self.template, tex))
        two_column = bool(re.search(r"twocolumn|IEEEtran|\[conference\]", self.template))
        tex = figures_in_tex.place_figures(tex, self.figures, self.figures_dir or self.workdir / "figures", two_column)
        tex, removed = latex.strip_unknown_citations(tex, self.known_keys)
        if removed:
            log(f"   removed {len(removed)} citation(s) that are not in the bibliography")
            self.removed_citations += removed
        return tex

    def build(self, name, tex, lenient_fallback=True):
        """Write and compile `<name>.tex`. Returns (final tex, pdf path or None)."""
        tex = self.clean(tex)
        path = self.workdir / f"{name}.tex"
        for attempt in range(self.repairs + 1):
            path.write_text(tex, encoding="utf-8")
            pdf, errors = latex.compile_tex(self.workdir, name)
            if pdf:
                return tex, pdf
            log(f"   LaTeX error in {name}: {errors.splitlines()[0] if errors else 'unknown'}")
            if attempt < self.repairs:
                fixed = get_router().generate("writer", [REPAIR.format(errors=errors, tex=tex)],
                                              parse=textutil.parse_document, sample=attempt)
                tex = self.clean(fixed)
        if lenient_fallback:
            path.write_text(tex, encoding="utf-8")
            pdf, errors = latex.compile_tex(self.workdir, name, lenient=True)
            if pdf:
                self.warnings.append(f"{name}.pdf was compiled with LaTeX errors ignored; check it by eye.")
                return tex, pdf
        return tex, None
