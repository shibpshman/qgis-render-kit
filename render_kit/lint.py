"""Lint a QGIS project file: find the defects a machine can catch before anyone opens it.

    QT_QPA_PLATFORM=offscreen python3 -m render_kit.lint project.qgz
    ... --crs EPSG:32113       the CRS the project and its layers are expected to use
    ... --scales 2000 20000    review scales; a label hidden at all of them is reported
    ... --all                  every finding, not three per rule
    ... --json                 machine-readable

Exit code 1 when any ERROR is found. Each rule is a defect that renders wrong (or not at all) with no
warning in QGIS itself:

  ERROR
    R1  layer fails to load, or a spatial layer has no valid CRS
    R2  layer tree, layer order or a map theme names a layer id that is not in the project (dangling node)
    R3  a join points at a layer that is not in the project
    R4  an expression does not parse (renderer rules, class attribute, labels, map tip [% %] blocks)
    R5  a layer's data cannot be where its CRS says: outside that CRS's area of use, or not a valid
        coordinate at all (typical of a layer copied from elsewhere that kept the old CRS: it draws nothing)
  WARN
    R6  an expression names a field the layer does not have (QGIS reads it as NULL, so the map is
        silently wrong)
    R7  absolute path to a local file (breaks on any other machine), or a datasource subset filter
        (some packaging tools drop it, and the layer then draws unfiltered)
    R8  a label's scale range excludes every review scale given with --scales, so it never shows
    R9  project CRS differs from --crs, or a spatial layer's CRS has no authority code
  INFO
    R10 a checked layer sits under an unchecked group (it will not draw; often deliberate)
    R11 a single-symbol layer with more than 1,000 features and no scale limit (check it is not clutter
        when zoomed out)

A clean lint is necessary, not sufficient: look at the renders too (render_kit.suite).
"""

import argparse
import json
import re
import sys
import zipfile
from collections import defaultdict
from pathlib import Path
from xml.etree import ElementTree as ET

SEVERITY = {"R1": "ERROR", "R2": "ERROR", "R3": "ERROR", "R4": "ERROR", "R5": "ERROR",
            "R6": "WARN", "R7": "WARN", "R8": "WARN", "R9": "WARN", "R10": "INFO", "R11": "INFO"}
ORDER = {"ERROR": 0, "WARN": 1, "INFO": 2}
DENSE = 1000


class Lint:
    def __init__(self):
        self.findings = []  # (severity, rule, layer, message)
        self._unknown = defaultdict(lambda: defaultdict(set))  # layer -> where -> unknown fields

    def add(self, rule, layer, msg):
        self.findings.append((SEVERITY[rule], rule, layer or "(project)", msg))

    # ---- straight off the XML: no QGIS objects needed ------------------------------------------------
    def xml(self, root):
        layers = {(ml.findtext("id") or "").strip(): ml for ml in root.iter("maplayer")}
        names = {lid: ml.findtext("layername") or lid for lid, ml in layers.items()}
        for n in root.iter("layer-tree-layer"):
            if n.get("id") not in layers:
                self.add("R2", n.get("name"), f"layer-tree node points at missing layer id {n.get('id')}")
        for order in root.iter("layerorder"):
            for l in order.findall("layer"):
                if l.get("id") not in layers:
                    self.add("R2", None, f"<layerorder> names missing layer id {l.get('id')}")
        for theme in root.iter("visibility-preset"):
            for l in theme.findall("layer"):
                if l.get("id") not in layers:
                    self.add("R2", None, f"map theme '{theme.get('name')}' names missing layer id {l.get('id')}")
        for lid, ml in layers.items():
            for j in ml.iter("join"):
                if j.get("joinLayerId") not in layers:
                    self.add("R3", names[lid], f"join to layer id {j.get('joinLayerId')}, which is not in the project")
            ds = (ml.findtext("datasource") or "").strip()
            path = ds.split("|")[0]
            if re.match(r"^([A-Za-z]:[\\/]|\\\\|/(?!vsi))", path):
                self.add("R7", names[lid], f"absolute datasource path, not portable: {path[:90]}")

        def walk(node, hidden):
            for c in node:
                if c.tag == "layer-tree-group":
                    walk(c, hidden or c.get("checked") == "Qt::Unchecked")
                elif c.tag == "layer-tree-layer" and hidden and c.get("checked") == "Qt::Checked":
                    self.add("R10", c.get("name"), "checked layer under an unchecked group")
        top = root.find("layer-tree-group")
        if top is not None:
            walk(top, False)
        return len(layers)

    # ---- through QGIS ----------------------------------------------------------------------------------
    def expression(self, layer, where, text):
        from qgis.core import QgsExpression
        text = (text or "").strip()
        if not text or text.upper() == "ELSE":
            return
        e = QgsExpression(text)
        if e.hasParserError():
            msg = " ".join(e.parserErrorString().split())
            self.add("R4", layer.name(), f"{where}: {msg[:140]} | {' '.join(text.split())[:60]}")
            return
        have = set(layer.fields().names())
        for c in e.referencedColumns():
            if c != "*" and c not in have:
                self._unknown[layer.name()][where].add(c)

    def label_scales(self, layer, settings, where, scales):
        if not scales or not settings.scaleVisibility:
            return
        # QGIS: minimumScale is the most zoomed-out denominator, maximumScale the most zoomed-in; 0 = no limit
        out_lim, in_lim = settings.minimumScale, settings.maximumScale
        shown = [s for s in scales if (in_lim == 0 or s >= in_lim) and (out_lim == 0 or s <= out_lim)]
        if not shown:
            self.add("R8", layer.name(), f"{where} shows only between 1:{in_lim:,.0f} and 1:{out_lim:,.0f}, "
                                         f"none of the review scales {[f'1:{s:,}' for s in scales]}")

    def layers(self, project, crs_expected, scales):
        from qgis.core import QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsVectorLayer
        wgs84 = QgsCoordinateReferenceSystem("EPSG:4326")
        if crs_expected and project.crs().authid() != crs_expected:
            self.add("R9", None, f"project CRS is {project.crs().authid() or 'unset'}, expected {crs_expected}")
        for layer in project.mapLayers().values():
            if not layer.isValid():
                self.add("R1", layer.name(), "layer failed to load (datasource missing or unreadable)")
                continue
            spatial = getattr(layer, "isSpatial", lambda: True)()
            if spatial and not layer.crs().isValid():
                self.add("R1", layer.name(), "spatial layer has no valid CRS")
            elif spatial and not layer.crs().authid():
                self.add("R9", layer.name(), f"CRS '{layer.crs().description()}' has no authority code")
            if isinstance(layer, QgsVectorLayer) and spatial and layer.crs().isValid():
                self.area_of_use(layer, project, wgs84, QgsCoordinateTransform)
            if not isinstance(layer, QgsVectorLayer):
                continue
            if layer.subsetString():
                self.add("R7", layer.name(), f"subset filter on the datasource: {layer.subsetString()[:70]}")
            r = layer.renderer()
            if r is not None:
                if r.type() == "RuleRenderer":
                    for rule in r.rootRule().descendants():
                        self.expression(layer, "renderer rule", rule.filterExpression())
                elif r.type() in ("categorizedSymbol", "graduatedSymbol"):
                    self.expression(layer, "renderer class", r.classAttribute())
                elif (r.type() == "singleSymbol" and spatial and not layer.hasScaleBasedVisibility()
                      and layer.featureCount() > DENSE):
                    self.add("R11", layer.name(), f"{layer.featureCount():,} features, single symbol, no scale limit")
            lab = layer.labeling() if layer.labelsEnabled() else None
            if lab is not None:
                if lab.type() == "simple":
                    s = lab.settings()
                    self.expression(layer, "label", s.fieldName if s.isExpression else f'"{s.fieldName}"')
                    self.label_scales(layer, s, "label", scales)
                elif lab.type() == "rule-based":
                    for rule in lab.rootRule().descendants():
                        self.expression(layer, "label rule filter", rule.filterExpression())
                        s = rule.settings()
                        if s is not None:
                            self.expression(layer, "label rule", s.fieldName if s.isExpression else f'"{s.fieldName}"')
                            self.label_scales(layer, s, "label rule", scales)
            for m in re.finditer(r"\[%(.*?)%\]", layer.mapTipTemplate() or "", re.S):
                self.expression(layer, "map tip", m.group(1))
        for name, wheres in self._unknown.items():
            fields = sorted(set().union(*wheres.values()))
            self.add("R6", name, f"unknown field(s) {fields[:4]} in {', '.join(sorted(wheres))}")

    def area_of_use(self, layer, project, wgs84, transform_cls):
        if layer.featureCount() == 0:
            return
        ext = layer.extent()
        if ext.isNull() or ext.isEmpty():
            return
        bounds = layer.crs().bounds()  # the CRS's area of use, in lon/lat
        try:
            ll = transform_cls(layer.crs(), wgs84, project).transformBoundingBox(ext)
        except Exception:
            self.add("R5", layer.name(), f"extent cannot be a {layer.crs().authid()} coordinate")
            return
        if bounds.isEmpty():
            return
        if not ll.intersects(bounds):
            self.add("R5", layer.name(),
                     f"data lies outside the area of use of {layer.crs().authid()} "
                     f"(lon {ll.xMinimum():.2f}..{ll.xMaximum():.2f}, lat {ll.yMinimum():.2f}..{ll.yMaximum():.2f})")


def read_qgs(path):
    path = Path(path)
    if path.suffix.lower() == ".qgz":
        with zipfile.ZipFile(path) as z:
            return ET.fromstring(z.read(next(n for n in z.namelist() if n.endswith(".qgs"))))
    return ET.parse(path).getroot()


def lint(path, crs=None, scales=()):
    """Lint one project (needs a running QGIS application). Returns (findings, layer count)."""
    from render_kit.render import open_project
    lt = Lint()
    in_file = lt.xml(read_qgs(path))
    project = open_project(path)
    if len(project.mapLayers()) < in_file:
        lt.add("R1", None, f"{in_file - len(project.mapLayers())} layer(s) in the file were dropped on load")
    lt.layers(project, crs, list(scales))
    lt.findings.sort(key=lambda f: (ORDER[f[0]], int(f[1][1:]), f[2]))
    return lt.findings, len(project.mapLayers())


def report(name, findings, n_layers, show_all=False):
    lines = [f"lint: {name} ({n_layers} layers)"]
    by_rule = defaultdict(list)
    for f in findings:
        by_rule[(f[0], f[1])].append(f)
    for (sev, rule), fs in by_rule.items():
        lines.append(f"\n[{sev}] {rule}: {len(fs)} finding(s)")
        for _, _, layer, msg in (fs if show_all else fs[:3]):
            lines.append(f"  - {layer}: {msg}")
        if not show_all and len(fs) > 3:
            lines.append(f"  ... {len(fs) - 3} more (use --all)")
    count = lambda s: sum(1 for f in findings if f[0] == s)  # noqa: E731
    lines.append(("\n" if findings else "  clean\n") +
                 f"summary: {count('ERROR')} error(s), {count('WARN')} warning(s), {count('INFO')} info")
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("qgz")
    ap.add_argument("--crs")
    ap.add_argument("--scales", nargs="*", type=int, default=[])
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    from render_kit.render import qgis_app
    with qgis_app():
        findings, n = lint(a.qgz, a.crs, a.scales)
    if a.json:
        print(json.dumps({"file": Path(a.qgz).name, "layers": n,
                          "findings": [dict(zip(("severity", "rule", "layer", "message"), f)) for f in findings]},
                         indent=1, ensure_ascii=False))
    else:
        print(report(Path(a.qgz).name, findings, n, a.all))
    return 1 if any(f[0] == "ERROR" for f in findings) else 0


if __name__ == "__main__":
    sys.exit(main())
