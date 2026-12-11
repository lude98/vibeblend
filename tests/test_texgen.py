"""Procedural texture layers (game/texgen.py) and material presets (game/materials.py), without Blender:
python -m unittest tests.test_texgen -v"""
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


texgen = _load("texgen")
materials = _load("materials")


def srgb8(lin):
    lin = np.clip(lin, 0.0, 1.0)
    return 255.0 * np.where(lin <= 0.0031308, lin * 12.92, 1.055 * np.power(lin, 1.0 / 2.4) - 0.055)


def quad(size=0.2, res=64, z=0.0, flip_u=False):
    """A size x size m quad in the xy plane at height z, UVs 0..1 (u along +x, or -x with flip_u): rasterized
    inputs for generate()."""
    uv = np.array([[[0, 0], [1, 0], [1, 1]], [[0, 0], [1, 1], [0, 1]]], dtype=np.float64)
    xy = uv * size
    if flip_u:
        xy[..., 0] = size - xy[..., 0]
    P = np.concatenate([xy, np.full((2, 3, 1), z)], axis=-1)
    N = np.tile([0.0, 0.0, 1.0], (2, 3, 1))
    T = np.tile([-1.0 if flip_u else 1.0, 0.0, 0.0], (2, 3, 1))
    S = np.ones((2, 3))
    tri, bary = texgen.rasterize(uv, res, res)
    corner = {"P": P, "N": N, "T": T, "S": S}
    return tri, bary, corner, res / size


def make(preset, res=64, maps=None, mat=0, **kw):
    tri, bary, corner, dens = quad(res=res, **kw)
    face = {"mat": np.array([mat, mat]), "part": np.array([0, 0])}
    parts = [{"a1": (1.0, 0.0, 0.0), "a2": (0.0, 1.0, 0.0), "c": (0.1, 0.12, -0.06)}]
    pr = [materials.resolve(preset)] if isinstance(preset, (str, dict)) else preset
    return texgen.generate(tri, bary, corner, face, maps or {}, pr, parts, dens)


class Noise(unittest.TestCase):
    def test_deterministic_and_bounded(self):
        p = np.random.default_rng(0).uniform(-50, 50, (20000, 3))
        a, b = texgen.noise3(p, 3), texgen.noise3(p, 3)
        self.assertTrue(np.array_equal(a, b))
        self.assertLessEqual(float(np.abs(a).max()), 1.0)
        self.assertGreater(float(a.std()), 0.1)
        self.assertFalse(np.array_equal(a, texgen.noise3(p, 4)))  # the seed changes the pattern

    def test_continuous(self):
        p = np.random.default_rng(1).uniform(-5, 5, (5000, 3))
        d = np.abs(texgen.noise3(p, 0) - texgen.noise3(p + 1e-4, 0))
        self.assertLess(float(d.max()), 2e-3)

    def test_fbm_drops_octaves_above_nyquist(self):
        p = np.random.default_rng(2).uniform(0, 1, (4000, 3))
        full = texgen.fbm(p, 10.0, 4, 1)
        cut = texgen.fbm(p, 10.0, 4, 1, nyquist=25.0)  # 10 and 20 stay, 40 and 80 go
        two = (texgen.noise3(p * 10.0, 131) + 0.5 * texgen.noise3(p * 20.0, 132)) / 1.875
        self.assertTrue(np.allclose(cut, two, atol=1e-6))
        self.assertFalse(np.allclose(full, cut))


class Raster(unittest.TestCase):
    def test_half_square(self):
        tri, bary = texgen.rasterize(np.array([[[0, 0], [1, 0], [0, 1]]], float), 8, 8)
        self.assertEqual(int((tri >= 0).sum()), 36)  # pixel centres with x + y <= 8
        uv = texgen.interpolate(tri, bary, np.array([[[0, 0], [1, 0], [0, 1]]], float))
        ys, xs = np.nonzero(tri >= 0)
        self.assertTrue(np.allclose(uv[ys, xs], np.stack([(xs + 0.5) / 8, (ys + 0.5) / 8], -1), atol=1e-6))

    def test_first_triangle_keeps_pixel(self):
        t = [[0, 0], [1, 0], [0, 1]]
        tri, _b = texgen.rasterize(np.array([t, t], float), 8, 8)
        self.assertEqual(set(np.unique(tri[tri >= 0]).tolist()), {0})

    def test_gather(self):
        tri, _b = texgen.rasterize(np.array([[[0, 0], [1, 0], [1, 1]], [[0, 0], [1, 1], [0, 1]]], float), 4, 4)
        g = texgen.gather(tri, np.array([5, 7]))
        self.assertEqual(set(np.unique(g).tolist()), {5, 7})


class Normals(unittest.TestCase):
    def test_rnm_identities(self):
        rng = np.random.default_rng(3)
        base = texgen._unit(rng.normal(size=(100, 3)) * (0.3, 0.3, 0.0) + (0, 0, 1)).astype(np.float32)
        flat = np.tile(np.float32([0, 0, 1]), (100, 1))
        self.assertTrue(np.allclose(texgen.rnm(base, flat), base, atol=1e-5))
        self.assertTrue(np.allclose(texgen.rnm(flat, base), base, atol=1e-5))

    def test_ramp_slope(self):
        tri, bary, corner, dens = quad(res=32)
        P = texgen.interpolate(tri, bary, corner["P"])
        m = tri >= 0
        hgt = (0.1 * P[..., 0]).astype(np.float32)  # rises 0.1 m per m along +u
        n = texgen.height_normal(hgt, P, m, 1.0 / dens)
        want = texgen._unit(np.array([-0.1, 0.0, 1.0]))
        self.assertTrue(np.allclose(n[m], want, atol=1e-4))  # borders (one-sided) included

    def test_mirrored_island_keeps_uv_slope(self):  # the shader's tangent frame mirrors it back
        tri, bary, corner, dens = quad(res=32, flip_u=True)
        P = texgen.interpolate(tri, bary, corner["P"])
        m = tri >= 0
        hgt = (0.1 * P[..., 0]).astype(np.float32)  # rises along +x = -u
        n = texgen.height_normal(hgt, P, m, 1.0 / dens)
        self.assertTrue(np.allclose(n[m], texgen._unit(np.array([0.1, 0.0, 1.0])), atol=1e-4))

    def test_isolated_texel_flat(self):
        m = np.zeros((5, 5), bool)
        m[2, 2] = True
        P = np.zeros((5, 5, 3), np.float32)
        n = texgen.height_normal(np.ones((5, 5), np.float32), P, m, 0.001)
        self.assertTrue(np.allclose(n[2, 2], (0, 0, 1)))


class Presets(unittest.TestCase):
    def test_resolve(self):
        with self.assertRaises(ValueError) as e:
            materials.resolve("wod")
        self.assertIn("wood", str(e.exception))
        with self.assertRaises(ValueError) as e:
            materials.resolve({"preset": "wood", "colour": (1, 0, 0)})
        self.assertIn("color", str(e.exception))
        with self.assertRaises(ValueError):
            materials.resolve({"preset": "steel", "wear": 2.0})
        r = materials.resolve({"preset": "wood", "color": (0.4, 0.2, 0.1), "seed": 3})
        self.assertEqual((r["color"], r["seed"], r["preset"]), ((0.4, 0.2, 0.1), 3, "wood"))

    def test_worn_colours_follow_the_base_colour(self):
        wood = materials.PRESETS["wood"]
        half = tuple(c / 2 for c in wood["color"])
        r = materials.resolve({"preset": "wood", "color": half})
        for k in ("wear_color", "scratch_color"):  # the same wood, worn: half as bright too
            self.assertTrue(np.allclose(r[k], [c / 2 for c in wood[k]]), k)
        r = materials.resolve({"preset": "wood", "color": half, "wear_color": (0.5, 0.4, 0.3)})
        self.assertEqual(r["wear_color"], (0.5, 0.4, 0.3))  # given: kept
        pm = materials.PRESETS["painted_metal"]
        r = materials.resolve({"preset": "painted_metal", "color": (0.5, 0.1, 0.1)})
        self.assertEqual(r["wear_color"], pm["wear_color"])  # the steel under the paint keeps its colour

    def test_presets_pbr_valid(self):
        res = 96
        curv = np.full((res, res), 0.5, np.float32)
        curv[:, :12] = 1.0  # a convex edge band
        ao = np.ones((res, res), np.float32)
        ao[:, -12:] = 0.3   # a cavity
        for name in materials.PRESETS:
            with self.subTest(name):
                out = make(name, res=res, maps={"curvature": curv, "ao": ao}, z=0.0)
                m = out["mask"]
                col, metal = out["basecolor"][m], out["metallic"][m]
                lum = srgb8(col).mean(-1)
                metallic = metal > 0.5
                self.assertLess(float(((metal > 0.15) & (metal < 0.85)).mean()), 0.1)
                if (~metallic).any():
                    bad = (lum[~metallic] < 30) | (lum[~metallic] > 240)
                    self.assertLess(float(bad.mean()), 0.05, (name, np.percentile(lum[~metallic], [1, 50, 99])))
                if metallic.any():
                    self.assertLess(float((lum[metallic] < 180).mean()), 0.05, name)
                rough = out["roughness"][m]
                self.assertTrue(0.02 <= rough.min() and rough.max() <= 1.0)
                nz = out["normal"][m] * 2.0 - 1.0
                self.assertTrue(np.allclose(np.linalg.norm(nz, axis=-1), 1.0, atol=1e-3))
                self.assertGreater(float(nz[:, 2].min()), 0.3)


BANDS = {  # spec section 8: mean roughness, p5..p95 inside (lo, hi) +- 0.03, colour spread (std of log luminance)
    "stone": (0.79, (0.70, 0.90), (0.15, 0.40)), "concrete": (0.85, (0.78, 0.92), (0.06, 0.20)),
    "plaster": (0.85, (0.80, 0.92), (0.05, 0.12)), "fabric": (0.78, (0.65, 0.91), (0.08, 0.25)),
    "leather": (0.64, (0.50, 0.72), (0.08, 0.25)), "ceramic": (0.12, (0.08, 0.20), (0.02, 0.08))}


class NewPresets(unittest.TestCase):
    def test_flat_plate_in_band(self):
        for name, (mean, (lo, hi), (c0, c1)) in BANDS.items():
            out = make(name, res=512, size=0.25)                 # 2048 px/m, as docs/texturierung.md
            m = out["mask"]
            r = out["roughness"][m]
            lum = (out["basecolor"][m] * texgen.LUM).sum(-1)
            spread = float(np.log(np.maximum(lum, 1e-4)).std())
            with self.subTest(name):
                self.assertAlmostEqual(float(r.mean()), mean, delta=0.04)
                self.assertGreaterEqual(float(np.percentile(r, 5)), lo - 0.03)
                self.assertLessEqual(float(np.percentile(r, 95)), hi + 0.03)
                self.assertTrue(c0 <= spread <= c1, spread)


class Generate(unittest.TestCase):
    def test_deterministic(self):
        a, b = make("wood"), make("wood")
        for k in ("basecolor", "roughness", "metallic", "normal"):
            self.assertTrue(np.array_equal(a[k], b[k]), k)
        c = make({"preset": "wood", "seed": 1})
        self.assertFalse(np.array_equal(a["basecolor"], c["basecolor"]))

    def test_unmapped_keeps_baked(self):
        base = np.full((64, 64, 3), 0.25, np.float32)
        out = make("wood", maps={"basecolor": base}, mat=-1)
        m = out["mask"]
        self.assertTrue(np.allclose(out["basecolor"][m], 0.25))
        self.assertTrue(np.allclose(out["normal"][m], (0.5, 0.5, 1.0)))
        self.assertEqual(out["missing"], [])

    def test_missing_maps_named(self):
        self.assertEqual(make("steel")["missing"], ["ao", "curvature"])

    def test_wear_on_convex_edges(self):
        res = 64
        curv = np.full((res, res), 0.5, np.float32)
        curv[:, :10] = 1.0
        out = make({"preset": "painted_metal", "scratches": 0.0}, res=res, maps={"curvature": curv})
        metal = out["metallic"]
        self.assertGreater(float(metal[:, 1:9].mean()), 0.4)   # bare steel on the edge band
        self.assertLess(float(metal[:, 20:].mean()), 0.02)     # paint elsewhere

    def test_grip_wears_around_the_grip_points(self):
        res = 64
        base = {"preset": "painted_metal", "scratches": 0.0, "dirt": 0.0}
        out = make(dict(base), res=res)
        pr = materials.resolve(dict(base))
        pr["grip_points"] = [[0.05, 0.1, 0.0]]  # the quad spans 0..0.2 m: a grip on its left half
        got = make([pr], res=res)
        near, far = (slice(28, 36), slice(12, 20)), (slice(28, 36), slice(52, 60))
        self.assertGreater(float(got["metallic"][near].mean()), 0.4)            # bare steel where hands hold it
        self.assertLess(float(got["roughness"][near].mean()), float(out["roughness"][near].mean()) - 0.1)
        np.testing.assert_allclose(got["basecolor"][far], out["basecolor"][far])  # untouched beyond grip_radius
        pr0 = dict(pr, grip=0.0)
        np.testing.assert_allclose(make([pr0], res=res)["basecolor"], out["basecolor"])
        self.assertEqual(materials.resolve({"preset": "wood", "grips": ["SOCKET_Handle", (0, 1, 2)]})["grips"],
                         ["SOCKET_Handle", (0.0, 1.0, 2.0)])
        for bad in ({"grips": "SOCKET_Handle"}, {"grips": [(1, 2)]}, {"grip_radius": 0}, {"grip": 2}):
            with self.assertRaises(ValueError, msg=bad):
                materials.resolve(dict(bad, preset="wood"))

    def test_own_layers_from_mask_expressions(self):
        res = 64
        base = {"preset": "painted_metal", "scratches": 0.0, "dirt": 0.0, "wear": 0.0}
        out = make(dict(base), res=res)
        stripe = {"mask": "step(0.1, x)", "color": (0.8, 0.6, 0.0), "roughness": 0.3}  # the quad's right half
        got = make(dict(base, layers=[stripe]), res=res)
        right, left = (slice(None), slice(40, 60)), (slice(None), slice(4, 24))
        np.testing.assert_allclose(got["basecolor"][right], np.broadcast_to((0.8, 0.6, 0.0), (res, 20, 3)), atol=1e-6)
        np.testing.assert_allclose(got["roughness"][right], 0.3, atol=1e-6)
        np.testing.assert_allclose(got["basecolor"][left], out["basecolor"][left])
        half = make(dict(base, layers=[dict(stripe, opacity=0.5)]), res=res)["basecolor"][right]
        np.testing.assert_allclose(half, 0.5 * (out["basecolor"][right] + np.array((0.8, 0.6, 0.0))), atol=1e-5)
        chip = make(dict(base, layers=[{"mask": "x > 0.1", "metallic": 1, "color": (0.6, 0.6, 0.6),
                                        "height": -0.001}]), res=res)
        self.assertEqual(float(chip["metallic"][right].min()), 1.0)       # bare steel, binary
        self.assertEqual(float(chip["metallic"][left].max()), 0.0)
        self.assertAlmostEqual(float((out["height"][right] - chip["height"][right]).mean()), 0.001, places=6)
        moss = make(dict(base, layers=[{"mask": "smoothstep(0.7, 0.9, up) * smoothstep(0.5, 0.6, noise(40))",
                                        "color": (0.1, 0.3, 0.05)}]), res=res)["basecolor"]
        covered = float((np.abs(moss - out["basecolor"]).max(-1) > 0.05).mean())
        self.assertTrue(0.15 < covered < 0.85, covered)                    # patches on the up-facing quad
        q = np.random.default_rng(1).uniform(0, 1, (20000, 3))
        nz = texgen.eval_mask("noise(5)", {}, q, 1000.0, 3)
        self.assertTrue(0.0 <= nz.min() and nz.max() <= 1.0 and abs(float(nz.mean()) - 0.5) < 0.05, nz.mean())
        self.assertIsNone(texgen.check_mask("clip(1 - cavity * 2, 0, 1) * (height < 0.1) + 0.5 * grip"))
        for bad in ("up >", "upp", "open('x')", "noise(up)", "0 < up < 1", "smoothstep(0, 1)", "'a'", "noise"):
            self.assertIsNotNone(texgen.check_mask(bad), bad)
        for bad in ([{"mask": "up"}], [{"mask": "upp", "color": (0, 0, 0)}], {"mask": "up", "color": (0, 0, 0)},
                    [{"mask": "up", "metallic": 0.5}], [{"mask": "up", "height": 0.1}], [{"mask": "up", "colour": 1}]):
            with self.assertRaises(ValueError, msg=bad):
                materials.resolve({"preset": "wood", "layers": bad})

    def test_grain_runs_along_the_axis(self):
        out = make({"preset": "wood", "wear": 0.0, "dirt": 0.0, "scratches": 0.0, "color_var": 0.0}, res=96)
        lum = out["basecolor"].mean(-1)[4:-4, 4:-4]
        along = float(np.abs(np.diff(lum, axis=1)).mean())   # u = x = the grain axis
        across = float(np.abs(np.diff(lum, axis=0)).mean())
        self.assertLess(along * 2.0, across, (along, across))

    def test_end_of_a_box_piece_has_streaks_not_blots(self):  # look 2, image 03: the crate's ends were cloudy
        # the end face (normal +x) of a 0.7 x 0.39 x 0.31 m box made as one piece: its fibres run along y there
        px = 1000.0
        yy, zz = np.meshgrid((np.arange(300) + 0.5) / px - 0.15, (np.arange(200) + 0.5) / px - 0.1)
        p = np.stack([np.full(yy.size, 0.351), yy.ravel(), zz.ravel()], -1)
        k = len(p)
        pr = materials.resolve({"preset": "wood", "wear": 0.0, "dirt": 0.0, "scratches": 0.0, "edge_dirt": 0.0})
        col = texgen._material(pr, p, np.tile((1.0, 0, 0), (k, 1)), np.tile((1.0, 0, 0), (k, 1)),
                               np.tile((0, 1.0, 0), (k, 1)), np.zeros((k, 3)), None, None, -0.15,
                               texgen.NYQUIST * px)[0]
        lum = col.mean(-1).reshape(200, 300)
        along = float(np.abs(np.diff(lum, axis=1)).mean())   # y: the fibres
        across = float(np.abs(np.diff(lum, axis=0)).mean())
        self.assertLess(along * 2.0, across, (along, across))

    def test_scratch_length(self):
        self.assertEqual(materials.resolve("wood")["scratch_len"], 0.08)
        self.assertEqual(materials.resolve("steel")["scratch_len"], 0.12)
        with self.assertRaises(ValueError):
            materials.resolve({"preset": "wood", "scratch_len": 0.0})

    def test_piece_tone(self):
        tri, bary, corner, dens = quad(res=64)
        face = {"mat": np.array([0, 0]), "part": np.array([0, 1])}  # the two triangles: two pieces
        parts = [{"a1": (1.0, 0.0, 0.0), "a2": (0.0, 1.0, 0.0), "c": c} for c in ((0.1, 0.1, -0.05), (0.4, -0.3, 0.2))]
        lower = np.tril(np.ones((64, 64), bool), -3)  # rows below the diagonal (v < u): the first triangle
        upper = np.triu(np.ones((64, 64), bool), 3)

        def ratio(pv):
            pr = materials.resolve({"preset": "wood", "piece_var": pv, "wear": 0.0, "dirt": 0.0, "scratches": 0.0})
            lum = texgen.generate(tri, bary, corner, face, {}, [pr], parts, dens)["basecolor"].mean(-1)
            return float(lum[upper].mean() / lum[lower].mean())
        # the piece's tone: noise at its ring centre, seed 0 -> s + 15 = 32
        n = [float(np.clip(1.6 * texgen.noise3(np.array([p["c"]]) * 3.7 + 0.31, 32), -1, 1)[0]) for p in parts]
        b = 1.0 if (tri[upper] == 1).all() else -1.0  # which piece the upper rows show
        want = ((1 + 0.3 * n[1]) / (1 + 0.3 * n[0])) ** b
        self.assertAlmostEqual(ratio(0.3) / ratio(0.0), want, delta=1e-3)
        self.assertGreater(abs(want - 1.0), 0.05)

    def test_edge_dirt_darkens_convex_edges(self):
        res = 64
        curv = np.full((res, res), 0.5, np.float32)
        curv[:, :12] = 0.8
        out = make({"preset": "wood", "wear": 0.0, "dirt": 0.0, "scratches": 0.0, "edge_dirt": 0.6}, res=res,
                   maps={"curvature": curv})
        clean = make({"preset": "wood", "wear": 0.0, "dirt": 0.0, "scratches": 0.0, "edge_dirt": 0.0}, res=res,
                     maps={"curvature": curv})
        a, b = out["basecolor"].mean(-1), clean["basecolor"].mean(-1)
        self.assertLess(float(a[:, 2:10].mean()), 0.85 * float(b[:, 2:10].mean()))
        self.assertTrue(np.allclose(a[:, 20:], b[:, 20:]))  # flat: untouched

    def test_dirt_in_cavity(self):
        res = 64
        ao = np.ones((res, res), np.float32)
        ao[:, -12:] = 0.2
        out = make({"preset": "plastic", "scratches": 0.0, "wear": 0.0}, res=res, maps={"ao": ao}, z=0.5)
        lum = out["basecolor"].mean(-1)
        self.assertLess(float(lum[:, -10:].mean()), 0.8 * float(lum[:, 10:40].mean()))

    def test_detail_normal_in_tangent_space(self):
        out = make("wood", res=256)  # 0.8 mm texels, as at 2048 px on the reference crate
        nz = out["normal"][out["mask"]] * 2.0 - 1.0
        tilt = np.degrees(np.arccos(np.clip(nz[:, 2], -1, 1)))
        self.assertGreater(float(np.percentile(tilt, 90)), 2.0)   # grain grooves and dents show
        self.assertLess(float(np.percentile(tilt, 50)), 30.0)

    def test_emission_covered_by_dirt(self):
        res = 64
        ao = np.ones((res, res), np.float32)
        ao[:, -12:] = 0.2   # a cavity: dirt over the glowing surface
        glow = {"preset": "plastic", "emission": (1.0, 0.5, 0.25), "emission_strength": 4.0, "scratches": 0.0,
                "wear": 0.0}
        clean = make(dict(glow, dirt=0.0), res=res, maps={"ao": ao}, z=0.5)["emissive"]
        self.assertTrue(np.allclose(clean, (4.0, 2.0, 1.0)))                      # colour times strength
        e = make(glow, res=res, maps={"ao": ao}, z=0.5)["emissive"]
        self.assertTrue(np.allclose(e[..., 1] * 2.0, e[..., 0], atol=1e-5))      # the colour's ratio holds
        self.assertLess(float(e[:, -10:, 0].mean()), 0.8 * float(e[:, 10:40, 0].mean()))  # dirt covers it
        self.assertEqual(float(make("plastic", res=res)["emissive"].max()), 0.0)  # no emission: black

    def test_unmapped_keeps_baked_emission(self):
        glow = np.zeros((64, 64, 3), np.float32)
        glow[..., 2] = 2.5
        out = make("wood", maps={"emission": glow}, mat=-1)
        self.assertTrue(np.allclose(out["emissive"][out["mask"]], (0.0, 0.0, 2.5)))

    def test_height_is_relief_plus_detail(self):
        res = 64
        relief = np.full((res, res), 0.003, np.float32)   # the high 3 mm above the low
        flat = make({"preset": "plastic", "depth": 0.0}, res=res, maps={"height": relief})
        m = flat["mask"]
        self.assertTrue(np.allclose(flat["height"][m], 0.003))
        self.assertTrue(np.allclose(flat["normal"][m], (0.5, 0.5, 1.0), atol=1e-4))  # the map carries the relief
        detail = make("wood", res=res, maps={"height": relief})
        d = detail["height"][m] - 0.003
        self.assertGreater(float(d.std()), 1e-5)                                  # grain and dents
        self.assertLess(float(np.abs(d).max()), 0.002)                            # sub-millimetre
        kept = make("wood", res=res, maps={"height": relief}, mat=-1)              # unmapped: the relief alone
        self.assertTrue(np.allclose(kept["height"][m], 0.003))

    def test_triplanar_projects_by_the_normal(self):
        ramp = np.tile(np.linspace(0.0, 1.0, 64, dtype=np.float32), (64, 1))   # u from 0 to 1 across a tile
        p = np.array([[0.05, 0.02, 0.07], [0.02, 0.05, 0.07]])  # away from the tile border (it wraps)
        up = texgen.triplanar(ramp, p, np.tile([0.0, 0.0, 1.0], (2, 1)), (0.2, 0.2))  # z: u along x
        self.assertAlmostEqual(float(up[0]), 0.25, delta=0.02)
        self.assertAlmostEqual(float(up[1]), 0.1, delta=0.02)
        side = texgen.triplanar(ramp, p, np.tile([1.0, 0.0, 0.0], (2, 1)), (0.2, 0.2))  # x: u along y
        self.assertAlmostEqual(float(side[1]), 0.25, delta=0.02)
        tilt = texgen.triplanar(ramp, p[:1], np.array([[0.7071, 0.0, 0.7071]]), (0.2, 0.2))
        self.assertAlmostEqual(float(tilt[0]), 0.5 * 0.1 + 0.5 * 0.25, delta=0.02)  # blended halfway
        self.assertEqual(texgen.mip(np.ones((64, 64, 3), np.float32), 4).shape, (16, 16, 3))

    def test_base_texture_replaces_base_colour(self):
        red = np.zeros((32, 32, 3), np.float32)
        red[..., 0] = 0.5
        tx = {"color": red, "rough": np.full((32, 32), 0.9, np.float32), "size": (0.1, 0.1)}
        clean = {"preset": "wood", "wear": 0.0, "dirt": 0.0, "scratches": 0.0, "edge_dirt": 0.0, "piece_var": 0.0,
                 "texture": "planks"}
        tri, bary, corner, dens = quad(res=64)
        face = {"mat": np.array([0, 0]), "part": np.array([0, 0])}
        parts = [{"a1": (1.0, 0.0, 0.0), "a2": (0.0, 1.0, 0.0), "c": (0.1, 0.12, -0.06)}]
        out = texgen.generate(tri, bary, corner, face, {}, [materials.resolve(clean)], parts, dens, {0: tx})
        m = out["mask"]
        self.assertTrue(np.allclose(out["basecolor"][m], (0.5, 0.0, 0.0), atol=1e-4))   # no grain, no variation
        self.assertTrue(np.allclose(out["roughness"][m], 0.9, atol=1e-4))
        curv = np.full((64, 64), 0.5, np.float32)
        curv[:, :12] = 1.0
        worn = texgen.generate(tri, bary, corner, face, {"curvature": curv},
                               [materials.resolve(dict(clean, wear=0.8))], parts, dens, {0: tx})
        self.assertGreater(float(np.abs(worn["basecolor"][:, :10] - (0.5, 0.0, 0.0)).max()), 0.05)  # layers stay
        self.assertTrue(np.allclose(worn["basecolor"][:, 30:], (0.5, 0.0, 0.0), atol=1e-4))

    def test_emission_keys_validated(self):
        r = materials.resolve({"preset": "plastic", "emission": (1, 1, 1), "emission_strength": 20})
        self.assertEqual((r["emission"], r["emission_strength"]), ((1.0, 1.0, 1.0), 20.0))
        self.assertEqual(materials.resolve("steel")["emission"], (0.0, 0.0, 0.0))
        r = materials.resolve({"preset": "wood", "texture": " wood_planks ", "texture_scale": 2})
        self.assertEqual((r["texture"], r["texture_scale"]), ("wood_planks", 2.0))
        self.assertIsNone(materials.resolve("wood")["texture"])
        for bad in ({"emission": (2, 0, 0)}, {"emission": 1.0}, {"emission_strength": -1}, {"texture": 3},
                    {"texture": " "}, {"texture_scale": 0}):
            with self.assertRaises(ValueError, msg=bad):
                materials.resolve(dict(bad, preset="plastic"))


def layout(quads, res):
    """Quads (4 corners, counter-clockwise seen from outside) as triangles, each its own UV island in a 3 x 2 grid
    (margins of 4 texels): rasterized inputs for generate(), the quad of every triangle, density px/m."""
    cell, pad = 1.0 / 3.0, 4.0 / res
    longest = max(max(np.linalg.norm(q[1] - q[0]), np.linalg.norm(q[3] - q[0])) for q in quads)
    scale = (min(cell, 0.5) - 2 * pad) / longest
    tris, nrm, uvs, faces = [], [], [], []
    for f, q in enumerate(quads):
        u, v = texgen._unit(q[1] - q[0]), texgen._unit(q[3] - q[0])
        n = np.cross(u, v)
        o = np.array([(f % 3) * cell + pad, (f // 3) * 0.5 + pad])
        quv = [o + scale * np.array([(p - q[0]) @ u, (p - q[0]) @ v]) for p in q]
        for t in ((0, 1, 2), (0, 2, 3)):
            tris.append([q[i] for i in t])
            nrm.append([n] * 3)
            uvs.append([quv[i] for i in t])
            faces.append(f)
    tri, bary = texgen.rasterize(np.array(uvs), res, res)
    return tri, bary, {"P": np.array(tris), "N": np.array(nrm)}, np.array(faces), res * scale


def box(dims=(0.3, 0.2, 0.16), res=256, smooth=False):
    """A box standing on z = 0, faces 0..5: -x, +x, -y, +y, -z, +z (see layout)."""
    h = np.asarray(dims, float) / 2.0
    quads = []
    for ax in range(3):
        for sg in (-1, 1):
            n = np.zeros(3)
            n[ax] = sg
            u = np.zeros(3)
            u[(ax + 1) % 3] = 1.0
            v = np.cross(n, u)
            c = n * h[ax] + (0.0, 0.0, h[2])
            eu, ev = u * abs(u @ h), v * abs(v @ h)
            quads.append([c - eu - ev, c + eu - ev, c + eu + ev, c - eu + ev])
    tri, bary, corner, faces, dens = layout(np.array(quads), res)
    if smooth:  # one normal per corner position: the box shaded smooth (a low poly under a normal map)
        P, N = corner["P"], corner["N"]
        _u, inv = np.unique(np.round(P.reshape(-1, 3), 6), axis=0, return_inverse=True)
        acc = np.zeros((len(_u), 3))
        np.add.at(acc, inv.ravel(), N.reshape(-1, 3))
        corner["N"] = texgen._unit(acc[inv.ravel()]).reshape(N.shape)
    return tri, bary, corner, faces, dens


def make_box(preset, res=256, maps=None, **kw):
    tri, bary, corner, faces, dens = box(res=res, **kw)
    pr = [materials.resolve(preset)] if isinstance(preset, (str, dict)) else preset
    face = {"mat": np.zeros(len(faces), np.int64), "part": np.zeros(len(faces), np.int64)}
    parts = texgen.frames(corner["P"], face["part"])
    out = texgen.generate(tri, bary, corner, face, maps or {}, pr, parts, dens)
    P = texgen.interpolate(tri, bary, corner["P"])
    return out, P, texgen.gather(tri, faces), dens


class Edges(unittest.TestCase):
    def test_box_edges_and_distances(self):
        _t, _b, corner, _f, _d = box()
        e = texgen.Edges(corner["P"], corner["N"])
        self.assertEqual(e.counts, (12, 0, 8))      # 12 convex edges, 8 corners, nothing concave
        p = np.array([[0.0, -0.1 + 0.004, 0.16],           # on the top face 4 mm in from the front top edge
                      [0.0, 0.0, 0.16]])                   # the middle of the top face
        d = e.query(p, np.array([10, 10]))
        self.assertAlmostEqual(float(d[0, 0]), 0.004, delta=2e-4)
        self.assertEqual(float(d[1, 0]), texgen.FAR)
        self.assertEqual(float(d[0, 1]), texgen.FAR)
        smooth = texgen.Edges(box(smooth=True)[2]["P"], box(smooth=True)[2]["N"])
        self.assertEqual(smooth.counts[0], 12)  # 90 degrees under smooth normals: still an edge

    def test_cylinder_facets_are_no_edges(self):
        k, r, hgt = 24, 0.03, 0.05
        a = np.linspace(0, 2 * np.pi, k, endpoint=False)
        ring = np.stack([r * np.cos(a), r * np.sin(a)], -1)
        tris, nrm = [], []
        for i in range(k):
            j = (i + 1) % k
            p0, p1 = np.r_[ring[i], 0.0], np.r_[ring[j], 0.0]
            p2, p3 = np.r_[ring[j], hgt], np.r_[ring[i], hgt]
            n0, n1 = np.r_[ring[i] / r, 0.0], np.r_[ring[j] / r, 0.0]
            tris += [[p0, p1, p2], [p0, p2, p3]]
            nrm += [[n0, n1, n1], [n0, n1, n0]]
            tris.append([np.r_[0.0, 0.0, hgt], p3, p2])  # the cap, flat
            nrm.append([np.r_[0.0, 0.0, 1.0]] * 3)
        e = texgen.Edges(np.array(tris), np.array(nrm))
        self.assertEqual(e.counts[0], k)  # the rim only, not the 24 facet edges of the smooth side

    def test_pressed_round_edge_wears(self):  # a 14 mm round (three segments, smooth): a worn edge, not a surface
        r, prof = 0.014, [(-0.1, 0.0)]
        prof += [(r * np.sin(a) - r, r * np.cos(a) - r) for a in np.radians([0, 30, 60, 90])]
        prof.append((0.0 - r, -0.1))
        prof = np.array(prof)
        seg = np.diff(prof, axis=0)
        fn = np.stack([-seg[:, 1], seg[:, 0]], -1)
        fn /= np.linalg.norm(fn, axis=1)[:, None]
        fn *= np.sign(fn[0, 1])  # outwards: up on the top face
        vn = np.vstack([fn[:1], fn[:-1] + fn[1:], fn[-1:]])
        vn /= np.linalg.norm(vn, axis=1)[:, None]
        tris, nrm = [], []
        for i in range(len(seg)):
            p = [np.r_[prof[i, 0], y, prof[i, 1]] for y in (0.0, 0.2)] + \
                [np.r_[prof[i + 1, 0], y, prof[i + 1, 1]] for y in (0.0, 0.2)]
            n = [np.r_[vn[j, 0], 0.0, vn[j, 1]] for j in (i, i, i + 1, i + 1)]
            tris += [[p[0], p[2], p[3]], [p[0], p[3], p[1]]]
            nrm += [[n[0], n[2], n[3]], [n[0], n[3], n[1]]]
        e = texgen.Edges(np.array(tris), np.array(nrm))
        self.assertGreater(float(e.s[e.kind == 0].max()), 0.6)  # the two 30-degree steps (radius 14 mm) wear


class Realism(unittest.TestCase):
    def test_wear_width_in_millimetres(self):  # no curvature bake: the mesh's own edges, at a width in metres
        base = {"preset": "painted_metal", "scratches": 0.0, "dirt": 0.0, "grip": 0.0, "wear": 0.6}
        widths = []
        for ww in (0.004, 0.008):
            out, P, _f, _d = make_box(dict(base, wear_width=ww), res=384)
            m = out["mask"] & (out["metallic"] > 0.5)
            dist = texgen.Edges(box(res=384)[2]["P"]).query(P[m], np.zeros(int(m.sum()), np.int64))[:, 0]
            self.assertGreater(int(m.sum()), 200)                           # chips along the edges
            self.assertLess(float(np.percentile(dist, 95)), 4.0 * ww)        # ... and nowhere else
            widths.append(float(dist.mean()))
        self.assertGreater(widths[1], 1.5 * widths[0], widths)              # twice the width: twice as far in
        none, _P, _f, _d = make_box(dict(base, wear=0.0), res=384)
        self.assertEqual(float(none["metallic"][none["mask"]].max()), 0.0)

    def test_wear_is_broken_up_along_the_edge(self):
        out, P, faces, dens = make_box({"preset": "painted_metal", "scratches": 0.0, "dirt": 0.0, "wear": 0.45},
                                       res=512)
        top = out["mask"] & (faces == 5)
        rim = np.minimum(0.15 - np.abs(P[..., 0]), 0.1 - np.abs(P[..., 1]))
        band = top & (rim < 0.0015)                                 # 1.5 mm along the four top edges
        worn = out["metallic"][band] > 0.5
        self.assertTrue(0.12 < float(worn.mean()) < 0.8, worn.mean())  # chipped here, intact there
        front = P[..., 1][band] < -0.0985                                # the front top edge, per centimetre
        x = np.floor((P[..., 0][band][front] + 0.15) / 0.01).astype(int)
        per = np.bincount(x, worn[front], 30) / np.maximum(np.bincount(x, minlength=30), 1)
        state = np.where(per > 0.5, 1, np.where(per < 0.1, 0, -1))
        state = state[state >= 0]
        # chips a centimetre or two long with intact paint between, not one worn stretch
        self.assertGreaterEqual(int((np.diff(state) != 0).sum()), 4, per.round(1))

    def test_roughness_varies_on_three_scales(self):
        res = 256
        out = make({"preset": "plastic", "wear": 0.0, "dirt": 0.0, "scratches": 0.0, "rough_var": 0.05}, res=res)
        r = out["roughness"][4:-4, 4:-4]
        self.assertAlmostEqual(float(r.std()), 0.05, delta=0.025)
        k = 16  # blocks of 12.5 mm: the large-scale part
        blocks = r[:r.shape[0] // k * k, :r.shape[1] // k * k].reshape(r.shape[0] // k, k, -1, k).mean((1, 3))
        self.assertGreater(float(blocks.std()), 0.015)
        self.assertGreater(float(np.abs(np.diff(r, axis=1)).mean()), 0.001)  # and fine grain
        flat = make({"preset": "plastic", "wear": 0.0, "dirt": 0.0, "scratches": 0.0, "rough_var": 0.0}, res=res)
        self.assertLess(float(flat["roughness"][flat["mask"]].std()), 1e-6)   # no breakup asked: uniform

    def test_scratches_low_contrast_and_clustered(self):
        res = 512
        base = {"preset": "painted_metal", "wear": 0.0, "dirt": 0.0, "scratches": 0.0, "color": (0.3, 0.05, 0.03)}
        clean = make(dict(base), res=res, size=0.6)
        got = make(dict(base, scratches=0.6), res=res, size=0.6)
        d = np.abs(got["roughness"] - clean["roughness"])
        hit = d > 0.01
        self.assertGreater(float(hit.mean()), 0.003)
        dl = np.abs(got["basecolor"] - clean["basecolor"]).max(-1)
        self.assertLess(float(np.percentile(dl[hit], 50)), 0.1)            # mostly a gloss change, not bright lines
        k = 64
        frac = hit[:res // k * k, :res // k * k].reshape(res // k, k, -1, k).mean((1, 3))
        self.assertGreater(float(frac.max()), 4.0 * float(np.median(frac)) + 1e-4)  # clusters, not even scatter

    def test_dust_on_top_grime_in_inside_corners(self):
        out, P, faces, _d = make_box({"preset": "plastic", "wear": 0.0, "scratches": 0.0, "color": (0.1, 0.1, 0.1),
                                      "dirt": 0.5, "smudges": 0.0}, res=256)
        lum = out["basecolor"].mean(-1)
        top, side = out["mask"] & (faces == 5), out["mask"] & (faces == 2) & (P[..., 2] > 0.13)
        self.assertGreater(float(lum[top].mean()), 1.15 * float(lum[side].mean()))  # grey dust on the dark top
        self.assertGreater(float(out["roughness"][top].mean()), float(out["roughness"][side].mean()) + 0.05)
        clean, *_r = make_box({"preset": "plastic", "wear": 0.0, "scratches": 0.0, "color": (0.1, 0.1, 0.1),
                               "dirt": 0.5, "smudges": 0.0, "dust": 0.0, "fade": 0.0}, res=256)
        lc = clean["basecolor"].mean(-1)
        self.assertLess(abs(float(lc[top].mean()) - float(lc[side].mean())), 0.01)

    def test_grime_along_an_inside_corner(self):
        f, w = 0.2, 0.15  # a floor and a wall, one piece: the seam between them is a concave edge
        quads = np.array([[(0, 0, 0), (f, 0, 0), (f, f, 0), (0, f, 0)],
                          [(0, 0, 0), (0, f, 0), (0, f, w), (0, 0, w)]], float)
        tri, bary, corner, faces, dens = layout(quads, 256)
        self.assertEqual(texgen.Edges(corner["P"], corner["N"]).counts, (0, 1, 0))
        face = {"mat": np.zeros(len(faces), np.int64), "part": np.zeros(len(faces), np.int64)}
        parts = texgen.frames(corner["P"], face["part"])
        pr = [materials.resolve({"preset": "plastic", "wear": 0.0, "scratches": 0.0, "dust": 0.0, "smudges": 0.0,
                                 "fade": 0.0, "color": (0.5, 0.5, 0.5), "dirt": 0.6, "dirt_width": 0.012})]
        out = texgen.generate(tri, bary, corner, face, {}, pr, parts, dens)
        P = texgen.interpolate(tri, bary, corner["P"])
        lum, m = out["basecolor"].mean(-1), out["mask"] & (texgen.gather(tri, faces) == 0)
        near, far = m & (P[..., 0] < 0.006), m & (P[..., 0] > 0.06)
        self.assertLess(float(lum[near].mean()), float(lum[far].mean()) - 0.03)

    def test_new_keys_validated(self):
        r = materials.resolve({"preset": "wood", "wear_width": 0.01, "dirt_width": 0.02, "dust": 0.2, "smudges": 0.1,
                               "fade": 0.0, "brushed": 0.4, "dust_color": (0.4, 0.38, 0.35)})
        self.assertEqual((r["wear_width"], r["dust"], r["dust_color"]), (0.01, 0.2, (0.4, 0.38, 0.35)))
        for bad in ({"wear_width": 0}, {"dirt_width": -1}, {"dust": 2}, {"fade": -0.1}, {"dust_color": (2, 0, 0)}):
            with self.assertRaises(ValueError, msg=bad):
                materials.resolve(dict(bad, preset="steel"))
        self.assertIsNone(texgen.check_mask("smoothstep(0.01, 0.0, edge) * up"))


class Alpha(unittest.TestCase):
    def test_glass_is_see_through_and_dust_raises_alpha(self):
        clean = make({"preset": "glass", "dust": 0.0, "dirt": 0.0, "smudges": 0.0}, res=64)
        dusty = make({"preset": "glass", "dust": 1.0, "dirt": 0.6}, res=64)
        m = clean["mask"]
        self.assertAlmostEqual(float(np.median(clean["opacity"][m])), 0.25, places=2)
        self.assertGreater(float(dusty["opacity"][m].mean()), float(clean["opacity"][m].mean()) + 0.02)
        self.assertLess(float(np.median(clean["roughness"][m])), 0.1)

    def test_opaque_presets_stay_one(self):
        out = make("wood", res=32)
        self.assertTrue(np.all(out["opacity"] == 1.0))

    def test_layer_alpha_punches_holes(self):
        out = make({"preset": "plastic", "alpha_mode": "mask",
                    "layers": [{"mask": "step(0.5, x / 0.2)", "alpha": 0.0}]}, res=64)
        m = out["mask"]
        holes = float((out["opacity"][m] < 0.5).mean())
        self.assertAlmostEqual(holes, 0.5, delta=0.1)

    def test_modes_must_agree_within_a_set(self):
        r = materials.resolve
        self.assertEqual(materials.alpha_mode([r("glass"), r({"preset": "glass", "alpha": 0.4})]), ("blend", 0.5))
        self.assertEqual(materials.alpha_mode([r("wood")]), ("opaque", 0.5))
        with self.assertRaisesRegex(ValueError, "opaque.*blend|blend.*opaque"):
            materials.alpha_mode([r("wood"), r("glass")])

    def test_alpha_only_layer_keeps_emission(self):  # engines add emissive regardless of alpha
        glow = {"preset": "plastic", "emission": (1.0, 0.5, 0.25), "emission_strength": 4.0, "scratches": 0.0,
                "wear": 0.0, "dirt": 0.0, "alpha_mode": "blend",
                "layers": [{"mask": "step(-100, x)", "alpha": 0.3}]}
        out = make(glow, res=32)
        m = out["mask"]
        self.assertTrue(np.allclose(out["opacity"][m], 0.3, atol=1e-4))   # the layer is on
        self.assertTrue(np.allclose(out["emissive"][m], (4.0, 2.0, 1.0)))  # and the glow stays

    def test_bad_alpha_values(self):
        for bad in ({"preset": "glass", "alpha_mode": "add"}, {"preset": "glass", "alpha": 1.5},
                    {"preset": "wood", "layers": [{"mask": "ao", "alpha": -0.1}]}):
            with self.assertRaises(ValueError):
                materials.resolve(bad)


class Projected(unittest.TestCase):
    """Base layer 'projected': the baked (delit) colour of an AI mesh is the base; wear and dirt stay on top."""

    def _run(self, tx=None, **kw):
        res = 64
        base = np.empty((res, res, 3), np.float32)
        base[:] = (0.3, 0.2, 0.1)
        curv = np.full((res, res), 0.5, np.float32)
        curv[:, :10] = 1.0
        pr = materials.resolve(dict({"preset": "plastic", "texture": "projected", "dirt": 0.0, "scratches": 0.0}, **kw))
        tri, bary, corner, dens = quad(res=res)
        face = {"mat": np.array([0, 0]), "part": np.array([0, 0])}
        parts = [{"a1": (1.0, 0.0, 0.0), "a2": (0.0, 1.0, 0.0), "c": (0.1, 0.12, -0.06)}]
        return texgen.generate(tri, bary, corner, face, {"basecolor": base, "curvature": curv}, [pr], parts, dens,
                               textures={0: dict({"projected": True}, **(tx or {}))})

    def test_projected_keeps_the_baked_colour(self):
        out = self._run(wear=0.0)
        m = out["mask"]
        self.assertTrue(np.allclose(out["basecolor"][m], (0.3, 0.2, 0.1), atol=1e-6))
        worn = self._run(wear=1.0)
        self.assertFalse(np.allclose(worn["basecolor"][:, 1:9][m[:, 1:9]], (0.3, 0.2, 0.1), atol=1e-3))
        self.assertTrue(np.allclose(worn["basecolor"][:, 30:][m[:, 30:]], (0.3, 0.2, 0.1), atol=1e-6))

    def test_colour_variation_is_skipped(self):
        out = self._run(wear=0.0, color_var=0.5, piece_var=0.5)
        self.assertTrue(np.allclose(out["basecolor"][out["mask"]], (0.3, 0.2, 0.1), atol=1e-6))

    def test_baked_rough_and_metal_pass_through(self):
        res = 64
        pr = materials.resolve({"preset": "plastic", "texture": "projected", "wear": 0.0, "dirt": 0.0,
                                "scratches": 0.0, "rough_var": 0.0})
        tri, bary, corner, dens = quad(res=res)
        face = {"mat": np.array([0, 0]), "part": np.array([0, 0])}
        parts = [{"a1": (1.0, 0.0, 0.0), "a2": (0.0, 1.0, 0.0), "c": (0.1, 0.12, -0.06)}]
        maps = {"basecolor": np.full((res, res, 3), 0.3, np.float32), "roughness": np.full((res, res), 0.9, np.float32),
                "metallic": np.full((res, res), 1.0, np.float32)}
        out = texgen.generate(tri, bary, corner, face, maps, [pr], parts, dens,
                              textures={0: {"projected": True, "rough": True, "metal": True}})
        m = out["mask"]
        self.assertTrue(np.allclose(out["roughness"][m], 0.9, atol=1e-5))
        self.assertTrue(np.allclose(out["metallic"][m], 1.0))

    def test_preset_fills_missing_maps(self):
        out = self._run(wear=0.0, rough_var=0.0)
        m = out["mask"]
        self.assertTrue(np.allclose(out["roughness"][m], materials.PRESETS["plastic"]["roughness"], atol=1e-5))


PLAIN = {"preset": "plastic", "wear": 0.0, "dirt": 0.0, "dust": 0.0, "scratches": 0.0, "dents": 0.0,
         "rough_var": 0.0, "color_var": 0.0}


class Patterns(unittest.TestCase):
    def test_weave_repeats_at_its_spacing(self):
        out = make(dict(PLAIN, weave=1.0, weave_spacing=0.004), res=256)   # 0.2 m: 50 threads across
        h = out["height"] - out["height"].mean(axis=1, keepdims=True)
        spec = np.abs(np.fft.rfft(h, axis=1)).mean(axis=0)
        peak = int(np.argmax(spec[2:])) + 2
        self.assertTrue(abs(peak - 50) <= 2 or abs(peak - 25) <= 1, peak)
        self.assertGreater(spec[peak], 5 * np.median(spec[2:]))

    def test_weave_finer_than_nyquist_fades(self):
        out = make(dict(PLAIN, weave=1.0, weave_spacing=0.0005), res=64)  # 3 mm texels, 0.5 mm threads
        self.assertLess(float(out["height"].std()), 1e-6)

    def test_weave_height_has_no_steps(self):   # continuous across the thread-cell boundaries
        a = make(dict(PLAIN), res=512)
        w = make(dict(PLAIN, weave=1.0, weave_spacing=0.005), res=512)    # 12.8 texels per period
        h = w["height"] - a["height"]
        depth = materials.PRESETS["plastic"]["depth"]
        self.assertGreater(float(h.max() - h.min()), 0.9 * depth)
        for axis in (0, 1):
            self.assertLess(float(np.abs(np.diff(h, axis=axis)).max()), 0.25 * depth)

    def test_pores_are_sparse_dents_and_roughen(self):
        a = make(dict(PLAIN, pores=0.0), res=256)
        b = make(dict(PLAIN, pores=1.0, pore_size=0.002), res=256)
        m = a["mask"]
        depth = materials.PRESETS["plastic"]["depth"]
        dh = (b["height"] - a["height"])[m]
        deep = float((dh < -0.5 * depth).mean())       # radius 1 mm pores in 6 mm cells, 30 % of the cells
        self.assertTrue(0.003 < deep < 0.012, deep)
        self.assertLess(float(dh.min()), -0.9 * depth)
        self.assertGreater(b["roughness"][m].mean(), a["roughness"][m].mean() + 0.0004)

    def test_bad_pattern_values(self):
        for bad in (dict(PLAIN, weave=-0.1), dict(PLAIN, weave_spacing=0.0), dict(PLAIN, pore_size=-1.0),
                    dict(PLAIN, pores=1.5)):
            with self.assertRaises(ValueError):
                materials.resolve(bad)


if __name__ == "__main__":
    unittest.main()
