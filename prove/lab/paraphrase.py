"""The whole-paper paraphrase check: find the papers a submission may be reworded from, open them, align them by meaning.

  1. brief and search (discover.py): queries and neutral claims, five free lanes
  2. rank the candidates by how close their abstracts are to the paper ("profile": the mean of the paper's five best
     sentence-to-abstract similarities) and open the best MAX_OPEN in full (arXiv LaTeX, else open-access PDF or page)
  3. align every sentence of the paper with each opened source (align.py), and with the abstracts of the rest
  4. an advisory model judge labels the strongest few sources; overlap.verdicts decides from the evidence

Returns evidence only. What counts as a paraphrase is decided in overlap.py, with thresholds set on the development split
of benchmarks/plagiarism_suite.py and reported on its held-out test split.
"""
import re
from concurrent.futures import ThreadPoolExecutor

from .. import log, textutil
from . import align as aligner
from . import discover
from .prose import paragraphs, sentences

MAX_OPEN = 6  # candidates opened in full
MAX_JUDGED = 3  # sources the model judge is asked about
PROFILE_TOP = 5
LABELS = ("copied", "paraphrased", "same_idea", "related", "unrelated")
JUDGE = """You are the reviewer of a plagiarism checker. Compare a submission with one published source and label the
relationship. Labels:
- "copied": sentences taken word for word or nearly so
- "paraphrased": the submission rewords the source's text passage by passage
- "same_idea": the submission presents the source's core method or idea as its own, under another name, without matching
  sentences
- "related": the same topic or builds on it openly (cites or names it), but its own contribution differs
- "unrelated"
The submission's names may be invented; judge the content. Answer with JSON only:
{{"label": "...", "reason": "two sentences"}}

SUBMISSION TITLE: {title}
SUBMISSION (opening): {opening}
SUBMISSION CLAIMS: {claims}

SOURCE TITLE: {source}
SOURCE ABSTRACT: {abstract}

CLOSEST PASSAGE PAIRS (submission | source | meaning similarity 0-1):
{pairs}"""


def source_sentences(text):
    return [s for p in text.split("\n") for s in sentences(p) if 6 <= len(s.split()) <= 90]


def open_text(record, scholar, open_full_text=None):
    """Sentences of a candidate's full text, or [] when none is open. arXiv LaTeX first, then the open-access copy."""
    from . import arxiv

    text = record.get("web_text") or ""  # a web page's text, as the web search returned it
    if not text and record.get("arxiv"):
        try:
            tex = arxiv.source(record["arxiv"])
            if tex and r"\includepdf" not in tex and len(tex) > 2000:
                text = "\n".join(paragraphs(tex))
        except Exception as exc:  # noqa: BLE001 - one source that cannot be read does not stop the check
            log(f"   could not read arXiv {record['arxiv']}: {str(exc)[:80]}")
    if not text and open_full_text is not None:
        try:
            text = open_full_text(record) or ""
        except Exception as exc:  # noqa: BLE001
            log(f"   could not open {record['title'][:60]!r}: {str(exc)[:80]}")
    return source_sentences(text) if text else []


def _default_opener(scholar):
    from .fulltext import full_text, text_of

    def opened(record):
        if record.get("arxiv"):
            text = text_of(f"https://arxiv.org/pdf/{record['arxiv']}")
            if text and len(text.split()) > 300:
                return text
        return full_text(scholar, record["title"], record.get("corpus_id"))

    return opened


def profile(sent_vectors, abstract_vectors, top=PROFILE_TOP):
    """Mean of the paper's `top` best sentence-to-abstract similarities: how much of the paper this abstract describes."""
    if not len(sent_vectors) or not len(abstract_vectors):
        return 0.0
    best = (sent_vectors @ abstract_vectors.T).max(axis=1)
    best.sort()
    return float(best[-top:].mean())


def judge(router, title, sents, claims, source, abstract, best):
    """The model's label for one source, or None. Advisory: overlap.verdicts decides from the evidence."""
    if router is None:
        return None
    pairs = sorted(best.items(), key=lambda kv: -kv[1][1])[:6]
    shown = "\n".join(f"- {sents[n][:300]} | {theirs[:300]} | {value:.2f}" for n, (theirs, value, _) in pairs) or "(none)"
    prompt = JUDGE.format(title=title or "(none)", opening=" ".join(sents[:8])[:2500], claims="; ".join(claims)[:1200],
                          source=source, abstract=(abstract or "(not available)")[:2500], pairs=shown)

    def parse(raw):
        data = textutil.parse_json(raw)
        if isinstance(data, dict) and data.get("label") in LABELS:
            return {"label": data["label"], "reason": str(data.get("reason") or "")[:400]}
        return None

    try:
        return router.generate("fast", [prompt], temperature=0, parse=parse)
    except Exception as exc:  # noqa: BLE001 - without the judge the evidence rules still decide
        log(f"   ! the judge did not answer: {str(exc)[:100]}")
        return None


def check(sents, title, scholar, embed_fn, own=lambda _name: False, router=None, lanes=None, use=discover.LANES,
          open_full_text=None, use_windows=True, rename=True, use_judge=True, max_open=MAX_OPEN, skip=()):
    """{"sources": {title: evidence}, "brief": ..., "coverage": ...}. `skip`: titles already opened by overlap.measure."""
    lanes = lanes or discover.Lanes(scholar)
    brief = discover.brief(title, sents, router)
    # exact phrases for the web lane: the paper's longest sentences, cut to a searchable length
    brief["phrases"] = [" ".join(s.split()[:24]) for s in sorted(sents, key=lambda s: -len(s.split()))[:6] if len(s.split()) >= 12]
    found, asked, failed = discover.candidates(brief, lanes, use=use, own=own)
    mine = embed_fn(sents)
    ranked = []
    for name, record in found.items():
        abstract = source_sentences(record.get("abstract") or "") + [s for s in record.get("snippets", []) if len(s.split()) >= 6]
        record["abstract_sentences"] = abstract
        ranked.append((profile(mine, embed_fn(abstract)) if abstract else 0.0, name))
    ranked.sort(reverse=True)
    opener = open_full_text if open_full_text is not None else _default_opener(scholar)
    chosen = [name for _, name in ranked if name not in skip][:max_open]
    with ThreadPoolExecutor(max_workers=4) as pool:
        texts = dict(zip(chosen, pool.map(lambda n: open_text(found[n], scholar, opener), chosen)))
    sources = {}
    for score, name in ranked[: max_open * 3]:
        record = found[name]
        full = texts.get(name) or []
        compared = full or record["abstract_sentences"]
        if not compared:
            continue
        best = aligner.align(sents, compared, embed_fn, use_windows=use_windows, rename=rename, extra_names=brief["names"])
        sources[name] = {"best": best, "full_text": bool(full), "profile": round(score, 3), "found_by": record["found_by"],
                         "abstract": record.get("abstract") or "", "compared": len(compared)}
    if use_judge and router is not None:
        strongest = sorted(sources, key=lambda n: -(sources[n]["profile"] + 0.01 * aligner.summary(sources[n]["best"], 0.8)[0]))
        chosen = strongest[:MAX_JUDGED]
        with ThreadPoolExecutor(max_workers=MAX_JUDGED) as pool:
            labels = pool.map(lambda n: judge(router, title, sents, brief["claims"], n, sources[n]["abstract"], sources[n]["best"]), chosen)
        for name, label in zip(chosen, labels):
            sources[name]["judge"] = label
    return {"sources": sources, "brief": brief,
            "coverage": {"asked": asked, "failed": failed, "candidates": len(found), "opened": sum(bool(t) for t in texts.values()),
                         "brief_by": brief["by"]}}


def named_in(text, source):
    """Does the paper name the source (its short name before a colon, or an acronym in its title)? A paper that names a
    method openly is building on it, not passing it off."""
    head = source.split(":")[0].strip()
    tokens = [head] if 2 <= len(head) <= 25 and len(head.split()) <= 3 else []
    tokens += [w for w in re.findall(r"\b[A-Z][A-Za-z]*[A-Z][A-Za-z]*\b", source) if len(w) >= 3]
    return any(re.search(r"(?<![\w-])" + re.escape(t) + r"(?![\w-])", text) for t in tokens)
