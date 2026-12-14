"""Text this paper shares with published papers.

Every sentence is looked up twice: an exact phrase in OpenAlex's full-text index, which is what finds copies, and the
sentence's meaning in Semantic Scholar's, which finds rewordings. Papers that match, and papers this one cites, are then
compared whole when arXiv has them. In a test with 20 sentences copied from 20 published papers, 13 were traced to
their source (see TRACED); a copied paragraph gives several chances, a single copied sentence can be missed.
The score is the share of the paper's words inside a run of at least MIN_RUN identical words, the way
similarity reports count it, with quotations and the bibliography left out. Close rewordings are listed
separately and do not count towards the score. Paywalled papers, theses, websites and student-paper
databases are not searched, so a clean result here is not a clean Turnitin or iThenticate report.
"""
import hashlib
import threading
import re
import time
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache

from .. import ROOT, log
from ..scholar import Scholar, similarity
from . import arxiv
from .ai_signal import LabError, _local
from .openalex import OpenAlex, phrase_of
from .prose import paragraphs, sentences

MIN_RUN = 8
CLOSE = 0.88  # sentence-embedding similarity that reads as the same sentence reworded
# Copied with a word swapped every few words: no 8-word run survives, but a third of the sentence's 5-word sequences
# are still the source's. (Half, as some checkers use, can only be reached by sentences that already share an 8-word run.)
NEAR_COPY = 0.35
NEAR_COPY_SHARED = 3  # and at least this many shared 5-word sequences, so a short stock phrase is not a copy
SHINGLE = 5
MIN_PAIRS = 2  # sentences that make a source "copied" or "paraphrased" rather than one coincidence
MAX_OPEN = 8  # candidate sources whose open-access full text is fetched and compared
MIRROR = 0.6  # a source whose matched sentences are mostly another's is a copy of it, listed under it
# A paraphrased source: several of our sentences each close in meaning to it. Measured on model-paraphrased abstracts
# (the source's three closest sentences: 0.76 to 0.89) against original papers beside the papers on their own topic
# (one sentence up to 0.92, a related-work line describing that paper; the second at most 0.76, the third at most 0.68).
INCONCLUSIVE = 0.25  # share of failed lookups above which a check proves nothing either way
LOOSE = 0.75
LOOSE_SENTENCES = 3
# Whole-paper paraphrase (paraphrase.py, align.py): a source opened in full and aligned with every sentence by meaning, with
# windows of two sentences and renamed terms made neutral. Set on the development split of benchmarks/plagiarism_suite.py
# only (see plagiarism_bench.json, "calibration"); the test split was not used to choose them.
ALIGN = 0.80  # a sentence aligned with the source
ALIGN_MIN = 6  # and at least this many aligned sentences in the source's own order
ALIGN_SHARE = 0.25  # making up at least this share of the paper
ALIGN_JUDGED = 0.75  # weaker evidence that flags only when the model judge also says "paraphrased" or "copied":
JUDGED_MIN = 4  # this many sentences, in order, at ALIGN_JUDGED
IDEA_PROFILE = 0.60  # "same idea" (the judge's label, no matching sentences): the source's abstract must be this close
PHRASE_BUDGET = 90  # seconds each exact-phrase service may spend on one check
PER_SOURCE = 300  # sentences of one source compared by meaning, and in all:
COMPARED = 2500
EMBEDDER = "sentence-transformers/all-MiniLM-L6-v2"
EMBED_BATCH = 16  # small batches keep memory low on a laptop (vectors are the same at any batch size)
TRACED = 65  # per cent of single copied sentences traced in the planted test
WORD = re.compile(r"[a-z0-9]+")


def words(text):
    return WORD.findall(text.lower())


@lru_cache(maxsize=1)
def _embedder():
    from transformers import AutoModel, AutoTokenizer

    path = _local(EMBEDDER)
    return AutoTokenizer.from_pretrained(path), AutoModel.from_pretrained(path, use_safetensors=True).eval()


EMBED_CACHE = ROOT / ".cache" / "embeddings.sqlite"
_cache_lock = threading.Lock()


def _vector_cache():
    import sqlite3

    EMBED_CACHE.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(EMBED_CACHE, timeout=30)
    db.execute("CREATE TABLE IF NOT EXISTS v (k TEXT PRIMARY KEY, vec BLOB)")
    return db


def embed(texts):
    """Unit vectors, one row per text. Vectors are cached on disk by text (a topic paper's abstract or a source's sentence
    is embedded once, for every paper and user), and the rest are batched by length so short sentences are not padded
    to the longest one: the same vectors, several times faster."""
    import numpy as np
    import torch

    texts = list(texts)
    if not texts:
        return np.zeros((0, 384), dtype="float32")
    keys = [hashlib.sha256((EMBEDDER + "|256|" + t).encode("utf-8")).hexdigest()[:32] for t in texts]
    found = {}
    try:
        with _cache_lock:
            db = _vector_cache()
            for i in range(0, len(keys), 500):
                part = keys[i: i + 500]
                for k, blob in db.execute(f"SELECT k, vec FROM v WHERE k IN ({','.join('?' * len(part))})", part):
                    found[k] = np.frombuffer(blob, dtype="float32")
            db.close()
    except Exception as exc:  # noqa: BLE001 - a broken cache only costs time
        log(f"   ! vector cache not read: {exc}")
    todo = sorted({k: t for k, t in zip(keys, texts) if k not in found}.items(), key=lambda kt: len(kt[1]))
    if todo:
        tok, model = _embedder()
        with torch.inference_mode():
            for i in range(0, len(todo), EMBED_BATCH):
                part = todo[i: i + EMBED_BATCH]
                batch = tok([t for _, t in part], return_tensors="pt", truncation=True, max_length=256, padding=True)
                mask = batch.attention_mask[..., None].float()
                mean = (model(**batch).last_hidden_state * mask).sum(1) / mask.sum(1)
                for (k, _), row in zip(part, torch.nn.functional.normalize(mean, dim=-1).numpy()):
                    found[k] = row.astype("float32")
        try:
            with _cache_lock:
                db = _vector_cache()
                db.executemany("INSERT OR REPLACE INTO v VALUES (?, ?)", [(k, found[k].tobytes()) for k, _ in todo])
                db.commit()
                db.close()
        except Exception as exc:  # noqa: BLE001
            log(f"   ! vector cache not written: {exc}")
    return np.stack([found[k] for k in keys])


def _cached_only(service, phrase):
    """A phrase service's cached answer, or None (not searched), once its time budget is spent."""
    spent = getattr(service, "spent", None)
    if spent is None:
        return None
    service.spent = True  # phrase() then answers from its cache only
    try:
        return service.phrase(phrase)
    finally:
        service.spent = spent


def runs(ours, theirs, min_run=MIN_RUN):
    """Maximal runs of identical words: [(start, length)] in `ours`."""
    index = {}
    for j in range(len(theirs) - min_run + 1):
        index.setdefault(tuple(theirs[j: j + min_run]), []).append(j)
    out, i = [], 0
    while i <= len(ours) - min_run:
        best = 0
        for j in index.get(tuple(ours[i: i + min_run]), ()):
            n = min_run
            while i + n < len(ours) and j + n < len(theirs) and ours[i + n] == theirs[j + n]:
                n += 1
            best = max(best, n)
        if best:
            out.append((i, best))
            i += best
        else:
            i += 1
    return out


class Own:
    """The paper's own copies: anything titled like this paper, or like an earlier version the author named.
    They are left out of the score and listed, so the author can see what was skipped."""

    def __init__(self, title="", own=()):
        self.titles = [(t, "same title as this paper") for t in [title] if t]
        self.titles += [(t, "an earlier version you listed") for t in own if t]
        self.skipped = {}

    def __call__(self, name):
        for title, why in self.titles:
            if name and similarity(name, title) > 0.9:
                self.skipped.setdefault(name, why)
                return True
        return False

    def report(self):
        return [{"source": s, "why": w} for s, w in self.skipped.items()]


def snippet_query(sentence):
    """The sentence as a snippet-search query: characters the search refuses (HTTP 400) become spaces."""
    return " ".join(re.sub(r"[|*^~<>{}\[\]\\\"]", " ", sentence).split())[:300]


def _snippets(scholar, sentence, own, ids=None):
    """[(source title, text)] for one sentence, or None when the search failed. `ids` collects each source's
    Semantic Scholar corpus id, the way to its open-access full text."""
    body = scholar._get("/snippet/search", {"query": snippet_query(sentence), "limit": 5})
    if body is None:
        return None
    found = []
    for hit in body.get("data", []):
        source = (hit.get("paper") or {}).get("title") or ""
        if ids is not None and source and (hit.get("paper") or {}).get("corpusId"):
            ids.setdefault(source, hit["paper"]["corpusId"])
        text = (hit.get("snippet") or {}).get("text") or ""
        if text and not own(source):  # the paper itself, if it is already online
            found.append((source, text))
    return found


def _cited_texts(scholar, cited, own, limit):
    own = own if callable(own) else (lambda _name: False)  # "is this the author's own earlier version?"
    out, checked = [], 0
    for name in cited[:limit]:
        if own(name):
            continue
        paper = scholar.match_title(name) or {}
        arxiv_id = (paper.get("externalIds") or {}).get("ArXiv")
        if paper.get("abstract"):
            out.append((name, paper["abstract"]))
        if not arxiv_id:
            continue
        try:
            text = "\n".join(paragraphs(arxiv.source(arxiv_id)))
        except Exception as exc:  # noqa: BLE001
            log(f"   could not read {name[:60]!r}: {str(exc)[:80]}")
            continue
        if text:
            checked += 1
            out.append((name, text))
    return out, checked


def shingles(ws, k=SHINGLE):
    return {tuple(ws[i:i + k]) for i in range(len(ws) - k + 1)}


def near_copies(sents, texts_by_source):
    """{(sentence number, source): share of the sentence's 5-word sequences found in that source}, at NEAR_COPY or more."""
    docs = {source: set().union(*(shingles(words(t)) for t in texts)) for source, texts in texts_by_source.items()}
    out = {}
    for n, sentence in enumerate(sents):
        mine = shingles(words(sentence))
        if not mine:
            continue
        for source, theirs in docs.items():
            shared = len(mine & theirs)
            share = shared / len(mine)
            if share >= NEAR_COPY and shared >= NEAR_COPY_SHARED:
                out[(n, source)] = round(share, 2)
    return out


def best_sentence(sentence, texts):
    """The source sentence that shares the most 5-word sequences with ours, to show side by side."""
    mine = shingles(words(sentence))
    candidates = [s for t in texts for s in sentences(t) if len(words(s)) >= 5]
    return max(candidates, key=lambda s: len(mine & shingles(words(s))), default="")


def aligned_hits(sents, item, threshold=None):
    """{our sentence number: (their passage, similarity)} of one aligned source at the threshold (ALIGN by default)."""
    threshold = ALIGN if threshold is None else threshold
    return {n: (theirs, round(value, 2)) for n, (theirs, value, _) in item["best"].items() if value >= threshold}


def aligned_rules(sents, aligned, by_source, text=""):
    """Whole-paper alignments (paraphrase.check) turned into evidence, by code: ({source: basis} forced to "paraphrased",
    {source: item} labelled "same idea", {sources opened in full}). The model judge's label is advisory: it flags only
    together with matching passages, or, for "same idea", with a close abstract and a paper that never names the source."""
    from .align import summary
    from .paraphrase import named_in

    forced, ideas, opened = {}, {}, set()
    closest = max((item.get("profile", 0) for item in aligned.values()), default=0)
    for source, item in aligned.items():
        key = next((k for k in by_source if similarity(k, source) > 0.9), source)
        if item.get("full_text"):
            opened.add(key)
        count, ordered = summary(item["best"], ALIGN)
        label = (item.get("judge") or {}).get("label")
        hits = {}
        if ordered >= ALIGN_MIN and count >= ALIGN_SHARE * len(sents):
            hits, forced[key] = aligned_hits(sents, item), "reworded passages across the paper"
        elif label in ("copied", "paraphrased") and summary(item["best"], ALIGN_JUDGED)[1] >= JUDGED_MIN:
            hits, forced[key] = aligned_hits(sents, item, ALIGN_JUDGED), "reworded passages across the paper; the model judge agreed"
        elif (label == "same_idea" and item.get("profile", 0) >= max(IDEA_PROFILE, closest) and not named_in(text, source)):
            # only the paper closest to this one of all candidates: a stolen idea's source is the paper most like it
            ideas[key] = item
        if hits:
            entry = by_source.setdefault(key, {"copied": {}, "paraphrased": {}})
            for n, pair in hits.items():
                if n not in entry["copied"] and pair[1] > entry["paraphrased"].get(n, ("", 0))[1]:
                    entry["paraphrased"][n] = pair
    return forced, ideas, opened


def verdicts(sents, copied, paraphrased, full_text, texts_by_source, close=None, aligned=None, text=""):
    """One entry per source, decided by code: "copied" with MIN_PAIRS copied sentences; "paraphrased" with MIN_PAIRS
    copied or reworded ones, or LOOSE_SENTENCES sentences each close in meaning to it (`close`: {source: {n: (theirs,
    value)}}), or a whole-paper alignment (`aligned`, see aligned_rules); "same idea" on the judge's label with no
    matching sentences (basis "judgement"); otherwise "one sentence". A source whose sentences are mostly another's is
    listed under it."""
    close = close or {}
    by_source = {}
    for (n, source), share in copied.items():
        by_source.setdefault(source, {"copied": {}, "paraphrased": {}})["copied"][n] = share
    for n, source, theirs, value in paraphrased:
        entry = by_source.setdefault(source, {"copied": {}, "paraphrased": {}})
        if n not in entry["copied"]:
            entry["paraphrased"][n] = (theirs, value)
    for source, found in close.items():
        if len(found) >= LOOSE_SENTENCES:  # only then do the looser pairs count as evidence
            entry = by_source.setdefault(source, {"copied": {}, "paraphrased": {}})
            for n, pair in found.items():
                if n not in entry["copied"]:
                    entry["paraphrased"].setdefault(n, pair)
    forced, ideas, opened = aligned_rules(sents, aligned or {}, by_source, text)
    out = []
    for source, found in by_source.items():
        total = len(found["copied"]) + len(found["paraphrased"])
        many_close = len(close.get(source, {})) >= LOOSE_SENTENCES
        verdict = ("copied" if len(found["copied"]) >= MIN_PAIRS else
                   "paraphrased" if source in forced or total >= MIN_PAIRS and (many_close or sum(v >= CLOSE for _, v in found["paraphrased"].values())
                                                                                + len(found["copied"]) >= MIN_PAIRS) else "one sentence")
        evidence = [{"ours": sents[n], "theirs": best_sentence(sents[n], texts_by_source.get(source, [])), "kind": "copied", "score": share}
                    for n, share in sorted(found["copied"].items(), key=lambda t: -t[1])]
        evidence += [{"ours": sents[n], "theirs": theirs, "kind": "reworded", "score": value}
                     for n, (theirs, value) in sorted(found["paraphrased"].items(), key=lambda t: -t[1][1])]
        out.append({"source": source, "verdict": verdict, "copied": len(found["copied"]), "reworded": len(found["paraphrased"]),
                    "sentences": sorted(set(found["copied"]) | set(found["paraphrased"])), "evidence": evidence[:8],
                    "full_text": source in full_text or source in opened, "also_found_at": [],
                    "basis": {"copied": "copied text", "paraphrased": forced.get(source, "reworded sentences")}.get(verdict)})
    flagged = {item["source"] for item in out if item["verdict"] != "one sentence"}
    for source, item in ideas.items():
        if source not in flagged:
            out = [o for o in out if o["source"] != source]
            out.append({"source": source, "verdict": "same idea", "copied": 0, "reworded": 0, "sentences": [], "evidence": [],
                        "full_text": item["full_text"], "also_found_at": [], "basis": "judgement",
                        "reason": (item.get("judge") or {}).get("reason", ""), "closeness": item["profile"]})
    order = {"copied": 0, "paraphrased": 1, "same idea": 2, "one sentence": 3}
    out.sort(key=lambda v: (order[v["verdict"]], -(v["copied"] + v["reworded"])))
    kept = []
    for item in out:
        mine = set(item["sentences"])
        host = next((k for k in kept if k["verdict"] != "one sentence" and mine and len(mine & set(k["sentences"])) >= MIRROR * len(mine)), None)
        if host and item["verdict"] != "one sentence":
            host["also_found_at"].append(item["source"])
        else:
            kept.append(item)
    for item in kept:
        item.pop("sentences")
    return kept


def _topic_texts(scholar, title, sents, own, limit=8):
    """[(title, abstract)] of published papers on the same topic, found by the title and the opening sentence."""
    queries = [q for q in (title, sents[0][:200] if sents else "") if q and len(q.split()) >= 3]
    out, seen = [], set()
    search = getattr(scholar, "search", None)
    for query in queries if search else []:
        try:
            found = search(query, limit=limit) or []
        except Exception as exc:  # noqa: BLE001 - topic search adds evidence; its failure leaves the sentence lookups
            log(f"   ! topic search failed: {str(exc)[:120]}")
            found = []
        for paper in found:
            name, abstract = paper.get("title") or "", paper.get("abstract") or ""
            if abstract and name and name not in seen and not own(name):
                seen.add(name)
                out.append((name, abstract))
    return out


def measure(tex, title="", cited=(), scholar=None, phrases=None, embed_fn=embed, max_sentences=150, max_cited=40, own=(), extra=None,
            open_full_text=None, topic_search=True, router=None, deep=None):
    """own: titles of the author's earlier versions of this same paper (a preprint under another title).
    extra: more exact-phrase sources (Europe PMC, Wikipedia); by default only when the real OpenAlex is used.
    deep: the whole-paper paraphrase check (paraphrase.py), on by default with the real services; a dict of its options
    (use, use_windows, rename, use_judge, max_open, model) or False. router: the model for its brief and judge."""
    if extra is None:
        from .phrases import free_sources

        extra = free_sources() if phrases is None else []
    scholar, phrases = scholar or Scholar(), phrases or OpenAlex()
    own = Own(title, own)
    body = "\n".join(paragraphs(tex))
    body = re.sub(r"\"[^\"]{20,400}\"", " ", body)  # quotations are allowed to match
    sents = [s for p in body.split("\n") for s in sentences(p) if len(words(s)) >= MIN_RUN]
    if not sents:
        raise LabError("No prose was found in this paper.")
    ours, owner = [], []
    for n, s in enumerate(sents):
        w = words(s)
        ours += w
        owner += [n] * len(w)

    sources, failed, exact_asked, arxiv_ids, corpus_ids = {}, 0, 0, {}, {}
    near = {}  # sentence number -> [(source, snippet)]
    looked_up = sents if len(sents) <= max_sentences else sents[:: -(-len(sents) // max_sentences)]
    searched = {getattr(source, "name", "") or type(source).__name__: 0 for source in extra}
    # Every exact-phrase service gets its own worker, so each keeps its own pace while all of them, and Semantic Scholar
    # on this thread, run at once: the check takes as long as the slowest service, not the sum of all of them.
    phrased = [(s, phrase_of(s)) for s in looked_up]

    def ask(service):
        # each service gets PHRASE_BUDGET seconds per check: a slow one (Europe PMC can take half a minute a phrase) must not
        # hold the check for a quarter of an hour; phrases it was not asked count as not searched (cached ones still count)
        deadline = time.monotonic() + PHRASE_BUDGET
        return [(phrase, service.phrase(phrase) if time.monotonic() < deadline else _cached_only(service, phrase))
                for _, phrase in phrased if phrase]

    pool = ThreadPoolExecutor(max_workers=1 + len(extra))
    asked = [pool.submit(ask, service) for service in [phrases, *extra]]
    for count, s in enumerate(looked_up):
        hits = _snippets(scholar, s, own, corpus_ids)
        if hits is None:
            failed += 1
            if failed >= 5 and failed > count / 2:
                # Semantic Scholar keeps refusing (likely no key): finish with the exact-phrase services and the other
                # lanes instead of throwing the check away; the unsearched sentences count as failed, so it is marked
                # inconclusive rather than clean
                log("   Semantic Scholar is not answering: finishing with the other sources (the result will say inconclusive)")
                failed += len(looked_up) - count - 1
                break
            continue
        near[sents.index(s)] = hits
        for source, text in hits:
            sources.setdefault(source, []).append(text)
        if count % 25 == 0:
            log(f"   looked up {count}/{len(looked_up)} sentences")
    for number, job in enumerate(asked):
        service = ([phrases, *extra])[number]
        for phrase, hits in job.result():
            if hits is None:
                continue
            if number == 0:
                exact_asked += 1
            else:
                searched[getattr(service, "name", "") or type(service).__name__] += 1
            for hit in hits:
                if not own(hit["title"]):
                    sources.setdefault(hit["title"], []).append(phrase)
                    if hit.get("arxiv"):
                        arxiv_ids[hit["title"]] = hit["arxiv"]
    pool.shutdown()
    cited_texts, cited_full = _cited_texts(scholar, list(cited), own, max_cited)
    for source, text in cited_texts:
        sources.setdefault(source, []).append(text)

    full = set()
    for source, arxiv_id in list(arxiv_ids.items())[:15]:
        try:
            sources[source].append("\n".join(paragraphs(arxiv.source(arxiv_id))))
            full.add(source)
        except Exception as exc:  # noqa: BLE001
            log(f"   could not read {source[:60]!r}: {str(exc)[:80]}")
    # open the full text of the sources the sentences led to most often, not only arXiv ones
    if open_full_text is None:
        from .fulltext import full_text as open_full_text_fn

        open_full_text = (lambda name: open_full_text_fn(scholar, name, corpus_ids.get(name))) if phrases.__class__ is OpenAlex else None
    if open_full_text:
        led = {}
        for hits in near.values():
            for source, _ in hits:
                led[source] = led.get(source, 0) + 1
        chosen = [s for s, _ in sorted(led.items(), key=lambda t: -t[1]) if s not in full][:MAX_OPEN]

        def opened(source):
            try:
                return open_full_text(source)
            except Exception as exc:  # noqa: BLE001 - one source that cannot be opened does not stop the check
                log(f"   could not open {source[:60]!r}: {str(exc)[:80]}")
                return None

        with ThreadPoolExecutor(max_workers=4) as downloads:  # downloads in parallel; Semantic Scholar keeps its own pace
            texts = list(downloads.map(opened, chosen))
        for source, text in zip(chosen, texts):
            if text:
                sources.setdefault(source, []).append("\n".join(text.split("\n")))
                full.add(source)

    # papers on the same topic, found by title: a paraphrase that renames the method leads no single sentence to its source,
    # and a copied abstract is found here even when the per-sentence lookups are refused
    topic = _topic_texts(scholar, title, sents, own) if topic_search else []
    # and the abstract of every paper a sentence led to, even once, in one batch request: a paraphrase usually leads only
    # one of its sentences to the source, and comparing every sentence with that source's abstract shows the rest
    led_to = [name for name in corpus_ids if name not in {t for t, _ in topic}][:100]
    if topic_search and led_to and hasattr(scholar, "batch"):
        for name, record in zip(led_to, scholar.batch([f"CorpusId:{corpus_ids[name]}" for name in led_to])):
            if record and record.get("abstract") and not own(name):
                topic.append((name, record["abstract"]))
    for source, text in topic:
        sources.setdefault(source, []).append(text)

    covered, matches = set(), {}
    for source, texts in sources.items():
        for text in texts:
            for start, length in runs(ours, words(text)):
                covered.update(range(start, start + length))
                item = matches.setdefault((source, owner[start]), {"source": source, "sentence": sents[owner[start]], "shared": "", "words": 0})
                if length > item["words"]:
                    item.update(shared=" ".join(ours[start: start + length]), words=length)
    by_source = {}
    for item in matches.values():
        by_source[item["source"]] = by_source.get(item["source"], 0) + item["words"]

    # copied with a few words changed: half or more of a sentence's 5-word sequences are in one source
    copied = near_copies(sents, sources)
    for (n, source), share in copied.items():
        if n not in {owner[start] for start in covered} and (source, n) not in matches:
            matches[(source, n)] = {"source": source, "sentence": sents[n], "shared": best_sentence(sents[n], sources[source]),
                                    "words": len(words(sents[n])), "near_copy": share}
    for source, n in matches:
        copied.setdefault((n, source), 1.0)
    reworded, close_early = [], {}
    pairs = [(n, source, t) for n, hits in near.items() for source, text in hits for t in sentences(text) if len(words(t)) >= MIN_RUN]
    # the papers this one cites are where a paraphrase most often comes from: every sentence is compared with them
    cited_names = {source for source, _ in cited_texts}
    cited_sentences = [(source, t) for source, text in cited_texts for t in sentences(text) if len(words(t)) >= MIN_RUN][:1500]
    from_cited = len(cited_sentences)
    cited_sentences += [(source, t) for source, text in topic for t in sentences(text) if len(words(t)) >= 6]
    # and every sentence of the sources opened in full (capped, to keep a check to minutes on a laptop)
    cited_sentences += [(source, t) for source in sorted(full) for text in sources.get(source, [])
                        for t in sentences(text)[:PER_SOURCE] if len(words(t)) >= MIN_RUN]
    cited_sentences = cited_sentences[:COMPARED]
    exact = {n for _, n in matches}
    if pairs:
        numbers = sorted({n for n, _, _ in pairs})
        mine = dict(zip(numbers, embed_fn([sents[n] for n in numbers])))
        theirs = embed_fn([t for _, _, t in pairs])
        best = {}
        for (n, source, t), vector in zip(pairs, theirs):
            value = float(mine[n] @ vector)
            if value >= CLOSE and n not in exact and value > best.get(n, (0,))[0]:
                best[n] = (value, source, t)
            # the per-sentence searches lead to a paraphrase's source even when its title search cannot: count them too
            if value >= LOOSE and n not in exact and value > close_early.setdefault(source, {}).get(n, ("", 0))[1]:
                close_early[source][n] = (t, round(value, 2))
        reworded = [{"sentence": sents[n], "source": s, "theirs": t, "similarity": round(v, 2)} for n, (v, s, t) in sorted(best.items())]
    close = close_early  # source -> {sentence number: (their sentence, similarity)} at LOOSE or more
    if cited_sentences:
        mine_all = embed_fn(sents)
        theirs_all = embed_fn([t for _, t in cited_sentences])
        similar = mine_all @ theirs_all.T
        done = {r["sentence"] for r in reworded}
        for n, row in enumerate(similar):
            j = int(row.argmax())
            if float(row[j]) >= CLOSE and n not in exact and sents[n] not in done:
                reworded.append({"sentence": sents[n], "source": cited_sentences[j][0], "theirs": cited_sentences[j][1],
                                 "similarity": round(float(row[j]), 2), "cited": cited_sentences[j][0] in cited_names})
            for j in [int(i) for i in (row >= LOOSE).nonzero()[0]]:
                source, value = cited_sentences[j][0], float(row[j])
                if n not in exact and value > close.setdefault(source, {}).get(n, ("", 0))[1]:
                    close[source][n] = (cited_sentences[j][1], round(value, 2))
    paraphrased = [(sents.index(r["sentence"]), r["source"], r["theirs"], r["similarity"]) for r in reworded]
    if deep is None:
        deep = {} if phrases.__class__ is OpenAlex else False
    deep_result = None
    if deep is not False:
        from . import paraphrase

        if router is None and deep.get("model", True):
            from ..llm import get_router

            router = get_router()
        options = {k: v for k, v in deep.items() if k in ("use", "use_windows", "rename", "use_judge", "max_open", "lanes", "open_full_text")}
        deep_result = paraphrase.check(sents, title, scholar, embed_fn, own=own, router=router if deep.get("model", True) else None, **options)
    aligned = deep_result["sources"] if deep_result else {}
    source_verdicts = verdicts(sents, copied, paraphrased, full, {**{s: [t] for s, t in topic}, **sources}, close, aligned, " ".join(sents))
    serious = {v["source"] for v in source_verdicts if v["verdict"] != "one sentence"} | {a for v in source_verdicts for a in v["also_found_at"]}
    flagged_sentences = {n for (n, source) in copied if source in serious} | {n for n, source, _, _ in paraphrased if source in serious}
    flagged_sentences |= {n for source in serious for n in (close.get(source) or {}) if len(close[source]) >= LOOSE_SENTENCES}
    flagged_sentences |= {n for v in source_verdicts if v["verdict"] == "paraphrased" for name, item in aligned.items()
                          if similarity(name, v["source"]) > 0.9 for n in aligned_hits(sents, item)}
    total_words = sum(len(words(s)) for s in sents)
    # a check whose lookups were mostly refused has not shown the paper is clean, and must not say so
    deep_coverage = deep_result["coverage"] if deep_result else {"asked": 0, "failed": 0}
    inconclusive = failed + deep_coverage["failed"] > INCONCLUSIVE * max(1, len(looked_up) + deep_coverage["asked"])
    return {
        "inconclusive": inconclusive,
        "sources": source_verdicts,
        "text_match_percent": round(100 * sum(len(words(sents[n])) for n in flagged_sentences) / max(1, total_words), 1),
        "score": round(100 * len(covered) / len(ours), 1),
        "largest_source": max(({"source": s, "share": round(100 * w / len(ours), 1)} for s, w in by_source.items()), key=lambda x: x["share"], default=None),
        "matches": sorted(matches.values(), key=lambda m: -m["words"]), "reworded": reworded,
        "coverage": {"sentences": len(sents), "looked_up": len(looked_up) - failed, "failed": failed, "exact": exact_asked,
                     "topic_papers": len(topic),
                     "also_searched": searched, "paraphrase_checked_against_cited": from_cited,
                     "paraphrase_checked_against_full_text": len(cited_sentences) - from_cited, "full_texts_opened": len(full),
                     "cited": len(cited), "cited_full_text": cited_full, "sources": len(sources),
                     "whole_paper": {**deep_coverage, "queries": deep_result["brief"]["queries"]} if deep_result else None},
        "aligned": {name: {"full_text": item["full_text"], "closeness": item["profile"], "found_by": item["found_by"],
                           "judge": item.get("judge"), "aligned": sorted([n, round(v, 3), pos] for n, (_, v, pos) in item["best"].items())}
                    for name, item in sorted(aligned.items(), key=lambda kv: -sum(v >= LOOSE for _, v, _ in kv[1]["best"].values()))[:10]},
        "skipped_own": own.report(),
        "traced_in_test": TRACED,
        "not_searched": ["paywalled papers", "theses", "most websites", "Turnitin and iThenticate databases"],
    }
