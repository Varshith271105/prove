"""Architecture and workflow diagrams drawn from a small JSON description, with no image model.

A model only has to name the boxes and the arrows. The layout, spacing, colours and arrow routing are
computed here, so a weak model cannot produce overlapping or unreadable output. The figure is as wide as
the column it will sit in, and text is never smaller than 6.5 pt at that width.

spec = {"kind": "diagram", "direction": "LR" | "TB",
        "nodes": [{"id": "a", "label": "Outline", "group": "engine"}],
        "edges": [{"from": "a", "to": "b", "label": "optional"}]}
"""
import textwrap
from collections import defaultdict

from . import style

MAX_NODES = 14
MAX_LABEL = 44
MIN_FONT = 6.5


def clean(spec):
    """A safe copy of the spec, or None when there is nothing to draw."""
    nodes, seen = [], set()
    for raw in spec.get("nodes") or []:
        if not isinstance(raw, dict):
            continue
        key, label = str(raw.get("id", "")).strip(), " ".join(str(raw.get("label", "")).split())[:MAX_LABEL]
        if key and label and key not in seen:
            seen.add(key)
            nodes.append({"id": key, "label": label, "group": str(raw.get("group") or "")[:24]})
    nodes = nodes[:MAX_NODES]
    keep = {n["id"] for n in nodes}
    edges = []
    for raw in spec.get("edges") or []:
        if isinstance(raw, dict) and raw.get("from") in keep and raw.get("to") in keep and raw["from"] != raw["to"]:
            edges.append({"from": raw["from"], "to": raw["to"], "label": " ".join(str(raw.get("label") or "").split())[:22]})
    if len(nodes) < 2 or not edges:
        return None
    direction = "TB" if str(spec.get("direction", "LR")).upper() == "TB" else "LR"
    return {"nodes": nodes, "edges": edges, "direction": direction, "palette": spec.get("palette")}


def layers_of(nodes, edges):
    """Longest-path layering. Edges that point back to an earlier node are drawn dashed, not used for layering."""
    out = defaultdict(list)
    for e in edges:
        out[e["from"]].append(e["to"])
    state, back = {}, set()

    def visit(n):
        state[n] = 1
        for m in out[n]:
            if state.get(m) == 1:
                back.add((n, m))
            elif m not in state:
                visit(m)
        state[n] = 2

    incoming = {e["to"] for e in edges}
    for n in [n["id"] for n in nodes if n["id"] not in incoming] + [n["id"] for n in nodes]:
        if n not in state:
            visit(n)
    depth = {n["id"]: 0 for n in nodes}
    for _ in range(len(nodes)):
        for e in edges:
            if (e["from"], e["to"]) not in back and depth[e["to"]] < depth[e["from"]] + 1:
                depth[e["to"]] = depth[e["from"]] + 1
    return depth, back


def layout(nodes, edges, depth, back, horizontal, fs, wrap):
    """Box sizes and centres in inches, and the bounding box. Boxes never overlap by construction."""
    n_layers = max(depth.values()) + 1
    char_w, line_h = fs * 0.62 / 72, fs * 1.55 / 72
    boxes = {}
    for n in nodes:
        lines = textwrap.wrap(n["label"], wrap, break_long_words=False) or [n["label"]]
        boxes[n["id"]] = {"text": "\n".join(lines), "w": max(len(l) for l in lines) * char_w + 0.2,
                          "h": len(lines) * line_h + 0.14, "layer": depth[n["id"]], "group": n["group"]}
    by_layer = defaultdict(list)
    for key, b in boxes.items():
        by_layer[b["layer"]].append(key)
    # order inside a layer by the average position of the nodes that feed it, to cut crossings
    order = {key: i for layer in by_layer.values() for i, key in enumerate(layer)}
    for _ in range(2):
        for layer in range(1, n_layers):
            feed = defaultdict(list)
            for e in edges:
                if depth[e["to"]] == layer and (e["from"], e["to"]) not in back:
                    feed[e["to"]].append(order[e["from"]])
            by_layer[layer].sort(key=lambda k: sum(feed[k]) / len(feed[k]) if feed[k] else order[k])
            for i, key in enumerate(by_layer[layer]):
                order[key] = i
    longest_label = max((len(e["label"]) for e in edges), default=0)
    gap_layer = max(0.5, longest_label * 6.5 * 0.6 / 72 + 0.12) if horizontal else 0.4
    gap_item = 0.2 if horizontal else 0.26
    along = [max(boxes[k]["w"] if horizontal else boxes[k]["h"] for k in by_layer[l]) for l in range(n_layers)]
    start = [sum(along[:l]) + gap_layer * l for l in range(n_layers)]
    for l in range(n_layers):
        sizes = [boxes[k]["h"] if horizontal else boxes[k]["w"] for k in by_layer[l]]
        cursor = -(sum(sizes) + gap_item * (len(sizes) - 1)) / 2
        for key, size in zip(by_layer[l], sizes):
            across = cursor + size / 2
            cursor += size + gap_item
            b = boxes[key]
            b["cx"] = start[l] + along[l] / 2 if horizontal else across
            b["cy"] = -across if horizontal else -(start[l] + along[l] / 2)
    xs = [b["cx"] + s * b["w"] / 2 for b in boxes.values() for s in (-1, 1)]
    ys = [b["cy"] + s * b["h"] / 2 for b in boxes.values() for s in (-1, 1)]
    return boxes, (min(xs), max(xs), min(ys), max(ys))


def render(spec, out_png, width_in):
    """Draw the diagram. Returns (ok, message)."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import FancyArrowPatch, FancyBboxPatch, Patch

    spec = clean(spec)
    if not spec:
        return False, "the diagram needs at least two boxes and one arrow between them"
    nodes, edges = spec["nodes"], spec["edges"]
    depth, back = layers_of(nodes, edges)
    want_horizontal = spec["direction"] == "LR"
    # try the asked direction at full size, then smaller text, then the other direction
    tries = [(h, fs, wrap) for h in ([True, False] if want_horizontal else [False, True])
             for fs, wrap in ((8, 16 if h else 26), (7.5, 13 if h else 24), (7, 11 if h else 22), (MIN_FONT, 9 if h else 20))]
    margin = 0.08
    chosen = None
    for horizontal, fs, wrap in tries:
        boxes, (x0, x1, y0, y1) = layout(nodes, edges, depth, back, horizontal, fs, wrap)
        if x1 - x0 + 2 * margin <= width_in:
            chosen = (horizontal, fs, boxes, (x0, x1, y0, y1))
            break
    if not chosen:
        return False, "the diagram is too wide for the column even at the smallest text size"
    _, fs, boxes, (x0, x1, y0, y1) = chosen
    groups = [g for g in dict.fromkeys(b["group"] for b in boxes.values()) if g]
    colors = style.palette(spec["palette"])
    colour = {g: colors[i % 7] for i, g in enumerate(groups)}
    colour[""] = colors[7]

    legend_h = 0.22 if groups else 0
    curved = [e for e in edges if (e["from"], e["to"]) in back or abs(boxes[e["from"]]["layer"] - boxes[e["to"]]["layer"]) > 1]
    if curved:  # room for the bulge of curved arrows
        y0, y1 = y0 - 0.5, y1 + 0.5
    height = (y1 - y0) + 2 * margin + legend_h
    centre = (x0 + x1) / 2
    style.apply(plt)
    fig = plt.figure(figsize=(width_in, height))
    ax = fig.add_axes((0, 0, 1, 1))
    ax.set_xlim(centre - width_in / 2, centre + width_in / 2)  # one data unit is one inch, so text fits its box
    ax.set_ylim(y0 - margin - legend_h, y1 + margin)
    ax.axis("off")

    patches = {}
    for key, b in boxes.items():
        patch = FancyBboxPatch((b["cx"] - b["w"] / 2, b["cy"] - b["h"] / 2), b["w"], b["h"],
                               boxstyle="round,pad=0,rounding_size=0.06", linewidth=1.0,
                               edgecolor=colour[b["group"]], facecolor=style.tint(colour[b["group"]]), zorder=2)
        ax.add_patch(patch)
        patches[key] = patch
        ax.text(b["cx"], b["cy"], b["text"], ha="center", va="center", fontsize=fs, color=style.INK, zorder=3,
                linespacing=1.25)
    for e in edges:
        a, b = boxes[e["from"]], boxes[e["to"]]
        is_back = (e["from"], e["to"]) in back
        skips = abs(a["layer"] - b["layer"]) > 1
        length = max(((a["cx"] - b["cx"]) ** 2 + (a["cy"] - b["cy"]) ** 2) ** 0.5, 0.1)
        rad = (0.35 if is_back else 0.3 if skips else 0.0)
        rad = min(rad, 0.9 / length)  # a long arrow bulges at most about half an inch, so it stays inside the figure
        ax.add_patch(FancyArrowPatch(
            (a["cx"], a["cy"]), (b["cx"], b["cy"]), patchA=patches[e["from"]], patchB=patches[e["to"]],
            arrowstyle="-|>", mutation_scale=8, linewidth=1.0, color=style.MUTED, linestyle="--" if is_back else "-",
            connectionstyle=f"arc3,rad={rad}", shrinkA=0.5, shrinkB=0.5, zorder=1))
        if e["label"]:
            dx, dy = b["cx"] - a["cx"], b["cy"] - a["cy"]  # a curved arrow bulges by half of rad times its length
            ax.text((a["cx"] + b["cx"]) / 2 + 0.5 * rad * dy, (a["cy"] + b["cy"]) / 2 - 0.5 * rad * dx, e["label"], ha="center", va="center", fontsize=6.5,
                    color=style.MUTED, zorder=4, bbox={"fc": "white", "ec": "none", "pad": 0.8})
    if groups:
        ax.legend(handles=[Patch(fc=style.tint(colour[g]), ec=colour[g], label=g) for g in groups], loc="lower center",
                  ncol=min(len(groups), 4), fontsize=6.5, frameon=False, bbox_to_anchor=(0.5, 0.0))
    fig.savefig(out_png, facecolor="white")
    plt.close(fig)
    return True, ""
