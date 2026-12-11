"""Bakes (stage 3a): python -m unittest tests.test_game_bake -v (needs VIBEBLEND_BLENDER)."""
import os
import re
import unittest

from tests._blender import G, BlenderCase

FIXTURE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "crate.py")
CRATE = G + f"exec(open({FIXTURE!r}, encoding='utf-8').read())\nimport bpy\n"

BK = CRATE + (
    "import numpy as np\nfrom mathutils import Vector, geometry\nfrom mathutils.bvhtree import BVHTree\n"
    "def chain(extra=None, steps=('plan', 'pivot', 'hardsurface', 'freeze'), kw=None):\n"
    "    build_crate()\n    vb.asset('#Crate', **(extra or {}))\n"
    "    for s_ in steps:\n"
    "        r_ = getattr(vb, s_)('#Crate', **(kw or {}).get(s_, {}))\n"
    "        assert not any(w in r_ for w in ('rolled back', 'conflict', 'needs')), r_\n"
    "    r_ = vb.unwrap('#Crate', **(kw or {}).get('unwrap', {'res': [256, 256]}))\n"
    "    assert 'rolled back' not in r_, r_\n"
    "    return G.asset.resolve('#Crate')\n"
    "def img(name):\n"
    "    im = bpy.data.images[name]\n    w, h = im.size\n    px = np.empty(w * h * 4, np.float32)\n"
    "    im.pixels.foreach_get(px)\n    return px.reshape(h, w, 4)\n"
    "def uv_at(o, point):\n"
    "    me = o.data\n    me.calc_loop_triangles()\n    verts = [o.matrix_world @ v.co for v in me.vertices]\n"
    "    tree = BVHTree.FromPolygons(verts, [tuple(t.vertices) for t in me.loop_triangles])\n"
    "    loc, _n, i, _d = tree.find_nearest(Vector(point))\n    t = me.loop_triangles[i]\n"
    "    uvl = me.uv_layers['UVMap'].data\n"
    "    uv = geometry.barycentric_transform(loc, *[verts[v] for v in t.vertices], *[uvl[l].uv.to_3d() for l in t.loops])\n"
    "    return uv.x, uv.y\n"
    "def sample(name, part, point):\n"
    "    a_ = img(name)\n    u, v = uv_at(bpy.data.objects[part + '_bake'], point)\n"
    "    h, w = a_.shape[:2]\n    return [float(x) for x in a_[min(int(v * h), h - 1), min(int(u * w), w - 1)]]\n"
    "def sample_lin(name, part, point):  # bilinear between the 4 texel centres around the point (channel 0)\n"
    "    a_ = img(name)\n    u, v = uv_at(bpy.data.objects[part + '_bake'], point)\n"
    "    h, w = a_.shape[:2]\n    x, y = u * w - 0.5, v * h - 0.5\n    i, j = int(np.floor(y)), int(np.floor(x))\n"
    "    fy, fx = y - i, x - j\n    q = a_[i:i + 2, j:j + 2, 0]\n"
    "    return float(((1 - fy) * (q[0, 0] * (1 - fx) + q[0, 1] * fx) + fy * (q[1, 0] * (1 - fx) + q[1, 1] * fx)))\n"
    "uid_of = lambda n: G.ids.uid(bpy.data.objects[n])\n"
    "def coverage(part, a_):\n"
    "    h, w = a_.shape[:2]\n    return G.raster.coverage(bpy.data.objects[part + '_bake'].data, (w, h), 'UVMap')\n"
    "def island_mean(name, part):\n"
    "    a_ = img(name)\n    return float(a_[..., 0][coverage(part, a_)].mean())\n"
    "def unit_files():\n"
    "    L_ = G.ledger.current()\n"
    "    return {k: (r_.get('input_key'), r_['files']['t0.img']) for k, r_ in L_.asset(a.uid)['steps'].items()\n"
    "            if k.count('/') == 2 and 'files' in r_}\n")


class Framework(BlenderCase):
    def test_forced_job_resumes_without_force(self):  # final review: the job key must not depend on this call's force
        r = self.val("(r1, r2, G.status.state(a, 'bake'))", BK + (
            "a = chain()\nr0 = vb.bake('#Crate', maps=['ao'], budget_s=300)\nassert r0.startswith('bake Crate: 1 map'), r0\n"
            "r1 = vb.bake('#Crate', force=True, budget_s=0)\nr2 = vb.bake('#Crate', budget_s=300)\n"))
        self.assertRegex(r[0], r"^bake Crate: job \d+ (queued|running)", r)
        self.assertTrue(r[1].startswith("bake Crate: 1 map, 2 AO groups, "), r)
        self.assertNotIn("conflict", r[1])
        self.assertEqual(r[2], "done")

    def test_keys_per_map_and_unit(self):
        r = self.val("(keys, [uid_of(n) for n in ('Body', 'Bracket', 'Lid')])", BK + (
            "a = chain()\nvb.asset('#Crate', maps=['ao', 'position'])\nkeys = G.steps.bake.Bake().keys(a)\n"))
        keys, (b, br, lid) = r
        self.assertEqual(keys, ["bake/ao/body", "bake/ao/lid", "bake/ao", f"bake/position/{b}",
                                f"bake/position/{br}", f"bake/position/{lid}", "bake/position"])

    def test_status_bake_one_line(self):
        r = self.val("[l for l in vb.status('#Crate').splitlines() if l.startswith('bake ')][0]", BK + "chain()\n")
        self.assertTrue(r.startswith("bake 0/"), r)
        self.assertIn("todo: ao 3", r)
        self.assertLessEqual(len(r), 160)

    def test_job_unit_names_parts(self):
        r = self.val("(G.worker.unit_name(f'bake/curvature/{uid_of(\"Body\")}'), G.worker.unit_name('bake/ao/body'))",
                     BK + "chain()\n")
        self.assertEqual(r, ("bake/curvature/Body", "bake/ao/body"))

    def test_unknown_map_suggests(self):
        r = self.val("vb.bake('#Crate', maps=['curvatur'])", BK + "chain()\n")
        self.assertEqual(r, "bake Crate: unknown map 'curvatur' (did you mean: curvature)")

    def test_bad_delight_is_refused_before_units_run(self):
        r = self.val("[vb.bake('#Crate', delight=v) for v in (2, -0.1, 'strong', True, [0.5])] + "
                     "[G.status.state(a, 'bake')]", BK + "a = chain()\n")
        for line in r[:5]:
            self.assertEqual(line, "bake Crate: delight must be None, 'auto' or a number 0..1")
        self.assertNotEqual(r[5], "done")

    def test_ao_only_line(self):
        r = self.val("(r, tuple(bpy.data.images['T_Crate_AO'].size))", BK + (
            "chain()\nr = vb.bake('#Crate', maps=['ao'], budget_s=300)\n"))
        self.assertRegex(r[0], r"^bake Crate: 1 map, 2 AO groups, 256x256 \(ss 2\), (HIP|CUDA|OPTIX|ONEAPI|METAL|CPU), "
                               r"[\d.]+s$")
        self.assertEqual(r[1], (256, 256))

    def test_dropped_map_retired(self):
        r = self.val("(r1, r2, 'T_Crate_Position' in bpy.data.images, pos_keys, st)", BK + (
            "a = chain()\nr1 = vb.bake('#Crate', maps=['ao', 'position'], budget_s=300)\n"
            "r2 = vb.bake('#Crate', maps=['ao'], budget_s=300)\n"
            "pos_keys = [k for k in G.ledger.current().asset(a.uid)['steps'] if k.startswith('bake/position')]\n"
            "st = [l for l in vb.status('#Crate').splitlines() if l.startswith('bake ')][0]\n"))
        self.assertTrue(r[0].startswith("bake Crate: 2 maps, "), r[0])
        self.assertTrue(r[1].startswith("bake Crate: 1 map, "), r[1])
        self.assertEqual(r[2:4], (False, []))
        self.assertNotIn("position", r[4])


SELF = BK + (
    "a = chain()\nr = vb.bake('#Crate', maps=['position', 'id', 'curvature', 'thickness'], budget_s=300)\n"
    "assert r.startswith('bake Crate: 4 maps, '), r\nbo = G.steps.bake._bake_objects(a)\n")


STEP = BK + (  # an L profile (a step) with one concave edge whose end vertices also sit on convex edges
    "def step_curv(wf='bevelbake', segments=None):\n"
    "    import bmesh\n"
    "    n_ = 'Step' + ('' if wf == 'bevelbake' else wf.capitalize()) + ('S%d' % segments if segments else '')\n"
    "    coll_ = bpy.data.collections.new(n_)\n    bpy.context.scene.collection.children.link(coll_)\n"
    "    bm = bmesh.new()\n"
    "    prof = [(0, 0), (0.4, 0), (0.4, 0.1), (0.2, 0.1), (0.2, 0.3), (0, 0.3)]\n"
    "    f0 = [bm.verts.new((x, 0.0, z)) for x, z in prof]\n    f1 = [bm.verts.new((x, 0.3, z)) for x, z in prof]\n"
    "    bm.faces.new(f0[::-1])\n    bm.faces.new(f1)\n"
    "    for i in range(6):\n        bm.faces.new((f0[i], f0[(i + 1) % 6], f1[(i + 1) % 6], f1[i]))\n"
    "    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)\n"
    "    me_ = bpy.data.meshes.new(n_)\n    bm.to_mesh(me_)\n    bm.free()\n"
    "    coll_.objects.link(bpy.data.objects.new(n_, me_))\n"
    "    vb.asset('#' + n_, workflow=wf)\n"
    "    for s_ in ('plan', 'pivot', 'hardsurface', 'freeze'):\n"
    "        r_ = getattr(vb, s_)('#' + n_, **({'segments': segments} if segments and s_ == 'hardsurface' else {}))\n        assert not any(w in r_ for w in ('rolled back', 'conflict', 'needs')), r_\n"
    "    vb.unwrap('#' + n_, res=[256, 256])\n"
    "    r_ = vb.bake('#' + n_, maps=['curvature'], budget_s=300)\n    assert ' 1 map' in r_, r_\n"
    "    return [sample('T_' + n_ + '_Curvature', n_, p_)[0] for p_ in\n"
    "            ((0.201, 0.15, 0.1), (0.2, 0.15, 0.101), (0.399, 0.15, 0.1), (0.4, 0.15, 0.099))]\n")


class CurvatureSign(BlenderCase):
    def test_concave_edge_dark_convex_bright(self):  # 3c: the sign came from vertex pointiness, wrong on sparse lows
        r = self.val("step_curv()", STEP)
        self.assertLess(max(r[:2]), 0.45, r)  # concave, on both faces (in the edge texel: 278 px/m, 3.6 mm)
        # convex, in the edge texel too (1 mm from the edge like the concave samples). At 3 mm the sample fell into
        # the edge texel or the next one of the 2 px band, wherever the unwrap put the island on the pixel grid: the
        # next one after an angle-based unwrap (Blender 4.2: 0.51), the edge texel reads 0.68
        self.assertGreater(r[2], 0.55, r)
        self.assertGreaterEqual(r[3], 0.5, r)  # ... but never on the concave side

    def test_midpoly_bevels_signed(self):  # final review I1: smooth shading normals tilt the AO hemisphere
        r = self.val("(conc, conv)", STEP + (
            "step_curv('midpoly', 2)\n"
            "vb.unwrap('#StepMidpolyS2', res=[2048, 2048])\n"
            "vb.bake('#StepMidpolyS2', maps=['curvature'], budget_s=300)\n"
            "def diag(c_, sx, sz):\n"
            "    return [sample('T_StepMidpolyS2_Curvature', 'StepMidpolyS2', (c_[0] + sx * d_, 0.15, c_[1] + sz * d_))[0]\n"
            "            for d_ in (0.0003, 0.0006, 0.001)]\n"
            "conc, conv = diag((0.2, 0.1), 1, 1), diag((0.4, 0.1), -1, -1)\n"))
        self.assertLess(max(r[0]), 0.5, r)  # the concave fillet
        self.assertGreaterEqual(min(r[1]), 0.5, r)  # the convex bevel

    def test_bevel_faces_measured_against_original_faces(self):  # bakers.flat_normals, no bake
        r = self.val("(len(fl), sorted(set(bad)))", CRATE + (
            "import importlib.util, os\nimport numpy as np\n"
            "sp = importlib.util.spec_from_file_location('vb_bakers_t', os.path.join(os.path.dirname(G.__file__), "
            "'bakers.py'))\nbk = importlib.util.module_from_spec(sp)\nsp.loader.exec_module(bk)\n"
            "build_crate()\nfor s_ in ('plan', 'hardsurface', 'freeze'):\n    getattr(vb, s_)('#Crate')\n"
            "o = bpy.data.objects['Body_bake']\nbk.flat_normals([o])\nme = o.data\nn = len(me.polygons)\n"
            "fw = np.empty(n, np.int32)\nme.attributes[bk.STRENGTH_ATTR].data.foreach_get('value', fw)\n"
            "fl = np.empty(n * 3, np.float32)\nme.attributes[bk.FLAT_ATTR].data.foreach_get('vector', fl)\n"
            "fl = fl.reshape(n, 3)\nown = np.array([p.normal for p in me.polygons])\n"
            "orig = own[fw > 0]\nbest = (own @ orig.T).max(axis=1)\nbad = []\n"
            "for i in range(n):\n"
            "    if fw[i] > 0 and fl[i] @ own[i] < 0.9999:\n        bad.append('original')\n"
            "    if fw[i] <= 0 and (np.abs(orig @ fl[i]).max() < 0.9999 or fl[i] @ own[i] < best[i] - 1e-4):\n"
            "        bad.append('bevel')\n"))
        # every face of the bevel (strips and corner patches) takes the original face closest to its own normal;
        # the curvature is measured against that instead of the facet (see SelfMaps.test_curvature_edges)
        self.assertEqual(r, (188, []))


class SelfMaps(BlenderCase):
    def test_position_values(self):
        r = self.val("(sample('T_Crate_Position', 'Body', LOGO['world']), lo, hi)", SELF + (
            "co = [o.matrix_world @ v.co for o in bo.values() for v in o.data.vertices]\n"
            "lo = [min(c[i] for c in co) for i in range(3)]\nhi = [max(c[i] for c in co) for i in range(3)]\n"))
        px, lo, hi = r
        p = (0.25, -0.3, 0.12)
        for i in range(3):
            self.assertAlmostEqual(px[i], (p[i] - lo[i]) / (hi[i] - lo[i]), delta=0.01, msg=(i, px, lo, hi))

    def test_id_per_material(self):
        r = self.val("[sample('T_Crate_ID', p_, q_)[:3] for p_, q_ in pts]", SELF + (
            "pts = [('Body', (0.25, -0.3, 0.12)), ('Body', (-0.3, 0.1, 0.5)), ('Bracket', (0.0, -0.34, 0.25)),\n"
            "       ('Lid', (0.0, 0.0, 0.56))]\n"))
        b1, b2, br, lid = r
        dist = sum((x - y) ** 2 for x, y in zip(b1, br)) ** 0.5
        self.assertGreater(dist, 0.2, r)
        for other in (b2, lid):
            for x, y in zip(b1, other):
                self.assertLessEqual(abs(x - y), 2 / 255, r)

    def test_thickness_thin_darker(self):
        r = self.val("(island_mean('T_Crate_Thickness', 'Bracket'), island_mean('T_Crate_Thickness', 'Body'))", SELF)
        self.assertGreater(r[1] - r[0], 0.2, r)

    def test_curvature_edges(self):
        r = self.val("(sample('T_Crate_Curvature', 'Body', (0.5, -0.3, 0.3))[0], "
                     "sample('T_Crate_Curvature', 'Body', (0.0, 0.0, 0.5))[0])", SELF)
        # the convex edge texel (1 cm texel over a 2 px band): 0.91 on Linux CPU. The 9 mm chamfer with 3 segments is
        # measured against its original faces; against its own facets the middle one read 0.53, the 6 mm chamfer
        # with 2 segments (a kink in the middle) 0.57
        self.assertGreater(r[0], 0.75, r)
        self.assertAlmostEqual(r[1], 0.5, delta=0.03, msg=r)

    def test_supersample_keeps_borders(self):
        r = self.val("(float(np.abs(out[m2] - 0.8).max()), m2.tolist(), float(np.abs(ln - 1).max()))", G + (
            "import numpy as np\nim = np.zeros((8, 8), np.float32)\nm = np.zeros((8, 8), bool)\nm[2:6, 1:7] = True\n"
            "im[m] = 0.8\nout, m2 = G.raster.downsample(im, m, 2)\n"
            "rng = np.random.default_rng(1)\nv = rng.normal(size=(8, 8, 3))\nv[..., 2] = np.abs(v[..., 2]) + 0.5\n"
            "v /= np.linalg.norm(v, axis=-1, keepdims=True)\n"
            "nrm, _m = G.raster.downsample((v * 0.5 + 0.5).astype(np.float32), np.ones((8, 8), bool), 2, normal=True)\n"
            "ln = np.linalg.norm(nrm * 2 - 1, axis=-1)\n"))
        self.assertLessEqual(r[0], 1e-6)
        F, T = False, True
        self.assertEqual(r[1], [[F, F, F, F], [T, T, T, T], [T, T, T, T], [F, F, F, F]])
        self.assertLessEqual(r[2], 1e-5)

    def test_supersample_rule(self):
        r = self.val("[G.bakemaps.supersample(*c_) for c_ in "
                     "(((2048, 2048), None), ((4096, 4096), None), ((4096, 4096), 4), ((512, 256), 4))]", G)
        self.assertEqual(r, [2, 1, 2, 4])

    def test_param_change_rebakes_only_that_map(self):
        r = self.val("(before, after, r2)", SELF + (
            "before = unit_files()\nr2 = vb.bake('#Crate', thickness_distance=0.05, budget_s=300)\n"
            "after = unit_files()\n"))
        before, after, line = r
        self.assertEqual(sorted(before), sorted(after))
        self.assertTrue(line.startswith("bake Crate: 4 maps, "), line)
        for k in before:
            if k.startswith("bake/thickness/"):
                self.assertNotEqual(before[k][0], after[k][0], k)
            else:
                self.assertEqual(before[k], after[k], k)


NB = BK + (
    "a = chain({'part_workflows': {'Lid': 'bevelbake'}}, kw={'hardsurface': {'radius': 0.01}})\n"
    "r = vb.bake('#Crate', maps=['ao', 'normal'], budget_s=300)\nassert r.startswith('bake Crate: 2 maps, '), r\n")


class NormalMaps(BlenderCase):
    def test_bevelbake_rounds_edges(self):
        r = self.val("(sample('T_Crate_Normal_Baked', 'Lid', (0.0, 0.0, 0.56))[:3], "
                     "sample('T_Crate_Normal_Baked', 'Lid', (0.499, 0.0, 0.56))[:3])", NB)
        mid, edge = r
        for x, y in zip(mid, (0.5, 0.5, 1.0)):
            self.assertAlmostEqual(x, y, delta=0.02, msg=r)
        # the edge texel (1 cm at 256 px, 1 mm from the edge) averages the part of the 1 cm rounding it covers: 0.056
        # when it spans all of it, 0.26 when the island's border cuts it 2.5 mm from the edge (after an angle-based
        # unwrap; 3 mm from the edge then lies in the next texel: 0.03). The middle stays at 0.5000
        self.assertGreater(max(abs(edge[0] - 0.5), abs(edge[1] - 0.5)), 0.04, r)

    def test_midpoly_flat_in_same_atlas(self):
        r = self.val("(float(np.abs(n_[coverage('Body', n_)][:, :3] - (0.5, 0.5, 1.0)).max()), int(coverage('Body', n_).sum()))",
                     NB + "n_ = img('T_Crate_Normal_Baked')\n")
        self.assertGreater(r[1], 1000)
        self.assertLessEqual(r[0], 0.01, r)

    def test_midpoly_only_no_normal_image(self):
        r = self.val("(r, 'T_Crate_Normal_Baked' in bpy.data.images)", BK + (
            "a = chain()\nr = vb.bake('#Crate', maps=['ao', 'normal'], budget_s=300)\n"))
        self.assertTrue(r[0].startswith("bake Crate: 1 map, 2 AO groups, "), r[0])
        self.assertFalse(r[1])

    def test_radius_change_rebakes_lid_only(self):
        r = self.val("(before, after, uid_of('Body'), uid_of('Lid'), rb)", NB + (
            "before = unit_files()\nvb.hardsurface('#Crate', radius=0.004)\nvb.freeze('#Crate')\n"
            "vb.unwrap('#Crate', res=[256, 256])\nrb = vb.bake('#Crate', budget_s=300)\nafter = unit_files()\n"))
        before, after, body, lid, line = r
        self.assertEqual(sorted(before), sorted(after))
        self.assertNotEqual(before[f"bake/normal/{lid}"][0], after[f"bake/normal/{lid}"][0], line)
        for k in before:
            if k.endswith(f"/{body}") or k == "bake/ao/body":
                self.assertEqual(before[k][1], after[k][1], k)


PROJ_SETUP = BK + (
    "import bmesh\n"
    "def make_high(cross=False):\n"  # cross: a second, horizontal groove (relief sloping along both UV axes)
    "    src = bpy.data.objects['Bracket']\n    me = src.data.copy()\n    me.name = 'Bracket_high'\n"
    "    bm = bmesh.new()\n    bm.from_mesh(me)\n"
    "    cuts = [(c_, 0) for c_ in (-0.02, 0.0, 0.02)] + [(c_, 2) for c_ in (-0.02, 0.0, 0.02) if cross]\n"
    "    for c_, ax_ in cuts:\n"
    "        geo = bm.verts[:] + bm.edges[:] + bm.faces[:]\n"
    "        co_, no_ = [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]\n        co_[ax_], no_[ax_] = c_, 1.0\n"
    "        bmesh.ops.bisect_plane(bm, geom=geo, plane_co=co_, plane_no=no_)\n"
    "    for v in bm.verts:\n"
    "        if (abs(v.co.x) < 1e-6 or cross and abs(v.co.z) < 1e-6) and v.co.y < -0.019:\n"
    "            v.co.y += 0.006\n"
    "    bm.to_mesh(me)\n    bm.free()\n"
    "    h = bpy.data.objects.new('Bracket_high', me)\n    src.users_collection[0].objects.link(h)\n"
    "    h.matrix_world = src.matrix_world.copy()\n"
    "    bpy.ops.mesh.primitive_uv_sphere_add(radius=0.02, location=(0.3, -0.34, 0.25), segments=24, ring_count=12)\n"
    "    b = bpy.context.active_object\n    b.name = 'Bracket_high_bolt'\n"
    "    for p_ in b.data.polygons:\n        p_.use_smooth = True\n"
    "    for c_ in list(b.users_collection):\n        c_.objects.unlink(b)\n"
    "    src.users_collection[0].objects.link(b)\n    return h\n"
    "def proj(maps=('ao', 'normal', 'position'), extra=None):\n"
    "    build_crate()\n    make_high()\n"
    "    vb.asset('#Crate', part_workflows={'Bracket': 'highlow'}, **(extra or {}))\n"
    "    for s_ in ('plan', 'pivot', 'hardsurface', 'highpoly', 'lowpoly', 'freeze'):\n"
    "        r_ = getattr(vb, s_)('#Crate')\n"
    "        assert not any(w in r_ for w in ('rolled back', 'conflict', 'needs', 'failed')), r_\n"
    "    r_ = vb.unwrap('#Crate', res=[256, 256])\n    assert 'rolled back' not in r_, r_\n"
    "    a_ = G.asset.resolve('#Crate')\n"
    "    return a_, vb.bake('#Crate', maps=list(maps), budget_s=300)\n"
    "def dev(px):\n    return max(abs(px[0] - 0.5), abs(px[1] - 0.5))\n")
PROJ = PROJ_SETUP + "a, line = proj()\nassert line.startswith('bake Crate: 3 maps, '), line\n"


class Projection(BlenderCase):
    def test_groove_in_normal_map(self):
        r = self.val("(dev(sample('T_Crate_Normal_Baked', 'Bracket', (0.01, -0.34, 0.25))), "
                     "dev(sample('T_Crate_Normal_Baked', 'Bracket', (-0.01, -0.34, 0.25))), "
                     "dev(sample('T_Crate_Normal_Baked', 'Bracket', (0.06, -0.34, 0.25))), line)", PROJ)
        self.assertGreater(r[0], 0.1, r)
        self.assertGreater(r[1], 0.1, r)
        self.assertLessEqual(r[2], 0.03, r)

    def test_height_relief(self):  # the V-groove: 6 mm deep at x = 0, 3 mm at x = 0.01, none at x = 0.06
        # the ramp at x = 0.01 bilinear: a texel is 9 mm, and its centre lay up to 4 mm from the point (-4.18 mm when
        # an angle-based unwrap put the island elsewhere on the pixel grid)
        r = self.val("([round((s_ - 0.5) * G.bakemaps.HEIGHT_SPAN_M * 1000, 2) for s_ in "
                     "(sample_lin('T_Crate_Height_Baked', 'Bracket', (0.01, -0.34, 0.25)), "
                     "sample('T_Crate_Height_Baked', 'Bracket', (0.06, -0.34, 0.25))[0], "
                     "sample('T_Crate_Height_Baked', 'Bracket', (0.0, -0.34, 0.25))[0])], "
                     "sample('T_Crate_Height_Baked', 'Lid', (0.1, 0.05, 0.56))[0], line, "
                     "sorted(k for k in G.steps.bake.Bake().keys(a) if k.startswith('bake/height')))",
                     PROJ_SETUP + "a, line = proj(maps=('normal', 'height'))\n")
        (mid, flat, deep), lid, line, keys = r
        self.assertTrue(line.startswith("bake Crate: 2 maps, "), line)
        self.assertAlmostEqual(mid, -3.0, delta=0.8)
        self.assertAlmostEqual(flat, 0.0, delta=0.3)
        self.assertLess(deep, -4.0)
        self.assertAlmostEqual(lid, 0.5, delta=1e-3)                    # no high: no unit, flat
        self.assertEqual(len(keys), 2, keys)                             # the Bracket's unit and the compose

    def test_floater_projects(self):
        r = self.val("dev(sample('T_Crate_Normal_Baked', 'Bracket', (0.3, -0.34, 0.262)))", PROJ)
        self.assertGreater(r, 0.1)

    def test_auto_cage_no_miss(self):  # at most a border texel whose centre lies past its face (2 of 2862)
        r = self.val("line", PROJ)
        self.assertLessEqual(float(re.search(r", miss ([\d.]+)%", r).group(1)), 0.1, r)

    def test_small_cage_misses(self):
        r = self.val("vb.bake('#Crate', cage={'Bracket': 0.0001}, maps=['normal'], budget_s=300)", PROJ)
        m = __import__("re").search(r"miss ([\d.]+)%", r)
        self.assertIsNotNone(m, r)
        self.assertGreater(float(m.group(1)), 0.5, r)

    def test_high_hole_misses_reported(self):
        r = self.val("(ms, r2, uid_of('Bracket'))", PROJ + (
            "h = bpy.data.objects['Bracket_high']\nbm = bmesh.new()\nbm.from_mesh(h.data)\n"
            "gone = [f for f in bm.faces if abs(f.calc_center_median().x) < 0.02 and f.normal.y < -0.5]\n"
            "assert len(gone) == 2, len(gone)\n"
            "bmesh.ops.delete(bm, geom=gone, context='FACES_ONLY')\nbm.to_mesh(h.data)\nbm.free()\n"
            "r0 = vb.bake('#Crate', budget_s=300)\nassert r0 == 'bake Crate: needs highpoly (stale)', r0\n"
            "vb.highpoly('#Crate')\nr2 = vb.bake('#Crate', budget_s=300)\nms = G.bakemaps.misses(a)\n"))
        ms, line, br = r
        self.assertEqual(sorted(ms), [br])
        self.assertGreater(ms[br][0], 0)
        m = __import__("re").search(r"miss ([\d.]+)%", line)
        self.assertIsNotNone(m, line)
        self.assertGreater(float(m.group(1)), 0.0, line)

    def test_cage_object_used(self):
        r = self.val("(cage_name, stale, uid_of('Bracket'))", PROJ_SETUP + (
            "build_crate()\nmake_high()\nbr = bpy.data.objects['Bracket']\n"
            "cg = bpy.data.objects.new('Bracket_cage', br.data.copy())\nbr.users_collection[0].objects.link(cg)\n"
            "cg.matrix_world = br.matrix_world.copy()\n"
            "for v in cg.data.vertices:\n    v.co *= 1.0\n"
            "for v in cg.data.vertices:\n"
            "    v.co.x += 0.025 if v.co.x > 0 else -0.025\n    v.co.y += 0.025 if v.co.y > 0 else -0.025\n"
            "    v.co.z += 0.025 if v.co.z > 0 else -0.025\n"
            "vb.asset('#Crate', part_workflows={'Bracket': 'highlow'})\n"
            "for s_ in ('plan', 'pivot', 'hardsurface', 'highpoly', 'lowpoly', 'freeze'):\n    getattr(vb, s_)('#Crate')\n"
            "vb.unwrap('#Crate', res=[256, 256])\nl1 = vb.bake('#Crate', maps=['ao', 'normal', 'position'], budget_s=300)\n"
            "a = G.asset.resolve('#Crate')\nL = G.ledger.current()\nk = 'bake/normal/' + uid_of('Bracket')\n"
            "cage_name = (L.step(a.uid, k).get('unit') or {}).get('cage_object')\n"
            "cg.location.x += 0.01\nbpy.context.view_layer.update()\n"
            "stale = sorted(k_ for k_ in G.steps.bake.Bake().keys(a) if k_.count('/') == 2 and "
            "G.status.state(a, k_) != 'done')\n"))
        cage, stale, br = r
        self.assertEqual(cage, "Bracket_cage")
        self.assertEqual(stale, ["bake/ao/body", f"bake/normal/{br}"])  # the body group projects through the cage

    def test_high_move_keeps_geometry_steps(self):
        r = self.val("(states, stale)", PROJ + (
            "bpy.data.objects['Bracket_high_bolt'].location.z += 0.01\nbpy.context.view_layer.update()\n"
            "states = [G.status.state(a, s_) for s_ in ('plan', 'pivot', 'freeze', 'unwrap', 'highpoly')]\n"
            "stale = sorted(k_.split('/')[1] for k_ in G.steps.bake.Bake().keys(a) if k_.count('/') == 2 and "
            "G.status.state(a, k_) != 'done')\n"))
        self.assertEqual(r[0], ["done", "done", "done", "done", "stale"])
        self.assertEqual(r[1], ["ao", "normal"])  # the body group's AO comes from the bracket's high

    def test_position_ignores_pairs(self):
        r = self.val("(sample('T_Crate_Position', 'Bracket', (-0.3, -0.34, 0.25)), lo, hi)", PROJ + (
            "bo = G.steps.bake._bake_objects(a)\nco = [o.matrix_world @ v.co for o in bo.values() for v in o.data.vertices]\n"
            "lo = [min(c[i] for c in co) for i in range(3)]\nhi = [max(c[i] for c in co) for i in range(3)]\n"))
        px, lo, hi = r
        p = (-0.3, -0.34, 0.25)
        for i in range(3):
            self.assertAlmostEqual(px[i], (p[i] - lo[i]) / (hi[i] - lo[i]), delta=0.01, msg=(i, px, lo, hi))

    def test_hard_edges_filled_by_averaged_rays(self):  # the canister's cap: straight rays missed its rounded rim
        # a box low with hard edges, its high with 1 cm round edges
        r = self.val("(straight, filled, up)", G + (
            "import bpy, bmesh, importlib, types, numpy as np\nB = importlib.import_module(G.__name__ + '.bakers')\n"
            "sc = bpy.context.scene\nsc.render.engine = 'CYCLES'\nsc.cycles.samples = 1\nsc.cycles.device = 'CPU'\n"
            "def cube(name):\n"
            "    bm = bmesh.new()\n    bm.loops.layers.uv.new('UVMap')\n"
            "    bmesh.ops.create_cube(bm, size=0.2, calc_uvs=True)\n"
            "    me = bpy.data.meshes.new(name)\n    bm.to_mesh(me)\n    bm.free()\n"
            "    o = bpy.data.objects.new(name, me)\n    sc.collection.objects.link(o)\n    return o\n"
            "low, src = cube('vb_fill_low'), cube('vb_fill_src')\n"
            "bv = src.modifiers.new('b', 'BEVEL')\nbv.width, bv.segments = 0.01, 4\n"
            "dg = bpy.context.evaluated_depsgraph_get()\n"
            "high = bpy.data.objects.new('vb_fill_high', bpy.data.meshes.new_from_object(src.evaluated_get(dg)))\n"
            "sc.collection.objects.link(high)\nbpy.data.objects.remove(src)\n"
            "S = (128, 128)\ncov = G.raster.coverage(low.data, S, 'UVMap')\n"
            "ext = G.bakemaps.auto_cage(low, [high])\n"
            "B.isolate([low, high])\n"
            "got = B.bake_pair(low, [high], S, 'EMIT', high_build=B._constant(B.WHITE), extrusion=ext)[..., 0] > 0.5\n"
            "job = types.SimpleNamespace(objects={o.name: o for o in (low, high)}, out='vb_fill')\n"
            "u = {'map': 'normal', 'params': {'highs': [high.name], 'extrusion': ext}}\n"
            "img, hit = B._pair(job, u, [low], S, cov)\n"
            "fill = cov & ~got & (hit > 0.5)\n"
            "straight = round(float((cov & ~got).sum() / cov.sum()), 3)\n"
            "filled = round(float((cov & ~(hit > 0.5)).sum() / cov.sum()), 4)\n"
            "up = round(float(img[fill][:, 2].min()), 2) if fill.any() else None\n"
            "B._forget()\nfor o in (low, high):\n    bpy.data.objects.remove(o)\n"))
        straight, filled, up = r
        self.assertGreater(straight, 0.003, r)  # straight rays alone miss along the round edges (0.4%)
        self.assertEqual(filled, 0.0, r)  # the averaged rays fill them
        self.assertGreater(up, 0.5, r)  # with normals that face out of the surface (tangent z > 0)

    def test_back_face_hits_take_the_low_normal(self):  # the rope knot: in its tight inner corners the cage reached
        # into the next turn's strands, and the rays met their back faces (normals into the surface, black in shading)
        r = self.val("out", G + (
            "import bpy, bmesh, importlib, types, numpy as np\nB = importlib.import_module(G.__name__ + '.bakers')\n"
            "sc = bpy.context.scene\nsc.render.engine = 'CYCLES'\nsc.cycles.samples = 1\nsc.cycles.device = 'CPU'\n"
            "bm = bmesh.new()\nbm.loops.layers.uv.new('UVMap')\n"
            "bmesh.ops.create_grid(bm, x_segments=1, y_segments=1, size=0.1, calc_uvs=True)\n"
            "me = bpy.data.meshes.new('vb_back_low')\nbm.to_mesh(me)\nbm.free()\n"
            "low = bpy.data.objects.new('vb_back_low', me)\nsc.collection.objects.link(low)\n"
            "bm = bmesh.new()\nbmesh.ops.create_cube(bm, size=1.0)\n"  # a slab over half the low, from 2 mm under it
            "bmesh.ops.scale(bm, vec=(0.1, 0.3, 0.032), verts=bm.verts)\n"  # to 3 cm over it: the cage starts inside
            "bmesh.ops.translate(bm, vec=(-0.05, 0.0, 0.014), verts=bm.verts)\n"
            "me = bpy.data.meshes.new('vb_back_high')\nbm.to_mesh(me)\nbm.free()\n"
            "high = bpy.data.objects.new('vb_back_high', me)\nsc.collection.objects.link(high)\n"
            "S = (64, 64)\ncov = G.raster.coverage(low.data, S, 'UVMap')\next = 0.01\n"
            "B.isolate([low, high])\n"
            "raw = B.bake_pair(low, [high], S, 'NORMAL', extrusion=ext, normal_space='TANGENT')[..., :3]\n"
            "job = types.SimpleNamespace(objects={o.name: o for o in (low, high)}, out='vb_back')\n"
            "u = {'map': 'normal', 'params': {'highs': [high.name], 'extrusion': ext}}\n"
            "img, hit = B._pair(job, u, [low], S, cov)\n"
            "h = cov & (hit > 0.5)\n"
            "out = (round(float(h.sum() / cov.sum()), 2), round(float(raw[h][:, 2].max()), 2),\n"
            "       round(float(img[h][:, 2].min()), 2), round(float(np.abs(img[h][:, :2] - 0.5).max()), 2))\n"
            "B._forget()\nfor o in (low, high):\n    bpy.data.objects.remove(o)\n"))
        share, raw_up, up, tilt = r
        self.assertGreater(share, 0.3, r)  # the slab's half of the low found it
        self.assertLess(raw_up, 0.5, r)  # Blender's own bake: the slab's bottom, seen from inside (tangent z < 0)
        self.assertEqual((up, tilt), (1.0, 0.0), r)  # now the low's own normal there

    def test_fill_bakes_only_around_the_misses(self):
        r = self.val("(len(me.polygons), int(keep.sum()), sorted(np.nonzero(keep)[0].tolist()) == near)", G + (
            "import bpy, bmesh, importlib, numpy as np\nB = importlib.import_module(G.__name__ + '.bakers')\n"
            "bm = bmesh.new()\nbm.loops.layers.uv.new('UVMap')\n"
            "bmesh.ops.create_grid(bm, x_segments=4, y_segments=4, size=1.0, calc_uvs=True)\n"
            "me = bpy.data.meshes.new('vb_fill_grid')\nbm.to_mesh(me)\nbm.free()\n"
            "miss = np.zeros((128, 128), dtype=bool)\nmiss[2, 2] = True\n"
            "first = next(p for p in me.polygons if all(me.uv_layers[0].data[i].uv.length < 0.6 for i in p.loop_indices)"
            " and min(me.uv_layers[0].data[i].uv.length for i in p.loop_indices) < 1e-6)\n"
            "near = sorted(p.index for p in me.polygons if set(p.vertices) & set(first.vertices))\n"
            "keep = B._missed_faces(me, miss, (128, 128))\n"))
        n, k, same = r
        self.assertGreater(n, k, r)  # a part of the grid only
        self.assertTrue(same, r)  # the face under the missed pixel and every face sharing a vertex with it


ABOVE_BRACKET = (0.0, -0.3, 0.30)  # body front, 1 cm above the bracket


class HighlowAO(BlenderCase):
    def test_body_shadowed_by_bracket_high(self):
        r = self.val("(with_br, without_br, l2)", PROJ_SETUP + (
            f"a, l1 = proj()\nwith_br = sample('T_Crate_AO', 'Body', {ABOVE_BRACKET})[0]\n"
            "vb.clear()\na, l2 = proj(extra={'rigid_groups': {'body': ['Body'], 'lid': ['Lid'], 'br': ['Bracket']}, "
            "'merge': {'SM_Crate_Body': ['Body'], 'SM_Crate_Bracket': ['Bracket'], 'SM_Crate_Lid': ['Lid']}})\n"
            f"without_br = sample('T_Crate_AO', 'Body', {ABOVE_BRACKET})[0]\n"))
        self.assertTrue(r[2].startswith("bake Crate: 3 maps, 3 AO groups, "), r[2])
        self.assertGreaterEqual(r[1] - r[0], 0.05, r)

    def test_bracket_ao_from_high(self):
        r = self.val("(float(ao_[coverage('Bracket', ao_)][:, 0].std()), "
                     "sample('T_Crate_AO', 'Bracket', (-0.3, -0.303, 0.29))[0], "
                     "sample('T_Crate_AO', 'Bracket', (-0.3, -0.337, 0.29))[0])", PROJ + "ao_ = img('T_Crate_AO')\n")
        std, back, front = r
        self.assertGreater(std, 0.02, r)
        self.assertLess(back, front, r)

    def test_lid_open_keeps_body_ao(self):
        r = self.val("(h1 == h2, G.status.state(a, 'bake/ao/body'), rb)", PROJ + (
            "from mathutils import Matrix\nL = G.ledger.current()\nh1 = L.step(a.uid, 'bake/ao/body')['files']['t0.img']\n"
            "lid = bpy.data.objects['Lid']\nhinge = Matrix.Translation((0.0, 0.3, 0.5))\n"
            "lid.matrix_world = hinge @ Matrix.Rotation(-1.5708, 4, 'X') @ hinge.inverted() @ lid.matrix_world\n"
            "vb.freeze('#Crate')\nvb.unwrap('#Crate', res=[256, 256])\nrb = vb.bake('#Crate', budget_s=300)\n"
            "h2 = L.step(a.uid, 'bake/ao/body')['files']['t0.img']\n"))
        self.assertEqual(r[:2], (True, "done"), r)

    def test_high_change_restales_group(self):
        r = self.val("[G.status.state(a, k_) for k_ in ('bake/ao/body', 'bake/normal/' + uid_of('Bracket'), "
                     "'bake/ao/lid')]", PROJ + (
                         "bpy.data.objects['Bracket_high'].location.x += 0.001\nbpy.context.view_layer.update()\n"))
        self.assertEqual(r, ["stale", "stale", "done"])


GROW = (  # coverage grown by a few pixels (padding of neighbouring islands)
    "def grow(m, n=4):\n    g = m.copy()\n"
    "    for _ in range(n):\n"
    "        g[1:] |= g[:-1].copy(); g[:-1] |= g[1:].copy(); g[:, 1:] |= g[:, :-1].copy(); g[:, :-1] |= g[:, 1:].copy()\n"
    "    return g\n")
UDIM = BK + GROW + (
    "a = chain(kw={'unwrap': {'udim': True, 'res': [256, 256], 'texel': 600}})\n"
    "ntiles = G.ledger.current().step(a.uid, 'unwrap')['data']['uv']['main']['tiles']\n"
    "r = vb.bake('#Crate', maps=['ao', 'position'], budget_s=300)\n")


class TexsetsUdim(BlenderCase):
    def test_two_texsets_two_images(self):
        r = self.val("(r, int(lid_only.sum()), float(np.abs(m_ao[lid_only][:, 0] - 1.0).max()), "
                     "float(l_pos[coverage('Lid', l_pos)][:, :3].mean()))", BK + GROW + (
            "a = chain({'texsets': {'main': ['SM_Crate_Body'], 'lid': ['SM_Crate_Lid']}})\n"
            "r = vb.bake('#Crate', maps=['ao', 'position'], budget_s=300)\n"
            "m_ao, l_pos = img('T_Crate_AO'), img('T_Crate_lid_Position')\n"
            "lid_only = coverage('Lid', m_ao) & ~grow(coverage('Body', m_ao) | coverage('Bracket', m_ao))\n"))
        line, n, dev, pos = r
        self.assertTrue(line.startswith("bake Crate: 2 maps, "), line)
        self.assertGreater(n, 100, r)
        self.assertLessEqual(dev, 1 / 255, r)  # lid islands carry the fill value in the main texture set
        self.assertGreater(pos, 0.05, r)

    def test_udim_tiles_baked(self):
        r = self.val("(r, ntiles, sorted(G.ledger.current().step(a.uid, 'bake/ao')['files']), stray, filled)", UDIM + (
            "stray, filled = [], []\n"
            "for k in range(ntiles):\n"
            "    p_ = img(f'T_Crate_Position.{1001 + k}')\n    h_, w_ = p_.shape[:2]\n"
            "    cov = np.zeros((h_, w_), bool)\n"
            "    for o in G.steps.bake._bake_objects(a).values():\n"
            "        cov |= G.raster.coverage(o.data, (w_, h_), 'UVMap', tile=k)\n"
            "    on = p_[..., :3].sum(-1) > 0\n"
            "    stray.append(int((on & ~grow(cov)).sum()))\n    filled.append(int(on.sum()))\n"))
        line, ntiles, files, stray, filled = r
        self.assertGreaterEqual(ntiles, 2, line)  # texel 600 at 256 px: 3 tiles in this build
        self.assertEqual(files, [f"T_Crate_AO.{1001 + k}" for k in range(ntiles)])
        self.assertTrue(line.endswith(f", {ntiles} UDIM tiles"), line)
        self.assertEqual(stray, [0] * ntiles)
        self.assertTrue(all(f > 100 for f in filled), filled)

    def test_merge_udim_tiled_images(self):
        r = self.val("(m, G.status.state(a, 'merge'), ntiles, orm.source, [t_.number for t_ in orm.tiles], ao_r)",
                     UDIM + (
                         "m = vb.merge('#Crate')\norm = bpy.data.images['T_Crate_ORM']\nao_r = []\n"
                         "for k in range(ntiles):  # R of every ORM tile is the baked AO of that tile\n"
                         "    p_ = bpy.path.abspath(orm.filepath).replace('<UDIM>', str(1001 + k))\n"
                         "    ao_r.append(float(np.abs(G.raster.load(p_)[..., 0] - img(f'T_Crate_AO.{1001 + k}')[..., 0])"
                         ".max()))\n"))
        m, state, ntiles, src, tiles, ao_r = r
        self.assertTrue(m.startswith("merge Crate: SM_"), m)
        self.assertEqual((state, src, tiles), ("done", "TILED", [1001 + k for k in range(ntiles)]))
        self.assertTrue(all(d <= 1 / 255 + 1e-6 for d in ao_r), ao_r)


def srgb(c):
    return c * 12.92 if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055


WOOD, STEEL = (0.45, 0.30, 0.18), (0.55, 0.56, 0.58)  # tests/fixtures/crate.py, linear base colours
GAME = BK + (
    "import os\na = chain({'part_workflows': {'Lid': 'bevelbake'}})\nrb = vb.bake('#Crate', budget_s=300)\n"
    "assert rb.startswith('bake Crate: 6 maps, '), rb\n"
    "def px(name):\n    return img(name)\n")


class GameMaterial(BlenderCase):
    def test_two_materials_on_one_part(self):  # final review: slot reassignment must keep the faces' material index
        r = self.val("(r, sample('T_Crate_ID', 'Body', (-0.5, 0.0, 0.25))[:3], "
                     "sample('T_Crate_ID', 'Body', (0.25, -0.3, 0.12))[:3], "
                     "sample('T_Crate_BaseColor_Baked', 'Body', (-0.5, 0.0, 0.25))[:3], "
                     "sample('T_Crate_BaseColor_Baked', 'Body', (0.25, -0.3, 0.12))[:3])", BK + (
            "build_crate()\nbody = bpy.data.objects['Body']\npaint = bpy.data.materials.new('Paint')\n"
            "paint.use_nodes = True\n"
            "paint.node_tree.nodes['Principled BSDF'].inputs['Base Color'].default_value = (0.1, 0.2, 0.7, 1.0)\n"
            "body.data.materials.append(paint)\n"
            "for p_ in body.data.polygons:\n"
            "    if p_.normal.x < -0.9:\n        p_.material_index = len(body.data.materials) - 1\n"
            "vb.asset('#Crate')\n"
            "for s_ in ('plan', 'pivot', 'hardsurface', 'freeze'):\n    getattr(vb, s_)('#Crate')\n"
            "vb.unwrap('#Crate', res=[256, 256])\na = G.asset.resolve('#Crate')\n"
            "r = vb.bake('#Crate', maps=['id', 'basecolor'], budget_s=300)\n"))
        line, id_side, id_front, bc_side, bc_front = r
        self.assertTrue(line.startswith("bake Crate: 2 maps, "), line)
        self.assertGreater(max(abs(x - y) for x, y in zip(id_side, id_front)), 0.1, r)
        for x, y in zip(bc_side, (0.1, 0.2, 0.7)):
            self.assertAlmostEqual(x, srgb(y), delta=3 / 255, msg=r)
        for x, y in zip(bc_front, WOOD):
            self.assertAlmostEqual(x, srgb(y), delta=3 / 255, msg=r)

    def test_basecolor_baked_from_materials(self):
        r = self.val("[sample('T_Crate_BaseColor_Baked', 'Body', (0.25, -0.3, 0.12))[:3], "
                     "sample('T_Crate_BaseColor_Baked', 'Bracket', (0.0, -0.34, 0.25))[:3], "
                     "sample('T_Crate_Metallic', 'Bracket', (0.0, -0.34, 0.25))[0], "
                     "sample('T_Crate_Metallic', 'Body', (0.25, -0.3, 0.12))[0], "
                     "sample('T_Crate_Roughness', 'Body', (0.25, -0.3, 0.12))[0]]", BK + (
            "a = chain()\nr = vb.bake('#Crate', maps=['basecolor', 'metallic', 'roughness'], budget_s=300)\n"
            "assert r.startswith('bake Crate: 3 maps, '), r\n"))
        body, bracket, m_br, m_body, rough = r
        for got, want in ((body, WOOD), (bracket, STEEL)):
            for x, y in zip(got, want):
                self.assertAlmostEqual(x, srgb(y), delta=3 / 255, msg=r)
        self.assertGreater(m_br, 0.9, r)
        self.assertLess(m_body, 0.1, r)
        self.assertAlmostEqual(rough, 0.65, delta=2 / 255, msg=r)

    def test_merge_without_authored_maps(self):
        r = self.val("(m, normal_img, abs(float(px('T_Crate_ORM')[..., 0].mean()) - float(px('T_Crate_AO')[..., 0].mean())), "
                     "float(px('T_Crate_ORM')[..., 1].mean()))", GAME + (
            "m = vb.merge('#Crate')\nmat = bpy.data.materials['M_Crate_main']\n"
            "nm = [n for n in mat.node_tree.nodes if n.type == 'NORMAL_MAP']\n"
            "normal_img = nm[0].inputs['Color'].links[0].from_node.image.name if nm else None\n"))
        line, normal_img, ao_diff, g = r
        self.assertTrue(line.startswith("merge Crate: SM_"), line)
        self.assertEqual(normal_img, "T_Crate_Normal")
        self.assertLessEqual(ao_diff, 0.01, r)
        self.assertAlmostEqual(g, 0.5, delta=0.01, msg=r)

    def test_authored_overrides_baked(self):
        r = self.val("(m, same)", GAME + (
            "import tempfile\ntex = crate_textures(tempfile.mkdtemp(), res=256)\n"
            "uvh = G.ledger.current().step(a.uid, 'unwrap')['data']['uv']['main']['hash']\n"
            "h = G.texset.set_authored(a, 'main', 'Normal', tex['files']['Normal'], uvh)\n"
            "m = vb.merge('#Crate')\nim = bpy.data.images['T_Crate_Normal']\n"
            "same = os.path.normcase(os.path.abspath(bpy.path.abspath(im.filepath))) == "
            "os.path.normcase(os.path.abspath(G.ledger.current().store.path(h)))\n"))
        self.assertTrue(r[0].startswith("merge Crate: SM_"), r[0])
        self.assertTrue(r[1])

    def test_rebake_then_merge_not_edited(self):
        r = self.val("(m1, rb2, m2)", GAME + (
            "m1 = vb.merge('#Crate')\nvb.hardsurface('#Crate', radius=0.004)\nvb.freeze('#Crate')\n"
            "vb.unwrap('#Crate', res=[256, 256])\nrb2 = vb.bake('#Crate', budget_s=300)\nm2 = vb.merge('#Crate')\n"))
        self.assertTrue(r[0].startswith("merge Crate: SM_"), r[0])
        self.assertTrue(r[1].startswith("bake Crate: 6 maps, ") and "1/" in r[1], r[1])  # only the lid normal
        self.assertTrue(r[2].startswith("merge Crate: SM_"), r[2])  # a rebake makes merge stale, never 'edited'

    def test_export_baked_reimport_pass(self):
        r = self.val("(m, ue, gd)", GAME + (
            "import tempfile\nm = vb.merge('#Crate')\n"
            "ue = vb.export_game('#Crate', engine='unreal', out=tempfile.mkdtemp())\n"
            "gd = vb.export_game('#Crate', engine='godot', out=tempfile.mkdtemp())\n"))
        self.assertTrue(r[0].startswith("merge Crate: SM_"), r[0])
        self.assertTrue(r[1].endswith("reimport pass"), r[1])
        self.assertTrue(r[2].endswith("reimport pass"), r[2])


QB = (
    "def findings(prefix='bake.'):\n"
    "    return [(f.id, f.severity, f.fix) for f in G.checks.run(a)[0] if f.id.startswith(prefix)]\n"
    "def bfind(prefix='bake.'):\n    return sorted(f[0] for f in findings(prefix))\n"
    "def layout_clash(objs):\n"  # layout A, then the bracket's islands moved onto the body's first island
    "    crate_uvs(objs, 'A')\n"
    "    uvd = lambda o: o.data.uv_layers.active.data\n"
    "    body = next(o for o in objs if o.name.startswith('Body'))\n"
    "    br = next(o for o in objs if o.name.startswith('Bracket'))\n"
    "    bu = np.array([tuple(d.uv) for d in uvd(body)])\n    ru = np.array([tuple(d.uv) for d in uvd(br)])\n"
    "    ru += bu.min(axis=0) - ru.min(axis=0)\n    uvd(br).foreach_set('uv', ru.ravel())\n"
    "def layout_mirror(objs):\n"  # tests/test_game_checks.py: the body's -X face stacked mirrored onto +X
    "    crate_uvs(objs, 'A')\n"
    "    o = next(x for x in objs if x.name.startswith('Body'))\n    me = o.data\n"
    "    co = np.array([tuple(o.matrix_world @ v.co) for v in me.vertices])\n"
    "    lo, hi = co.min(axis=0), co.max(axis=0)\n    uv = me.uv_layers.active\n"
    "    for poly in me.polygons:\n"
    "        n = o.matrix_world.to_3x3() @ poly.normal\n"
    "        if int(np.argmax(np.abs(n))) != 0 or n[0] > 0:\n            continue\n"
    "        for li in poly.loop_indices:\n"
    "            s, t = _st('+X', co[me.loops[li].vertex_index], lo, hi)\n"
    "            uv.data[li].uv = _cell_uv(DIRS.index('+X'), s, t)\n")


class BakeChecks(BlenderCase):
    def test_miss_fires_with_island(self):
        r = self.val("(line, findings('bake.miss'), vb.qa('#Crate'))",
                     PROJ_SETUP + QB + "a, line = proj(extra={'cage': {'Bracket': 0.0001}})\n")
        ids_ = [f[0] for f in r[1]]
        self.assertTrue(ids_ and all(i.startswith("bake.miss:Bracket#") for i in ids_), r)
        self.assertIn("error", [f[1] for f in r[1]], r)
        self.assertTrue(all(f[2].startswith("cage=") and "or a closer high" in f[2] for f in r[1]), r)
        self.assertIn("bake.miss:Bracket#", r[2])

    def test_miss_hole_names_one_island(self):  # Review Focus 2: the misses land on the island under the hole
        r = self.val("(r2, findings('bake.miss'))", PROJ + QB + (
            "h = bpy.data.objects['Bracket_high']\nbm = bmesh.new()\nbm.from_mesh(h.data)\n"
            "gone = [f for f in bm.faces if abs(f.calc_center_median().x) < 0.02 and f.normal.y < -0.5]\n"
            "bmesh.ops.delete(bm, geom=gone, context='FACES_ONLY')\nbm.to_mesh(h.data)\nbm.free()\n"
            "vb.highpoly('#Crate')\nr2 = vb.bake('#Crate', budget_s=300)\n"))
        self.assertEqual(len(r[1]), 1, r)
        self.assertTrue(r[1][0][0].startswith("bake.miss:Bracket#"), r)

    def test_miss_silent_auto_cage(self):
        self.assertEqual(self.val("bfind()", PROJ + QB), [])

    def test_overlap_conflict_fires(self):
        r = self.val("(rb, bfind('bake.overlap'))", BK + QB + (
            "a = chain(kw={'unwrap': {'res': [256, 256], 'layout': layout_clash}})\nrb = vb.bake('#Crate', budget_s=300)\n"))
        self.assertTrue({"bake.overlap:ao", "bake.overlap:id"} & set(r[1]), r)

    def test_overlap_mirror_stack_silent(self):
        r = self.val("(rb, bfind('bake.overlap'))", BK + QB + (
            "a = chain(kw={'unwrap': {'res': [256, 256], 'layout': layout_mirror}})\nrb = vb.bake('#Crate', budget_s=300)\n"))
        self.assertTrue(r[0].startswith("bake Crate: 5 maps, "), r[0])  # midpoly: no normal units
        self.assertEqual(r[1], [])

    def test_cage_parity_off_origin(self):  # final review: float32 steps miscounted (and hung) far from the origin
        r = self.val("[G.bakemaps.outside_cage(*pair_at(loc)) for loc in LOCS]", BK + (
            "import bmesh\n"
            "def ico(name, rad, sub, loc):\n"
            "    me = bpy.data.meshes.new(name)\n    bm = bmesh.new()\n"
            "    bmesh.ops.create_icosphere(bm, subdivisions=sub, radius=rad)\n    bm.to_mesh(me)\n    bm.free()\n"
            "    o = bpy.data.objects.new(name, me)\n    bpy.context.scene.collection.objects.link(o)\n"
            "    o.location = loc\n    return o\n"
            "def pair_at(loc):\n"
            "    c_, h_, o_ = ico('cage', 1.0, 2, loc), ico('hi', 0.5, 4, loc), ico('out', 1.6, 5, loc)\n"
            "    bpy.context.view_layer.update()\n    return c_, [h_, o_]\n"
            "LOCS = [(0, 0, 0), (8, 8, 8), (3, 40, 1), (200, 0, 0)]\n"))  # the old loop hung at the last two
        self.assertEqual(r, [2562] * 4)  # every vertex of the outer sphere, none of the inner one

    def test_cage_param_too_small_warns(self):
        r = self.val("bfind('bake.cage')", PROJ_SETUP + QB + "a, line = proj(extra={'cage': {'Bracket': 0.001}})\n")
        self.assertEqual(r, ["bake.cage:Bracket"])

    def test_cage_counts_only_what_lies_outside(self):  # E6: the rope's strands reach 11 mm into its low, 3 mm out
        r = self.val("out", G + (
            "import bpy, bmesh, numpy as np\nsc = bpy.context.scene\n"
            "def box(name, size, extra=None):\n"
            "    bm_ = bmesh.new()\n    bmesh.ops.create_cube(bm_, size=size)\n"
            "    if extra:\n        bmesh.ops.create_cube(bm_, size=extra)\n"
            "    me_ = bpy.data.meshes.new(name)\n    bm_.to_mesh(me_)\n    bm_.free()\n"
            "    o_ = bpy.data.objects.new(name, me_)\n    sc.collection.objects.link(o_)\n    return o_\n"
            "low = box('vb_off_low', 0.2)\nhigh = box('vb_off_high', 0.21, extra=0.02)\n"  # 5 mm out, a core 9 cm in
            "bpy.context.view_layer.update()\n"
            "d = G.bakemaps.high_offsets(low, [high])\n"
            "out = (round(float(d.max()), 4), round(float(d.min()), 2), int((np.abs(d) > 0.01).sum()), "
            "int((d > 0.01).sum()))\n"
            "for o in (low, high):\n    bpy.data.objects.remove(o)\n"))
        out_max, in_min, unsigned, outside = r
        self.assertAlmostEqual(out_max, 0.0087, places=3, msg=r)  # the high's corners, 5 mm out on each axis
        self.assertAlmostEqual(in_min, -0.09, places=2, msg=r)    # the core's corners, 9 cm inside
        self.assertEqual((unsigned, outside), (8, 0), r)  # a 1 cm cage: the old count warned about the core

    def test_qa_clean_counts_bake_checks(self):
        r = self.val("(rb, vb.qa('#Crate'))", BK + "a = chain({'texel': 90})\nrb = vb.bake('#Crate', budget_s=300)\n")
        self.assertTrue(r[0].startswith("bake Crate: 5 maps, "), r[0])
        self.assertEqual(r[1], "qa Crate: clean (32 checks)")


MIXED = PROJ_SETUP + (  # spec 23: midpoly body, bevelbake lid, highlow bracket in one atlas, default maps
    "import re\n"
    "def mixed():\n"
    "    build_crate()\n    make_high()\n"
    "    vb.asset('#Crate', part_workflows={'Lid': 'bevelbake', 'Bracket': 'highlow'})\n    out = []\n"
    "    for s_ in ('plan', 'pivot', 'hardsurface', 'highpoly', 'lowpoly', 'freeze'):\n"
    "        out.append(getattr(vb, s_)('#Crate', **({'radius': 0.01} if s_ == 'hardsurface' else {})))\n"
    "    out.append(vb.unwrap('#Crate', res=[256, 256]))\n"
    "    out.append(vb.bake('#Crate', budget_s=300))\n"
    "    return G.asset.resolve('#Crate'), out\n"
    "def snap():\n"
    "    return {im.name: img(im.name).copy() for im in bpy.data.images if im.name.startswith('T_Crate_')}\n")


class Stage3a(BlenderCase):
    def test_mixed_ways_one_atlas(self):
        r = self.val("(out[-1], body_dev, lid_mid, lid_edge, groove, br_flat, lid_ao, pos, lo, hi, bfind())", MIXED + QB + (
            "a, out = mixed()\nn_ = img('T_Crate_Normal_Baked')\n"
            "body_dev = float(np.abs(n_[coverage('Body', n_)][:, :3] - (0.5, 0.5, 1.0)).max())\n"
            "lid_mid = sample('T_Crate_Normal_Baked', 'Lid', (0.0, 0.0, 0.56))[:3]\n"
            "lid_edge = dev(sample('T_Crate_Normal_Baked', 'Lid', (0.497, 0.0, 0.56)))\n"
            "groove = dev(sample('T_Crate_Normal_Baked', 'Bracket', (0.01, -0.34, 0.25)))\n"
            "br_flat = dev(sample('T_Crate_Normal_Baked', 'Bracket', (0.06, -0.34, 0.25)))\n"
            "lid_ao = sample('T_Crate_AO', 'Lid', (0.0, 0.0, 0.499))[0]\n"
            "pos = sample('T_Crate_Position', 'Bracket', (0.0, -0.34, 0.25))[:3]\n"
            "bo = G.steps.bake._bake_objects(a)\n"
            "co = [o.matrix_world @ v.co for o in bo.values() for v in o.data.vertices]\n"
            "lo = [min(c[i] for c in co) for i in range(3)]\nhi = [max(c[i] for c in co) for i in range(3)]\n"))
        line, body_dev, lid_mid, lid_edge, groove, br_flat, lid_ao, pos, lo, hi, bake_findings = r
        self.assertEqual(bake_findings, [])
        self.assertTrue(line.startswith("bake Crate: 6 maps, 2 AO groups, "), line)
        self.assertLessEqual(float(re.search(r"miss ([\d.]+)%", line).group(1)), 0.5, line)  # bake.miss threshold
        self.assertLessEqual(body_dev, 0.02, r)  # midpoly: flat, also next to the lid's and bracket's islands
        for x, y in zip(lid_mid, (0.5, 0.5, 1.0)):
            self.assertAlmostEqual(x, y, delta=0.02, msg=r)
        self.assertGreater(lid_edge, 0.1 if self.version >= (4, 3) else 0.09, r)  # bevelbake: rounded edge (4.2: 0.095)
        self.assertGreater(groove, 0.1, r)  # highlow: projected groove
        self.assertLessEqual(br_flat, 0.03, r)
        self.assertGreater(lid_ao, 0.8, r)  # own AO group: the body does not darken the lid's underside
        p = (0.0, -0.34, 0.25)
        for i in range(3):
            self.assertAlmostEqual(pos[i], (p[i] - lo[i]) / (hi[i] - lo[i]), delta=0.01, msg=(i, r))

    def test_determinism_bake(self):
        r = self.val("(o1[-1], o2[-1], sorted(s1), sorted(s2), diff)", MIXED + (
            "a, o1 = mixed()\ns1 = snap()\nvb.clear()\na, o2 = mixed()\ns2 = snap()\n"
            "diff = {n: (float(np.abs(s1[n] - s2[n]).max()), float(np.abs(s1[n] - s2[n]).mean()))\n"
            "        for n in s1 if n in s2 and s1[n].shape == s2[n].shape}\n"))
        l1, l2, n1, n2, diff = r
        strip = lambda s: re.sub(r", \d+(\.\d+)?s\b", "", s)  # noqa: E731
        self.assertEqual(strip(l1), strip(l2))
        self.assertEqual(n1, n2)
        self.assertEqual(sorted(diff), n1)
        for n, (mx, mean) in diff.items():
            if n in ("T_Crate_AO", "T_Crate_Thickness"):  # ray noise
                self.assertLessEqual(mean, 0.01, (n, mx, mean))
            else:
                self.assertLessEqual(mx, 2 / 255 + 1e-6, (n, mx, mean))

    def test_stage3a_output_budget(self):
        r = self.val("(out, st)", MIXED + "a, out = mixed()\nst = vb.status('#Crate')\n")
        out, st = r
        self.assertLessEqual(len(out[-1]), 160, out[-1])
        rows = [ln for ln in st.splitlines() if ln.lstrip().startswith("bake")]
        self.assertEqual(len(rows), 1, st)
        self.assertLessEqual(len(rows[0]), 160, rows[0])
        self.assertLessEqual(len("\n".join(out)) / 4, 400, out)


if __name__ == "__main__":
    unittest.main()
