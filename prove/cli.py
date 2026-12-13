"""python -m prove.cli --raw_materials_dir X --latex_template_dir templates/iclr2025"""
import argparse
import json
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path

from . import ROOT, log
from .llm import LLMBusy
from .pipeline import Options, write_paper


PAUSED = 75  # EX_TEMPFAIL: try again later


def truthy(value):
    return str(value).lower() in ("true", "1", "yes")


def add_options(parser):
    parser.add_argument("--latex_template_dir", required=True, help="folder with template.tex and guidelines.md")
    parser.add_argument("--idea_filename", default="idea_sparse.md")
    parser.add_argument("--experimental_log_filename", default="experimental_log.md")
    parser.add_argument("--writer_model_name", default="", help="e.g. gemini:gemini-3.8-flash")
    parser.add_argument("--reflection_model_name", default="")
    parser.add_argument("--research_cutoff", default=None, help="YYYY-MM (default: this month)")
    parser.add_argument("--use_plotting", type=truthy, default=False, help="generate figures with code")
    parser.add_argument("--auto_figures", type=truthy, default=True,
                        help="draw architecture/workflow diagrams and result charts from the notes (no image model)")
    parser.add_argument("--plotting_max_critic_rounds", type=int, default=3)
    parser.add_argument("--max_reflections", type=int, default=3)
    parser.add_argument("--review_ensemble", type=int, default=3)
    parser.add_argument("--page_limit", type=int, default=0)
    parser.add_argument("--quick", action="store_true",
                        help="one reviewer, one revision, one critic round (saves free quota)")
    parser.add_argument("--fast", action="store_true",
                        help="write every section at once and skip the review loop: a draft in minutes")


def options_from(args):
    options = Options(
        idea_filename=args.idea_filename, experimental_log_filename=args.experimental_log_filename,
        writer_model_name=args.writer_model_name, reflection_model_name=args.reflection_model_name,
        use_plotting=args.use_plotting, auto_figures=args.auto_figures, plotting_max_critic_rounds=args.plotting_max_critic_rounds,
        max_reflections=args.max_reflections, review_ensemble=args.review_ensemble, page_limit=args.page_limit)
    if args.research_cutoff:
        options.research_cutoff = args.research_cutoff
    if args.quick:
        options.max_reflections = options.review_ensemble = options.plotting_max_critic_rounds = 1
    options.fast = getattr(args, "fast", False)
    return options


def prepare(raw_materials_dir, output_dir):
    """Copy the inputs into <output>/raw_materials."""
    source, base = Path(raw_materials_dir).resolve(), Path(output_dir).resolve()
    target = base / "raw_materials"
    base.mkdir(parents=True, exist_ok=True)
    if source != target:
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(source, target)
    return base


def main(argv=None):
    parser = argparse.ArgumentParser(description="Draft a paper from research notes and results.")
    parser.add_argument("--raw_materials_dir", required=True)
    parser.add_argument("--output_dir", default=None)
    parser.add_argument("--background", action="store_true",
                        help="return at once; check later with `python -m prove.jobs list`")
    add_options(parser)
    argv = sys.argv[1:] if argv is None else argv
    args = parser.parse_args(argv)
    if not Path(args.raw_materials_dir).is_dir():
        sys.exit(f"Raw materials directory '{args.raw_materials_dir}' does not exist.")
    output = args.output_dir or ROOT / "outputs" / datetime.now().strftime("paper_%Y%m%d_%H%M%S")
    if args.background:
        from .jobs import submit

        # the worker starts in the project folder, so make every path absolute
        rest = [a for a in argv if a != "--background"]
        rest += ["--raw_materials_dir", Path(args.raw_materials_dir).resolve(),
                 "--latex_template_dir", Path(args.latex_template_dir).resolve(),
                 "--output_dir", Path(output).resolve()]
        print(f"Started in the background: {submit(output, rest)}")
        return
    base = prepare(args.raw_materials_dir, output)
    try:
        write_paper(base, args.latex_template_dir, options_from(args))
    except LLMBusy as exc:
        # not a failure: everything answered so far is cached, so a rerun carries on from here
        (base / "pause.json").write_text(json.dumps(
            {"reason": exc.reason, "retry_after": exc.retry_after, "at": time.time()}), encoding="utf-8")
        log(f"[PAUSED] {exc}")
        sys.exit(PAUSED)


if __name__ == "__main__":
    main()
