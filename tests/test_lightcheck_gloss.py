"""Gloss part of the engine material check (game/lightcheck.py), without Blender or an engine: synthetic renders of
a GGX/Lambert surface under the 'spec' light (from the camera) and the key light (30 degrees off).
python -m unittest tests.test_lightcheck_gloss -v"""
import importlib.util
import math
import os
import unittest

import numpy as np

GAME = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src", "vibeblend", "blender_addon",
                    "game")
spec = importlib.util.spec_from_file_location("vb_lightcheck", os.path.join(GAME, "lightcheck.py"))
L = importlib.util.module_from_spec(spec)
spec.loader.exec_module(L)

N = 96
WOOD = (0.65, 0.4, 0.0)    # roughness, base colour, metallic (the test crate's materials)
STEEL = (0.35, 0.6, 1.0)


def _ggx(cos_h, r):
    a2 = (r * r) ** 2
    return a2 / (math.pi * (cos_h * cos_h * (a2 - 1.0) + 1.0) ** 2)


def _g1(c, r):
    k = r * r / 2.0
    return c / (c * (1.0 - k) + k)


def shade(nl, nv, th, r, base, metal):
    f0 = 0.04 * (1.0 - metal) + base * metal
    spec_ = f0 * _ggx(np.cos(th), r) * _g1(nl, r) * _g1(nv, r) / (4.0 * nl * nv) * nl
    return base * (1.0 - metal) / math.pi * nl + spec_


def renders(left=WOOD, right=STEEL, shadow=False):
    """A square facing the camera, left half one material, right half another; a small normal-map ripple tilts the
    normal in the key light's plane. Returns (spec image, key image, roughness pass, metallic pass, albedo)."""
    y, x = np.mgrid[0:N, 0:N].astype(np.float64)
    inside = (np.abs(x - N / 2) < N * 0.4) & (np.abs(y - N / 2) < N * 0.4)
    t = np.radians(3.0) * np.sin(x / 5.0) * np.cos(y / 7.0)
    mats = np.where(x < N / 2, 0, 1)
    spec_img, key_img = np.zeros((N, N)), np.zeros((N, N))
    rough, metal, alb = np.zeros((N, N)), np.zeros((N, N)), np.zeros((N, N))
    k = math.radians(L.KEY_DEG)
    for i, (r, base, m) in enumerate((left, right)):
        sel = inside & (mats == i)
        nv = np.cos(t)
        spec_img[sel] = shade(np.cos(t), nv, np.abs(t), r, base, m)[sel]
        key_img[sel] = shade(np.cos(k - t), nv, np.abs(k / 2 - t), r, base, m)[sel]
        rough[sel], metal[sel], alb[sel] = r, m, base * (1 - m)
    if shadow:  # the key light leaves a strip in shadow
        key_img[inside & (y > N * 0.75)] = 0.0
    img = lambda a: np.repeat(a[..., None], 4, axis=2).astype(np.float32)  # noqa: E731
    return {"spec": img(spec_img), "key": img(key_img), "roughness": img(rough), "metallic": img(metal),
            "albedo": img(np.where(inside, np.maximum(alb, 1e-3), 0.0))}


def gloss(e, b):
    inside = L._erode((L._lum(b["albedo"]) > 1e-6) | (L._lum(b["key"]) > 1e-6), 2)
    return L._gloss(e, b, inside)


class Gloss(unittest.TestCase):
    def test_mirror_passes_and_caps_steel(self):
        b = renders()
        r = gloss({k: b[k] for k in ("spec", "key")}, b)
        self.assertEqual(r["result"], "pass", r)
        by = {g["region"]: g for g in r["regions"]}
        self.assertEqual(sorted(by), ["roughness 0.35, metal", "roughness 0.65"])
        self.assertEqual(by["roughness 0.35, metal"]["blender"], L.GLOSS_CAP)  # steel: highlight far above 16x
        self.assertLess(by["roughness 0.65"]["blender"], 0.6)

    def test_exposure_cancels(self):
        b = renders()
        r = gloss({k: b[k] * 3.3 for k in ("spec", "key")}, b)
        self.assertEqual(r["result"], "pass", r)

    def test_metallic_not_wired_is_duller(self):
        b, e = renders(), renders(right=(STEEL[0], STEEL[1], 0.0))
        r = gloss(e, b)
        self.assertEqual(r["result"], "fail")
        self.assertIn("roughness 0.35, metal", r["why"])
        self.assertIn("engine duller: roughness too high or metallic not wired?", r["why"])
        self.assertNotIn("roughness 0.65", r["why"])

    def test_roughness_not_wired_on_steel(self):
        b, e = renders(), renders(left=(0.5, WOOD[1], 0.0), right=(0.5, STEEL[1], 1.0))
        r = gloss(e, b)
        self.assertEqual(r["result"], "fail")
        self.assertIn("roughness 0.35, metal", r["why"])

    def test_inverted_roughness_is_shinier(self):
        b, e = renders(), renders(left=(1 - WOOD[0], WOOD[1], 0.0), right=(1 - STEEL[0], STEEL[1], 1.0))
        r = gloss(e, b)
        self.assertEqual(r["result"], "fail")
        self.assertIn("roughness 0.65 (", r["why"])
        self.assertIn("engine shinier: roughness not wired or too low?", r["why"])

    def test_key_shadow_left_out(self):
        b = renders(shadow=True)
        e = {k: b[k].copy() for k in ("spec", "key")}
        e["key"][e["key"] == 0] = 1e-4  # the engine's shadow is not quite black
        r = gloss(e, b)
        self.assertEqual(r["result"], "pass", r)

    def test_without_spec_render_skips(self):
        b = renders()
        r = gloss({"key": b["key"]}, b)
        self.assertEqual((r["result"], r["why"]), ("skipped", "no spec render"))

    def test_albedo_regions_without_passes(self):
        b = renders()
        del b["roughness"], b["metallic"]
        e = renders(right=(STEEL[0], STEEL[1], 0.0))
        r = gloss(e, b)
        self.assertEqual(r["result"], "fail")
        self.assertIn("albedo", r["why"])

    def test_views_have_spec_from_the_camera(self):
        v = L.views((-0.5, -0.3, 0.0), (0.5, 0.3, 0.6))[0]
        self.assertEqual(sorted(v["lights"]), ["h+", "h-", "key", "spec", "v+", "v-"])
        self.assertEqual(v["lights"]["spec"], v["forward"])  # travels along the camera's view


if __name__ == "__main__":
    unittest.main()
