"""Copy a project and plant six realistic defects in it, so the linter has something to find.

    python3 demo/make_broken.py demo/santa_fe.qgz demo/broken.qgz
    QT_QPA_PLATFORM=offscreen python3 -m render_kit.lint demo/broken.qgz --scales 3000 20000

Each defect is one that QGIS opens without complaint and then draws wrong:

  R2  a map theme still lists a layer that was deleted
  R4  a renderer rule with an unbalanced parenthesis (that class of road disappears)
  R5  Buildings declared in lon/lat while its data is in meters (the layer draws nowhere)
  R6  a road-label expression with a misspelled field (every label comes out empty)
  R7  Parcels pointing at an absolute path on one person's disk
  R8  stream labels limited to scales no one reviews at

The edits are made on the project XML, the way a hand edit or a bad merge would make them.
"""

import sys
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET


def by_name(root, name):
    for ml in root.iter("maplayer"):
        if ml.findtext("layername") == name:
            return ml
    raise SystemExit(f"ABORT: no layer named {name}")


def plant(src, dst):
    with zipfile.ZipFile(src) as z:
        members = {n: z.read(n) for n in z.namelist()}
    qgs = next(n for n in members if n.endswith(".qgs"))
    root = ET.fromstring(members[qgs])

    # R2: a theme entry for a layer id that no longer exists
    theme = next(root.iter("visibility-preset"))
    ET.SubElement(theme, "layer", {"id": "Old_survey_layer_deleted", "visible": "1", "style": "default"})

    # R4: unbalanced parenthesis in the first road rule
    roads = by_name(root, "Roads")
    rule = next(r for r in roads.iter("rule") if r.get("filter"))
    rule.set("filter", rule.get("filter").replace(")", "", 1))

    # R6: the road label reads a field that is not there
    for settings in roads.iter("settings"):
        ts = settings.find("text-style")
        if ts is not None and ts.get("fieldName"):
            ts.set("fieldName", ts.get("fieldName").replace('"name"', '"nmae"'))

    # R5: buildings declared EPSG:4326 over a meters-based dataset
    b = by_name(root, "Buildings")
    srs = b.find("srs/spatialrefsys")
    for tag, val in (("authid", "EPSG:4326"), ("srid", "4326"), ("srsid", "3452"), ("description", "WGS 84"),
                     ("proj4", "+proj=longlat +datum=WGS84 +no_defs"), ("projectionacronym", "longlat"),
                     ("geographicflag", "true")):
        el = srs.find(tag)
        if el is not None:
            el.text = val
    wkt = srs.find("wkt")
    if wkt is not None:
        wkt.text = ""

    # R7: an absolute path to one machine's disk
    p = by_name(root, "Parcels").find("datasource")
    p.text = "/home/someone/Desktop/old_copy/santa_fe.gpkg|layername=parcels"

    # R8: stream labels only between 1:500 and 1:1,000
    for settings in by_name(root, "Streams").iter("settings"):
        r = settings.find("rendering")
        if r is not None:
            r.set("scaleVisibility", "1")
            r.set("scaleMin", "500")
            r.set("scaleMax", "1000")

    members[qgs] = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as z:
        for n, data in members.items():
            z.writestr(n, data)
    return Path(dst)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    print(f"wrote {plant(sys.argv[1], sys.argv[2])}")
