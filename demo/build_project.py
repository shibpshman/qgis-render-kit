"""Build demo/santa_fe.qgz from data/santa_fe.gpkg (run demo/fetch.py first).

    QT_QPA_PLATFORM=offscreen python3 demo/build_project.py

Every color comes from render_kit.style.TOKENS. The project stores paths relative to itself, so it opens
on any machine that has run fetch.py. Three map themes: "Base map" (everything), "Streets and parcels"
(close-up: no place tint) and "Region" (county-wide: no buildings or parcels).
"""

import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from qgis.core import (  # noqa: E402
    Qgis, QgsCoordinateReferenceSystem, QgsFillSymbol, QgsHashedLineSymbolLayer, QgsLineSymbol,
    QgsMapThemeCollection, QgsPalLayerSettings, QgsProject, QgsRuleBasedRenderer, QgsSingleSymbolRenderer,
    QgsTextBufferSettings, QgsTextFormat, QgsVectorLayer, QgsVectorLayerSimpleLabeling,
)
from qgis.PyQt.QtCore import Qt  # noqa: E402
from qgis.PyQt.QtGui import QColor, QFont  # noqa: E402

from render_kit.render import qgis_app  # noqa: E402
from render_kit.style import FONT_FAMILY, TOKENS as T, mix  # noqa: E402

GPKG = ROOT / "data" / "santa_fe.gpkg"
OUT = Path(__file__).with_name("santa_fe.qgz")
CRS = "EPSG:32113"

MAJOR = "'motorway','motorway_link','trunk','trunk_link','primary','primary_link'"
COLLECTOR = "'secondary','secondary_link','tertiary','tertiary_link'"
LOCAL = "'residential','unclassified','living_street'"


def layer(gpkg, name, title):
    lyr = QgsVectorLayer(f"{gpkg}|layername={name}", title, "ogr")
    if not lyr.isValid():
        raise SystemExit(f"ABORT: {gpkg} has no layer '{name}' (run demo/fetch.py)")
    return lyr


def line(color, width, rendering_pass=0, **extra):
    sym = QgsLineSymbol.createSimple({"line_color": color, "line_width": str(width), "line_width_unit": "MM",
                                      "capstyle": "round", "joinstyle": "round", **extra})
    sym.symbolLayer(0).setRenderingPass(rendering_pass)
    return sym


def cased(fill, casing, width, edge):
    """A road drawn as a dark casing under a lighter fill; passes keep casings under every fill."""
    sym = line(casing, width + 2 * edge, 0)
    donor = line(fill, width, 1)  # held in a name: a temporary symbol is freed before clone() runs
    sym.appendSymbolLayer(donor.symbolLayer(0).clone())
    return sym


def fill(color, outline=None, width=0.15, opacity=1.0):
    props = {"color": color, "outline_style": "no" if outline is None else "solid"}
    if outline:
        props.update(outline_color=outline, outline_width=str(width), outline_width_unit="MM")
    sym = QgsFillSymbol.createSimple(props)
    sym.setOpacity(opacity)
    return sym


def rules(lyr, items):
    """items: (label, filter expression, symbol, max_scale_denominator or 0)."""
    root = QgsRuleBasedRenderer.Rule(None)
    for label, expr, sym, max_den in items:
        r = QgsRuleBasedRenderer.Rule(sym, 0, int(max_den), expr, label)
        root.appendChild(r)
    renderer = QgsRuleBasedRenderer(root)
    renderer.setUsingSymbolLevels(True)
    lyr.setRenderer(renderer)


def single(lyr, sym):
    lyr.setRenderer(QgsSingleSymbolRenderer(sym))


def text(size, color, italic=False, weight=QFont.Normal, halo=True):
    f = QFont(FONT_FAMILY)
    f.setItalic(italic)
    f.setWeight(weight)
    fmt = QgsTextFormat()
    fmt.setFont(f)
    fmt.setSize(size)
    fmt.setColor(QColor(color))
    if halo:
        b = QgsTextBufferSettings()
        b.setEnabled(True)
        b.setSize(0.8)
        b.setColor(QColor(T["paper"]))
        fmt.setBuffer(b)
    return fmt


def labels(lyr, expression, fmt, placement, max_den=0):
    s = QgsPalLayerSettings()
    s.fieldName = expression
    s.isExpression = True
    s.setFormat(fmt)
    s.placement = placement
    if placement in (Qgis.LabelPlacement.Line, Qgis.LabelPlacement.Curved):
        s.lineSettings().setMergeLines(True)  # OSM splits a street into many ways: one name, not one per piece
    if max_den:
        s.scaleVisibility = True
        s.minimumScale = max_den  # QGIS's "minimum scale" is the most zoomed-out one
    lyr.setLabeling(QgsVectorLayerSimpleLabeling(s))
    lyr.setLabelsEnabled(True)


def visible_below(lyr, max_den):
    lyr.setScaleBasedVisibility(True)
    lyr.setMinimumScale(max_den)
    lyr.setMaximumScale(0)


def scrub(qgz):
    """Blank the login and full name QGIS stamps on every save (saveUser, saveUserFull): a published project
    file should not carry who saved it."""
    with zipfile.ZipFile(qgz) as z:
        members = {n: z.read(n) for n in z.namelist()}
    for n in members:
        if n.endswith(".qgs"):
            members[n] = re.sub(rb' saveUser(Full)?="[^"]*"', rb' saveUser\1=""', members[n], count=2)
    with zipfile.ZipFile(qgz, "w", zipfile.ZIP_DEFLATED) as z:
        for n, data in members.items():
            z.writestr(n, data)


def build(gpkg=GPKG, out=OUT):
    """Write the styled project for gpkg to out. Tests call this with a small synthetic GeoPackage."""
    project = QgsProject.instance()
    project.clear()
    project.setCrs(QgsCoordinateReferenceSystem(CRS))
    project.setTitle("Santa Fe County, New Mexico (qgis-render-kit demo)")
    project.writeEntryBool("Paths", "/Absolute", False)
    engine = project.labelingEngineSettings()
    engine.setFlag(Qgis.LabelingFlag.UsePartialCandidates, False)  # no label cut off at the frame edge
    project.setLabelingEngineSettings(engine)

    county = layer(gpkg, "county", "County line")
    county_sym = fill("0,0,0,0", outline=T["ink"], width=0.6)  # polygon layer: a line symbol would draw nothing
    county_sym.symbolLayer(0).setStrokeStyle(Qt.DashDotLine)
    single(county, county_sym)

    places = layer(gpkg, "places", "Places")
    rules(places, [
        ("City or town", "\"CLASSFP\" LIKE 'C%'", fill(T["urban"]), 0),
        ("Census-designated place", "\"CLASSFP\" NOT LIKE 'C%'", fill(mix(T["urban"], 255, 0.45)), 0),
    ])
    labels(places, '"NAME"', text(8.5, T["ink"], weight=QFont.DemiBold), Qgis.LabelPlacement.OverPoint, 400000)

    roads = layer(gpkg, "roads", "Roads")
    rules(roads, [
        ("Major road", f'"highway" IN ({MAJOR})', cased(T["road_red"], T["ink"], 0.75, 0.2), 0),
        ("Collector", f'"highway" IN ({COLLECTOR})', cased(T["paper"], T["ink"], 0.7, 0.2), 250000),
        ("Local street", f'"highway" IN ({LOCAL})', line(T["ink"], 0.3, 1), 60000),
        ("Service road", "\"highway\" = 'service'", line(T["ink_soft"], 0.15, 1), 12000),
    ])
    labels(roads, "CASE WHEN \"highway\" <> 'service' THEN \"name\" END", text(6.5, T["ink"]),
           Qgis.LabelPlacement.Line, 20000)

    rail = layer(gpkg, "rail", "Railroad")
    rail_sym = line(T["ink"], 0.35, 0)
    ties = QgsHashedLineSymbolLayer()
    ties.setInterval(2.0)
    ties.setHashLength(1.4)
    ties.setSubSymbol(line(T["ink"], 0.25))
    rail_sym.appendSymbolLayer(ties)
    single(rail, rail_sym)

    buildings = layer(gpkg, "buildings", "Buildings")
    single(buildings, fill(mix(T["ink"], 255, 0.58)))  # solid, so a building over a park stays gray
    visible_below(buildings, 25000)

    parcels = layer(gpkg, "parcels", "Parcels")
    single(parcels, fill("0,0,0,0", outline=T["parcel"], width=0.2))
    visible_below(parcels, 20000)

    streams = layer(gpkg, "streams", "Streams")
    rules(streams, [
        ("River", "\"waterway\" IN ('river', 'canal')", line(T["water_ink"], 0.35), 0),
        ("Stream", "\"waterway\" = 'stream'", line(T["water_ink"], 0.22), 120000),
    ])
    labels(streams, '"name"', text(7, T["water_ink"], italic=True), Qgis.LabelPlacement.Curved, 60000)

    water = layer(gpkg, "water", "Water")
    single(water, fill(T["water"], outline=T["water_ink"], width=0.15))
    labels(water, '"name"', text(7, T["water_ink"], italic=True), Qgis.LabelPlacement.Horizontal, 60000)

    green = layer(gpkg, "green", "Parks and forest")
    single(green, fill(T["woodland"]))

    root = project.layerTreeRoot()
    groups = {
        "Reference": [county],
        "Transport": [rail, roads],
        "Land": [buildings, parcels, streams, water, green, places],
    }
    for gname, members in groups.items():
        g = root.addGroup(gname)
        for lyr in members:
            project.addMapLayer(lyr, False)
            g.addLayer(lyr)

    themes = {
        "Base map": [county, rail, roads, buildings, parcels, streams, water, green, places],
        "Streets and parcels": [county, rail, roads, buildings, parcels, streams, water, green],
        "Region": [county, rail, roads, streams, water, green, places],
    }
    tc = project.mapThemeCollection()
    for name, members in themes.items():
        rec = QgsMapThemeCollection.MapThemeRecord()
        rec.setLayerRecords([QgsMapThemeCollection.MapThemeLayerRecord(l) for l in members])
        tc.insert(name, rec)

    md = project.metadata()
    md.setAuthor("qgis-render-kit")
    project.setMetadata(md)
    if not project.write(str(out)):
        raise SystemExit(f"ABORT: could not write {out}")
    scrub(out)
    print(f"wrote {out}: {len(project.mapLayers())} layers, themes {tc.mapThemes()}")
    return out


if __name__ == "__main__":
    with qgis_app():
        build()
