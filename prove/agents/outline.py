"""Outline agent: figure plan, literature search plan and section plan."""
from .. import textutil
from ..llm import get_router
from ..prompts.outline_agent import outline_agent_system_prompt

REQUIRED = ("plotting_plan", "intro_related_work_plan", "section_plan")


def parse_outline(text):
    data = textutil.parse_json(text)
    if isinstance(data, dict) and all(k in data for k in REQUIRED):
        return data
    return None


def run(idea, experiment_log, template, guidelines, cutoff):
    parts = [
        outline_agent_system_prompt.format(cutoff_date=cutoff),
        "'idea.md':\n" + idea,
        "'experimental_log.md':\n" + experiment_log,
        "'template.tex':\n" + template,
        "'conference_guidelines.md':\n" + guidelines,
    ]
    return get_router().generate("writer", parts, parse=parse_outline)
