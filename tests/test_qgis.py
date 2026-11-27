"""End to end on a synthetic project: build, lint clean, plant defects, smoke-render, regress, compose a figure.

Needs PyQGIS; skipped when it is missing. Run with QT_QPA_PLATFORM=offscreen.
"""

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "demo"))
sys.path.insert(0, str(ROOT / "tests"))

try:
    from qgis.core import QgsApplication
except ImportError:  # pragma: no cover
    QgsApplication = None

APP = None
TMP = None


def setUpModule():
    global APP, TMP
    if QgsApplication is None:
        raise unittest.SkipTest("PyQGIS is not installed")
    APP = QgsApplication([], False)
    APP.initQgis()
    from render_kit.style import load_fonts
    load_fonts()
    import build_project
    import synthetic
    TMP = Path(tempfile.mkdtemp(prefix="qrk_"))
    (TMP / "data").mkdir()
    (TMP / "demo").mkdir()
    synthetic.make(TMP / "data" / "test.gpkg")
    build_project.build(TMP / "data" / "test.gpkg", TMP / "demo" / "test.qgz")


def tearDownModule():
    if TMP:
        shutil.rmtree(TMP, ignore_errors=True)
    # APP.exitQgis() is skipped on purpose: QGIS can crash on teardown after renders, and the process ends here


class Build(unittest.TestCase):
    def test_project_names_no_person(self):
        import zipfile
        with zipfile.ZipFile(TMP / "demo" / "test.qgz") as z:
            qgs = z.read(next(n for n in z.namelist() if n.endswith(".qgs"))).decode()
        self.assertIn('saveUser=""', qgs)
        self.assertIn('saveUserFull=""', qgs)
        self.assertIn("<author>qgis-render-kit</author>", qgs)
        self.assertNotIn(str(TMP), qgs)  # data paths are stored relative to the project


class Lint(unittest.TestCase):
    def test_clean_project_is_clean(self):
        from render_kit.lint import lint
        findings, n = lint(TMP / "demo" / "test.qgz", "EPSG:32113", [3000, 20000])
        self.assertEqual(n, 9)
        self.assertEqual([f for f in findings if f[0] != "INFO"], [])

    def test_planted_defects_are_found(self):
        import make_broken
        from render_kit.lint import lint
        broken = make_broken.plant(TMP / "demo" / "test.qgz", TMP / "demo" / "broken.qgz")
        findings, _ = lint(broken, "EPSG:32113", [3000, 20000])
        rules = {f[1] for f in findings}
        self.assertTrue({"R2", "R4", "R5", "R6", "R7", "R8"} <= rules, rules)
        by_rule = {f[1]: f[2] for f in findings}
        self.assertEqual(by_rule["R5"], "Buildings")
        self.assertEqual(by_rule["R8"], "Streams")


class Suite(unittest.TestCase):
    def manifest(self, project, name):
        m = TMP / name / "suite.json"
        m.parent.mkdir(exist_ok=True)
        m.write_text(json.dumps({"project": str(project), "size": [400, 300], "tolerance": 0.002,
                                 "views": [{"name": "center", "theme": "Base map",
                                            "center": [528000, 519500], "radius": 600}]}))
        return m

    def test_every_layer_draws_and_a_change_is_caught(self):
        from qgis.core import QgsProject
        from render_kit import suite
        m = self.manifest(TMP / "demo" / "test.qgz", "suite")
        out, results, bad = suite.run(m, out=TMP / "suite" / "run1")
        self.assertEqual(bad, 0, results)
        smoke = [r for r in results if r[1].startswith("smoke/")]
        self.assertEqual(len(smoke), 9)
        self.assertTrue((out / "contact_sheet.png").exists())
        suite.bless(out, m.parent / "baseline")

        # same project again: no change
        _, results, bad = suite.run(m, out=TMP / "suite" / "run2")
        self.assertEqual(bad, 0, results)

        # widen the local streets and save a copy: the view must fail with a diff strip
        project = QgsProject.instance()
        roads = project.mapLayersByName("Roads")[0]
        for rule in roads.renderer().rootRule().children():
            if rule.label() == "Local street":
                rule.symbol().setWidth(1.2)
        changed = TMP / "demo" / "wider.qgz"
        project.write(str(changed))
        shutil.copytree(m.parent / "baseline", TMP / "suite2" / "baseline")
        m2 = self.manifest(changed, "suite2")
        out, results, bad = suite.run(m2, out=TMP / "suite2" / "run")
        self.assertIn(("CHANGED", "views/center"), [(r[0], r[1]) for r in results])
        self.assertTrue((out / "changed" / "center.png").exists())


class Figure(unittest.TestCase):
    def test_counts_legend_and_claims(self):
        from render_kit.figure import build
        from render_kit.render import open_project
        project = open_project(TMP / "demo" / "test.qgz")
        fig = {"id": "t", "title": "Testville", "theme": "Streets and parcels", "center": [528000, 519500],
               "width": 1600, "subtitle": "{n_buildings} buildings", "asserts": {"n_buildings": [100, 100]},
               "legend": ["Roads", "Buildings", "Water"]}
        png, facts, bad, subtitle = build(project, fig, TMP / "fig")
        self.assertTrue(png.exists())
        self.assertEqual(facts["n_buildings"], 100)
        self.assertEqual(bad, [])
        self.assertEqual(subtitle, "100 buildings")
        fig["asserts"] = {"n_buildings": [500, None]}
        _, _, bad, _ = build(project, fig, TMP / "fig")
        self.assertEqual(bad, ["n_buildings"])


if __name__ == "__main__":
    unittest.main()
