"""Bar and line charts of numbers the author actually gave.

Every plotted value must appear in the author's notes. A model that "fills in" a missing result is
rejected here, so a chart can never carry an invented number.

spec = {"kind": "bar" | "hbar" | "line", "x_label": "", "y_label": "", "log": false,
        "categories": ["A", "B"], "series": [{"name": "S", "values": [1, 2]}]}
"""
import re
import textwrap

from . import style

MAX_CATEGORIES = 8
MAX_SERIES = 4


def norm(number):
    """'13,214' -> '13214', '0.50' -> '0.5': one spelling for comparing."""
    text = str(number).replace(",", "").strip()
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


def numbers_in(text):
    return {norm(n) for n in re.findall(r"\d[\d,]*\.?\d*", text)}


def clean(spec, notes):
    """(safe spec, None) or (None, reason)."""
    categories = [str(c)[:28] for c in (spec.get("categories") or [])][:MAX_CATEGORIES]
    series = []
    for raw in (spec.get("series") or [])[:MAX_SERIES]:
        values = list(raw.get("values") or [])[: len(categories)]
        values += [None] * (len(categories) - len(values))
        series.append({"name": str(raw.get("name", ""))[:28], "values": values})
    if len(categories) < 2 or not series:
        return None, "a chart needs at least two categories and one series"
    known, ungrounded = numbers_in(notes), []
    for s in series:
        for v in s["values"]:
            if v is None:
                continue
            if not isinstance(v, (int, float)) or isinstance(v, bool):
                return None, f"value {v!r} is not a number"
            if v != 0 and norm(v) not in known:  # zero means "none", it is not a measurement
                ungrounded.append(v)
    if ungrounded:
        return None, f"values not found in the notes: {ungrounded[:5]}"
    if all(v is None for s in series for v in s["values"]):
        return None, "no values"
    kind = spec.get("kind") if spec.get("kind") in ("bar", "hbar", "line") else "bar"
    return {"kind": kind, "categories": categories, "series": series, "log": bool(spec.get("log")), "palette": spec.get("palette"),
            "x_label": str(spec.get("x_label", ""))[:48], "y_label": str(spec.get("y_label", ""))[:48]}, None


def label(value):
    if isinstance(value, float) and not value.is_integer():
        return f"{value:g}"
    return f"{int(value):,}"


def render(spec, notes, out_png, width_in):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    spec, reason = clean(spec, notes)
    if not spec:
        return False, reason
    style.apply(plt)
    colors = style.palette(spec["palette"])
    cats, series = spec["categories"], spec["series"]
    if spec["kind"] != "hbar":
        cats = [textwrap.fill(c, 12) for c in cats]
    fig, ax = plt.subplots(figsize=(width_in, width_in * 0.62))
    n = len(series)
    positions = range(len(cats))
    if spec["kind"] == "line":
        for i, s in enumerate(series):
            pts = [(x, v) for x, v in zip(positions, s["values"]) if v is not None]
            ax.plot(*zip(*pts), marker="o", ms=3.5, lw=1.4, color=colors[i], label=s["name"])
            for x, v in pts:
                ax.annotate(label(v), (x, v), textcoords="offset points", xytext=(0, 5), ha="center", fontsize=6.5)
        ax.set_xticks(list(positions), cats)
    else:
        total = 0.78
        bar = total / n
        for i, s in enumerate(series):
            offset = (i - (n - 1) / 2) * bar
            xs = [p + offset for p, v in zip(positions, s["values"]) if v is not None]
            vals = [v for v in s["values"] if v is not None]
            if spec["kind"] == "hbar":
                shapes = ax.barh(xs, vals, height=bar * 0.92, color=colors[i], label=s["name"])
            else:
                shapes = ax.bar(xs, vals, width=bar * 0.92, color=colors[i], label=s["name"])
            ax.bar_label(shapes, labels=[label(v) for v in vals], fontsize=6.5, padding=2)
        if spec["kind"] == "hbar":
            ax.set_yticks(list(positions), cats)
            ax.invert_yaxis()
        else:
            ax.set_xticks(list(positions), cats)
    value_axis = ax.set_xlabel if spec["kind"] == "hbar" else ax.set_ylabel
    other_axis = ax.set_ylabel if spec["kind"] == "hbar" else ax.set_xlabel
    value_axis(spec["y_label"])
    other_axis(spec["x_label"])
    if spec["log"]:
        (ax.set_xscale if spec["kind"] == "hbar" else ax.set_yscale)("log")
    ax.margins(y=0.14) if spec["kind"] != "hbar" else ax.margins(x=0.14)
    ax.grid(axis="x" if spec["kind"] == "hbar" else "y", color="#dddddd", lw=0.6)
    ax.set_axisbelow(True)
    if n > 1:
        ax.legend(fontsize=6.5, frameon=False, loc="lower center", bbox_to_anchor=(0.5, 1.0), ncol=n)
    fig.savefig(out_png, bbox_inches="tight", pad_inches=0.03, facecolor="white")
    plt.close(fig)
    return True, ""
