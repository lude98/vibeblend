"""Frame report (frameinfo.frame_report, vb.frame, view mode='text'): occlusion of subjects by other objects."""
import re
import unittest

from tests._blender import BlenderCase

# camera 8 m in front of the wall plane y=0, lamp (r 0.5) 2 m behind it: at the wall it spans x -0.4..0.4, z 0.7..1.5
BASE = "vb.clear()\nvb.mesh('plane', 'Floor', size=20)\nvb.camera((0, -8, 1.5), (0, 0, 1))\n"
SCENE = BASE + "vb.mesh('uvsphere', 'Lamp', radius=.5, loc=(0, 2, 1))\n"


class FrameOcclusion(BlenderCase):
    def frame(self, code, base=SCENE):
        return self.val("vb.frame()", base + code)

    def test_fully_hidden_behind_wall(self):
        t = self.frame("vb.mesh('cube', 'Wall', dims=(4, .2, 3), loc=(0, 0, 1.5))")
        self.assertIn("Lamp: hidden behind Wall", t)
        self.assertIn(": 0 in, 2 cut, 1 hidden, 0 out of view", t)   # Floor + Wall cut; the lamp is not seen
        self.assertNotIn("nearest Lamp", t)
        self.assertIn("hint: Wall hides Lamp -> move the camera or Wall, or vb.obj('Wall').visible_camera = False", t)
        t = self.c.call("view", mode="text", target="Lamp")["text"]
        self.assertIn("Lamp: hidden behind Wall", t)
        self.assertNotIn("no subject in view", t)
        # the fixes from the hint, and see-through occluders, clear the line
        t = self.frame("vb.mesh('cube', 'Wall', dims=(4, .2, 3), loc=(0, 0, 1.5)).visible_camera = False")
        self.assertNotIn("hidden", t)
        t = self.frame("vb.mesh('cube', 'Wall', dims=(4, .2, 3), loc=(0, 0, 1.5), mat=vb.mat('Glass', transmission=1))")
        self.assertNotIn("hidden", t)

    def test_partly_hidden(self):
        t = self.frame("vb.mesh('cube', 'Wall', dims=(2, .2, 3), loc=(-.9, 0, 1.5))")  # edge at x=0.1
        m = re.search(r"Lamp: (\d+)% hidden behind Wall", t)
        self.assertIsNotNone(m, t)
        self.assertTrue(55 <= int(m.group(1)) <= 80, t)              # ~66 % of the disc
        self.assertIn("nearest", t)
        self.assertIn(": 1 in, 2 cut, 0 out of view", t)             # partly hidden still counts as seen

    def test_not_hidden_adds_nothing(self):
        # a thin pole hides ~25 % (below the 50 % threshold), the wall stands beside the lamp
        t = self.frame("vb.mesh('cylinder', 'Pole', radius=.04, depth=3, loc=(0, -4, 1.5))\n"
                       "vb.mesh('cube', 'Wall', dims=(2, .2, 3), loc=(-2, 0, 1.5))")
        self.assertNotIn("hidden", t)

    def test_own_geometry_and_parts_of_one_model(self):
        t = self.val("vb.frame()", "vb.camera((0, -8, 1.5), (0, 0, 1))\nvb.mesh('monkey', 'Hero', loc=(0, 0, 1))\n"
                     "vb.mesh('torus', 'Ring', loc=(1.5, 0, 1), rot=(80, 0, 0))")
        self.assertNotIn("hidden", t)                                 # concave / self-overlapping meshes
        cart = "c = vb.mesh('cube', 'Cart', dims=(2, .5, 2), loc=(0, 0, 1))\n"
        wheel = "w = vb.mesh('cylinder', 'Wheel', radius=.3, depth=.2, loc=(0, 1.5, 1))\n"
        t = self.frame(cart + wheel, BASE)
        self.assertIn("Wheel: hidden behind Cart", t)                 # two separate things
        t = self.frame(cart + wheel + "w.parent = c; w.matrix_parent_inverse = c.matrix_world.inverted()", BASE)
        self.assertNotIn("hidden", t)                                 # parent and child: one model
        t = self.frame("vb.mesh('cube', 'Robot_Body', dims=(2, .5, 2), loc=(0, 0, 1))\n"
                       "vb.mesh('icosphere', 'Robot_Core', radius=.3, loc=(0, 1.5, 1))", BASE)
        self.assertNotIn("hidden", t)                                 # parts named alike: one model
        t = self.frame("vb.mesh('cube', 'Crate', dims=(2, .5, 2), loc=(0, 0, 1))\n"
                       "vb.mesh('cube', 'Crate.001', size=.5, loc=(0, 1.5, 1))", BASE)
        self.assertIn("Crate.001: hidden behind Crate", t)            # copies stay separate things
        # geometry-nodes instances in a row along the view axis hide each other, not the object
        t = self.val("vb.frame()", "vb.clear()\nvb.camera((0, -8, 1.5), (0, 0, 1))\n"
                     "r = vb.mesh('cube', 'Row', size=.2, loc=(0, 0, 1), rot=(-90, 0, 0))\n"
                     "vb.gn(r, 'g = MeshLine; Count=5\\nc = MeshCube; Size=0.5\\ni = InstanceOnPoints\\n"
                     "g.Mesh > i.Points\\nc.Mesh > i.Instance\\ni.Instances > out.Geometry')")
        self.assertNotIn("hidden", t)

    def test_orthographic_rays_are_parallel(self):
        # the wall covers the lamp's x range (2..3): parallel rays never pass it, perspective rays from x=0 do
        ortho = ("vb.camera((0, -8, 1.5), (0, 0, 1), ortho=6)\nvb.obj('Lamp').location.x = 2.5\n"
                 "vb.mesh('cube', 'Wall', dims=(1.2, .2, 3), loc=(2.5, 0, 1.5))\n"
                 "vb.mesh('cube', 'Shed', dims=(6, .2, 4), loc=(0, -9, 1.5))\n")  # behind the camera plane
        t = self.frame(ortho)
        self.assertIn("Lamp: hidden behind Wall", t)
        self.assertNotIn("Shed", t.split("outside:")[0])
        t = self.frame(ortho + "C.scene.camera.data.type = 'PERSP'")
        m = re.search(r"Lamp: (\d+)% hidden behind Wall", t)
        self.assertIsNotNone(m, t)
        self.assertLess(int(m.group(1)), 90, t)

    def test_camera_below_the_floor(self):
        t = self.val("vb.frame()", "vb.mesh('plane', 'Floor', size=20)\nh = vb.mesh('monkey', 'Hero'); vb.ground(h)\n"
                     "vb.ground(vb.mesh('cube', 'Box', size=.6, loc=(1, 1, 0)))\nvb.camera((3, -3, -1.5), (0, 0, .5))")
        self.assertIn("Box, Hero: hidden behind Floor", t)
        self.assertIn("2 hidden", t)
        self.assertIn("hint: camera is below Floor -> raise it above Floor", t)
        self.assertNotIn("no subject in view", t)
        self.assertNotIn("subject x", t)


if __name__ == "__main__":
    unittest.main()
