"""Pull JSON and LaTeX out of model replies."""
import json
import re

import json_repair


def parse_json(text: str):
    """Return the first JSON object/array in `text`, or None."""
    if not text:
        return None
    candidates = re.findall(r"```(?:json)?\s*([\[{].*?[\]}])\s*```", text, re.DOTALL)
    start = min((i for i in (text.find("{"), text.find("[")) if i >= 0), default=-1)
    end = max(text.rfind("}"), text.rfind("]"))
    if 0 <= start < end:
        candidates.append(text[start : end + 1])
    for chunk in candidates:
        try:
            return json.loads(chunk)
        except json.JSONDecodeError:
            repaired = json_repair.loads(chunk)
            if isinstance(repaired, (dict, list)) and repaired:
                return repaired
    return None


def parse_latex(text: str):
    match = re.search(r"```(?:latex|tex)\s*\n(.*?)\n?```", text, re.DOTALL)
    body = match.group(1) if match else text
    return body.strip() or None


def parse_document(text: str):
    """A complete LaTeX document, or None so the router asks again."""
    tex = parse_latex(text)
    if tex and r"\begin{document}" in tex and r"\end{document}" in tex:
        return tex
    return None
