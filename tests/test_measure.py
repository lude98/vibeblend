"""vb.measure: gap, touching, overlap depth, containment and sizes between exact surfaces."""
import unittest

from tests._blender import BlenderCase


class Measure(BlenderCase):
    A = "vb.mesh('cube','A',size=1,loc=(0,0,0.5))\n"

    def test_gap(self):
        t = self.val("vb.measure('A', 'B')", self.A + "vb.mesh('cube','B',size=1,loc=(1.25,0,0.5))")
        self.assertIn("measure A to B: gap 250 mm | closest A (0.500, ", t)
        self.assertIn(" B (0.750, ", t)

    def test_touching(self):
        t = self.val("vb.measure('A', 'B')", self.A + "vb.mesh('cube','B',size=1,loc=(1.0,0,0.5))")
        self.assertTrue(t.startswith("measure A to B: touching at "), t)

    def test_overlap_depth_and_box_clearance(self):
        t = self.val("vb.measure('A', 'B')", self.A + "vb.mesh('cube','B',size=1,loc=(0.9,0.1,0.6))")
        self.assertIn("overlap 100 mm deep", t)
        self.assertIn("boxes clear if A moves -X 100 mm", t)

    def test_box_clearance_when_one_box_spans_the_other(self):  # nail through a board: X/Y overlap is the nail's width
        t = self.val("vb.measure('Board', 'Nail')",
                     "vb.mesh('cube','Board',size=1,loc=(0,0,0.5)); "
                     "vb.mesh('cylinder','Nail',radius=0.02,depth=0.6,loc=(0,0,1.1))")
        self.assertTrue(t.endswith("| boxes clear if Board moves -Z 200 mm"), t)

    def test_shared_faces_overlap_has_no_depth(self):
        t = self.val("vb.measure('A', 'B')", self.A + "vb.mesh('cube','B',size=1,loc=(0.9,0,0.5))")
        self.assertIn("overlap, depth unknown (shared faces) | boxes clear if A moves -X 100 mm", t)

    def test_inside(self):
        t = self.val("vb.measure('Small', 'Big')",
                     "vb.mesh('cube','Big',size=1,loc=(0,0,0.5)); vb.mesh('cube','Small',size=0.2,loc=(0,0,0.5))")
        self.assertEqual(t, "measure Small to Big: Small is inside Big, 400 mm from its surface")

    def test_crossed_rods_gap_between_edges(self):  # closest points lie mid-edge, not on vertices
        t = self.val("vb.measure('RodX', 'RodY')",
                     "vb.mesh('cylinder','RodX',radius=0.1,depth=1,rot=(0,90,0))\n"
                     "vb.mesh('cylinder','RodY',radius=0.1,depth=1,rot=(90,0,0),loc=(0,0,0.25))")
        self.assertIn("gap 50 mm", t)

    def test_one_object(self):
        t = self.val("vb.measure('Box')", "vb.mesh('cube','Box',size=1,scale=(2,1,0.5),loc=(0,0,0.25))")
        self.assertEqual(t, "measure Box: dims 2 x 1 x 0.5 m | volume 1 m3 | area 7 m2 | "
                            "box (-1.000, -0.500, 0.000) .. (1.000, 0.500, 0.500)")
        self.assertIn("volume - (open) | area 4 m2", self.val("vb.measure('Sheet')", "vb.mesh('plane','Sheet',size=2)"))

    def test_beyond_the_doctor_cap(self):  # 81,920 faces: the doctor's BVH stops at 40,000
        t = self.val("vb.measure('Ball', 'Lid')",
                     "vb.mesh('ico','Ball',radius=1,subdiv=7); vb.mesh('cube','Lid',size=1,loc=(0,0,2))")
        self.assertIn("gap 500 mm", t)

    def test_points_and_bad_input_are_one_line(self):
        self.ex(self.A + "vb.light('POINT', loc=(0,0,3), name='Bulb')")
        self.assertEqual(self.val("vb.measure('Bulb')"), "measure Bulb: LIGHT at (0.000, 0.000, 3.000), no geometry")
        self.assertIn("gap 2 m", self.val("vb.measure('Bulb', 'A')"))
        self.assertEqual(self.val("vb.measure('A', 'A')"), "measure: A given twice (measure two different objects)")
        t = self.val("vb.measure('Nope')")
        self.assertTrue(t.startswith("measure"), t)
        self.assertEqual(len(t.splitlines()), 1, t)
        self.assertTrue(self.val("vb.measure('Nope')").startswith("measure: no object 'Nope'"))


if __name__ == "__main__":
    unittest.main()
