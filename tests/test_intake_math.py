"""Intake maths without Blender (game/orient.py, game/sizes.py, game/delight.py):
python -m unittest tests.test_intake_math -v"""
import importlib.util
import os
import re
import unittest

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GAME = os.path.join(ROOT, "src", "vibeblend", "blender_addon", "game")


def _load(name):
    spec = importlib.util.spec_from_file_location("vb_" + name, os.path.join(GAME, name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


orient = _load("orient")
sizes = _load("sizes")
REAL_PROPS = os.path.join(ROOT, "skills", "blender", "reference", "real-props.md")
FACES = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5), (2, 3, 7),
         (2, 7, 6), (3, 0, 4), (3, 4, 7)]
YUP = np.array([[1.0, 0, 0], [0, 0, 1.0], [0, -1.0, 0]])     # truth +Z -> file +Y, truth -Y -> file +Z


def box_tri(sx=1.0, sy=0.6, sz=0.5, z0=0.0, cx=0.0):
    x, y = sx / 2, sy / 2
    v = np.array([[cx - x, -y, z0], [cx + x, -y, z0], [cx + x, y, z0], [cx - x, y, z0],
                  [cx - x, -y, z0 + sz], [cx + x, -y, z0 + sz], [cx + x, y, z0 + sz], [cx - x, y, z0 + sz]])
    return v[np.array(FACES)]


def pyramid_tri(b=1.0, h=0.8):
    v = np.array([[-b / 2, -b / 2, 0], [b / 2, -b / 2, 0], [b / 2, b / 2, 0], [-b / 2, b / 2, 0], [0, 0, h]])
    return v[np.array([(0, 2, 1), (0, 3, 2), (0, 1, 4), (1, 2, 4), (2, 3, 4), (3, 0, 4)])]


def lamp_tri():
    return np.concatenate([box_tri(0.3, 0.3, 0.02), box_tri(0.02, 0.02, 0.5, 0.02), box_tri(0.2, 0.2, 0.1, 0.45)])


def car_tri():  # symmetric about the plane y=0: its front is +X or -X, not -Y
    return np.concatenate([box_tri(1.0, 0.4, 0.3), box_tri(0.2, 0.2, 0.15, 0.0, 0.6)])


def cylinder_tri(r=0.1, h=2.0, n=12, yaw=0.0):
    a = np.radians(yaw) + 2 * np.pi * np.arange(n) / n
    ring = np.stack([r * np.cos(a), r * np.sin(a)], axis=1)
    t = []
    for i in range(n):
        p, q = ring[i], ring[(i + 1) % n]
        a0, a1, b0, b1 = [*p, 0], [*q, 0], [*p, h], [*q, h]
        t += [[a0, a1, b1], [a0, b1, b0], [[0, 0, 0], a1, a0], [[0, 0, h], b0, b1]]
    return np.array(t, float)


def chair_tri():  # square seat, four legs, backrest on the +Y side
    parts = [box_tri(0.5, 0.5, 0.05, 0.45)]
    for sx in (-0.22, 0.22):
        for sy in (-0.22, 0.22):
            parts.append(box_tri(0.05, 0.05, 0.45) + [sx, sy, 0])
    parts.append(box_tri(0.5, 0.04, 0.5, 0.5) + [0, 0.23, 0])
    return np.concatenate(parts)


def sphere_tri(n=24, m=12, r=0.5):
    th, ph = np.linspace(0, np.pi, m + 1), np.linspace(0, 2 * np.pi, n + 1)
    P = np.array([[[r * np.sin(t) * np.cos(f), r * np.sin(t) * np.sin(f), r * np.cos(t)] for f in ph] for t in th])
    t = []
    for i in range(m):
        for j in range(n):
            t += [[P[i, j], P[i + 1, j], P[i + 1, j + 1]], [P[i, j], P[i + 1, j + 1], P[i, j + 1]]]
    return np.array(t)


def rot(R, tri):
    return tri @ np.asarray(R).T


def random_rotation(rng):
    q = rng.normal(size=4)
    w, x, y, z = q / np.linalg.norm(q)
    return np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                     [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                     [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])


class Orient(unittest.TestCase):
    def test_upright_stays(self):  # Review Focus 1
        for tri in (pyramid_tri(), lamp_tri(), box_tri()):
            f = orient.frame(tri)
            np.testing.assert_allclose(f["R"], np.eye(3), atol=1e-9)
            self.assertEqual((f["up"], f["front"], f["aligned"]), ("+Z", "-Y", False))

    def test_round_and_square_footprints_are_not_spun(self):  # the front is never turned automatically
        for tri in (cylinder_tri(), cylinder_tri(0.03), cylinder_tri(yaw=20.0), cylinder_tri(yaw=37.0), chair_tri(),
                    sphere_tri() + [0, 0, 0.5]):
            f = orient.frame(tri)
            np.testing.assert_allclose(f["R"], np.eye(3), atol=1e-9)
            self.assertEqual((f["up"], f["front"], f["aligned"]), ("+Z", "-Y", False))

    def test_flipped_winding_keeps_the_upright_crate(self):
        tri = box_tri().copy()
        tri[::2] = tri[::2, ::-1]
        f = orient.frame(tri)
        np.testing.assert_allclose(f["R"], np.eye(3), atol=1e-9)
        self.assertEqual(f["up"], "+Z")

    def test_no_area(self):
        with self.assertRaisesRegex(ValueError, "no area"):
            orient.frame(np.zeros((3, 3, 3)))

    def test_box_reports_the_tie(self):
        self.assertIn("-Z", orient.frame(box_tri())["ties"])
        self.assertEqual(orient.frame(pyramid_tri())["ties"], [])

    def test_upside_down_object_stays_and_names_the_candidate(self):  # no automatic 180 degree turn (Task 11 ruling)
        f = orient.frame(pyramid_tri() * np.array([1.0, 1.0, -1.0]))
        np.testing.assert_allclose(f["R"], np.eye(3), atol=1e-9)
        self.assertEqual(f["up"], "+Z")
        self.assertIn("-Z", f["ties"])
        g = orient.frame(pyramid_tri() * np.array([1.0, 1.0, -1.0]), up="-Z")   # only an explicit up= turns it over
        self.assertEqual(g["up"], "-Z")

    def test_lying_shapes_stand_up(self):
        for tri in (pyramid_tri(), lamp_tri()):
            f = orient.frame(rot(YUP, tri))
            self.assertEqual(f["up"], "+Y")
            np.testing.assert_allclose(np.asarray(f["R"]) @ YUP, np.eye(3), atol=1e-9)   # front restored too

    def test_random_rotations_recover_up(self):  # spec: random rotations with a fixed seed
        rng = np.random.default_rng(7)
        for tri in (pyramid_tri(), lamp_tri()):
            for _ in range(10):
                R0 = random_rotation(rng)
                if R0[2, 2] <= -orient.ANTIPODE_Z:  # nearly upside down: its antipode is no candidate (Task 11 ruling)
                    f = orient.frame(rot(R0, tri))
                    Rf = np.asarray(f["R"])
                    np.testing.assert_allclose(Rf @ Rf.T, np.eye(3), atol=1e-9)    # a valid frame
                    self.assertAlmostEqual(np.linalg.det(Rf), 1.0)
                    self.assertGreater((Rf.T @ [0, 0, 1.0])[2], -orient.ANTIPODE_Z)    # the chosen up is not the antipode
                    continue
                f = orient.frame(rot(R0, tri))
                self.assertTrue(f["aligned"])
                self.assertGreater((np.asarray(f["R"]) @ R0)[2, 2], np.cos(np.radians(1.0)), f["scores"])

    def test_overrides(self):
        f = orient.frame(rot(YUP, box_tri()), up="+Y")
        np.testing.assert_allclose(np.asarray(f["R"]) @ YUP, np.eye(3), atol=1e-9)
        self.assertEqual(f["front"], "+Z")
        f = orient.frame(box_tri(), front="+X")
        np.testing.assert_allclose(np.asarray(f["R"]) @ [1.0, 0, 0], [0, -1.0, 0], atol=1e-9)
        for bad in ({"up": "Y"}, {"front": "+Z"}):
            with self.assertRaises(ValueError):
                orient.frame(box_tri(), **bad)

    def test_mirror_plane_hints_the_front(self):
        self.assertEqual(orient.frame(car_tri())["front_hint"], "+X|-X")
        crate = np.concatenate([box_tri(), box_tri(0.9, 0.04, 0.08, 0.21)  - [0, 0.32, 0]])
        self.assertIsNone(orient.frame(crate)["front_hint"])

    def test_symmetric_cylinder_tilted_stays_upright(self):  # equal scores: the side nearest the file +Z wins
        for deg in (8, 15, 25, 35):
            a = np.radians(deg)
            R0 = np.array([[1.0, 0, 0], [0, np.cos(a), -np.sin(a)], [0, np.sin(a), np.cos(a)]])
            f = orient.frame(rot(R0, cylinder_tri()))
            self.assertGreater((np.asarray(f["R"]) @ R0)[2, 2], 0.99, (deg, f["scores"]))


class Sizes(unittest.TestCase):
    def test_table_matches_real_props(self):  # the table stays in step with real-props.md
        with open(REAL_PROPS, encoding="utf-8") as f:
            lines = f.read().split("## Real measures", 1)[1].splitlines()
        for words, (m, row) in sizes.SIZES.items():
            line = next((l for l in lines if l.startswith(f"| {row} |")), None)
            self.assertIsNotNone(line, row)
            self.assertIn(round(m * 1000), [round(float(x)) for x in re.findall(r"\d+(?:\.\d+)?", line)], row)

    def test_lookup(self):
        self.assertEqual(sizes.lookup("JerryCan_02"), ("jerry can 20 l", 0.47))
        self.assertEqual(sizes.lookup("modern_arm_chair_01")[0], "chair")
        self.assertIsNone(sizes.lookup("Sledge"))

    def test_decide(self):
        d = sizes.decide([1.0, 0.64, 0.56], height_m=0.28)
        self.assertEqual((round(d["factor"], 6), d["how"], d["notes"]), (0.5, "height_m", []))
        d = sizes.decide([37.0, 23.68, 20.72], dims=(1.0, 0.64, 0.56))
        self.assertAlmostEqual(d["factor"], 1 / 37, places=6)
        self.assertEqual(d["notes"], [])
        self.assertTrue(sizes.decide([37.0, 23.68, 20.72], dims=(1.0, 0.64, 0.9))["notes"][0].startswith("dims_spread:"))
        d = sizes.decide([2.0, 0.7, 1.9], name="JerryCan", unit=True)
        self.assertEqual((d["how"], round(d["factor"], 4), d["notes"]), ("table:jerry can 20 l", 0.235, ["unit"]))
        d = sizes.decide([37.0, 23.7, 20.7])
        self.assertEqual((d["factor"], d["how"], d["notes"]), (1.0, "file", ["implausible"]))
        self.assertEqual(sizes.decide([2.3, 0.6, 0.6], name="chair")["notes"], ["table_far:chair:2.6"])

    def test_unit_cube(self):
        self.assertTrue(sizes.unit_cube([-1, -0.4, -0.7], [1, 0.4, 0.7]))
        self.assertTrue(sizes.unit_cube([-0.5, -0.2, -0.3], [0.5, 0.2, 0.3]))
        self.assertFalse(sizes.unit_cube([0, 0, 0], [1, 0.4, 0.7]))          # not centred
        self.assertFalse(sizes.unit_cube([-0.6, -0.2, -0.3], [0.6, 0.2, 0.3]))  # longest 1.2


delight = _load("delight")
bakemaps = _load("bakemaps")
WOOD, STEEL = np.array([0.45, 0.30, 0.18]), np.array([0.55, 0.56, 0.58])


class Delight(unittest.TestCase):
    def setUp(self):
        self.rng = np.random.default_rng(3)
        self.alb = np.where(self.rng.random((128, 128, 1)) < 0.5, WOOD, STEEL)
        self.ao = np.kron(self.rng.uniform(0.3, 1.0, (16, 16)), np.ones((8, 8)))
        self.mask = np.ones((128, 128), bool)

    def noisy(self, x):
        return x * (1 + 0.02 * self.rng.normal(size=x.shape))

    def test_recovers_and_removes_light(self):
        rgb = self.noisy(self.alb * self.ao[..., None])
        k, r, n = delight.fit(rgb, self.ao, self.mask)
        self.assertAlmostEqual(k, 1.0, delta=0.1)
        self.assertGreater(r, 0.9)
        self.assertEqual(delight.decide("auto", k, r), 1.0)
        out = delight.remove(rgb, self.ao, self.mask, k, 1.0)
        self.assertLess(np.quantile(np.abs(out - self.alb), 0.95), 0.03)

    def test_no_light_no_change(self):
        k, r, n = delight.fit(self.noisy(self.alb), self.ao, self.mask)
        self.assertLess(abs(r), 0.2)
        self.assertEqual(delight.decide("auto", k, r), 0.0)

    def test_dark_material_in_recesses_keeps_its_colour(self):  # spec risk: real colour in recesses
        alb = np.where(self.ao[..., None] < 0.6, np.array([0.12, 0.04, 0.02]), np.array([0.6, 0.6, 0.6]))
        k, r, n = delight.fit(self.noisy(alb), self.ao, self.mask)
        self.assertEqual(delight.decide("auto", k, r), 0.0)

    def test_strength_cap_and_mask(self):
        rgb, ao = np.full((2, 2, 3), 0.1), np.array([[0.5, 0.01], [0.1, 0.5]])
        mask = np.array([[True, True], [True, False]])
        out = delight.remove(rgb, ao, mask, 1.0, 0.5)
        self.assertAlmostEqual(out[0, 0, 0], 0.1 * 0.5 ** -0.5, places=6)
        self.assertEqual((out[0, 1, 0], out[1, 1, 0]), (0.1, 0.1))  # ao below AO_MIN, outside the mask
        self.assertAlmostEqual(delight.remove(rgb, ao, mask, 1.5, 1.0)[1, 0, 0], 0.1 * delight.GAIN_MAX, places=6)
        self.assertEqual((delight.decide(None, 1, 1), delight.decide(2.0, 0, 0)), (0.0, 1.0))

    def test_strength_guards_the_slope_in_one_place(self):
        self.assertEqual(delight.strength("auto", 1.0, 0.9), 1.0)
        self.assertEqual(delight.strength(0.7, 1.0, 0.0), 0.7)
        self.assertEqual(delight.strength(0.7, delight.K_MIN / 2, 0.9), 0.0)  # no slope: nothing to remove
        self.assertEqual(delight.strength(None, 1.0, 0.9), 0.0)


class MapNames(unittest.TestCase):
    def test_lit_and_conflict_keys_are_no_map_images(self):  # qaview and bake_compare read the first image
        files = {"lit:m_Body": "a", "conflict:m_Body": "b", "m_Body": "c", "m_Body.1002": "d"}
        self.assertEqual(bakemaps.map_names(files), ["m_Body", "m_Body.1002"])
        self.assertEqual(bakemaps.map_names({"lit:x": "a"}), [])


if __name__ == "__main__":
    unittest.main()
