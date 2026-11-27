"""A tiny made-up GeoPackage with the demo's layer names and fields, so the QGIS tests need no download."""

from osgeo import ogr, osr

ogr.UseExceptions()
X, Y = 528000.0, 519500.0  # meters, EPSG:32113


def square(x, y, half):
    return ogr.CreateGeometryFromWkt(
        f"MULTIPOLYGON((({x - half} {y - half},{x + half} {y - half},{x + half} {y + half},"
        f"{x - half} {y + half},{x - half} {y - half})))")


def line(*pts):
    return ogr.CreateGeometryFromWkt("MULTILINESTRING((" + ",".join(f"{a} {b}" for a, b in pts) + "))")


def write(ds, srs, name, gtype, fields, rows):
    lyr = ds.CreateLayer(name, srs, gtype)
    for f in fields:
        lyr.CreateField(ogr.FieldDefn(f, ogr.OFTString))
    for geom, values in rows:
        feat = ogr.Feature(lyr.GetLayerDefn())
        for f, v in zip(fields, values):
            feat.SetField(f, v)
        feat.SetGeometry(geom)
        lyr.CreateFeature(feat)


def make(path):
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(32113)
    ds = ogr.GetDriverByName("GPKG").CreateDataSource(str(path))
    poly, ln = ogr.wkbMultiPolygon, ogr.wkbMultiLineString
    write(ds, srs, "county", poly, ["name"], [(square(X, Y, 3000), ["Test County"])])
    write(ds, srs, "places", poly, ["NAME", "CLASSFP"],
          [(square(X, Y, 1500), ["Testville", "C1"]), (square(X + 2200, Y, 500), ["East Test", "U1"])])
    roads = [((X - 2000, Y), (X + 2000, Y), "primary", "Main Street"),
             ((X, Y - 2000), (X, Y + 2000), "secondary", "Cross Street")]
    roads += [((X - 1500, Y + d), (X + 1500, Y + d), "residential", f"Lane {i}") for i, d in enumerate((-600, -300, 300, 600))]
    roads += [((X + d, Y - 900), (X + d, Y - 100), "service", "") for d in (-400, 400)]
    write(ds, srs, "roads", ln, ["name", "highway"], [(line(a, b), [n, h]) for a, b, h, n in roads])
    write(ds, srs, "rail", ln, ["name", "railway"], [(line((X - 2000, Y - 1200), (X + 2000, Y + 800)), ["", "rail"])])
    write(ds, srs, "streams", ln, ["name", "waterway"],
          [(line((X - 2000, Y + 1000), (X, Y + 1200), (X + 2000, Y + 900)), ["Test Creek", "stream"]),
           (line((X - 2000, Y - 1500), (X + 2000, Y - 1700)), ["Test River", "river"])])
    write(ds, srs, "water", poly, ["name"], [(square(X + 900, Y + 900, 120), ["Test Pond"])])
    write(ds, srs, "green", poly, ["name"], [(square(X - 900, Y + 900, 300), ["Test Park"])])
    write(ds, srs, "buildings", poly, ["name"],
          [(square(X - 450 + 90 * i, Y - 450 + 90 * j, 25), [""]) for i in range(10) for j in range(10)])
    write(ds, srs, "parcels", poly, ["name"],
          [(square(X - 450 + 90 * i, Y - 450 + 90 * j, 44), [""]) for i in range(10) for j in range(10)])
    ds = None
    return path
