"""Regenerate every picture in docs/ from the demo project (run fetch.py and build_project.py first).

    QT_QPA_PLATFORM=offscreen python3 demo/make_screenshots.py

  docs/img/downtown.png, city.png, county.png   the figures in demo/figures.json
  docs/img/contact_sheet.png                    the suite's smoke render of every layer
  docs/img/diff_strip.png                       the suite catching a style change: local streets widened
  docs/lint_example.txt                         the linter on demo/broken.qgz (six planted defects)
"""

import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "demo"))

import make_broken  # noqa: E402
from render_kit import figure, lint, suite  # noqa: E402
from render_kit.render import open_project, qgis_app  # noqa: E402

DEMO = ROOT / "demo"
IMG = ROOT / "docs" / "img"
SCALES = [3000, 20000, 350000]


def main():
    IMG.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="qrk_shots_"))
    with qgis_app():
        m = json.loads((DEMO / "figures.json").read_text())
        project = open_project(DEMO / m["project"])
        for fig in m["figures"]:
            png, facts, bad, subtitle = figure.build(project, fig, IMG, m.get("source", ""))
            if bad:
                raise SystemExit(f"ABORT: {fig['id']}: claim not supported {bad}")
            print(f"{png.name}: {subtitle}")

        man = tmp / "suite.json"
        spec = json.loads((DEMO / "suite.json").read_text())
        spec["project"] = str(DEMO / spec["project"])
        man.write_text(json.dumps(spec))
        out, results, bad = suite.run(man, out=tmp / "run1")
        if bad:
            raise SystemExit(f"ABORT: the demo suite fails on its own: {results}")
        shutil.copy(out / "contact_sheet.png", IMG / "contact_sheet.png")
        suite.bless(out, tmp / "baseline")

        # a realistic regression: someone widens local streets from 0.3 to 0.6 mm
        project = open_project(DEMO / "santa_fe.qgz")
        for rule in project.mapLayersByName("Roads")[0].renderer().rootRule().children():
            if rule.label() == "Local street":
                rule.symbol().setWidth(0.6)
        wider = DEMO / "_wider.qgz"  # beside the original, so its relative data paths still resolve
        project.write(str(wider))
        spec["project"] = str(wider)
        man.write_text(json.dumps(spec))
        out, results, _ = suite.run(man, out=tmp / "run2", only="plaza")
        wider.unlink()
        shutil.copy(out / "changed" / "plaza.png", IMG / "diff_strip.png")
        print("diff strip:", next(n for s, name, n in results if name == "views/plaza"))

        broken = make_broken.plant(DEMO / "santa_fe.qgz", DEMO / "broken.qgz")
        findings, n = lint.lint(broken, "EPSG:32113", SCALES)
        report = lint.report(broken.name, findings, n)
        (ROOT / "docs" / "lint_example.txt").write_text(
            f"$ python3 -m render_kit.lint demo/broken.qgz --crs EPSG:32113 --scales {' '.join(map(str, SCALES))}\n"
            + report + "\n")
        print(report)
    shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
