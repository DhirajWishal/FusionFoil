import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from Source.airfoil.database import read_dat
from Source.airfoil.profiles import NOSE, TAIL, section_outline


BLUNT_PROFILE = (
    (1.0, 0.012), (0.8, 0.035), (0.55, 0.07), (0.2, 0.07), (0.0, 0.0),
    (0.2, -0.048), (0.55, -0.04), (0.8, -0.022), (1.0, -0.012),
)


class FitPointTests(unittest.TestCase):
    def test_dat_count_includes_both_surface_rows_at_the_shared_nose(self):
        dat_text = "Lednicer test\n3 3\n\n0 0\n0.5 0.08\n1 0.01\n\n0 0\n0.5 -0.06\n1 -0.01\n"
        with TemporaryDirectory() as directory:
            path = Path(directory) / "test.dat"
            path.write_text(dat_text, encoding="utf-8")
            coordinates, row_count = read_dat(path)

        self.assertEqual(len(coordinates), 5)
        self.assertEqual(row_count, 6)
        points, _ = section_outline(coordinates, row_count, False, taper=True)
        self.assertEqual(len(set(points[:-1])), row_count)

    def test_tapered_profile_keeps_spacing_as_point_count_increases(self):
        for count in range(9, 122):
            with self.subTest(count=count):
                points, nose = section_outline(BLUNT_PROFILE, count, False, taper=True)
                self.assertEqual(len(points), count + 1)  # The seam appears at both ends.
                self.assertEqual((points[0], points[nose], points[-1]), (TAIL, NOSE, TAIL))
                self.assertEqual(len(set(points[:-1])), count)
                self.assertGreater(min(math.dist(a, b) for a, b in zip(points, points[1:])), 0.003)
                self.assertTrue(all(point[0] < 1.0 for point in points[1:-1]))
                self.assertLessEqual(max(y for _, y in points), max(y for _, y in BLUNT_PROFILE))
                self.assertGreaterEqual(min(y for _, y in points), min(y for _, y in BLUNT_PROFILE))

    def test_dense_taper_approaches_the_seam_from_both_surfaces(self):
        points, _ = section_outline(BLUNT_PROFILE, 121, False, taper=True)
        for step in range(1, 7):
            upper, lower = points[step], points[-1 - step]
            self.assertGreater(upper[1], 0.0)
            self.assertLess(lower[1], 0.0)
            self.assertLess(upper[1], points[step + 1][1])
            self.assertGreater(lower[1], points[-2 - step][1])

    def test_preserve_mode_keeps_original_blunt_endpoints(self):
        for flipped in (False, True):
            points, _ = section_outline(BLUNT_PROFILE, 121, flipped)
            self.assertEqual(points[1], BLUNT_PROFILE[0])
            self.assertEqual(points[-2], BLUNT_PROFILE[-1])


if __name__ == "__main__":
    unittest.main()
