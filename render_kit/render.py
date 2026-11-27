"""Headless rendering of a QGIS project: a group, a list of layers, or a map theme, to a PNG.

    QT_QPA_PLATFORM=offscreen python3 -m render_kit.render demo/santa_fe.qgz --list
    QT_QPA_PLATFORM=offscreen python3 -m render_kit.render demo/santa_fe.qgz --theme "Base map" --out map.png
    ... --group "Land"                       a group; use "Parent/Child" when a group name repeats
    ... --layers Roads Buildings              named layers, first on top
    ... --center 520000,4170000 --radius 800  a square around a point, in the project CRS's units
    ... --bbox xmin,ymin,xmax,ymax            exact extent

Two things a script must do that the QGIS desktop canvas does for you:

  * Attach an expression context. A bare QgsMapSettings has none, so any symbol or label whose size,
    color or visibility is data-defined on @map_scale or @map_extent silently evaluates to nothing and
    the layer draws blank. map_settings() below always builds one.
  * Reproject extents before combining them. Layers in one project can sit in different CRSs; adding
    raw extents across CRSs gives a box spanning half a continent.
"""

import argparse
import sys
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def qgis_app():
    """Start a headless QGIS application for the length of the block."""
    from qgis.core import QgsApplication
    app = QgsApplication([], False)
    app.initQgis()
    from render_kit.style import load_fonts
    load_fonts()  # labels name Public Sans; without it Qt quietly substitutes another face
    try:
        yield app
    finally:
        app.exitQgis()


def open_project(path):
    from qgis.core import QgsProject
    project = QgsProject.instance()
    if not project.read(str(path)):
        raise SystemExit(f"ABORT: QGIS could not open {path}")
    return project


def is_group(node):
    return hasattr(node, "children") and not hasattr(node, "layer")


def group_layers(group):
    """Every layer under a group, recursively, in panel order (first = drawn on top)."""
    out = []
    for child in group.children():
        if hasattr(child, "layer") and child.layer() is not None:
            out.append(child.layer())
        elif is_group(child):
            out.extend(group_layers(child))
    return out


def find_group(root, path):
    """Resolve "Parent/Child". Each segment is looked for among the previous one's children first, then
    anywhere below it, so a bare name still works when it is unique."""
    node = root
    for seg in [s for s in path.split("/") if s]:
        direct = next((g for g in node.children() if is_group(g) and g.name() == seg), None)
        node = direct or _find_below(node, seg)
        if node is None:
            return None
    return node


def _find_below(node, name):
    for g in node.children():
        if is_group(g):
            if g.name() == name:
                return g
            hit = _find_below(g, name)
            if hit:
                return hit
    return None


def theme_layers(project, theme):
    """A map theme's visible layers in drawing order, plus its style overrides."""
    tc = project.mapThemeCollection()
    if not tc.hasMapTheme(theme):
        raise SystemExit(f"ABORT: no map theme '{theme}' (have {tc.mapThemes()})")
    visible = {l.id() for l in tc.mapThemeVisibleLayers(theme)}
    order = [l for l in project.layerTreeRoot().layerOrder() if l.id() in visible]
    return order, tc.mapThemeStyleOverrides(theme)


def list_tree(node, depth=0):
    for child in node.children():
        kind = "group" if is_group(child) else "layer"
        print("  " * depth + f"{'+' if kind == 'group' else '-'} {child.name()}  [{kind}]")
        if kind == "group":
            list_tree(child, depth + 1)


def extent_in(layer, crs, project):
    from qgis.core import QgsCoordinateTransform
    ext = layer.extent()
    if layer.crs() != crs:
        ext = QgsCoordinateTransform(layer.crs(), crs, project).transformBoundingBox(ext)
    return ext


def fit(rect, width, height, pad=0.0):
    """Grow rect (padded by a fraction) to the output's aspect ratio, so nothing is cropped or stretched."""
    from qgis.core import QgsRectangle
    w, h = rect.width() * (1 + 2 * pad), rect.height() * (1 + 2 * pad)
    aspect = width / height
    if w / max(h, 1e-9) < aspect:
        w = h * aspect
    else:
        h = w / aspect
    c = rect.center()
    return QgsRectangle(c.x() - w / 2, c.y() - h / 2, c.x() + w / 2, c.y() + h / 2)


def map_settings(project, layers, crs, extent, size, background="#ffffff", overrides=None, dpi=96):
    """QgsMapSettings with the expression context a script has to add itself (see module docstring)."""
    from qgis.core import QgsExpressionContext, QgsExpressionContextUtils, QgsMapSettings
    from qgis.PyQt.QtCore import QSize
    from qgis.PyQt.QtGui import QColor
    s = QgsMapSettings()
    s.setLayers(layers)
    if overrides:
        s.setLayerStyleOverrides(overrides)
    s.setDestinationCrs(crs)
    s.setBackgroundColor(QColor(background))
    s.setOutputSize(QSize(*size))
    s.setOutputDpi(dpi)  # symbols are sized in mm, so a 2x image needs 2x dpi to keep the same scale
    s.setExtent(extent)
    s.setLabelingEngineSettings(project.labelingEngineSettings())  # e.g. no labels cut off at the frame edge
    s.setFlag(s.Antialiasing, True)
    ctx = QgsExpressionContext()
    ctx.appendScope(QgsExpressionContextUtils.globalScope())
    ctx.appendScope(QgsExpressionContextUtils.projectScope(project))
    ctx.appendScope(QgsExpressionContextUtils.mapSettingsScope(s))
    s.setExpressionContext(ctx)
    return s


def render(settings):
    """Draw one QgsMapSettings and return the QImage."""
    from qgis.core import QgsMapRendererParallelJob
    job = QgsMapRendererParallelJob(settings)
    job.start()
    job.waitForFinished()
    return job.renderedImage()


def square(center, radius):
    from qgis.core import QgsRectangle
    x, y = center
    return QgsRectangle(x - radius, y - radius, x + radius, y + radius)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("qgz")
    ap.add_argument("--out")
    pick = ap.add_mutually_exclusive_group()
    pick.add_argument("--theme")
    pick.add_argument("--group")
    pick.add_argument("--layers", nargs="+")
    ap.add_argument("--extent-layer", help="frame this one layer instead of everything drawn")
    ap.add_argument("--center", help="X,Y in the project CRS")
    ap.add_argument("--radius", type=float, default=1000.0, help="half-width around --center, in CRS units")
    ap.add_argument("--bbox", help="xmin,ymin,xmax,ymax in the project CRS")
    ap.add_argument("--pad", type=float, default=0.05)
    ap.add_argument("--size", default="1600x1200")
    ap.add_argument("--list", action="store_true", help="print the layer tree and exit")
    a = ap.parse_args(argv)

    with qgis_app():
        project = open_project(a.qgz)
        if a.list:
            list_tree(project.layerTreeRoot())
            return 0
        if not a.out:
            ap.error("--out is required unless --list is given")
        overrides = None
        if a.theme:
            layers, overrides = theme_layers(project, a.theme)
        elif a.group:
            g = find_group(project.layerTreeRoot(), a.group)
            if g is None:
                raise SystemExit(f"ABORT: no group '{a.group}' (try --list)")
            layers = group_layers(g)
        elif a.layers:
            missing = [n for n in a.layers if not project.mapLayersByName(n)]
            if missing:
                raise SystemExit(f"ABORT: no layer(s) {missing} (try --list)")
            layers = [project.mapLayersByName(n)[0] for n in a.layers]
        else:
            layers = [l for l in project.layerTreeRoot().layerOrder()
                      if project.layerTreeRoot().findLayer(l.id()).isVisible()]
        if not layers:
            raise SystemExit("ABORT: nothing to draw")

        crs = project.crs()
        w, h = (int(v) for v in a.size.lower().split("x"))
        if a.bbox:
            from qgis.core import QgsRectangle
            extent = fit(QgsRectangle(*(float(v) for v in a.bbox.split(","))), w, h)
        elif a.center:
            extent = fit(square([float(v) for v in a.center.split(",")], a.radius), w, h)
        else:
            from qgis.core import QgsRectangle
            frame = [project.mapLayersByName(a.extent_layer)[0]] if a.extent_layer else layers
            box = QgsRectangle(extent_in(frame[0], crs, project))
            for l in frame[1:]:
                box.combineExtentWith(extent_in(l, crs, project))
            extent = fit(box, w, h, a.pad)

        s = map_settings(project, layers, crs, extent, (w, h), overrides=overrides)
        img = render(s)
        out = Path(a.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        if not img.save(str(out)):
            raise SystemExit(f"ABORT: could not write {out}")
        print(f"{len(layers)} layer(s), 1:{s.scale():,.0f} -> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
