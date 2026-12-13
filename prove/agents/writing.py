"""Section writing agent: fill the remaining sections, tables and figures."""
import json
from pathlib import Path

from .. import textutil
from . import facts
from ..llm import File, get_router
from ..prompts.section_writing_agent import section_writing_agent_prompt


def figures_context(figures):
    if not figures:
        return "No figures provided. Do not use \\includegraphics."
    return "### AVAILABLE FIGURES LIST\n" + "\n".join(
        f"Item {i}:\n  - Filename: {f['name']}\n  - Caption: {f['caption']}" for i, f in enumerate(figures, 1)
    )


def citation_library(citation_map):
    if not citation_map:
        return "No citation data provided."
    lines = ["### REFERENCE LIBRARY (Use these keys for \\cite{})"]
    for key, data in citation_map.items():
        authors = ", ".join(data["authors"][:3]) + (" et al." if len(data["authors"]) > 3 else "")
        lines.append(f"--- Key: {key} ---\nTitle: {data['title']}\nAuthors: {authors} ({data['year']})\n"
                     f"Abstract: {data['abstract']}\n")
    return "\n".join(lines)


def run(outline, template, idea, experiment_log, citation_map, figures, figures_dir, guidelines):
    prompt = f"""Here are the input materials for the paper.

--- INPUT: outline.json (Structure & Citation Candidates) ---
{json.dumps(outline, indent=1)}

--- INPUT: citation_map.json (Reference Library) ---
{citation_library(citation_map)}

--- INPUT: idea.md (Technical Method Details) ---
{idea}

--- INPUT: experimental_log.md (Raw Data for Tables) ---
{experiment_log}

--- INPUT: figures_list (Available Figure Files) ---
{figures_context(figures)}

--- INPUT: conference_guidelines.md ---
{guidelines}

--- INPUT: template.tex (DO NOT CHANGE EXISTING TEXT. FILL MISSING SECTIONS.) ---
{template}

**INSTRUCTION**:
1. Identify missing sections in `template.tex`.
2. Generate LaTeX content for those sections based on `outline.json`.
3. Construct tables using data from `experimental_log.md`.
4. Insert figures using the filenames from the 'figures_list' input.
5. Use citations from the Reference Library.
6. Return the **full** compilable LaTeX file.
"""
    images = [File(str(Path(figures_dir) / f["name"])) for f in figures
              if not f["name"].lower().endswith(".pdf") and (Path(figures_dir) / f["name"]).exists()]
    return get_router().generate("writer", [prompt, *images], system=section_writing_agent_prompt + "\n\n" + facts.STYLE,
                                 temperature=0.7, parse=textutil.parse_document)
