"""Figures for the paper without an image model: the model proposes, deterministic code draws.

A planner reads the author's notes and proposes up to four figures as small JSON specs: architecture or
workflow diagrams, and charts of results the author supplied. Each spec is validated and drawn by code,
saved under `figure_specs/` so it can be redrawn later (colours, size, wording) without another model call.
Charts are rejected if they contain any number that is not in the notes.
"""
import json
import re
from pathlib import Path

from .. import log, textutil
from ..llm import get_router
from . import charts, diagrams, style

MAX_FIGURES = 4

PROMPT = """You plan the figures of a research paper from the author's notes.

Propose at most {limit} figures that a reader of this paper would expect and that the notes support:
* "diagram": a system architecture or a workflow, drawn as boxes and arrows. Use the components, stages and
  data flows the notes name. 4 to 11 boxes, short labels (at most 5 words), arrows for the real flow only.
  Optional "group" per box (for example "engine", "server", "interface") to colour related boxes.
* "bar", "hbar" or "line": a chart of results. ONLY use numbers that appear in the notes exactly as written.
  Never compute, round, estimate or invent a value. If the notes have no suitable numbers, propose no chart.

Already supplied by the author (do not repeat): {existing}

Respond with JSON only:
{{"figures": [
  {{"id": "snake_case_id", "kind": "diagram", "title": "short title", "caption": "one sentence saying what the figure shows, with no numbers",
    "span": "column" or "full", "direction": "LR" or "TB",
    "nodes": [{{"id": "a", "label": "Outline", "group": "engine"}}],
    "edges": [{{"from": "a", "to": "b", "label": ""}}]}},
  {{"id": "...", "kind": "bar", "title": "...", "caption": "...", "span": "column",
    "x_label": "", "y_label": "with unit", "log": false, "categories": ["A", "B"],
    "series": [{{"name": "Series", "values": [1, 2]}}]}}
]}}
If nothing suits, return {{"figures": []}}.

--- IDEA AND METHOD NOTES ---
{idea}

--- EXPERIMENT NOTES ---
{log}
"""


def parse(text):
    data = textutil.parse_json(text)
    if isinstance(data, dict):
        data = data.get("figures")
    return [f for f in data if isinstance(f, dict)] if isinstance(data, list) else None


def render(spec, notes, out_png, template_tex=""):
    """Draw one spec. Returns (ok, message)."""
    column, full = style.widths(template_tex)
    width = full if spec.get("span") == "full" else column
    kind = spec.get("kind")
    if kind == "diagram":
        return diagrams.render(spec, out_png, width)
    return charts.render(spec, notes, out_png, width)


def run(idea, experiment_log, figures_dir, specs_dir, template_tex="", existing=()):
    """Plan, validate and draw. Returns [{"name", "caption", "figure_id"}] for the figures that were made."""
    notes = f"{idea}\n\n{experiment_log}"
    plan = get_router().generate(
        "fast", [PROMPT.format(limit=MAX_FIGURES, idea=idea, log=experiment_log,
                               existing=", ".join(existing) or "nothing")], temperature=0.2, parse=parse)
    figures_dir, specs_dir = Path(figures_dir), Path(specs_dir)
    figures_dir.mkdir(parents=True, exist_ok=True)
    specs_dir.mkdir(parents=True, exist_ok=True)
    made, used = [], set()
    for spec in plan[:MAX_FIGURES]:
        figure_id = re.sub(r"[^a-z0-9_]+", "_", str(spec.get("id") or spec.get("title") or "figure").lower()).strip("_")[:40] or "figure"
        if figure_id in used or (figures_dir / f"{figure_id}.png").exists():
            figure_id = f"{figure_id}_auto"
        used.add(figure_id)
        try:
            ok, why = render(spec, notes, figures_dir / f"{figure_id}.png", template_tex)
        except Exception as exc:  # noqa: BLE001 - one bad figure must not stop the paper
            ok, why = False, str(exc)
        if not ok:
            log(f"   ! figure '{figure_id}' not drawn: {why}")
            continue
        caption = " ".join(str(spec.get("caption") or spec.get("title") or figure_id).split())
        if re.search(r"\d", caption):
            caption = " ".join(str(spec.get("title") or figure_id).split())  # a caption states no numbers of its own
        (specs_dir / f"{figure_id}.json").write_text(json.dumps(spec, indent=1), encoding="utf-8")
        made.append({"name": f"{figure_id}.png", "caption": caption, "figure_id": figure_id})
        log(f"   figure '{figure_id}' ({spec.get('kind')})")
    return made
