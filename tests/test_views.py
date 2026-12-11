"""Review views (sheet, ...) against a real headless Blender."""
import re
import unittest

from tests._blender import FAKE_GPU, BlenderCase

LAST = "sys.modules[vb.__name__.rpartition('.')[0] + '.capture'].LAST"

# Registers the module `vibeblend_test_px` inside Blender (pixel helpers for view tests).
PX_HELPER = '''
import sys, types
_m = types.ModuleType("vibeblend_test_px")
exec("""
import bpy
import numpy as np

def px(path):
    img = bpy.data.images.load(path)
    try:
        w, h = img.size
        a = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(a)
        return w, h, a.reshape(h, w, 4)
    finally:
        bpy.data.images.remove(img)

def tile_sat(path, cols, rows):
    w, h, a = px(path)
    tw, th = w // cols, h // rows
    out = []
    for r in range(rows):
        line = []
        for c in range(cols):
            y0 = (rows - 1 - r) * th  # images are bottom-up; row 0 = top
            cy, cx = y0 + th // 2, c * tw + tw // 2
            dy, dx = max(1, int(th * 0.1)), max(1, int(tw * 0.1))
            t = a[cy - dy:cy + dy, cx - dx:cx + dx, :3].reshape(-1, 3)
            mx, mn = t.max(axis=1), t.min(axis=1)
            line.append(float(np.mean((mx - mn) / np.maximum(mx, 1e-6))))
        out.append(line)
    return out
""", _m.__dict__)
sys.modules["vibeblend_test_px"] = _m
'''


class ReviewViews(BlenderCase):
    def test_sheet_grid_colour_over_clay(self):
        self.ex("o = vb.mesh('cube', 'Box', size=1, mat=vb.mat('Red', color='#d01010'))")
        r = self.c.call("view", view="sheet", size=512)
        self.assertIn("sheet:", r["text"])
        self.assertIn("512x192", r["text"])            # 4 x 2 tiles of 128 x 96
        # top row (material) is red, bottom row (clay) is grey, sampled at tile 1's centre
        sat = self.val(f"__import__('vibeblend_test_px').tile_sat({r['path']!r}, 4, 2)", pre=PX_HELPER)
        self.assertGreater(sat[0][0], 0.35)
        self.assertLess(sat[1][0], 0.12)

    def test_sheet_unknown_target_is_one_line(self):
        r = self.c.call("view", view="sheet", target="Nope")
        self.assertNotIn("image", r)
        self.assertIn("Nope", r["text"])
        self.assertEqual(len(r["text"].splitlines()), 1)

    def test_sheet_empty_scene_is_one_line(self):
        r = self.c.call("view", view="sheet")
        self.assertNotIn("image", r)
        self.assertEqual(len(r["text"].splitlines()), 1)

    def test_sheet_hidden_explicit_target_is_one_line(self):
        self.ex("vb.mesh('cube', 'Box', size=1); D.objects['Box'].hide_set(True)")
        r = self.c.call("view", view="sheet", target="Box")
        self.assertNotIn("image", r)
        self.assertEqual(len(r["text"].splitlines()), 1)

    def test_frames_sheet_and_motion_text(self):
        self.ex("o = vb.mesh('cube','Mover',size=1,loc=(0,0,0.5))\n"
                "vb.animate(o, 'location', {1: (0,0,0.5), 60: (4,0,0.5)})\nvb.frames(1, 60, current=30)")
        r = self.c.call("view", view="frames:6", size=600)
        self.assertIn("frames: 1 13 25 36 48 60", r["text"])
        self.assertIn("600x300", r["text"])           # 3 x 2 tiles of 200 x 150
        t = self.c.call("view", view="frames", mode="text")["text"]
        self.assertIn("Mover:", t)
        self.assertIn("-> (4.00,0.00,0.50)", t)
        self.assertEqual(self.val("C.scene.frame_current"), 30)

    def test_frames_without_animation(self):
        self.ex("vb.mesh('cube','Still')")
        self.assertIn("nothing animated", self.c.call("view", view="frames")["text"])

    def test_frames_flags_below_ground_and_leaving_camera(self):
        self.ex("o = vb.mesh('cube','Dropper',size=1,loc=(0,0,0.5))\n"
                "vb.animate(o, 'location', {1: (0,0,0.5), 40: (30,0,-2)})\nvb.frames(1, 40, current=7)\n"
                "import bpy, math\n"
                "cd = bpy.data.cameras.new('FCam'); cam = bpy.data.objects.new('FCam', cd)\n"
                "bpy.context.scene.collection.objects.link(cam)\n"
                "cam.location = (0, -8, 0.5); cam.rotation_euler = (math.pi / 2, 0, 0)\n"
                "bpy.context.scene.camera = cam")
        t = self.c.call("view", view="frames", mode="text")["text"]
        self.assertIn("below z 0 at f", t)
        self.assertIn("leaves camera frame at f", t)
        r = self.c.call("view", view="frames:3", size=300)
        self.assertIn("(scene camera)", r["text"])
        self.assertEqual(self.val("C.scene.frame_current"), 7)

    def test_id_legend_and_pick(self):
        self.ex("vb.mesh('cube','Left',size=1,loc=(-1.5,0,0.5)); vb.mesh('cube','Right',size=1,loc=(1.5,0,0.5))")
        r = self.c.call("view", view="front", shading="id", size=400)
        legend = {l.split()[0]: l for l in r["text"].splitlines() if "@(" in l}
        self.assertIn("Left", legend)
        self.assertIn("Right", legend)
        lx = int(re.search(r"@\((\d+)%", legend["Left"]).group(1))
        rx = int(re.search(r"@\((\d+)%", legend["Right"]).group(1))
        self.assertLess(lx, 50)
        self.assertGreater(rx, 50)
        self.assertTrue(self.val(f"vb.pick({lx/100}, 0.5)").startswith("Left"))
        self.assertTrue(self.val("vb.pick(0.5, 0.02)").startswith("nothing"))
        # the two objects got different flat colours, and the scene is untouched afterwards
        self.assertEqual(self.val("[s.material for s in D.objects['Left'].material_slots]"), [])

    def test_id_flat_colours_differ_and_pick_names_material(self):
        self.ex("vb.mesh('cube','Left',size=1,loc=(-1.5,0,0.5),mat=vb.mat('Red', color='#d01010'))\n"
                "vb.mesh('cube','Right',size=1,loc=(1.5,0,0.5))")
        r = self.c.call("view", view="front", shading="id", size=400)
        lx, rx = (int(re.search(rf"{n} #\w+ @\((\d+)%", r["text"]).group(1)) / 100 for n in ("Left", "Right"))
        cols = self.val(f"(lambda w, h, a: (a[h // 2, int(w * {lx}), :3].tolist(), a[h // 2, int(w * {rx}), :3].tolist()))"
                        f"(*__import__('vibeblend_test_px').px({r['path']!r}))", pre=PX_HELPER)
        self.assertGreater(max(abs(a - b) for a, b in zip(*cols)), 0.1)
        self.assertIn("mat Red", self.val(f"vb.pick({lx}, 0.5)"))

    def test_id_restores_both_slot_levels_and_leaves_no_materials(self):
        self.ex("""
vb.mesh('cube','A',size=1,loc=(-1.5,0,0.5)); vb.mesh('cube','B',size=1,loc=(1.5,0,0.5))
m1, m2, m3 = (D.materials.new(n) for n in ('M1', 'M2', 'M3'))
D.objects['A'].data.materials.append(m1)
D.objects['B'].data.materials.append(m2)
D.objects['B'].material_slots[0].link = 'OBJECT'
D.objects['B'].material_slots[0].material = m3
def snap():
    out = []
    for n in ('A', 'B'):
        s = D.objects[n].material_slots[0]
        link = s.link
        s.link = 'DATA'; dm = s.material and s.material.name
        s.link = 'OBJECT'; om = s.material and s.material.name
        s.link = link
        out.append((n, link, dm, om))
    return out
before = snap()
""")
        self.c.call("view", view="front", shading="id", size=128)
        self.assertTrue(self.val("snap() == before"))
        self.assertEqual(self.val("[m.name for m in D.materials if m.name.startswith('.vb_id')]"), [])

    def test_pick_on_portrait_auto_scene_camera(self):
        self.ex("""
import math
vb.mesh('cube','Lft',size=0.6,loc=(-1.2,0,0)); vb.mesh('cube','Rgt',size=0.6,loc=(1.2,0,0))
cd = D.cameras.new('PortraitCam'); cd.lens = 50; cd.sensor_fit = 'AUTO'
cam = D.objects.new('PortraitCam', cd)
bpy.context.scene.collection.objects.link(cam)
cam.location = (0, -10, 0); cam.rotation_euler = (math.pi / 2, 0, 0)
bpy.context.scene.camera = cam
bpy.context.scene.render.resolution_x = 300; bpy.context.scene.render.resolution_y = 600
""")
        self.c.call("view", view="camera", shading="id", size=200)
        # x = -1.2 m is at u = 0.5 - 1.2 / (2 * 1.8) = 0.1667 for a 36 mm sensor fitted to the long side
        self.assertTrue(self.val("vb.pick(0.1667, 0.5)").startswith("Lft"))
        self.assertTrue(self.val("vb.pick(0.8333, 0.5)").startswith("Rgt"))

    def test_pick_without_a_view(self):
        self.ex("import sys\nsys.modules[vb.__name__.rpartition('.')[0] + '.capture'].LAST = None")
        self.assertIn("view", self.val("vb.pick(0.5, 0.5)"))   # 'call view first'

    def test_sheet_clay_row_is_single_grey_with_a_gpu(self):
        # with a GPU the sheet renders Workbench: the clay row must ignore the viewport colour vb.mat sets
        self.ex("vb.mesh('cube', 'Box', size=1, mat=vb.mat('Red', color='#d01010'))")
        before = self.val("(C.scene.display.shading.color_type, tuple(C.scene.display.shading.single_color))")
        self.ex(FAKE_GPU + "fake_gpu(True)")
        self.addCleanup(self.ex, "fake_gpu(False)")
        r = self.c.call("view", view="sheet", size=256)
        self.assertIn("sheet:", r["text"])
        seen = self.val("seen")
        self.assertEqual(len(seen), 8, seen)
        self.assertEqual({s[0] for s in seen}, {"BLENDER_WORKBENCH"})
        self.assertEqual({s[1] for s in seen[:4]}, {"TEXTURE"})       # row 1: material colour
        self.assertEqual({s[1] for s in seen[4:]}, {"SINGLE"})        # row 2: one grey
        grey = seen[4][2]
        self.assertLess(max(grey) - min(grey), 1e-3, grey)
        self.assertEqual(self.val("(C.scene.display.shading.color_type, tuple(C.scene.display.shading.single_color))"),
                         before)

    def test_pick_on_a_modified_mesh_reads_the_evaluated_face(self):
        # Subdivision: the ray hits face 0..95 of the evaluated mesh, the original has 6
        self.ex("o = vb.mesh('cube','Sub',size=1,loc=(0,0,0.5),mat=vb.mat('Red', color='#d01010'))\n"
                "o.data.materials.append(vb.mat('Blue', color='#1010d0'))\n"
                "for p in o.data.polygons:\n    p.material_index = 1 if p.normal.y < -0.5 else 0\n"
                "m = o.modifiers.new('S', 'SUBSURF'); m.levels = 2")
        self.c.call("view", view="front", size=128)
        t = self.val("vb.pick(0.5, 0.5)")
        self.assertTrue(t.startswith("Sub face "), t)
        self.assertIn("mat Blue", t)

    def test_pick_after_a_composite_view_asks_for_a_single_view(self):
        self.ex("vb.mesh('cube','Box',size=1,loc=(0,0,0.5))")
        self.c.call("view", view="front", size=128)
        self.c.call("view", view="sheet", size=256)
        self.assertIn("call view first", self.val("vb.pick(0.5, 0.5)"))

    def test_id_without_geometry_is_one_line(self):
        r = self.c.call("view", view="front", shading="id")
        self.assertNotIn("image", r)
        self.assertEqual(len(r["text"].splitlines()), 1, r["text"])
        self.ex("vb.light('SUN', energy=3); vb.camera(loc=(3,-3,2), target=(0,0,0))")
        for v in ("persp", "camera"):
            r = self.c.call("view", view=v, shading="id")
            self.assertNotIn("image", r)
            self.assertEqual(len(r["text"].splitlines()), 1, r["text"])

    def test_persp_back_is_perspective(self):
        self.ex("vb.mesh('cube','Box',size=1,loc=(0,0,0.5))")
        self.c.call("view", view="persp_back", size=128)
        self.assertEqual(self.val(LAST + "['type']", pre="import sys"), "PERSP")

    def test_scene_camera_that_is_not_a_camera(self):
        self.ex("vb.mesh('cube','Box',size=1,loc=(0,0,0.5))\n"
                "vb.animate(D.objects['Box'], 'location', {1: (0,0,0.5), 20: (2,0,0.5)}); vb.frames(1, 20)\n"
                "C.scene.camera = vb.mesh('cube','NotCam',size=.2,loc=(0,0,6))")
        for v in ("camera", "auto"):
            r = self.c.call("view", view=v, size=128)
            self.assertIn("image", r, r["text"])
        self.assertIn("call view first", self.val("vb.pick(0.5, 0.5)"))   # no camera to cast rays through
        self.assertIn("Box:", self.c.call("view", view="frames", mode="text")["text"])
        self.assertIn("image", self.c.call("view", view="frames:2", size=128))

    def test_frames_below_ground_uses_the_floor(self):
        self.ex("vb.mesh('plane','Ground',size=40,loc=(0,0,-1))\n"
                "a = vb.mesh('cube','Sinker',size=1,loc=(0,0,0.5)); b = vb.mesh('cube','Faller',size=1,loc=(3,0,0.5))\n"
                "vb.animate(a, 'location', {1: (0,0,0.5), 20: (0,0,-0.2)})\n"
                "vb.animate(b, 'location', {1: (3,0,0.5), 20: (3,0,-2)})\nvb.frames(1, 20)")
        lines = {l.split(":")[0]: l for l in self.c.call("view", view="frames", mode="text")["text"].splitlines()}
        self.assertNotIn("below", lines["Sinker"])            # lowest z -0.7 stays above the floor at -1
        self.assertIn("below z -1 at f", lines["Faller"])


if __name__ == "__main__":
    unittest.main()
