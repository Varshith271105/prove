"""Keeps the models from adding things the author never reported.

Asked to answer a reviewer, a model will happily make up an encoder, a parameter count or a
frame rate, and the score then goes up. Every revision is checked against the author's notes.
"""
import json
import re

from .. import latex, textutil
from ..llm import LLMBusy, LLMError, get_router

RULE = ("Never add a fact, number, equation, model or tool name, dataset, hardware detail, measurement or "
        "statistical analysis that is not already in the notes or the current paper. If answering a reviewer needs a "
        "detail the notes do not contain, do not invent it: write a placeholder such as [TODO: report the encoder used] "
        "where it belongs, at most one per point, and the authors will fill it in.")

# How human research papers read, measured against pre-ChatGPT arXiv papers (lab/style.py): written in from the start,
# because preventing these habits costs nothing and repairing them later costs a model call per paragraph.
STYLE = ("Write like a careful human researcher: vary sentence length (some short sentences, some long); say what \"we\" did "
         "when describing the authors' own work; prefer short concrete words to long abstract ones; start sentences with their "
         "subject, not with \"Furthermore\", \"Moreover\" or \"Additionally\"; never use stock words such as delve, crucial, "
         "pivotal, leverage, seamless, robust, comprehensive, intricate, landscape, realm, underscore, showcase, foster, "
         "paramount, multifaceted, holistic, tapestry, testament, meticulous; and keep every claim exactly as strong as the "
         "evidence for it.")

# Analyses a model likes to claim were run. Each must already be in the notes or the paper.
ANALYSES = {
    "t-test": r"\bt[- ]tests?\b", "p-value": r"\bp[- ]values?\b|\bp\s*[<=>≤]\s*0?\.\d", "significance test": r"statistically significant|significance test",
    "confidence interval": r"confidence intervals?|\b\d{2}\s*%\s*CI\b", "standard deviation": r"standard deviations?|\bstd\.?\b|±|\\pm\b",
    "bootstrap": r"\bbootstrap", "cross-validation": r"cross[- ]validat|\b\d+[- ]fold\b", "grid search": r"grid[- ]search|hyper-?parameter (?:search|sweep|tuning)",
    "ablation": r"\bablat", "ANOVA": r"\banova\b", "Wilcoxon test": r"wilcoxon", "Mann-Whitney test": r"mann[- ]whitney",
    "random seeds": r"random seeds?|\b\d+ (?:runs|seeds)\b", "user study": r"user stud(?:y|ies)|participants were",
}
PLACEHOLDER = re.compile(r"\[TODO[:\s][^\]]*\]", re.I)

CHECK = """You are checking a research paper against the authors' own notes.
List every statement below that reports something about THIS work (its method, components, setup,
hardware, data or results) which the notes do not state or directly imply.
Ignore background, statements about cited prior work, wording choices and interpretation.

--- AUTHORS' NOTES ---
{notes}

--- STATEMENTS ---
{statements}

Respond with JSON only: {{"unsupported": ["<the unsupported detail, quoted briefly>"]}}
"""


def sentences(tex):
    body = tex.split("\\begin{document}", 1)[-1]
    body = re.sub(r"(?<!\\)%.*", "", body)
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+(?=[A-Z\\])|\n\s*\n", body) if len(s.strip()) > 15]


def added_sentences(old, new):
    def key(text):
        return " ".join(text.split())

    have = {key(s) for s in sentences(old)}
    return [s for s in sentences(new) if key(s) not in have]


def _parse(text):
    data = textutil.parse_json(text)
    return data if isinstance(data, dict) and isinstance(data.get("unsupported"), list) else None


def unsupported(statements, notes):
    """Details in `statements` that `notes` does not back up. None if it could not be checked."""
    if not statements:
        return []
    prompt = CHECK.format(notes=notes, statements=json.dumps(statements, ensure_ascii=False))
    try:
        found = get_router().generate("fast", [prompt], temperature=0, parse=_parse)
    except LLMBusy:
        raise
    except LLMError:
        return None
    return [str(item) for item in found["unsupported"]]


def new_analyses(old, new, notes):
    """Analyses the new text claims that neither the notes nor the old paper mention."""
    had, added = PLACEHOLDER.sub(" ", notes + "\n" + old), " ".join(added_sentences(old, new))
    added = PLACEHOLDER.sub(" ", added)
    return [name for name, pattern in ANALYSES.items()
            if re.search(pattern, added, re.I) and not re.search(pattern, had, re.I)]


def problems(old, new, notes):
    """What a revision `new` of `old` introduced without support. A [TODO: ...] placeholder is not a claim."""
    old_clean, new_clean = PLACEHOLDER.sub(" ", old), PLACEHOLDER.sub(" ", new)
    numbers = latex.new_numbers(new_clean, notes + "\n" + old_clean)
    analyses = new_analyses(old_clean, new_clean, notes)
    claims = unsupported([s for s in added_sentences(old_clean, new_clean) if s.strip()], notes)
    if claims is None:
        raise LLMError("could not check the revision against the notes")
    return [f"number {n}" for n in numbers] + [f"analysis not in your notes: {a}" for a in analyses] + claims
