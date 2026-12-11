"""AI mesh intake (Runde 3c-1, spec 2026-12-09-runde-3c-entwurf §7):
python -m unittest tests.test_intake -v (needs VIBEBLEND_BLENDER)."""
import os
import unittest

import numpy as np

from tests._blender import G, BlenderCase

FIX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")
KI = G + (
    f"exec(open({os.path.join(FIX, 'crate.py')!r}, encoding='utf-8').read())\n"
    f"exec(open({os.path.join(FIX, 'ki_crate.py')!r}, encoding='utf-8').read())\n"
    "import os, tempfile\nimport bpy\nimport numpy as np\n"
    "d_ = tempfile.mkdtemp()\n"
    "def ki(stem, ext='.glb', **kw):\n"
    "    p_ = os.path.join(d_, stem + ext)\n    return p_, build_ki_crate(p_, **kw)\n"
    "def rbox(name):  # 0.1 % vertex quantiles: floating specks do not count\n"
    "    o_ = bpy.data.objects[name]\n"
    "    co_ = np.array([(o_.matrix_world @ v.co)[:] for v in o_.data.vertices])\n"
    "    return np.quantile(co_, [0.001, 0.999], axis=0).round(3).tolist()\n"
    "def truth_box(t):  # the truth box moved to its base centre, where intake puts it\n"
    "    c_ = np.array(t['base_centre'])\n"
    "    return [(np.array(t['box'][0]) - c_).round(3).tolist(), (np.array(t['box'][1]) - c_).round(3).tolist()]\n"
    "def crec(name):  # the clean record of the asset's only part\n"
    "    d_ = G.ledger.current().step(G.asset.resolve('#' + name).uid, 'clean')['data']\n"
    "    return next(iter(d_['parts'].values()))\n")

COLCHK = (
    "def mk(nm, x, sx, dom, typ, glb=False):\n"
    "    bpy.ops.mesh.primitive_cube_add(size=0.5, location=(x, 0, 0.25))\n"
    "    c = bpy.context.active_object\n    c.name, c.scale.x = nm, sx\n"
    "    me = c.data\n    at = me.color_attributes.new('Col', typ, dom)\n"
    "    co = np.array([v.co[:] for v in me.vertices])\n"
    "    if dom == 'CORNER':\n"
    "        vid = np.empty(len(me.loops), int)\n        me.loops.foreach_get('vertex_index', vid)\n"
    "        co = co[vid]\n"
    "    rgb = (co > 0).astype(float)      # colour = sign of the LOCAL position, per axis\n"
    "    at.data.foreach_set('color', np.concatenate([rgb, np.ones((len(rgb), 1))], axis=1).ravel())\n"
    "def export_cubes(stem, glb=False):\n"
    "    for o in (bpy.data.objects['A'], bpy.data.objects['B']):\n        o.select_set(True)\n"
    "    p = os.path.join(d_, stem + ('.glb' if glb else '.fbx'))\n"
    "    if glb:\n        bpy.ops.export_scene.gltf(filepath=p, export_format='GLB', use_selection=True, "
    "export_vertex_color='ACTIVE')\n"
    "    else:\n        bpy.ops.export_scene.fbx(filepath=p, use_selection=True)\n"
    "    for o in (bpy.data.objects['A'], bpy.data.objects['B']):\n        bpy.data.objects.remove(o)\n"
    "    return p\n"
    "def src_domains(p, kind):\n"
    "    before = set(bpy.data.objects)\n    (bpy.ops.wm.obj_import if kind == 'obj' else bpy.ops.import_scene.gltf)(filepath=p)\n"
    "    new = [o for o in bpy.data.objects if o not in before]\n"
    "    out = sorted({a.domain for o in new if o.type == 'MESH' for a in o.data.color_attributes})\n"
    "    for o in new:\n        bpy.data.objects.remove(o)\n    return out\n"
    "def chk(name, single=False):\n"
    "    # after intake(up='+Z'): output == world minus the base centre (x symmetric, z from 0), file units = m.\n"
    "    # cube A (x > 0) is mirrored: world x = 1 - local x; B: world x = -1 + local x; local z = out z - 0.25.\n"
    "    me = bpy.data.objects[name].data\n    ca = me.color_attributes[0]\n"
    "    v = np.empty(len(ca.data) * 4, np.float32)\n    ca.data.foreach_get('color', v)\n"
    "    v = v.reshape(-1, 4)[:, :3].astype(float)\n"
    "    co = np.array([vv.co[:] for vv in me.vertices])\n"
    "    if ca.domain == 'CORNER':\n"
    "        vid = np.empty(len(me.loops), int)\n        me.loops.foreach_get('vertex_index', vid)\n"
    "        co = co[vid]\n"
    "    x, y, z = co.T\n"
    "    rx = (x > 0) if single else np.where(x > 0, x < 1.0, x > -1.0)\n"
    "    want = np.stack([rx, y > 0, z > 0.25], axis=1).astype(float)\n"
    "    return ca.domain, float(np.abs(v - want).max()), len(co)\n")


class Fixture(BlenderCase):
    def test_soup_rotated_scaled(self):
        r = self.val("(t['up_file'], t['front_file'], t['tris'], nv, nf, ext, t['dims'], same, "
                     "t['sheet_tris'], t['fragment_area'] / t['outer_area'])", KI + (
            "names = set(bpy.data.objects.keys())\np, t = ki('fx', ext='.obj')\n"
            "same = set(bpy.data.objects.keys()) == names\n"
            "before = set(bpy.data.objects)\nbpy.ops.wm.obj_import(filepath=p)\n"
            "new = [o for o in bpy.data.objects if o not in before]\nme = new[0].data\n"
            "nv, nf = len(me.vertices), len(me.polygons)\n"
            "co = np.array([v.co[:] for v in me.vertices])\nq = np.quantile(co, [0.001, 0.999], axis=0)\n"
            "ext = sorted((q[1] - q[0]).tolist())\n"
            "for o in new:\n    bpy.data.objects.remove(o)\n"))
        up, front, tris, nv, nf, ext, dims, same, sheet, frag = r
        self.assertEqual((up, front), ("+Y", "+Z"))
        self.assertTrue(15000 <= tris <= 25000, tris)
        self.assertEqual((nf, nv), (tris, 3 * tris))              # triangle soup
        np.testing.assert_allclose(ext, sorted(37.0 * d for d in dims), atol=0.4)
        self.assertTrue(same)                                       # the fixture leaves nothing behind
        self.assertGreater(sheet, 0)
        self.assertLess(frag, 0.001)

    def test_glb_atlas_carries_the_light(self):
        r = self.val("(len(imgs), im.size[0] >= 512, n_col)", KI + (
            "names0 = set(bpy.data.objects.keys())\np, t = ki('fl')\nbefore = set(bpy.data.images)\n"
            "bpy.ops.import_scene.gltf(filepath=p)\n"
            "imgs = [i for i in bpy.data.images if i not in before]\nim = imgs[0]\n"
            "px = np.empty(im.size[0] * im.size[1] * 4, np.float32)\nim.pixels.foreach_get(px)\n"
            "n_col = len(np.unique((px.reshape(-1, 4)[:, :3] * 255).round().astype(int), axis=0))\n"
            "for o in [o for o in bpy.data.objects if o.name not in names0]:\n    bpy.data.objects.remove(o)\n"))
        self.assertEqual(r[:2], (1, True))
        self.assertGreater(r[2], 100)                               # two albedos, varied by the per-triangle light


class Intake(BlenderCase):
    def test_yup_crate_with_dims(self):
        r = self.val("(line, rbox('I1'), list(o.matrix_world.translation), rec['up'], rec['front'], "
                     "rec['size']['how'], rec['sha256'] == sha, a.config['workflow'], truth_box(t))", KI + (
            "import hashlib\np, t = ki('i1')\nsha = hashlib.sha256(open(p, 'rb').read()).hexdigest()\n"
            "line = vb.intake(p, name='I1', dims=tuple(t['dims']), up='+Y', tool='trellis2', license='MIT')\n"
            "o = bpy.data.objects['I1']\na = G.asset.resolve('#I1')\nrec = G.intake.record(a)\n"))
        self.assertRegex(r[0], r"^intake I1: \d+(\.\d)?k tris, 1 mesh, scaled x0\.027 to [\d.]+ m, up \+Y->\+Z, "
                               r"source trellis2$")
        np.testing.assert_allclose(r[1], r[8], atol=0.01)        # real size, standing, base centre at the origin
        self.assertEqual(r[2], [0.0, 0.0, 0.0])
        self.assertEqual(r[3:8], ("+Y", "+Z", "dims", True, "highlow"))

    def test_auto_up_keeps_the_file_and_names_the_tie(self):
        r = self.val("(rec['up'], rec['ties'], line)", KI + (
            "p, t = ki('i2')\nline = vb.intake(p, name='I2', dims=tuple(t['dims']))\n"
            "rec = G.intake.record(G.asset.resolve('#I2'))\n"))
        self.assertEqual(r[0], "+Z")
        self.assertIn("+Y", r[1])
        self.assertIn(", up +Z, source unknown", r[2])

    def test_unit_cube_takes_the_table_by_name(self):
        r = self.val("(line, rec['unit'], rec['size'], float(max(np.subtract(*rbox('JerryCan')[::-1]))))", KI + (
            "p, t = ki('jerrycan', unit=True)\nline = vb.intake(p, name='JerryCan')\n"
            "rec = G.intake.record(G.asset.resolve('#JerryCan'))\n"))
        self.assertIn("scaled x0.235 to 0.47 m", r[0])
        self.assertTrue(r[1])
        self.assertEqual((r[2]["how"], r[2]["notes"]), ("table:jerry can 20 l", ["unit"]))
        self.assertAlmostEqual(r[3], 0.47, delta=0.005)

    def test_same_file_renormalizes_other_file_refused(self):
        r = self.val("(l2, rbox('I3'), b1, l4)", KI + (
            "p, t = ki('i3')\nvb.intake(p, name='I3', dims=tuple(t['dims']), up='+Y')\nb1 = rbox('I3')\n"
            "l2 = vb.intake(p, name='I3', height_m=0.28, up='+Y')\n"
            "vb.intake(p, name='I3', dims=tuple(t['dims']), up='+Y')\n"
            "p2, _t = ki('i3b', seed=1)\nl4 = vb.intake(p2, name='I3')\n"))
        self.assertRegex(r[0], r"to 0\.5\d* m")                      # 0.56 high crate scaled to 0.28 m
        np.testing.assert_allclose(r[1], r[2], atol=1e-4)            # back to the same place: no drift
        self.assertRegex(r[3], r"^intake I3: #I3 holds another file \(sha256 [0-9a-f]{8}\): pass name=$")

    def test_reintake_without_size_args_keeps_the_normalisation(self):  # final review I-2
        r = self.val("(b1, b2, rec['up'], rec['kind'], rec['tool'], rec['license'], l2, b3, rec3['size']['how'], "
                     "rec3['up'], rec3['tool'], l4, b4)", KI + (
            "p, t = ki('i9')\nvb.intake(p, name='I9', height_m=1.0, up='+Y', kind='organic')\nb1 = rbox('I9')\n"
            "l2 = vb.intake(p, name='I9', tool='trellis2', license='MIT')\nb2 = rbox('I9')\n"
            "rec = G.intake.record(G.asset.resolve('#I9'))\n"
            "vb.intake(p, name='I9', dims='file')\nb3 = rbox('I9')\n"
            "rec3 = G.intake.record(G.asset.resolve('#I9'))\n"
            "l4 = vb.intake(p, name='I9', up='auto')\nb4 = rbox('I9')\n"))
        np.testing.assert_allclose(r[0], r[1], atol=1e-4)                  # still 1 m, still +Y -> +Z
        self.assertEqual(r[2:6], ("+Y", "organic", "trellis2", "MIT"))
        self.assertIn("up +Y->+Z", r[6])
        self.assertGreater(max(np.subtract(*r[7][::-1]).ravel()), 5.0, r)  # dims='file': the file's own size
        self.assertEqual(r[8:11], ("file", "+Y", "trellis2"))              # up stays; the record keeps tool
        self.assertIn("up +Z", r[11])                                      # an explicit up replaces the stored one
        self.assertNotIn("up +Y->+Z", r[11])

    def test_formats_and_bad_files(self):
        r = self.val("(l_obj, l_fbx, G.intake.record(G.asset.resolve('#I4o'))['format'], l_miss, l_stl)", KI + (
            "p, t = ki('i4', ext='.obj')\nl_obj = vb.intake(p, name='I4o', dims=tuple(t['dims']))\n"
            "p, t = ki('i4', ext='.fbx')\nl_fbx = vb.intake(p, name='I4f', dims=tuple(t['dims']))\n"
            "l_miss = vb.intake(os.path.join(d_, 'none.glb'))\n"
            "open(os.path.join(d_, 'x.stl'), 'w').close()\nl_stl = vb.intake(os.path.join(d_, 'x.stl'))\n"))
        self.assertIn(", 1 mesh,", r[0])
        self.assertIn(", 1 mesh,", r[1])
        self.assertEqual(r[2], "obj")
        self.assertEqual(r[3], "intake: none.glb: file missing")
        self.assertEqual(r[4], "intake: x.stl: unsupported file .stl")

    def test_mirrored_fbx_hierarchy_joins_outward(self):  # Review Focus 2 and 3
        r = self.val("(line, [o.type for o in bpy.data.collections['M1'].objects], vol, agree)", KI + (
            "import bmesh\nfrom math import radians\n"
            "root = bpy.data.objects.new('Root', None)\nbpy.context.scene.collection.objects.link(root)\n"
            "root.rotation_euler.z = radians(90)\n"
            "for nm, x, sx in (('A', 1.0, -1.0), ('B', -1.0, 1.0)):\n"
            "    bpy.ops.mesh.primitive_cube_add(size=0.5, location=(x, 0, 0.25))\n"
            "    c = bpy.context.active_object\n    c.name, c.scale.x, c.parent = nm, sx, root\n"
            "for o in (root, bpy.data.objects['A'], bpy.data.objects['B']):\n    o.select_set(True)\n"
            "p = os.path.join(d_, 'm1.fbx')\nbpy.ops.export_scene.fbx(filepath=p, use_selection=True)\n"
            "for o in (bpy.data.objects['A'], bpy.data.objects['B'], root):\n    bpy.data.objects.remove(o)\n"
            "line = vb.intake(p, name='M1')\nme = bpy.data.objects['M1'].data\n"
            "bm = bmesh.new()\nbm.from_mesh(me)\nvol = bm.calc_volume(signed=True)\n"
            "fn = {p_.index: p_.normal for p_ in me.polygons}\n"
            "agree = min(me.corner_normals[l].vector.dot(fn[p_.index]) for p_ in me.polygons for l in p_.loop_indices)\n"))
        self.assertIn(", 2 meshes,", r[0])
        self.assertEqual(r[1], ["MESH"])
        self.assertGreater(r[2], 0.0)
        self.assertGreater(r[3], 0.9)

    def test_gltf_metal_rough_defaults_reset(self):  # Review Focus 5
        r = self.val("(line, b.inputs['Metallic'].default_value, b.inputs['Roughness'].default_value, "
                     "G.intake.record(G.asset.resolve('#G1'))['gltf_defaults'])", KI + (
            "bpy.ops.mesh.primitive_cube_add(size=0.3)\nc = bpy.context.active_object\n"
            "m = bpy.data.materials.new('Chrome?')\nm.use_nodes = True\nc.data.materials.append(m)\n"
            "b0 = m.node_tree.nodes['Principled BSDF']\n"
            "b0.inputs['Metallic'].default_value = 1.0\nb0.inputs['Roughness'].default_value = 1.0\n"
            "p = os.path.join(d_, 'g1.glb')\nbpy.ops.export_scene.gltf(filepath=p, export_format='GLB', use_selection=True)\n"
            "bpy.data.objects.remove(c)\nline = vb.intake(p, name='G1')\n"
            "b = next(n for n in bpy.data.objects['G1'].material_slots[0].material.node_tree.nodes "
            "if n.type == 'BSDF_PRINCIPLED')\n"))
        self.assertTrue(r[0].endswith(", metal/rough defaults reset"), r[0])
        self.assertEqual(r[1:], (0.0, 0.5, True))

    def test_vertex_colours_survive_the_join_and_extra_layers_are_reported(self):
        r = self.val("(line, ncol, nred, nblue, G.intake.record(G.asset.resolve('#C1'))['dropped'])", KI + (
            "from math import radians\n"
            "for nm, x, sx, rgb in (('A', 1.0, -1.0, (1, 0, 0)), ('B', -1.0, 1.0, (0, 0, 1))):\n"
            "    bpy.ops.mesh.primitive_cube_add(size=0.5, location=(x, 0, 0.25))\n"
            "    c = bpy.context.active_object\n    c.name, c.scale.x = nm, sx\n"
            "    at = c.data.color_attributes.new('Col', 'BYTE_COLOR', 'CORNER')\n"
            "    at.data.foreach_set('color', [*rgb, 1.0] * len(c.data.loops))\n"
            "    c.data.uv_layers.new(name='Second')\n"
            "for o in (bpy.data.objects['A'], bpy.data.objects['B']):\n    o.select_set(True)\n"
            "p = os.path.join(d_, 'c1.fbx')\nbpy.ops.export_scene.fbx(filepath=p, use_selection=True)\n"
            "for o in (bpy.data.objects['A'], bpy.data.objects['B']):\n    bpy.data.objects.remove(o)\n"
            "line = vb.intake(p, name='C1')\nme = bpy.data.objects['C1'].data\n"
            "ca = me.color_attributes['Col']\nncol = len(me.color_attributes)\n"
            "v = np.empty(len(ca.data) * 4, np.float32)\nca.data.foreach_get('color', v)\nv = v.reshape(-1, 4)\n"
            "nred, nblue = int((v[:, 0] > 0.9).sum()), int((v[:, 2] > 0.9).sum())\n"))
        self.assertEqual((r[1], r[2], r[3]), (1, 24, 24))
        self.assertEqual(r[4], ["UV2"])
        self.assertTrue(r[0].endswith(", dropped: UV2"), r[0])

    def test_argument_and_record_errors(self):
        r = self.val("(l1, l2, same, dup, odd)", KI + (
            "p, t = ki('e1', atlas=False)\n"
            "l1 = vb.intake(p, name='E1', dims=[0.5])\n"
            "vb.intake(p, name='E2', dims=tuple(t['dims']), up='+Y')\n"
            "bpy.data.collections['E2']['vb_intake'] = 'not json'\n"
            "n_ = len(bpy.data.collections)\nl2 = vb.intake(p, name='E2')\n"
            "same = len(bpy.data.collections) == n_\ndup = 'E2.001' in bpy.data.collections\n"
            "odd = []\nfor v_ in ('[]', '5', '\"x\"'):\n"
            "    bpy.data.collections['E2']['vb_intake'] = v_\n    odd.append(vb.intake(p, name='E2'))\n"))
        self.assertIn("dims must be a number or 3 numbers", r[0])
        self.assertIn("unreadable vb_intake record", r[1])
        self.assertTrue(r[2])
        self.assertFalse(r[3])
        self.assertTrue(all("unreadable vb_intake record" in x for x in r[4]), r[4])

    def test_failures_leave_nothing_behind(self):
        r = self.val("out", KI + (
            "def cnt(): return {k: len(getattr(bpy.data, k)) for k in ('objects', 'meshes', 'materials', 'images', "
            "'collections', 'node_groups')}\n"
            "def boom(*a, **k): raise ValueError('boom')\n"
            "p, t = ki('cl')\nout = {}\n"
            "for fn, nm in (('_decide', 'X1'), ('_config', 'X2')):\n"
            "    orig = getattr(G.intake, fn)\n    c0 = cnt()\n    setattr(G.intake, fn, boom)\n"
            "    try:\n        line = G.intake.intake(p, name=nm)\n    finally:\n        setattr(G.intake, fn, orig)\n"
            "    out[fn] = (line, {k: cnt()[k] - c0[k] for k in c0}, nm in bpy.data.collections, nm in bpy.data.objects)\n"))
        for fn, nm in (("_decide", "X1"), ("_config", "X2")):
            line, delta, in_c, in_o = r[fn]
            self.assertEqual(line, "intake %s: boom" % nm)
            self.assertEqual(set(delta.values()), {0}, delta)
            self.assertFalse(in_c or in_o)

    def test_vertex_colours_follow_their_corners(self):  # expected colours through the mirror; CORNER via FBX, POINT via OBJ
        r = self.val("res", KI + COLCHK + (
            "mk('A', 1.0, -1.0, 'CORNER', 'BYTE_COLOR')\nmk('B', -1.0, 1.0, 'CORNER', 'BYTE_COLOR')\n"
            "p = export_cubes('c2')\nline = vb.intake(p, name='C2', up='+Z')\nres = [chk('C2')]\n"
            "import itertools\n"
            "vs = list(itertools.product((-0.25, 0.25), repeat=3))\n"
            "p = os.path.join(d_, 'c3.obj')\n"
            "with open(p, 'w') as f_:\n"
            "    for x_, y_, z_ in vs:\n"
            "        f_.write('v %g %g %g %g %g %g\\n' % (x_, z_ + 0.25, -y_, x_ > 0, y_ > 0, z_ > 0))   # OBJ is Y up\n"
            "    for q_ in ((1, 3, 4, 2), (5, 6, 8, 7), (1, 2, 6, 5), (3, 7, 8, 4), (1, 5, 7, 3), (2, 4, 8, 6)):\n"
            "        f_.write('f %d %d %d %d\\n' % q_)\n"
            "res.append(src_domains(p, 'obj'))\n"
            "line = vb.intake(p, name='C3', up='+Z')\nres.append(chk('C3', single=True))\n"))
        self.assertEqual(r[0][0], "CORNER")
        self.assertEqual(r[1], ["POINT"])                           # the OBJ source is really per vertex
        self.assertEqual(r[2][0], "POINT")
        for dom, dev, n in (r[0], r[2]):
            self.assertLess(dev, 1e-3, dom)

    def test_discard_with_a_shared_node_group(self):
        r = self.val("(n0, n1, str(e))", KI + (
            "g = bpy.data.node_groups.new('Shared', 'ShaderNodeTree')\n"
            "me = bpy.data.meshes.new('D1')\nfor i in range(2):\n"
            "    m = bpy.data.materials.new('DM%d' % i)\n    m.use_nodes = True\n"
            "    m.node_tree.nodes.new('ShaderNodeGroup').node_tree = g\n    me.materials.append(m)\n"
            "n0 = len(bpy.data.node_groups)\ne = None\n"
            "try:\n    G.intake._discard(me)\nexcept Exception as ex:\n    e = ex\n"
            "n1 = len(bpy.data.node_groups)\n"))
        self.assertEqual((r[0], r[1], r[2]), (1, 0, "None"))

    def test_second_intake_reuses_one_nomaterial_slot(self):
        r = self.val("(line, [m_.name for m_ in me.materials])", KI + (
            "bpy.data.materials.new('NoMaterial')\n"
            "for nm, x in (('A', 2.0), ('B', 0.0), ('C', -2.0)):\n"
            "    bpy.ops.mesh.primitive_cube_add(size=0.5, location=(x, 0, 0.25))\n"
            "    bpy.context.active_object.name = nm\n"
            "bpy.data.objects['A'].data.materials.append(bpy.data.materials.new('Paint'))\n"
            "for o in (bpy.data.objects['A'], bpy.data.objects['B'], bpy.data.objects['C']):\n    o.select_set(True)\n"
            "p = os.path.join(d_, 'n2.fbx')\nbpy.ops.export_scene.fbx(filepath=p, use_selection=True)\n"
            "for o in [bpy.data.objects[k] for k in 'ABC']:\n    bpy.data.objects.remove(o)\n"
            "line = vb.intake(p, name='N2')\nme = bpy.data.objects['N2'].data\n"))
        self.assertEqual(len(r[1]), 2, r[1])
        self.assertTrue(r[0].endswith(", NoMaterial slot for 2 parts"), r[0])

    def test_slotless_part_gets_its_own_slot(self):
        r = self.val("(line, [m_.name for m_ in me.materials], sorted({p_.material_index for p_ in me.polygons}))",
                     KI + (
            "for nm, x in (('A', 1.0), ('B', -1.0)):\n"
            "    bpy.ops.mesh.primitive_cube_add(size=0.5, location=(x, 0, 0.25))\n"
            "    bpy.context.active_object.name = nm\n"
            "bpy.data.objects['A'].data.materials.append(bpy.data.materials.new('Paint'))\n"
            "for o in (bpy.data.objects['A'], bpy.data.objects['B']):\n    o.select_set(True)\n"
            "p = os.path.join(d_, 's1.fbx')\nbpy.ops.export_scene.fbx(filepath=p, use_selection=True)\n"
            "for o in (bpy.data.objects['A'], bpy.data.objects['B']):\n    bpy.data.objects.remove(o)\n"
            "line = vb.intake(p, name='S1')\nme = bpy.data.objects['S1'].data\n"))
        self.assertTrue(r[1][0].startswith("Paint"), r[1])
        self.assertEqual(r[1][1:], ["NoMaterial"])
        self.assertEqual(r[2], [0, 1])
        self.assertTrue(r[0].endswith(", NoMaterial slot for 1 part"), r[0])


MINE = "f.id.split(':')[0] in ('intake.scale', 'intake.orient', 'intake.source')"  # Task 14 adds intake.texel


class Checks(BlenderCase):
    def test_scale_orient_source(self):
        r = self.val(f"sorted((f.id, f.severity) for f in fs if {MINE})", KI + (
            "p, t = ki('c1')\nvb.intake(p, name='C1')\nvb.plan('#C1')\n"
            "fs, _w, _n = G.checks.run(G.asset.resolve('#C1'))\n"))
        self.assertEqual(r, [("intake.orient:C1", "info"), ("intake.scale:C1", "warn"), ("intake.source:C1", "info")])

    def test_given_measures_and_source_are_quiet(self):
        r = self.val(f"[f.id for f in fs if {MINE}]", KI + (
            "p, t = ki('c2')\nvb.intake(p, name='C2', dims=tuple(t['dims']), up='+Y', tool='trellis', license='MIT')\n"
            "vb.plan('#C2')\nfs, _w, _n = G.checks.run(G.asset.resolve('#C2'))\n"))
        self.assertEqual(r, [])

    def test_trellis2_caveat_is_shown(self):
        r = self.val("[(f.severity, f.text) for f in fs if f.id.startswith('intake.source')]", KI + (
            "p, t = ki('c4')\nvb.intake(p, name='C4', dims=tuple(t['dims']), up='+Y', tool='trellis2', license='MIT')\n"
            "vb.plan('#C4')\nfs, _w, _n = G.checks.run(G.asset.resolve('#C4'))\n"))
        self.assertEqual(len(r), 1)
        self.assertEqual(r[0][0], "info")
        self.assertIn("nvdiffrast", r[0][1])

    def test_texel_reports_a_thin_source(self):
        r = self.val("[f.text for f in fs if f.id.startswith('intake.texel')]", KI + (
            "p, t = ki('c3')\nvb.intake(p, name='C3', dims=tuple(t['dims']), up='+Y', tool='trellis2', license='MIT')\n"
            "vb.plan('#C3')\nfs, _w, _n = G.checks.run(G.asset.resolve('#C3'))\n"))
        self.assertEqual(len(r), 1)
        self.assertRegex(r[0], r"^C3: the source texture gives \d+ px/m, the target is \d+: presets add the detail")

    def test_dims_spread_text(self):
        r = self.val("[f.text for f in fs if f.id.startswith('intake.scale')]", KI + (
            "p, t = ki('c5')\nd = t['dims']\nvb.intake(p, name='C5', dims=(d[0], d[1] * 1.5, d[2]), up='+Y')\n"
            "vb.plan('#C5')\nfs, _w, _n = G.checks.run(G.asset.resolve('#C5'))\n"))
        self.assertEqual(len(r), 1)
        self.assertIn("C5: dims= ratios differ by", r[0])

    def test_other_assets_neither_run_nor_wait(self):
        r = self.val("([f.id for f in fs if f.id.startswith('intake.')], sorted(w))", KI + (
            "build_crate()\nvb.asset('#Crate')\nvb.plan('#Crate')\nfs, w, _n = G.checks.run(G.asset.resolve('#Crate'))\n"))
        self.assertEqual(r[0], [])
        self.assertNotIn("clean", r[1])


class Clean(BlenderCase):
    def test_weld_soup_keeps_the_import(self):
        r = self.val("(line, n_imp, t['tris'], c.get('vb_gen'), rec['welded'] > 0, border, rec['nonmanifold'])", KI + (
            "import bmesh\np, t = ki('w1', ext='.obj', fragments=0, sheet=False, hole=False)\n"
            "vb.intake(p, name='W1', dims=tuple(t['dims']), up='+Y')\nvb.plan('#W1')\n"
            "line = vb.clean('#W1')\nn_imp = len(bpy.data.objects['W1'].data.vertices)\n"
            "c = bpy.data.objects['W1_clean']\nrec = crec('W1')\n"
            "bm = bmesh.new()\nbm.from_mesh(c.data)\nborder = sum(1 for e in bm.edges if len(e.link_faces) == 1)\n"))
        self.assertRegex(r[0], r"^clean W1: [\d.]+k->[\d.]+k tris, welded [\d.]+k verts$")
        self.assertEqual(r[1], 3 * r[2])                             # the import is not changed
        self.assertTrue(r[3] and r[4])
        self.assertEqual(r[5:], (0, 0))

    def test_flipped_faces_turn_outward(self):
        r = self.val("(rec['flipped'], t['flipped'], vol)", KI + (
            "import bmesh\np, t = ki('w2', ext='.obj', fragments=0, sheet=False, hole=False, flip=0.05)\n"
            "vb.intake(p, name='W2', dims=tuple(t['dims']), up='+Y')\nvb.plan('#W2')\nvb.clean('#W2')\n"
            "rec = crec('W2')\nbm = bmesh.new()\nbm.from_mesh(bpy.data.objects['W2_clean'].data)\n"
            "vol = bm.calc_volume(signed=True)\n"))
        self.assertAlmostEqual(r[0], r[1], delta=max(3, 0.01 * r[1]))
        self.assertGreater(r[2], 0.0)

    def test_specks_go_screw_stays(self):  # Review Focus 4
        r = self.val("(rec['fragments'], rec['fragment_area'] / t['fragment_area'], rec['area'] / t['outer_area'], "
                     "len(G.steps.clean.components(bm)))", KI + (
            "import bmesh\np, t = ki('f1', sheet=False, hole=False, screw=True)\n"
            "vb.intake(p, name='F1', dims=tuple(t['dims']), up='+Y')\nvb.plan('#F1')\nvb.clean('#F1')\n"
            "rec = crec('F1')\nbm = bmesh.new()\nbm.from_mesh(bpy.data.objects['F1_clean'].data)\n"))
        self.assertEqual(r[0], 3)
        self.assertAlmostEqual(r[1], 1.0, delta=0.05)
        self.assertAlmostEqual(r[2], 1.0, delta=0.01)
        self.assertEqual(r[3], 2)                                    # crate and screw

    def test_fragments_zero_keeps_and_counts(self):
        r = self.val("(rec['fragments'], rec['fragments_left'], n0, n1)", KI + (
            "p, t = ki('f2', sheet=False, hole=False)\nvb.intake(p, name='F2', dims=tuple(t['dims']), up='+Y')\n"
            "vb.plan('#F2')\nn0 = len(bpy.data.objects['F2'].data.polygons)\nvb.clean('#F2', fragments=0)\nrec = crec('F2')\n"
            "n1 = len(bpy.data.objects['F2_clean'].data.polygons)\n"))
        self.assertEqual(r[:2], (0, 3))
        self.assertEqual(r[2], r[3])                                 # nothing deleted: the mesh is unchanged

    def test_fragments_delete_leaves_none_left(self):
        r = self.val("(rec['fragments'], rec['fragments_left'])", KI + (
            "p, t = ki('f3', sheet=False, hole=False)\nvb.intake(p, name='F3', dims=tuple(t['dims']), up='+Y')\n"
            "vb.plan('#F3')\nvb.clean('#F3')\nrec = crec('F3')\n"))
        self.assertEqual(r, (3, 0))

    def test_small_piece_touching_a_kept_small_piece_stays(self):
        r = self.val("(res, ncomp)", KI + (
            "import bmesh\nfrom mathutils import Vector\n"
            "bm = bmesh.new()\n"
            "def cube(c, s):\n"
            "    g = bmesh.ops.create_cube(bm, size=s)\n    bmesh.ops.translate(bm, vec=Vector(c), verts=g['verts'])\n"
            "cube((0, 0, 0), 2.0)\n"            # body
            "cube((1.025, 0, 0), 0.05)\n"       # head: touches the body
            "cube((1.07, 0, 0), 0.04)\n"        # washer: touches only the head
            "cube((0, 0, 1.5), 0.03)\n"         # speck: floats free
            "bm.verts.index_update()\nbm.faces.index_update()\n"
            "res = G.steps.clean._fragments(bm, 0.001, 0.007)\n"
            "ncomp = len(G.steps.clean.components(bm))\n"))
        self.assertEqual(r[0][0], 1)                                 # only the speck goes
        self.assertEqual(r[1], 3)                                    # body, head, washer

    def test_hidden_sheet_goes(self):
        r = self.val("(rec['internal'], t['sheet_tris'], inside, rec['area'] / t['outer_area'])", KI + (
            "p, t = ki('n1', fragments=0, hole=False)\nvb.intake(p, name='N1', dims=tuple(t['dims']), up='+Y')\n"
            "vb.plan('#N1')\nvb.clean('#N1')\nrec = crec('N1')\nc0 = np.array(t['base_centre'])\n"
            "lo, hi = np.array(t['body_box'][0]) - c0 + 0.02, np.array(t['body_box'][1]) - c0 - 0.02\n"
            "cs = np.array([p_.center[:] for p_ in bpy.data.objects['N1_clean'].data.polygons])\n"
            "inside = int(((cs > lo) & (cs < hi)).all(1).sum())\n"))
        self.assertEqual(r[2], 0)
        self.assertGreaterEqual(r[0], r[1])
        self.assertAlmostEqual(r[3], 1.0, delta=0.01)                # no visible face lost

    def test_internal_false_counts_only(self):
        r = self.val("(rec['internal'], rec['internal_left'] >= t['sheet_tris'])", KI + (
            "p, t = ki('n2', fragments=0, hole=False)\nvb.intake(p, name='N2', dims=tuple(t['dims']), up='+Y')\n"
            "vb.plan('#N2')\nvb.clean('#N2', internal=False)\nrec = crec('N2')\n"))
        self.assertEqual(r, (0, True))

    def test_hidden_sheet_goes_with_flipped_winding(self):  # orientation independence (Task 8 review)
        r = self.val("(rec['internal'] >= t['sheet_tris'], rec['area'] / t['outer_area'], rec['flipped'] > 0)", KI + (
            "p, t = ki('n3', fragments=0, hole=False, flip=0.5)\nvb.intake(p, name='N3', dims=tuple(t['dims']), up='+Y')\n"
            "vb.plan('#N3')\nvb.clean('#N3')\nrec = crec('N3')\n"))
        self.assertTrue(r[0])
        self.assertAlmostEqual(r[1], 1.0, delta=0.01)
        self.assertTrue(r[2])

    def test_internal_false_keeps_the_face_count(self):
        r = self.val("(n0, n1, rec['internal_left'] > 0)", KI + (
            "p, t = ki('n4', fragments=0, hole=False)\nvb.intake(p, name='N4', dims=tuple(t['dims']), up='+Y')\n"
            "vb.plan('#N4')\nn0 = len(bpy.data.objects['N4'].data.polygons)\nvb.clean('#N4', internal=False)\n"
            "n1 = len(bpy.data.objects['N4_clean'].data.polygons)\nrec = crec('N4')\n"))
        self.assertEqual(r[0], r[1])
        self.assertTrue(r[2])

    def test_faces_seen_through_the_hole_stay(self):  # stage order: holes before internal; open hole stays safe too
        r = self.val("(a['internal'], a['holes_filled'], b['internal'], b['holes_filled'], b['holes_left'])", KI + (
            "p, t = ki('n5', fragments=0, sheet=False)\nvb.intake(p, name='N5', dims=tuple(t['dims']), up='+Y')\n"
            "vb.plan('#N5')\nvb.clean('#N5')\na = crec('N5')\nvb.clean('#N5', holes_mm=0)\nb = crec('N5')\n"))
        self.assertEqual(r, (0, 1, 0, 0, 1))

    def test_stage_order_holes_before_internal(self):  # a baffle seen only through the opening goes once the hole is capped
        r = self.val("(st['holes_filled'], st['internal'], st['holes_left'], st['tris_in'], st['tris'])", KI + (
            "import bmesh\nfrom mathutils import Vector\n"
            "bm = bmesh.new()\n"
            "g = bmesh.ops.create_cube(bm, size=2.0)\n"
            "wall = [f for f in bm.faces if f.normal.x > 0.9]\nbmesh.ops.delete(bm, geom=wall, context='FACES_ONLY')\n"
            "g = bmesh.ops.create_cube(bm, size=0.5)\nbmesh.ops.translate(bm, vec=Vector((-0.2, 0.1, 0.0)), verts=g['verts'])\n"
            "bmesh.ops.triangulate(bm, faces=bm.faces[:])\n"
            "me = bpy.data.meshes.new('ord')\nbm.to_mesh(me)\nbm.free()\n"
            "prm = {'fragments': 0.001, 'internal': True, 'holes_mm': 5000, 'remesh': False, 'max_tris': 400000}\n"
            "st = G.steps.clean.clean_mesh(me, prm, 3.4641)\n"))
        self.assertEqual(r[0], 1)                                    # the opening is capped first
        self.assertEqual(r[1], 12)                                   # so all 12 baffle triangles are hidden
        self.assertEqual(r[2], 0)

    def test_plain_assets_skip_clean(self):
        r = self.val("[l for l in vb.status('#Crate').splitlines() if l.strip().startswith('clean')]", KI + (
            "build_crate()\nvb.asset('#Crate')\n"))
        self.assertEqual(r, [])

    def test_failed_clean_leaves_no_orphan_mesh(self):
        r = self.val("(line, before == after)", KI + (
            "p, t = ki('w3', ext='.obj', fragments=0, sheet=False, hole=False)\n"
            "vb.intake(p, name='W3', dims=tuple(t['dims']), up='+Y')\nvb.plan('#W3')\n"
            "cl = G.steps.clean\norig = cl.clean_mesh\n"
            "def boom(*a, **k):\n    raise RuntimeError('forced')\n"
            "cl.clean_mesh = boom\n"
            "before = len(bpy.data.meshes)\n"
            "try:\n    line = vb.clean('#W3')\nfinally:\n    cl.clean_mesh = orig\n"
            "after = len(bpy.data.meshes)\n"))
        self.assertIn("rolled back", r[0])
        self.assertTrue(r[1])


    def test_hole_filled_unless_too_big(self):
        r = self.val("(a['holes_filled'], a['holes_left'], b['holes_filled'], b['holes_left'], "
                     "round(b['longest_border_m'] - t['hole_extent'], 3))", KI + (
            "p, t = ki('o1', fragments=0, sheet=False)\nvb.intake(p, name='O1', dims=tuple(t['dims']), up='+Y')\n"
            "vb.plan('#O1')\nvb.clean('#O1')\na = crec('O1')\nvb.clean('#O1', holes_mm=10)\nb = crec('O1')\n"))
        self.assertEqual(r[:4], (1, 0, 0, 1))
        self.assertLessEqual(abs(r[4]), 0.01)

    def test_fin_falls_back_to_remesh(self):
        r = self.val("(l1, a['remeshed'], a['nonmanifold'], b['remeshed'], b['nonmanifold'] > 0)", KI + (
            "p, t = ki('r1', fragments=0, sheet=False, hole=False, fin=True)\n"
            "vb.intake(p, name='R1', dims=tuple(t['dims']), up='+Y')\nvb.plan('#R1')\n"
            "l1 = vb.clean('#R1')\na = crec('R1')\nvb.clean('#R1', remesh=False)\nb = crec('R1')\n"))
        self.assertTrue(r[0].endswith(", remeshed"), r[0])
        self.assertEqual(r[1:], (True, 0, False, True))

    def test_remesh_leaves_no_temporary_datablocks(self):
        r = self.val("(a['remeshed'], 'vb_remesh_tmp' in bpy.data.objects, sorted(orphans() - before))", KI + (
            "def orphans():\n    return {m.name for m in bpy.data.meshes if m.users == 0}\n"
            "p, t = ki('r2', fragments=0, sheet=False, hole=False, fin=True)\n"
            "vb.intake(p, name='R2', dims=tuple(t['dims']), up='+Y')\nvb.plan('#R2')\n"
            "before = orphans()\nvb.clean('#R2')\na = crec('R2')\n"))
        self.assertEqual(r, (True, False, []))

    def test_empty_remesh_keeps_the_mesh(self):  # a result without faces must not empty the mesh
        r = self.val("(st['remeshed'], st['remesh_failed'], n1 == n0, 'vb_remesh_tmp' in bpy.data.objects, "
                     "sorted(orphans() - before))", KI + (
            "import bmesh\n"
            "def orphans():\n    return {m.name for m in bpy.data.meshes if m.users == 0}\n"
            "bm = bmesh.new()\nv = [bm.verts.new(c) for c in ((0, 0, 0), (1, 0, 0), (0, 1, 0))]\nbm.faces.new(v)\n"
            "me = bpy.data.meshes.new('tiny')\nbm.to_mesh(me)\nbm.free()\n"
            "n0 = len(me.polygons)\nbefore = orphans()\n"
            "cl = G.steps.clean\norig = cl._remesh\n"
            "def empty(me, diag):\n    return bpy.data.meshes.new('vb_empty')\n"
            "cl._remesh = empty\n"
            "prm = {'fragments': 0, 'internal': False, 'holes_mm': 0, 'remesh': True, 'max_tris': 400000}\n"
            "try:\n    st = cl.clean_mesh(me, prm, 1.4142)\nfinally:\n    cl._remesh = orig\n"
            "n1 = len(me.polygons)\n"))
        self.assertEqual(r, (False, 1, True, False, []))

    def test_cap_bounds_the_working_high(self):
        r = self.val("(line, rec['tris'], rec['capped_from'], rec['cap_err'])", KI + (
            "p, t = ki('k1', tris=150000, atlas=False, fragments=0, sheet=False, hole=False)\n"
            "vb.intake(p, name='K1', dims=tuple(t['dims']), up='+Y')\nvb.plan('#K1')\n"
            "line = vb.clean('#K1', max_tris=50000)\nrec = crec('K1')\n"))
        self.assertIn("capped (", r[0])
        self.assertLessEqual(r[1], 52500)
        self.assertGreaterEqual(r[2], 140000)
        self.assertTrue(0.0 < r[3] < 0.002, r[3])


    def test_cap_runs_before_holes(self):  # a hole above max_tris is still filled after the cap
        r = self.val("(rec['capped_from'], rec['tris'], rec['holes_filled'], rec['holes_left'])", KI + (
            "p, t = ki('k2', tris=150000, atlas=False, fragments=0, sheet=False)\n"
            "vb.intake(p, name='K2', dims=tuple(t['dims']), up='+Y')\nvb.plan('#K2')\n"
            "vb.clean('#K2', max_tris=50000)\nrec = crec('K2')\n"))
        self.assertGreaterEqual(r[0], 140000)
        self.assertLessEqual(r[1], 52500)
        self.assertEqual(r[2:], (1, 0))

    def test_pinched_vertex_is_split_not_remeshed(self):  # two cubes sharing one corner: lossless split
        r = self.val("(st['remeshed'], st['nonmanifold'], st['tris_in'], st['tris'], len(me.vertices))", KI + (
            "import bmesh\nfrom mathutils import Vector\n"
            "bm = bmesh.new()\n"
            "for c in ((0.5, 0.5, 0.5), (1.5, 1.5, 1.5)):\n"
            "    g = bmesh.ops.create_cube(bm, size=1.0)\n    bmesh.ops.translate(bm, vec=Vector(c), verts=g['verts'])\n"
            "bmesh.ops.triangulate(bm, faces=bm.faces[:])\n"
            "me = bpy.data.meshes.new('pinch')\nbm.to_mesh(me)\nbm.free()\n"
            "prm = {'fragments': 0, 'internal': False, 'holes_mm': 0, 'remesh': 'auto', 'max_tris': 400000}\n"
            "st = G.steps.clean.clean_mesh(me, prm, 3.4641)\n"))
        self.assertEqual(r, (False, 0, 24, 24, 16))

    def test_edge_with_three_faces_remeshes_under_auto(self):  # a T-junction: not lossless to repair
        r = self.val("(st['remeshed'], st['nonmanifold'])", KI + (
            "import bmesh\n"
            "bm = bmesh.new()\nbmesh.ops.create_cube(bm, size=2.0)\nbm.edges.ensure_lookup_table()\n"
            "e = bm.edges[0]\nc = (e.verts[0].co + e.verts[1].co) / 2\n"
            "nv = bm.verts.new(c * 2.0)\nbm.faces.new((e.verts[0], e.verts[1], nv))\n"
            "bmesh.ops.triangulate(bm, faces=bm.faces[:])\n"
            "me = bpy.data.meshes.new('tee')\nbm.to_mesh(me)\nbm.free()\n"
            "prm = {'fragments': 0, 'internal': False, 'holes_mm': 0, 'remesh': 'auto', 'max_tris': 400000}\n"
            "st = G.steps.clean.clean_mesh(me, prm, 3.4641)\n"))
        self.assertEqual(r, (True, 0))


    FLAP = (  # a cube open at the top; a flap triangle on the top edge a-b gives the loop an ear at p
        "import bmesh\nfrom mathutils import Vector\n"
        "def flap_cube(lift):\n"
        "    bm = bmesh.new()\n    bmesh.ops.create_cube(bm, size=2.0)\n"
        "    top = [f for f in bm.faces if f.normal.z > 0.9]\n    bmesh.ops.delete(bm, geom=top, context='FACES_ONLY')\n"
        "    bmesh.ops.triangulate(bm, faces=bm.faces[:])\n"
        "    e = next(e for e in bm.edges if len(e.link_faces) == 1 and e.verts[0].co.y > 0.9 and e.verts[1].co.y > 0.9)\n"
        "    a, b = e.verts\n    p = bm.verts.new(Vector((0.0, 1.0 + 0.6, 1.0 + lift)))\n    bm.faces.new((a, b, p))\n"
        "    me = bpy.data.meshes.new('flap')\n    bm.to_mesh(me)\n    bm.free()\n    return me\n"
        "prm = {'fragments': 0, 'internal': False, 'holes_mm': 5000, 'remesh': False, 'max_tris': 400000}\n")

    def test_planar_ear_loop_is_filled_with_outward_normals(self):
        r = self.val("(st['holes_filled'], st['holes_left'], st['nonmanifold'], vol > 0, st['tris'])", KI + self.FLAP + (
            "me = flap_cube(0.0)\nn0 = len(me.polygons)\n"
            "st = G.steps.clean.clean_mesh(me, prm, 3.4641)\n"
            "bm = bmesh.new()\nbm.from_mesh(me)\nvol = bm.calc_volume(signed=True)\nbm.free()\n"))
        self.assertEqual(r[:2], (1, 0))      # (the flap's edge may get a second cap face: nonmanifold is not the point here)
        self.assertTrue(r[3])
        self.assertGreater(r[4], 12)

    def test_nonplanar_ear_loop_stays_open(self):  # triangle_fill only for loops near their plane
        r = self.val("(st['holes_filled'], st['holes_left'])", KI + self.FLAP + (
            "me = flap_cube(3.0)\nst = G.steps.clean.clean_mesh(me, prm, 3.4641)\n"))
        self.assertEqual(r, (0, 1))

    def test_second_holes_pass_guard_leaves_no_faces_and_no_wire_edges(self):  # a fill that raises the >2-face edges
        r = self.val("(st['holes_filled'], len(me.polygons), wires, st['nonmanifold'])", KI + (
            "import bmesh\nfrom mathutils import Vector\n"
            "bm = bmesh.new()\nbmesh.ops.create_cube(bm, size=2.0)\nbmesh.ops.triangulate(bm, faces=bm.faces[:])\n"
            "me = bpy.data.meshes.new('guard')\nbm.to_mesh(me)\nbm.free()\n"
            "cl = G.steps.clean\no_split, o_holes = cl._split_pinched, cl._holes\ncalls = []\n"
            "def split(bm):\n    calls.append(1)\n    return 1 if len(calls) == 2 else 0\n"
            "def holes(bm, ext, ears=True, made=None):\n"
            "    if ears:\n        return o_holes(bm, ext, ears, made)\n"
            "    bm.edges.ensure_lookup_table()\n    e = bm.edges[0]\n"
            "    f = bm.faces.new((e.verts[0], e.verts[1], bm.verts.new(e.verts[0].co * 3.0)))\n"
            "    made.append(f)\n    return 1\n"
            "cl._split_pinched, cl._holes = split, holes\n"
            "prm = {'fragments': 0, 'internal': False, 'holes_mm': 5000, 'remesh': False, 'max_tris': 400000}\n"
            "try:\n    st = cl.clean_mesh(me, prm, 3.4641)\nfinally:\n    cl._split_pinched, cl._holes = o_split, o_holes\n"
            "bm = bmesh.new()\nbm.from_mesh(me)\nwires = len([e for e in bm.edges if not e.link_faces])\nbm.free()\n"))
        self.assertEqual(r, (0, 12, 0, 0))

    def test_pinch_split_after_the_cap_reruns_the_holes(self):  # two coplanar triangles gone that touch in one vertex only
        r = self.val("(first, st['holes_filled'], st['holes_left'], st['nonmanifold'])", KI + (
            "import bmesh\nfrom mathutils import Vector\n"
            "bm = bmesh.new()\nbmesh.ops.create_cube(bm, size=2.0)\n"
            "bmesh.ops.subdivide_edges(bm, edges=bm.edges[:], cuts=3, use_grid_fill=True)\n"
            "bmesh.ops.triangulate(bm, faces=bm.faces[:])\n"
            "bm.verts.ensure_lookup_table()\nbm.faces.ensure_lookup_table()\n"
            "v = next(v for v in bm.verts if abs(v.co.z - 1.0) < 1e-6 and abs(v.co.x) < 0.9 and abs(v.co.y) < 0.9)\n"
            "fs = list(v.link_faces)\n"
            "pair = next((f, g) for f in fs for g in fs if f.index < g.index and not (set(f.edges) & set(g.edges)))\n"
            "bmesh.ops.delete(bm, geom=list(pair), context='FACES_ONLY')\n"
            "me = bpy.data.meshes.new('pair')\nbm.to_mesh(me)\nbm.free()\n"
            "cl = G.steps.clean\norig = cl._split_pinched\ncalls = []\n"
            "def late(bm):  # the first split sees nothing: the pinch only appears for the second one\n"
            "    calls.append(1)\n    return 0 if len(calls) == 1 else orig(bm)\n"
            "cl._split_pinched = late\n"
            "prm = {'fragments': 0, 'internal': False, 'holes_mm': 5000, 'remesh': False, 'max_tris': 400000}\n"
            "try:\n    st = cl.clean_mesh(me, prm, 3.4641)\nfinally:\n    cl._split_pinched = orig\n"
            "first = len(calls)\n"))
        self.assertEqual((r[0], r[1] > 0, r[2], r[3]), (2, True, 0, 0))


class CleanChecks(BlenderCase):
    def ids(self, name, call="", **kw):
        args = ", ".join(f"{k}={v!r}" for k, v in kw.items())
        return self.val("sorted((f.id, f.severity) for f in fs if f.id.startswith('intake.') and "
                        "f.id.split(':')[0] in ('intake.fragments', 'intake.internal', 'intake.holes', 'intake.manifold'))",
                        KI + (f"p, t = ki({name.lower()!r}, {args})\n"
                              f"vb.intake(p, name={name!r}, dims=tuple(t['dims']), up='+Y')\nvb.plan('#{name}')\n"
                              f"vb.clean('#{name}'{call})\nfs, _w, _n = G.checks.run(G.asset.resolve('#{name}'))\n"))

    def test_default_ki_crate_is_clean(self):
        self.assertEqual(self.ids("Q1"), [])

    def test_each_left_fault_reports(self):
        self.assertEqual(self.ids("Q2", ", internal=False", fragments=0, hole=False),   # the kept sheet is open too
                         [("intake.holes:Q2", "info"), ("intake.internal:Q2", "warn")])
        self.assertEqual(self.ids("Q3", ", holes_mm=10", fragments=0, sheet=False), [("intake.holes:Q3", "info")])
        self.assertEqual(self.ids("Q4", ", remesh=False", fragments=0, sheet=False, hole=False, fin=True),
                         [("intake.manifold:Q4", "error")])
        self.assertEqual(self.ids("Q5", ", fragments=0", sheet=False, hole=False), [("intake.fragments:Q5", "warn")])


class Chain(BlenderCase):
    def test_import_to_bake_mesh(self):
        r = self.val("(lines[2], len(h.data.polygons) == len(c.data.polygons), red * 5 < len(h.data.polygons), "
                     "hp['color'] == [G.ids.uid(bpy.data.objects['H1'])], 'H1_bake' in bpy.data.objects)", KI + (
            "p, t = ki('h1')\nvb.intake(p, name='H1', dims=tuple(t['dims']), up='+Y')\n"
            "lines = [vb.plan('#H1'), vb.clean('#H1'), vb.highpoly('#H1'), vb.lowpoly('#H1', max_px=1.5), "
            "vb.freeze('#H1')]  # the fixture noise holds the 0.5 px default at 2x; 1.5 px reaches 5x\n"
            "assert not any('rolled back' in l for l in lines), lines\n"
            "h, c = bpy.data.objects['H1_high'], bpy.data.objects['H1_clean']\n"
            "red = len(bpy.data.objects['H1_reduced'].data.polygons)\n"
            "L = G.ledger.current()\n"
            "hp = next(iter(L.step(G.asset.resolve('#H1').uid, 'highpoly')['data']['highs'].values()))\n"))
        self.assertIn("1 part from the cleaned import", r[0])
        self.assertTrue(all(r[1:]), r)

    def test_reintake_with_another_kind_reruns_highpoly(self):  # kind drives the sharp edges of the 'intake' high
        r = self.val("(l2, l3, l4)", KI + (
            "p, t = ki('h3')\nkw = dict(name='H3', dims=tuple(t['dims']), up='+Y')\nvb.intake(p, **kw)\n"
            "for s_ in ('plan', 'clean', 'highpoly'):\n    getattr(vb, s_)('#H3')\n"
            "l2 = vb.highpoly('#H3')\nvb.intake(p, kind='organic', **kw)\nl3 = vb.highpoly('#H3')\n"
            "l4 = vb.highpoly('#H3')\n"))
        self.assertTrue(r[0].endswith(": unchanged"), r)
        self.assertFalse(r[1].endswith(": unchanged"), r)
        self.assertTrue(r[2].endswith(": unchanged"), r)

    def test_highpoly_waits_for_clean(self):
        r = self.val("vb.highpoly('#H2')", KI + (
            "p, t = ki('h2')\nvb.intake(p, name='H2', dims=tuple(t['dims']), up='+Y')\nvb.plan('#H2')\n"))
        self.assertIn("needs clean", r)

    def test_intake_method_on_a_plain_asset(self):
        r = self.val("vb.highpoly('#Crate', method='intake')", KI + (
            "build_crate()\nvb.asset('#Crate', workflow='highlow')\nvb.plan('#Crate')\n"))
        self.assertIn("method 'intake' needs vb.clean", r)

    def test_plain_highlow_still_requires_hardsurface(self):
        r = self.val("(S['lowpoly']().requires(a), S['freeze']().requires(a))", KI + (
            "build_crate()\nvb.asset('#Crate', workflow='highlow')\nvb.plan('#Crate')\n"
            "a = G.asset.resolve('#Crate')\nS = G.step.REGISTRY\n"))
        self.assertIn("hardsurface", r[0])
        self.assertIn("hardsurface", r[1])


if __name__ == "__main__":
    unittest.main()
