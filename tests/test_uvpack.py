"""Rectangle packer for UV islands (game/uvpack.py), without Blender: python -m unittest tests.test_uvpack -v"""
import importlib.util
import math
import os
import random
import unittest

PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src", "vibeblend", "blender_addon",
                    "game", "uvpack.py")
_spec = importlib.util.spec_from_file_location("vb_uvpack", PATH)
uvpack = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(uvpack)


def boxes(rects, s, places):
    out = []
    for (w, h), (x, y, turned) in zip(rects, places):
        ww, hh = (h, w) if turned else (w, h)
        out.append((x, y, x + ww * s, y + hh * s))
    return out


class Pack(unittest.TestCase):
    def check_layout(self, rects, margin):
        s, places = uvpack.pack(rects, margin)
        self.assertIsNotNone(places)
        bx = boxes(rects, s, places)
        for i, a in enumerate(bx):  # half a margin to the border, a full one between islands
            self.assertGreaterEqual(min(a[0], a[1]), margin / 2 - 1e-9, a)
            self.assertLessEqual(max(a[2], a[3]), 1 - margin / 2 + 1e-9, a)
            for b in bx[:i]:
                apart = (a[0] >= b[2] + margin - 1e-9 or b[0] >= a[2] + margin - 1e-9
                         or a[1] >= b[3] + margin - 1e-9 or b[1] >= a[3] + margin - 1e-9)
                self.assertTrue(apart, (a, b))
        return s

    def test_panels_and_small_parts(self):  # a prop: a few large panels and many small parts
        rng = random.Random(1)
        rects = ([(1.475, 0.645)] * 2 + [(0.82, 0.645)] * 2 + [(1.475, 0.82)] * 2 + [(1.49, 0.41)] * 4
                 + [(rng.uniform(0.01, 0.2), rng.uniform(0.01, 0.1)) for _ in range(140)])
        s = self.check_layout(rects, 32 / 4096)
        self.assertGreater(sum(w * h for w, h in rects) * s * s, 0.8)  # Blender's AABB packer: about 0.6

    def test_single_island_fills_the_tile(self):
        s = self.check_layout([(2.0, 1.0)], 0.01)
        self.assertAlmostEqual(2.0 * s, 0.99, places=3)

    def test_turns_a_tall_strip(self):
        s, places = uvpack.pack([(0.1, 3.0), (3.0, 0.1)], 0.0)
        self.assertGreater(s * 3.0, 0.95)
        self.assertNotEqual(places[0][2], places[1][2])  # one of them lies turned

    def test_empty(self):
        self.assertEqual(uvpack.pack([], 0.01), (0.0, None))

    def test_many_islands_stay_with_blender(self):  # about cubic in the island count: 1024 islands took 212 s
        rng = random.Random(2)
        rects = [(rng.uniform(0.002, 0.08), rng.uniform(0.002, 0.08)) for _ in range(uvpack.MAX_ISLANDS + 1)]
        self.assertEqual(uvpack.pack(rects, 0.004), (0.0, None))
        self.assertIsNotNone(uvpack.pack(rects[:uvpack.MAX_ISLANDS // 4], 0.004)[1])


class MinRect(unittest.TestCase):
    def test_axis_aligned_stays(self):
        a, (x0, y0), w, h = uvpack.min_rect([(0, 0), (2, 0), (2, 1), (0, 1)])
        self.assertEqual((a, x0, y0, w, h), (0.0, 0.0, 0.0, 2.0, 1.0))

    def test_rotated_rectangle(self):
        c, s = math.cos(0.3), math.sin(0.3)
        pts = [(x * c - y * s, x * s + y * c) for x, y in ((0, 0), (3, 0), (3, 1), (0, 1))]
        _a, _c, w, h = uvpack.min_rect(pts)
        self.assertAlmostEqual(w * h, 3.0, places=6)


if __name__ == "__main__":
    unittest.main()
