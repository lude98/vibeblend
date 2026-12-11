"""vb.photo_compare: comparison of a render against a reference photo (photocompare.py)."""
import os
import re
import tempfile

from tests._blender import FAKE_GPU, BlenderCase


class PhotoCompare(BlenderCase):
    SETUP = ("vb.mesh('cube','Box',size=1,loc=(0,0,0.5),mat=vb.mat('Wood',color='#8a5a2b'))\n"
             "vb.camera(loc=(3,-3,2.2), target=(0,0,0.5), lens=50)\nvb.light('SUN', energy=3)\n")

    def tmp(self, name):
        d = tempfile.mkdtemp(prefix="vb_photo_")
        return os.path.join(d, name).replace("\\", "/")

    def render_photo(self, path, transparent=False):
        self.ex(self.SETUP + f"C.scene.render.film_transparent = {transparent}\n"
                f"vb.render({path!r}, engine='CYCLES', samples=8, res=(320, 240))")

    def test_self_comparison_matches(self):
        p = self.tmp("photo.png")
        self.render_photo(p)
        t = self.val(f"vb.photo_compare({p!r}, target='Box')")
        iou = float(re.search(r"IoU (\d\.\d\d)", t).group(1))
        self.assertGreaterEqual(iou, 0.97, t)
        widths = [float(x) for x in re.search(r"ours/photo\): ([\d. ]+)", t).group(1).split()]
        self.assertTrue(all(0.97 <= w <= 1.03 for w in widths), t)
        self.assertIn("mask background", t)
        self.assertLessEqual(len(t.splitlines()), 5, t)
        self.assertNotIn("detail", t.split("hints:", 1)[1] if "hints:" in t else "", t)  # render noise, no texture

    def test_wider_model_is_reported_by_band(self):
        p = self.tmp("photo.png")
        self.render_photo(p)
        self.ex("D.objects['Box'].scale.x = 1.25")
        t = self.val(f"vb.photo_compare({p!r}, target='Box')")
        self.assertLess(float(re.search(r"IoU (\d\.\d\d)", t).group(1)), 0.93, t)
        self.assertRegex(t, r"band \d wider by \d+%")

    def test_alpha_mask(self):
        p = self.tmp("cut.png")
        self.render_photo(p, transparent=True)
        self.assertIn("mask alpha", self.val(f"vb.photo_compare({p!r}, target='Box')"))

    def test_errors_are_one_line(self):
        self.ex(self.SETUP)
        self.assertEqual(self.val("vb.photo_compare('C:/nope/x.png')"), "photo missing: C:/nope/x.png")
        self.ex("C.scene.camera = None")
        self.assertIn("needs a camera", self.val("vb.photo_compare('C:/nope/x.png')"))

    def test_blank_and_unreadable_photos_are_one_line(self):
        self.ex(self.SETUP)
        blank = self.tmp("blank.png")
        self.ex("import bpy\nim = bpy.data.images.new('blank', 64, 48)\nim.pixels = [0.4, 0.5, 0.6, 1.0] * (64 * 48)\n"
                f"im.filepath_raw = {blank!r}\nim.file_format = 'PNG'\nim.save()\nbpy.data.images.remove(im)")
        t = self.val(f"vb.photo_compare({blank!r}, target='Box')")
        self.assertEqual(len(t.splitlines()), 1, t)
        self.assertIn("no subject", t)
        bad = self.tmp("bad.png")
        with open(bad, "w") as f:
            f.write("this is not an image")
        t = self.val(f"vb.photo_compare({bad!r}, target='Box')")
        self.assertEqual(t, f"photo unreadable: {bad}")

    def test_band_order_and_direction(self):
        # a model that is a pillar plus a cap: the photo has the narrow cap, ours a wide one -> only the top band differs
        build = ("vb.mesh('cube','Pillar',dims=(0.6,0.6,2),loc=(0,0,1),mat=vb.mat('Wood',color='#8a5a2b'))\n"
                 "vb.mesh('cube','Cap',dims=(0.6,0.6,0.4),loc=(0,0,2.2),mat=vb.mat('Wood2',color='#8a5a2b'))\n"
                 "vb.camera(loc=(0,-9,1.2), target=(0,0,1.2), lens=50)\nvb.light('SUN', energy=3)\n")
        p = self.tmp("pillar.png")
        self.ex(build + f"vb.render({p!r}, engine='CYCLES', samples=8, res=(240, 320))")
        self.ex("D.objects['Cap'].scale.x = 2.0")
        t = self.val(f"vb.photo_compare({p!r}, target='Pillar,Cap', bands=6)")
        w = [float(x) for x in re.search(r"ours/photo\): ([\d. ]+)", t).group(1).split()]
        self.assertGreater(w[0], 1.2, t)                  # top band: ours wider than the photo
        self.assertTrue(all(abs(x - 1) <= 0.05 for x in w[2:]), t)
        self.assertRegex(t, r"band 1 wider by \d+%")
        self.ex("D.objects['Cap'].scale.x = 0.5")         # now ours is narrower at the top
        t = self.val(f"vb.photo_compare({p!r}, target='Pillar,Cap', bands=6)")
        w = [float(x) for x in re.search(r"ours/photo\): ([\d. ]+)", t).group(1).split()]
        self.assertLess(w[0], 0.8, t)
        self.assertRegex(t, r"band 1 narrower by \d+%")

    def test_subject_filling_the_frame_is_one_line(self):
        # close-ups of a box corner. lens 50: the box touches every border, its dark side faces match the median
        # border colour (a partial mask, IoU 0.60 before the guard). lens 80 / 70: the box fills the frame but for a
        # strip of world along one or two borders, which became the "subject" (IoU 0.00 before the guard).
        for loc, target, lens in (((1.3, -1.3, 1.8), (0.5, -0.5, 1.0), 50), ((1.2, -1.6, 1.6), (0.5, -0.5, 1.0), 80),
                                  ((1.0, -1.5, 1.2), (0.45, -0.5, 0.8), 70)):
            p = self.tmp(f"close{lens}.png")
            self.ex("vb.mesh('cube','Box',size=1,loc=(0,0,0.5),mat=vb.mat('Wood',color='#8a5a2b'))\n"
                    f"vb.camera(loc={loc}, target={target}, lens={lens})\nvb.light('SUN', energy=3)\n"
                    f"vb.render({p!r}, engine='CYCLES', samples=8, res=(320, 240))")
            t = self.val(f"vb.photo_compare({p!r}, target='Box')")
            self.assertEqual(len(t.splitlines()), 1, t)
            self.assertIn("fills the frame", t)
            self.ex("vb.clear()")

    def test_colour_render_uses_the_scene_engine(self):
        # with a GPU the colour image must not come from Workbench (it ignores roughness, bump and scene lights)
        p = self.tmp("photo.png")
        self.render_photo(p)
        self.ex("C.scene.render.engine = 'BLENDER_WORKBENCH'")
        self.ex(FAKE_GPU + "fake_gpu(True)")
        self.addCleanup(self.ex, "fake_gpu(False)")
        t = self.val(f"vb.photo_compare({p!r}, target='Box')")
        self.assertIn("IoU", t)
        seen = self.val("seen")
        self.assertEqual(len(seen), 1, seen)                     # the mask render does not go through capture
        self.assertNotEqual(seen[0][0], "BLENDER_WORKBENCH", seen)
        self.assertEqual(self.val("C.scene.render.engine"), "BLENDER_WORKBENCH")

    def test_camera_that_is_not_a_camera_is_one_line(self):
        p = self.tmp("photo.png")
        self.render_photo(p)
        t = self.val(f"vb.photo_compare({p!r}, camera='Box')")
        self.assertEqual(len(t.splitlines()), 1, t)
        self.assertIn("not a camera", t)
        self.ex("C.scene.camera = D.objects['Box']")
        self.assertIn("not a camera", self.val(f"vb.photo_compare({p!r})"))
