"""Literature agent: find real papers, build the bibliography, write intro and related work.

Differs from the reference in how candidates are found: it used Google Search
grounding; here a model turns the plan into keyword queries and likely titles,
and every paper comes from Semantic Scholar.
"""
import json
from concurrent.futures import ThreadPoolExecutor
import re

from .. import log, textutil
from . import facts
from ..llm import get_router
from ..prompts.literature_review_agent import literature_review_agent_writter_prompt

MAX_PAPERS = 60


def collect_search_tasks(outline):
    tasks = []
    plan = outline.get("intro_related_work_plan", {})

    intro = plan.get("introduction_strategy", {})
    for direction in intro.get("search_directions", []):
        tasks.append({"section": "Introduction", "focus": direction, "targeted": False})

    for sub in plan.get("related_work_strategy", {}).get("subsections", []):
        queries = sub.get("limitation_search_queries") or [
            f"{sub.get('subsection_title', '')} {sub.get('methodology_cluster', '')}"
        ]
        for query in queries:
            tasks.append({"section": f"Related Work: {sub.get('subsection_title', 'General')}",
                          "focus": query, "targeted": False})

    for section in outline.get("section_plan", []):
        for sub in section.get("subsections", []):
            name = f"{section.get('section_title', '')} - {sub.get('subsection_title', 'General')}"
            for hint in sub.get("citation_hints", []):
                tasks.append({"section": name, "focus": hint, "targeted": True})

    seen, unique = set(), []
    for task in tasks:
        if task["focus"].lower() not in seen:
            seen.add(task["focus"].lower())
            unique.append(task)
    return unique


def hint_title(hint):
    """'Author et al. (Exact Paper Title)' -> 'Exact Paper Title'."""
    match = re.match(r"^[^(]*\((.{12,})\)\s*$", hint)
    return match.group(1) if match else None


def plan_queries(tasks, cutoff):
    listing = "\n".join(
        f"{i}. [{'ONE specific paper' if t['targeted'] else 'topic'}] {t['focus']}" for i, t in enumerate(tasks)
    )
    prompt = f"""Turn each literature search task into Semantic Scholar lookups. Papers must predate {cutoff}.

For every numbered task return:
- "query": a short keyword query (3-7 words, no operators)
- "titles": exact titles of real papers you are confident exist.
  For a 'ONE specific paper' task give exactly one title (the original paper). For a 'topic' task give up to 5.

TASKS:
{listing}

Return only JSON: ```json
{{"0": {{"query": "...", "titles": ["..."]}}, "1": {{...}}}}
```"""

    def parse(text):
        data = textutil.parse_json(text)
        return data if isinstance(data, dict) and data else None

    return get_router().generate("fast", [prompt], parse=parse, temperature=0.2)


def allowed_by_date(paper, cutoff):
    """Published on or before the cutoff month; unknown dates pass."""
    if not cutoff:
        return True
    limit = [int(x) for x in cutoff.split("-")][:2]
    date = paper.get("publicationDate")
    if date:
        return [int(x) for x in date.split("-")][:2] <= limit
    return not paper.get("year") or paper["year"] <= limit[0]


def citation_key(authors, year, title):
    surname = authors[0].split()[-1] if authors and authors[0].split() else "Unknown"
    surname = re.sub(r"[^a-zA-Z]", "", surname).capitalize() or "Unknown"
    stop = {"the", "a", "an", "in", "on", "at", "for", "to", "of", "and", "is", "are", "with", "by", "study"}
    words = [w.capitalize() for w in re.sub(r"[^a-zA-Z0-9\s]", "", title.lower()).split() if w not in stop]
    return f"{surname}{year or 'nd'}{''.join(words[:2]) or 'Paper'}"


def norm_title(title):
    return re.sub(r"[^a-z0-9]", "", title.lower())


def to_record(paper, section):
    abstract = paper.get("abstract") or ""
    if len(abstract) > 1500:
        abstract = abstract[:1500] + "... [Truncated]"
    journal = paper.get("journal") or {}
    authors = [a["name"] for a in paper.get("authors") or []]
    return {
        "citation_key": citation_key(authors, paper.get("year"), paper["title"]),
        "paper_id": paper.get("paperId"),
        "title": paper["title"],
        "authors": authors,
        "venue": paper.get("venue") or "arXiv",
        "year": paper.get("year"),
        "abstract": abstract,
        "citation_count": paper.get("citationCount") or 0,
        "found_in_section": section,
        "journal": journal.get("name"),
        "volume": journal.get("volume"),
        "pages": journal.get("pages"),
    }


def retrieve(tasks, scholar, cutoff, titles_per_topic=3):
    """Returns records: must-have citations first, then topic papers."""
    plan = plan_queries(tasks, cutoff)
    max_year = int(cutoff.split("-")[0]) if cutoff else None
    registry = {}

    def register(paper, task):
        if not paper or not paper.get("title") or not paper.get("year") or not allowed_by_date(paper, cutoff):
            return
        if not paper.get("abstract") and not task["targeted"]:
            return
        key = norm_title(paper["title"])
        if key not in registry:
            registry[key] = to_record(paper, task["section"]) | {"must_have": task["targeted"]}
            log(f"      + {paper['title'][:90]}")

    def lookup(item):
        """The papers one task finds, in the order they should be registered. Runs in parallel with other tasks;
        the scholar's rate limiter still spaces the requests, so only the waiting for answers overlaps."""
        i, task = item
        entry = plan.get(str(i)) or {}
        titles = list(entry.get("titles") or [])
        if task["targeted"]:
            titles = [hint_title(task["focus"])] if hint_title(task["focus"]) else titles[:1]
            found = scholar.match_title(titles[0]) if titles else None
            if not found:
                found = next(iter(scholar.search(entry.get("query") or task["focus"], 3, max_year)), None)
            return [found]
        papers = list(scholar.search(entry.get("query") or task["focus"], 6, max_year))
        return papers + [scholar.match_title(title) for title in titles[:titles_per_topic]]

    # must-haves first so a long run of topic searches cannot crowd them out
    ordered = sorted(enumerate(tasks), key=lambda item: not item[1]["targeted"])
    with ThreadPoolExecutor(4) as pool:
        for (_, task), papers in zip(ordered, pool.map(lookup, ordered)):
            for paper in papers:
                register(paper, task)
    return list(registry.values())


def filter_relevant(records, problem):
    """Drop off-topic search hits. Keeps everything if the model cannot answer."""
    listing = "\n".join(
        f"{i}. {r['title']} ({r['venue']}, {r['year']})" for i, r in enumerate(records) if not r["must_have"]
    )
    if not listing:
        return records
    prompt = f"""A paper addresses this problem:
{problem}

Which of these search results are relevant enough to cite? Exclude other fields and loose keyword matches.
{listing}

Return only JSON: ```json
{{"relevant": [numbers]}}
```"""
    data = get_router().generate("fast", [prompt], parse=textutil.parse_json, temperature=0.0)
    chosen = {int(n) for n in data.get("relevant", []) if str(n).isdigit()} if isinstance(data, dict) else set()
    if not chosen:
        return records
    return [r for i, r in enumerate(records) if r["must_have"] or i in chosen]


def unique_keys(records):
    seen = set()
    for record in records:
        base, key, suffix = record["citation_key"], record["citation_key"], "a"
        while key in seen:
            key, suffix = base + suffix, chr(ord(suffix) + 1)
        seen.add(key)
        record["citation_key"] = key


def _bib_escape(value):
    return re.sub(r"(?<!\\)([&%#_$])", r"\\\1", str(value).replace("{", "").replace("}", ""))


def to_bibtex(records):
    entries = []
    for r in records:
        kind = "article" if r["journal"] else "inproceedings"
        fields = {
            "title": "{" + _bib_escape(r["title"]) + "}",
            "author": _bib_escape(" and ".join(r["authors"]) or "Unknown"),
            ("journal" if r["journal"] else "booktitle"): _bib_escape(r["journal"] or r["venue"]),
            "year": r["year"],
        }
        if r["volume"]:
            fields["volume"] = _bib_escape(r["volume"])
        if r["pages"]:
            fields["pages"] = _bib_escape(" ".join(r["pages"].split()))
        body = ",\n".join(f"  {k}={{{v}}}" for k, v in fields.items())
        entries.append(f"@{kind}{{{r['citation_key']},\n{body}\n}}")
    return "\n\n".join(entries) + "\n"


def citation_map(records):
    keys = ("citation_key", "title", "authors", "venue", "year", "abstract")
    return {r["citation_key"]: {k: r[k] for k in keys} for r in records}


def inject_citations(outline, records):
    by_section = {}
    for r in records:
        by_section.setdefault(r["found_in_section"], []).append(r["citation_key"])
    plan = outline.get("intro_related_work_plan", {})
    plan.setdefault("introduction_strategy", {})["citation_candidates"] = by_section.get("Introduction", [])
    for sub in plan.get("related_work_strategy", {}).get("subsections", []):
        sub["citation_candidates"] = by_section.get(f"Related Work: {sub.get('subsection_title', 'General')}", [])
    for section in outline.get("section_plan", []):
        for sub in section.get("subsections", []):
            name = f"{section.get('section_title', '')} - {sub.get('subsection_title', 'General')}"
            sub["citation_candidates"] = by_section.get(name, [])
            sub.pop("citation_hints", None)
    return outline


def write_intro_related(outline, records, idea, experiment_log, template, cutoff):
    context = {
        "template.tex": template,
        "intro_related_work_plan": outline.get("intro_related_work_plan", {}),
        "project_idea": idea,
        "project_experimental_log": experiment_log,
        "citation_checklist": [r["citation_key"] for r in records],
        "collected_papers": list(citation_map(records).values()),
    }
    system = literature_review_agent_writter_prompt.format(
        paper_count=len(records), min_cite_paper_count=int(len(records) * 0.9), cutoff_date=cutoff
    ) + "\n\n" + facts.STYLE
    return get_router().generate(
        "writer",
        ["Generate the LaTeX for Introduction and Related Work sections.", json.dumps(context)],
        system=system,
        parse=textutil.parse_document,
    )


def run(outline, idea, experiment_log, template, cutoff, scholar):
    found = gather(outline, idea, cutoff, scholar)
    draft = write_intro_related(found["outline"], found["records"], idea, experiment_log, template, cutoff)
    return {**found, "draft": draft}


def gather(outline, idea, cutoff, scholar, fast=False):
    """The papers to cite and the outline with citation candidates; no writing."""
    tasks = collect_search_tasks(outline)
    log(f"   {len(tasks)} search tasks")
    records = retrieve(tasks, scholar, cutoff, titles_per_topic=1 if fast else 3)
    log(f"   {len(records)} papers found; filtering for relevance")
    problem = outline.get("intro_related_work_plan", {}).get("introduction_strategy", {}).get(
        "problem_gap_hypothesis", idea[:1000])
    records = filter_relevant(records, problem)
    records.sort(key=lambda r: (not r["must_have"], -r["citation_count"]))
    records = records[:MAX_PAPERS]
    if not records:
        raise RuntimeError("Literature search found no papers. Check the Semantic Scholar key and network.")
    unique_keys(records)
    log(f"   {len(records)} papers kept")
    outline = inject_citations(outline, records)
    return {"outline": outline, "records": records, "bibtex": to_bibtex(records), "citation_map": citation_map(records)}
