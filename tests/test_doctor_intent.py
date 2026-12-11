"""Intent on objects: vb_ok / vb.intend keeps the doctor quiet about deliberate overlaps, flying and hidden parts."""
import unittest

from tests._blender import BlenderCase

# Pad: with two things the scene's one collection counts as a single model and its small overlaps as joints
FLOOR = "vb.mesh('plane','Floor',size=10); vb.mesh('cube','Pad',size=1,loc=(4,4,0.5))\n"
NAIL = FLOOR + "vb.mesh('cube','Board',size=1,loc=(0,0,0.5)); vb.mesh('cylinder','Nail',radius=0.02,depth=0.6,loc=(0,0,1.1))\n"


class Intent(BlenderCase):
    def test_overlap_intent_moves_the_pair_into_the_note(self):
        self.ex(NAIL)
        self.assertRegex(self.val("vb.check()"),
                         r"(Board intersects Nail|Nail intersects Board).*intended: vb\.intend\('\w+', 'overlap'\)")
        self.assertEqual(self.val("vb.intend('Nail', 'overlap')"),
                         "intend Nail: overlap (vb.check skips it; vb.intend('Nail') clears)")
        t = self.val("vb.check()")
        self.assertNotIn("intersects", t)
        self.assertIn("note: intended (vb_ok), not reported: Board overlaps Nail at (0.00, 0.00, 0.90)", t)

    def test_quick_check_after_a_call_is_silent(self):
        self.ex(NAIL)
        self.assertIn("intersects", self.ex("D.objects['Nail'].location.z = 1.05"))
        self.ex("vb.intend('Nail', 'overlap')")
        r = self.ex("D.objects['Nail'].location.z = 1.1")
        self.assertNotIn("intersects", r)
        self.assertNotIn("note:", r)

    def test_float_intent_on_a_parent_covers_its_children(self):
        self.ex(FLOOR + "rig = bpy.data.objects.new('KiteRig', None); C.scene.collection.objects.link(rig); rig.location = (0, 0, 3); C.view_layer.update()\n"
                "s = vb.mesh('cube','Sail',size=0.5,loc=(0,0,3)); s.parent = rig; s.matrix_parent_inverse = rig.matrix_world.inverted()")
        self.assertIn("Sail floats 2.75m above Floor", self.val("vb.check()"))
        self.ex("vb.intend('KiteRig', 'float')")
        t = self.val("vb.check()")
        self.assertNotIn("floats 2.75m", t)
        self.assertIn("Sail floats at (0.00, 0.00, 2.75)", t)

    def test_an_intent_hides_only_its_kind(self):
        self.ex(FLOOR + "vb.mesh('cylinder','Pole',radius=0.05,depth=3,loc=(0,0,1.5)); vb.mesh('cube','Balloon',size=0.5,loc=(0,0,3))\n"
                "vb.intend('Balloon', 'float')")
        self.assertRegex(self.val("vb.check()"), r"(Balloon intersects Pole|Pole intersects Balloon)")

    def test_sink_and_inside_intents(self):
        self.ex(FLOOR + "vb.mesh('cube','Post',size=0.2,loc=(2,0,0)); vb.mesh('cube','Crate',loc=(0,0,1)); "
                "vb.mesh('cube','Inner',size=0.5,loc=(0,0,1))")
        t = self.val("vb.check()")
        self.assertIn("Post sinks 0.1m into Floor", t)
        self.assertIn("Inner is inside Crate (hidden?) -> intended: vb.intend('Inner', 'inside')", t)
        self.ex("vb.intend('Post', 'overlap'); vb.intend('Inner', 'inside')")
        t = self.val("vb.check()")
        self.assertNotIn("sinks 0.1m", t)
        self.assertNotIn("is inside", t)
        self.assertIn("Post sinks into Floor at (2.00, 0.00, -0.10)", t)
        self.assertIn("Inner inside Crate at (0.00, 0.00, 1.00)", t)

    def test_intend_validates_and_clears(self):
        self.ex("vb.mesh('cube','Nail')")
        self.assertIn("overlap, float, inside", self.ex("vb.intend('Nail', 'flaot')", ok=False))
        self.ex("vb.intend('Nail', 'float', 'overlap')")
        self.assertEqual(self.val("D.objects['Nail']['vb_ok']"), "float,overlap")
        self.assertEqual(self.val("vb.intend('Nail')"), "intend Nail: cleared")
        self.assertIsNone(self.val("D.objects['Nail'].get('vb_ok')"))

    def test_intend_with_nothing_selected_is_one_line(self):
        self.ex("vb.mesh('cube','Nail')")
        self.assertEqual(self.val("vb.intend('Bolt*', 'overlap')"), "intend: no objects match")
        self.assertEqual(self.val("vb.intend([], 'float')"), "intend: no objects match")

    def test_intend_reply_names_every_object_it_marked(self):
        self.ex("vb.mesh('cube','Nail'); vb.mesh('cube','Bolt'); vb.mesh('cube','Screw')")
        self.assertEqual(self.val("vb.intend(['Nail', 'Bolt'], 'float')"),
                         "intend Nail, Bolt: float (vb.check skips them; vb.intend(['Nail', 'Bolt']) clears)")
        self.assertEqual(self.val("vb.intend('*', 'float')"),
                         "intend Bolt, Nail, Screw: float (vb.check skips them; vb.intend(['Bolt', 'Nail', 'Screw']) clears)")


if __name__ == "__main__":
    unittest.main()
