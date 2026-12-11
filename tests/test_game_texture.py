"""Texturing (stage 4): python -m unittest tests.test_game_texture -v (needs VIBEBLEND_BLENDER)."""
import tempfile
import unittest

from tests._blender import G as G_, BlenderCase
from tests.test_game_bake import BK

MATS = "{'Body': 'painted_metal', 'Bracket': 'steel', 'Lid': 'wood'}"
TX = BK + (
    "def baked(maps=('normal', 'ao', 'curvature')):\n"
    "    a_ = chain()\n    r_ = vb.bake('#Crate', maps=list(maps), samples=16, budget_s=300)\n"
    "    assert r_.startswith('bake Crate: '), r_\n    return a_\n"
    "def rec():\n    return G.ledger.current().step(a.uid, 'texture') or {}\n"
    "def tex(**kw):\n    return vb.texture('#Crate', budget_s=300, **kw)\n")


class Texture(BlenderCase):
    def test_projected_needs_a_baked_colour(self):
        r = self.val("(t, rec().get('state'), 'T_Crate_BaseColor' in bpy.data.images)", TX + (
            "a = baked()\nt = tex(materials={'Body': {'preset': 'steel', 'texture': 'projected'}})\n"))
        self.assertIn("'projected' needs a baked colour", r[0])
        self.assertIn("'Body'", r[0])
        self.assertNotIn("texture 'Body'", r[0])                      # the step name is in the line once
        self.assertIn("maps incl. 'basecolor'", r[0])
        self.assertNotIn("'color'", r[0])                             # resolve_maps rejects it
        self.assertNotEqual(r[1], "done")
        self.assertFalse(r[2])

    def test_projected_passes_only_baked_rough_metal_through(self):  # the record says textured, the bake lacks the maps
        r = self.val("(flags, t[:20])", TX + (
            "a = baked(maps=('basecolor', 'normal'))\n"
            "seen = []\norig, rec0 = G.worker.submit, G.intake.record\n"
            "def spy(kind, payload, *rest):\n    seen.append(payload.get('textures') or {})\n    return orig(kind, payload, *rest)\n"
            "G.intake.record, G.worker.submit = lambda a_: {'textured': ['roughness', 'metallic']}, spy\n"
            "try:\n    t = tex(materials={'Body': {'preset': 'steel', 'texture': 'projected'}})\n"
            "finally:\n    G.intake.record, G.worker.submit = rec0, orig\n"
            "flags = [(v.get('rough'), v.get('metal')) for s_ in seen for v in s_.values()]\n"))
        self.assertEqual(r[0], [(False, False)], r)

    def test_texture_writes_set(self):
        r = self.val("(t, sorted(rec()['data']['sets']['main']), m, lid, br, orm_b, orm_r, st)", TX + (
            f"a = baked()\nt = tex(materials={MATS})\nm = vb.merge('#Crate')\n"
            "lid = sample('T_Crate_BaseColor', 'Lid', (0.1, 0.05, 0.56))[:3]\n"
            "br = sample('T_Crate_BaseColor', 'Bracket', (0.0, -0.34, 0.25))[:3]\n"
            "orm_b = sample('T_Crate_ORM', 'Bracket', (0.0, -0.34, 0.25))[2]\n"
            "orm_r = abs(float(img('T_Crate_ORM')[..., 0].mean()) - float(img('T_Crate_AO')[..., 0].mean()))\n"
            "st = vb.status('#Crate')\n"))
        line, files, merge, lid, br, orm_b, ao_diff, st = r
        self.assertTrue(line.startswith("texture Crate: 1 set at 256x256, 3 materials"), line)
        self.assertIn(", PBR valid", line)  # spec: the step checks its maps (verify)
        self.assertLessEqual(len(line), 200, line)
        self.assertEqual(files, ["BaseColor", "Metallic", "Normal", "Roughness"])
        self.assertTrue(merge.startswith("merge Crate: SM_"), merge)
        self.assertTrue(lid[0] > lid[1] > lid[2], r)              # wood: brown (sRGB)
        self.assertLess(max(br) - min(br), 0.06, r)                # steel: grey
        self.assertGreater(br[0], 0.6, r)                          # bright metal
        self.assertGreater(orm_b, 0.9, r)                          # metallic
        self.assertLessEqual(ao_diff, 0.01, r)                     # R stays the baked AO
        self.assertIn("texture done", st)

    def test_rollback_undoes_the_texture_run(self):  # spec 14: the texture run goes back with its parameters
        r = self.val("(rb, f1 == f3, f1 != f2, again)", TX + (
            f"a = baked()\ntex(materials={MATS})\nf1 = dict(rec()['files'])\n"
            "tex(materials={'Body': 'steel', 'Bracket': 'steel', 'Lid': 'steel'})\nf2 = dict(rec()['files'])\n"
            "rb = vb.rollback('#Crate')\nf3 = dict(rec()['files'])\nagain = tex()\n"))
        self.assertEqual(r, ("rollback Crate: undid texture", True, True, "texture Crate: unchanged"))

    def test_emissive_and_height(self):
        r = self.val("(t, files, scales, links, strength, hm, lid, br, hmean, t2, gone)", TX + (
            "a = baked()\n"
            "glow = {'preset': 'plastic', 'emission': (1.0, 0.5, 0.0), 'emission_strength': 3.0}\n"
            "t = tex(materials={'Body': 'painted_metal', 'Bracket': 'steel', 'Lid': glow}, height=True)\n"
            "files, scales = sorted(rec()['data']['sets']['main']), rec()['data']['scales']\n"
            "m = vb.merge('#Crate')\nassert m.startswith('merge Crate: SM_'), m\n"
            "mat = bpy.data.materials['M_Crate_main']\n"
            "b = next(n for n in mat.node_tree.nodes if n.type == 'BSDF_PRINCIPLED')\n"
            "links = [l.from_node.label for l in b.inputs['Emission Color'].links]\n"
            "strength = round(b.inputs['Emission Strength'].default_value, 3)\nhm = mat.get('vb_height_m')\n"
            "lid = sample('T_Crate_Emissive', 'Lid', (0.1, 0.05, 0.56))[:3]\n"
            "br = sample('T_Crate_Emissive', 'Bracket', (0.0, -0.34, 0.25))[:3]\n"
            "hmean = float(img('T_Crate_Height')[..., 0].mean())\n"
            "t2 = tex(materials={'Body': 'painted_metal', 'Bracket': 'steel', 'Lid': 'plastic'}, height=False)\n"
            "vb.merge('#Crate')\n"
            "b2 = next(n for n in bpy.data.materials['M_Crate_main'].node_tree.nodes if n.type == 'BSDF_PRINCIPLED')\n"
            "gone = ('T_Crate_Emissive' in bpy.data.images, 'T_Crate_Height' in bpy.data.images, "
            "[l.from_node.label for l in b2.inputs['Emission Color'].links])\n"))
        line, files, scales, links, strength, hm, lid, br, hmean, t2, gone = r
        self.assertIn(", emissive, height +-", line)
        self.assertEqual(files, ["BaseColor", "Emissive", "Height", "Metallic", "Normal", "Roughness"])
        self.assertEqual(links, ["Emissive"])
        self.assertEqual(strength, round(scales["main"]["emission"], 3))
        self.assertTrue(2.0 < strength <= 3.0, scales)                  # 3 where nothing covers the glow
        self.assertTrue(lid[0] > 0.5 and lid[0] > lid[1] > lid[2], lid)  # orange (sRGB)
        self.assertEqual(max(br), 0.0, br)                               # steel does not glow
        self.assertAlmostEqual(hm, scales["main"]["height_m"])
        self.assertTrue(1e-5 < hm < 0.002, hm)                           # detail height only: no high
        self.assertAlmostEqual(hmean, 0.5, delta=0.1)
        self.assertNotIn("emissive", t2)
        self.assertEqual(gone, (False, False, []))                       # the earlier run's maps leave

    def test_polyhaven_base_layer(self):  # spec 11: Poly Haven textures as base layers (the fetch is faked)
        r = self.val("(t, lid, calls, bad, rec_after_bad)", TX + (
            "import importlib, os, tempfile\n"
            "A = importlib.import_module(P.__name__ + '.assets')\n"
            "d_ = tempfile.mkdtemp()\n"
            "c_ = np.zeros((64, 64, 3), np.float32)\nc_[..., 2] = 0.6\n"
            "files_ = {'color': G.raster.save(os.path.join(d_, 'c.png'), c_, srgb=True),\n"
            "          'rough': G.raster.save(os.path.join(d_, 'r.png'), np.full((64, 64), 0.8, np.float32)),\n"
            "          'normal': G.raster.save(os.path.join(d_, 'n.png'), np.full((64, 64, 3), 0.5, np.float32))}\n"
            "calls = []\n"
            "def fake_files(aid, res, displacement=False):\n"
            "    calls.append((aid, res))\n"
            "    if aid == 'nope':\n        raise ValueError('no such texture')\n"
            "    return aid, dict(files_)\n"
            "saved_ = (A._resolve, A.tile_size_m, A.texture_files)\n"
            "A._resolve, A.tile_size_m, A.texture_files = (lambda q, t: q), (lambda aid: (0.5, 0.5)), fake_files\n"
            "try:\n"
            "    a = baked()\n"
            "    plain = {'wear': 0.0, 'dirt': 0.0, 'scratches': 0.0, 'edge_dirt': 0.0, 'piece_var': 0.0}\n"
            "    t = tex(materials={'Body': 'painted_metal', 'Bracket': 'steel',\n"
            "                       'Lid': dict(plain, preset='wood', texture='blue_planks')})\n"
            "    vb.merge('#Crate')\n"
            "    lid = sample('T_Crate_BaseColor', 'Lid', (0.1, 0.05, 0.56))[:3]\n"
            "    done = rec().get('job_done')\n"
            "    bad = tex(materials={'Lid': {'preset': 'wood', 'texture': 'nope'}})\n"
            "    rec_after_bad = rec().get('job_done') == done\n"
            "finally:\n"
            "    A._resolve, A.tile_size_m, A.texture_files = saved_\n"))
        t, lid, calls, bad, unchanged = r
        self.assertTrue(t.startswith("texture Crate: 1 set"), t)
        self.assertTrue(lid[2] > 0.6 and lid[0] < 0.1 and lid[1] < 0.1, lid)  # the texture's blue, not wood brown
        self.assertEqual(calls[0], ("blue_planks", "1k"))                      # 2048 px/m reach the density
        self.assertEqual(bad, "texture Crate: texture 'nope': no such texture")
        self.assertTrue(unchanged, r)                                          # nothing ran, nothing saved

    def test_cached_deterministic_incremental(self):
        r = self.val("(t1, t2, j1 == j2, d1 == d3, t4, j4 != j1, s_merge)", TX + (
            f"a = baked()\nt1 = tex(materials={MATS})\nj1, d1 = rec()['job_done'], rec()['output_digest']\n"
            "vb.merge('#Crate')\nt2 = tex()\nj2 = rec()['job_done']\n"
            "tex(force=True)\nd3 = rec()['output_digest']\n"
            "t4 = tex(materials={'Body': 'painted_metal', 'Bracket': 'steel', 'Lid': 'plastic'})\n"
            "j4 = rec()['job_done']\ns_merge = G.status.state(a, 'merge')\n"))
        t1, t2, same_job, same_digest, t4, new_job, s_merge = r
        self.assertTrue(t1.startswith("texture Crate: 1 set"), t1)
        self.assertEqual(t2, "texture Crate: unchanged")           # materials were saved with the asset
        self.assertTrue(same_job, r)
        self.assertTrue(same_digest, r)                            # same inputs, same pixels
        self.assertTrue(t4.startswith("texture Crate: 1 set"), t4)
        self.assertTrue(new_job, r)
        self.assertEqual(s_merge, "stale")

    def test_no_materials_keeps_baked(self):
        r = self.val("(t, m, 'texture done · no materials' in st, 'T_Crate_BaseColor' in bpy.data.images, same)", TX + (
            "a = baked()\nt = tex()\nm = vb.merge('#Crate')\nst = vb.status('#Crate')\n"
            "same = float(np.abs(img('T_Crate_ORM')[..., 0] - img('T_Crate_AO')[..., 0]).max()) < 0.01\n"))
        t, m, listed, base, same = r
        self.assertEqual(t, "texture Crate: no materials")
        self.assertTrue(m.startswith("merge Crate: SM_"), m)
        self.assertTrue(listed, r)
        self.assertFalse(base, r)                                  # no basecolor bake, no texture: none, as before
        self.assertTrue(same, r)

    def test_unknown_preset_or_name_suggests(self):
        r = self.val("(t1, t2, rec())", TX + (
            "build_crate()\nvb.asset('#Crate')\na = G.asset.resolve('#Crate')\n"
            "t1 = tex(materials={'Lid': 'wod'})\nt2 = tex(materials={'Wod': 'wood'})\n"))
        t1, t2, record = r
        self.assertIn("'wood'", t1)
        self.assertIn("'Wood'", t2)
        self.assertEqual(record, {})                               # nothing ran, nothing saved

    def test_own_layer_paints_by_mask(self):
        r = self.val("(t, bad, lid, body)", TX + (
            "a = baked()\n"
            "bad = tex(materials={'Wood': {'preset': 'wood', 'layers': [{'mask': 'upp > 0.5', 'color': (0, 0, 0)}]}})\n"
            "t = tex(materials={'Wood': {'preset': 'wood', 'layers': [{'mask': 'z > 0.45', 'color': (0.8, 0.6, 0.0),"
            " 'roughness': 0.3}]}, 'Steel': 'steel'})\nvb.merge('#Crate')\n"
            "lid = sample('T_Crate_BaseColor', 'Lid', (0.1, 0.05, 0.56))[:3]\n"
            "body = sample('T_Crate_BaseColor', 'Body', (0.35, -0.3, 0.12))[:3]\n"))
        t, bad, lid, body = r
        self.assertTrue(t.startswith("texture Crate: 1 set"), t)
        self.assertIn("mask 'upp > 0.5': unknown name 'upp'; did you mean 'up'?", bad)
        # the layer's colour, sRGB-encoded, on the lid only: world z (the lid's own z stays within +-0.03, the
        # worker once read it so, as an appended object has no evaluated matrix_world)
        for x, y in zip(lid, (0.906, 0.797, 0.0)):
            self.assertAlmostEqual(x, y, delta=0.02, msg=r)
        self.assertTrue(body[0] > body[1] > body[2] and body[0] < 0.75, r)  # wood below

    def test_missing_curvature_and_unmapped_named(self):
        r = self.val("(t, br, metal)", TX + (
            "a = baked(('normal', 'ao'))\nt = tex(materials={'Wood': 'wood'})\nvb.merge('#Crate')\n"
            "br = sample('T_Crate_BaseColor', 'Bracket', (0.0, -0.34, 0.25))[:3]\n"
            "metal = sample('T_Crate_ORM', 'Bracket', (0.0, -0.34, 0.25))[2]\n"))
        t, br, metal = r
        self.assertIn("missing bakes: curvature;", t + ";")
        self.assertIn("unmapped: Steel (own values kept)", t)
        self.assertLess(max(br) - min(br), 0.03, r)               # the Steel material's own colour
        self.assertGreater(metal, 0.95, r)                         # and metallic


PT = TX + (
    "import os, tempfile\n"
    "def layout_A(objs):\n    crate_uvs(objs, 'A')\n"
    "def layout_B(objs):\n    crate_uvs(objs, 'B')\n"
    "def painted(layout='A'):\n"
    "    a_ = chain(kw={'unwrap': {'layout': layout_A if layout == 'A' else layout_B, 'res': [512, 512]}})\n"
    "    r_ = vb.bake('#Crate', maps=['ao'], samples=8, budget_s=300)\n    assert r_.startswith('bake Crate: '), r_\n"
    "    t_ = crate_textures(tempfile.mkdtemp(), layout=layout)\n"
    "    p_ = vb.paint('#Crate', t_['files']['paint_logo'])\n    assert 'bound to the current UV layout' in p_, p_\n"
    "    return a_, t_\n"
    "def layer_img(name):\n"
    "    l_ = next(l for l in G.paint.layers(a, 'main') if l.name == name)\n"
    "    return G.raster.load(G.ledger.current().store.path(l_.file))\n"
    "uvh = lambda: G.ledger.current().step(a.uid, 'unwrap')['data']['uv']['main']['hash']\n"
    "bake_uv = lambda: G.facets.uv_layout(bpy.data.objects['Body_bake'].data)\n"
    "def frame_at(o, point):\n"  # world tangent (dP/du) and bitangent (dP/dv) of the triangle under point
    "    me = o.data\n    me.calc_loop_triangles()\n    verts = [o.matrix_world @ v.co for v in me.vertices]\n"
    "    tree = BVHTree.FromPolygons(verts, [tuple(t.vertices) for t in me.loop_triangles])\n"
    "    _l, _n, i, _d = tree.find_nearest(Vector(point))\n    t = me.loop_triangles[i]\n"
    "    P = np.array([verts[v] for v in t.vertices])\n"
    "    U = np.array([me.uv_layers['UVMap'].data[l].uv for l in t.loops])\n"
    "    D = np.stack([P[1] - P[0], P[2] - P[0]], -1) @ np.linalg.inv(np.stack([U[1] - U[0], U[2] - U[0]], -1))\n"
    "    return D[:, 0] / np.linalg.norm(D[:, 0]), D[:, 1] / np.linalg.norm(D[:, 1]), np.array(t.normal)\n"
    "def world_of(tn, frame):\n"
    "    T, B, N = frame\n    v = tn[0] * T + tn[1] * B + tn[2] * N\n    return v / np.linalg.norm(v)\n")
BESIDE = (0.35, -0.3, 0.12)
PE = PT + (
    "a = chain(kw={'unwrap': {'layout': layout_A, 'res': [256, 256]}})\n"
    "r_ = vb.bake('#Crate', maps=['ao'], samples=8, budget_s=300)\nassert r_.startswith('bake Crate: '), r_\n"
    "t_ = vb.texture('#Crate', materials={'Wood': 'wood', 'Steel': 'steel'}, budget_s=300)\n"
    "m0 = vb.merge('#Crate')\nassert m0.startswith('merge Crate: SM_'), m0\n"
    "def paint_into(name, colour):\n"  # a 20 x 40 texel stroke, as Texture Paint leaves it: unsaved pixels
    "    im_ = bpy.data.images[name]\n    px_ = img(name)\n    px_[10:30, 20:60] = colour\n"
    "    im_.pixels.foreach_set(px_.ravel())\n    im_.update()\n    assert im_.is_dirty\n    return px_\n")


class Paint(BlenderCase):
    def test_paint_layer_on_top(self):
        r = self.val("(m, logo, beside)", PT + (
            "a, tA = painted()\nvb.texture('#Crate', materials={'Wood': 'wood', 'Steel': 'steel'}, budget_s=300)\n"
            "m = vb.merge('#Crate')\nlogo = sample('T_Crate_BaseColor', 'Body', LOGO['world'])[:3]\n"
            f"beside = sample('T_Crate_BaseColor', 'Body', {BESIDE!r})[:3]\n"))
        m, logo, beside = r
        self.assertTrue(m.startswith("merge Crate: SM_"), m)
        for x, y in zip(logo, (0.95, 0.95, 0.92)):
            self.assertAlmostEqual(x, y, delta=0.03, msg=r)
        self.assertTrue(beside[0] > beside[1] > beside[2] and beside[0] < 0.75, r)  # wood around the logo

    def test_painting_in_a_merged_map_becomes_a_layer(self):
        # spec 11: painting straight into a finished map is backed up and reported edited until adopted as a layer
        r = self.val("(ro, st, m1, nb, ad, st2, lays, err_c, err_n, keep, m2)", PE + (
            "ro = not os.stat(bpy.path.abspath(bpy.data.images['T_Crate_BaseColor'].filepath)).st_mode & 0o222\n"
            "want_c = paint_into('T_Crate_BaseColor', (0.9, 0.1, 0.1, 1.0))\n"
            "want_n = paint_into('T_Crate_Normal', (0.75, 0.5, 0.933, 1.0))\n"
            "st = vb.status('#Crate')\nm1 = vb.merge('#Crate')\nnb = sorted(G.paint.backups(a))\n"
            "ad = vb.paint('#Crate', adopt=True)\nst2 = G.status.state(a, 'merge')\n"
            "lays = [(l.name, l.map) for l in G.paint.layers(a, 'main')]\n"
            "err_c = float(np.abs(img('T_Crate_BaseColor')[..., :3] - want_c[..., :3]).max())\n"
            "nrm = lambda x: x[..., :3] * 2.0 - 1.0\n"
            "dots = (nrm(img('T_Crate_Normal')) * nrm(want_n)).sum(-1) / np.linalg.norm(nrm(want_n), axis=-1)"
            " / np.linalg.norm(nrm(img('T_Crate_Normal')), axis=-1)\n"
            "err_n = float(np.degrees(np.arccos(np.clip(dots.min(), -1.0, 1.0))))\n"
            "keep = G.paint.backups(a)\nm2 = vb.merge('#Crate')\n"))
        ro, st, m1, nb, ad, st2, lays, err_c, err_n, keep, m2 = r
        self.assertTrue(ro, "stored maps are read-only")
        self.assertIn("merge edited (SM_Crate_Body by hand: painted T_Crate_BaseColor, T_Crate_Normal)", st)
        self.assertIn("the painting in T_Crate_BaseColor, T_Crate_Normal is backed up, vb.paint('Crate', adopt=True) "
                      "keeps it as layers", m1)
        self.assertEqual(nb, ["T_Crate_BaseColor", "T_Crate_Normal"])
        self.assertTrue(ad.startswith("paint Crate: T_Crate_BaseColor -> layer T_Crate_BaseColor_edit1 (800 texels), "
                                      "T_Crate_Normal -> layer T_Crate_Normal_edit1 (800 texels)"), ad)
        self.assertIn("\nmerge Crate: SM_", ad)
        self.assertEqual(st2, "done")
        self.assertEqual(lays, [("T_Crate_BaseColor_edit1", "BaseColor"), ("T_Crate_Normal_edit1", "Normal")])
        self.assertLess(err_c, 0.6 / 255.0, r)      # the merge lays the layer over the same base: the painted map
        self.assertLess(err_n, 0.5, r)              # the inverse RNM gives the painted normals back
        self.assertEqual(keep, {})                  # backups dropped once adopted
        self.assertTrue(m2.endswith(": unchanged"), m2)

    def test_saved_over_map_becomes_a_whole_layer(self):
        # Image > Save into the content-addressed store (no read-only protection): the original leaves the store
        r = self.val("(st, ad, st2, cover, gone)", PE + (
            "im = bpy.data.images['T_Crate_BaseColor']\nh0 = G.ledger.current().step(a.uid, 'merge')['files'][im.name]\n"
            "p0 = bpy.path.abspath(im.filepath)\nos.chmod(p0, 0o644)\n"
            "paint_into(im.name, (0.1, 0.8, 0.1, 1.0))\nim.save()\n"
            "st = vb.status('#Crate')\nad = vb.paint('#Crate', adopt=True)\nst2 = G.status.state(a, 'merge')\n"
            "l = next(l for l in G.paint.layers(a, 'main') if l.name == 'T_Crate_BaseColor_edit1')\n"
            "cover = float(G.raster.load(G.ledger.current().store.path(l.file))[..., 3].mean())\n"
            "gone = G.ledger.current().store.path(h0) is None and G.facets.file(bpy.path.abspath(im.filepath)) == "
            "G.ledger.current().step(a.uid, 'merge')['files'][im.name]\n"))
        st, ad, st2, cover, gone = r
        self.assertIn("painted T_Crate_BaseColor)", st)
        self.assertIn("T_Crate_BaseColor: its stored original was saved over: the layer is the whole map", ad)
        self.assertIn("\nmerge Crate: SM_", ad)
        self.assertEqual(st2, "done")
        self.assertEqual(cover, 1.0)
        self.assertTrue(gone, "the saved-over original left the store; the image shows the new merge result")

    def test_resolution_change_is_conflict_until_transfer(self):
        # spec 11: the same layout at another resolution stops with a conflict; paint='transfer' resamples
        r = self.val("(u1, st, u2, [(l.name, G.paint.width(l.res), tuple(layer_img(l.name).shape[:2]))"
                     " for l in G.paint.layers(a, 'main')])", PT + (
            "a, tA = painted()\n"
            "u1 = vb.unwrap('#Crate', layout=layout_A, res=[1024, 1024])\nst = G.status.state(a, 'unwrap')\n"
            "u2 = vb.unwrap('#Crate', layout=layout_A, res=[1024, 1024], paint='transfer')\n"))
        u1, st, u2, lays = r
        self.assertTrue(u1.startswith("unwrap Crate: conflict: texset main: resolution 1024 under paint layers "
                                      "paint_logo (BaseColor, 512); keep the resolution, or paint='transfer' "
                                      "resamples the layers"), u1)
        self.assertEqual(st, "conflict")
        self.assertIn("paint moved: paint_logo resampled to 1024x1024", u2)
        self.assertEqual(lays, [("paint_logo", 1024, (1024, 1024))])

    def test_transfer_moves_logo(self):
        r = self.val("(u, [l.uv == uvh() for l in G.paint.layers(a, 'main')], iou, float(np.degrees(np.arccos("
                     "np.clip(wA @ wB, -1, 1)))), m, logo)", PT + (
            "a, tA = painted()\n"
            "alpha = G.raster.load(tA['files']['paint_logo'])[..., 3]\n"
            "tilt = np.radians(30.0)\nnl = np.zeros(alpha.shape + (4,), np.float32)\n"
            "nl[...] = (0.5 + 0.5 * np.sin(tilt), 0.5, 0.5 + 0.5 * np.cos(tilt), 0.0)\nnl[..., 3] = alpha\n"
            "npath = os.path.join(tempfile.mkdtemp(), 'dent.png')\nG.raster.save(npath, nl, bits=16)\n"
            "vb.paint('#Crate', npath, map='Normal')\n"
            "tn = np.array([np.sin(tilt), 0.0, np.cos(tilt)])\n"
            "wA = world_of(tn, frame_at(bpy.data.objects['Body_bake'], LOGO['world']))\n"
            "pts = [(x, -0.3, z) for x in np.linspace(0.17, 0.33, 17) for z in np.linspace(0.04, 0.2, 17)]\n"
            "def alphas(img_):\n"
            "    uvs_ = [uv_at(bpy.data.objects['Body_bake'], p_) for p_ in pts]\n"
            "    return np.array([img_[int(v_ * 512), int(u_ * 512), 3] > 0.5 for u_, v_ in uvs_])\n"
            "before = alphas(layer_img('paint_logo'))\n"
            "u = vb.unwrap('#Crate', layout=layout_B, res=[512, 512], paint='transfer')\n"
            "after = alphas(layer_img('paint_logo'))\n"
            "iou = float((before & after).sum() / max((before | after).sum(), 1)) if before.sum() > 20 else 0.0\n"
            "uB = uv_at(bpy.data.objects['Body_bake'], LOGO['world'])\nimg_n = layer_img('dent')\n"
            "px_ = img_n[int(uB[1] * 512), int(uB[0] * 512)]\n"
            "wB = world_of(px_[:3] * 2.0 - 1.0, frame_at(bpy.data.objects['Body_bake'], LOGO['world']))\n"
            "vb.bake('#Crate', maps=['ao'], samples=8, budget_s=300)\nm = vb.merge('#Crate')\n"
            "logo = sample('T_Crate_BaseColor', 'Body', LOGO['world'])[:3]\n"))
        u, bound, iou, angle, m, logo = r
        self.assertIn("paint moved: paint_logo, dent", u)
        self.assertEqual(bound, [True, True])
        self.assertGreater(iou, 0.9, r)             # the same surface points carry the logo
        self.assertLess(angle, 3.0, r)              # the painted dent keeps its direction in world space
        self.assertTrue(m.startswith("merge Crate: SM_"), m)
        for x, y in zip(logo, (0.95, 0.95, 0.92)):
            self.assertAlmostEqual(x, y, delta=0.03, msg=r)

    def test_transfer_topology_changed_conflict(self):
        r = self.val("(u, [l.uv == hA for l in G.paint.layers(a, 'main')], same_file, st)", PT + (
            "a, tA = painted()\nhA = uvh()\nf0 = [l.file for l in G.paint.layers(a, 'main')]\n"
            "vb.hardsurface('#Crate', width=0.008)\nvb.freeze('#Crate')\n"
            "u = vb.unwrap('#Crate', layout=layout_B, res=[512, 512], paint='transfer')\n"
            "same_file = [l.file for l in G.paint.layers(a, 'main')] == f0\nst = G.status.state(a, 'unwrap')\n"))
        u, bound, same_file, st = r
        self.assertTrue(u.startswith("unwrap Crate: conflict: paint transfer main: layer paint_logo (BaseColor): "
                                     "shape of "), u)
        self.assertIn("the layer stays on the old layout", u)
        self.assertEqual((bound, same_file, st), ([True], True, "conflict"))

    def test_rollback_restores_layers(self):
        r = self.val("(u, rb, back_uv, [l.uv == hA for l in G.paint.layers(a, 'main')], same_file, st, alive)", PT + (
            "a, tA = painted()\nhA, uvA = uvh(), bake_uv()\nf0 = [l.file for l in G.paint.layers(a, 'main')]\n"
            "u = vb.unwrap('#Crate', layout=layout_B, res=[512, 512], paint='transfer')\n"
            "rb = vb.rollback('#Crate')\nback_uv = bake_uv() == uvA\n"
            "same_file = [l.file for l in G.paint.layers(a, 'main')] == f0\n"
            "st = G.status.state(a, 'unwrap')\nalive = all(bpy.data.objects.get(n + '_bake') for n in ('Body', 'Lid', 'Bracket'))\n"))
        u, rb, back_uv, bound, same_file, st, alive = r
        self.assertIn("paint moved: paint_logo", u)
        self.assertEqual(rb, "rollback Crate: undid unwrap")
        self.assertEqual((back_uv, bound, same_file, st, alive), (True, [True], True, "done", True))


TC = TX + (
    "import os, tempfile\n"
    "TEX = ('pbr.albedo', 'pbr.metal', 'tex.normal', 'tex.seam')\n"
    "def tex_findings():\n"
    "    return sorted(f.id for f in G.checks.run(a)[0] if f.id.split(':')[0] in TEX)\n"
    "def seam_corr():\n"
    "    d_ = G.texchecks.data(G.checks.QaCtx(a))['main']\n    h_, w_ = d_['maps']['BaseColor'].shape[:2]\n"
    "    out = {}\n"
    "    for o_ in d_['objs']:\n"
    "        r_, sig_, ri_, _b = G.texchecks.breaks(G.texchecks.seams(o_, d_['maps'], w_, h_))\n"
    "        out[o_.name[:-5]] = (round(r_, 3), round(sig_ * 255, 1), round(ri_, 3))\n"
    "    return out\n")


# enough colour variation on every part for the seam check to judge (painted metal and steel are nearly flat)
# (color_var is the relative spread since texgen 5; steel stays at 0.1, more would leave the metal albedo range)
VARIED = ("{'Body': {'preset': 'painted_metal', 'color_var': 0.25}, 'Bracket': {'preset': 'steel', 'color_var': 0.1},"
          " 'Lid': 'wood'}")


class TexChecks(BlenderCase):
    def test_generated_clean_uv_noise_breaks_seams(self):
        r = self.val("(f0, f1, s1, f2, s2, view)", TC + (
            "a = baked()\nf0 = tex_findings()\n"  # no materials: the checks neither run nor wait
            f"t = tex(materials={VARIED})\nassert t.startswith('texture Crate: 1 set'), t\n"
            "f1 = tex_findings()\ns1 = seam_corr()\n"
            "t = tex(force=True, faults=['uv_noise'])\nassert t.startswith('texture Crate: 1 set'), t\n"
            "f2 = tex_findings()\ns2 = seam_corr()\n"
            "_i, m_, c_ = G.qaview.WAYS['tex.seam'](a, 'Lid')\nview = (bool(m_.any()), c_)\n"))
        f0, f1, s1, f2, s2, view = r
        self.assertEqual((f0, f1), ([], []), r)
        # Blender 4.2 finds the bracket too since its chamfers are 1.2 mm (before: 0.41 across its seams, 0.92 within)
        self.assertEqual(f2, ["tex.seam:Body", "tex.seam:Bracket", "tex.seam:Lid"], r)
        # 3D patterns run on across the seams. The lid's wood comes closest, and how close depends on its layout:
        # angle based (midpoly, every Blender since unwrap 4) 0.44 across and 0.59 within (4.2: 0.43, 0.57), with
        # the narrower chamfers before 0.41 and 0.53 (4.2); minimum stretch 0.36 and 0.38. A finding needs less than
        # SEAM_CORR across and SEAM_DROP below within
        self.assertGreater(min(c - ri for c, _v, ri in s1.values()), -0.2, r)
        self.assertLess(max(c for c, *_v in s2.values()), 0.3, r)     # UV-space patterns break there
        self.assertGreater(min(ri - c for c, _v, ri in s2.values()), 0.3, r)  # ... and run on within a side
        self.assertEqual(list(view), [True, "qa_view Lid: base colour, seams yellow, red = the pattern breaks there"])

    def test_compress_flags_noisy_orm_and_offers_high(self):
        r = self.val("(clean, noisy, after, cost, applied)", TC + (
            f"a = baked()\nt = tex(materials={MATS})\nassert t.startswith('texture Crate:'), t\nvb.merge('#Crate')\n"
            "ids = lambda: [(f.id, f.severity, tuple(f.action) if f.action else None) for f in G.checks.run(a)[0] if f.id.startswith('tex.compress')]\n"
            "clean = ids()\n"
            "img = bpy.data.images['T_Crate_ORM']\nimport numpy as np\n"
            "px = np.random.default_rng(0).random(len(img.pixels)).astype(np.float32)\npx[3::4] = 1.0\n"
            "img.pixels.foreach_set(px)\nnoisy = ids()\n"
            "act = [f.action for f in G.checks.run(a)[0] if f.id.startswith('tex.compress')][0]\n"
            "cost = G.checks.redo_cost(a, act)[0]\n"
            "G.converge._set_explicit(a, 'export', 'compress', True, G.converge.merge(G.converge.current(a, 'export', 'compress'), act.value))\n"
            "applied = ids()\n"
            "G.converge._set_explicit(a, 'export', 'compress', False, None)\n"
            "vb.asset('#Crate', compress={'ORM': 'high'})\nafter = ids()\n"))
        clean, noisy, after, cost, applied = r
        self.assertEqual(clean, [])
        self.assertEqual([(i, s) for i, s, _a in noisy], [("tex.compress:main", "warn")])
        self.assertEqual(tuple(noisy[0][2]), ("export", "compress", {"ORM": "high"}))
        self.assertEqual(after, [])                              # BC7 is not estimated
        self.assertEqual(cost, [])                               # export has not run here; "pivot" would list the whole pipeline
        self.assertNotIn("pivot", cost)
        self.assertEqual(applied, [])                            # the fix as an export step parameter is read back

    def test_patterns_finer_than_the_seam_gap_are_not_judged(self):
        r = self.val("out", G_ + (
            "import numpy as np\nrng = np.random.default_rng(3)\n"
            "t = np.linspace(0, 6, 8)\nwave = lambda ph: np.sin(t[None, :] + ph[:, None])\n"
            "ph = rng.uniform(0, 6, 40)\nL = np.full(40, 0.05)\n"
            "noise = lambda: rng.normal(0, 0.05, (40, 8))\n"
            "def judge(a, b, a2):\n"
            "    r_, s_, ri_, per_ = G.texchecks.breaks({'a': a, 'b': b, 'a2': a2, 'length': L})\n"
            "    return (r_ < G.texchecks.SEAM_CORR and r_ < ri_ - G.texchecks.SEAM_DROP, int(per_.sum()))\n"
            "out = [judge(noise(), noise(), noise()),\n"                      # finer than the gap: not judged
            "       judge(wave(ph), wave(ph + 3.0), wave(ph) * 0.9),\n"      # runs on in a side, breaks across
            "       judge(wave(ph), wave(ph) + noise(), wave(ph) + noise())]\n"))  # runs on across: fine
        self.assertEqual(r[0][0], False, r)
        self.assertEqual(r[1][0], True, r)
        self.assertGreater(r[1][1], 30, r)
        self.assertEqual(r[2], (False, 0), r)

    def test_wood_turns_its_fibres_at_end_faces(self):
        # a box of wood as one piece: its end faces take the second axis (texgen), the seams around them are no break
        r = self.val("(len(sm['length']), int(sm['turn'].any(1).sum()), none)", G_ + (
            "import bpy, bmesh, numpy as np\nU = G.steps.unwrap\nT = G.texchecks\n"
            "bm = bmesh.new()\nbmesh.ops.create_cube(bm, size=1.0)\n"
            "bmesh.ops.scale(bm, vec=(0.7, 0.39, 0.3), verts=bm.verts)\nbmesh.ops.triangulate(bm, faces=bm.faces[:])\n"
            "me = bpy.data.meshes.new('vb_wood_t')\nbm.to_mesh(me)\nbm.free()\nme.uv_layers.new(name='UVMap')\n"
            "o = bpy.data.objects.new('vb_wood_t', me)\nbpy.context.scene.collection.objects.link(o)\n"
            "U._seams(o, 30.0, 0.0)\nU._edit([o], U._unfold)\nme.calc_loop_triangles()\n"
            "maps = {k: np.full((64, 64, 4), 0.5, np.float32) for k in ('BaseColor', 'Normal')}\n"
            "maps['Normal'][..., 2] = 1.0\n"
            "_cu, _l, verts, _mi = T._tris(o)\n"
            "fib = T._fibre(o, verts, np.zeros(len(verts), np.int64), [{'grain': 1.0, 'grain_axis': 'auto'}])\n"
            "sm = T.seams(o, maps, 64, 64, fib)\n"
            "none = T._fibre(o, verts, np.zeros(len(verts), np.int64), [{'grain': 0.0}])\n"
            "bpy.data.objects.remove(o)\n"))
        self.assertEqual(r, (12, 8, None))  # 12 seam edges, the 8 around both end faces turn; no grain: nothing

    def test_normal_jumps_compare_distributions(self):
        # strand-like detail: the normal turns by a random 0-45 degrees over the sampling distance, across the seam
        # and within a side alike; a per-sample comparison flags about a third of it, the distributions show no break
        r = self.val("out", G_ + (
            "import numpy as np\nT = G.texchecks\nrng = np.random.default_rng(3)\n"
            "def sm(across, within):\n"
            "    return {'normal': across, 'normal_in': within, 'length': np.ones(len(across))}\n"
            "detail = lambda: rng.uniform(0.0, 45.0, (400, 8))\n"
            "broken = detail()\nbroken[:120] = rng.uniform(40.0, 90.0, (120, 8))\n"  # 30 % of the seams break
            "smooth = rng.uniform(0.0, 3.0, (400, 8))\n"
            "out = [round(T.normal_jumps(sm(detail(), detail())), 2), round(T.normal_jumps(sm(broken, detail())), 2),\n"
            "       round(T.normal_jumps(sm(rng.uniform(30.0, 60.0, (400, 8)), smooth)), 2),\n"
            "       round(float((T.jumps(sm(detail(), detail()))).mean()), 2)]\n"))
        self.assertLess(r[0], 0.05, r)                # rope strands: no break
        self.assertGreater(r[1], 0.25, r)             # a third of the seams broken on top of the detail
        self.assertLess(r[1], 0.4, r)
        self.assertEqual(r[2], 1.0, r)                # smooth surface, every seam turned
        self.assertGreater(r[3], 0.15, r)             # what the per-sample rule flagged on the detail alone

    def test_grip_points_from_handle_sockets(self):
        r = self.val("(auto, sock, named, hinge, bad)", TC + (
            "import importlib\nT = importlib.import_module(G.__name__ + '.steps.texture')\n"
            "build_crate()\nvb.asset('#Crate')\na = G.asset.resolve('#Crate')\n"
            "w_ = lambda n: [round(c, 4) for c in bpy.data.objects[n].matrix_world.translation]\n"
            "auto, sock = T.resolve(a, {'Wood': 'wood'})[0][0]['grip_points'], w_('SOCKET_Handle')\n"
            "named = T.resolve(a, {'Wood': {'preset': 'wood', 'grips': ['Hinge', (0, 0, 1)]}})[0][0]['grip_points']\n"
            "hinge = w_('Hinge')\n"
            "try:\n    T.resolve(a, {'Wood': {'preset': 'wood', 'grips': ['Nope']}})\n    bad = None\n"
            "except ValueError as e:\n    bad = str(e)\n"))
        auto, sock, named, hinge, bad = r
        self.assertEqual(auto, [sock])                   # SOCKET_Handle: hands hold the crate there
        self.assertEqual(named, [hinge, [0.0, 0.0, 1.0]])
        self.assertIn("grips: no object 'Nope'", bad)

    def test_preset_alone_over_own_colour_is_noted(self):
        r = self.val("notes", TC + (
            "import importlib\nT = importlib.import_module(G.__name__ + '.steps.texture')\n"
            "build_crate()\nvb.asset('#Crate')\na = G.asset.resolve('#Crate')\n"
            "m_ = bpy.data.objects['Lid'].material_slots[0].material\n"
            "next(n for n in m_.node_tree.nodes if n.type == 'BSDF_PRINCIPLED')"
            ".inputs['Base Color'].default_value = (0.03, 0.03, 0.03, 1.0)\n"
            "notes = [T.colour_notes(a, {m_.name: 'plastic'}),\n"
            "         T.colour_notes(a, {m_.name: {'preset': 'plastic', 'color': (0.03, 0.03, 0.03)}}),\n"
            "         T.colour_notes(a, {'Lid': 'plastic'})]\n"))  # by part name: no material colour to keep
        self.assertEqual(len(r[0]), 1, r)
        self.assertIn("plastic colour, own (0.03, 0.03, 0.03) needs 'color'", r[0][0])
        self.assertEqual(list(r[1:]), [[], []], r)

    def test_albedo_and_metal_out_of_range(self):
        r = self.val("f", TC + (
            "a = baked(('normal', 'ao'))\n"
            "t = tex(materials={'Body': 'painted_metal', 'Bracket': {'preset': 'steel', 'metallic': 0.5},"
            " 'Lid': {'preset': 'wood', 'color': (0.003, 0.003, 0.003), 'color_var': 0.0}})\n"
            "assert t.startswith('texture Crate: 1 set'), t\nf = (tex_findings(), t)\n"))
        r, line = r
        self.assertIn("pbr.albedo:Lid", r)
        self.assertIn("pbr.metal:Bracket", r)
        self.assertNotIn("pbr.albedo:Body", r)
        # verify; the half-metal bracket may also read as dark metal under its grime (pbr.albedo:Bracket)
        self.assertRegex(line, r", PBR warn: pbr\.(albedo:Lid|albedo:Bracket|metal:Bracket) .*\(\+\d+, vb\.qa\)", line)

    def test_flat_roughness(self):
        r = self.val("f", TC + (
            "a = baked(('normal', 'ao'))\n"
            "flat = {'preset': 'plastic', 'rough_var': 0.0, 'wear': 0.0, 'dirt': 0.0, 'scratches': 0.0, 'chip': 0.0}\n"
            "t = tex(materials={'Body': 'painted_metal', 'Bracket': 'steel', 'Lid': flat})\n"
            "assert t.startswith('texture Crate: 1 set'), t\n"
            "f = sorted(f.id for f in G.checks.run(a)[0] if f.id.startswith('pbr.rough'))\n"))
        self.assertEqual(r, ["pbr.rough:Lid"])

    def test_normal_into_surface_is_error(self):
        r = self.val("(f, sev)", TC + (
            f"a = baked(('normal', 'ao'))\nt = tex(materials={MATS})\n"
            "L = G.ledger.current()\nr_ = L.step(a.uid, 'texture')\n"
            "n_ = G.raster.load(L.store.path(r_['data']['sets']['main']['Normal']))\n"
            "n_[: n_.shape[0] // 4, :, 2] = 0.2\n"  # z = -0.6 on a quarter of the map
            "p_ = os.path.join(tempfile.mkdtemp(), 'n.png')\nG.raster.save(p_, n_, bits=16)\n"
            "r_['data']['sets']['main']['Normal'] = L.store.put_file(p_)\nL.save()\n"
            "fs = [x for x in G.checks.run(a)[0] if x.id.startswith('tex.normal:')]\n"
            "f = [x.id for x in fs]\nsev = [x.severity for x in fs]\n"))
        self.assertEqual(list(r), [["tex.normal:main"], ["error"]])

    def test_normal_length_counts_only_as_a_whole(self):  # calibration: JPEG shortens single normals, shaders
        r = self.val("res", TC + (  # renormalise; a whole map off unit length is sRGB-encoded
            f"a = baked(('normal', 'ao'))\nt = tex(materials={MATS})\n"
            "L = G.ledger.current()\nr_ = L.step(a.uid, 'texture')\n"
            "n0 = G.raster.load(L.store.path(r_['data']['sets']['main']['Normal']))\n"
            "def judged(n_):\n"
            "    p_ = os.path.join(tempfile.mkdtemp(), 'n.png')\n    G.raster.save(p_, n_, bits=16)\n"
            "    r_['data']['sets']['main']['Normal'] = L.store.put_file(p_)\n    L.save()\n"
            "    return [(x.id, x.text) for x in G.checks.run(a)[0] if x.id.startswith('tex.normal:')]\n"
            "short = n0.copy()\nv_ = short[::3, :, :3] * 2.0 - 1.0\n"  # a third of the rows 0.8 long
            "short[::3, :, :3] = (v_ * 0.8 + 1.0) / 2.0\n"
            "srgb = n0.copy()\nsrgb[..., :3] = G.raster.to_srgb(n0[..., :3])\n"
            "res = [judged(short), judged(srgb)]\n"))
        self.assertEqual(r[0], [])
        self.assertEqual([i for i, _t in r[1]], ["tex.normal:main"])
        self.assertIn("median length 1.", r[1][0][1])


UD = TX + (
    "import os, json\n"
    "def udim_baked():\n"
    "    a_ = chain(kw={'unwrap': {'udim': True, 'res': [256, 256], 'texel': 600}})\n"
    "    r_ = vb.bake('#Crate', maps=['normal', 'ao', 'curvature'], samples=16, budget_s=300)\n"
    "    assert r_.startswith('bake Crate: '), r_\n    return a_\n"
    "def tile_of(part):\n    return G.steps.bake._part_tile(bpy.data.objects[part + '_bake'])\n"
    "def sample_tile(name, part, point):\n"
    "    u, v = uv_at(bpy.data.objects[part + '_bake'], point)\n    k = int(u)\n"
    "    p_ = bpy.path.abspath(bpy.data.images[name].filepath).replace('<UDIM>', str(1001 + k))\n"
    "    a_ = G.raster.load(p_)\n    h, w = a_.shape[:2]\n"
    "    return k, [float(x) for x in a_[min(int(v * h), h - 1), min(int((u - k) * w), w - 1)]]\n")


class Udim(BlenderCase):
    def test_texture_merge_qa_export_unreal(self):
        r = self.val("(t, n, sets, m, img_, mat_img, lid, br, q, snap, e, exported, man_udim, v)", UD + (
            f"a = udim_baked()\nn = G.ledger.current().step(a.uid, 'unwrap')['data']['uv']['main']['tiles']\n"
            "far = max(('Body', 'Bracket', 'Lid'), key=tile_of)\n"
            "mats = {'Body': 'painted_metal', 'Bracket': 'steel', 'Lid': 'wood'}\n"
            "mats[far] = {'preset': 'plastic', 'color': (0.004, 0.004, 0.004)}  # too dark: pbr.albedo on tile > 0\n"
            "t = tex(materials=mats)\n"
            "sets = {k: len(v) for k, v in rec()['data']['sets']['main'].items()}\n"
            "m = vb.merge('#Crate')\n"
            "im = bpy.data.images['T_Crate_BaseColor']\n"
            "img_ = (im.source, [t_.number for t_ in im.tiles], im.colorspace_settings.name, "
            "bpy.data.images['T_Crate_ORM'].source, bpy.data.images['T_Crate_Normal'].source)\n"
            "mt = bpy.data.materials['M_Crate_main']\n"
            "mat_img = sorted(n_.image.name for n_ in mt.node_tree.nodes if n_.type == 'TEX_IMAGE')\n"
            "lid = (tile_of('Lid'), sample_tile('T_Crate_BaseColor', 'Lid', (0.1, 0.05, 0.56)), far)\n"
            "br = sample_tile('T_Crate_BaseColor', 'Bracket', (0.0, -0.34, 0.25))\n"
            "q = vb.qa('#Crate')\n"
            "L_ = G.ledger.current()\nsnap = G.finalize._images(L_, L_.asset(a.uid)['steps']).get('T_Crate_BaseColor')\n"
            "e = vb.export_game('#Crate', engine='unreal')\n"
            "out = G.steps.export.default_out(a, 'unreal')\n"
            "exported = sorted(f for f in os.listdir(out) if f.startswith('T_'))\n"
            "with open(os.path.join(out, 'manifest.json'), encoding='utf-8') as f_:\n"
            "    man_udim = next(iter(json.load(f_)['exports'].values())).get('udim')\n"
            "v = vb.engine_verify('#Crate', engine='unreal', fake='mirror', budget_s=900)\n"))
        t, n, sets, m, img_, mat_img, lid, br, q, snap, e, exported, man_udim, v = r
        self.assertGreaterEqual(n, 2, t)
        self.assertIn(f" x{n} UDIM tiles", t)
        self.assertEqual(sets, {"BaseColor": n, "Metallic": n, "Normal": n, "Roughness": n})
        self.assertTrue(m.startswith("merge Crate: SM_"), m)
        self.assertEqual(img_, ("TILED", [1001 + k for k in range(n)], "sRGB", "TILED", "TILED"))
        self.assertEqual(mat_img, ["T_Crate_BaseColor", "T_Crate_Normal", "T_Crate_ORM"])
        (lid_tile, (k, lid_px), far), (_kb, br_px) = lid, br
        self.assertEqual(k, lid_tile)
        if far != "Lid":
            self.assertTrue(lid_px[0] > lid_px[1] > lid_px[2], r)  # wood: brown, read from its own tile
        if far != "Bracket":
            self.assertLess(max(br_px[:3]) - min(br_px[:3]), 0.06, r)  # steel: grey
        self.assertIn("pbr.albedo", q)  # the dark part lies on a tile beyond 1001
        self.assertNotIn("tex.normal", q)
        self.assertEqual(len(snap[0]), n)  # atomic runs restore the tiles (a list of store hashes)
        self.assertIn("reimport pass", e)
        want = {f"T_Crate_{mp}.{1001 + k}.png" for mp in ("BaseColor", "Normal", "Normal_DX", "ORM") for k in range(n)}
        self.assertEqual(set(exported), want)
        self.assertEqual(man_udim, {"main": n})
        self.assertEqual(v, "engine_verify Crate: unreal meta pass, material pass, channels pass")  # worker: tiles

    def test_paint_on_a_udim_tile(self):  # a layer on the far part's tile; a new layout moves it with the triangles
        r = self.val("(p, bad, m, far, k, near, got, beside, u, lays, got2, beside2, n)", UD + (
            "import tempfile\na = udim_baked()\n"
            "n = G.ledger.current().step(a.uid, 'unwrap')['data']['uv']['main']['tiles']\n"
            "pts = {'Body': (0.35, -0.3, 0.12), 'Lid': (0.1, 0.05, 0.56), 'Bracket': (0.0, -0.34, 0.25)}\n"
            "far = max(pts, key=tile_of)\nk = tile_of(far)\nnear = min(pts, key=tile_of)\n"
            "mats = {'Body': 'painted_metal', 'Bracket': 'steel', 'Lid': 'wood'}\ntex(materials=mats)\n"
            "lay = np.zeros((256, 256, 4), np.float32)\nlay[...] = (1.0, 0.0, 0.0, 1.0)\n"
            "p_ = os.path.join(tempfile.mkdtemp(), 'red.png')\nG.raster.save(p_, lay)\n"
            "p = vb.paint('#Crate', p_, map='BaseColor', tile=1001 + k)\n"
            "bad = vb.paint('#Crate', p_, tile=1001 + n)\n"
            "m = vb.merge('#Crate')\n"
            "got = sample_tile('T_Crate_BaseColor', far, pts[far])\n"
            "beside = sample_tile('T_Crate_BaseColor', near, pts[near])\n"
            "u = vb.unwrap('#Crate', udim=True, res=[128, 128], texel=600, paint='transfer')\n"  # another layout
            "lays = sorted((l.tile, l.uv == G.ledger.current().step(a.uid, 'unwrap')['data']['uv']['main']['hash'])\n"
            "              for l in G.paint.layers(a, 'main'))\n"
            "vb.bake('#Crate', maps=['normal', 'ao', 'curvature'], samples=16, budget_s=300)\n"
            "tex(materials=mats)\nvb.merge('#Crate')\n"
            "got2 = sample_tile('T_Crate_BaseColor', far, pts[far])\n"
            "beside2 = sample_tile('T_Crate_BaseColor', near, pts[near])\n"))
        p, bad, m, far, k, near, got, beside, u, lays, got2, beside2, n = r
        self.assertGreater(k, 0, r)
        self.assertIn(f"on BaseColor (main, tile {1001 + k})", p)
        self.assertIn(f"tile must be 1001..{1000 + n}", bad)
        self.assertTrue(m.startswith("merge Crate: SM_"), m)
        self.assertEqual(got[0], k, r)
        self.assertGreater(got[1][0], 0.95, r)              # red on the far part's tile
        self.assertLess(got[1][1], 0.05, r)
        if beside[0] != k:
            self.assertGreater(beside[1][1], 0.05, r)       # the other tile is not painted
        self.assertIn("paint moved: red", u)
        self.assertTrue(lays and all(ok for _t, ok in lays), r)  # every (split) layer bound to the new layout
        self.assertGreater(got2[1][0], 0.95, r)             # the far part keeps its paint on its new tile
        self.assertLess(got2[1][1], 0.05, r)
        if beside2[0] not in {t for t, _ok in lays}:
            self.assertGreater(beside2[1][1], 0.05, r)

    def test_painting_in_a_udim_map_becomes_layers(self):
        # spec 11 with UDIM: strokes on any tile, unsaved (Python reads the first tile only) or saved over the tile's
        # copy, are backed up per tile and adopted as layers on their tiles
        r = self.val("(k, st, ad, st2, lays, err0, errk, rest, keep, m2, dirty)", UD + (
            "a = udim_baked()\n"
            "pts = {'Body': (0.35, -0.3, 0.12), 'Lid': (0.1, 0.05, 0.56), 'Bracket': (0.0, -0.34, 0.25)}\n"
            "k = tile_of(max(pts, key=tile_of))\n"
            "tex(materials={'Body': 'painted_metal', 'Bracket': 'steel', 'Lid': 'wood'})\n"
            "m0 = vb.merge('#Crate')\nassert m0.startswith('merge Crate: SM_'), m0\n"
            "im = bpy.data.images['T_Crate_BaseColor']\n"
            "tile = lambda j: bpy.path.abspath(bpy.data.images['T_Crate_BaseColor'].filepath).replace('<UDIM>', "
            "str(1001 + j))\n"
            "tk = G.raster.load(tile(k))\nwant_k = tk.copy()\nwant_k[40:60, 40:80] = (0.1, 0.8, 0.1, 1.0)\n"
            "G.raster.save(tile(k), want_k)\nim.reload()\n"  # Image > Save: the far tile's copy saved over
            "w, h = im.size\npx = np.empty(w * h * 4, np.float32)\nim.pixels.foreach_get(px)\n"
            "px = px.reshape(h, w, 4)\npx[10:30, 20:60] = (0.9, 0.1, 0.1, 1.0)\nim.pixels.foreach_set(px.ravel())\n"
            "im.update()\nassert im.is_dirty\n"  # unsaved strokes on tile 1001
            "st = vb.status('#Crate')\nad = vb.paint('#Crate', adopt=True)\nst2 = G.status.state(a, 'merge')\n"
            "lays = sorted((l.name, l.tile) for l in G.paint.layers(a, 'main'))\n"
            "err0 = float(np.abs(G.raster.load(tile(0))[..., :3] - px[..., :3]).max())\n"
            "now_k = G.raster.load(tile(k))\nerrk = float(np.abs(now_k[..., :3] - want_k[..., :3]).max())\n"
            "rest = float(np.abs(now_k[60:, :, :3] - tk[60:, :, :3]).max())\n"
            "keep = G.paint.backups(a)\nm2 = vb.merge('#Crate')\n"
            "dirty = bpy.data.images['T_Crate_BaseColor'].is_dirty\n"))
        k, st, ad, st2, lays, err0, errk, rest, keep, m2, dirty = r
        self.assertGreater(k, 0, r)
        self.assertIn("painted T_Crate_BaseColor)", st)
        self.assertTrue(ad.startswith("paint Crate: T_Crate_BaseColor -> layer T_Crate_BaseColor_edit1 (800 texels), "
                                      "T_Crate_BaseColor -> layer T_Crate_BaseColor_edit2 (800 texels)"), ad)
        self.assertIn("\nmerge Crate: SM_", ad)
        self.assertEqual(st2, "done")
        self.assertEqual(lays, [("T_Crate_BaseColor_edit1", 0), ("T_Crate_BaseColor_edit2", k)])
        self.assertLess(err0, 0.6 / 255.0, r)   # the merge lays each layer on its tile: the painted tiles again
        self.assertLess(errk, 0.6 / 255.0, r)
        self.assertLess(rest, 0.6 / 255.0, r)   # unpainted texels as before
        self.assertEqual(keep, {})
        self.assertTrue(m2.endswith(": unchanged"), m2)
        self.assertFalse(dirty)


TR = TX + (
    "def glass_lid(mats, sets=True, authored_alpha=None):\n"
    "    a_ = chain({'texsets': {'main': ['SM_Crate_Body'], 'lid': ['SM_Crate_Lid']}} if sets else None)\n"
    "    r_ = vb.bake('#Crate', maps=['normal', 'ao', 'curvature'], samples=16, budget_s=300)\n"
    "    assert r_.startswith('bake Crate: '), r_\n"
    "    line_ = tex(materials=mats)\n"
    "    if line_.startswith('texture Crate:'):\n"
    "        if authored_alpha is not None:\n"
    "            p_ = os.path.join(tempfile.mkdtemp(), 'auth.png')\n"
    "            px_ = np.zeros((64, 64, 4), np.float32)\n            px_[..., :3] = (0.2, 0.4, 0.8)\n"
    "            px_[..., 3] = authored_alpha\n            G.raster.save(p_, px_)\n"
    "            h_ = G.ledger.current().step(a_.uid, 'unwrap')['data']['uv']['main']['hash']\n"
    "            G.texset.set_authored(a_, 'main', 'BaseColor', p_, h_)\n"
    "        m_ = vb.merge('#Crate')\n        assert m_.startswith('merge Crate: SM_'), m_\n"
    "    return a_, line_\n"
    "import tempfile\n")


class Transparency(BlenderCase):
    def test_glass_set_packs_opacity_into_basecolor(self):
        r = self.val("(ch, amin, mode, links, method)", TR + (
            "a, _l = glass_lid({'Body': 'painted_metal', 'Bracket': 'steel', 'Lid': 'glass'})\n"
            "img = bpy.data.images['T_Crate_lid_BaseColor']\nch = img.channels\n"
            "import numpy as np\npx = np.empty(len(img.pixels), np.float32)\nimg.pixels.foreach_get(px)\n"
            "amin = round(float(px[3::4].min()), 2)\n"
            "mode = G.ledger.current().step(a.uid, 'merge')['data']['scales']['lid']['alpha']\n"
            "m = bpy.data.materials['M_Crate_lid']\nb = m.node_tree.nodes['Principled BSDF']\n"
            "links = bool(b.inputs['Alpha'].links)\nmethod = m.surface_render_method\n"))
        ch, amin, mode, links, method = r
        self.assertEqual(ch, 4)
        self.assertLess(amin, 0.5)
        self.assertEqual(mode, ["blend", 0.5])
        self.assertEqual((links, method), (True, "BLENDED"))

    def test_engine_verify_leaves_alpha_materials_out(self):
        # the references render every material opaque: a glass lid's pixels leave both sides of the comparisons
        r = self.val("(v, alpha_px, mats)", TR + (
            "import json\na, _l = glass_lid({'Body': 'painted_metal', 'Bracket': 'steel', 'Lid': 'glass'})\n"
            "e_ = vb.export_game('#Crate', engine='godot')\n"
            "v = vb.engine_verify('#Crate', engine='godot', fake='mirror', budget_s=900)\n"
            "L_ = G.ledger.current()\nrec_ = L_.step(a.uid, 'engine_verify/godot')\n"
            "res_ = json.load(open(L_.store.path(rec_['files']['result']), encoding='utf-8'))\n"
            "alpha_px = sorted({k: vv.get('alpha_px') for rnd in res_['views'].values() for k, vv in rnd.items()}.values())\n"
            "mats = [m.name for m in bpy.data.materials if m.name.startswith('M_Crate_') "
            "and G.steps.engine_verify._see_through(m)]\n"))
        v, alpha_px, mats = r
        self.assertIn("material pass, channels pass", v)
        self.assertEqual(mats, ["M_Crate_lid"])
        self.assertTrue(alpha_px and max(alpha_px) > 0, r)

    def test_mixed_modes_in_one_set_stop_texture(self):
        r = self.val("line", TR + "_a, line = glass_lid({'Body': 'painted_metal', 'Lid': 'glass'}, sets=False)\n")
        self.assertIn("mixed alpha modes", r)
        self.assertIn("texsets=", r)                              # the fix names the way out

    def test_opaque_set_drops_authored_alpha(self):
        r = self.val("(amin, method, links)", TR + (
            "a, _l = glass_lid({'Body': 'painted_metal', 'Lid': 'wood'}, sets=False, authored_alpha=0.2)\n"
            "img = bpy.data.images['T_Crate_BaseColor']\nimport numpy as np\n"
            "px = np.empty(len(img.pixels), np.float32)\nimg.pixels.foreach_get(px)\n"
            "amin = round(float(px[3::4].min()), 2)\nm = bpy.data.materials['M_Crate_main']\n"
            "method = m.surface_render_method\nlinks = bool(m.node_tree.nodes['Principled BSDF'].inputs['Alpha'].links)\n"))
        self.assertEqual(r, (1.0, "DITHERED", False))

    def test_mask_mode_builds_the_gltf_cutout_pattern(self):
        r = self.val("(mode, ops, method)", TR + (
            "a, _l = glass_lid({'Body': 'painted_metal', 'Lid': {'preset': 'glass', 'alpha_mode': 'mask'}})\n"
            "mode = G.ledger.current().step(a.uid, 'merge')['data']['scales']['lid']['alpha']\n"
            "m = bpy.data.materials['M_Crate_lid']\nb = m.node_tree.nodes['Principled BSDF']\n"
            "n1 = b.inputs['Alpha'].links[0].from_node\nn0 = n1.inputs[1].links[0].from_node\n"
            "ops = (n1.operation, n0.operation, n0.inputs[0].links[0].from_node.label, n0.inputs[1].default_value)\n"
            "method = m.surface_render_method\n"))
        self.assertEqual(r, (["mask", 0.5], ("SUBTRACT", "LESS_THAN", "BaseColor", 0.5), "DITHERED"))

    def test_mode_or_cutoff_change_alone_reaches_merge(self):
        r = self.val("(m1, m2, mode2, ops2, m3, cut3, m4)", TR + (
            "a, _l = glass_lid({'Body': 'painted_metal', 'Lid': 'glass'})\n"
            "def lid_alpha():\n"
            "    m = bpy.data.materials['M_Crate_lid']\n    b = m.node_tree.nodes['Principled BSDF']\n"
            "    n1 = b.inputs['Alpha'].links[0].from_node\n"
            "    return n1.type, m.surface_render_method, (n1.inputs[1].links[0].from_node.inputs[1].default_value if n1.type == 'MATH' else None)\n"
            "m1 = lid_alpha()\n"
            "tex(materials={'Body': 'painted_metal', 'Lid': {'preset': 'glass', 'alpha_mode': 'mask'}})\n"
            "m_ = vb.merge('#Crate')\n"
            "m2 = m_.endswith(': unchanged')\nmode2 = G.ledger.current().step(a.uid, 'merge')['data']['scales']['lid']['alpha']\n"
            "ops2 = lid_alpha()\n"
            "tex(materials={'Body': 'painted_metal', 'Lid': {'preset': 'glass', 'alpha_mode': 'mask', 'alpha_cutoff': 0.3}})\n"
            "m_ = vb.merge('#Crate')\n"
            "m3 = m_.endswith(': unchanged')\ncut3 = lid_alpha()\n"
            "tex(materials={'Body': 'painted_metal', 'Lid': {'preset': 'glass', 'alpha_mode': 'mask', 'alpha_cutoff': 0.3}})\n"
            "m4 = vb.merge('#Crate').endswith(': unchanged')\n"))
        m1, m2, mode2, ops2, m3, cut3, m4 = r
        self.assertEqual(m1[1:], ("BLENDED", None))
        self.assertFalse(m2)
        self.assertEqual(mode2, ["mask", 0.5])
        self.assertEqual(ops2[1:], ("DITHERED", 0.5))
        self.assertFalse(m3)
        self.assertAlmostEqual(cut3[2], 0.3, places=5)
        self.assertTrue(m4)

    def test_glb_and_manifest_carry_the_mode(self):
        d = tempfile.mkdtemp()
        r = self.val("(line, modes, alpha)", TR + (
            "import json, os, sys\n"
            "a, _l = glass_lid({'Body': 'painted_metal', 'Bracket': 'steel', 'Lid': 'glass'})\n"
            f"line = vb.export_game('#Crate', engine='godot', out={d!r})\n"
            "GD = sys.modules[G.__name__ + '.engines.godot']\n"
            f"modes = GD.alpha_modes(os.path.join({d!r}, 'Crate.glb'))\n"
            f"e = json.load(open(os.path.join({d!r}, 'manifest.json'), encoding='utf-8'))['exports']['godot/' + a.uid]\n"
            "alpha = {m['name']: m['expect'].get('alpha') for m in e['meshes'].values()}\n"))
        line, modes, alpha = r
        self.assertTrue(line.endswith("reimport pass"), line)
        self.assertEqual(modes["M_Crate_lid"], ["BLEND", None])
        self.assertEqual(modes["M_Crate_main"], ["OPAQUE", None])
        self.assertEqual(alpha, {"SM_Crate_Body": None, "SM_Crate_Lid": {"M_Crate_lid": ["blend", 0.5]}})

    def test_missing_alpha_cutoff_counts_as_the_gltf_default(self):
        d = tempfile.mkdtemp()
        r = self.val("line", TR + (
            "import sys\n"
            "a, _l = glass_lid({'Body': 'painted_metal', 'Lid': {'preset': 'glass', 'alpha_mode': 'mask', 'alpha_cutoff': 0.3}})\n"
            "GD = sys.modules[G.__name__ + '.engines.godot']\n"
            "real = GD.alpha_modes\n"
            "GD.alpha_modes = lambda p: {k: [v[0], None] for k, v in real(p).items()}   # a GLB without alphaCutoff\n"
            f"line = vb.export_game('#Crate', engine='godot', out={d!r})\n"))
        self.assertIn("alphaCutoff 0.5, expected 0.3", r)


    def test_pbr_checks_skip_see_through_texels(self):
        r = self.val("ids", TR + (
            "a, _l = glass_lid({'Body': 'painted_metal', 'Bracket': 'steel',\n"
            "                   'Lid': {'preset': 'glass', 'color': (0.98, 0.98, 0.98)}})\n"
            "ids = sorted(f.id for f in G.checks.run(a)[0] if f.id.startswith(('pbr.', 'look.color')) and 'Lid' in f.id)\n"))
        self.assertEqual(r, [])                                   # sRGB 254 but alpha 0.25: not judged as albedo


if __name__ == "__main__":
    unittest.main()
