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
  5b. the same claims: no comparison, direction, cause, strength or actor changed (a second model reads both)
  6. the detector scores it lower than before
Every flagged paragraph is rewritten in one pass, a few at a time in parallel. Each try asks for several versions in
one call; the gated version the detector scores lowest is kept, and the paragraph is tried again (with what failed and
what still reads as machine-written) until the detector reads it as clearly human or the tries run out. A paragraph with
no gated version stays as it was. The whole paper then goes through the gates every revision shares (it compiles, keeps
to the page limit, and the flagged share does not rise).

The paper is still yours to disclose: if the venue asks how AI tools were used, the desk check keeps asking.
"""
import re
import threading
from concurrent.futures import ThreadPoolExecutor

from .. import log, textutil
from ..agents import facts
from ..lab import ai_signal
from ..lab.prose import paragraphs as prose_paragraphs
from ..lab.prose import passages, sentences
from ..llm import LLMBusy, LLMError

LENGTH = (0.6, 1.3)
SAME_MEANING = 0.88
READABILITY_DROP = 5
MAX_PARAGRAPHS = None  # every flagged paragraph
MIN_WORDS = 12  # shorter units are scored inside their passage, as the detector reads them
TRIES = 3  # calls per paragraph
VERSIONS = 3  # versions asked for in one call
WORKERS = 3  # paragraphs rewritten at once: within free-tier rate limits
# the detector measures passages of 120-260 words that join neighbouring paragraphs, so a paragraph is done only when
# it is clearly under the alarm level, not just under it
MARGIN = 0.5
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
- Do not add anything: no facts, examples, numbers, citations, comparisons or opinions. Do not add a cause or
  consequence ("because", "so", "thus") the paragraph does not state, do not drop a comparison it makes ("falls behind",
  "outperforms"), keep the direction of every change ("improves", "drops", "rises") and keep plans exactly as tentative
  as they are ("will explore" stays "will explore").
- Write like a human researcher, not a model:
  - mix sentence lengths widely: a few long sentences (25-40 words) that join related points with "and", "which" or
    "while", next to medium ones; avoid runs of short, choppy sentences;
  - prefer short, plain words to long ones where a plain word means exactly the same (use, show, part, way), but keep
    every technical term and name;
  - do not hang ", enabling ...", ", allowing ...", ", making ..." clauses off the end of a sentence; give the idea its
    own verb or sentence;
  - say "we" and "our" for what the authors did or designed, where the paragraph describes their own work; do not
    wrap statements in "we find" or "we see";
  - repeat a key term instead of cycling through synonyms; start a sentence with "However", "Thus" or "In contrast"
    only where that logic is already there;
  - cut filler and stock phrases such as "delve", "leverage", "crucial", "pivotal", "notably", "furthermore",
    "moreover", "in the realm of", "seamless", "a testament to", "plays a key role"; no lists of three adjectives,
    no dashes used for drama.
- Plain text only: no LaTeX commands, no $, no markdown.
{habits}{feedback}
PARAGRAPH
{paragraph}

Write {versions} different versions, each following every rule above.
Respond with JSON only: {{"paragraphs": ["<version 1>", "<version 2>", ...]}}"""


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
    worse, the neural detector or the writing-habits profile. Above 0 is flagged; a rewrite must lower it.
    The habits profile steers only while it votes in ai_signal.measure; otherwise it already counts inside the
    combined detector, and steering by it alone would rewrite paragraphs the measurement does not flag."""
    from ..lab import style

    cal = ai_signal.calibration()
    used = [n for n, d in cal["detectors"].items() if d["used"]]
    profile = cal.get("style")
    if used and profile and not profile.get("vote", True):
        profile = None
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


STRUCTURE = re.compile(r"\\(?:begin|section|subsection|subsubsection|paragraph|caption|item|maketitle|title|author|label)\b")
COMMENT_LINE = re.compile(r"^[^\n]*(?<!\\)%[^\n]*$", re.M)
ITEM = re.compile(r"\\item\b(?:\[[^\]]*\])?(.*?)(?=\\item\b|\\end\{(?:itemize|enumerate|description)\}|\Z)", re.S)


def units(tex):
    """The body's prose a rewrite may touch, in order: paragraphs, the abstract's text, the lead-in to a list, the text
    of each list item, and the runs of lines between comment lines (a line with a % comment is never touched)."""
    body = tex.split("\\begin{document}", 1)[-1]
    body = re.split(r"\\bibliography\{|\\begin\{thebibliography\}|\\printbibliography|\\appendix\b", body)[0]
    out = []
    for block in re.split(r"\n\s*\n", body):
        # a heading or label line directly above the text belongs to the structure, not the paragraph
        block = re.sub(r"\A(?:\s*\\(?:section|subsection|subsubsection|paragraph|label)\*?(?:\[[^\]]*\])?\{[^{}]*\}[^\n]*\n)+", "", block)
        block = block.strip()
        abstract = re.fullmatch(r"\\begin\{abstract\}\s*(.*?)\s*\\end\{abstract\}", block, re.S)
        head = re.split(r"\\begin\{", block, maxsplit=1)[0].rstrip()
        # a lead-in that stops mid-sentence before a display is not a paragraph of its own
        pieces = [abstract.group(1)] if abstract else [head] if head == block or head.endswith((".", ":")) else []
        if not abstract and re.search(r"\\begin\{(?:itemize|enumerate|description)\}", block):
            pieces += [m.group(1) for m in ITEM.finditer(block)]
        for piece in pieces:
            for run in COMMENT_LINE.split(piece):
                run = run.strip()
                if (run and not STRUCTURE.match(run) and not re.search(r"\\begin\{|\\end\{|(?<!\\)%", run)
                        and run.count("\n") <= 40 and len(plain(run).split()) >= MIN_WORDS):
                    out.append(run)
    return out


def marks(latex):
    """The sentences that find a unit inside the detector's passages."""
    text = plain(latex)
    return [x for x in sentences(text) if len(x.split()) >= 4] or [text]


def in_context(tex, latex, score, cache=None):
    """The detector's score for the passage(s) `latex` falls in within `tex`, joined with its neighbours the way
    ai_signal.measure joins them (the worst passage if it spans two). Its own score if no passage holds it."""
    cache = {} if cache is None else cache
    found = marks(latex)
    hits = [p for p in passages(prose_paragraphs(tex)) if any(m in p for m in found)]
    for p in hits:
        if p not in cache:
            cache[p] = score(p)
    return max(cache[p] for p in hits) if hits else score(plain(latex))


def candidates(tex, score, threshold, limit=MAX_PARAGRAPHS, cache=None):
    """The prose units whose passage the detector flags, most machine-like first: [(latex, plain text, passage score)]."""
    cache = {} if cache is None else cache
    found = []
    for unit in units(tex):
        value = in_context(tex, unit, score, cache)
        if value > threshold:
            found.append((unit, plain(unit), value))
    found.sort(key=lambda item: -item[2])
    return found[:limit]


def _parse(text):
    """The versions in an answer: {"paragraphs": [...]}, or one {"paragraph": ...}."""
    data = textutil.parse_json(text)
    if not isinstance(data, dict):
        return None
    found = data.get("paragraphs") if isinstance(data.get("paragraphs"), list) else [data.get("paragraph")]
    # typographic characters (U+2011 hyphens, curly quotes) back to the plain ASCII the LaTeX source uses
    found = [ai_signal.plain_text(p) for p in found if isinstance(p, str) and p.strip()]
    return found or None


SAME_CLAIMS = """Paragraph B is a style rewrite of paragraph A from a research paper. Check, statement by statement, that B
says exactly what A says. Report every place where B
- states a comparison the other way round or between different things (which is higher, lower, better, worse, ahead, behind),
- changes the direction of a change (rises, falls, improves, worsens),
- adds a cause, reason or consequence A does not state, or drops one A states,
- makes a claim stronger or weaker (A "superior", B "better"; A "will explore", B "will build"; added or removed hedges),
- changes who did something (the authors, another method, the model),
- drops or adds a statement.
Wording, order and sentence breaks may differ freely. Ignore tokens like [[T3]] beyond their place in a statement.

A: {a}

B: {b}

Respond with JSON only: {{"differences": ["<each difference, quoting B>", ...]}} (an empty list if B says exactly what A says)"""


def claim_changes(original, rewritten, router):
    """What a rewrite says differently from the original (a model reads both). Raises LLMError if it cannot check."""
    def parse(text):
        data = textutil.parse_json(text)
        found = data.get("differences") if isinstance(data, dict) else None
        return [str(d) for d in found] if isinstance(found, list) else None

    return router.generate("fast", [SAME_CLAIMS.format(a=original, b=rewritten)], temperature=0, parse=parse)


def _check(locked, table, block, text, answer, similar):
    """(new LaTeX paragraph, its plain text, None) if `answer` passes the gates that need no model, else (.., why)."""
    why = token_problem(locked, answer)
    if why:
        return None, None, why
    new_block = restore(answer, table)
    new_text = plain(new_block)
    ratio = len(new_text.split()) / max(1, len(text.split()))
    if not LENGTH[0] <= ratio <= LENGTH[1]:
        return None, None, f"its length changed too much ({ratio:.2f} times the original)"
    if similar(text, new_text) < SAME_MEANING:
        return None, None, "its meaning drifted from the original"
    if reading_ease(new_text) < reading_ease(text) - READABILITY_DROP:
        return None, None, "it became harder to read"
    return new_block, new_text, None


def rewrite(block, text, value, notes, router, score, similar, tries=TRIES, habits="", target=None, versions=VERSIONS,
            context=None, on_best=None):
    """One paragraph. Returns (new LaTeX paragraph or None, why it was not kept).

    Each try asks for `versions` rewrites in one call. Those that pass the free gates are ranked by the detector, and
    the lowest that also passes the fact check becomes the best so far. The next try rewrites the best so far, told
    what failed and what still reads as machine-written, until the detector scores it under `target` (None: the first
    kept version is enough). Every gate always compares with the original paragraph, so meaning cannot drift by steps.
    context(new latex) scores a version inside its passage (then `value` is the passage's score before); on_best(new
    latex) hears of each new best version."""
    locked, table = protect(block)
    current, best, best_value, why, feedback = locked, None, value, "", ""
    for attempt in range(tries):
        answers = router.generate("writer", [STYLE.format(paragraph=current, feedback=feedback, habits=habits, versions=versions)],
                                  temperature=0.9, parse=_parse, sample=attempt)
        passed, reasons = [], []
        for answer in answers:
            new_block, new_text, problem = _check(locked, table, block, text, answer, similar)
            if problem:
                reasons.append(problem)
            else:
                passed.append((context(new_block) if context else score(new_text), new_block, new_text, answer))
        passed.sort(key=lambda item: item[0])
        improved = False
        for new_value, new_block, new_text, answer in passed:
            if new_value >= best_value:
                reasons.append("its writing habits did not move toward human papers (the detectors did not score it lower)")
                break
            # restating the paragraph's own claims is the point; anything beyond them and the notes is not
            flagged = facts.problems(block, new_block, notes + "\n\n" + block)
            if flagged:
                reasons.append("it added something not in your notes: " + "; ".join(flagged[:3]))
                continue
            changed = claim_changes(locked, answer, router)
            if changed:
                reasons.append("it changed what the paragraph says: " + "; ".join(changed[:3]))
                continue
            best, best_value, current, improved = new_block, new_value, answer, True
            habits = habits_of(new_text)
            if on_best:
                on_best(new_block)
            break
        if best and (target is None or best_value <= target):
            return best, ""
        why = reasons[0] if reasons and not improved else why
        feedback = ("\nYour last attempt was not used because " + "; ".join(dict.fromkeys(reasons)) + ". Fix that.\n"
                    if not improved else
                    "\nThis is your best version so far. It still reads as machine-written: change its sentence rhythm "
                    "and wording further, keeping every rule.\n")
    return (best, "") if best else (None, why or "no version passed the gates")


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
    lock = threading.Lock()  # the local detector and embedding models run one passage at a time

    def locked(fn):
        def call(*args):
            with lock:
                return fn(*args)
        return call

    score_one, similar_one, cache = locked(score), locked(similar), {}
    target = threshold - MARGIN
    # a unit just under the line can still sit in a flagged passage once its neighbours change
    found = candidates(new, score_one, target, limit, cache)
    found = [f for f in found if new.count(f[0]) == 1]
    log(f"   {len(found)} flagged paragraph(s) to rewrite, {WORKERS} at a time")
    live, base = {}, new  # unit -> its best version so far, so each passage is scored with its neighbours' rewrites

    def doc_with(block, latex):
        with lock:
            others = dict(live)
        doc = base
        for unit, version in others.items():
            if unit != block:
                doc = doc.replace(unit, version)
        return doc.replace(block, latex)

    def one(item):
        block, text, value = item

        def remember(latex):
            with lock:
                live[block] = latex

        try:
            return rewrite(block, text, value, notes, router, score_one, similar_one, habits=locked(habits_of)(text), target=target,
                           context=lambda latex: in_context(doc_with(block, latex), latex, score_one, cache), on_best=remember)
        except LLMBusy:
            raise
        except LLMError as exc:  # one paragraph's failed call leaves that paragraph as it was
            return None, f"a model call failed: {str(exc)[:160]}"

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        results = list(pool.map(one, found))
    done = {}
    for (block, text, _value), (rewritten, why) in zip(found, results):
        if rewritten and rewritten.rstrip()[-1:] != block.rstrip()[-1:]:  # a lead-in must still lead into its list
            refused.append({"paragraph": text[:200], "why": "its last character changed"})
        elif rewritten:
            done[block] = rewritten
        else:
            refused.append({"paragraph": text[:200], "why": why or "no version passed the gates"})
    # a rewrite counts only if its passage, with every neighbour's rewrite in place, is no longer flagged; otherwise
    # the author's own wording stays (repeated until no undo flags another passage)
    while True:
        doc = base
        for block, rewritten in done.items():
            doc = doc.replace(block, rewritten)
        still = [b for b, r in done.items() if in_context(doc, r, score_one, cache) > threshold]
        if not still:
            break
        for block in still:
            refused.append({"paragraph": plain(block)[:200], "why": "its passage is still flagged with every rewrite in place"})
            del done[block]
    new = doc
    kept = [{"before": b, "after": r} for b, r in done.items()]
    log(f"   rewrote {len(kept)} paragraph(s); {len(refused)} left as they were")
    return new, kept, refused, plain_changes
