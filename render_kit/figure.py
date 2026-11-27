"""Titled map figures from a QGIS project, laid out like the collar of a USGS 7.5-minute quadrangle.

    QT_QPA_PLATFORM=offscreen python3 -m render_kit.figure demo/figures.json --out docs/img
    ... --only downtown

A figure is a white collar around a black neatline. Top left: the title and a one-line subtitle. Corners:
the real latitude and longitude of the neatline corners. Bottom, left to right as on a quad: sources and
projection, the scale (kilometers over miles, with the representative fraction) and north arrow, then the
legend.

Two rules keep a figure honest:
  * The subtitle is a template filled from counts taken in the frame at render time ({n_buildings:,} is
    the number of Buildings features in view), and "asserts" bounds those numbers. A figure whose claim
    the data no longer supports fails instead of shipping.
  * The legend lists only the classes that occur in the frame, read through each layer's own renderer.

The manifest (JSON, paths relative to it):

    {"project": "santa_fe.qgz",
     "figures": [{"id": "downtown", "title": "Downtown Santa Fe", "theme": "Streets and parcels",
                  "center": [528000, 519500], "width": 1800,
                  "subtitle": "{n_buildings:,} buildings and {n_parcels:,} parcels in view.",
                  "asserts": {"n_buildings": [500, null]},
                  "legend": ["Roads", "Buildings", "Parcels"],
                  "source": "Roads and buildings (c) OpenStreetMap contributors."}]}

"width" is the neatline's width in the project CRS's units; "extent_layer" frames one layer instead.
"""

import argparse
import json
import sys
from datetime import date
from pathlib import Path

from render_kit import sheets
from render_kit.style import TOKENS

W = 1400            # logical width; images are drawn at 2x
PX = 2
MARGIN = 56
HEAD = 118          # title block above the neatline
FOOT = 196          # collar below the neatline
KM = [0.05, 0.1, 0.2, 0.25, 0.5, 1, 2, 2.5, 5, 10, 20, 25, 50, 100]
MI = [0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 20, 25, 50]


# ---- pure helpers (tested without QGIS) ------------------------------------------------------------------
def dms(value, pos, neg):
    """35.6870 -> 35°41′13″ N. Rounds to the second, carrying into minutes and degrees."""
    hemi = pos if value >= 0 else neg
    total = round(abs(value) * 3600)
    d, rest = divmod(total, 3600)
    m, s = divmod(rest, 60)
    return f"{d}°{m:02d}′{s:02d}″ {hemi}"


def nice(limit, steps):
    """The largest step not over limit (the smallest step if all are)."""
    return max((s for s in steps if s <= limit), default=steps[0])


def slug(name):
    return "".join(c if c.isalnum() else "_" for c in name).strip("_").lower()


def check(asserts, facts):
    """Names of the facts outside their [min, max] bounds (None = open). Unknown names fail too."""
    bad = []
    for k, (lo, hi) in asserts.items():
        v = facts.get(k)
        if v is None or (lo is not None and v < lo) or (hi is not None and v > hi):
            bad.append(k)
    return bad


# ---- QGIS side --------------------------------------------------------------------------------------------
def frame(project, fig, map_w, map_h):
    from qgis.core import QgsRectangle
    from render_kit.render import extent_in
    if "extent_layer" in fig:
        box = extent_in(project.mapLayersByName(fig["extent_layer"])[0], project.crs(), project)
        pad = fig.get("pad", 0.04)
        w = max(box.width(), box.height() * map_w / map_h) * (1 + 2 * pad)
        cx, cy = box.center().x(), box.center().y()
    else:
        w = fig["width"]
        cx, cy = fig["center"]
    h = w * map_h / map_w
    return QgsRectangle(cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)


def facts_and_legend(project, layers, settings, legend_names):
    """Counts of features in view for every drawn layer, and legend rows for the classes that occur."""
    from qgis.core import QgsCoordinateTransform, QgsFeatureRequest, QgsRenderContext
    ext = settings.extent()
    facts = {}
    per_layer = {}
    for layer in layers:
        req = QgsFeatureRequest().setFilterRect(
            QgsCoordinateTransform(settings.destinationCrs(), layer.crs(), project).transformBoundingBox(ext))
        r = layer.renderer().clone()
        ctx = QgsRenderContext.fromMapSettings(settings)
        ctx.setExpressionContext(settings.expressionContext())
        r.startRender(ctx, layer.fields())
        n, keys = 0, set()
        want = layer.name() in legend_names
        for f in layer.getFeatures(req):
            n += 1
            if want:
                keys |= set(r.legendKeysForFeature(f, ctx))
        r.stopRender(ctx)
        facts["n_" + slug(layer.name())] = n
        if not want or n == 0:
            continue
        items = [it for it in layer.renderer().legendSymbolItems() if it.symbol() is not None]
        if layer.renderer().type() == "singleSymbol":
            per_layer[layer.name()] = [(layer.name(), items[0].symbol().clone())]
        else:
            per_layer[layer.name()] = [(it.label(), it.symbol().clone()) for it in items if it.ruleKey() in keys]
    return facts, [row for name in legend_names for row in per_layer.get(name, [])]


def swatch(symbol, w, h):
    from qgis.core import QgsRenderContext, QgsSymbolLayerUtils
    from qgis.PyQt.QtCore import QSize
    ctx = QgsRenderContext()
    ctx.setScaleFactor(96 * PX / 25.4)  # mm to device pixels at 2x, so the swatch matches the map's line weights
    return QgsSymbolLayerUtils.symbolPreviewPixmap(symbol, QSize(int(w * PX), int(h * PX)), 0, ctx)


def build(project, fig, out, source_default=""):
    from qgis.core import QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsPointXY
    from qgis.PyQt.QtCore import QPointF, QRectF, Qt
    from qgis.PyQt.QtGui import QColor, QPen, QPolygonF
    from render_kit.render import map_settings, render, theme_layers

    map_w = W - 2 * MARGIN
    map_h = int(map_w * fig.get("aspect", 0.62))
    H = HEAD + map_h + FOOT
    if fig.get("theme"):
        layers, overrides = theme_layers(project, fig["theme"])
    else:
        layers, overrides = [project.mapLayersByName(n)[0] for n in fig["layers"]], None
    ext = frame(project, fig, map_w, map_h)
    s = map_settings(project, layers, project.crs(), ext, (map_w * PX, map_h * PX),
                     background=TOKENS["paper"], overrides=overrides, dpi=96 * PX)
    mapimg = render(s)

    legend_names = fig.get("legend", [l.name() for l in layers])
    facts, rows = facts_and_legend(project, layers, s, legend_names)
    facts.update(width_km=round(ext.width() / 1000, 1), scale=round(s.scale()))
    bad = check(fig.get("asserts", {}), facts)
    subtitle = fig.get("subtitle", "").format(**facts)

    img = sheets.blank_page(W * PX, H * PX)
    p = sheets.painter(img)
    p.scale(PX, PX)
    f = sheets.font
    sheets.text(p, MARGIN, 26, map_w, 40, fig["title"], f(32, "semibold"))
    sheets.text(p, MARGIN, 66, map_w, 26, subtitle, f(16), "ink_soft")
    top = HEAD
    p.drawImage(QRectF(MARGIN, top, map_w, map_h), mapimg)
    sheets.neatline(p, MARGIN, top, map_w, map_h, 1.6)

    # corner coordinates, NAD83 geographic, as printed on a quad
    geo = QgsCoordinateTransform(project.crs(), QgsCoordinateReferenceSystem("EPSG:4269"), project)
    corners = {"tl": (ext.xMinimum(), ext.yMaximum()), "tr": (ext.xMaximum(), ext.yMaximum()),
               "bl": (ext.xMinimum(), ext.yMinimum()), "br": (ext.xMaximum(), ext.yMinimum())}
    for k, (x, y) in corners.items():
        pt = geo.transform(QgsPointXY(x, y))
        label = f"{dms(pt.y(), 'N', 'S')}   {dms(pt.x(), 'E', 'W')}"
        ty = top - 20 if k[0] == "t" else top + map_h + 3
        align = (Qt.AlignLeft if k[1] == "l" else Qt.AlignRight) | Qt.AlignVCenter
        sheets.text(p, MARGIN, ty, map_w, 17, label, f(11.5), "ink", align)

    fy = top + map_h + 34
    col = map_w / 3
    # left: sources and projection
    src = fig.get("source", source_default)
    proj = f"Projection: {project.crs().description()} ({project.crs().authid()})."
    made = f"Rendered {date.today().isoformat()} with qgis-render-kit."
    sheets.text(p, MARGIN, fy, col - 30, FOOT - 50, "\n".join(x for x in (src, proj, made) if x), f(11.5),
                "ink_soft", Qt.AlignLeft | Qt.AlignTop | Qt.TextWordWrap)

    # center: scale bars and north arrow
    m_per_px = ext.width() / map_w
    cx0 = MARGIN + col + 10
    bar_max = col * 0.62
    for i, (steps, unit_m, name) in enumerate(((KM, 1000, "kilometers"), (MI, 1609.344, "miles"))):
        length = nice(bar_max * m_per_px / unit_m, steps)
        bw = length * unit_m / m_per_px
        by = fy + 10 + i * 44
        p.setPen(QPen(QColor(TOKENS["ink"]), 1))
        for seg in range(4):
            p.setBrush(QColor(TOKENS["ink"] if seg % 2 == 0 else TOKENS["paper"]))
            p.drawRect(QRectF(cx0 + seg * bw / 4, by, bw / 4, 7))
        for frac, val in ((0, "0"), (1, f"{length:g}")):
            sheets.text(p, cx0 + frac * bw - 30, by + 9, 60, 16, val, f(11), "ink", Qt.AlignCenter)
        sheets.text(p, cx0 + bw + 30, by - 4, 100, 16, name, f(11, italic=True), "ink")
    sheets.text(p, cx0, fy + 100, col, 18, f"Scale 1:{s.scale():,.0f}", f(12.5, "semibold"))
    ax, ay = MARGIN + 2 * col - 46, fy + 4  # north arrow: a half-filled point over a staff
    p.setPen(QPen(QColor(TOKENS["ink"]), 1.3))
    p.drawLine(QPointF(ax, ay + 18), QPointF(ax, ay + 78))
    p.setBrush(QColor(TOKENS["ink"]))
    p.drawPolygon(QPolygonF([QPointF(ax, ay), QPointF(ax + 8, ay + 26), QPointF(ax, ay + 20)]))
    p.setBrush(QColor(TOKENS["paper"]))
    p.drawPolygon(QPolygonF([QPointF(ax, ay), QPointF(ax - 8, ay + 26), QPointF(ax, ay + 20)]))
    sheets.text(p, ax - 20, ay + 80, 40, 18, "N", f(13, "semibold"), "ink", Qt.AlignCenter)

    # right: legend, two columns when long
    lx0 = MARGIN + 2 * col + 10
    two = len(rows) > 5
    per_col = max(-(-len(rows) // 2) if two else len(rows), 1)
    row_h = min(26, (FOOT - 50) / per_col)  # shrink rows rather than run off the page
    sub_w = (col - 10) / (2 if two else 1)
    for i, (label, sym) in enumerate(rows):
        x = lx0 + (i // per_col) * sub_w
        y = fy - 4 + (i % per_col) * row_h
        p.drawPixmap(QRectF(x, y + 3, 34, 16), swatch(sym, 34, 16), QRectF(0, 0, 34 * PX, 16 * PX))
        sheets.text(p, x + 44, y, sub_w - 48, 22, label, f(12.5), "ink")
    p.end()

    png = Path(out) / f"{fig['id']}.png"
    png.parent.mkdir(parents=True, exist_ok=True)
    img.save(str(png))
    return png, facts, bad, subtitle


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("manifest")
    ap.add_argument("--out", default="figures")
    ap.add_argument("--only")
    a = ap.parse_args(argv)
    m = json.loads(Path(a.manifest).read_text())
    base = Path(a.manifest).resolve().parent
    from render_kit.render import open_project, qgis_app
    failed = []
    with qgis_app():
        project = open_project(base / m["project"])
        for fig in m["figures"]:
            if a.only and a.only not in fig["id"]:
                continue
            png, facts, bad, subtitle = build(project, fig, a.out, m.get("source", ""))
            print(f"{fig['id']}: {png}  |  {subtitle}")
            if bad:
                failed.append(fig["id"])
                print("  CLAIM NOT SUPPORTED: " + ", ".join(f"{k}={facts.get(k)} not in {fig['asserts'][k]}"
                                                           for k in bad))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
