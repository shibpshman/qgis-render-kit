"""Download the public demo data and cut it to Santa Fe County, New Mexico.

    python3 demo/fetch.py            # downloads into data/raw/, writes data/santa_fe.gpkg

Sources (none of them is committed to this repository):

  OpenStreetMap      Geofabrik's New Mexico extract of 2026-01-01 (ODbL, credit "(c) OpenStreetMap
                     contributors"). Geofabrik keeps every January 1 extract, so the file stays fetchable
                     and its hash is pinned in sources.lock.json.
  Census             2024 cartographic county outlines and 2024 TIGER/Line places (public domain).
  Santa Fe County    Parcel outlines from the county's public ParcelDownload feature service. Only the
                     geometry and a row id are requested; no owner, address or value field is fetched or
                     stored. The service is live, so the count can change between runs.

Everything is reprojected to NAD83 / New Mexico Central (EPSG:32113, meters).
"""

import hashlib
import json
import sys
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path

from osgeo import gdal, ogr, osr

gdal.UseExceptions()

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw"
OUT = ROOT / "data" / "santa_fe.gpkg"
LOCK = Path(__file__).with_name("sources.lock.json")
CRS = "EPSG:32113"
STATE, COUNTY = "35", "049"  # New Mexico, Santa Fe County

SOURCES = {
    "new-mexico-260101.osm.pbf": "https://download.geofabrik.de/north-america/us/new-mexico-260101.osm.pbf",
    "cb_2024_us_county_500k.zip": "https://www2.census.gov/geo/tiger/GENZ2024/shp/cb_2024_us_county_500k.zip",
    "tl_2024_35_place.zip": "https://www2.census.gov/geo/tiger/TIGER2024/PLACE/tl_2024_35_place.zip",
}
PARCELS = "https://sfcomaps.santafecountynm.gov/restsvc/rest/services/Hosted/ParcelDownload/FeatureServer/0/query"

ROAD_CLASSES = ("motorway", "motorway_link", "trunk", "trunk_link", "primary", "primary_link", "secondary",
                "secondary_link", "tertiary", "tertiary_link", "unclassified", "residential", "living_street",
                "service")
OSM_LAYERS = {  # output layer: (pbf layer, where, clip to county)
    "roads": ("lines", "highway IN ({})".format(",".join(f"'{c}'" for c in ROAD_CLASSES)), True),
    "rail": ("lines", "railway IN ('rail', 'light_rail')", True),
    "streams": ("lines", "waterway IN ('river', 'stream', 'canal')", True),
    "water": ("multipolygons", "\"natural\" = 'water' OR landuse = 'reservoir'", True),
    "green": ("multipolygons", "leisure IN ('park', 'nature_reserve') OR landuse = 'forest' OR \"natural\" = 'wood' "
                               "OR boundary IN ('national_park', 'protected_area')", True),
    "buildings": ("multipolygons", "building IS NOT NULL", False),
}


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def fetch(name):
    """Download one pinned source unless it is already there, then check its hash."""
    path = RAW / name
    if not path.exists():
        print(f"downloading {name}", flush=True)
        part = path.with_suffix(path.suffix + ".part")
        urllib.request.urlretrieve(SOURCES[name], part)
        part.rename(path)
    lock = json.loads(LOCK.read_text())
    digest = sha256(path)
    if name in lock and lock[name] != digest:
        sys.exit(f"ABORT: {name} does not match its pinned hash (delete it and run again)")
    if name not in lock:
        lock[name] = digest
        LOCK.write_text(json.dumps(lock, indent=2) + "\n")
        print(f"pinned {name} {digest[:12]}")
    return path


def county_geometry():
    """Santa Fe County's outline, in lon/lat, from the Census cartographic file."""
    src = ogr.Open(f"/vsizip/{fetch('cb_2024_us_county_500k.zip')}")
    lyr = src.GetLayer(0)
    lyr.SetAttributeFilter(f"STATEFP = '{STATE}' AND COUNTYFP = '{COUNTY}'")
    feat = lyr.GetNextFeature()
    geom = feat.GetGeometryRef().Clone()
    geom.AssignSpatialReference(lyr.GetSpatialRef())
    return geom, feat.GetField("NAME")


def translate(src, layer, where, name, clip_wkt=None, spat=None, src_srs=None, select=None):
    opts = dict(format="GPKG", layerName=name, dstSRS=CRS, accessMode="update" if OUT.exists() else None,
                where=where, geometryType="PROMOTE_TO_MULTI", makeValid=True, selectFields=select)
    if src_srs:
        opts["srcSRS"] = src_srs
    if spat:
        opts["spatFilter"] = spat
    if clip_wkt:
        opts["clipSrc"] = clip_wkt
    gdal.VectorTranslate(str(OUT), src, layers=[layer], **{k: v for k, v in opts.items() if v is not None})


def drop_outside(layer, within, share=0.3):
    """Delete features of layer with less than `share` of their area inside the single feature of within. A bbox
    filter keeps neighbours, and a touch test keeps towns across the line; 30 percent keeps a town that straddles it."""
    ds = gdal.OpenEx(str(OUT), gdal.OF_UPDATE)
    keep = ds.GetLayerByName(within).GetNextFeature()  # held in a name so its geometry stays valid
    shape = keep.GetGeometryRef()
    lyr = ds.GetLayerByName(layer)
    gone = [f.GetFID() for f in lyr
            if f.GetGeometryRef().Intersection(shape).GetArea() < share * f.GetGeometryRef().GetArea()]
    for fid in gone:
        lyr.DeleteFeature(fid)
    ds = None


def parcels(bbox):
    """Parcel outlines inside bbox (lon/lat), geometry and row id only, paged at the service's limit."""
    out = RAW / "santa_fe_parcels.geojson"
    feats, offset = [], 0
    while True:
        q = {"where": "1=1", "outFields": "fid", "returnGeometry": "true", "f": "geojson",
             "geometry": ",".join(str(v) for v in bbox), "geometryType": "esriGeometryEnvelope",
             "inSR": "4326", "outSR": "4326", "spatialRel": "esriSpatialRelIntersects",
             "orderByFields": "fid", "resultOffset": str(offset), "resultRecordCount": "2000"}
        with urllib.request.urlopen(f"{PARCELS}?{urllib.parse.urlencode(q)}", timeout=120) as r:
            page = json.load(r)
        batch = page.get("features", [])
        for f in batch:
            extra = set(f.get("properties") or {}) - {"fid"}
            if extra:  # the service must never hand back more than asked for
                sys.exit(f"ABORT: parcel service returned unrequested fields {sorted(extra)}")
        feats += batch
        print(f"  parcels: {len(feats):,}", flush=True)
        if len(batch) < 2000:
            break
        offset += len(batch)
    out.write_text(json.dumps({"type": "FeatureCollection", "features": feats}))
    meta = {"source": PARCELS, "retrieved": date.today().isoformat(), "count": len(feats), "bbox": bbox}
    (RAW / "santa_fe_parcels.meta.json").write_text(json.dumps(meta, indent=2) + "\n")
    return out


def main():
    RAW.mkdir(parents=True, exist_ok=True)
    if OUT.exists():
        OUT.unlink()
    county, county_name = county_geometry()
    wgs = osr.SpatialReference()
    wgs.ImportFromEPSG(4326)
    wgs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    county.TransformTo(wgs)
    xmin, xmax, ymin, ymax = county.GetEnvelope()
    county_wkt = county.ExportToWkt()

    # county outline
    mem = gdal.GetDriverByName("Memory").Create("", 0, 0, 0, gdal.GDT_Unknown)
    lyr = mem.CreateLayer("county", wgs, ogr.wkbMultiPolygon)
    lyr.CreateField(ogr.FieldDefn("name", ogr.OFTString))
    f = ogr.Feature(lyr.GetLayerDefn())
    f.SetField("name", f"{county_name} County")
    f.SetGeometry(ogr.ForceToMultiPolygon(county))
    lyr.CreateFeature(f)
    translate(mem, "county", None, "county")
    print("county outline")

    # Census places with at least 30 percent of their area in the county
    places = f"/vsizip/{fetch('tl_2024_35_place.zip')}"
    translate(places, "tl_2024_35_place", None, "places", spat=(xmin, ymin, xmax, ymax),
              select=["NAME", "NAMELSAD", "GEOID", "CLASSFP"])
    drop_outside("places", "county")
    print("places")

    pbf = str(fetch("new-mexico-260101.osm.pbf"))
    for name, (layer, where, clip) in OSM_LAYERS.items():
        translate(pbf, layer, where, name, clip_wkt=county_wkt if clip else None,
                  spat=(xmin, ymin, xmax, ymax), src_srs="EPSG:4326",
                  select=["name", *(["highway"] if name == "roads" else ["railway"] if name == "rail" else
                                    ["waterway"] if name == "streams" else [])])
        print(f"osm {name}")

    # parcels: the city of Santa Fe and its edge, not the whole county (82,000 parcels is more than any figure shows)
    src = gdal.OpenEx(str(OUT))
    pl = src.GetLayerByName("places")
    pl.SetAttributeFilter("NAME = 'Santa Fe'")
    feat = pl.GetNextFeature()  # keep the feature alive: its geometry ref dies with it
    g = feat.GetGeometryRef().Clone()
    g.TransformTo(wgs)
    px0, px1, py0, py1 = g.GetEnvelope()
    src = None
    translate(str(parcels([round(px0, 4), round(py0, 4), round(px1, 4), round(py1, 4)])), "santa_fe_parcels",
              None, "parcels", src_srs="EPSG:4326")
    print(f"wrote {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
