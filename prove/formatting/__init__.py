"""Template compliance: does a paper meet its venue's rules, and can it be moved to another venue.

  rules     templates/<venue>/rules.json says what a desk check looks at (pages, abstract, keywords, anonymity,
            captions, disclosure, ...). Everything not stated there comes from the venue's own template.tex.
  check     measures a paper against them (python -m prove.lab <run> --only template)
  fix       repairs what can be repaired without changing what the paper says
  move      re-lays the same paper out in another venue's template, as a new paper
"""
import json
import re
from pathlib import Path

from .. import ROOT

TEMPLATES = ROOT / "templates"
COMMON_STYLES = {"natbib", "fancyhdr", "times", "hyperref", "url", "graphicx", "amsmath", "booktabs", "cite", "algorithm", "algorithmic"}


def venues():
    """Built-in venues that have machine-checkable rules."""
    return sorted(p.parent.name for p in TEMPLATES.glob("*/rules.json") if not p.parent.name.startswith("_"))


def template_dir(venue):
    folder = TEMPLATES / venue
    if not re.fullmatch(r"[A-Za-z0-9_-]+", venue or "") or not (folder / "template.tex").exists():
        raise ValueError(f"No such venue: {venue}")
    return folder


PROFILES = TEMPLATES / "_profiles"


def merge(base, layer):
    """A more specific layer over a general one: dicts merge key by key, anything else is replaced,
    and `key+` appends to the inherited list."""
    out = dict(base)
    for key, value in layer.items():
        if key.endswith("+"):
            out[key[:-1]] = list(out.get(key[:-1]) or []) + list(value)
        elif isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = merge(out[key], value)
        else:
            out[key] = value
    return out


def profile(name, seen=()):
    """A profile with everything it extends merged in (base first)."""
    if name in seen:
        raise ValueError(f"Profile {name} extends itself")
    path = PROFILES / f"{name}.json"
    if not re.fullmatch(r"[a-z0-9-]+", name) or not path.exists():
        raise ValueError(f"No such profile: {name}")
    layer = json.loads(path.read_text(encoding="utf-8"))
    parent = layer.pop("extends", None)
    layer.pop("_doc", None)
    if not parent:
        return {**layer, "layers": [name]}
    merged = merge(profile(parent, seen + (name,)), layer)
    merged["layers"] = merged.get("layers", []) + [name]
    return merged


def rules_of(venue):
    """The venue's rules: base, then its publisher's profile, then its own rules.json."""
    folder = template_dir(venue)
    path = folder / "rules.json"
    own = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    parent = own.pop("extends", "base")
    rules = merge(profile(parent), own)
    rules["layers"] = rules.get("layers", []) + [venue]
    rules.setdefault("venue", venue)
    rules["folder"] = venue
    return rules


def profiles():
    """Publisher profiles a custom venue can start from."""
    out = []
    for path in sorted(PROFILES.glob("*.json")):
        if path.stem != "base":
            out.append({"id": path.stem, "name": json.loads(path.read_text(encoding="utf-8")).get("name", path.stem)})
    return out


def template_of(venue):
    return (template_dir(venue) / "template.tex").read_text(encoding="utf-8")


def document_class(tex):
    """(class name, sorted options) of a LaTeX document."""
    match = re.search(r"^[ \t]*\\documentclass(?:\[([^\]]*)\])?\{([^}]*)\}", tex, re.MULTILINE)
    if not match:
        return None, ()
    options = tuple(sorted(o.strip() for o in (match.group(1) or "").split(",") if o.strip()))
    return match.group(2).strip(), options


def style_packages(tex):
    """Packages that carry a venue's layout (the .sty files shipped beside its template)."""
    head = tex.split("\\begin{document}")[0]
    names = set()
    for group in re.findall(r"^[ \t]*\\usepackage(?:\[[^\]]*\])?\{([^}]*)\}", head, re.MULTILINE):
        names.update(n.strip() for n in group.split(","))
    return names


def detect(tex):
    """The built-in venue whose template this paper uses, or None."""
    cls, _ = document_class(tex)
    packages = style_packages(tex)
    best = None
    for venue in venues():
        folder = TEMPLATES / venue
        t_cls, _ = document_class(template_of(venue))
        own = ({p.stem for p in folder.glob("*.sty")} | {p.stem for p in folder.glob("*.cls")}) - COMMON_STYLES
        shared = len(own & (packages | {cls}))  # the venue's own .cls or .sty must be in use, not just "article"
        score = 1 + 2 * shared
        if t_cls == cls and shared and score > (best[0] if best else 0):
            best = (score, venue)
    return best[1] if best else None


def venue_of_run(run_dir, tex=None):
    """The venue a run was written for: its job, the rules copied beside its LaTeX, or its document class."""
    run_dir = Path(run_dir)
    try:
        job = json.loads((run_dir / "job.json").read_text(encoding="utf-8"))
        args = job.get("args") or []
        if "--latex_template_dir" in args:
            folder = Path(args[args.index("--latex_template_dir") + 1])
            if folder.parent.resolve() == TEMPLATES.resolve() and (folder / "template.tex").exists():
                return folder.name
    except (OSError, ValueError):
        pass
    copied = run_dir / "latex_writeup" / "rules.json"
    if copied.exists():
        try:
            folder = json.loads(copied.read_text(encoding="utf-8")).get("folder")
            if folder and (TEMPLATES / folder / "template.tex").exists():
                return folder
        except ValueError:
            pass
    if tex is None:
        from ..lab import paper_files

        tex = paper_files(run_dir)[0]
    return detect(tex)
