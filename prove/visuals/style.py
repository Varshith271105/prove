"""Shared look for generated figures: colour-blind safe colours, sizes that match the venue's columns."""
import re

# Okabe-Ito palette: distinguishable with common colour-vision deficiencies and in greyscale print
COLORS = ["#0072B2", "#E69F00", "#009E73", "#CC79A7", "#56B4E9", "#D55E00", "#F0E442", "#7A7A7A"]
PALETTES = {
    "default": COLORS,
    "grayscale": ["#222222", "#6b6b6b", "#9a9a9a", "#c2c2c2", "#444444", "#808080", "#b0b0b0", "#7A7A7A"],
    "warm": ["#B3331D", "#E07B00", "#C9A400", "#8A5A44", "#D9644A", "#E8A33D", "#A63D40", "#7A7A7A"],
    "cool": ["#1F4E9E", "#2B8CBE", "#0B7A75", "#5B5EA6", "#4FA3A5", "#6C8EBF", "#2E5266", "#7A7A7A"],
}


def palette(name):
    return PALETTES.get(name) or COLORS


INK = "#222222"
MUTED = "#666666"


def tint(hex_color, amount=0.82):
    """A light version of a colour, for box fills."""
    r, g, b = (int(hex_color[i:i + 2], 16) for i in (1, 3, 5))
    return "#%02x%02x%02x" % tuple(int(c + (255 - c) * amount) for c in (r, g, b))


def widths(template_tex):
    """(column width, full width) in inches, from the template. Two-column venues get narrow figures."""
    two = bool(re.search(r"twocolumn|IEEEtran|\[conference\]", template_tex or ""))
    return (3.4, 7.0) if two else (5.0, 5.0)


def apply(plt):
    plt.rcParams.update({
        "font.family": "DejaVu Sans", "font.size": 8, "axes.edgecolor": MUTED, "axes.labelcolor": INK,
        "xtick.color": INK, "ytick.color": INK, "text.color": INK, "axes.spines.top": False,
        "axes.spines.right": False, "figure.dpi": 100, "savefig.dpi": 300, "pdf.fonttype": 42,
    })
