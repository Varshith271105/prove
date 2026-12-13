"""Two agents for other people's work: one cites close papers, one rewords text that matches a published paper.

References are never written by a model. A work is looked up in Semantic Scholar by its title and cited only
if the record has the same title, authors, a year and a DOI or arXiv number; the entry is built from that record.
Models write sentences, and code decides where they may go and what they may not contain.

Rewording alone does not make copied text honest: if the idea is the source's, the new sentence must cite it.
"""
import re
import unicodedata

from .. import latex, textutil
from ..agents.literature import to_bibtex, to_record
from ..lab.overlap import runs, words
from ..scholar import similarity
from . import ReviseError
from .reviser import apply_edits

SAME_TITLE = 0.9
CITE = re.compile(r"\\[a-zA-Z]*cite[a-zA-Z]*\*?(?:\[[^\]]*\])*\{([^}]*)\}")


class Unavailable(Exception):
    """The lookup service did not answer: try again later, do not give up on this work."""


# --- references -------------------------------------------------------------

def entries(bib):
    """{citation key: title} of a .bib file."""
    out = {}
    for entry in re.split(r"\n\s*(?=@)", "\n" + bib):
        key = re.match(r"\s*@\w+\{\s*([^,\s]+)\s*,", entry)
        title = re.search(r"(?<!\w)title\s*=\s*[{\"](.+?)[}\"]\s*,?\s*(?:\n|$)", entry, re.I | re.S)
        if key:
            out[key.group(1)] = " ".join(re.sub(r"[{}\\]", "", title.group(1)).split()) if title else ""
    return out


def cited_keys(tex):
    return {k.strip() for group in CITE.findall(tex) for k in group.split(",") if k.strip()}


def reference(title, bib, scholar):
    """The verified reference for a title: {key, title, abstract, id, entry}. `entry` is "" if the .bib has it already."""
    failures = scholar.failures
    paper = scholar.match_title(title, SAME_TITLE)
    if not paper:
        if scholar.failures > failures:
            raise Unavailable("Semantic Scholar is not answering")
        raise ReviseError("No published record with this title was found, so it cannot be cited automatically.")
    ids = paper.get("externalIds") or {}
    where = f"arXiv:{ids['ArXiv']}" if ids.get("ArXiv") else f"doi:{ids['DOI']}" if ids.get("DOI") else ""
    if not (paper.get("authors") and paper.get("year") and where):
        raise ReviseError("Its published record has no authors, year, or DOI/arXiv number, so the reference cannot be confirmed.")
    record = to_record(paper, "")
    have = entries(bib)
    found = {"title": record["title"], "abstract": record["abstract"], "id": where, "year": record["year"], "authors": record["authors"]}
    for key, known in have.items():
        if known and similarity(known, record["title"]) > SAME_TITLE:
            return {**found, "key": key, "entry": ""}
    base, suffix = record["citation_key"], "a"
    while record["citation_key"] in have:
        record["citation_key"], suffix = base + suffix, chr(ord(suffix) + 1)
    return {**found, "key": record["citation_key"], "entry": to_bibtex([record])}


def with_entry(bib, ref):
    return bib.rstrip() + "\n\n" + ref["entry"] if ref["entry"] else bib


def numbers(text):
    return sorted(re.findall(r"\d+(?:\.\d+)?", CITE.sub(" ", text)))


def _plain_words(tex):
    """Words as a reader sees them: a \\textit in the middle must not hide a copied run."""
    return words(re.sub(r"\\[a-zA-Z]+\*?", " ", CITE.sub(" ", tex)))


def _copied(text, sources):
    """The longest run of words `text` shares with any source, "" if none is 8 words or longer. Quotations are allowed."""
    ours = _plain_words(re.sub(r"``.*?''|\"[^\"]*\"", " ", text, flags=re.S))
    found = [(n, i) for source in sources for i, n in runs(ours, words(source))]
    return " ".join(ours[max(found)[1]: max(found)[1] + max(found)[0]]) if found else ""


# --- the citation agent -----------------------------------------------------

ADD = """A research paper does not cite a closely related paper. Add it to the related-work discussion.

Write one or two sentences that say what the related paper does and how THIS paper differs. Rules:
- Say about the related paper only what its abstract below says. Never write that it lacks, ignores or cannot do something
  unless the abstract says so; describe what each paper does instead.
- Say about THIS paper only what its text already says. No new numbers, features or claims of being better or first.
- Use your own words, not the abstract's phrases. Cite it as \\cite{{{key}}}.
- If a sentence of THIS paper is no longer true once this work is known (for example "no existing system does X"),
  correct it under "conflicts" with the smallest change of words.
{feedback}
--- RELATED PAPER ({key}) ---
{title} ({year})
Authors: {authors}
{abstract}

--- THIS PAPER (LaTeX) ---
{tex}

Respond with JSON only:
{{"after": "<the sentence in the related-work or introduction section to insert after, copied EXACTLY, unique in the paper>",
  "add": "<the new sentence or two, LaTeX>",
  "conflicts": [{{"find": "<sentence copied EXACTLY>", "replace": "<the corrected sentence, keeping its citations>"}}]}}"""

SUPPORT = """Check new sentences in a research paper against their sources. List every statement that is NOT supported:
- about the related paper, when its abstract does not say it. That includes saying it lacks or does not do something
  the abstract is silent on;
- about THIS paper, when its text does not say it;
- any claim in the changed text that the related paper's abstract contradicts.
Ordinary connecting words and fair summaries are supported.

--- RELATED PAPER'S ABSTRACT ---
{abstract}

--- THIS PAPER, BEFORE THE CHANGE ---
{tex}

--- NEW OR CHANGED TEXT ---
{changed}

Respond with JSON only: {{"unsupported": ["<statement, and why in a few words>"]}}"""


def wrong_authors(text, authors):
    """What is wrong with how `text` names the authors of the work it cites, or ""."""
    surname = lambda name: re.sub(r"[^a-z]", "", unicodedata.normalize("NFKD", name).split()[-1].lower())  # noqa: E731
    for name in re.findall(r"([^\W\d_][\w'\-]+)[\s~]+(?:\\(?:textit|emph)\{)?et[\s~]+al", text):
        if len(authors) < 3:
            return f"it says 'et al.', but the work has {len(authors)} author(s): {' and '.join(authors)}"
        if surname(name) != surname(authors[0]):
            return f"it names {name} as first author; the first author is {authors[0]}"
    return ""


def _parse_add(text):
    data = textutil.parse_json(text)
    if not isinstance(data, dict) or not data.get("after") or not data.get("add"):
        return None
    conflicts = [c for c in data.get("conflicts") or [] if isinstance(c, dict) and c.get("find") and c.get("replace")]
    return {"after": str(data["after"]), "add": str(data["add"]).strip(), "conflicts": conflicts}


def _parse_unsupported(text):
    data = textutil.parse_json(text)
    return data if isinstance(data, dict) and isinstance(data.get("unsupported"), list) else None


def _in_abstract(tex, text):
    found = re.search(r"\\begin\{abstract\}.*?\\end\{abstract\}", tex, re.S)
    return bool(found) and " ".join(text.split()) in " ".join(found.group(0).split())


def _citation_problem(old, new, applied, ref, proposal, router):
    """Why this draft cannot be used, or ""."""
    if not applied or applied[0].get("role") != "insert":
        return "the sentence to insert after was not found exactly once"
    if _in_abstract(old, applied[0]["find"]):
        return "citations do not belong in the abstract"
    if ref["key"] not in cited_keys(proposal["add"]):
        return f"the new sentence does not cite {ref['key']}"
    if cited_keys(new) - cited_keys(old) - {ref["key"]}:
        return "it cites works that are not in the bibliography"
    if re.search(r"\\(?:section|begin|end|input|write)\b", proposal["add"]) or len(proposal["add"].split()) > 90:
        return "the addition must be one or two plain sentences"
    misnamed = wrong_authors(proposal["add"], ref["authors"])
    if misnamed:
        return misnamed
    copied = _copied(proposal["add"], [ref["abstract"]])
    if copied:
        return f"it copies the abstract's words: {copied}"
    known = old + "\n" + ref["abstract"] + f"\n{ref['year']}"
    invented = latex.new_numbers(new, known)
    if invented:
        return "it adds numbers found in neither paper: " + ", ".join(invented)
    changed = "\n".join([proposal["add"]] + [f"BEFORE: {e['find']}\nAFTER: {e['replace']}" for e in applied[1:]])
    found = router.generate("fast", [SUPPORT.format(abstract=ref["abstract"], tex=old, changed=changed)], temperature=0, parse=_parse_unsupported)
    return "; ".join(map(str, found["unsupported"]))[:600]


def cite(tex, ref, router, tries=3):
    """(new tex, edits) that cite `ref` and say how this paper differs. Raises ReviseError with the last reason."""
    if not ref["abstract"]:
        raise ReviseError("Its abstract is not available, so nothing can be said about it without guessing.")
    feedback = problem = ""
    for attempt in range(tries):
        prompt = ADD.format(key=ref["key"], title=ref["title"], year=ref["year"], abstract=ref["abstract"], authors=", ".join(ref["authors"]), tex=tex, feedback=feedback)
        proposal = router.generate("reflection", [prompt], temperature=0.3, parse=_parse_add, sample=attempt)
        insert = {"role": "insert", "find": proposal["after"], "replace": f"{proposal['after'].rstrip()} {proposal['add']}"}
        new, applied, _ = apply_edits(tex, [insert])
        new, fixes, _ = apply_edits(new, proposal["conflicts"], keep_original=True)
        problem = _citation_problem(tex, new, applied + fixes, ref, proposal, router)
        if not problem:
            return new, applied + fixes
        feedback = f"\nAn earlier attempt was refused: {problem}. Avoid that.\n"
    raise ReviseError(f"No draft passed the checks. Last problem: {problem}")


# --- the rewording agent ----------------------------------------------------

REWORD = """A sentence in a research paper shares a run of words with a published paper. Rewrite it honestly.

- Keep the meaning, every number, every \\cite, \\ref and all math. Add no facts.
- Change the structure of the sentence, not just single words.
- If the idea, finding, definition or description comes from the source, the sentence must cite it: \\cite{{{key}}}.
  Only a common phrase that anyone would write needs no citation.
- If the exact words matter (a definition, say), quote them in ``...'' and cite the source.
{feedback}
--- THE SENTENCE (exactly as it is in the LaTeX when it could be located) ---
{sentence}

--- WORDS SHARED WITH "{source}" ---
{shared}

--- THE PAPER (LaTeX) ---
{tex}

Respond with JSON only:
{{"find": "<that sentence copied EXACTLY from the LaTeX>", "replace": "<the rewritten sentence, LaTeX>"}}"""

SAME = """An author rewrote a sentence that matched a published paper. Judge the rewrite strictly.

"same_meaning": it states the same facts as before, nothing added, dropped or strengthened. An added citation is fine.
"real_rewrite": it is written afresh or is a marked quotation, not the old sentence with a few words swapped.
"needs_citation": the content is specific to the source (its idea, finding, definition or description), so leaving the
source uncited would be plagiarism even in new words. False for phrases common to the whole field, and for the author's own work.

SOURCE: {source}
SHARED WORDS: {shared}
BEFORE: {before}
AFTER: {after}

Respond with JSON only: {{"same_meaning": true, "real_rewrite": true, "needs_citation": false, "why": "<one sentence>"}}"""


def _parse_reword(text):
    data = textutil.parse_json(text)
    return data if isinstance(data, dict) and data.get("find") and data.get("replace") else None


def _parse_same(text):
    data = textutil.parse_json(text)
    ok = isinstance(data, dict) and all(isinstance(data.get(k), bool) for k in ("same_meaning", "real_rewrite", "needs_citation"))
    return data if ok else None


def source_texts(title, scholar):
    """Everything readable of the source: its abstract, and its full text when arXiv has it."""
    from ..lab.overlap import _cited_texts

    return [text for _, text in _cited_texts(scholar, [title], lambda _name: False, 1)[0]]


_TEX_WORD = re.compile(r"\\(?:cite[a-zA-Z]*|ref|eqref|cref|Cref|autoref|label|url|footnote)\*?(?:\[[^\]]*\])*\{[^}]*\}"
                       r"|\\[a-zA-Z]+\*?|\$[^$]*\$|[A-Za-z0-9]+")


def latex_span(tex, sentence):
    """The exact LaTeX of a sentence the overlap check found as plain text, with the citations and formatting it has in
    the paper, or None. Citations, labels and command names are skipped when matching, as the plain text skips them."""
    wanted = [w.lower() for w in re.findall(r"[A-Za-z0-9]+", sentence)]
    if len(wanted) < 6:
        return None
    found = []
    for m in _TEX_WORD.finditer(tex):
        token = m.group(0)
        if token.startswith("$"):  # maths reads as its letters and numbers in plain text: $1\times10^{-4}$ is "1 10 4"
            inner = re.sub(r"\\[a-zA-Z]+", " ", token)
            found += [(w.lower(), m.start(), m.end()) for w in re.findall(r"[A-Za-z0-9]+", inner)]
        elif not token.startswith("\\"):
            found.append((token.lower(), m.start(), m.end()))
    plain = [w for w, _, _ in found]
    head, tail = wanted[:6], wanted[-6:]
    for i in range(len(plain) - len(wanted) + 1):
        if plain[i:i + 6] != head:
            continue
        for j in range(i + len(wanted) - 1, min(len(plain), i + len(wanted) + 12)):  # a skipped symbol or two
            if plain[j - 5:j + 1] == tail:
                start, end = found[i][1], found[j][2]
                more = re.match(r"[^\S\n]*(?:~?\\cite[a-zA-Z]*\*?(?:\[[^\]]*\])*\{[^}]*\}[^\S\n]*)*[.!?]?", tex[end:])
                end += more.end() if more else 0
                span = tex[start:end]
                return span if tex.count(span) == 1 else None
    return None


def reword(tex, target, ref, texts, router, tries=3):
    """(new tex, edits, whether the source is cited). `ref` is None when the source could not be verified."""
    key = ref["key"] if ref else "NONE-AVAILABLE"
    feedback = problem = ""
    exact = latex_span(tex, target["sentence"])  # found by code, so the edit lands where it should
    for attempt in range(tries):
        prompt = REWORD.format(key=key, sentence=exact or target["sentence"], source=target["source"], shared=target["shared"], tex=tex, feedback=feedback)
        edit = router.generate("reflection", [prompt], temperature=0.4, parse=_parse_reword, sample=attempt)
        if exact:
            edit = {**edit, "find": exact}
        new, applied, dropped = apply_edits(tex, [edit])
        problem = _reword_problem(tex, new, applied, dropped, target, ref, texts, router)
        if not problem:
            return new, applied, bool(ref) and ref["key"] in cited_keys(applied[0]["replace"])
        feedback = f"\nAn earlier attempt was refused: {problem}. Avoid that.\n"
    raise ReviseError(f"No rewrite passed the checks. Last problem: {problem}")


def _reword_problem(old, new, applied, dropped, target, ref, texts, router):
    if not applied:
        return dropped[0]["reason"]
    before, after = applied[0]["find"], applied[0]["replace"]
    if not runs(_plain_words(before), words(target["shared"]), 5):  # a run can start here and end in the next sentence
        return "it changed a different sentence"
    if cited_keys(new) - cited_keys(old) - ({ref["key"]} if ref else set()):
        return "it cites works that are not in the bibliography"
    if numbers(before) != numbers(after):
        return "the numbers changed"
    copied = _copied(after, [target["shared"], *texts])
    if copied:
        return f"it still shares these words with the source: {copied}"
    prompt = SAME.format(source=target["source"], shared=target["shared"], before=before, after=after)
    verdict = router.generate("fast", [prompt], temperature=0, parse=_parse_same)
    if not verdict["same_meaning"] or not verdict["real_rewrite"]:
        return str(verdict.get("why") or "the meaning changed, or only a few words were swapped")
    credited = cited_keys(after) & ({ref["key"]} if ref else set())
    if (verdict["needs_citation"] or "``" in after) and not credited:
        return "the content comes from the source, so it has to be cited" + ("" if ref else ", and its reference could not be confirmed")
    return ""


def describe(ref):
    names = ref["authors"][0] + (" et al." if len(ref["authors"]) > 1 else "")
    return f"{names} ({ref['year']}), {ref['title']}, {ref['id']}"
