"""Reimport comparison helpers without Blender (game/filecheck.py loaded by path)."""
import importlib.util
import os
import unittest

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_spec = importlib.util.spec_from_file_location(
    "vb_filecheck", os.path.join(ROOT, "src", "vibeblend", "blender_addon", "game", "filecheck.py"))
F = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(F)


class TangentCheck(unittest.TestCase):
    def test_zero_tangent_on_both_sides_is_equal(self):
        # a sliver triangle of a LOD: MikkTSpace writes (0, 0, 0) in Blender and in the file alike
        t = np.array([[1.0, 0, 0], [0, 0, 0]])
        deg, flips = F._tangent_check(t, t.copy(), np.array([1.0, 0.0]), np.array([1.0, 1.0]))
        self.assertEqual((deg, flips), (0.0, 0))

    def test_one_sided_zero_and_real_differences_count(self):
        ref = np.array([[1.0, 0, 0], [0, 1.0, 0], [1.0, 0, 0]])
        got = np.array([[0.0, 0, 0], [0, 1.0, 0], [0, 0, 1.0]])
        deg, flips = F._tangent_check(got, ref, np.array([1.0, -1.0, 1.0]), np.array([1.0, 1.0, 1.0]))
        self.assertAlmostEqual(deg, 90.0)
        self.assertEqual(flips, 1)


class BestCorner(unittest.TestCase):
    """GLB: corners with the same position, UV and normal but different tangents are separate file vertices."""
    rn = np.array([[0, 0, 1.0], [0, 0, 1.0], [0, 0, 1.0], [1.0, 0, 0]])
    rt = np.array([[1.0, 0, 0], [0, 1.0, 0], [0, 0, 0], [0, 1.0, 0]])
    sign = np.array([1.0, 1.0, 1.0, 1.0])

    def pick(self, n, t):
        data = {"n": np.array([n], dtype=float), "t": np.array([t], dtype=float)}
        return F._best_corner(0, [0, 1, 2, 3], data, self.rn, self.rt, self.sign)

    def test_equal_normals_pick_the_matching_tangent(self):
        self.assertEqual(self.pick([0, 0, 1], [0, 1, 0, 1]), 1)
        self.assertEqual(self.pick([0, 0, 1], [1, 0, 0, 1]), 0)

    def test_zero_tangent_matches_the_zero_corner(self):
        self.assertEqual(self.pick([0, 0, 1], [0, 0, 0, 1]), 2)

    def test_normal_comes_first(self):
        self.assertEqual(self.pick([1, 0, 0], [1, 0, 0, 1]), 3)


if __name__ == "__main__":
    unittest.main()
