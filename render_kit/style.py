"""Design tokens for every picture the kit draws: map symbols, figure collars, contact sheets, diff strips.

The look follows the collar of a USGS 7.5-minute topographic quadrangle: white paper, a black neatline,
red for major roads, a green woodland tint, blue water with italic labels, a pink tint for built-up
places, and purple for whatever changed since the last edition (the survey's photorevision overprint).
Scripts read colors from here instead of typing hex values, so a figure and its legend cannot drift.
"""

from pathlib import Path

TOKENS = {
    "paper": "#ffffff",       # map ground and collar
    "ink": "#000000",         # neatline, text, local streets
    "ink_soft": "#5c5c5c",    # secondary text: sources, tile captions
    "road_red": "#d7261e",    # motorway, trunk and primary roads; the "blank" verdict
    "woodland": "#cde5be",    # parks, forests, protected land
    "water": "#8fc6e8",       # lakes and reservoirs
    "water_ink": "#1f6fae",   # streams and water labels
    "urban": "#f4cfcb",       # Census places (built-up tint)
    "parcel": "#aeb3b8",      # parcel hairlines
    "revision": "#a23bd6",    # changed pixels in a regression diff
}

FONT_FAMILY = "Public Sans"
FONT_DIR = Path(__file__).with_name("fonts")

# Text that sits on paper must stay readable: (foreground, background, minimum contrast ratio).
TEXT_PAIRS = [
    ("ink", "paper", 7.0),
    ("ink_soft", "paper", 4.5),
    ("road_red", "paper", 4.5),
    ("water_ink", "paper", 4.5),
    ("revision", "paper", 4.5),
    ("ink", "urban", 4.5),
    ("ink", "woodland", 4.5),
]


def rgb(hexcolor):
    c = hexcolor.lstrip("#")
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


def luminance(hexcolor):
    """WCAG relative luminance."""
    def lin(v):
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = (lin(v) for v in rgb(hexcolor))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b):
    """WCAG contrast ratio between two hex colors, 1 to 21."""
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def mix(hexcolor, target, t):
    """Blend toward white (target=255) or black (target=0) by t in 0..1."""
    return "#%02x%02x%02x" % tuple(round(v + (target - v) * t) for v in rgb(hexcolor))


def check_tokens():
    """Every text pair in TEXT_PAIRS as (pair, ratio, minimum, ok)."""
    return [((f, b), contrast(TOKENS[f], TOKENS[b]), m, contrast(TOKENS[f], TOKENS[b]) >= m)
            for f, b, m in TEXT_PAIRS]


def load_fonts():
    """Register the bundled Public Sans with Qt (needs a running QGIS/Qt application). Returns the family."""
    from qgis.PyQt.QtGui import QFontDatabase
    for ttf in sorted(FONT_DIR.glob("*.ttf")):
        QFontDatabase.addApplicationFont(str(ttf))
    return FONT_FAMILY


if __name__ == "__main__":
    bad = 0
    for (f, b), ratio, minimum, ok in check_tokens():
        bad += not ok
        print(f"{'ok  ' if ok else 'FAIL'} {f} on {b}: {ratio:.2f} (minimum {minimum})")
    raise SystemExit(1 if bad else 0)
