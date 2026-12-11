"""Stage 3c: comparison with a reference prop (game/refcompare.py, vb.ref_compare)."""
import os
import sys
import tempfile
import unittest

from tests._blender import G, BlenderCase, run_script
from tests.test_game_bake import BK, PROJ_SETUP

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
REF_FIXTURE = os.path.join(HERE, "fixtures", "ref_crate.py")
REFC = G + f"exec(open({REF_FIXTURE!r}, encoding='utf-8').read())\nimport bpy\n" + (
    "def ref_chain(res=512):\n"
    "    build_ref_crate()\n    out_ = []\n"
    "    for s_ in ('plan', 'pivot', 'hardsurface', 'highpoly', 'lowpoly', 'freeze'):\n"
    "        out_.append(getattr(vb, s_)('#RefCrate'))\n"
    "    out_.append(vb.unwrap('#RefCrate', res=[res, res]))\n"
    "    out_.append(vb.bake('#RefCrate', maps=['normal', 'ao'], budget_s=600))\n"
    "    out_.append(vb.merge('#RefCrate'))\n"
    "    return out_\n")
EXPORT = (  # a reference file from copies of the given objects (scaled about the origin)
    "import tempfile, os\n"
    "def export_ref(names, scale=1.0, offset=(0.0, 0.0, 0.0)):\n"
    "    d_ = tempfile.mkdtemp()\n    p_ = os.path.join(d_, 'ref_crate.glb')\n"
    "    col_ = bpy.data.collections.new('vb_test_export')\n    bpy.context.scene.collection.children.link(col_)\n"
    "    cps = []\n"
    "    for n_ in names:\n"
    "        c_ = bpy.data.objects[n_].copy()\n        c_.parent = None\n"
    "        c_.matrix_world = bpy.data.objects[n_].matrix_world.copy()\n"
    "        M_ = __import__('mathutils').Matrix\n"
    "        c_.matrix_world = M_.Translation(offset) @ M_.Scale(scale, 4) @ c_.matrix_world\n"
    "        col_.objects.link(c_)\n        cps.append(c_)\n"
    "    for o_ in bpy.context.view_layer.objects:\n        o_.select_set(o_ in cps)\n"
    "    bpy.ops.export_scene.gltf(filepath=p_, export_format='GLB', use_selection=True)\n"
    "    for c_ in cps:\n        bpy.data.objects.remove(c_, do_unlink=True)\n"
    "    bpy.data.collections.remove(col_)\n"
    "    return p_\n"
    "def counts():\n"
    "    return [len(getattr(bpy.data, k)) for k in ('objects', 'meshes', 'materials', 'images', 'collections')]\n")
MERGED = PROJ_SETUP + EXPORT + (
    "a, lb = proj(maps=('normal',))\nm_ = vb.merge('#Crate')\nassert 'SM_Crate_Body' in m_, m_\n"
    "SM = ['SM_Crate_Body', 'SM_Crate_Lid']\n")


class RefCompare(BlenderCase):
    def test_self_compare_is_identity(self):
        r = self.val("(m['iou'], m['size'], m['tris'], m['albedo'], m['rough'])", MERGED + (
            "p = export_ref(SM)\nrid, refs = G.refcompare.load(p)\n"
            "try:\n    m = G.refcompare.metrics([bpy.data.objects[n] for n in SM], refs)\n"
            "finally:\n    G.calibrate._clear()\n"))
        self.assertTrue(all(v >= 0.99 for v in r[0].values()), r)
        for s in r[1]:
            self.assertAlmostEqual(s, 1.0, delta=0.01)
        self.assertAlmostEqual(r[2], 1.0, delta=0.01)
        for v in (*r[3], r[4]):                                  # the same textures through the glTF round trip
            self.assertAlmostEqual(v, 1.0, delta=0.03, msg=r)

    def test_placement_ignored(self):  # final review I3: a reference standing elsewhere compares by shape
        r = self.val("m['iou']", MERGED + (
            "p = export_ref(SM, offset=(0.3, -0.2, 0.15))\n"
            "try:\n    rid, refs = G.refcompare.load(p)\n"
            "    m = G.refcompare.metrics([bpy.data.objects[n] for n in SM], refs)\n"
            "finally:\n    G.calibrate._clear()\n"))
        for k in "fst":
            self.assertGreaterEqual(r[k], 0.99, r)

    def test_scaled_ref_lowers_iou(self):
        r = self.val("(m['iou'], m['size'])", MERGED + (
            "p = export_ref(SM, 1.25)\nrid, refs = G.refcompare.load(p)\n"
            "try:\n    m = G.refcompare.metrics([bpy.data.objects[n] for n in SM], refs)\n"
            "finally:\n    G.calibrate._clear()\n"))
        self.assertLess(r[0]["f"], 0.9, r)
        for s in r[1]:
            self.assertAlmostEqual(s, 0.8, delta=0.02)

    def test_compare_line_and_cleanup(self):  # Review Focus 2, 5
        r = self.val("(l1, l2, c0, c1)", MERGED + (
            "p = export_ref(SM)\nc0 = counts()\nl1 = vb.ref_compare('#Crate', p)\nl2 = vb.ref_compare('#Crate', p)\n"
            "c1 = counts()\n"))
        self.assertTrue(r[0].startswith("ref ref_crate vs merge: silhouette f 1.00"), r[0])
        self.assertLessEqual(len(r[0]), 200, r[0])
        self.assertRegex(r[0], r"\| albedo (0\.9[7-9]|1\.0[0-3])x/\S+ \| rough (0\.9[7-9]|1\.0[0-3])x$")
        self.assertEqual(r[0], r[1])
        self.assertEqual(r[2], r[3])

    def test_missing_ref_one_line(self):  # Review Focus 1
        r = self.val("vb.ref_compare('#Crate', 'C:/vb_no_such_dir/missing.glb')", MERGED)
        self.assertEqual(r, "ref missing: file missing")

    def test_bake_meshes_when_not_merged(self):  # Review Focus 3
        r = self.val("line", BK + EXPORT + (
            "a = chain()\np = export_ref(['Body'])\nline = vb.ref_compare('#Crate', p)\n"))
        self.assertIn(" vs bake: silhouette", r)

    def test_normal_detail(self):  # Review Focus 4: flat -> 0; a wide bump is structure, noise is fine detail
        r = self.val("(flat, bump, noise)", G + (
            "import numpy as np\nh_ = w_ = 256\nmask = np.ones((h_, w_), bool)\n"
            "def img(nx):\n"
            "    n_ = np.stack([nx, np.zeros_like(nx), np.ones_like(nx)], -1)\n"
            "    n_ /= np.linalg.norm(n_, axis=-1, keepdims=True)\n    return n_ * 0.5 + 0.5\n"
            "x = np.arange(w_)[None, :].repeat(h_, 0).astype(np.float64)\n"
            "flat = G.refcompare.normal_detail(img(np.zeros((h_, w_))), mask)\n"
            "bump = G.refcompare.normal_detail(img(0.4 * np.sin(x / 40.0)), mask)\n"
            "rng = np.random.default_rng(1)\n"
            "noise = G.refcompare.normal_detail(img(0.4 * rng.standard_normal((h_, w_))), mask)\n"))
        self.assertEqual(r[0], (0.0, 0.0))
        self.assertGreater(r[1][0], 3 * r[1][1], r)
        self.assertGreater(r[2][1], 3 * r[2][0], r)



class RefCrate(BlenderCase):
    def test_ref_crate_builds_clean(self):
        r = self.val("(lines, q)", REFC + "lines = ref_chain()\nq = vb.qa('#RefCrate')\n")
        lines, q = r
        self.assertIn("9 parts (3 highlow, 6 midpoly)", lines[0], lines)
        for ln in lines:
            self.assertFalse(any(w in ln for w in ("rolled back", "conflict", "needs", "failed")), ln)
        self.assertIn("SM_RefCrate_Body + SM_RefCrate_Lid", lines[-1], lines)
        self.assertNotIn("error", q.splitlines()[0], q)


class RefScript(unittest.TestCase):
    def test_ref_script_quick(self):
        out = tempfile.mkdtemp()
        r = run_script([sys.executable, os.path.join(ROOT, "scripts", "ref_abgleich.py"), "--quick", "--out", out],
                       timeout=3000)
        if "reference not available" in r.stdout:
            self.skipTest("reference model neither cached nor downloadable")
        self.assertEqual(r.returncode, 0, r.stdout[-2000:] + r.stderr[-2000:])
        pngs = [f for f in os.listdir(out) if f.endswith(".png")]
        self.assertGreaterEqual(len(pngs), 9, pngs)
        with open(os.path.join(out, "index.md"), encoding="utf-8") as f:
            idx = f.read()
        self.assertIn("ref wooden_crate_01 vs merge: silhouette", idx)
        self.assertRegex(idx, r"\| albedo \d\.\d\dx/\d\.\d\dx \| rough \d\.\d\dx")
        self.assertIn("texture RefCrate: 1 set at 256x256, 3 materials", idx)
        self.assertRegex(idx, r"\| lod RefCrate: .*\| collision RefCrate: SM_RefCrate_Body ")
        with open(os.path.join(out, "qa.txt"), encoding="utf-8") as f:
            self.assertTrue(f.read().startswith("qa RefCrate: "))
        for p in pngs:
            self.assertIn(p, idx)
        self.assertGreaterEqual(idx.count("**Frage:**"), 9)


if __name__ == "__main__":
    unittest.main()
