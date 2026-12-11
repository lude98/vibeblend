"""skelcheck (bpy-free): python -m unittest tests.test_skelcheck -v"""
import importlib.util
import math
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_spec = importlib.util.spec_from_file_location("vb_skelcheck_test", os.path.join(
    ROOT, "src", "vibeblend", "blender_addon", "game", "skelcheck.py"))
S = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(S)
I = [1.0, 0, 0, 0, 0, 1.0, 0, 0, 0, 0, 1.0, 0, 0, 0, 0, 1.0]


def rot_x(deg, at=(0.0, 0.0, 0.0)):
    c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    y, z = at[1], at[2]
    return [1.0, 0, 0, at[0] * 0, 0, c, -s, y - c * y + s * z, 0, s, c, z - s * y - c * z, 0, 0, 0, 1.0]


class Sampling(unittest.TestCase):
    def test_times(self):
        self.assertEqual(S.sample_times([1, 30], 24.0), ["0.0000", "0.5833", "1.2083"])
        self.assertEqual(S.sample_times([5, 6], 24.0), ["0.0000", "0.0417"])
        self.assertAlmostEqual(S.frame_of("1.2083", 1, 24.0), 29.9992, places=3)

    def test_motion_is_pose_times_inverse_rest(self):
        rest = [1.0, 0, 0, 0, 0, 1.0, 0, 0.3, 0, 0, 1.0, 0.25, 0, 0, 0, 1.0]
        pose = [1.0, 0, 0, 0, 0, 0.0, 1.0, 0.3, 0, -1.0, 0.0, 0.25, 0, 0, 0, 1.0]   # rest turned -90 deg about x
        d = S.motion(pose, rest)
        self.assertEqual([round(v, 5) + 0.0 for v in d], [round(v, 5) + 0.0 for v in rot_x(-90, (0, 0.3, 0.25))])


SKEL = {"root": "root", "bones": {"root": {"parent": None, "rest": I},
                                  "lid": {"parent": "root", "rest": [1.0, 0, 0, 0, 0, 1.0, 0, 0.3, 0, 0, 1.0, 0.25, 0, 0, 0, 1.0]}}}
CLIPS = {"Open": {"name": "Crate_Open", "length": 1.2083, "loop": True,
                  "samples": {"1.2083": {"root": I, "lid": rot_x(-90, (0, 0.3, 0.25))}}}}


def good():
    return {"bones": {k: dict(v) for k, v in SKEL["bones"].items()},
            "clips": {"Crate_Open": {"length": 1.2083, "loop": True,
                                     "samples": {"1.2083": {"root": I, "lid": rot_x(-90, (0, 0.3, 0.25))}}}}}


class Compare(unittest.TestCase):
    def test_good_is_clean(self):
        self.assertEqual(S.compare(SKEL, CLIPS, good()), [])

    def test_extra_root(self):
        g = good()
        g["bones"]["Armature"] = {"parent": None, "rest": I}
        g["bones"]["root"]["parent"] = "Armature"
        self.assertIn("extra root bone 'Armature' above 'root'", S.compare(SKEL, CLIPS, g))

    def test_scale_and_head(self):
        g = good()
        g["bones"]["root"]["rest"] = [100.0, 0, 0, 0, 0, 100.0, 0, 0, 0, 0, 100.0, 0, 0, 0, 0, 1.0]
        g["bones"]["lid"]["rest"] = [1.0, 0, 0, 0, 0, 1.0, 0, 0.312, 0, 0, 1.0, 0.25, 0, 0, 0, 1.0]
        out = S.compare(SKEL, CLIPS, g)
        self.assertIn("bone root: scale 100, expected 1", out)
        self.assertIn("bone lid: rest head 0.012 m off", out)
        self.assertNotIn("bone root: scale 100, expected 1", S.compare(SKEL, CLIPS, g, scale=False))

    def test_clip_length_loop_pose(self):
        g = good()
        c = g["clips"]["Crate_Open"]
        c["length"], c["loop"] = 1.0, False
        c["samples"]["1.2083"]["lid"] = rot_x(-80, (0, 0.3, 0.25))
        out = S.compare(SKEL, CLIPS, g)
        self.assertIn("clip Open: 1.000 s, expected 1.208 s", out)
        self.assertIn("clip Open: loop off, expected on", out)
        self.assertTrue(any(x.startswith("clip Open at 1.2083 s: lid off by 10.0 deg") for x in out), out)
        self.assertNotIn("clip Open: loop off, expected on", S.compare(SKEL, CLIPS, g, loop=False))

    def test_missing_clip_and_bone(self):
        g = good()
        del g["bones"]["lid"]
        g["clips"] = {}
        out = S.compare(SKEL, CLIPS, g)
        self.assertIn("bone lid: missing", out)
        self.assertIn("clip Open: missing", out)

    def test_missing_sample_is_a_finding(self):
        g = good()
        del g["clips"]["Crate_Open"]["samples"]["1.2083"]["lid"]
        self.assertIn("clip Open: no pose for bone lid at 1.2083 s", S.compare(SKEL, CLIPS, g))
        g["clips"]["Crate_Open"]["samples"] = {}
        out = S.compare(SKEL, CLIPS, g)
        self.assertIn("clip Open: no pose for bone root at 1.2083 s", out)

    def test_wrong_parent(self):
        g = good()
        g["bones"]["lid"]["parent"] = None
        self.assertIn("bone lid: parent None, expected root", S.compare(SKEL, CLIPS, g))

    def test_shared_prefix_clips(self):
        self.assertEqual(S.match_clip("Crate_Open_Fast", ["Crate_Open", "Crate_Open_Fast"]), "Crate_Open_Fast")
        self.assertEqual(S.match_clip("Crate_Open.001", ["Crate_Open", "Crate_Open_Fast"]), "Crate_Open")
        self.assertEqual(S.match_clip("Armature|Crate_Open", ["Crate_Open"]), "Crate_Open")
        self.assertIsNone(S.match_clip("Scene", ["Crate_Open"]))
        clips = dict(CLIPS, Fast={"name": "Crate_Open_Fast", "length": 0.5, "loop": False, "samples": {"0.5000": {"root": I}}})
        g = good()
        g["clips"]["Crate_Open_Fast"] = {"length": 0.5, "loop": False, "samples": {"0.5000": {"root": I}}}
        self.assertEqual(S.compare(SKEL, clips, g), [])
        del g["clips"]["Crate_Open"]          # only the longer name is there: Open must not borrow it
        self.assertIn("clip Open: missing", S.compare(SKEL, clips, g))

    def test_find_clip_follows_match_clip(self):
        clips = dict(CLIPS, Fast={"name": "Crate_Open_Fast", "length": 0.5, "loop": False, "samples": {"0.5000": {"root": I}}})
        g = good()
        rec = g["clips"].pop("Crate_Open")
        g["clips"]["Armature|Crate_Open"] = rec        # an importer's prefix is the same clip
        g["clips"]["Crate_Open_Fast.001"] = {"length": 0.5, "loop": False, "samples": {"0.5000": {"root": I}}}
        self.assertEqual(S.compare(SKEL, clips, g), [])
        del g["clips"]["Armature|Crate_Open"]          # Crate_Open_Fast.001 belongs to Fast: Open stays missing
        out = S.compare(SKEL, clips, g)
        self.assertIn("clip Open: missing", out)
        self.assertNotIn("clip Fast: missing", out)
