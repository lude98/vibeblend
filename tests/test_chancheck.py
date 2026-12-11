"""Channel-pass comparison of engine_verify (game/chancheck.py and its use in worker_main), without Blender or an
engine: python -m unittest tests.test_chancheck -v"""
import importlib.util
import os
import shutil
import tempfile
import unittest

import numpy as np

GAME = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src", "vibeblend", "blender_addon",
                    "game")


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


C = _load("vb_chancheck", os.path.join(GAME, "chancheck.py"))
WM = _load("vb_worker_main_chancheck_test", os.path.join(GAME, "worker_main.py"))  # no bpy at import
LC = _load("vb_lightcheck_chancheck_test", os.path.join(GAME, "lightcheck.py"))
H = _load("vb_hosts_chancheck_test", os.path.join(GAME, "engines", "hosts.py"))

N = 96


def enc(n):
    n = n / np.linalg.norm(n, axis=-1, keepdims=True)
    return n * 0.5 + 0.5


def blender_passes():
    """A square facing the camera (+z towards it) with a normal-map bump tilting along y, three ORM ramps."""
    yy, xx = np.mgrid[0:N, 0:N].astype(np.float64) / N
    m = (np.abs(xx - 0.5) < 0.35) & (np.abs(yy - 0.5) < 0.35)
    flat = np.zeros((N, N, 3))
    flat[..., 2] = 1.0
    nrm = flat.copy()
    bump = (np.abs(yy - 0.5) < 0.12) & m
    nrm[..., 1] = np.where(bump, np.sin((yy - 0.5) * 26.0) * 0.4, 0.0)
    bg = lambda a: np.where(m[..., None], a, 0.0)  # noqa: E731
    col = np.stack([0.1 + 0.6 * xx, 0.3 + 0.2 * yy, np.full_like(xx, 0.05)], -1)
    return {"one": bg(np.ones((N, N, 3))), "basecolor": bg(col),
            "normal": bg(enc(nrm)), "normal_flat": bg(enc(flat)),
            "roughness": bg(np.repeat((0.2 + 0.6 * xx)[..., None], 3, -1)),
            "metallic": bg(np.repeat((0.9 - 0.8 * yy)[..., None], 3, -1)),
            "ao": bg(np.repeat((0.6 + 0.3 * xx * yy)[..., None], 3, -1))}


def engine_from(b, scale=1.0, axes="blender"):
    e = {k: v.copy() for k, v in b.items() if k != "normal_flat"}
    if axes != "blender":  # write the normal in the engine's axes
        idx, sign = C.AXES[axes]
        n = b["normal"] * 2.0 - 1.0
        n_bl = n.copy()
        eng = np.zeros_like(n)
        for k in range(3):
            eng[..., idx[k]] = n_bl[..., k] * sign[k]
        e["normal"] = np.where(b["one"] > 0.5, eng * 0.5 + 0.5, 0.0)
    return {k: v * scale for k, v in e.items()}


class Compare(unittest.TestCase):
    def setUp(self):
        self.b = blender_passes()

    def test_mirror_passes(self):
        r = C.compare(engine_from(self.b), self.b, "blender")
        self.assertEqual(r["result"], "pass", r)
        self.assertGreater(r["channels"]["normal"]["detail_px"], C.MIN_PX)
        self.assertGreater(r["channels"]["normal"]["corr"], 0.99)

    def test_exposure_and_axes_cancel(self):
        for eng in ("unreal", "godot"):
            r = C.compare(engine_from(self.b, scale=2.5, axes=eng), self.b, eng)
            self.assertEqual(r["result"], "pass", (eng, r))

    def test_swapped_orm_names_the_channel(self):
        e = engine_from(self.b)
        e["roughness"], e["metallic"] = e["metallic"], e["roughness"]
        r = C.compare(e, self.b, "blender")
        self.assertEqual(r["result"], "fail")
        self.assertIn("roughness off by", r["why"])
        self.assertIn("looks like metallic: ORM channels swapped?", r["why"])

    def test_basecolor_read_as_linear(self):
        e = engine_from(self.b)
        e["basecolor"] = C.srgb_encode(self.b["basecolor"])
        r = C.compare(e, self.b, "blender")
        self.assertEqual(r["result"], "fail")
        self.assertIn("read as linear: sRGB off?", r["why"])

    def test_flipped_green_mirrors_detail(self):
        e = engine_from(self.b)
        n = self.b["normal"] * 2.0 - 1.0
        n[..., 1] *= -1.0
        e["normal"] = np.where(self.b["one"] > 0.5, n * 0.5 + 0.5, 0.0)
        r = C.compare(e, self.b, "blender")
        self.assertEqual(r["result"], "fail")
        self.assertIn("normal-map detail mirrored", r["why"])
        self.assertIn("green channel flipped?", r["why"])

    def test_flipped_green_shows_with_mostly_horizontal_detail(self):
        # the crate's groove and logo tilt mostly sideways: the overall correlation stays positive, the
        # vertical axis alone is mirrored
        b = blender_passes()
        yy, xx = np.mgrid[0:N, 0:N].astype(np.float64) / N
        m = b["one"][..., 0] > 0.5
        nrm = np.zeros((N, N, 3))
        nrm[..., 2] = 1.0
        nrm[..., 0] = np.where(m, np.sin((xx - 0.5) * 26.0) * 0.5, 0.0)
        nrm[..., 1] = np.where(m, np.sin((yy - 0.5) * 26.0) * 0.2, 0.0)
        b["normal"] = np.where(m[..., None], enc(nrm), 0.0)
        e = engine_from(b)
        n = b["normal"] * 2.0 - 1.0
        n[..., 1] *= -1.0
        e["normal"] = np.where(b["one"] > 0.5, n * 0.5 + 0.5, 0.0)
        r = C.compare(e, b, "blender")
        self.assertEqual(r["result"], "fail")
        self.assertIn("green channel flipped?", r["why"])
        self.assertEqual(C.compare(engine_from(b), b, "blender")["result"], "pass")

    def test_lost_normal_map(self):
        e = engine_from(self.b)
        e["normal"] = self.b["normal_flat"].copy()
        r = C.compare(e, self.b, "blender")
        self.assertEqual(r["result"], "fail")
        self.assertIn("normal-map detail lost", r["why"])

    def test_wrong_axes_fail(self):
        r = C.compare(engine_from(self.b, axes="godot"), self.b, "unreal")
        self.assertEqual(r["result"], "fail")
        self.assertIn("world normal off by", r["why"])

    def test_silhouette_shift(self):
        e = engine_from(self.b)
        e = {k: np.roll(v, 6, axis=1) for k, v in e.items()}
        r = C.compare(e, self.b, "blender")
        self.assertEqual(r["silhouette"]["result"], "fail")
        self.assertIn("silhouette off by", r["why"])

    def test_compression_noise_passes(self):
        rng = np.random.default_rng(1)
        e = engine_from(self.b)
        for k in ("basecolor", "roughness", "metallic", "ao"):
            e[k] = np.clip(e[k] + rng.normal(0, 0.01, e[k].shape) * (self.b["one"] > 0.5), 0, None)
        n = e["normal"] * 2 - 1 + rng.normal(0, 0.02, e["normal"].shape)
        e["normal"] = np.where(self.b["one"] > 0.5, n * 0.5 + 0.5, 0.0)
        r = C.compare(e, self.b, "blender")
        self.assertEqual(r["result"], "pass", r)

    def test_empty_engine_image(self):
        e = {k: np.zeros_like(v) for k, v in engine_from(self.b).items()}
        r = C.compare(e, self.b, "blender")
        self.assertEqual((r["result"], r["why"]), ("fail", "engine image empty"))


class WorkerChannels(unittest.TestCase):
    """worker_main's channel step per renderer and view. The engines always render every pass (chancheck.PASSES:
    vb_render.gd PASSES, ue_verify.py CH_PASSES); Blender renders basecolor and the ORM passes only when a material
    has the map (worker_main.channel_passes), e.g. not for an asset without textures."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="vb channels ")
        self.ref = os.path.join(self.tmp, "blender")
        self.out = os.path.join(self.tmp, "unreal")
        os.makedirs(self.ref)
        os.makedirs(self.out)
        self.b = blender_passes()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def blender(self, maps):
        """Blender's channel passes for one material with these maps, as worker_main._references writes them."""
        files = {}
        for ps in WM.channel_passes({"M_Crate_main": dict.fromkeys(maps, "T.png")}):
            files["ch_" + ps] = f"front_ch_{ps}.f32"
            LC.write_f32(os.path.join(self.ref, files["ch_" + ps]), self.b[ps])
        return {"front": files}

    def engine(self, passes, maps):
        """An engine report with these passes: the texture's channel where the material has the map, else what the
        substitute material shows for an unset texture (Unreal's defaults; in Unreal's axes, at another exposure)."""
        e = engine_from(self.b, scale=2.0, axes="unreal")
        imgs = {}
        for ps in passes:
            imgs[ps] = f"front_ch_{ps}.f32"
            textured = WM.CH_MAPS[ps] is None or WM.CH_MAPS[ps] in maps
            LC.write_f32(os.path.join(self.out, imgs[ps]), e[ps] if textured else e["one"] * WM.FAKE_UNSET[ps])
        return {"channels": {"deferred": {"front": imgs}}}

    def channels(self, rep, ref_files, fake=None):
        p = {"engine": "unreal", "fake": fake, "renderers": list(rep["channels"]), "channels": True,
             "views": [{"name": "front"}]}
        res = {"views": {}, "why": {}}
        WM._channels(p, rep, res, self.out, self.ref, ref_files, None, LC)
        return res

    def test_passes_without_a_blender_map_are_not_compared(self):
        # an asset without BaseColor and ORM maps (normal map or none): Blender renders one and the normals, the
        # engines all passes; the ones without a reference are skipped with the reason, the rest is compared
        for maps in (["Normal"], []):
            res = self.channels(self.engine(C.PASSES, maps), self.blender(maps))
            self.assertEqual((res["channels"], res["why"]), ({"deferred": "pass"}, {}), maps)
            got = res["views"]["deferred"]["front"]["channels"]["channels"]
            self.assertEqual(sorted(got), sorted(C.PASSES[1:]))
            self.assertEqual(got["normal"]["result"], "pass")
            self.assertEqual({p: (r["result"], r.get("why")) for p, r in got.items() if p != "normal"},
                             {"basecolor": ("skipped", "no BaseColor map in Blender"),
                              "roughness": ("skipped", "no ORM map in Blender"),
                              "metallic": ("skipped", "no ORM map in Blender"),
                              "ao": ("skipped", "no ORM map in Blender")})

    def test_all_maps_compare_every_pass(self):
        maps = ["BaseColor", "Normal", "ORM"]
        res = self.channels(self.engine(C.PASSES, maps), self.blender(maps))
        self.assertEqual(res["channels"], {"deferred": "pass"})
        got = res["views"]["deferred"]["front"]["channels"]["channels"]
        self.assertEqual({p: r["result"] for p, r in got.items()}, dict.fromkeys(C.PASSES[1:], "pass"))

    def test_missing_engine_pass_fails(self):
        # Blender has the map, the engine did not render the pass: still a failure, naming the pass
        maps = ["BaseColor", "Normal", "ORM"]
        res = self.channels(self.engine([p for p in C.PASSES if p != "basecolor"], maps), self.blender(maps))
        self.assertEqual((res["channels"], res["why"]["channels"]),
                         ({"deferred": "fail"}, {"deferred": "front: engine channel images missing (basecolor)"}))

    def test_fake_engine_renders_every_pass(self):
        # the fake engine renders like the engines (every pass), so the pipeline tests take the same path
        ref = self.blender([])
        p = {"fake": "mirror", "faults": [], "views": [{"name": "front", "lights": {}}]}
        rep = WM._fake_engine(p, H, self.out, ref, True, lc=LC)
        self.assertEqual(sorted(rep["channels"]["default"]["front"]), sorted(C.PASSES))
        res = self.channels(rep, ref, fake="mirror")
        self.assertEqual(res["channels"], {"default": "pass"})


if __name__ == "__main__":
    unittest.main()
