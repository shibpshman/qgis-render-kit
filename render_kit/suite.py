"""Render regression suite for a QGIS project: smoke-render every layer, draw named views, compare to baselines.

    QT_QPA_PLATFORM=offscreen python3 -m render_kit.suite demo/suite.json
    ... --bless          after reading the run, make it the new baseline
    ... --only plaza     run the views whose name contains "plaza" (smoke still runs)

The manifest (JSON, paths relative to it):

    {"project": "santa_fe.qgz", "size": [1200, 900], "tolerance": 0.005,
     "views": [{"name": "plaza", "theme": "Streets and parcels", "center": [528000, 519500], "radius": 350},
               {"name": "county", "theme": "Region", "extent_layer": "County line"}],
     "smoke": {"skip": [], "scale": {"Parcels": 4000}}}

Smoke: each vector layer is drawn alone at a feature its renderer really draws, at a scale inside the
layer's visibility range, and fails if nothing reaches the page. That is the check that catches a layer
that silently draws nothing: wrong CRS, a broken rule filter, a scale range nobody can reach.

Views: each view is compared with its baseline image. A view fails when more than `tolerance` of its pixels
changed; the run then holds a diff strip (baseline, this run, change in purple) for each one.

Output: <manifest dir>/runs/<timestamp>/ with smoke/, views/, changed/, contact_sheet.png and report.txt.
Baselines live in <manifest dir>/baseline/. Exit code 1 on any blank layer, error or change over tolerance.
"""

import argparse
import json
import shutil
import sys
from datetime import datetime
from pathlib import Path

from render_kit import sheets

POINT_SCALE, LINE_SCALE, POLY_SCALE = 8000, 15000, 20000
SAMPLE = 400  # features tried per layer when looking for one the renderer really draws


def load(manifest):
    m = json.loads(Path(manifest).read_text())
    m["_dir"] = Path(manifest).resolve().parent
    for v in m.get("views", []):
        if not v.get("name"):
            raise SystemExit("ABORT: every view needs a name")
    return m


def smoke_scale(layer, override=None):
    """A scale denominator inside the layer's own visibility range."""
    from qgis.core import QgsWkbTypes
    if override:
        return float(override)
    gt = layer.geometryType()
    s = {QgsWkbTypes.PointGeometry: POINT_SCALE, QgsWkbTypes.LineGeometry: LINE_SCALE}.get(gt, POLY_SCALE)
    if layer.hasScaleBasedVisibility():
        if layer.minimumScale() > 0:  # most zoomed-out denominator the layer still draws at
            s = min(s, layer.minimumScale() * 0.5)
        if layer.maximumScale() > 0:
            s = max(s, layer.maximumScale() * 2)
    return s


def drawn_feature(project, layer, crs, scale, size):
    """The first feature (of SAMPLE) the layer's renderer draws at this scale, as a point in crs."""
    from qgis.core import QgsCoordinateTransform, QgsFeatureRequest, QgsRenderContext, QgsWkbTypes
    from render_kit.render import map_settings, square
    xf = QgsCoordinateTransform(layer.crs(), crs, project)
    probe = map_settings(project, [layer], crs, square((0, 0), scale * size[0] * 0.0254 / 96 / 2), size)
    ctx = QgsRenderContext.fromMapSettings(probe)
    ctx.setExpressionContext(probe.expressionContext())
    r = layer.renderer().clone()
    r.startRender(ctx, layer.fields())
    try:
        for f in layer.getFeatures(QgsFeatureRequest().setLimit(SAMPLE)):
            g = f.geometry()
            if g is None or g.isEmpty() or not r.willRenderFeature(f, ctx):
                continue
            if g.type() == QgsWkbTypes.PolygonGeometry:  # its outline: an outline-only style draws nothing inside
                g = g.convertToType(QgsWkbTypes.LineGeometry, True)
            pt = g.interpolate(g.length() / 2) if g.type() == QgsWkbTypes.LineGeometry else g
            return xf.transform(pt.asPoint())
    finally:
        r.stopRender(ctx)
    return None


def radius_for(scale, width_px):
    """Half-width in meters of a frame width_px wide at 96 dpi and the given scale."""
    return scale * width_px * 0.0254 / 96 / 2


def run(manifest, only=None, out=None):
    from qgis.core import QgsVectorLayer
    from render_kit.render import extent_in, fit, map_settings, open_project, render, square, theme_layers
    m = load(manifest)
    project = open_project(m["_dir"] / m["project"])
    crs = project.crs()
    size = tuple(m.get("size", (1200, 900)))
    tol = m.get("tolerance", 0.005)
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    out = Path(out) if out else m["_dir"] / "runs" / stamp
    for sub in ("smoke", "views"):
        (out / sub).mkdir(parents=True, exist_ok=True)
    base = m["_dir"] / "baseline"
    results, tiles = [], []
    smoke = m.get("smoke", {})

    for layer in project.layerTreeRoot().layerOrder():
        if not isinstance(layer, QgsVectorLayer) or layer.name() in smoke.get("skip", []):
            continue
        if not layer.isValid():
            results.append(("ERROR", f"smoke/{layer.name()}", "layer failed to load"))
            continue
        scale = smoke_scale(layer, smoke.get("scale", {}).get(layer.name()))
        pt = drawn_feature(project, layer, crs, scale, size)
        if pt is None:
            results.append(("BLANK", f"smoke/{layer.name()}", f"no feature drawn at 1:{scale:,.0f}"))
            tiles.append((sheets.blank_page(*size), layer.name(), "no feature", False))
            continue
        img = render(map_settings(project, [layer], crs, fit(square((pt.x(), pt.y()), radius_for(scale, size[0])),
                                                             *size), size))
        img.save(str(out / "smoke" / f"{slug(layer.name())}.png"))
        ink = sheets.inked(sheets.to_array(img))
        ok = ink > 20
        results.append(("ok" if ok else "BLANK", f"smoke/{layer.name()}", f"1:{scale:,.0f}, {ink:,} inked pixels"))
        tiles.append((img, layer.name(), "drawn" if ok else "blank", ok))

    for v in m.get("views", []):
        if only and only not in v["name"]:
            continue
        overrides = None
        if v.get("theme"):
            layers, overrides = theme_layers(project, v["theme"])
        else:
            layers = [project.mapLayersByName(n)[0] for n in v["layers"]]
        if "center" in v:
            extent = fit(square(v["center"], v["radius"]), *size)
        else:
            extent = fit(extent_in(project.mapLayersByName(v["extent_layer"])[0], crs, project), *size, 0.04)
        img = render(map_settings(project, layers, crs, extent, size, overrides=overrides))
        png = out / "views" / f"{v['name']}.png"
        img.save(str(png))
        status, note = "NEW", "no baseline yet"
        bpng = base / "views" / png.name
        if bpng.exists():
            from qgis.PyQt.QtGui import QImage
            b = QImage(str(bpng))
            frac = sheets.changed_fraction(sheets.to_array(b), sheets.to_array(img))
            vt = v.get("tolerance", tol)
            status = "CHANGED" if frac > vt else "ok"
            note = f"{100 * frac:.2f}% of pixels changed (tolerance {100 * vt:.2f}%)"
            if status == "CHANGED":
                (out / "changed").mkdir(exist_ok=True)
                sheets.diff_strip(b, img, out / "changed" / png.name,
                                  f"View \u201c{v['name']}\u201d changed since its baseline", frac, vt)
        results.append((status, f"views/{v['name']}", note))

    if tiles:
        sheets.contact_sheet(tiles, out / "contact_sheet.png",
                             f"Every layer drawn alone: {Path(m['project']).name}")
    lines = [f"{s:8} {name}  ({note})" for s, name, note in results]
    bad = sum(1 for s, _, _ in results if s in ("BLANK", "ERROR", "CHANGED"))
    lines.append(f"\n{len(results)} checks, {bad} failing. Output: {out}")
    (out / "report.txt").write_text("\n".join(lines) + "\n")
    return out, results, bad


def bless(run_dir, baseline):
    """Make a run's images the baseline. Only the images: the report and sheets stay with the run."""
    for sub in ("smoke", "views"):
        if (baseline / sub).exists():
            shutil.rmtree(baseline / sub)
        shutil.copytree(run_dir / sub, baseline / sub)


def slug(name):
    return "".join(c if c.isalnum() else "_" for c in name).strip("_").lower()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("manifest")
    ap.add_argument("--only")
    ap.add_argument("--out", help="run folder (default: runs/<timestamp> next to the manifest)")
    ap.add_argument("--bless", action="store_true", help="make this run the baseline")
    a = ap.parse_args(argv)
    from render_kit.render import qgis_app
    with qgis_app():
        out, results, bad = run(a.manifest, a.only, a.out)
    print((out / "report.txt").read_text(), end="")
    if a.bless:
        bless(out, Path(a.manifest).resolve().parent / "baseline")
        print("blessed: this run is now the baseline")
        return 0
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
