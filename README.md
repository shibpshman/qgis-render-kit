# qgis-render-kit

Test a QGIS project the way you test code. This kit lints a `.qgz` for the defects QGIS opens without
complaint, draws every layer headless to prove each one puts ink on the page, and compares named views
against approved images. It also composes titled map figures whose captions are checked against the
data in the frame.

It runs on the Python that ships with QGIS, with no desktop session: a server, a CI job, or a laptop
over SSH.

![Downtown Santa Fe, a figure composed by render_kit.figure](docs/img/downtown.png)

## What is in it

| module | what it does |
|---|---|
| `render_kit.lint` | Eleven rules, from dangling layer-tree entries to labels that never show at any review scale. Exit code 1 on any error. |
| `render_kit.render` | Renders a map theme, a group or a list of layers to PNG at a point, a box or a layer's extent. |
| `render_kit.suite` | Draws each layer alone, then draws each named view and compares it with its baseline. Writes a contact sheet and a diff strip for every change. |
| `render_kit.figure` | A titled figure with a computed subtitle, real corner coordinates, a scale bar in km and miles, and a legend of only the classes in view. |
| `render_kit.style` | The color and type tokens every picture uses, with a contrast check. |

Two things a script has to do that the QGIS canvas does for you are handled in `render.map_settings`:

- **Attach an expression context.** Without one, any symbol sized or shown by `@map_scale` evaluates to
  nothing and the layer draws blank.
- **Reproject extents before combining them.** Layers in one project can sit in different CRSs.

## The linter

Each rule is a defect that renders wrong, or not at all, with no warning in QGIS itself.

| rule | severity | finds |
|---|---|---|
| R1 | error | a layer that fails to load, or a spatial layer with no valid CRS |
| R2 | error | the layer tree, layer order or a map theme naming a layer id that no longer exists |
| R3 | error | a join to a layer that is not in the project |
| R4 | error | an expression that does not parse (rules, class fields, labels, map tips) |
| R5 | error | data that cannot be where its CRS says (a copied layer that kept the wrong CRS draws nowhere) |
| R6 | warn | an expression naming a field the layer lacks (QGIS reads it as NULL, silently) |
| R7 | warn | an absolute path to one machine's disk, or a datasource subset filter |
| R8 | warn | a label whose scale range excludes every review scale |
| R9 | warn | a project CRS other than the expected one, or a layer CRS with no authority code |
| R10 | info | a checked layer under an unchecked group |
| R11 | info | a dense single-symbol layer with no scale limit |

`demo/make_broken.py` copies the demo project and plants six of these defects by editing its XML, the
way a hand edit or a bad merge would. The linter finds all six (full output in
[`docs/lint_example.txt`](docs/lint_example.txt)):

```
[ERROR] R2: 1 finding(s)
  - (project): map theme 'Base map' names missing layer id Old_survey_layer_deleted
[ERROR] R5: 1 finding(s)
  - Buildings: data lies outside the area of use of EPSG:4326 (lon 499457.57..548705.85, ...)
[WARN] R6: 1 finding(s)
  - Roads: unknown field(s) ['nmae'] in label
[WARN] R8: 1 finding(s)
  - Streams: label shows only between 1:500 and 1:1,000, none of the review scales [...]
summary: 4 error(s), 3 warning(s), 0 info
```

## The render suite

The smoke pass draws every vector layer alone. It uses a feature the layer's own renderer draws, at a
scale inside the layer's visibility range, and fails the layer if no pixel changes. Polygons are sampled
on their outline, since an outline-only style draws nothing inside the shape.

![Every layer of the demo project drawn alone](docs/img/contact_sheet.png)

Named views are compared with approved baseline images. When more than the tolerance of a view's pixels
change, the run writes a strip: the baseline, the new render, and the changed pixels overprinted in purple.
Here someone widened the local streets from 0.3 to 0.6 mm:

![A style change caught by the suite](docs/img/diff_strip.png)

Read the run, then `--bless` it to make it the new baseline.

## Figures that check their own captions

A figure's subtitle is a template filled from counts taken in the frame at render time, and `asserts`
bounds those counts. If the data stops supporting the caption, the figure fails instead of shipping. The
legend lists only the classes that occur in the frame, read through each layer's renderer.

```json
{"id": "downtown", "title": "Downtown Santa Fe", "theme": "Streets and parcels",
 "center": [528257, 519832], "width": 1800,
 "subtitle": "{n_buildings:,} buildings on {n_parcels:,} parcels in a frame {width_km} km wide, centered on the Plaza.",
 "asserts": {"n_buildings": [500, null], "n_parcels": [500, null]}}
```

The layout follows the collar of a USGS 7.5-minute topographic quadrangle. It has white paper and a black
neatline, with latitude and longitude printed at the corners. Sources sit at the lower left, the scale and
north arrow in the middle, and the legend at the right. Red marks major roads, green woodland and blue
water; built-up places get a pink tint. The diffs use the survey's photorevision purple. Type is
[Public Sans](https://public-sans.digital.gov/), bundled.

![Santa Fe and its edge](docs/img/city.png)

More: [Santa Fe County](docs/img/county.png).

## Try it

QGIS 3.34 or later with its Python bindings (on Debian or Ubuntu: `apt install python3-qgis`). Every
command runs headless with `QT_QPA_PLATFORM=offscreen`.

```bash
python3 demo/fetch.py                       # about 2 minutes; writes data/santa_fe.gpkg
export QT_QPA_PLATFORM=offscreen
python3 demo/build_project.py               # writes demo/santa_fe.qgz from the tokens
python3 -m render_kit.lint demo/santa_fe.qgz --crs EPSG:32113 --scales 3000 20000 350000
python3 -m render_kit.suite demo/suite.json --bless
python3 -m render_kit.figure demo/figures.json --out figures
python3 demo/make_screenshots.py            # regenerates everything in docs/
```

The tools take any project; the demo is only a worked example. Point `lint` at your own `.qgz`, or write
a `suite.json` and a `figures.json` for it.

## Tests

```bash
QT_QPA_PLATFORM=offscreen python3 -m unittest discover -s tests
```

18 tests, no download needed. `tests/test_pure.py` covers the tokens, coordinate labels, scale-bar steps,
caption bounds and pixel arithmetic. `tests/test_qgis.py` builds a small synthetic project and runs it
end to end. It lints the project clean, plants the six defects and finds them, and smoke-renders every
layer. It then blesses a baseline, widens a road style, catches the change, and checks a figure's counts
and claims. It is skipped when PyQGIS is missing.

## Demo data

Nothing below is committed; `demo/fetch.py` downloads it and checks the pinned hashes.

| source | vintage | license |
|---|---|---|
| [OpenStreetMap](https://www.openstreetmap.org/copyright) via [Geofabrik](https://download.geofabrik.de/north-america/us.html): roads, rail, streams, water, parks, buildings | extract of 2026-01-01 (Geofabrik keeps each January 1 extract) | ODbL 1.0, © OpenStreetMap contributors |
| [US Census](https://www.census.gov/geographies/mapping-files.html): county outline (cartographic, 1:500,000) and TIGER/Line places | 2024 | public domain |
| Santa Fe County GIS: parcel outlines from its public ParcelDownload feature service | live service, read 2026-11-27 | published by the county; no license stated |

Only parcel geometry and a row id are requested. No owner, address or value field is fetched or stored,
and `fetch.py` stops if the service ever returns one.

## License

Code: Copyright (C) 2026 Stephen Hibpshman. This program is free software: you can redistribute it
and/or modify it under the terms of the GNU General Public License as published by the Free Software
Foundation, either version 3 of the License, or (at your option) any later version
(GPL-3.0-or-later). See `LICENSE`.

Public Sans is © the Public Sans project authors, under the SIL Open Font License 1.1
(`render_kit/fonts/OFL.txt`). The images in `docs/img` show OpenStreetMap data, © OpenStreetMap
contributors, ODbL 1.0.
