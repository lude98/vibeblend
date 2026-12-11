"""Texture compression table and block-error estimate (game/texcomp.py), without Blender:
python -m unittest tests.test_texcomp -v"""
import importlib.util
import os
import unittest

import numpy as np

GAME = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src", "vibeblend", "blender_addon",
                    "game")


def _load(name):
    spec = importlib.util.spec_from_file_location("vb_" + name, os.path.join(GAME, name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


texcomp = _load("texcomp")


class Table(unittest.TestCase):
    def test_spec_table(self):
        self.assertEqual([texcomp.unreal(m, "normal") for m in texcomp.MAPS],
                         ["TC_DEFAULT", "TC_NORMALMAP", "TC_MASKS", "TC_DEFAULT", "TC_GRAYSCALE"])
        self.assertEqual([texcomp.unreal(m, "high") for m in texcomp.MAPS],
                         ["TC_BC7", "TC_NORMALMAP", "TC_BC7", "TC_BC7", "TC_GRAYSCALE"])
        self.assertEqual(texcomp.godot("Normal", "normal"), {"compress/mode": "2", "compress/normal_map": "1",
                                                             "compress/high_quality": "false", "mipmaps/generate": "true"})
        self.assertEqual(texcomp.godot("ORM", "high")["compress/high_quality"], "true")
        self.assertEqual(texcomp.godot("ORM", "high")["compress/normal_map"], "2")

    def test_resolve_and_job(self):
        self.assertEqual(texcomp.resolve(None), {m: "normal" for m in texcomp.MAPS})
        self.assertEqual(texcomp.resolve({"ORM": "high"})["ORM"], "high")
        with self.assertRaisesRegex(ValueError, "unknown map 'OMR'.*ORM"):
            texcomp.resolve({"OMR": "high"})
        with self.assertRaisesRegex(ValueError, "'ultra'.*normal, high"):
            texcomp.resolve({"ORM": "ultra"})
        self.assertTrue(texcomp.job(None, "mobile")["etc2_astc"])
        self.assertFalse(texcomp.job(None, "pc_high")["etc2_astc"])

    def test_map_of_extracted_names(self):
        self.assertEqual(texcomp.map_of("Crate_T_Crate_Normal.png"), "Normal")
        self.assertEqual(texcomp.map_of("T_Crate_lid_ORM.png.import"), "ORM")
        self.assertIsNone(texcomp.map_of("T_Crate_Normal_DX.png"))   # Unreal's copy is not a Godot texture
        self.assertIsNone(texcomp.map_of("icon.svg"))


class Estimate(unittest.TestCase):
    def test_smooth_maps_compress_well(self):
        y, x = np.mgrid[0:64, 0:64] / 63.0
        orm = np.stack([np.ones_like(x), 0.3 + 0.4 * x, 0.2 * y], -1)
        g, b = texcomp.orm_error(orm)
        self.assertLess(max(g, b), 4.0)
        n = np.stack([0.5 + 0.2 * np.sin(6 * x), 0.5 + 0.2 * np.cos(6 * y), np.ones_like(x)], -1)
        self.assertLess(texcomp.normal_error(n), 1.5)

    def test_uncorrelated_orm_channels_fail_bc1(self):
        rng = np.random.default_rng(0)
        orm = rng.random((64, 64, 3))
        g, b = texcomp.orm_error(orm)
        self.assertGreater(max(g, b), texcomp.ORM_LEVELS)

    def test_sizes_not_multiple_of_four(self):
        img = np.random.default_rng(1).random((6, 6, 3))
        self.assertEqual(texcomp.blocks(img, n=8).shape[1:], (16, 3))
        self.assertEqual(texcomp.bc4(np.zeros((3, 16))).shape, (3, 16))

    def test_blocks_deterministic_and_sampled(self):
        img = np.random.default_rng(2).random((64, 64, 3))
        a, b = texcomp.blocks(img, n=10, seed=3), texcomp.blocks(img, n=10, seed=3)
        self.assertEqual(a.shape, (10, 16, 3))
        self.assertTrue(np.array_equal(a, b))
        self.assertFalse(np.array_equal(a, texcomp.blocks(img, n=10, seed=4)))

    def test_bc4_flat_and_two_level_blocks(self):
        flat = np.full((1, 16), 0.4)
        self.assertTrue(np.allclose(texcomp.bc4(flat), np.round(0.4 * 255) / 255))
        two = np.array([[0.2] * 8 + [0.8] * 8])
        self.assertTrue(np.allclose(texcomp.bc4(two), np.round(two * 255) / 255))

    def test_bc1_constant_block(self):
        b = np.full((1, 16, 3), 0.5)
        out = texcomp.bc1(b)
        self.assertEqual(out.shape, (1, 16, 3))
        self.assertLess(np.abs(out - b).max() * 255, 5.0)     # within the 5:6:5 step

    def test_normal_error_large_for_noisy_normals(self):
        rng = np.random.default_rng(5)
        v = rng.normal(size=(64, 64, 3))
        v[:, :, 2] = np.abs(v[:, :, 2]) + 0.2
        v /= np.linalg.norm(v, axis=-1, keepdims=True)
        self.assertGreater(texcomp.normal_error(v * 0.5 + 0.5), texcomp.NORMAL_DEG)

    def test_job_contents(self):
        j = texcomp.job({"ORM": "high"}, "mobile")
        self.assertEqual(set(j), {"unreal", "godot", "etc2_astc"})
        self.assertEqual(j["unreal"]["ORM"], "TC_BC7")
        self.assertEqual(j["unreal"]["Normal"], "TC_NORMALMAP")
        self.assertEqual(j["godot"]["ORM"]["compress/high_quality"], "true")
        self.assertEqual(set(j["godot"]), set(texcomp.MAPS))
        self.assertTrue(j["etc2_astc"])

    def test_map_of_with_path_separator(self):
        self.assertEqual(texcomp.map_of("C:\\tmp\\Crate_T_Crate_ORM.png.import"), "ORM")
        self.assertEqual(texcomp.map_of("out/godot/T_Crate_Normal.png"), "Normal")
        self.assertIsNone(texcomp.map_of("dir_ORM/icon.png"))

    def test_error_estimates_take_single_channel_and_do_not_copy_the_image(self):
        gray = np.random.default_rng(6).random((16, 16))
        with self.assertRaisesRegex(ValueError, "3 channels"):
            texcomp.orm_error(gray)
        with self.assertRaisesRegex(ValueError, "3 channels"):
            texcomp.normal_error(gray)
        big = np.random.default_rng(7).random((64, 64, 4)).astype(np.float32)
        orig = np.asarray
        seen = []
        real = np.asarray

        def spy(a, *args, **kw):
            seen.append((getattr(a, "shape", None), kw.get("dtype")))
            return real(a, *args, **kw)
        np.asarray = spy
        try:
            texcomp.orm_error(big)
        finally:
            np.asarray = orig
        self.assertFalse(any(sh is not None and sh[:2] == big.shape[:2] and dt is float for sh, dt in seen), seen)


if __name__ == "__main__":
    unittest.main()
