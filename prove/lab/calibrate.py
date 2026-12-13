"""Set the detectors' alarm levels on real data and measure how good they are on papers they were not set on.

Human side: arXiv papers from 2016-2020, before any chat model could have written them.
AI side, two kinds, reported separately because detectors treat them very differently:
  generic     passages written from only a title and abstract
  from_notes  passages written from the facts in the human passage, which is how Prove writes
Half of the papers set the thresholds, the other half test them. A detector that cannot separate the two
on the first half gets no vote.

  python -m prove.lab.calibrate
"""
import json
import random
import sys
from datetime import date

from .. import ROOT, log, textutil
from ..llm import LLMError, Router
from . import ai_signal, arxiv
from .prose import paragraphs, passages

FIELDS = ["cs.SE", "cs.CL", "cs.HC", "cs.DB", "cs.CV", "stat.AP", "q-bio.QM", "physics.soc-ph", "econ.GN", "eess.SP"]
PER_FIELD, PER_PAPER = 4, 4
WORK = ROOT / ".cache" / "calibration"
WRITERS = ["gemini:gemini-3.5-flash-lite,gemini:gemini-3.1-flash-lite,gemini:gemini-3.5-flash",
           "groq:openai/gpt-oss-120b,groq:qwen/qwen3.8-27b"]
PROMPT = """Write four passages of a research paper: one each from the introduction, related work, method and discussion.
Each passage is 170-220 words of continuous prose in a normal academic style. No headings, lists, citations or equations.

Title: {title}
Abstract: {abstract}

Answer with JSON only: {{"passages": ["...", "...", "...", "..."]}}"""


FACTS = """Turn each passage into terse working notes: every fact, number, name and reason as short fragments. Do not keep any of its sentences.

{passages}

Answer with JSON only: {{"passages": ["- fact\\n- fact ...", "...", "...", "..."]}}"""
FROM_NOTES = """You are writing a research paper from the author's working notes. Write one passage of 170-220 words of continuous academic prose for
each block of notes. Use every fact and invent none. No headings, lists, citations or equations.

Title: {title}

{passages}

Answer with JSON only: {{"passages": ["...", "...", "...", "..."]}}"""


def human_papers():
    out, seen = [], set()
    for field in FIELDS:
        found = 0
        for paper in arxiv.search(f"cat:{field} AND submittedDate:[201601010000 TO 201912312359]", 20):
            if found == PER_FIELD:
                break
            if paper["id"] in seen or paper["updated"] > "2022-10":  # cross-listed, or revised once chat models existed
                continue
            seen.add(paper["id"])
            try:
                parts = passages(paragraphs(arxiv.source(paper["id"])))
            except Exception as exc:  # noqa: BLE001
                log(f"   skipped {paper['id']}: {str(exc)[:80]}")
                continue
            parts = [p for p in parts if 120 <= len(p.split()) <= 320]
            if len(parts) < PER_PAPER:
                continue
            out.append({**paper, "field": field, "passages": random.Random(paper["id"]).sample(parts, PER_PAPER)})
            found += 1
        log(f"   {field}: {found} human papers")
    return out


def ai_passages(papers):
    def parse(text):
        data = textutil.parse_json(text)
        items = data.get("passages") if isinstance(data, dict) else None
        good = [" ".join(p.split()) for p in items or [] if isinstance(p, str) and len(p.split()) >= 90]
        return good if len(good) >= 3 else None

    routers = [Router(chains={"fast": chain}) for chain in WRITERS]
    out = []
    for i, paper in enumerate(papers):
        for k in (i % 2, 1 - i % 2):  # alternate model families, falling back to the other
            try:
                text = routers[k].generate("fast", [PROMPT.format(**paper)], temperature=0.8, parse=parse)
                out.append({"id": paper["id"], "writer": WRITERS[k].split(":")[0], "passages": text[:PER_PAPER]})
                break
            except LLMError as exc:
                log(f"   {paper['id']}: {str(exc)[:100]}")
    return out


def note_passages(papers):
    """Same facts as the human passage, every word by a model."""
    def parser(least):
        def parse(text):
            data = textutil.parse_json(text)
            items = data.get("passages") if isinstance(data, dict) else None
            good = [" ".join(("\n".join(map(str, p)) if isinstance(p, list) else str(p)).split()) for p in items or []]
            return good if len(good) >= 3 and all(len(g.split()) >= least for g in good) else None
        return parse

    listing = lambda texts: "\n\n".join(f"[{i}]\n{t}" for i, t in enumerate(texts, 1))  # noqa: E731
    routers = [Router(chains={"fast": chain}) for chain in WRITERS]
    out = []
    for i, paper in enumerate(papers):
        for k in (i % 2, 1 - i % 2):
            try:
                facts = routers[k].generate("fast", [FACTS.format(passages=listing(paper["passages"]))], temperature=0.3, parse=parser(25))
                text = routers[k].generate("fast", [FROM_NOTES.format(title=paper["title"], passages=listing(facts))], temperature=0.8, parse=parser(90))
                out.append({"id": paper["id"], "writer": WRITERS[k].split(":")[0], "passages": text[:PER_PAPER]})
                break
            except LLMError as exc:
                log(f"   {paper['id']}: {str(exc)[:100]}")
    return out


def auroc(human, ai):
    wins = sum((a > h) + 0.5 * (a == h) for a in ai for h in human)
    return wins / (len(human) * len(ai))


def quantile(values, q):
    values = sorted(values)
    pos = q * (len(values) - 1)
    low = int(pos)
    high = min(low + 1, len(values) - 1)
    return values[low] + (values[high] - values[low]) * (pos - low)


KINDS = ("generic", "from_notes")


def fit(rows, useful=0.8):
    """rows: [{paper, kind: human|generic|from_notes, words, scores}]. Papers are split in two, never passages of one paper.
    A detector votes if it can tell human text from at least one kind of AI text."""
    ids = sorted({r["paper"] for r in rows})
    random.Random(7).shuffle(ids)
    first = set(ids[: len(ids) // 2])
    train, test = [r for r in rows if r["paper"] in first], [r for r in rows if r["paper"] not in first]
    pick = lambda rs, kind, n: [r["scores"][n] for r in rs if r["kind"] == kind]  # noqa: E731
    over = lambda values, line: round(sum(v > line for v in values) / max(len(values), 1), 3)  # noqa: E731
    kinds = [k for k in KINDS if any(r["kind"] == k for r in train) and any(r["kind"] == k for r in test)]
    detectors = {}
    for name in rows[0]["scores"]:
        human = pick(train, "human", name)
        threshold = quantile(human, 0.95)
        detectors[name] = {
            "threshold": threshold, "used": max(auroc(human, pick(train, k, name)) for k in kinds) >= useful,
            "human_quantiles": [round(quantile(human, q / 50), 4) for q in range(51)],
            "false_alarm": over(pick(test, "human", name), threshold),
            "auroc": {k: round(auroc(pick(test, "human", name), pick(test, k, name)), 3) for k in kinds},
            "caught": {k: over(pick(test, k, name), threshold) for k in kinds},
        }
    used = sum(d["used"] for d in detectors.values())
    cal = {"detectors": detectors, "votes_needed": min(2, max(used, 1))}

    def share(kind):
        part = [r for r in test if r["kind"] == kind]
        return round(100 * sum(r["words"] for r in part if ai_signal.judge(r["scores"], cal)["flagged"]) / max(sum(r["words"] for r in part), 1))

    cal["held_out"] = {"papers": len(ids) - len(first), **{k: share(k) for k in ("human", *kinds)}}
    return cal


def main():
    WORK.mkdir(parents=True, exist_ok=True)
    store = WORK / "texts.json"
    data = json.loads(store.read_text(encoding="utf-8")) if store.exists() else {}
    for side, make in (("human", lambda: human_papers()), ("generic", lambda: ai_passages(data["human"])), ("from_notes", lambda: note_passages(data["human"]))):
        if side not in data:
            log(f"Collecting passages: {side}")
            data[side] = make()
            store.write_text(json.dumps(data), encoding="utf-8")
    scored = WORK / "scores.jsonl"
    rows = [json.loads(line) for line in scored.read_text(encoding="utf-8").splitlines()] if scored.exists() else []
    done = {(r["paper"], r["kind"], r["n"]) for r in rows}
    jobs = [(p["id"], side, n, text) for side in ("human", *KINDS) for p in data[side] for n, text in enumerate(p["passages"])]
    log(f"Scoring {len(jobs)} passages ({len(done)} already done)")
    with scored.open("a", encoding="utf-8") as out:
        for i, (paper, kind, n, text) in enumerate(jobs):
            if (paper, kind, n) in done:
                continue
            row = {"paper": paper, "kind": kind, "n": n, "words": len(text.split()), "scores": ai_signal.score(text)}
            rows.append(row)
            out.write(json.dumps(row) + "\n")
            out.flush()
            if i % 20 == 0:
                log(f"   {i}/{len(jobs)}")
    cal = fit(rows)
    cal["made"] = date.today().isoformat()
    cal["human_source"] = f"{len(data['human'])} arXiv papers, 2016-2019, {len(FIELDS)} fields"
    cal["ai_source"] = "Gemini Flash-Lite and gpt-oss-120b"
    ai_signal.CALIBRATION.write_text(json.dumps(cal, indent=1), encoding="utf-8")
    for name, d in cal["detectors"].items():
        log(f"{name:15} AUROC {d['auroc']}  caught {d['caught']}  false alarms {d['false_alarm']}  {'votes' if d['used'] else 'no vote'}")
    log(json.dumps(cal["held_out"]))


if __name__ == "__main__":
    sys.exit(main())
