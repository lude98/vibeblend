"""Scene doctor: contact by surface distance, loose pieces inside one mesh, coplanar same-facing faces (z-fighting)."""
import unittest

from tests._blender import BlenderCase

# a 1 m box open at the top (z 0..1, the top face deleted): things inside its bounding box need not touch it
BOWL = ("b = vb.mesh('cube','Bowl',size=1,loc=(0,0,0.5))\n"
        "import bmesh\nbm_ = bmesh.new(); bm_.from_mesh(b.data)\n"
        "bmesh.ops.delete(bm_, geom=[f for f in bm_.faces if f.normal.z > 0.9], context='FACES')\n"
        "bm_.to_mesh(b.data); bm_.free()\n")
FLOOR = "vb.mesh('plane','Floor',size=10)\n"
# three spheres (512 faces each, 1984 loops: the numpy island path) joined into one object, 1.1 m apart at the closest
CLOUDS = "ps = [vb.mesh('uvsphere',f'C{i}',radius=0.3+0.1*i,loc=(i*2,0,5)) for i in range(3)]\nvb.join(ps,'Clouds')\n"


class SurfaceContact(BlenderCase):
    def test_part_inside_a_bowl_touching_nothing(self):
        self.ex(BOWL + "vb.mesh('cube','Cup',size=0.3,loc=(0,0,0.4))")           # 25 cm above the bowl's bottom
        t = self.val("vb.check()")
        self.assertIn("Cup touches nothing: 250 mm from Bowl", t)

    def test_cup_on_the_bowl_bottom_is_fine(self):
        self.ex(BOWL + "vb.mesh('cube','Cup',size=0.3,loc=(0,0,0.15))")
        self.assertNotIn("Cup", self.val("vb.check()"))

    def test_loose_piece_in_a_joined_mesh(self):
        self.ex("a = vb.mesh('cube','Lamp',size=0.4,loc=(0,0,0.2)); b = vb.mesh('cube','Shade',size=0.2,loc=(0,0,0.55))\n"
                "vb.join([a, b], 'Lamp')")
        self.assertIn("Lamp: 1 loose piece (6 faces) 50 mm off the rest", self.val("vb.check()"))

    def test_rivets_touching_another_object_are_not_loose(self):
        self.ex("vb.mesh('cube','Box',size=1,loc=(0,0,0.5))\n"
                "r = vb.rivets([(0.2,-0.5,0.5),(-0.2,-0.5,0.5)], radius=0.01, normal='-Y', name='Rivets')")
        self.assertNotIn("loose", self.val("vb.check()"))

    def test_coplanar_same_facing_faces(self):
        self.ex("vb.mesh('cube','Base',size=1,loc=(0,0,0.5)); vb.mesh('plane','Decal',size=0.5,loc=(0,0,1.0))")
        self.assertIn("Base and Decal share coplanar faces facing the same way", self.val("vb.check()"))

    def test_face_to_face_stack_is_contact_not_zfighting(self):
        self.ex("vb.mesh('cube','A',size=1,loc=(0,0,0.5)); vb.mesh('cube','B',size=1,loc=(0,0,1.5))")
        t = self.val("vb.check()")
        self.assertNotIn("coplanar", t)
        self.assertNotIn("floats", t)

    def test_hidden_inside_a_solid_and_a_floor_closer_than_the_container(self):
        # hidden inside a closed box: only the "inside" line; a bead in a ring's hole is nearer the floor than the ring
        self.ex("vb.mesh('plane','Floor',size=10); vb.mesh('cube','Crate',loc=(0,0,1)); vb.mesh('cube','Inner',size=.5,loc=(0,0,1))\n"
                "vb.mesh('torus','Ring',radius=.35,minor=.1,loc=(3,0,.1)); vb.mesh('cube','Bead',size=.1,loc=(3,0,.1))")
        t = self.val("vb.check()")
        self.assertIn("Inner is inside Crate (hidden?)", t)
        self.assertNotIn("Inner touches", t)
        self.assertNotIn("Inner floats", t)
        self.assertIn("Bead floats 0.05m above Floor", t)
        self.assertNotIn("Bead touches", t)

    # boxes that only touch are in contact even where no vertex comes near the other surface
    def test_crossed_beams_on_a_floor_touch(self):
        self.ex(FLOOR + "a = vb.mesh('cube','BeamA',loc=(0,0,0.1)); a.scale=(1,0.1,0.1)\n"
                        "b = vb.mesh('cube','BeamB',loc=(0,0,0.3)); b.scale=(0.1,1,0.1)")
        self.assertNotIn("floats", self.val("vb.check()"))

    def test_plank_half_a_millimetre_above_a_log_touches(self):
        self.ex(FLOOR + "vb.mesh('cylinder','Log',radius=0.1,depth=2,loc=(0,0,0.1),rot=(0,90,0))\n"
                        "p = vb.mesh('cube','Plank',loc=(0,0,0.213)); p.scale=(0.15,1,0.0125)")   # tol 10 mm
        self.assertNotIn("floats", self.val("vb.check()"))

    def test_joined_frame_of_crossed_slats_is_not_loose(self):
        self.ex("s = [vb.mesh('cube','Frame',dims=(1,.05,.05),loc=(0,-.4,1)), vb.mesh('cube','S2',dims=(1,.05,.05),loc=(0,.4,1)),\n"
                "     vb.mesh('cube','S3',dims=(.05,1,.05),loc=(0,0,1.05))]\n"
                "vb.join(s, 'Frame')")
        self.assertNotIn("loose", self.val("vb.check()"))

    def test_loose_pieces_of_joined_spheres(self):   # numpy island path (> 512 loops)
        self.ex(CLOUDS)
        self.assertIn("Clouds: 2 loose pieces (1024 faces) 1100 mm off the rest", self.val("vb.check()"))

    def test_floating_joined_object_only_floats(self):   # the whole object drifts: one line says it
        self.ex(FLOOR + CLOUDS)
        t = self.val("vb.check()")
        self.assertIn("Clouds floats 4.5m above Floor", t)
        self.assertNotIn("loose", t)

    def test_inside_line_without_a_coplanar_line(self):
        self.ex(FLOOR + "vb.mesh('cube','Crate',loc=(0,0,1)); vb.mesh('cube','Inner',size=.5,loc=(0,0,0.25))")
        t = self.val("vb.check()")
        self.assertIn("Inner is inside Crate (hidden?)", t)
        self.assertNotIn("coplanar", t)

    def test_decal_on_an_open_mesh_is_zfighting(self):
        # open stairs (z 0..1); the sign lies on the middle step, inside the stairs' box, facing up like the step
        self.ex("V = [(0,0,0),(1,0,0),(1,1,0),(0,1,0),(1,0,.5),(2,0,.5),(2,1,.5),(1,1,.5),(2,0,1),(3,0,1),(3,1,1),(2,1,1)]\n"
                "F = [(0,1,2,3),(1,4,7,2),(4,5,6,7),(5,8,11,6),(8,9,10,11)]\n"
                "me = bpy.data.meshes.new('Stairs'); me.from_pydata(V, [], F)\n"
                "bpy.context.scene.collection.objects.link(bpy.data.objects.new('Stairs', me))\n"
                "vb.mesh('plane','Sign',size=.5,loc=(1.5,.5,.5))")
        self.assertIn("Sign and Stairs share coplanar faces facing the same way", self.val("vb.check()"))

    def test_poster_flat_on_a_wall_is_zfighting(self):
        # boxes that only touch are tested for coplanar faces when one is a sheet, on any axis (here x)
        self.ex("vb.mesh('cube','Wall',size=1,loc=(0,0,0.5)); vb.mesh('plane','Poster',size=0.4,loc=(0.5,0,0.5),rot=(0,90,0))")
        self.assertIn("Poster and Wall share coplanar faces facing the same way", self.val("vb.check()"))

    def test_quick_check_after_exec(self):
        t = self.ex(BOWL + "vb.mesh('cube','Cup',size=0.3,loc=(0,0,0.4))")   # exec with diff: automatic quick check
        self.assertIn("check: Cup touches nothing: 250 mm from Bowl (inside its bounding box)", t)


if __name__ == "__main__":
    unittest.main()
