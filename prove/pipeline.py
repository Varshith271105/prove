"""Raw materials + venue template -> reviewed, compiled paper."""
import json
import re
import shutil
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from concurrent.futures import ThreadPoolExecutor

from . import analysis, latex, log
from . import visuals
from .agents import facts, literature, outline as outline_agent, plotting, readiness, sections, writing
from .agents.refinement import Refiner
from .build import Builder
from .llm import LLMBusy, get_router
from .scholar import Scholar
from .steering import Steering, author_block
from .usage import Ledger

IMAGE_TYPES = (".png", ".jpg", ".jpeg", ".pdf")


@dataclass
class Options:
    idea_filename: str = "idea_sparse.md"
    experimental_log_filename: str = "experimental_log.md"
    writer_model_name: str = ""
    reflection_model_name: str = ""
    research_cutoff: str = field(default_factory=lambda: datetime.now().strftime("%Y-%m"))
    use_plotting: bool = False
    auto_figures: bool = True  # architecture/workflow diagrams and result charts drawn by code from the notes
    plotting_max_critic_rounds: int = 3
    max_reflections: int = 3
    review_ensemble: int = 3
    page_limit: int = 0  # 0 = read from the guidelines
    fast: bool = False  # sections written at once, no review loop: a draft in minutes, polished afterwards


def guideline_page_limit(guidelines):
    match = re.search(r"(?:limit(?:ed)?(?:\s+(?:of|to))?|maximum(?:\s+of)?)\W{0,6}(\d{1,2})\W{0,4}pages",
                      guidelines, re.IGNORECASE)
    return int(match.group(1)) if match else 0


def load_figures(figures_dir):
    """Figure list from info.json, or from the file names when there is none."""
    figures_dir = Path(figures_dir)
    if not figures_dir.exists():
        return []
    listed = {}
    info = figures_dir / "info.json"
    if info.exists():
        for item in json.loads(info.read_text(encoding="utf-8")):
            name = item.get("name", "")
            if name and not name.lower().endswith(IMAGE_TYPES):
                name += ".png"
            listed[name] = item.get("caption", "")
    figures = []
    for path in sorted(figures_dir.iterdir()):
        if path.suffix.lower() in IMAGE_TYPES:
            caption = listed.get(path.name) or path.stem.replace("_", " ")
            figures.append({"name": path.name, "caption": caption})
    return figures


def _read(path, what):
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"{what} not found: {path}")
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    if not text.strip():
        raise ValueError(f"{what} is empty: {path}")
    return text


def _save_json(path, data):
    Path(path).write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def write_paper(base_dir, template_dir, options: Options = None, scholar=None):
    """Write one paper into `base_dir`, whose raw_materials/ folder holds the inputs."""
    options = options or Options()
    started = time.time()
    base = Path(base_dir).resolve()
    materials_dir = base / "raw_materials"
    template_dir = Path(template_dir)
    idea = _read(materials_dir / options.idea_filename, "Idea file")
    has_data = bool(analysis.data_files(materials_dir / "data"))
    log_path = materials_dir / options.experimental_log_filename
    if has_data and (not log_path.is_file() or not log_path.read_text(encoding="utf-8-sig", errors="replace").strip()):
        experiment_log = ""  # the results come from the data files
    else:
        experiment_log = _read(log_path, "Experimental log")
    _read(template_dir / "template.tex", "Template (template.tex)")
    _read(template_dir / "guidelines.md", "Guidelines (guidelines.md)")
    latex.find_engine()  # fail before spending any model quota

    work = base / "latex_writeup"
    if work.exists():
        shutil.rmtree(work)
    (base / "final_paper.pdf").unlink(missing_ok=True)
    shutil.copytree(template_dir, work)
    figures_dir = work / "figures"
    figures_dir.mkdir(exist_ok=True)
    if (materials_dir / "figures").exists():
        shutil.copytree(materials_dir / "figures", figures_dir, dirs_exist_ok=True)

    template = (work / "template.tex").read_text(encoding="utf-8")
    guidelines = (work / "guidelines.md").read_text(encoding="utf-8")
    router = get_router()
    router.ledger = ledger = Ledger(base / "usage.json")
    steer = Steering(base)
    (base / "pause.json").unlink(missing_ok=True)
    router.prefer("writer", options.writer_model_name)
    router.prefer("reflection", options.reflection_model_name)
    scholar = scholar or Scholar()
    page_limit = options.page_limit or guideline_page_limit(guidelines)

    def check_readiness():
        """Optional and never blocking: the outline does not wait for the author's answers."""
        try:
            items = readiness.run(idea, experiment_log, guidelines)
            steer.save_readiness(items)
            log(f"   {len(items)} suggestion(s) that could strengthen the paper (optional)")
            log("@@ readiness")
        except LLMBusy:
            pass  # asked again when the run resumes
        except Exception as exc:  # noqa: BLE001 - a failed extra must not stop the paper
            steer.save_readiness([])
            log(f"   readiness check skipped: {exc}")

    def instructed(stage):
        """The author's notes plus everything they have said so far, for this stage's prompts."""
        nonlocal added
        added += steer.take(stage)
        if added and stage not in announced:
            announced.add(stage)
            log(f"   applying {len(added)} instruction(s) from you")
            log("@@ steering")
        return experiment_log + author_block(added)

    added, announced = [], set()
    data_charts, data_note = [], None
    if has_data:
        log("[0/5] Analysing your data files")
        try:
            record = analysis.run(materials_dir / "data", f"{idea}\n\n{experiment_log}", base / analysis.FOLDER, router)
            experiment_log = (experiment_log + "\n\n" + record["summary"]).strip()
            # later steps (reviser, figure editor, lab) read every note in raw_materials as the author's own
            (materials_dir / "data_results.md").write_text(record["summary"], encoding="utf-8")
            data_charts = record["results"]["charts"]
        except LLMBusy:
            raise
        except Exception as exc:  # noqa: BLE001 - the paper can still be written from the notes
            data_note = f"Your data files could not be analysed ({str(exc)[:200]}); the paper uses your notes only."
            log(f"   ! {data_note}")
        if not experiment_log.strip():
            raise ValueError("There are no results to write about: the data could not be analysed and there is no experimental log.")
    log("[1/5] Outline")
    with ThreadPoolExecutor(1) as pool:
        pending = None if steer.readiness_exists() else pool.submit(check_readiness)
        outline = outline_agent.run(idea, experiment_log, template, guidelines, options.research_cutoff)
        if pending:
            pending.result()
    _save_json(base / "outline.json", outline)

    warnings_early = []

    def make_figures():
        if data_charts:
            specs_dir = base / "figure_specs"
            specs_dir.mkdir(exist_ok=True)
            made = []
            for spec in data_charts:
                figure_id = "data_" + (re.sub(r"[^a-z0-9_]+", "_", spec["id"].lower()).strip("_")[:34] or "chart")
                try:
                    ok, why = visuals.render(spec, experiment_log, figures_dir / f"{figure_id}.png", template)
                except Exception as exc:  # noqa: BLE001
                    ok, why = False, str(exc)
                if not ok:
                    log(f"   ! data chart '{figure_id}' not drawn: {why}")
                    continue
                caption = " ".join((spec.get("caption") or spec.get("title") or figure_id).split())
                if re.search(r"\d", caption):
                    caption = spec.get("title") or figure_id
                (specs_dir / f"{figure_id}.json").write_text(json.dumps(spec, indent=1), encoding="utf-8")
                made.append({"name": f"{figure_id}.png", "caption": caption})
                log(f"   figure '{figure_id}' (from your data)")
            if made:
                captions = {f["name"]: f["caption"] for f in made}
                info = [{"name": f["name"], "caption": captions.get(f["name"], f["caption"])} for f in load_figures(figures_dir)]
                _save_json(figures_dir / "info.json", info)
        if options.use_plotting:
            materials = {"idea.md": idea, "experimental_log.md": experiment_log}
            # the outline from before the literature search: in fast mode figures are drawn while it runs, and
            # the plot plan does not depend on which papers are cited
            try:
                made = plotting.run(outline, materials, figures_dir, options.plotting_max_critic_rounds)
            except LLMBusy:
                raise
            except Exception as exc:  # noqa: BLE001 - charts are an extra; one failed chart must not fail the paper
                made = []
                log(f"   charts skipped: {exc}")
                warnings_early.append(f"The extra charts could not be drawn ({str(exc)[:200]}); the paper has none of them.")
            _save_json(base / "plotting_results.json", made)
            info = [{"name": f["name"], "caption": f["caption"]} for f in load_figures(figures_dir)]
            captions = {f["name"]: f["caption"] for f in made}
            for item in info:
                item["caption"] = captions.get(item["name"], item["caption"])
            # drop intermediate files left by the drawing step
            for leftover in [*figures_dir.glob("*.py"), *figures_dir.glob("*_next.png")]:
                leftover.unlink()
            info = [i for i in info if (figures_dir / i["name"]).exists()]
            _save_json(figures_dir / "info.json", info)
        if options.auto_figures:
            try:
                made = visuals.run(idea, instructed("3"), figures_dir, base / "figure_specs", template,
                                   existing=[f["name"] for f in load_figures(figures_dir)])
            except LLMBusy:
                raise
            except Exception as exc:  # noqa: BLE001 - figures are an extra; the paper does not depend on them
                made = []
                log(f"   figure planning skipped: {exc}")
            if made:
                captions = {f["name"]: f["caption"] for f in made}
                info = [{"name": f["name"], "caption": captions.get(f["name"], f["caption"])} for f in load_figures(figures_dir)]
                _save_json(figures_dir / "info.json", info)

    if options.fast:
        log("[2/5] Literature review (figures are drawn at the same time)")
        notes = instructed("2")
        with ThreadPoolExecutor(1) as pool:
            drawing = pool.submit(make_figures)
            lit = literature.gather(outline, idea, options.research_cutoff, scholar, fast=True)
            drawing.result()
    else:
        log("[2/5] Literature review")
        lit = literature.run(outline, idea, instructed("2"), template, options.research_cutoff, scholar)
    lit_dir = base / "literature_agent_output"
    lit_dir.mkdir(exist_ok=True)
    _save_json(base / "outline.json", lit["outline"])
    _save_json(lit_dir / "citation_map.json", lit["citation_map"])
    _save_json(lit_dir / "papers.json", lit["records"])
    (lit_dir / "references.bib").write_text(lit["bibtex"], encoding="utf-8")
    (work / "references.bib").write_text(lit["bibtex"], encoding="utf-8")
    builder = Builder(work, template, lit["citation_map"])
    if not options.fast:
        draft = builder.clean(lit["draft"])
        (lit_dir / "updated_template.tex").write_text(draft, encoding="utf-8")

    log("[3/5] Figures")
    if not options.fast:
        make_figures()
    figures = load_figures(figures_dir)
    builder.figures, builder.figures_dir = figures, figures_dir
    log(f"   {len(figures)} figure(s)")

    log("[4/5] Writing sections")
    notes = instructed("4")
    if options.fast:
        def intro_draft():
            return literature.write_intro_related(lit["outline"], lit["records"], idea, notes, template, options.research_cutoff)

        full, written = sections.write_all(lit["outline"], intro_draft, template, idea, notes, lit["citation_map"], figures)
        full = sections.make_consistent(full, written, lit["outline"])
    else:
        full = writing.run(lit["outline"], draft, idea, notes, lit["citation_map"], figures,
                           figures_dir, guidelines)
    from .revise.humanise import plain_pass

    full, plain_changes = plain_pass(full)  # stock filler out before the first compile: no model, nothing new said
    if plain_changes:
        log(f"   removed {plain_changes} stock phrase(s)")
    tex, pdf = builder.build("raw_draft_paper", full)
    if not pdf:
        raise RuntimeError(f"The draft would not compile. See {work / 'raw_draft_paper.log'}")

    if options.fast:
        # the draft is the result; reviewing and polishing happen afterwards, in small checked edits (Revise tab)
        log("[5/5] Final checks")
        late = [i for i in steer.take("5") if (i.get("text") or "").strip()]
        if late:
            # the draft is already written; the automatic polish reads the notes folder, so the author's late words go there
            folder = base / "raw_materials"
            folder.mkdir(exist_ok=True)
            (folder / "zz_instructions_after_drafting.md").write_text(author_block(late).strip() + "\n", encoding="utf-8")
            warnings_early.append(f"{len(late)} instruction(s) arrived after the fast draft was written. They were not in the "
                                  "draft; the automatic polish reads them with your notes.")
        gaps = steer.gaps()
        refiner = Refiner(builder, notes, lit["citation_map"], guidelines, page_limit or None, 0, 0, idea=idea)
        final = work / "final_refined_paper.pdf"
        shutil.copy(pdf, final)
        (work / "final_refined_paper.tex").write_text(tex, encoding="utf-8")
    else:
        log("[5/5] Review and refinement")
        notes = instructed("5")
        gaps = steer.gaps()
        refiner = Refiner(builder, notes, lit["citation_map"], guidelines, page_limit or None,
                          options.max_reflections, options.review_ensemble, idea=idea, gaps=gaps)
        tex, final = refiner.run(tex, pdf)

    shutil.copy(final, base / "final_paper.pdf")
    (base / "final_paper.tex").write_text(tex, encoding="utf-8")

    total, main = latex.page_counts(base / "final_paper.pdf")
    cited = set()
    for group in re.findall(r"\\cite[a-z]*\*?(?:\[[^\]]*\])*\{([^}]*)\}", tex):
        cited.update(k.strip() for k in group.split(","))
    if page_limit and main > page_limit:
        builder.warnings.append(f"Main text runs to page {main}; the limit is {page_limit}.")
    log("   checking the paper against your notes")
    claims = facts.unsupported(facts.sentences(tex), f"{idea}\n\n{notes}")
    if claims is None:
        builder.warnings.append("The final fact check could not run; read every claim against your notes.")
    report = {
        "final_pdf": str(base / "final_paper.pdf"),
        "pages_total": total,
        "main_text_ends_on_page": main,
        "page_limit": page_limit or None,
        "papers_in_bibliography": len(lit["records"]),
        "papers_cited": len(cited),
        "citations_removed_as_unknown": sorted(set(builder.removed_citations)),
        "table_numbers_not_found_in_log": latex.unverified_numbers(tex, notes + "\n\n" + idea),
        "numbers_not_found_in_notes": latex.new_numbers(tex, notes + "\n\n" + idea),
        "claims_to_verify": claims or [],
        "claims_removed_from_revisions": refiner.rejected_claims,
        "review_scores": refiner.history,
        "warnings": warnings_early + builder.warnings + ([data_note] if data_note else []),
        "data_analysis": ({"files": record["files"], "findings": len(record["results"]["findings"]),
                           "tables": len(record["results"]["tables"]), "charts": len(data_charts),
                           "left_out": record["dropped"]} if has_data and not data_note else None),
        "models_used": router.used,
        "usage": {k: v for k, v in ledger.totals.items() if k != "by_model"},
        "readiness": {"asked": len(steer.readiness()),
                      "answered": sum(i["state"] == "answered" for i in steer.readiness_with_state()),
                      "gaps": [g["title"] for g in gaps]},
        "instructions_applied": len(added),
        "semantic_scholar_failures": scholar.failures,
        "minutes": round((time.time() - started) / 60, 1),
    }
    _save_json(base / "run_report.json", report)
    log(f"Done: {report['final_pdf']}")
    return report
