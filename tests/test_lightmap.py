"""Lightmap UV2 resolution rule (game/lightmap.py), without Blender: python -m unittest tests.test_lightmap -v"""
import importlib.util
import os
import unittest

GAME = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src", "vibeblend", "blender_addon",
                    "game")


def _load(name):
    spec = importlib.util.spec_from_file_location("vb_" + name, os.path.join(GAME, name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


lightmap = _load("lightmap")


class Resolution(unittest.TestCase):
    def test_off_auto_and_explicit(self):
        r = lightmap.resolution
        self.assertIsNone(r(False, 0.5))
        self.assertIsNone(r(None, 0.5))
        self.assertEqual([r(True, s) for s in (0.3, 1.0, 1.01, 4.0, 9.0)], [64, 64, 128, 128, 256])
        self.assertEqual(r(512, 0.3), 512)

    def test_bad_values_name_the_rule(self):
        for bad in (100, 8, 2048, "yes", 1.5):
            with self.assertRaisesRegex(ValueError, r"lightmap: False, True or a power of two 16\.\.1024"):
                lightmap.resolution(bad, 1.0)


if __name__ == "__main__":
    unittest.main()
