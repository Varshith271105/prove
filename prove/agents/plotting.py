"""Plotting agent: plan, style, draw, critique and caption each figure.

Plots are matplotlib code run in a separate process without API keys. Diagrams
use an image model when the key has one, otherwise matplotlib code as well.
The reference's few-shot retrieval step needs the PaperBananaBench data set,
which is not published with it, so it is omitted.
"""
import re
import shutil
import sys
import tempfile
from pathlib import Path

from .. import log, textutil
from ..llm import File, LLMBusy, LLMError, get_router
from ..prompts import figures as P

RUNNER = """import sys
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
exec(compile(open(sys.argv[1], encoding="utf-8").read(), "figure", "exec"), {"__name__": "__main__"})
if not plt.get_fignums():
    raise SystemExit("the code created no figure")
plt.savefig(sys.argv[2], format="png", bbox_inches="tight", dpi=200)
"""


def run_plot_code(reply, out_path, timeout=120):
    """Execute model-written plotting code in the sandbox. Returns an error message or None.

    The code runs in an empty folder of its own, with no network, no API keys and no access to the paper's or anyone
    else's files; only the finished image is copied out."""
    from .. import sandbox

    match = re.search(r"```(?:python)?\s*\n(.*?)```", reply, re.DOTALL)
    code = match.group(1) if match else reply
    out_path = Path(out_path).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.unlink(missing_ok=True)
    out_path.with_suffix(".py").write_text(code, encoding="utf-8")  # kept beside the figure for the record
    with tempfile.TemporaryDirectory(prefix="prove_plot_") as tmp:
        work = Path(tmp)
        (work / "figure.py").write_text(code, encoding="utf-8")
        (work / "runner.py").write_text(RUNNER, encoding="utf-8")
        try:
            result = sandbox.run([sys.executable, "-I", "runner.py", "figure.py", "figure.png"], work,
                                 read=sandbox.programs(), env={"MPLCONFIGDIR": str(work), "PYTHONIOENCODING": "utf-8"},
                                 timeout=timeout)
        except sandbox.SandboxError as error:
            return str(error)
        if result.timed_out:
            return "plot code timed out"
        made = work / "figure.png"
        if result.returncode or not made.exists():
            return (result.stderr or result.stdout)[-600:]
        shutil.copyfile(made, out_path)
    return None


def _ask(parts, **kw):
    return get_router().generate("writer", parts, **kw).strip()


def invented_data(code, source):
    """Decimal values in the chart code's data lists (two or more numbers in brackets) that the notes never mention.
    Styling values (alpha=0.7, figsize) are not in such lists; whole numbers are left alone (positions, counts)."""
    from .. import latex

    known = set(latex._source_numbers(source))
    found = []
    for listed in re.findall(r"\[([-\d.,\s]+)\]", code):
        values = re.findall(r"-?\d+(?:\.\d+)?", listed)
        if len(values) < 2:
            continue
        for value in values:
            number = value.lstrip("-")
            if "." in number and number not in found and not latex._mentioned(number, known):
                found.append(number)
    return found


def draw(task, description, aspect_ratio, out_path, source=None):
    """Render the figure. Returns True on success. A data chart whose code plots numbers that are not in `source`
    is redrawn once with the reason, then refused."""
    if task == "diagram":
        try:
            image = get_router().generate(
                "image",
                [f"Render an image based on the following detailed description: {description}\n"
                 f"Aspect ratio {aspect_ratio}. Do not include figure titles in the image."],
                system=P.DIAGRAM_VISUALIZER_AGENT_SYSTEM_PROMPT, image_out=True)
            Path(out_path).write_bytes(image)
            return True
        except LLMBusy:
            raise
        except LLMError:
            log("      (no image model available; drawing the diagram with code)")
    prompt = (
        f"Use python matplotlib to generate a {'statistical plot' if task == 'plot' else 'clean block diagram using patches, arrows and text'} "
        f"based on the following detailed description: {description}\n"
        f"Aspect ratio {aspect_ratio}. Keep all text inside the figure and non-overlapping. No figure title. "
        "Only provide the code without any explanations. Code:"
    )
    error = None
    for _ in range(2):
        extra = f"\n\nYour previous code failed with:\n{error}\nReturn corrected code." if error else ""
        code = _ask([prompt + extra], system=P.PLOT_VISUALIZER_AGENT_SYSTEM_PROMPT)
        invented = invented_data(code, source) if task == "plot" and source else []
        if invented:
            error = (f"It plots values that are not in the data: {', '.join(invented[:8])}. "
                     "Plot only numbers that appear in the data given; never estimate or fill in values.")
            continue
        error = run_plot_code(code, out_path)
        if not error:
            return True
    log(f"      ! figure code failed: {error.strip().splitlines()[-1] if error.strip() else error}")
    return False


def make_figure(plan, materials, out_dir, critic_rounds=3):
    figure_id = re.sub(r"[^a-z0-9_]+", "_", str(plan.get("figure_id", "figure")).lower()).strip("_") or "figure"
    kind = str(plan.get("plot_type", "")).lower()
    task = kind if kind in ("plot", "diagram") else ("plot" if "chart" in kind or "plot" in kind else "diagram")
    aspect = plan.get("aspect_ratio", "16:9")
    intent = f"Title: {plan.get('title', '')}\nObjective: {plan.get('objective', '')}"
    source = str(plan.get("data_source", "")).lower()
    raw = "\n".join(f"--- {name} ---\n{text}" for name, text in materials.items()
                    if source == "both" or name.split(".")[0].split("_")[0] in source)
    raw = raw or "\n".join(materials.values())
    log(f"   figure '{figure_id}' ({task})")

    plan_prompt, style_prompt, critic_prompt = (
        (P.PLOT_PLANNER_AGENT_SYSTEM_PROMPT, P.PLOT_STYLIST_AGENT_SYSTEM_PROMPT, P.PLOT_CRITIC_AGENT_SYSTEM_PROMPT)
        if task == "plot" else
        (P.DIAGRAM_PLANNER_AGENT_SYSTEM_PROMPT, P.DIAGRAM_STYLIST_AGENT_SYSTEM_PROMPT, P.DIAGRAM_CRITIC_AGENT_SYSTEM_PROMPT)
    )
    content, label = ("Plot Raw Data", "Visual Intent of the Desired Plot") if task == "plot" else (
        "Methodology Section", "Diagram Caption")

    description = _ask([plan_prompt, f"{content}: {raw}\n{label}: {intent}\n"
                        "Detailed description of the target figure to be generated:"])
    description = _ask([style_prompt, f"Detailed Description: {description}\nStyle Guidelines: \n"
                        f"{content}: {raw}\n{label}: {intent}\nYour Output:"])

    path = Path(out_dir) / f"{figure_id}.png"
    drawn = draw(task, description, aspect, path, source=raw)

    for round_no in range(critic_rounds):
        parts = [critic_prompt, "Target figure for critique:"]
        parts.append(File(str(path)) if drawn else
                     "[SYSTEM NOTICE] The image could not be generated from the current description. "
                     "Check it for errors and provide a revised version.")
        parts.append(f"Detailed Description: {description}\n{content}: {raw}\n{label}: {intent}\nYour Output:")
        verdict = textutil.parse_json(_ask(parts)) or {}
        suggestions = str(verdict.get("critic_suggestions", "No changes needed.")).strip()
        revised = str(verdict.get("revised_description", "No changes needed.")).strip()
        if suggestions == "No changes needed." or revised == "No changes needed.":
            break
        log(f"      critic round {round_no + 1}: revising")
        candidate = path.with_name(f"{figure_id}_next.png")
        if draw(task, revised, aspect, candidate, source=raw):
            candidate.replace(path)
            description, drawn = revised, True

    if not drawn:
        return None
    parts = [f"Write a one or two sentence academic caption for this figure. Do not start with 'Figure'. "
             f"Describe only what is visible.\n{intent}\nDetailed Description: {description}\nCaption:", File(str(path))]
    caption = _ask(parts).removeprefix("**Caption:**").removeprefix("Caption:").strip()
    return {"name": path.name, "caption": caption, "figure_id": figure_id, "description": description}


def run(outline, materials, out_dir, critic_rounds=3):
    results = []
    for plan in outline.get("plotting_plan", []):
        try:
            figure = make_figure(plan, materials, out_dir, critic_rounds)
        except LLMBusy:
            raise
        except LLMError:
            raise
        except Exception as exc:
            log(f"      ! figure failed: {exc}")
            continue
        if figure:
            results.append(figure)
    return results
