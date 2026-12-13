"""Change a finished paper's figures without asking a model: redraw from the saved spec, fix the caption and size
in the LaTeX, recompile, and keep every earlier state so it can be undone.

Charts keep their data: only how they look can change (kind, scale, labels, colours, width). A diagram's
boxes can be renamed. Every edit is validated by drawing it first; if it fails to draw or to compile,
nothing changes.
"""
import json
import re
import shutil
from pathlib import Path

from . import latex, visuals
from .figures_in_tex import ENV
from .visuals import style

CHART_FIELDS = {"kind": ("bar", "hbar", "line"), "log": (True, False), "x_label": str, "y_label": str, "title": str,
                "palette": tuple(style.PALETTES), "span": ("column", "full")}
DIAGRAM_FIELDS = {"direction": ("LR", "TB"), "title": str, "palette": tuple(style.PALETTES), "span": ("column", "full")}
LATEX_SPECIAL = {"&": r"\&", "%": r"\%", "#": r"\#", "_": r"\_"}


class EditError(Exception):
    pass


def _paths(run_dir):
    base = Path(run_dir)
    work = base / "latex_writeup"
    tex = work / "final_refined_paper.tex"
    return base, work, tex if tex.exists() else base / "final_paper.tex"


def _notes(base):
    return "\n\n".join(p.read_text(encoding="utf-8", errors="replace") for p in sorted((base / "raw_materials").glob("*.md")))


def _escape(text):
    return "".join(LATEX_SPECIAL.get(c, c) for c in " ".join(str(text).split())[:600])


def _env_of(tex, filename):
    for match in ENV.finditer(tex):
        if re.search(r"\{(?:figures/)?" + re.escape(filename) + r"\}", match.group(2)):
            return match
    return None


def _caption_in(tex, filename):
    match = _env_of(tex, filename)
    found = re.search(r"\\caption\{(.*?)\}\s*(?=\\label|\\end)", match.group(2), re.DOTALL) if match else None
    return " ".join(found.group(1).split()) if found else ""


def _retex(tex, filename, caption, span, two_column):
    match = _env_of(tex, filename)
    if not match:
        return tex, False
    kind, body = match.group(1), match.group(2)
    if caption is not None:
        body = re.sub(r"\\caption\{.*?\}(?=\s*(?:\\label|\\end|$))", lambda _: "\\caption{" + _escape(caption) + "}", body,
                      count=1, flags=re.DOTALL)
    if span and two_column:
        kind = "figure*" if span == "full" else "figure"
        width = "\\textwidth" if span == "full" else "\\linewidth"
        body = re.sub(r"(\\includegraphics\[width=)[^\]]*(\][^\n]*" + re.escape(filename) + ")", lambda m: m.group(1) + width + m.group(2),
                      body)
    new = f"\\begin{{{kind}}}{body}\\end{{{kind}}}"
    return tex[: match.start()] + new + tex[match.end():], True


def _two_column(tex):
    return bool(re.search(r"twocolumn|IEEEtran|\[conference\]", tex.split("\\begin{document}")[0]))


def listing(run_dir):
    """Every image figure of the paper, with what can be changed about it."""
    base, work, tex_path = _paths(run_dir)
    figs, specs = work / "figures", base / "figure_specs"
    tex = tex_path.read_text(encoding="utf-8") if tex_path.exists() else ""
    out = []
    for image in sorted(figs.glob("*.png")) if figs.exists() else []:
        spec_file = specs / f"{image.stem}.json"
        spec = json.loads(spec_file.read_text(encoding="utf-8")) if spec_file.exists() else None
        kind = spec.get("kind") if spec else None
        fields = (DIAGRAM_FIELDS if kind == "diagram" else CHART_FIELDS) if spec else {}
        versions = len(list((base / "figure_edits" / image.stem).glob("*.json"))) if (base / "figure_edits" / image.stem).exists() else 0
        out.append({
            "name": image.name, "id": image.stem, "caption": _caption_in(tex, image.name), "kind": kind,
            "used": _env_of(tex, image.name) is not None,
            "spec": {k: spec.get(k, "column" if k == "span" else None) for k in fields} if spec else None,
            "options": {k: list(v) for k, v in fields.items() if not isinstance(v, type)} if spec else {},
            "nodes": [{"id": n["id"], "label": n["label"]} for n in spec.get("nodes", [])] if kind == "diagram" else [],
            "versions": versions, "mtime": image.stat().st_mtime,
        })
    return out


def _snapshot(base, work, tex_path, stem):
    folder = base / "figure_edits" / stem
    folder.mkdir(parents=True, exist_ok=True)
    n = max([int(p.stem) for p in folder.glob("*.json")] + [0]) + 1
    shutil.copy(work / "figures" / f"{stem}.png", folder / f"{n}.png")
    spec = base / "figure_specs" / f"{stem}.json"
    (folder / f"{n}.json").write_text(spec.read_text(encoding="utf-8") if spec.exists() else "null", encoding="utf-8")
    shutil.copy(tex_path, folder / f"{n}.tex")
    return n


def _publish(base, work, tex_path):
    """Compile and make it the paper. Returns an error text or None."""
    pdf, errors = latex.compile_tex(work, tex_path.stem)
    if not pdf:
        return errors or "the paper did not compile"
    shutil.copy(pdf, base / "final_paper.pdf")
    shutil.copy(tex_path, base / "final_paper.tex")
    (base / "latex.zip").unlink(missing_ok=True)
    return None


def apply(run_dir, figure_id, changes=None, caption=None):
    base, work, tex_path = _paths(run_dir)
    if not re.fullmatch(r"[A-Za-z0-9_\-]{1,60}", figure_id or ""):
        raise EditError("That figure name is not valid.")
    image = work / "figures" / f"{figure_id}.png"
    if not image.exists():
        raise EditError("This paper has no such figure.")
    changes = changes or {}
    spec_file = base / "figure_specs" / f"{figure_id}.json"
    spec = json.loads(spec_file.read_text(encoding="utf-8")) if spec_file.exists() else None
    if changes and not spec:
        raise EditError("This figure was supplied by you, so only its caption can be changed.")
    tex = tex_path.read_text(encoding="utf-8")
    new_spec, temp = None, None
    if spec:
        fields = DIAGRAM_FIELDS if spec.get("kind") == "diagram" else CHART_FIELDS
        new_spec = dict(spec)
        for key, value in changes.items():
            if key == "nodes" and spec.get("kind") == "diagram":
                names = {str(n.get("id")): " ".join(str(n.get("label", "")).split())[:44] for n in value if isinstance(n, dict)}
                new_spec["nodes"] = [{**n, "label": names.get(n["id"]) or n["label"]} for n in spec["nodes"]]
            elif key in fields:
                allowed = fields[key]
                if isinstance(allowed, type):
                    new_spec[key] = " ".join(str(value).split())[:60]
                elif value in allowed:
                    new_spec[key] = value
                else:
                    raise EditError(f"'{value}' is not a choice for {key}.")
            else:
                raise EditError(f"{key} cannot be changed for this figure.")
        temp = image.with_name(f"{figure_id}_edit.png")
        try:
            ok, why = visuals.render(new_spec, _notes(base), temp, tex.split("\\begin{document}")[0])
        except Exception as exc:  # noqa: BLE001
            ok, why = False, str(exc)
        if not ok:
            temp.unlink(missing_ok=True)
            raise EditError(f"That does not draw: {why}")
    n = _snapshot(base, work, tex_path, figure_id)
    try:
        if new_spec:
            temp.replace(image)
            spec_file.write_text(json.dumps(new_spec, indent=1), encoding="utf-8")
        span = (new_spec or {}).get("span") if changes.get("span") else None
        new_tex, found = _retex(tex, image.name, caption, span, _two_column(tex))
        if caption is not None and not found:
            raise EditError("This figure is not in the paper's text, so its caption cannot be changed.")
        tex_path.write_text(new_tex, encoding="utf-8")
        problem = _publish(base, work, tex_path)
        if problem:
            raise EditError(f"The paper did not compile after that change: {problem.splitlines()[0]}")
    except Exception:
        _restore(base, work, tex_path, figure_id, n)
        (base / "figure_edits" / figure_id / f"{n}.json").unlink(missing_ok=True)
        raise
    _sync_info(work, image.name, caption)
    return {"version": n}


def _sync_info(work, name, caption):
    info = work / "figures" / "info.json"
    if caption is None or not info.exists():
        return
    items = json.loads(info.read_text(encoding="utf-8"))
    for item in items:
        if item.get("name") == name:
            item["caption"] = caption
    info.write_text(json.dumps(items, indent=1), encoding="utf-8")


def _restore(base, work, tex_path, stem, n):
    folder = base / "figure_edits" / stem
    shutil.copy(folder / f"{n}.png", work / "figures" / f"{stem}.png")
    saved = (folder / f"{n}.json").read_text(encoding="utf-8")
    if saved.strip() != "null":
        (base / "figure_specs" / f"{stem}.json").write_text(saved, encoding="utf-8")
    shutil.copy(folder / f"{n}.tex", tex_path)


def undo(run_dir, figure_id):
    base, work, tex_path = _paths(run_dir)
    folder = base / "figure_edits" / figure_id
    versions = sorted(int(p.stem) for p in folder.glob("*.json")) if folder.exists() else []
    if not versions:
        raise EditError("There is nothing to undo for this figure.")
    n = versions[-1]
    _restore(base, work, tex_path, figure_id, n)
    problem = _publish(base, work, tex_path)
    if problem:
        raise EditError(f"The paper did not compile: {problem.splitlines()[0]}")
    for suffix in ("png", "json", "tex"):
        (folder / f"{n}.{suffix}").unlink(missing_ok=True)
    return {"version": n - 1}
