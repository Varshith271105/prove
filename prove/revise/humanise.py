"""The humaniser: rewrite the paragraphs the AI detector flags so they read like a careful researcher wrote them,
without changing what they say.

A style pass, never a content pass. Everything that carries meaning is locked before the model sees the paragraph:
citations, references, labels, maths, numbers and LaTeX commands become tokens such as [[T3]], and each must come
back exactly once. A rewritten paragraph is kept only if it passes every gate, otherwise the original stays:
  1. every token back exactly once, and no new LaTeX or maths
  2. about the same length (0.6 to 1.3 times as many words)
  3. the same meaning (sentence-embedding similarity of at least 0.88)
  4. no harder to read (Flesch reading ease may not fall by more than 5)
  5. nothing new: no number, analysis or claim your notes or the paper do not already have (the fact check)
  6. the detector scores it lower than before
A paragraph that fails is tried once more with the reason, then left as it was. The whole paper then goes through
the gates every revision shares (it compiles, keeps to the page limit, and the flagged share does not rise).

The paper is still yours to disclose: if the venue asks how AI tools were used, the desk check keeps asking.
"""
import re

from .. import log, textutil
from ..agents import facts
from ..lab import ai_signal
from ..lab.prose import paragraphs as prose_paragraphs

LENGTH = (0.6, 1.3)
SAME_MEANING = 0.88
READABILITY_DROP = 5
MAX_PARAGRAPHS = 8
MIN_WORDS = 40
PROTECT = re.compile(
    r"\$\$.*?\$\$|\$[^$]*\$|\\\(.*?\\\)|\\\[.*?\\\]"  # maths
    r"|\\[a-zA-Z]+\*?(?:\[[^\]]*\])*(?:\{(?:[^{}]|\{[^{}]*\})*\})+"  # a command with its arguments
    r"|\\[a-zA-Z]+\*?|\\[%&#_$]|~"  # a bare command, an escaped character, a tie
    r"|\d+(?:[.,]\d+)*(?:\s?(?:\\%|%|x|×))?",  # numbers, with a percent sign or "x"
    re.S)
TOKEN = re.compile(r"\[\[T(\d+)\]\]")
STYLE = """Rewrite this paragraph from a research paper so it reads the way a careful human researcher writes, without
changing what it says. It is the author's own work; you are only editing its style.

- Keep every token like [[T3]] exactly as written, each one exactly once, in a sensible place. They stand for citations,
  numbers, maths, references and LaTeX commands, so treat each like the word or number it replaces.
- Keep every claim exactly as strong as it is: do not add or remove hedges ("may", "suggests"), and keep the technical terms.
- Do not add anything: no facts, examples, numbers, citations, comparisons or opinions.
- Vary sentence length and openings; prefer concrete subjects and active verbs; cut filler and stock phrases such as
  "delve", "leverage", "crucial", "pivotal", "notably", "furthermore", "moreover", "in the realm of", "seamless",
  "a testament to", "plays a key role"; avoid lists of three adjectives and dashes used for drama.
- Plain text only: no LaTeX commands, no $, no markdown.
{habits}{feedback}
PARAGRAPH
{paragraph}

Respond with JSON only: {{"paragraph": "<the rewritten paragraph>"}}"""


def protect(text):
    """(text with tokens, {token: original})"""
    table = {}

    def lock(match):
        key = f"[[T{len(table)}]]"
        table[key] = match.group(0)
        return key

    return PROTECT.sub(lock, text), table


def restore(text, table):
    return TOKEN.sub(lambda m: table.get(m.group(0), m.group(0)), text)


def token_problem(original, rewritten):
    want = sorted(TOKEN.findall(original), key=int)
    have = sorted(TOKEN.findall(rewritten), key=int)
    if want != have:
        lost = sorted(set(want) - set(have), key=int)
        extra = [t for t in set(have) if have.count(t) > 1 or t not in want]
        return "tokens " + (f"missing: {', '.join('[[T' + t + ']]' for t in lost)}" if lost else "") + \
            (f" repeated or invented: {', '.join('[[T' + t + ']]' for t in extra)}" if extra else "")
    leftover = TOKEN.sub(" ", rewritten)
    if re.search(r"\\[a-zA-Z]|\$|\\\\", leftover):
        return "it added LaTeX or maths of its own"
    return None


def words(text):
    return re.findall(r"[A-Za-z]+(?:'[a-z]+)?", text)


def syllables(word):
    word = word.lower()
    groups = re.findall(r"[aeiouy]+", word)
    count = len(groups) - (1 if word.endswith("e") and len(groups) > 1 and not word.endswith("le") else 0)
    return max(1, count)


def reading_ease(text):
    """Flesch reading ease: higher is easier."""
    found = words(text)
    sentences = max(1, len(re.findall(r"[.!?](?:\s|$)", text)))
    if not found:
        return 0.0
    return 206.835 - 1.015 * len(found) / sentences - 84.6 * sum(syllables(w) for w in found) / len(found)


def plain(latex_paragraph):
    found = prose_paragraphs("\\begin{document}\\section{X}\n" + latex_paragraph + "\n\\end{document}")
    return " ".join(found)


def detector():
    """(score function, threshold): how far a passage is over the alarm level of whichever calibrated signal is
    worse, the neural detector or the writing-habits profile. Above 0 is flagged; a rewrite must lower it."""
    from ..lab import style

    cal = ai_signal.calibration()
    used = [n for n, d in cal["detectors"].items() if d["used"]]
    profile = cal.get("style")
    if not used and not profile:
        raise ai_signal.LabError("No detector passed calibration, so there is nothing to steer by.")

    def margin(text):
        out = []
        if used:
            out.append(ai_signal.score(text, [used[0]])[used[0]] - cal["detectors"][used[0]]["threshold"])
        if profile:
            out.append(style.score(text, profile) - profile["threshold"])
        return max(out)

    return margin, 0.0


def habits_of(text):
    """The writing habits that make this passage read as machine-written, as instructions for the rewrite."""
    from ..lab import style

    profile = style.model()
    if not profile:
        return ""
    found = style.reasons(text, profile, top=4)
    if not found:
        return ""
    return ("\nWhat makes this paragraph read as machine-written, compared with human research papers (fix these, without adding "
            "anything that is not already there):\n" + "\n".join(f"- {r['what']}: {r['fix']}" for r in found) + "\n")


# Fixed, meaning-preserving substitutions: filler that adds no content, and inflated words with a plain equal.
# Applied outside maths, citations and commands, with no model call.
def _verb(stem_to):
    forms = {"e": "use", "es": "uses", "ed": "used", "ing": "using"}
    return lambda m: _case(m.group(0), forms[m.group(1).lower()])


def _case(original, replacement):
    """Keep a capital where the original word had one (a sentence start)."""
    return replacement[:1].upper() + replacement[1:] if original[:1].isupper() else replacement


PLAIN = [  # (pattern, replacement, flags)
    (r"\b(?:Furthermore|Moreover|Additionally|In addition|Notably|Importantly|Crucially),\s+(\w)", lambda m: m.group(1).upper(), 0),
    (r"\bIt is (?:worth noting|important to note|noteworthy) that\s+(\w)", lambda m: m.group(1).upper(), 0),
    (r"\bit is (?:worth noting|important to note) that\s+", "", 0),
    (r"\bin order to\b", lambda m: _case(m.group(0), "to"), re.I),
    (r"\butiliz(e|es|ed|ing)\b", _verb("use"), re.I),
    (r"\butilization\b", lambda m: _case(m.group(0), "use"), re.I),
    (r"\bleverag(e|es|ed|ing)\b", _verb("use"), re.I),
    (r"\ba (?:plethora|myriad) of\b", lambda m: _case(m.group(0), "many"), re.I),
    (r"\bdue to the fact that\b", lambda m: _case(m.group(0), "because"), re.I),
    (r"\bin the realm of\b", lambda m: _case(m.group(0), "in"), re.I),
    (r"\bdelve(s?) into\b", lambda m: _case(m.group(0), "examine" + m.group(1)), re.I),
    (r"\bdelved into\b", lambda m: _case(m.group(0), "examined"), re.I),
    (r"\bdelving into\b", lambda m: _case(m.group(0), "examining"), re.I),
    (r"\bseamlessly\s+", "", re.I),
]


def plain_pass(tex):
    """The paper with stock filler removed. Returns (new tex, number of changes). No model, nothing new can be said."""
    head, sep, body = tex.partition("\\begin{document}")
    if not sep:
        head, body = "", tex
    cut = re.search(r"\\bibliography\{|\\begin\{thebibliography\}|\\printbibliography", body)
    main, rest = (body[:cut.start()], body[cut.start():]) if cut else (body, "")
    locked, table = protect(main)
    count = 0
    for pattern, replacement, flags in PLAIN:
        locked, n = re.subn(pattern, replacement, locked, flags=flags)
        count += n
    return (head + sep if sep else "") + restore(locked, table) + rest, count


def candidates(tex, score, threshold, limit=MAX_PARAGRAPHS):
    """The body's prose paragraphs the detector flags, most machine-like first: [(latex paragraph, plain text, score)]."""
    body = tex.split("\\begin{document}", 1)[-1]
    body = re.split(r"\\bibliography\{|\\begin\{thebibliography\}|\\printbibliography|\\appendix\b", body)[0]
    found = []
    for block in re.split(r"\n\s*\n", body):
        # a heading or label line directly above the text belongs to the structure, not the paragraph
        block = re.sub(r"\A(?:\s*\\(?:section|subsection|subsubsection|paragraph|label)\*?(?:\[[^\]]*\])?\{[^{}]*\}[^\n]*\n)+", "", block)
        block = block.strip()
        if not block or re.match(r"\\(?:begin|section|subsection|subsubsection|paragraph|caption|item|maketitle|title|author|label)\b", block):
            continue
        if re.search(r"\\begin\{|\\end\{|(?<!\\)%", block) or block.count("\n") > 40:
            continue
        text = plain(block)
        if len(text.split()) < MIN_WORDS:
            continue
        value = score(text)
        if value > threshold:
            found.append((block, text, value))
    found.sort(key=lambda item: -item[2])
    return found[:limit]


def _parse(text):
    data = textutil.parse_json(text)
    if isinstance(data, dict) and isinstance(data.get("paragraph"), str) and data["paragraph"].strip():
        return data["paragraph"].strip()
    return None


def rewrite(block, text, value, notes, router, score, similar, tries=2, habits=""):
    """One paragraph. Returns (new LaTeX paragraph or None, why it was not kept)."""
    locked, table = protect(block)
    feedback, why = "", ""
    for _ in range(tries):
        answer = router.generate("writer", [STYLE.format(paragraph=locked, feedback=feedback, habits=habits)], temperature=0.7, parse=_parse)
        why = token_problem(locked, answer)
        if not why:
            new_block = restore(answer, table)
            new_text = plain(new_block)
            ratio = len(new_text.split()) / max(1, len(text.split()))
            if not LENGTH[0] <= ratio <= LENGTH[1]:
                why = f"its length changed too much ({ratio:.2f} times the original)"
            elif similar(text, new_text) < SAME_MEANING:
                why = "its meaning drifted from the original"
            elif reading_ease(new_text) < reading_ease(text) - READABILITY_DROP:
                why = "it became harder to read"
            else:
                # restating the paragraph's own claims is the point; anything beyond them and the notes is not
                flagged = facts.problems(block, new_block, notes + "\n\n" + block)
                if flagged:
                    why = "it added something not in your notes: " + "; ".join(flagged[:3])
                elif score(new_text) >= value:
                    why = "its writing habits did not move toward human papers (the detectors did not score it lower)"
                else:
                    return new_block, ""
        feedback = f"\nYour last attempt was not used because {why}. Fix that.\n"
    return None, why


def similarity_fn():
    from ..lab.overlap import embed

    def similar(a, b):
        vectors = embed([a, b])
        return float(vectors[0] @ vectors[1])

    return similar


def humanise(tex, notes, router, score=None, threshold=None, similar=None, limit=MAX_PARAGRAPHS, plain_first=True):
    """The paper with stock filler removed (free) and its flagged paragraphs rewritten where every gate passed.
    Returns (new tex, kept, refused, plain changes)."""
    if score is None:
        score, threshold = detector()
    similar = similar or similarity_fn()
    new, plain_changes = plain_pass(tex) if plain_first else (tex, 0)
    if plain_changes:
        log(f"   removed {plain_changes} stock phrase(s) without a model")
    kept, refused = [], []
    found = candidates(new, score, threshold, limit)
    log(f"   {len(found)} flagged paragraph(s) to rewrite")
    for block, text, value in found:
        rewritten, why = rewrite(block, text, value, notes, router, score, similar, habits=habits_of(text))
        if rewritten and new.count(block) == 1:
            new = new.replace(block, rewritten)
            kept.append({"before": block, "after": rewritten})
        else:
            refused.append({"paragraph": text[:200], "why": why or "the paragraph appears more than once"})
    return new, kept, refused, plain_changes
