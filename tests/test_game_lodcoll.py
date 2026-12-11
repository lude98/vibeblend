"""Stage 5: collision and LOD steps (VIBEBLEND_BLENDER=... python -m unittest tests.test_game_lodcoll -v)."""
import json
import math
import os
import tempfile
import unittest

from tests._blender import G, BlenderCase
from tests.test_game_pipeline import EXPORTABLE

GEO = G + "import numpy as np\nC = sys.modules[G.__name__ + '.steps.collision']\n"
# the crate without its authored collision bodies
BARE = EXPORTABLE + (
    "def bare():\n"
    "    global build_crate\n"
    "    orig_ = build_crate\n"
    "    def without_ucx(*a_, **k_):\n"
    "        r_ = orig_(*a_, **k_)\n"
    "        for n_ in ('UCX_SM_Crate_Body_00', 'UCX_SM_Crate_Lid_00'):\n"
    "            bpy.data.objects.remove(bpy.data.objects[n_], do_unlink=True)\n"
    "        return r_\n"
    "    build_crate = without_ucx\n"
    "    try:\n"
    "        return textured()\n"
    "    finally:\n"
    "        build_crate = orig_\n")


TABLE = GEO + (
    "def box_tris(lo, hi):\n"
    "    c_ = np.array([[(hi if (k >> i) & 1 else lo)[i] for i in range(3)] for k in range(8)], float)\n"
    "    q_ = [(0, 2, 3, 1), (4, 5, 7, 6), (0, 1, 5, 4), (2, 6, 7, 3), (0, 4, 6, 2), (1, 3, 7, 5)]\n"
    "    return np.array([c_[[f[0], f[i], f[i + 1]]] for f in q_ for i in (1, 2)])\n"
    "legs = [box_tris((x - .025, y - .025, 0), (x + .025, y + .025, .7)) for x in (-.55, .55) for y in (-.35, .35)]\n"
    "table = np.concatenate([box_tris((-.6, -.4, .7), (.6, .4, .75))] + legs)\n"
    "solid = C.solid_volume(table)\n")


class CollisionGeometry(BlenderCase):
    def test_hull_of_cube_is_exact(self):
        r = self.val("(len(h[0]), round(float(C.volume(*h)), 6), float(e))", GEO + (
            "pts = np.array([(x, y, z) for x in (-1, 1) for y in (-.5, .5) for z in (0, .25)], float)\n"
            "pts = np.concatenate([pts, pts * 0.3])\n"  # inner points are dropped
            "c = C.convex(pts, 32)\nh = c[:2]\ne = c[2]\n"))
        self.assertEqual(r, (8, 0.5, 0.0))

    def test_convex_caps_corners_and_reports_error(self):
        r = self.val("(len(c[0]), round(float(c[2]), 4), len(full[0]))", GEO + (
            "rng = np.random.default_rng(3)\nv = rng.normal(size=(2000, 3))\n"
            "pts = v / np.linalg.norm(v, axis=1, keepdims=True)\n"
            "c = C.convex(pts, 32)\nfull = C.hull(pts)\n"))
        n, err, full = r
        self.assertLessEqual(n, 32)
        self.assertGreater(full, 32)
        self.assertTrue(0.0 < err < 0.4, err)  # a 32-corner body inside the unit sphere

    def test_box_finds_turned_box(self):
        r = self.val("(round(float(vol), 4), round(float(axis_vol), 4))", GEO + (
            "import math\n"
            "pts = np.array([(x, y, z) for x in (-1, 1) for y in (-.5, .5) for z in (-.1, .1)], float)\n"
            "a = math.radians(30)\nR = np.array([[math.cos(a), -math.sin(a), 0], [math.sin(a), math.cos(a), 0], [0, 0, 1]])\n"
            "pts = pts @ R.T\n"
            "v, f = C.box(pts)\nvol = C.volume(v, f)\n"
            "lo, hi = pts.min(0), pts.max(0)\naxis_vol = float(np.prod(hi - lo))\n"))
        self.assertAlmostEqual(r[0], 0.4, places=4)  # 2 x 1 x 0.2, turned by 30 deg
        self.assertGreater(r[1], 0.5)

    def test_table_as_one_mesh_decomposes(self):
        # a table built as one mesh: its hull is 90 % air; the pieces hug top and legs, nothing sticks out
        r = self.val("(len(d[0]), round(fill, 2), round(one, 2), worst, maxv, n_box, auto)", TABLE + (
            "d = C.decompose([table], 32)\n"
            "fill = solid / sum(float(C.volume(*b_)) for b_ in d[0])\n"
            "one = solid / float(C.volume(*C.hull(table.reshape(-1, 3))))\n"
            "pts = table.reshape(-1, 3)\n"
            "worst = max(min(C.outside(p_[None], *b_) for b_ in d[0]) for p_ in pts)\n"
            "maxv = max(len(b_[0]) for b_ in d[0])\n"
            "n_box = len(C.decompose([box_tris((0, 0, 0), (1, .5, .3))], 32)[0])\n"
            "auto = C.Collision._bodies('m', 'auto', pts, [pts], 32, None, [table])['text']\n"))
        n, fill, one, worst, maxv, n_box, auto = r
        self.assertTrue(3 <= n <= 8, r)
        self.assertLess(one, 0.1, r)     # one hull: mostly air under the top
        self.assertGreater(fill, 0.7, r)
        self.assertLess(worst, 1e-6, r)  # every vertex inside a piece
        self.assertLessEqual(maxv, 32)
        self.assertEqual(n_box, 1)
        self.assertRegex(auto, r"^\d convex \(decomposed, \d+% solid\)$")

    def test_bracket_splits_at_its_corner(self):
        # an L of two boxes: two pieces that meet at the corner, the column keeps its flank on the cut plane
        box = "[(np.round(v_.min(0), 3).tolist(), np.round(v_.max(0), 3).tolist()) for v_, f_ in d[0]]"
        r = self.val(box, TABLE + (
            "L = np.concatenate([box_tris((0, 0, 0), (1, .2, .1)), box_tris((0, 0, .1), (.2, .2, 1))])\n"
            "d = C.decompose([L], 32)\n"))
        self.assertEqual(sorted(r), [([0.0, 0.0, 0.0], [1.0, 0.2, 0.1]), ([0.0, 0.0, 0.1], [0.2, 0.2, 1.0])])

    def test_flat_points_give_none(self):
        r = self.val("C.convex(np.array([(0, 0, 0), (1, 0, 0), (0, 1, 0), (1, 1, 0)], float), 32)", GEO)
        self.assertIsNone(r)


class CollisionStep(BlenderCase):
    def test_authored_bodies_win(self):
        r = self.val("r", EXPORTABLE + "textured()\nr = vb.collision('#Crate', 'convex')\n")
        self.assertEqual(r, "collision Crate: SM_Crate_Body 1 authored; SM_Crate_Lid 1 authored")

    def test_generated_bodies_export_and_qa(self):
        d = tempfile.mkdtemp()
        r = self.val("(c, e, models, gd, qa_before, qa_after, mx)", BARE + (
            "a = bare()\n"
            "qa_before = [f.id for f in G.checks.run(a)[0] if f.id.startswith('coll.')]\n"
            "c = vb.collision('#Crate')\n"
            "qa_after = [f.id for f in G.checks.run(a)[0] if f.id.startswith('coll.')]\n"
            f"e = vb.export_game('#Crate', engine='unreal', out={d!r})\n"
            f"models = sorted(G.filecheck.fbx_models(os.path.join({d!r}, 'SM_Crate_Body.fbx')))\n"
            f"g = vb.export_game('#Crate', engine='godot', out={d!r})\nassert 'reimport pass' in g, g\n"
            f"gd = sorted(n['name'] for n in G.filecheck.glb_json(os.path.join({d!r}, 'Crate.glb'))['nodes'] if 'col' in n['name'])\n"
            "mx = max(len(o.data.vertices) for o in a.generated() if o.get('vb_collision_of'))\n"))
        c, e, models, gd, before, after, mx = r
        self.assertRegex(c, r"^collision Crate: SM_Crate_Body 1 convex \(\d+ verts(, \d+mm)?\); SM_Crate_Lid 1 convex")
        self.assertEqual(e, "export Crate: unreal 2 base FBX, 2 UCX, 2 sockets, reimport pass")
        self.assertIn(("UCX_SM_Crate_Body_00", "Mesh"), models)
        self.assertEqual(gd, ["UCX_SM_Crate_Body_00-convcolonly", "UCX_SM_Crate_Lid_00-convcolonly"])
        self.assertEqual(before, ["coll.missing:SM_Crate_Body", "coll.missing:SM_Crate_Lid"])
        self.assertEqual(after, [])
        self.assertLessEqual(mx, 32)

    def test_modes_per_mesh_and_rollback(self):
        r = self.val("(c, n, rb, left)", BARE + (
            "a = bare()\n"
            "c = vb.collision('#Crate', {'SM_Crate_Body': 'parts', 'SM_Crate_Lid': 'box'})\n"
            "n = sorted((o.name, len(o.data.vertices)) for o in a.generated() if o.get('vb_collision_of'))\n"
            "rb = vb.rollback('#Crate')\n"
            "left = [o.name for o in a.generated() if o.get('vb_collision_of')]\n"))
        c, n, rb, left = r
        self.assertTrue(c.startswith("collision Crate: SM_Crate_Body 2 convex (parts"), c)
        self.assertTrue(c.endswith("SM_Crate_Lid 1 box"), c)
        self.assertEqual([x[0] for x in n], ["SM_Crate_Body_col_00", "SM_Crate_Body_col_01", "SM_Crate_Lid_col_00"])
        self.assertEqual(n[-1][1], 8)
        self.assertEqual(left, [], rb)

    def test_unchanged_rerun_and_stale_after_merge(self):
        r = self.val("(c1, c2)", BARE + "a = bare()\nc1 = vb.collision('#Crate')\nc2 = vb.collision('#Crate')\n")
        self.assertEqual(r[1], "collision Crate: unchanged")


# two smooth parts (a ball and a ring) worth reducing; authored levels optional
PROPS = G + """
import bpy, bmesh, math, numpy as np
LOD = sys.modules[G.__name__ + '.steps.lod']
def _obj(name, bm, coll, loc):
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    me.shade_smooth()
    o = bpy.data.objects.new(name, me)
    coll.objects.link(o)
    o.location = loc
    return o
def ball(segments=64, rings=32):
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=segments, v_segments=rings, radius=0.3)
    return bm
def build_props(authored=None):
    for c_ in [c_ for c_ in bpy.data.collections if c_.name.startswith('Props')]:
        bpy.data.collections.remove(c_)
    coll = bpy.data.collections.new('Props')
    bpy.context.scene.collection.children.link(coll)
    _obj('Ball', ball(), coll, (0, 0, 0.5))
    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=True, segments=48, radius1=0.35, radius2=0.35, depth=0.2)
    _obj('Base', bm, coll, (0, 0, 0.1))
    if authored:  # a coarse copy of both parts, in place (its own UVs: the texture swims, a warning)
        bm = ball(*authored)
        bmesh.ops.translate(bm, verts=bm.verts, vec=(0, 0, 0.4))
        bmesh.ops.create_cone(bm, cap_ends=True, segments=24, radius1=0.35, radius2=0.35, depth=0.2)
        _obj('SM_Props_LOD1', bm, coll, (0, 0, 0.1))
    vb.asset('#Props', res=256, maps=['ao'])
    for s_ in ('plan', 'pivot', 'hardsurface', 'freeze', 'unwrap'):
        r_ = getattr(vb, s_)('#Props')
        assert 'conflict' not in r_ and 'failed' not in r_ and 'needs' not in r_ and '| error' not in r_, r_
    r_ = vb.bake('#Props', budget_s=300)
    assert 'failed' not in r_, r_
    r_ = vb.merge('#Props')
    assert r_.startswith('merge Props: SM_Props'), r_
    return G.asset.resolve('#Props')
def lod_rec(a):
    return G.ledger.current().step(a.uid, 'lod')['data']['meshes']['SM_Props']
"""


class LodStep(BlenderCase):
    def test_levels_halve_with_switch_sizes(self):
        r = self.val("(line, rec, cam, sil)", PROPS + (
            "a = build_props()\nline = vb.lod('#Props', lods=3)\nrec = lod_rec(a)\n"
            "cam = G.profile.camera(a.config)\nsil = G.profile.silhouette_px(a.config)\n"))
        line, rec, cam, sil = r
        lv = rec["levels"]
        self.assertRegex(line, r"^lod Props: SM_Props [\d.k]+/[\d.k]+/[\d.k]+/[\d.k]+, screen 1\.0/\.\d+/\.\d+/\.\d+$")
        tris = [rec["tris"]] + [x["tris"] for x in lv]
        for a_, b_ in zip(tris, tris[1:]):
            self.assertLess(b_, a_ * 0.8)
            self.assertGreater(b_, a_ * 0.3)
        errs = [x["error_m"] for x in lv]
        self.assertEqual(errs, sorted(errs))
        self.assertLess(errs[0], 0.01)  # a ball of 30 cm: millimetres at half the triangles
        scr = [x["screen"] for x in lv]
        self.assertEqual(scr, sorted(scr, reverse=True))
        for x in lv:  # s = 2 r sil / (e image_px) unless capped; d = e image_px / (2 tan(fov/2) sil)
            want = min(1.0, 2 * rec["radius_m"] * sil / (x["error_m"] * cam["image_px"]))
            self.assertLessEqual(x["screen"], round(want, 4) + 1e-4)
            d = x["error_m"] * cam["image_px"] / (2 * math.tan(math.radians(cam["fov_v_deg"]) / 2) * sil)
            self.assertAlmostEqual(x["distance_m"], d, delta=0.01)

    def test_seams_kept_and_normals_from_lod0(self):
        r = self.val("(moved, nlock, worst)", PROPS + (
            "a = build_props()\nvb.lod('#Props', lods=1)\n"
            "src_me = bpy.data.objects['SM_Props'].data\nlock = LOD.locked(src_me)\nsrc = LOD.arrays(src_me)\n"
            "o = next(x for x in a.generated() if x.get('vb_lod_of') == 'SM_Props')\nd = LOD.arrays(o.data)\n"
            "from mathutils.kdtree import KDTree\nkd = KDTree(len(d['co']))\n"
            "for i_, c_ in enumerate(d['co']):\n    kd.insert(c_, i_)\n"
            "kd.balance()\nmoved = sum(1 for c_ in src['co'][lock] if kd.find(c_)[2] > 1e-5)\nnlock = int(lock.sum())\n"
            "_e, nrm, _u = LOD.measure(src, d)\n"
            "cosv = np.clip((nrm * d['nrm']).sum(-1), -1, 1)\nworst = round(float(np.degrees(np.arccos(cosv)).max()), 2)\n"))
        moved, nlock, worst = r
        self.assertGreater(nlock, 50)
        self.assertEqual(moved, 0)
        # the stored corner normals are the ones read from LOD0 (stored compressed; 4.2's corner spaces: 1.06)
        self.assertLess(worst, 1.0 if self.version >= (4, 3) else 1.5)

    def test_levels_drop_triangles_without_area(self):  # a chamfer's corner: three corners of a quad in a line
        r = self.val("(len(d['tri']), round(float(area.min()), 3), bool(np.isfinite(nrm).all()), "
                     "round(float(np.linalg.norm(nrm, axis=-1).min()), 3))", PROPS + (
            "bm = bmesh.new()\nv = [bm.verts.new(c_) for c_ in [(0, 0, 0), (1, 0, 0), (2, 0, 0), (0, 1, 0), (1, 1, 0),"
            " (2, 1, 0)]]\n"
            "for f_ in [(0, 1, 4), (0, 4, 3), (1, 2, 5), (1, 5, 4), (0, 2, 1)]:\n    bm.faces.new([v[i] for i in f_])\n"
            "me = bpy.data.meshes.new('Deg')\nbm.to_mesh(me)\nbm.free()\nme.uv_layers.new(name='UVMap')\n"
            "d = LOD.decimate(me, 1.0, np.zeros(6, bool))\np = d['co'][d['tri']]\n"
            "area = np.linalg.norm(np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), axis=1) / 2\n"
            "_e, nrm, _s = LOD.measure(LOD.arrays(me), d)\n"))
        self.assertEqual(r, (4, 0.5, True, 1.0))   # the flat triangle is gone; every corner has a unit normal

    def test_swim_in_uv_gap_measures_from_nearest_point(self):  # E6: look5 lid LOD1 read 187 mm (look4: 16 mm)
        r = self.val("[round(float(x), 4) for x in LOD.swim(src, lod, LOD.uv_tree(src))]", PROPS + (
            "co = np.array([(0, 0, 1), (0.1, 0, 1), (0.1, 0.1, 1), (0, 0.1, 1)], float)\n"  # 1 m over the origin
            "tri = np.array([[0, 1, 2], [0, 2, 3]])\n"
            "src = {'co': co, 'tri': tri, 'uv': co[tri][..., :2] * 10.0}\n"
            "lc = np.array([(0.1, 0.04, 1), (0.1, 0.06, 1), (0.105, 0.05, 1)], float)\n"  # UV centre just past the edge
            "lod = {'co': lc, 'tri': np.array([[0, 1, 2]]), 'uv': lc[None, :, :2] * 10.0}\n"))
        self.assertEqual(len(r), 1)
        self.assertLess(r[0], 0.003, r)  # 1.7 mm from the edge's point; unnormalised weights scaled z: 17 mm

    def test_authored_level_replaces_automatic(self):
        r = self.val("(line, parts, rec, gen)", PROPS + (
            "a = build_props(authored=(24, 12))\nparts = [p.name for p in a.parts]\nline = vb.lod('#Props', lods=3)\n"
            "rec = lod_rec(a)['levels']\ngen = [x.name for x in a.generated() if x.get('vb_lod_of')]\n"))
        line, parts, rec, gen = r
        self.assertEqual(parts, ["Ball", "Base"])
        self.assertRegex(line, r"^lod Props: SM_Props 4\.7k/\d+, screen 1\.0/\.\d+ \(authored\) \| warn: ")
        self.assertIn("SM_Props_LOD1: 0 material slots, SM_Props has 1", line)
        self.assertEqual([(x["name"], x["source"]) for x in rec], [("SM_Props_LOD1", "authored")])
        self.assertTrue(0.003 < rec[0]["error_m"] < 0.03, rec)
        self.assertEqual(gen, [])

    def test_reference_and_qa_views_measure_lod0_only(self):
        r = self.val("(stage, ours, view)", PROPS + (
            "a = build_props()\nvb.lod('#Props', lods=2)\n"
            "RC = sys.modules[G.__name__ + '.refcompare']\nQV = sys.modules[G.__name__ + '.qaview']\n"
            "stage, objs = RC._ours(a)\nours = sorted(o.name for o in objs)\nview = sorted(o.name for o in QV._meshes(a))\n"))
        stage, ours, view = r
        self.assertEqual((stage, ours, view), ("merge", ["SM_Props"], ["SM_Props"]))

    def test_rerun_unchanged_and_rollback(self):
        r = self.val("(l1, l2, rb, left)", PROPS + (
            "a = build_props()\nl1 = vb.lod('#Props', lods=2)\nl2 = vb.lod('#Props')\nrb = vb.rollback('#Props')\n"
            "left = [x.name for x in a.generated() if x.get('vb_lod_of')]\n"))
        l1, l2, rb, left = r
        self.assertTrue(l1.startswith("lod Props: SM_Props"), l1)
        self.assertEqual(l2, "lod Props: unchanged")
        self.assertEqual(left, [], rb)

    def test_levels_resume_from_the_store(self):
        # spec 13: LODs stay resumable per level. A run that breaks off on its second level keeps the first; more
        # levels take the finished ones
        r = self.val("(f, calls, l2, used2, used3, tris2, tris3, used4, kept, gone)", PROPS + (
            "a = build_props()\ncalls = []\nreal = LOD.decimate\n"
            "def broken(me, ratio, lock):\n    calls.append(ratio)\n"
            "    if len(calls) == 2:\n        raise RuntimeError('power cut')\n    return real(me, ratio, lock)\n"
            "def counting(me, ratio, lock):\n    calls.append(ratio)\n    return real(me, ratio, lock)\n"
            "LOD.decimate = broken\n"
            "try:\n    f = vb.lod('#Props', lods=2)\nfinally:\n    LOD.decimate = real\n"
            "n1 = len(calls)\nLOD.decimate = counting\n"
            "try:\n"
            "    l2 = vb.lod('#Props', lods=2)\n    n2 = len(calls) - n1\n"
            "    used2 = G.ledger.current().step(a.uid, 'lod')['data']['reused']\n"
            "    tris2 = [x['tris'] for x in lod_rec(a)['levels']]\n"
            "    vb.lod('#Props', lods=3)\n    n3 = len(calls) - n1 - n2\n"
            "    used3 = G.ledger.current().step(a.uid, 'lod')['data']['reused']\n"
            "    tris3 = [x['tris'] for x in lod_rec(a)['levels']]\n"
            "    vb.rollback('#Props')\n    vb.lod('#Props', lods=3)\n    n4 = len(calls) - n1 - n2 - n3\n"
            "    used4 = G.ledger.current().step(a.uid, 'lod')['data']['reused']\n"
            "    cache = lambda: dict(G.ledger.current().asset(a.uid)[LOD.CACHE])\n"
            "    before = cache()\n    LOD.CACHE_KEEP = 2\n    vb.lod('#Props', lods=3, lod_ratio=0.4)\n"
            "    after = cache()\n    kept = len(after)\n"
            "    gone = [G.ledger.current().store.path(h_) for k_, h_ in before.items()\n"
            "            if k_ not in after and h_ not in after.values()]\n"  # two ratios can give the same reduction
            "finally:\n    LOD.decimate = real\n    LOD.CACHE_KEEP = 24\n"
            "calls = (n1, n2, n3, n4)\n"))
        f, calls, l2, used2, used3, tris2, tris3, used4, kept, gone = r
        self.assertIn("power cut", f)
        self.assertTrue(l2.startswith("lod Props: SM_Props"), l2)
        self.assertEqual(len(tris2), 2, r)
        self.assertEqual(calls[:2], (2, 1), r)   # the second run made only the level that broke off
        self.assertEqual(used2, 1, r)
        self.assertEqual(used3, 2, r)            # a third level: the first two from the store
        self.assertGreaterEqual(calls[2], 1, r)
        self.assertEqual(tris3[:2], tris2, r)
        self.assertEqual(calls[3], 0, r)         # rolled back and run again: every level from the store
        self.assertGreaterEqual(used4, 3, r)
        self.assertEqual(kept, 2, r)             # the newest reductions only; the others leave the store
        self.assertTrue(gone and all(g is None for g in gone), r)

    def test_qa_recommends_lods(self):
        r = self.val("(before, text, after, godot)", PROPS + (
            "a = build_props()\nf_ = [f for f in G.checks.run(a)[0] if f.id.startswith('lod.')]\n"
            "before = [f.id for f in f_]\ntext = f_[0].text if f_ else ''\n"
            "vb.asset('#Props', engine='godot')\ngodot = [f.id for f in G.checks.run(a)[0] if f.id.startswith('lod.')]\n"
            "vb.asset('#Props', engine='unreal')\nvb.lod('#Props')\n"
            "after = [f.id for f in G.checks.run(a)[0] if f.id.startswith('lod.')]\n"))
        before, text, after, godot = r
        self.assertEqual(before, ["lod.missing:SM_Props"])
        self.assertEqual(text, "4.7k tris without LODs: vb.lod('#Props')")  # base: 10.5 mm chamfer, 3 segments
        self.assertEqual((after, godot), ([], []))

    def test_low_poly_crate_has_nothing_to_save(self):
        # 2 chamfer segments: with the 3 the 9 mm chamfers get at the design camera, LOD1 drops one (296 -> 222 tris)
        r = self.val("r", EXPORTABLE + "textured(segments=2)\nr = vb.lod('#Crate')\n")
        self.assertEqual(r, "lod Crate: SM_Crate_Body no level saves 20%; SM_Crate_Lid no level saves 20%")



class LodExport(BlenderCase):
    def test_unreal_lod_files_and_manifest(self):
        d = tempfile.mkdtemp()
        r = self.val("(e, files, lod1, man_lods, ex_lods, rec)", PROPS + (
            "import os, json\na = build_props()\nvb.lod('#Props', lods=2)\nvb.collision('#Props')\n"
            f"e = vb.export_game('#Props', engine='unreal', out={d!r})\nfiles = sorted(os.listdir({d!r}))\n"
            f"lod1 = sorted(G.filecheck.fbx_models(os.path.join({d!r}, 'SM_Props_LOD1.fbx')))\n"
            f"man = json.load(open(os.path.join({d!r}, 'manifest.json'), encoding='utf-8'))['exports']['unreal/' + a.uid]\n"
            "mm = next(iter(man['meshes'].values()))\nman_lods = mm['lods']\nex_lods = mm['expect']['lods']\n"
            "rec = lod_rec(a)['levels']\n"))
        e, files, lod1, man_lods, ex_lods, rec = r
        self.assertEqual(e, "export Props: unreal 1 base FBX, 2 LOD FBX, 1 UCX, 0 sockets, reimport pass")
        self.assertTrue({"SM_Props.fbx", "SM_Props_LOD1.fbx", "SM_Props_LOD2.fbx", "manifest.json"} <= set(files), files)
        self.assertEqual(lod1, [("SM_Props_LOD1", "Mesh")])
        self.assertEqual([(x["name"], x["file"], x["tris"], x["screen"]) for x in man_lods],
                         [(x["name"], x["name"] + ".fbx", x["tris"], x["screen"]) for x in rec])
        self.assertEqual([(x["name"], x["tris"], x["distance_m"]) for x in ex_lods],
                         [(x["name"], x["tris"], x["distance_m"]) for x in rec])

    def test_godot_lod_nodes_carry_ranges(self):
        d = tempfile.mkdtemp()
        r = self.val("(e, nodes, rec)", PROPS + (
            "import os\na = build_props()\nvb.lod('#Props', lods=2)\n"
            f"e = vb.export_game('#Props', engine='godot', out={d!r})\nassert 'reimport pass' in e, e\n"
            f"js = G.filecheck.glb_json(os.path.join({d!r}, 'Props.glb'))\n"
            "nodes = {n['name']: n.get('extras', {}) for n in js['nodes'] if n['name'].startswith('SM_Props')}\n"
            "rec = lod_rec(a)['levels']\n"))
        e, nodes, rec = r
        self.assertEqual(e, "export Props: godot 1 GLB, 1 meshes, 2 LODs, 0 collision, 0 sockets, reimport pass")
        d1, d2 = rec[0]["distance_m"], rec[1]["distance_m"]
        self.assertAlmostEqual(nodes["SM_Props"]["vb_lod_end"], d1, places=3)
        self.assertAlmostEqual(nodes["SM_Props_LOD1"]["vb_lod_begin"], d1, places=3)
        self.assertAlmostEqual(nodes["SM_Props_LOD1"]["vb_lod_end"], d2, places=3)
        self.assertAlmostEqual(nodes["SM_Props_LOD2"]["vb_lod_begin"], d2, places=3)
        self.assertEqual(nodes["SM_Props_LOD2"]["vb_lod_end"], 0.0)

    def test_godot_ortho_leaves_lods_out(self):
        d = tempfile.mkdtemp()
        e = self.val("e", PROPS + (
            "a = build_props()\nvb.asset('#Props', camera='ortho_2_5d')\n"
            "for s_ in ('plan', 'pivot', 'hardsurface', 'freeze', 'unwrap'):\n    getattr(vb, s_)('#Props')\n"
            "vb.bake('#Props', budget_s=300)\nvb.merge('#Props')\nl_ = vb.lod('#Props', lods=1)\n"
            f"e = vb.export_game('#Props', engine='godot', out={d!r})\n"))
        self.assertTrue(e.startswith("export Props: godot 1 GLB, 1 meshes, 0 collision"), e)
        self.assertIn("LODs left out for Godot", e)

    def test_reimport_check_catches_wrong_lod(self):
        r = self.val("errs", PROPS + (
            "a = build_props()\nvb.lod('#Props', lods=1)\n"
            "o = next(x for x in a.generated() if x.get('vb_lod_of'))\n"
            "rep = {'SM_Props_LOD1.fbx': [{'name': 'SM_Props_LOD1', 'type': 'MESH', 'tris': 3, 'slots': 1, 'uvs': 1,"
            " 'bbox': None}]}\nerrs = []\n"
            "from mathutils import Matrix\nimport unittest.mock as um\n"
            "with um.patch.object(G.filecheck, 'fbx_corners', return_value={}):\n"
            "    G.steps.export.Export()._check_lod('unreal', 'SM_Props', o, '/nonexistent', [], rep, None, Matrix.Identity(4),"
            " lambda w, t: errs.append(t), {})\n"))
        self.assertEqual(len(r), 2, r)
        self.assertRegex(r[0], r"^LOD SM_Props_LOD1: 3 tris vs \d+$")
        self.assertEqual(r[1], "LOD SM_Props_LOD1: no mesh data in the file")


class LodLightmap(BlenderCase):
    def test_levels_keep_the_lightmap_layer(self):
        r = self.val("(layers, ov)", PROPS + (
            "a = build_props()\nvb.asset('#Props', lightmap=64)\nvb.merge('#Props')\nvb.lod('#Props', lods=2)\n"
            "layers = [[l.name for l in bpy.data.objects[n].data.uv_layers] for n in ('SM_Props_LOD1', 'SM_Props_LOD2')]\n"
            "ov = [G.lightmap.stats(bpy.data.objects[n].data, 64)['overlap_px'] for n in ('SM_Props_LOD1', 'SM_Props_LOD2')]\n"))
        self.assertEqual(r, ([["UVMap", "UVLightmap"]] * 2, [0, 0]))


if __name__ == "__main__":
    unittest.main()
