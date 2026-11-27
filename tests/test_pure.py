"""Checks that need no QGIS: color tokens, coordinate labels, scale-bar steps, claim bounds, pixel arithmetic."""

import unittest

import numpy as np

from render_kit import sheets
from render_kit.figure import check, dms, nice
from render_kit.style import TOKENS, check_tokens, contrast


class Tokens(unittest.TestCase):
    def test_every_text_pair_is_readable(self):
        failing = [(pair, round(ratio, 2)) for pair, ratio, minimum, ok in check_tokens() if not ok]
        self.assertEqual(failing, [])

    def test_contrast_extremes(self):
        self.assertAlmostEqual(contrast("#000000", "#ffffff"), 21.0, places=2)
        self.assertAlmostEqual(contrast(TOKENS["paper"], TOKENS["paper"]), 1.0)


class Labels(unittest.TestCase):
    def test_dms(self):
        self.assertEqual(dms(35.687, "N", "S"), "35°41′13″ N")
        self.assertEqual(dms(-105.9378, "E", "W"), "105°56′16″ W")

    def test_dms_carries_rounded_seconds(self):
        self.assertEqual(dms(35.99999, "N", "S"), "36°00′00″ N")

    def test_nice_scale_step(self):
        self.assertEqual(nice(0.3, [0.1, 0.25, 0.5]), 0.25)
        self.assertEqual(nice(0.01, [0.1, 0.25]), 0.1)


class Claims(unittest.TestCase):
    def test_bounds(self):
        facts = {"n_buildings": 120, "n_parcels": 0}
        self.assertEqual(check({"n_buildings": [100, None]}, facts), [])
        self.assertEqual(check({"n_buildings": [None, 50]}, facts), ["n_buildings"])
        self.assertEqual(check({"n_parcels": [1, None]}, facts), ["n_parcels"])

    def test_unknown_fact_fails(self):
        self.assertEqual(check({"n_roads": [1, None]}, {}), ["n_roads"])


class Pixels(unittest.TestCase):
    def setUp(self):
        self.a = np.full((10, 20, 3), 255, dtype=np.uint8)

    def test_identical(self):
        self.assertEqual(sheets.changed_fraction(self.a, self.a.copy()), 0.0)

    def test_small_shifts_are_noise(self):
        b = self.a.copy()
        b[:, :, 0] -= sheets.PIXEL_DELTA  # exactly at the threshold: not a change
        self.assertEqual(sheets.changed_fraction(self.a, b), 0.0)

    def test_quarter_changed(self):
        b = self.a.copy()
        b[:5, :10] = 0
        self.assertAlmostEqual(sheets.changed_fraction(self.a, b), 0.25)

    def test_size_change_counts_as_full_change(self):
        self.assertEqual(sheets.changed_fraction(self.a, self.a[:5]), 1.0)

    def test_inked(self):
        b = self.a.copy()
        self.assertEqual(sheets.inked(b), 0)
        b[2, 3] = (0, 0, 0)
        self.assertEqual(sheets.inked(b), 1)

    def test_overprint_marks_only_the_mask(self):
        mask = np.zeros((10, 20), dtype=bool)
        mask[0, 0] = True
        out = sheets.overprint(np.zeros_like(self.a), mask)
        self.assertEqual(tuple(out[0, 0]), (0xA2, 0x3B, 0xD6))
        self.assertNotEqual(tuple(out[1, 1]), (0xA2, 0x3B, 0xD6))


if __name__ == "__main__":
    unittest.main()
