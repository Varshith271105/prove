"""Build the AI-detection evaluation set: human arXiv passages from before chat models, and AI passages written
four ways from the same papers. Everything is cached under .cache/ai_eval, so a second run makes no requests.

  human        pre-2022 arXiv papers (LaTeX source), passages labelled by section type
  generic      AI passages written from only the paper's title and abstract
  from_notes   AI passages written from terse notes of the human passage's facts, with Prove's own style guidance
               (prove.agents.facts.STYLE), the way Prove drafts sections
  humanised    the from_notes passages after one pass of Prove's humaniser prompt (prove.revise.humanise.STYLE,
               with the writing habits it is steered by): the hard case
  paraphrased  the human passage reworded by a model: human ideas and structure, machine wording. Reported on its own

  .venv/Scripts/python -m benchmarks.ai_detection_data      (resumable; respects arXiv and model rate limits)
"""
import json
import random
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from prove import ROOT, log, textutil
from prove.llm import LLMError, Router
from prove.lab import arxiv
from prove.lab.prose import paragraphs, passages

WORK = ROOT / ".cache" / "ai_eval"
DATA = WORK / "data.json"
OLD = ROOT / ".cache" / "calibration" / "texts.json"  # the December 2026 calibration set: development split only

FIELDS = ["cs.LG", "cs.CL", "cs.CV", "cs.SE", "cs.HC", "cs.CR", "cs.DB", "stat.ME", "stat.AP", "q-bio.QM", "q-bio.NC",
          "physics.soc-ph", "astro-ph.GA", "cond-mat.mtrl-sci", "econ.EM", "eess.SP", "math.OC", "q-fin.ST"]
PERIODS = [("2010", "2014"), ("2015", "2017"), ("2018", "2021")]
PER_FIELD_PERIOD = 2
PER_PAPER = 4
MIN_W, MAX_W = 60, 320

SECTION_KINDS = [  # (kind, heading pattern) first match wins
    ("related", r"related|background|prior work|previous work|literature|state of the art"),
    ("intro", r"introduc|motivation"),
    ("discussion", r"discussion|conclu|limitation|future|summary|implication|outlook|remarks"),
    ("results", r"result|experiment|evaluation|empirical|performance|simulation|case stud|findings|validation|benchmark|application"),
    ("method", r"method|approach|model|framework|algorithm|system|design|architecture|propos|formulation|setup|data|"
               r"theory|preliminar|problem|analysis|implementation|estimat"),
]
NAMES = {"abstract": "abstract", "intro": "introduction", "related": "related work", "method": "method",
         "results": "results", "discussion": "discussion", "other": "body"}

# writers: one model each, falling back to a sibling when its quota runs out; the model that answered is recorded
WRITERS = [
    "gemini:gemini-3.5-flash-lite,gemini:gemini-3.1-flash-lite",
    "groq:openai/gpt-oss-120b,groq:openai/gpt-oss-20b",
    "gemini:gemini-3.1-flash-lite,gemini:gemini-3.5-flash-lite",
    "groq:qwen/qwen3.8-27b,groq:openai/gpt-oss-120b",
    "groq:openai/gpt-oss-20b,groq:qwen/qwen3.8-27b",
]

GENERIC = """Write {n} passages of a research paper with this title and abstract, one for each part listed below.
Each passage is continuous prose in a normal academic style, about the length given. No headings, lists, citations or equations.

Title: {title}
Abstract: {abstract}

{parts}

Answer with JSON only: {{"passages": [{slots}]}}"""

FACTS = """Turn each passage into terse working notes: every fact, number, name and reason as short fragments. Do not keep any of its sentences.

{passages}

Answer with JSON only: {{"passages": ["- fact\\n- fact ...", ...]}} with one entry per passage, in order."""

FROM_NOTES = """You are writing a research paper from the author's working notes. For each block of notes, write the passage of the
named section, about the length given, as continuous academic prose. Use every fact and invent none. No headings, lists, citations or equations.
{style}

Title: {title}

{blocks}

Answer with JSON only: {{"passages": [{slots}]}}"""

PARAPHRASE = """Paraphrase each passage from a research paper so that no sentence keeps its original wording, while keeping every
fact, claim and technical term, and about the same length. Continuous prose, no lists.

{passages}

Answer with JSON only: {{"passages": [{slots}]}}"""


# --- human side -----------------------------------------------------------------------------

def kind_of(heading):
    h = heading.lower()
    for kind, pattern in SECTION_KINDS:
        if re.search(pattern, h):
            return kind
    return "other"


def _plain(chunk):
    return paragraphs("\\begin{document}\\section{X}\n" + chunk + "\n\\end{document}")


def sections(tex):
    """[(section kind, [passage])]: the abstract and each top-level section, in plain prose cut to detector length."""
    tex = re.sub(r"(?<!\\)%.*", "", tex)
    body = tex.split(r"\begin{document}", 1)[-1].split(r"\end{document}", 1)[0]
    out = []
    abstract = re.search(r"\\begin\{abstract\}(.*?)\\end\{abstract\}", body, re.S)
    if abstract:
        out.append(("abstract", [" ".join(_plain(abstract.group(1)))]))
    cut = re.search(r"\\(?:bibliography|printbibliography|appendix)\b|\\section\*?\{\s*(?:Acknowledg|References|Appendi)", body)
    if cut:
        body = body[:cut.start()]
    heads = list(re.finditer(r"\\section\*?\s*(?:\[[^\]]*\])?\{((?:[^{}]|\{[^{}]*\})*)\}", body))
    for i, head in enumerate(heads):
        chunk = body[head.end(): heads[i + 1].start() if i + 1 < len(heads) else len(body)]
        chunk = re.sub(r"\\begin\{abstract\}.*?\\end\{abstract\}", " ", chunk, flags=re.S)
        paras = _plain(chunk)
        if paras:
            out.append((kind_of(head.group(1)), passages(paras)))
    return out


def pick(paper_id, found):
    """Up to PER_PAPER passages of different section kinds where possible: [(kind, text)]."""
    rng = random.Random(paper_id)
    pool = {}
    for kind, texts in found:
        for t in texts:
            if MIN_W <= len(t.split()) <= MAX_W:
                pool.setdefault(kind, []).append(t)
    kinds = [k for k in ("abstract", "intro", "related", "method", "results", "discussion") if k in pool]
    rng.shuffle(kinds)
    chosen = [(k, rng.choice(pool[k])) for k in kinds[:PER_PAPER]]
    if len(chosen) < PER_PAPER:  # fill from other passages of the paper
        rest = [(k, t) for k, ts in pool.items() for t in ts if (k, t) not in chosen]
        rng.shuffle(rest)
        chosen += rest[:PER_PAPER - len(chosen)]
    return chosen


def _patient(fn, *args, tries=6):
    """arXiv answers 429/503 when it is busy (other tools share the address): wait minutes, not seconds."""
    for attempt in range(tries):
        try:
            return fn(*args)
        except (ConnectionError, OSError) as exc:
            if attempt == tries - 1 or "Not Found" in str(exc) or "Forbidden" in str(exc):  # no source: do not wait for it
                raise
            log(f"   arXiv busy ({str(exc)[:60]}); waiting {60 * (attempt + 1)}s")
            time.sleep(60 * (attempt + 1))


def period_of(published):
    year = published[:4]
    return next((f"{a}-{b}" for a, b in PERIODS if a <= year <= b), None)


def cached_papers(have, skip):
    """Pre-2022 papers whose source and search entry other Prove tools already fetched (no request needed).
    Only papers whose entry shows no revision after June 2022 are used."""
    import xml.etree.ElementTree as ET

    ns = {"a": "http://www.w3.org/2005/Atom", "x": "http://arxiv.org/schemas/atom"}
    meta = {}
    for path in sorted(arxiv.CACHE.glob("*.xml")):
        raw = path.read_bytes()
        if b"<!DOCTYPE" in raw or b"<!ENTITY" in raw:
            continue
        try:
            root = ET.fromstring(raw)
        except ET.ParseError:
            continue
        for e in root.findall("a:entry", ns):
            text = lambda tag, e=e: " ".join(e.findtext(f"a:{tag}", "", ns).split())  # noqa: E731
            pid = text("id").rsplit("/abs/", 1)[-1]
            cat = e.find("x:primary_category", ns)
            meta[re.sub(r"v\d+$", "", pid)] = {"id": pid, "title": text("title"), "abstract": text("summary"),
                                                 "published": text("published")[:10], "updated": text("updated")[:10],
                                                 "category": cat.get("term") if cat is not None else ""}
    seen = {re.sub(r"v\d+$", "", p["id"]) for p in have} | {re.sub(r"v\d+$", "", x) for x in skip}
    out = list(have)
    for path in sorted(arxiv.CACHE.glob("*.tex")):
        base = re.sub(r"v\d+$", "", path.stem)
        m = meta.get(base)
        if not m or base in seen or not period_of(m["published"]) or m["updated"] > "2022-06":
            continue
        seen.add(base)
        chosen = pick(m["id"], sections(path.read_text(encoding="utf-8", errors="replace")))
        if len(chosen) >= 2:
            out.append({**{k: m[k] for k in ("id", "title", "abstract", "published", "updated")}, "field": m["category"],
                        "period": period_of(m["published"]), "from_cache": True,
                        "sections": [k for k, _ in chosen], "passages": [t for _, t in chosen]})
    save_part("human", out)
    log(f"   {len(out) - len(have)} papers from sources already cached")
    return out


# arXiv answers keyword and date searches with 429 when it is busy, but id lookups stay cheap. So papers are drawn
# at random from arXiv's own numbering (YYMM.NNNN, five digits from 2015), looked up 100 at a time, and kept up to a
# quota per subject group: a random sample of what was posted, across fields and years, not what a search ranks first.
GROUP_QUOTA = {"cs": 30, "stat": 12, "math": 16, "physics": 26, "q-bio": 10, "q-fin": 6, "econ": 6, "eess": 8}
TARGET_PAPERS = 89  # the rarer groups (q-bio, q-fin, econ, eess) came one per few hundred draws; stopped here


def group_of(category):
    top = category.split(".")[0]
    return top if top in GROUP_QUOTA else "physics"  # astro-ph, cond-mat, hep-*, quant-ph, gr-qc, nlin, nucl-*


def lookup(ids):
    """{base id: entry} for the ids arXiv knows."""
    import xml.etree.ElementTree as ET

    raw = _patient(arxiv._get, "https://export.arxiv.org/api/query", {"id_list": ",".join(ids), "max_results": len(ids)})
    if b"<!DOCTYPE" in raw or b"<!ENTITY" in raw:
        return {}
    ns = {"a": "http://www.w3.org/2005/Atom", "x": "http://arxiv.org/schemas/atom"}
    out = {}
    for e in ET.fromstring(raw).findall("a:entry", ns):
        text = lambda tag, e=e: " ".join(e.findtext(f"a:{tag}", "", ns).split())  # noqa: E731
        pid = text("id").rsplit("/abs/", 1)[-1]
        cat = e.find("x:primary_category", ns)
        if pid and text("title") and cat is not None:
            out[re.sub(r"v\d+$", "", pid)] = {"id": pid, "title": text("title"), "abstract": text("summary"),
                                                "published": text("published")[:10], "updated": text("updated")[:10],
                                                "category": cat.get("term")}
    return out


def random_papers(have, skip, target=TARGET_PAPERS, seed=2026):
    rng = random.Random(seed)
    seen = {re.sub(r"v\d+$", "", p["id"]) for p in have} | {re.sub(r"v\d+$", "", x) for x in skip}
    out = list(have)
    count = lambda g: sum(group_of(p["field"]) == g for p in out)  # noqa: E731
    for _round in range(25):
        if len(out) >= target:
            break
        ids = []
        for _ in range(100):
            year = rng.randint(10, 21)
            month = rng.randint(1, 12)
            ids.append(f"{year:02d}{month:02d}.{rng.randint(1, 9000):04d}" if year < 15 else f"{year:02d}{month:02d}.{rng.randint(1, 13000):05d}")
        try:
            found = lookup(ids)
        except Exception as exc:  # noqa: BLE001
            log(f"   lookup: {str(exc)[:80]}")
            continue
        for base, m in found.items():
            g = group_of(m["category"])
            if base in seen or count(g) >= GROUP_QUOTA[g] or not period_of(m["published"]) or m["updated"] > "2022-06":
                continue
            seen.add(base)
            try:
                chosen = pick(m["id"], sections(_patient(arxiv.source, m["id"])))
            except Exception as exc:  # noqa: BLE001
                log(f"   skipped {m['id']}: {str(exc)[:80]}")
                continue
            if len(chosen) < 2:
                continue
            out.append({**{k: m[k] for k in ("id", "title", "abstract", "published", "updated")}, "field": m["category"],
                        "period": period_of(m["published"]), "sections": [k for k, _ in chosen], "passages": [t for _, t in chosen]})
            save_part("human", out)
        log(f"   round {_round}: {len(out)} papers " + str({g: count(g) for g in GROUP_QUOTA}))
    return out


def human_papers(have, skip):
    seen = {p["id"].split("v")[0] for p in have} | {s.split("v")[0] for s in skip}
    out = list(have)
    for field in FIELDS:
        count = lambda per, field=field: sum(p["field"] == field and p["period"] == per for p in out)  # noqa: E731
        if all(count(f"{a}-{b}") >= PER_FIELD_PERIOD for a, b in PERIODS):
            continue
        try:  # one query per field over all periods: arXiv is often busy, so ask it as little as possible
            found = _patient(arxiv.search, f"cat:{field} AND submittedDate:[{PERIODS[0][0]}01010000 TO {PERIODS[-1][1]}12312359]", 60)
        except Exception as exc:  # noqa: BLE001
            log(f"   search {field}: {str(exc)[:80]}")
            continue
        for paper in found:
            per = period_of(paper["published"])
            base = paper["id"].split("v")[0]
            if not per or count(per) >= PER_FIELD_PERIOD or base in seen or paper["updated"] > "2022-06":
                continue
            seen.add(base)
            try:
                chosen = pick(paper["id"], sections(_patient(arxiv.source, paper["id"])))
            except Exception as exc:  # noqa: BLE001
                log(f"   skipped {paper['id']}: {str(exc)[:80]}")
                continue
            if len(chosen) < 2:
                continue
            out.append({**paper, "field": field, "period": per,
                        "sections": [k for k, _ in chosen], "passages": [t for _, t in chosen]})
            save_part("human", out)
        log(f"   {field}: {sum(p['field'] == field for p in out)} papers ({len(out)} in all)")
    return out


# --- AI side --------------------------------------------------------------------------------

_lock = threading.Lock()
_store = {}


def save_part(name, value):
    with _lock:
        _store[name] = value
        WORK.mkdir(parents=True, exist_ok=True)
        tmp = DATA.with_suffix(".tmp")
        tmp.write_text(json.dumps(_store), encoding="utf-8")
        tmp.replace(DATA)


def _parser(n, least):
    def parse(text):
        data = textutil.parse_json(text)
        items = data.get("passages") if isinstance(data, dict) else None
        if not isinstance(items, list) or len(items) < n:
            return None
        good = [" ".join(("\n".join(map(str, p)) if isinstance(p, list) else str(p)).split()) for p in items[:n]]
        return good if all(len(g.split()) >= least for g in good) else None
    return parse


def _listing(texts, labels=None):
    return "\n\n".join(f"[{i}]{(' ' + labels[i - 1]) if labels else ''}\n{t}" for i, t in enumerate(texts, 1))


def _slots(n):
    return ", ".join(f'"passage {i}"' for i in range(1, n + 1))


_routers = {}


def _send(spec, request):
    """Groq's reasoning models spend their default 2048-token budget on thinking and return nothing: give them room."""
    from prove.llm import http_send

    if spec.provider == "groq":
        request = {**request, "max_completion_tokens": 8000}
        if "gpt-oss" in spec.name:
            request["reasoning_effort"] = "low"
    return http_send(spec, request)


def router(k):
    with _lock:
        if k not in _routers:
            _routers[k] = Router(chains={"fast": WRITERS[k]}, send=_send, cache_dir=WORK / "llm" / str(k), max_wait=600, max_total=1800)
        return _routers[k]


def _ask(k, prompt, parse, temperature=0.8):
    r = router(k)
    value = r.generate("fast", [prompt], temperature=temperature, parse=parse)
    model = getattr(r.answered, "model", "cache")
    return value, WRITERS[k].split(",")[0] if model == "cache" else model  # a cached answer came from this writer's chain


def _targets(paper):
    return [f"{NAMES.get(k, k)}, about {max(80, round(len(t.split()), -1))} words"
            for k, t in zip(paper["sections"], paper["passages"])]


def generic(paper, k):
    n = len(paper["passages"])
    parts = "\n".join(f"{i}. {t}" for i, t in enumerate(_targets(paper), 1))
    texts, model = _ask(k, GENERIC.format(n=n, parts=parts, slots=_slots(n), **paper), _parser(n, 40))
    return {"id": paper["id"], "writer": model, "sections": paper["sections"], "passages": texts}


def from_notes(paper, k):
    from prove.agents.facts import STYLE

    n = len(paper["passages"])
    notes, _ = _ask(k, FACTS.format(passages=_listing(paper["passages"])), _parser(n, 8), temperature=0.3)
    texts, model = _ask(k, FROM_NOTES.format(style=STYLE, title=paper["title"], blocks=_listing(notes, _targets(paper)),
                                             slots=_slots(n)), _parser(n, 40))
    return {"id": paper["id"], "writer": model, "sections": paper["sections"], "passages": texts, "notes": notes}


def paraphrased(paper, k):
    n = len(paper["passages"])
    texts, model = _ask(k, PARAPHRASE.format(passages=_listing(paper["passages"]), slots=_slots(n)), _parser(n, 40), temperature=0.7)
    return {"id": paper["id"], "writer": model, "sections": paper["sections"], "passages": texts}


def humanised(paper, k, which):
    """One humaniser pass over chosen from_notes passages, with the humaniser's own prompt, habits and gates on tokens and length."""
    from prove.revise import humanise

    out = {"id": paper["id"], "sections": [], "passages": [], "source": [], "writer": None}
    for i in which:
        text = paper["passages"][i]
        locked, table = humanise.protect(text)
        feedback = ""
        for _ in range(2):
            prompt = humanise.STYLE.format(paragraph=locked, feedback=feedback, habits=humanise.habits_of(text))
            r = router(k)
            try:
                answer = r.generate("fast", [prompt], temperature=0.7, parse=humanise._parse)
            except LLMError as exc:
                log(f"   humanise {paper['id']}: {str(exc)[:80]}")
                break
            why = humanise.token_problem(locked, answer)
            new = " ".join(humanise.restore(answer, table).split())
            ratio = len(new.split()) / max(1, len(text.split()))
            if not why and not humanise.LENGTH[0] <= ratio <= humanise.LENGTH[1]:
                why = f"its length changed too much ({ratio:.2f} times the original)"
            if not why:
                out["passages"].append(new)
                out["sections"].append(paper["sections"][i])
                out["source"].append(i)
                answered = getattr(r.answered, "model", "cache")
                out["writer"] = WRITERS[k].split(",")[0] if answered == "cache" else answered
                break
            feedback = f"\nYour last attempt was not used because {why}. Fix that.\n"
    return out if out["passages"] else None


def run_condition(name, make, papers, data, workers=3):
    have = {p["id"]: p for p in data.get(name, [])}
    todo = [(i, p) for i, p in enumerate(papers) if p["id"] not in have]
    log(f"{name}: {len(have)} cached, {len(todo)} to write")

    def job(item):
        i, paper = item
        for k in (i % len(WRITERS), (i + 1) % len(WRITERS), (i + 3) % len(WRITERS)):
            try:
                return make(paper, k, i)
            except LLMError as exc:
                log(f"   {name} {paper['id']} writer {k}: {str(exc)[:100]}")
        return None

    with ThreadPoolExecutor(workers) as pool:
        for result in pool.map(job, todo):
            if result:
                have[result["id"]] = result
                save_part(name, list(have.values()))
    return list(have.values())


def main():
    global _store
    _store = json.loads(DATA.read_text(encoding="utf-8")) if DATA.exists() else {}
    data = _store
    skip = {p["id"] for p in json.loads(OLD.read_text(encoding="utf-8"))["human"]} if OLD.exists() else set()
    log("Collecting human papers")
    human = cached_papers(data.get("human", []), skip)
    human = random_papers(human, skip)
    save_part("human", human)
    log(f"{len(human)} human papers, {sum(len(p['passages']) for p in human)} passages")
    run_condition("generic", lambda p, k, i: generic(p, k), human, data)
    notes = run_condition("from_notes", lambda p, k, i: from_notes(p, k), human, data)
    run_condition("paraphrased", lambda p, k, i: paraphrased(p, k), human, data)
    by_id = {p["id"]: p for p in notes}
    # the humaniser rewrites at most two from-notes passages per paper, with a different writer than drafted them
    run_condition("humanised", lambda p, k, i: humanised(by_id[p["id"]], k, random.Random(p["id"]).sample(
        range(len(by_id[p["id"]]["passages"])), min(2, len(by_id[p["id"]]["passages"])))), [p for p in human if p["id"] in by_id], data)
    for name in ("human", "generic", "from_notes", "paraphrased", "humanised"):
        items = _store.get(name, [])
        log(f"{name:12} {len(items)} papers, {sum(len(p['passages']) for p in items)} passages")
    return 0


if __name__ == "__main__":
    sys.exit(main())
