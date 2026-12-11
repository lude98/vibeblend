"""Engine tests on demand (real Unreal / Godot, hidden desktop):
    VIBEBLEND_UE=<Unreal folder> VIBEBLEND_GODOT=<Godot exe> VIBEBLEND_BLENDER=... python -m unittest tests.test_engines_live -v
Skipped without the variables and while the user runs a fullscreen app."""
import array
import json
import math
import os
import shutil
import struct
import tempfile
import unittest

from tests._blender import BlenderCase
from tests.test_engines import load_hosts
from tests.test_game_pipeline import FLOW, VERIFY
from tests.test_game_rig import EXPORTED

H = load_hosts()


def read_f32(path):
    with open(path, "rb") as f:
        magic, w, h, c = struct.unpack("<4sIII", f.read(16))
        a = array.array("f")
        a.frombytes(f.read())
    assert magic == b"VBF1", magic
    return w, h, c, a


def lum_centroid(path, frac=0.6, ymin=0):
    """Centroid (x, y; y from the top) of the pixels in rows >= ymin brighter than frac x the brightest there."""
    w, h, c, a = read_f32(path)
    lum = [0.2126 * a[i] + 0.7152 * a[i + 1] + 0.0722 * a[i + 2] for i in range(0, len(a), c)]
    top = max(lum[ymin * w:])
    pts = [(i % w, i // w) for i, v in enumerate(lum) if v > frac * top and i // w >= ymin]
    return sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts), len(pts)


def norm(v):
    n = math.sqrt(sum(x * x for x in v))
    return [x / n for x in v]


def front_view(size=1.5, center=(0.0, 0.0, 0.28)):
    f, u, r = [0.0, 1.0, 0.0], [0.0, 0.0, 1.0], [1.0, 0.0, 0.0]
    g = math.radians(20.0)

    def src(axis, sign):
        return norm([sign * axis[i] * math.cos(g) - f[i] * math.sin(g) for i in range(3)])
    lights = {"h+": src(r, 1), "h-": src(r, -1), "v+": src(u, 1), "v-": src(u, -1),
              "key": norm([-f[i] + 0.5 * r[i] + 0.5 * u[i] for i in range(3)])}
    return {"name": "front", "center": list(center), "forward": f, "up": u, "right": r, "size": size,
            "lights": {k: [-x for x in s] for k, s in lights.items()}}  # travel directions


def logo_pixel(view, res=256, world=(0.25, -0.3, 0.12)):
    s = view["size"]
    return ((world[0] - view["center"][0]) / s * res + res / 2, res / 2 - (world[2] - view["center"][2]) / s * res)


def run_cli(*args):
    import subprocess
    import sys
    env = dict(os.environ, PYTHONPATH=os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
    return subprocess.run([sys.executable, "-m", "vibeblend", *args], capture_output=True, text=True, env=env,
                          encoding="utf-8", timeout=3600)


class LiveCase(BlenderCase):
    ENGINE = None
    VAR = None

    @classmethod
    def setUpClass(cls):
        if not os.environ.get(cls.VAR):
            raise unittest.SkipTest(f"{cls.VAR} not set")
        why = H.busy()
        if why:
            raise unittest.SkipTest(why)
        super().setUpClass()
        cls.root = tempfile.mkdtemp(prefix="vb live ä ")
        cls.exports = {}
        for layout in ("A",):
            d = os.path.join(cls.root, f"export {layout}")
            cls.c.call("exec", code=FLOW + (
                f"build_crate()\nvb.asset('#Crate', res=512)\na_ = textured(layout=layout_{layout})\n"
                f"r_ = vb.export_game('#Crate', engine={cls.ENGINE!r}, out={d!r})\nassert 'reimport pass' in r_, r_\n"),
                diff=False)
            cls.exports[layout] = d

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        if os.environ.get("VIBEBLEND_KEEP") != "1":
            shutil.rmtree(getattr(cls, "root", ""), ignore_errors=True)
        else:
            print("kept", cls.root)


class UnrealLive(LiveCase):
    ENGINE, VAR = "unreal", "VIBEBLEND_UE"

    def test_unreal_meta_and_images(self):
        out = os.path.join(self.root, "ue out A")
        view = front_view()
        job = H.make_job("unreal", self.exports["A"], out, views=[view], res=256)
        rep = H.run_unreal(job)
        self.assertIsNone(rep.get("error"), rep.get("error"))
        self.assertEqual(rep["meta"]["result"], "pass", json.dumps(rep["meta"]["findings"]))
        vals = rep["meta"]["values"]
        self.assertEqual(sorted(vals["SM_Crate_Body"]["sockets"]), ["Handle"])
        self.assertEqual(sorted(vals["SM_Crate_Lid"]["sockets"]), ["Hinge"])
        self.assertIn("Hinge", rep["posed"]["SM_Crate_Lid"])
        imgs = rep["images"]["deferred"]["front"]
        self.assertEqual(sorted(imgs), ["h+", "h-", "key", "v+", "v-"])
        # below the bracket (rows 126-140, metallic highlight under the key light) the white logo is the brightest
        x, y, n = lum_centroid(os.path.join(out, imgs["key"]), ymin=145)
        lx, ly = logo_pixel(view)
        self.assertLess(math.hypot(x - lx, y - ly), 14, (x, y, n, lx, ly))
        self.assertEqual(rep["run"]["fg_changes"], 0)

    def test_ue_import_cli(self):
        # a fresh copy of a project (the verify project's settings): assets saved under /Game/VibeBlend/<asset>;
        # the first import on a machine compiled shaders into Unreal's shared cache (6.5 min), later ones 17 s
        src = H.ensure_unreal_project(H.find_unreal())
        proj = os.path.join(self.root, "UE Import")
        shutil.copytree(os.path.join(os.path.dirname(src), "Config"), os.path.join(proj, "Config"))
        shutil.copyfile(src, os.path.join(proj, "VBImport.uproject"))
        r = run_cli("ue-import", self.exports["A"], "--project", os.path.join(proj, "VBImport.uproject"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertRegex(r.stdout.strip(), r"^ue-import Crate: meta pass -> /Game/VibeBlend/Crate \(\d+\.\d s\)$")
        content = os.path.join(proj, "Content", "VibeBlend")
        for f in ("SM_Crate_Body", "SM_Crate_Lid", "MI_Crate_main", "T_Crate_BaseColor", "T_Crate_Normal_DX"):
            self.assertTrue(os.path.isfile(os.path.join(content, "Crate", f + ".uasset")), f)
        self.assertTrue(os.path.isfile(os.path.join(content, "M_VB_Master.uasset")))
        self.assertFalse(os.path.exists(os.path.join(content, "VerifyMap.umap")))


class GodotLive(LiveCase):
    ENGINE, VAR = "godot", "VIBEBLEND_GODOT"

    def test_godot_meta_and_images(self):
        out = os.path.join(self.root, "godot out A")
        view = front_view()
        job = H.make_job("godot", self.exports["A"], out, views=[view], res=256)
        rep = H.run_godot(job)
        self.assertIsNone(rep.get("error"), rep.get("error"))
        self.assertEqual(rep["meta"]["result"], "pass", json.dumps(rep["meta"]["findings"]))
        vals = rep["meta"]["values"]
        self.assertEqual(sorted(vals["SM_Crate_Body"]["sockets"]), ["Handle"])
        self.assertEqual(sorted(vals["SM_Crate_Lid"]["sockets"]), ["Hinge"])
        self.assertIn("Hinge", rep["posed"]["SM_Crate_Lid"])
        self.assertEqual(sorted(rep["images"]), ["forward_plus", "mobile"])
        lx, ly = logo_pixel(view)
        for rnd, views in rep["images"].items():
            imgs = views["front"]
            self.assertEqual(sorted(imgs), ["h+", "h-", "key", "v+", "v-"])
            x, y, n = lum_centroid(os.path.join(out, imgs["key"]), ymin=145)
            self.assertLess(math.hypot(x - lx, y - ly), 14, (rnd, x, y, n, lx, ly))
        self.assertEqual(rep["run"]["fg_changes"], 0)

    def test_godot_import_cli(self):
        proj = os.path.join(self.root, "godot import")
        os.makedirs(proj)
        with open(os.path.join(proj, "project.godot"), "w", encoding="utf-8") as f:
            f.write('config_version=5\n\n[application]\nconfig/name="Import Test"\n')
        r = run_cli("godot-import", self.exports["A"], "--project", proj, "--dest", "res://props/crate")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertRegex(r.stdout.strip(), r"^godot-import Crate: meta pass -> res://props/crate \(\d+\.\d s\)$")
        glb = [f for f in os.listdir(os.path.join(proj, "props", "crate")) if f.endswith(".glb")]
        self.assertEqual(len(glb), 1)
        with open(os.path.join(proj, "props", "crate", glb[0] + ".import"), encoding="utf-8") as f:
            self.assertIn('import_script/path="res://vibeblend/vb_post_import.gd"', f.read())
        self.assertTrue(os.path.isfile(os.path.join(proj, "vibeblend", "vb_post_import.gd")))
        imported = os.listdir(os.path.join(proj, ".godot", "imported"))
        self.assertTrue(any(f.startswith(glb[0]) and f.endswith(".scn") for f in imported), imported)


# crate through vb.engine_verify (worker: Blender references, engine run, comparison) ------------------------------
LIVE = VERIFY + """
def textured_layout(layout):
    vb.asset('#Crate', res=512, maps=['ao'])
    for s_ in ('plan', 'pivot', 'hardsurface', 'freeze'):
        getattr(vb, s_)('#Crate')
    vb.unwrap('#Crate', layout=layout_A if layout == 'A' else layout_B)
    vb.bake('#Crate', budget_s=300)
    a_ = G.asset.resolve('#Crate')
    tex = crate_textures(tempfile.mkdtemp(), res=512, layout=layout)
    h = G.ledger.current().step(a_.uid, 'unwrap')['data']['uv']['main']['hash']
    for m in ('BaseColor', 'Normal', 'ORM'):
        G.texset.set_authored(a_, 'main', m, tex['files'][m], h)
    r_ = vb.merge('#Crate')
    assert r_.startswith('merge Crate: SM_'), r_
    return a_
def ensure(engine, layout='A'):
    ns = bpy.app.driver_namespace
    if ns.get('vb_live') != (engine, layout) or bpy.data.objects.get('SM_Crate_Body') is None:
        vb.clear()
        build_crate()
        textured_layout(layout)
        d_ = tempfile.mkdtemp(prefix='vb live \u00e4 ')
        r_ = vb.export_game('#Crate', engine=engine, out=d_)
        assert r_.endswith('reimport pass'), r_
        ns['vb_live'] = (engine, layout)
def verify(engine, **kw):
    r_ = vb.engine_verify('#Crate', engine=engine, budget_s=3000, **kw)
    L_ = G.ledger.current()
    rec = L_.step(G.asset.resolve('#Crate').uid, 'engine_verify/' + engine) or {}
    res = json.load(open(L_.store.path(rec['files']['result']), encoding='utf-8')) if rec.get('files') else None
    if r_.endswith(': unchanged'):  # an earlier test of the class checked the same state: its result counts
        r_ = 'engine_verify Crate: ' + rec['summary']
    s_ = G.worker.status(rec['job_done']) if rec.get('job_done') else None
    return r_, res, (os.path.join(s_['dir'], 'out') if s_ else None)
def project(res, p):
    v = next(x for x in res['view_defs'] if x['name'] == 'front')
    n, size = res['render_px'], v['size']
    d = [p[i] - v['center'][i] for i in range(3)]
    return (sum(d[i] * v['right'][i] for i in range(3)) / size * n + n / 2,
            n / 2 - sum(d[i] * v['up'][i] for i in range(3)) / size * n)
def body_box():
    o = bpy.data.objects['Body']
    pts = [o.matrix_world @ Vector(c) for c in o.bound_box]
    return [min(p[i] for p in pts) for i in range(3)], [max(p[i] for p in pts) for i in range(3)]
def island_to_world(a, b):
    lo, hi = body_box()
    w, h = 1.0 / COLS - 2 * CELL_MARGIN, 1.0 / ROWS - 2 * CELL_MARGIN
    return a / w * (hi[0] - lo[0]), b / h * (hi[2] - lo[2])
def features(res, folder):
    # independent of the Blender references: the fixture's logo and groove, projected into the front images
    lum = lambda f: (lambda a_: a_[..., 0] * 0.2126 + a_[..., 1] * 0.7152 + a_[..., 2] * 0.0722)(
        G.lightcheck.read_f32(os.path.join(folder, 'front_' + f + '.f32')))
    g = np.mgrid[-0.04:0.04:0.0004, -0.04:0.04:0.0004]
    m = _arrow(g[0], g[1], 0.03)
    dx, dz = island_to_world(float(g[0][m].mean()), float(g[1][m].mean()))
    want = project(res, (LOGO['world'][0] + dx, LOGO['world'][1], LOGO['world'][2] + dz))
    key = lum('key')
    ymin = int(project(res, (0.0, 0.0, 0.195))[1]) + 1
    sub = key[ymin:]
    ys, xs = np.nonzero(sub > 0.6 * sub.max())
    logo = (float(xs.mean()) + 0.5, float(ys.mean()) + ymin + 0.5)
    lo, hi = body_box()
    gx, gz = lo[0] + GROOVE_ST[0] * (hi[0] - lo[0]), lo[2] + GROOVE_ST[1] * (hi[2] - lo[2])
    wall, _ = island_to_world(0.006, 0.0)
    _, end = island_to_world(0.0, 0.03)
    def at(img, p):
        x, y = project(res, p)
        return float(img[int(y) - 1:int(y) + 2, int(x) - 1:int(x) + 2].mean())
    dh = lum('h+') - lum('h-')
    vp = lum('v+')
    return {'logo': logo, 'logo_want': want,
            'dh_left': at(dh, (gx - wall, -0.3, gz)), 'dh_right': at(dh, (gx + wall, -0.3, gz)),
            'v_end': at(vp, (gx, -0.3, gz + end)), 'v_above': at(vp, (gx, -0.3, gz + end + 0.05))}
from mathutils import Vector
"""


class CrateCase(BlenderCase):
    ENGINE, VAR, RENDERERS = None, None, ()

    @classmethod
    def setUpClass(cls):
        if cls.ENGINE is None:
            raise unittest.SkipTest("base class")
        if not os.environ.get(cls.VAR):
            raise unittest.SkipTest(f"{cls.VAR} not set")
        why = H.busy()
        if why:
            raise unittest.SkipTest(why)
        super().setUpClass()

    def setUp(self):  # the export is shared between the tests of a class (ensure() rebuilds when needed)
        pass

    def run_verify(self, layout="A", busy=False, **kw):
        return self.val("(r, res, out)", LIVE + f"ensure({self.ENGINE!r}, {layout!r})\n"
                        + ("os.environ['VIBEBLEND_TEST_BUSY'] = '1'\n" if busy else "")
                        + f"try:\n    r, res, out = verify({self.ENGINE!r}, **{kw!r})\n"
                          "finally:\n    os.environ.pop('VIBEBLEND_TEST_BUSY', None)\n")

    def folders(self, out):
        return [os.path.join(out, self.ENGINE)] if self.ENGINE == "unreal" else \
            [os.path.join(out, self.ENGINE, r) for r in self.RENDERERS]

    def material_line(self, word):
        return " ".join(f"{r} {word}" for r in self.RENDERERS) if len(self.RENDERERS) > 1 else word

    def check_good(self, layout):
        r, res, out = self.run_verify(layout)
        self.assertEqual(r, f"engine_verify Crate: {self.ENGINE} meta pass, material {self.material_line('pass')}, "
                            f"channels {self.material_line('pass')}", json.dumps((res or {}).get("why")))
        for folder in self.folders(out):
            f = self.val("features(res, folder)", LIVE + f"r, res, out = verify({self.ENGINE!r})\nfolder = {folder!r}\n")
            self.assertLess(math.hypot(f["logo"][0] - f["logo_want"][0], f["logo"][1] - f["logo_want"][1]), 4.0, f)
            self.assertGreater(f["dh_left"], 0.0, f)   # the left groove wall faces +x: brighter from the right
            self.assertLess(f["dh_right"], 0.0, f)
            self.assertLess(f["v_end"], 0.9 * f["v_above"], f)  # the groove's top end wall faces down
        self.assertEqual(self.val(f"vstate({self.ENGINE!r})", LIVE), "done")  # with the engine's own version string
        if self.ENGINE == "unreal":  # the master material stays: later meta-only runs need no shader compile
            self.assertTrue(H.unreal_prepared(H.find_unreal()))
        return res

    def test_good_passes(self):
        res = self.check_good("A")
        print(f"\n{self.ENGINE} good:", json.dumps({r: v["front"]["normal"] for r, v in res["views"].items()}))
        print(f"{self.ENGINE} gloss:", json.dumps({r: v["front"].get("gloss") for r, v in res["views"].items()}))

    def test_flip_green_fails_material(self):
        r, res, _ = self.run_verify(faults=["flip_green"])  # the imported texture itself is mirrored
        self.assertEqual(r, f"engine_verify Crate: {self.ENGINE} meta pass, material {self.material_line('fail')}, "
                            f"channels {self.material_line('fail')}")
        self.assertIn("green channel flipped?", json.dumps(res["why"]))
        print(f"\n{self.ENGINE} flip_green:", json.dumps(res["why"]))

    def test_no_normal_fails_material(self):
        r, res, _ = self.run_verify(faults=["no_normal"])
        # Unreal: the master's normal input is cut, the texture and tangents are fine (channels read them directly);
        # Godot: the imported material itself lost its normal map, so the substitute reads none either
        ch = "pass" if self.ENGINE == "unreal" else "fail"
        self.assertEqual(r, f"engine_verify Crate: {self.ENGINE} meta pass, material {self.material_line('fail')}, "
                            f"channels {self.material_line(ch)}")
        print(f"\n{self.ENGINE} no_normal:", json.dumps(res["why"]))

    def test_lid_open_pose(self):
        _r, res, _ = self.run_verify()
        hinge = res["posed"]["SM_Crate_Lid"]["Hinge"]
        self.assertLess(max(abs(a - b) for a, b in zip(hinge["got"], hinge["want"])), 0.001, hinge)
        self.assertLess(max(abs(a - b) for a, b in zip(hinge["want"], (0.0, 0.3, 0.5))), 0.001, hinge)

    def test_layout_b(self):
        res = self.check_good("B")
        print(f"\n{self.ENGINE} layout B:", json.dumps({r: v["front"]["normal"] for r, v in res["views"].items()}))


class CrateUnreal(CrateCase):
    ENGINE, VAR, RENDERERS = "unreal", "VIBEBLEND_UE", ("deferred",)

    def test_busy_meta_runs(self):
        # the user plays: on a prepared test project meta runs without a renderer, material waits
        self.run_verify()
        self.assertTrue(H.unreal_prepared(H.find_unreal()))
        r, res, _ = self.run_verify(busy=True, force=True)
        self.assertEqual(r, "engine_verify Crate: unreal meta pass, material skipped (user busy (test)), "
                            "channels skipped", json.dumps((res or {}).get("why")))

    def test_basecolor_linear_fails_material(self):
        r, res, _ = self.run_verify(faults=["basecolor_linear"])
        self.assertEqual(r, "engine_verify Crate: unreal meta pass, material fail, channels fail")
        self.assertIn("ratios", json.dumps(res["why"]))
        self.assertIn("read as linear: sRGB off?", json.dumps(res["why"]))

    def test_nanite_explicit_tangents(self):
        # profile nanite=True: Nanite with the file's tangents; meta reads both back, the material check still holds
        r, res, _ = self.val("(r, res, out)", LIVE + (
            "ensure('unreal', 'A')\nvb.asset('#Crate', nanite=True)\n"
            "try:\n    vb.export_game('#Crate', engine='unreal')\n    r, res, out = verify('unreal')\n"
            "finally:\n    vb.asset('#Crate', nanite=False)\n    bpy.app.driver_namespace['vb_live'] = None\n"))
        print("\nunreal nanite:", r, json.dumps((res or {}).get("why")))
        self.assertTrue(r.startswith("engine_verify Crate: unreal meta pass"), json.dumps((res or {}).get("why")))


class CrateGodot(CrateCase):
    ENGINE, VAR, RENDERERS = "godot", "VIBEBLEND_GODOT", ("forward_plus", "mobile")


class JointedLive(BlenderCase):
    """The crate with a lid as a jointed prop (SK_Crate, clip Open): the skeleton meta of both engines. Each test needs
    its engine's variable; the class is skipped like the others while the user runs a fullscreen app."""
    ENGINE = "both"   # not an engine name: the tests pick theirs

    @classmethod
    def setUpClass(cls):
        if not (os.environ.get("VIBEBLEND_UE") or os.environ.get("VIBEBLEND_GODOT")):
            raise unittest.SkipTest("VIBEBLEND_UE / VIBEBLEND_GODOT not set")
        why = H.busy()
        if why:
            raise unittest.SkipTest(why)
        BlenderCase.setUpClass.__func__(cls)

    def setUp(self):
        BlenderCase.setUp(self)

    def check_meta(self, engine, var):
        if not os.environ.get(var):
            self.skipTest(f"{var} not set")
        d = tempfile.mkdtemp()
        r = self.val("r", EXPORTED + (
            f"a = animated()\nvb.export_game('#Crate', engine={engine!r}, out={d!r})\n"
            f"r = vb.engine_verify('#Crate', engine={engine!r}, budget_s=1800)\n"))
        # Unreal without the pose API answers "meta warn" (PC row 14): not a failure
        self.assertRegex(r, rf"{engine} meta (pass|warn)")
        self.assertNotIn(f"{engine} meta fail", r)

    def test_unreal_meta(self):
        self.check_meta("unreal", "VIBEBLEND_UE")

    def test_godot_meta(self):
        self.check_meta("godot", "VIBEBLEND_GODOT")


if __name__ == "__main__":
    unittest.main()


# LODs and generated collision through the regular import paths (stage 5) ------------------------------------------
class LodLiveCase(BlenderCase):
    """Two props (a ball and a disc) with two generated LOD levels and one convex body per part: the engine imports
    the levels into its LOD slots (Unreal) or as visibility ranges (Godot), meta checks them against the manifest."""
    ENGINE = VAR = None

    @classmethod
    def setUpClass(cls):
        if not cls.VAR or not os.environ.get(cls.VAR):
            raise unittest.SkipTest(f"{cls.VAR} not set")
        why = H.busy()
        if why:
            raise unittest.SkipTest(why)
        super().setUpClass()
        from tests.test_game_lodcoll import PROPS
        cls.root = tempfile.mkdtemp(prefix="vb live lod ")
        cls.export = os.path.join(cls.root, "export")
        cls.c.call("exec", code=PROPS + (
            "a = build_props()\nr_ = vb.lod('#Props', lods=2)\nassert r_.startswith('lod Props: SM_Props'), r_\n"
            "r_ = vb.collision('#Props', collision='parts')\nassert r_.startswith('collision Props:'), r_\n"
            f"r_ = vb.export_game('#Props', engine={cls.ENGINE!r}, out={cls.export!r})\n"
            "assert 'reimport pass' in r_, r_\n"), diff=False)
        with open(os.path.join(cls.export, "manifest.json"), encoding="utf-8") as f:
            e = next(v for k, v in json.load(f)["exports"].items() if k.startswith(cls.ENGINE + "/"))
        cls.mesh = next(m for m in e["meshes"].values() if m["name"] == "SM_Props")

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        if os.environ.get("VIBEBLEND_KEEP") != "1":
            shutil.rmtree(getattr(cls, "root", ""), ignore_errors=True)

    def run_engine(self):
        job = H.make_job(self.ENGINE, self.export, os.path.join(self.root, "out"))
        rep = (H.run_unreal if self.ENGINE == "unreal" else H.run_godot)(job)
        self.assertIsNone(rep.get("error"), rep.get("error"))
        self.assertIn(rep["meta"]["result"], ("pass", "warn"), json.dumps(rep["meta"]["findings"]))
        self.assertEqual(len(self.mesh["lods"]), 2)
        self.findings = rep["meta"]["findings"]
        return rep["meta"]["values"]["SM_Props"]


class LodUnreal(LodLiveCase):
    ENGINE, VAR = "unreal", "VIBEBLEND_UE"

    def test_lod_slots_and_screen_sizes(self):
        v = self.run_engine()
        self.assertEqual(v["lod_tris"][1:], [lv["tris"] for lv in self.mesh["lods"]])
        if "lod_screen" not in v:  # UE 5.9: no Python setter for the screen sizes, a warn names them instead
            self.assertTrue(any("LOD screen sizes unavailable" in f for f in self.findings), self.findings)
            return
        self.assertEqual(len(v["lod_screen"]), 3)
        for got, lv in zip(v["lod_screen"][1:], self.mesh["lods"]):
            self.assertAlmostEqual(got, lv["screen"], delta=1e-3)


class LodGodot(LodLiveCase):
    ENGINE, VAR = "godot", "VIBEBLEND_GODOT"

    def test_lod_nodes_and_ranges(self):
        v = self.run_engine()
        self.assertEqual([x["name"] for x in v["lods"]], [lv["name"] for lv in self.mesh["lods"]])
        self.assertAlmostEqual(v["lods"][0]["begin"], self.mesh["lods"][0]["distance_m"], delta=0.01)
