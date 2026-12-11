"""Hard-surface form helpers (vb.mesh bevel=, vb.tube, vb.loft, vb.stamp, vb.knurl, vb.rivets) in a real headless
Blender. VIBEBLEND_BLENDER=... python -m unittest tests.test_forms -v"""
import unittest

from tests._blender import BlenderCase

# vertex coordinates of an object as rounded lists (local space)
CO = ("import numpy as np\n"
      "def co(n):\n"
      "    me = bpy.data.objects[n].data\n"
      "    a = np.empty(len(me.vertices) * 3); me.vertices.foreach_get('co', a)\n"
      "    return a.reshape(-1, 3)\n"
      "import bpy\n")


class Forms(BlenderCase):

    def test_mesh_bevel_rounds_edges_keeps_dims(self):
        r = self.val("(tuple(round(d, 4) for d in o.dimensions), len(o.data.vertices), "
                     "all(p.use_smooth for p in o.data.polygons), round(max(e), 1))",
                     "import math, bmesh\n"
                     "o = vb.mesh('cube', 'B', dims=(0.4, 0.2, 0.1), bevel=0.01)\n"
                     "b = bmesh.new(); b.from_mesh(o.data)\n"
                     "e = [math.degrees(x.calc_face_angle(0)) for x in b.edges]")
        self.assertEqual(r[0], (0.4, 0.2, 0.1))                   # the bevel stays inside the box
        self.assertGreater(r[1], 8)
        self.assertTrue(r[2])                                     # bevel= shades smooth
        self.assertLessEqual(r[3], 30.1)                          # 3 segments: no edge sharper than 30 degrees
        r = self.val("(len(c.data.vertices), tuple(round(d, 4) for d in c.dimensions))",
                     "c = vb.mesh('cylinder', 'C', radius=0.02, depth=0.03, segments=16, bevel=0.002, "
                     "bevel_segments=2)")
        self.assertEqual(r, (16 * 6 + 2 * 0, (0.04, 0.04, 0.03)))   # rims beveled (2 x 3 rings), sides kept
        flat = self.val("all(p.use_smooth for p in vb.mesh('cube', 'F', bevel=0.1, smooth=False).data.polygons)")
        self.assertFalse(flat)

    def test_tube_fillet_handle(self):
        r = self.val("(o.type, tuple(round(d, 4) for d in o.dimensions), all(p.use_smooth for p in o.data.polygons),"
                     " 'U_vbcurve' in bpy.data.objects, len(bpy.data.curves))",
                     "import bpy\n"
                     "o = vb.tube([(-0.1, 0, 0), (-0.1, 0, 0.05), (0.1, 0, 0.05), (0.1, 0, 0)], 0.005, 'U', "
                     "fillet=0.015)")
        self.assertEqual(r[0], "MESH")
        self.assertEqual(r[1], (0.21, 0.01, 0.055))               # legs + radius, the bends stay inside
        self.assertTrue(r[2])
        self.assertFalse(r[3])                                    # the helper curve is gone
        self.assertEqual(r[4], 0)
        bend = self.val("round(max(abs(v.co.x) for v in o.data.vertices if v.co.z > 0.052), 4)",
                        "o = vb.tube([(-0.1, 0, 0), (-0.1, 0, 0.05), (0.1, 0, 0.05), (0.1, 0, 0)], 0.005, 'V', "
                        "fillet=0.015)")
        self.assertLess(bend, 0.1)                                # the top runs round into the legs, no mitre
        ring = self.val("tuple(round(d, 4) for d in vb.tube([(0, 0, 0), (0.1, 0, 0), (0.1, 0.1, 0), (0, 0.1, 0)], "
                        "0.002, 'R', closed=True, fillet=0.01).dimensions)")
        self.assertEqual(ring, (0.104, 0.104, 0.004))

    def test_loft_handle_tapers_swells_and_rolls_ends(self):
        # a hammer handle: butt swell, slim waist, rolled ends; monotone interpolation: the swell is the widest
        r = self.val("(tuple(round(d, 4) for d in o.dimensions), wx(0.17), all(p.use_smooth for p in o.data.polygons),"
                     " round(max(e), 1), nm, len(o.data.polygons))", CO + (
                         "import bmesh, math\n"
                         "o = vb.loft([(0, 0, z) for z in (0.0, 0.03, 0.17, 0.30)], [(0.034, 0.027), (0.036, 0.028), "
                         "(0.026, 0.019), (0.03, 0.022)], 'H', shape=2.4, side='X', bevel=0.004)\n"
                         "c = co('H')\n"
                         "def wx(z):\n"
                         "    s = c[np.abs(c[:, 2] - z) < 1e-6]\n"
                         "    return round(float(s[:, 0].max() - s[:, 0].min()), 4), round(float(s[:, 1].max() - "
                         "s[:, 1].min()), 4)\n"
                         "b = bmesh.new(); b.from_mesh(o.data)\n"
                         "e = [math.degrees(x.calc_face_angle(0)) for x in b.edges]\n"
                         "nm = all(x.is_manifold for x in b.edges)\n"))
        self.assertEqual(r[0], (0.036, 0.028, 0.3))       # width along side X; no overshoot past the stations
        self.assertEqual(r[1], (0.026, 0.019))            # every station is a ring
        self.assertTrue(r[2])
        self.assertLess(r[3], 30.0)                       # rolled ends: hardsurface leaves the loft as it is
        self.assertTrue(r[4])                             # closed: caps welded to the rings
        self.assertLess(r[5], 3000)

    def test_loft_curved_claw_keeps_width_and_morphs_shape(self):
        # a claw prong curving down in XZ: the width along Y stays Y (no twist); a round neck morphs into a square
        r = self.val("(round(cl.dimensions.y, 4), round(cl.dimensions.z, 3), corner(0.0), corner(0.04), n_flat, "
                     "n_bent, rolled)", CO + (
                         "import numpy as np\n"
                         "cl = vb.loft([(0, 0, 0), (0.03, 0, -0.002), (0.05, 0, -0.015), (0.06, 0, -0.035)], "
                         "[(0.012, 0.03), (0.012, 0.02), (0.011, 0.01), (0.009, 0.004)], 'Claw', shape=3, side='Y')\n"
                         "nk = vb.loft([(0, 0, 0), (0.04, 0, 0)], [0.02, (0.02, 0.02)], 'Neck', shape=[2, 8], "
                         "side='Y', segments=32, smooth=False, bevel=0)\n"
                         "rolled = len(vb.loft([(0, 0, 0), (0.04, 0, 0)], [0.02, 0.02], 'Knob', "
                         "smooth=False).data.polygons)\n"
                         "c = co('Neck')\n"
                         "def corner(x):\n"
                         "    s = c[np.abs(c[:, 0] - x) < 1e-6]\n"
                         "    return round(float(np.abs(s[:, 1] * s[:, 2]).max() * 4 / 0.02 ** 2), 2)\n"
                         "n_flat = len(nk.data.polygons)\n"
                         "n_bent = len(vb.loft([(0, 0, 0), (0.04, 0, 0), (0.08, 0, 0)], [0.02, 0.03, 0.02], 'Lathe', "
                         "smooth=False, caps=False).data.polygons)\n"))
        self.assertEqual(r[0], 0.012)
        self.assertGreater(r[1], 0.035)
        self.assertEqual(r[2], 0.5)                       # round: the corner at 45 degrees spans half the square
        self.assertGreater(r[3], 0.8)                     # shape 8: nearly a box
        self.assertEqual(r[4], 32 + 2 * 32)               # smooth=False: rings only at the stations, fan caps
        self.assertEqual(r[5], 2 * 32)                    # a lathe without caps: two bands
        self.assertEqual(r[6], (1 + 2 * 4) * 32 + 2 * 32)  # default bevel: both ends rolled in 4 rings (2 mm here)

    def test_loft_rolls_ends_by_their_slope(self):
        # a crowned striking face (the side already turns into the cap) and a blunt rod (a quarter round): no faces
        # without area, no edge sharper than 30 degrees, so hardsurface adds nothing
        r = self.val("stats('Crown') + stats('Rod') + (round(rod.dimensions.z, 4),)", (
            "import bmesh, math, bpy\n"
            "vb.loft([(x, 0, 0) for x in (-0.0745, -0.0738, -0.0728, -0.0717)], [0.012, 0.019, 0.0215, 0.0222], "
            "'Crown', bevel=0.0005)\n"
            "rod = vb.loft([(0, 0, 0), (0, 0, 0.1)], [0.02, 0.02], 'Rod', bevel=0.003)\n"
            "def stats(n):\n"
            "    b = bmesh.new()\n"
            "    b.from_mesh(bpy.data.objects[n].data)\n"
            "    r = (sum(1 for f in b.faces if f.calc_area() < 1e-10),\n"
            "         round(max(math.degrees(e.calc_face_angle(0)) for e in b.edges), 1))\n"
            "    b.free()\n"
            "    return r\n"))
        self.assertEqual(r[0], 0, r)
        self.assertLess(r[1], 30.0, r)
        self.assertEqual(r[2], 0, r)
        self.assertLess(r[3], 30.0, r)
        self.assertEqual(r[4], 0.1)                       # the round stays inside the length

    def test_loft_errors(self):
        r = self.val("errs", "errs = []\n"
                     "for kw in (dict(path=[(0, 0, 0)], sizes=[0.01]),"
                     " dict(path=[(0, 0, 0), (0, 0, 1)], sizes=[0.01] * 3),"
                     " dict(path=[(0, 0, 0), (0, 0, 1)], sizes=[0.01], side='Z'),"
                     " dict(path=[(0, 0, 0), (0, 0, 1)], sizes=[0.01], shape=[2, 3, 4])):\n"
                     "    try:\n        vb.loft(**kw)\n    except ValueError as e:\n        errs.append(str(e))\n")
        self.assertEqual(len(r), 4, r)
        self.assertIn("at least 2 points", r[0])
        self.assertIn("3 sizes for 2 path points", r[1])
        self.assertIn("runs along the path", r[2])
        self.assertIn("3 shapes for 2 path points", r[3])

    def test_stamp_panel_and_x(self):
        pre = CO + ("o = vb.mesh('cube', 'P_high', dims=(0.3, 0.15, 0.2), bevel=0.01, bevel_segments=4)\n"
                    "vb.stamp(o, '+Y', 'panel', depth=0.004, margin=0.03)\n"
                    "c = co('P_high')\n"
                    "f = c[np.abs(c[:, 0]) < 0.01]\n"
                    "mid = f[(np.abs(f[:, 2]) < 0.01) & (f[:, 1] > 0)]\n")
        r = self.val("(len(c) > 2000, round(float(mid[:, 1].max()), 4), round(float(c[:, 1].max()), 4), "
                     "round(float(c[:, 1].min()), 4))", pre)
        self.assertEqual(r, (True, 0.071, 0.075, -0.075))         # panel 4 mm in, the frame and -Y untouched
        r = self.val("(round(float(np.median(cen[:, 1])), 4), round(float(np.median(side[:, 1])), 4))",
                     CO + "o = vb.mesh('cube', 'X_high', dims=(0.3, 0.15, 0.4), bevel=0.01, bevel_segments=4)\n"
                     "vb.stamp(o, '+Y -Y', 'x', depth=0.005, margin=0.03, width=0.03)\n"
                     "c = co('X_high')\n"
                     "cen = c[(np.hypot(c[:, 0], c[:, 2]) < 0.008) & (c[:, 1] > 0)]\n"   # where the ridges cross
                     "side = c[(np.abs(c[:, 0] - 0.09) < 0.006) & (np.abs(c[:, 2]) < 0.006) & (c[:, 1] < 0)]\n")
        self.assertEqual(r, (0.075, -0.07))                       # ridge at the surface, panel 5 mm in (-Y too)

    def test_stamp_ribs_raised_and_along(self):
        r = self.val("(round(float(top[:, 2].max()), 4), round(float(ys[ys < 0].mean()), 3), "
                     "round(float(ys[ys > 0].mean()), 3), round(float(np.ptp(xs)), 2))",
                     CO + "o = vb.mesh('cube', 'L_high', dims=(0.3, 0.15, 0.04), bevel=0.005)\n"
                     "vb.stamp(o, '+Z', 'ribs', count=2, depth=-0.002, width=0.012, margin=0.03)\n"
                     "c = co('L_high')\n"
                     "top = c[c[:, 2] > 0.019]\n"
                     "ys, xs = top[top[:, 2] > 0.0215][:, 1], top[top[:, 2] > 0.0215][:, 0]\n")
        self.assertEqual(r[0], 0.022)                             # beads 2 mm proud
        self.assertAlmostEqual(r[1], -0.0225, delta=0.001)        # two beads, centred in the 45 mm half-width
        self.assertAlmostEqual(r[2], 0.0225, delta=0.001)
        self.assertEqual(r[3], 0.24)                              # along X, round ends inside the 0.24 m margin
        r = self.val("sorted(set(np.round(c[c[:, 2] > 0.0215][:, 0], 2).tolist()))",
                     CO + "o = vb.mesh('cube', 'A_high', dims=(0.3, 0.15, 0.04), bevel=0.005)\n"
                     "vb.stamp(o, '+Z', 'ribs', count=3, depth=-0.002, width=0.012, margin=0.03, along='Y')\n"
                     "c = co('A_high')\n")
        self.assertEqual(r, [-0.08, -0.0, 0.08])                  # three beads across, along Y

    def test_stamp_errors(self):
        for code, msg in (("vb.stamp(o, '+W')", "face '+W': use +X -X"),
                          ("vb.stamp(o, '+Z', 'dots')", "pattern 'dots': panel x ribs"),
                          ("vb.stamp(o, '+Z', margin=0.2)", "margin 0.2 m leaves nothing"),
                          ("vb.stamp(o, '+Z', 'ribs', along='Z')", "along='Z' is the face normal")):
            t = self.ex("o = vb.mesh('cube', 'E', dims=(0.3, 0.15, 0.04))\n" + code, ok=False)
            self.assertIn(msg, t)

    def test_knurl_ribs_fade_into_top(self):
        r = self.val("(round(float(rs.max()), 4), round(float(rs.min()), 4), round(float(top.max()), 4))",
                     CO + "o = vb.mesh('cylinder', 'K', radius=0.02, depth=0.03, segments=144, bevel=0.002, "
                     "bevel_segments=3)\n"
                     "vb.knurl(o, ribs=36, depth=0.001)\n"
                     "c = co('K')\n"
                     "side = c[np.abs(c[:, 2]) < 0.0131]\n"
                     "rs = np.hypot(side[:, 0], side[:, 1])\n"
                     "cap = c[c[:, 2] > 0.0149]\n"
                     "top = np.hypot(cap[:, 0], cap[:, 1])\n")
        self.assertEqual(r, (0.021, 0.02, 0.018))                 # ribs 1 mm proud, the flat top keeps its radius

    def test_rivets_domes_on_the_surface(self):
        r = self.val("(len(o.data.polygons) > 0, round(min(ys), 4), round(max(ys), 4), "
                     "tuple(round(d, 4) for d in o.dimensions), o.name)",
                     "o = vb.rivets([(0, -0.1, 0), (0.05, -0.1, 0)], 0.004, '-Y', name='Box_high_rivets')\n"
                     "ys = [v.co.y for v in o.data.vertices]\n")
        self.assertEqual(r[1:], (-0.102, -0.1, (0.058, 0.002, 0.008), "Box_high_rivets"))   # domes 2 mm out, -Y
        r = self.val("round(max(v.co.z for v in vb.rivets([(0, 0, 0.1)], 0.003, (0, 0, 1), height=1.0).data"
                     ".vertices), 4)")
        self.assertEqual(r, 0.103)
        r = self.val("max(math.degrees(e.calc_face_angle(0.0)) for e in b_.edges if len(e.link_faces) == 2)",
                     "import bmesh, math\nb_ = bmesh.new()\n"
                     "b_.from_mesh(vb.rivets([(0, 0, 0)], 0.005, '+Z', height=0.3).data)\n")
        self.assertLess(r, 30.0)   # a flat dome bends gently: hardsurface (edges over 30 deg) leaves it alone


if __name__ == "__main__":
    unittest.main()
