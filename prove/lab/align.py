"""A paper aligned with one source's full text by meaning, sentence by sentence, to find whole-paper paraphrases.

Three things a rewording does that a plain sentence-to-sentence comparison misses:
  renamed terms   the method gets a new name ("DuoLex" for "BERT"); a name that only one side uses is replaced by the same
                  neutral words on both sides before embedding, so the name does not pull two equal sentences apart
  merged/split    two source sentences become one, or one becomes two; every sentence is also compared as part of a window
                  with its neighbour, on both sides
  order           a paraphrase keeps the source's order of ideas, a related paper that happens to say a few similar things
                  does not: `in_order` counts the aligned sentences whose source positions rise (longest increasing run)
The decision thresholds live in overlap.py and were chosen on the development split of benchmarks/plagiarism_suite.py.

Idea of aligning a paper with a source's full text by 5-word overlap and sentence-embedding similarity from the Sankalan
plagiarism checker (K-Rohit-Reddy/Sankalan, MIT); this code, the windows, the renaming and the order test are Prove's own.
"""
import bisect
import re

# A name: CamelCase (DuoLex, ResNet), an acronym (BERT, LSTM), or capitalised parts joined by a hyphen (Sentence-BERT)
NAME = re.compile(r"\b(?:[A-Z][a-z0-9]*[A-Z][A-Za-z0-9]*|[A-Z]{2,}[a-z0-9]*s?|[A-Z][a-z]+(?=-[A-Z]))(?:-[A-Z][A-Za-z0-9]*)*\b")
NEUTRAL = "the method"
MAX_SOURCE = 600  # source sentences compared (windows double it)


def names(texts):
    return {m.group(0) for t in texts for m in NAME.finditer(t)}


def neutralise(texts, drop):
    """The texts with every name in `drop` replaced by the neutral words, longest first so "Sentence-BERT" goes whole."""
    if not drop:
        return list(texts)
    pattern = re.compile(r"(?<![\w-])(?:" + "|".join(re.escape(n) for n in sorted(drop, key=len, reverse=True)) + r")(?![\w-])")
    return [pattern.sub(NEUTRAL, t) for t in texts]


def renamed(ours, theirs, extra=()):
    """Both sides with the names only one of them uses made neutral. `extra`: names the paper gives its own method, from
    the claim extraction, even when they are ordinary words ("Bypass Learning")."""
    mine, their_names = names(ours), names(theirs)
    joined = " ".join(theirs).lower()
    invented = {n for n in extra if n and len(n) > 2 and n.lower() not in joined}  # a name the source also uses is not renamed
    ours = neutralise(ours, (mine - their_names) | invented)
    return ours, neutralise(theirs, their_names - mine)


def windows(sents, size=2):
    """[(first, last, text)]: every sentence alone and every run of `size` neighbours joined."""
    out = [(i, i, s) for i, s in enumerate(sents)]
    if size > 1:
        out += [(i, i + size - 1, " ".join(sents[i: i + size])) for i in range(len(sents) - size + 1)]
    return out


def in_order(pairs):
    """Length of the longest run of (our sentence, their position) pairs whose positions rise with ours."""
    tails = []
    for _, position in sorted(pairs):
        k = bisect.bisect_left(tails, position)
        if k == len(tails):
            tails.append(position)
        else:
            tails[k] = position
    return len(tails)


def align(ours, theirs, embed_fn, use_windows=True, rename=True, extra_names=()):
    """{our sentence number: (best source passage, similarity, source position)} for every sentence of ours."""
    theirs = theirs[:MAX_SOURCE]
    if not ours or not theirs:
        return {}
    a, b = renamed(ours, theirs, extra_names) if rename else (list(ours), list(theirs))
    size = 2 if use_windows else 1
    mine, their_units = windows(a, size), windows(b, size)
    sims = embed_fn([t for _, _, t in mine]) @ embed_fn([t for _, _, t in their_units]).T
    best = {}
    for row, (first, last, _) in zip(sims, mine):
        j = int(row.argmax())
        value = float(row[j])
        start, end, _ = their_units[j]
        passage = " ".join(theirs[start: end + 1])
        for n in range(first, last + 1):
            if value > best.get(n, ("", -1.0, 0))[1]:
                best[n] = (passage, value, start)
    return best


def summary(best, threshold):
    """(sentences at or above the threshold, how many of them follow the source's order)."""
    hits = [(n, pos) for n, (_, value, pos) in best.items() if value >= threshold]
    return len(hits), in_order(hits)
