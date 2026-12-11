"""Checks without render and vb.qa: python -m unittest tests.test_game_checks -v (needs VIBEBLEND_BLENDER)."""
import os
import shutil
import tempfile
import unittest

from tests._blender import G, BlenderCase
from tests.test_gltfcheck import make_exe

FIXTURE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "crate.py")
CRATE = G + f"exec(open({FIXTURE!r}, encoding='utf-8').read())\nimport bpy\n"

Q = G + """import bpy, bmesh, math
old = bpy.data.collections.get('Q')
if old:
    for o in list(old.objects):
        bpy.data.objects.remove(o, do_unlink=True)
    bpy.data.collections.remove(old)
col = vb.collection('Q')
def _obj(name, bm, loc):
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    o = bpy.data.objects.new(name, me)
    o.location = loc
    col.objects.link(o)
    return o
def box(name, dims=(0.5, 0.5, 0.5), loc=(0.0, 0.0, 0.25)):
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    bmesh.ops.scale(bm, vec=dims, verts=bm.verts)
    return _obj(name, bm, loc)
def cyl(name, segs, r=0.3, h=0.4, loc=(1.5, 0.0, 0.2)):
    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=True, segments=segs, radius1=r, radius2=r, depth=h)
    return _obj(name, bm, loc)
def ucx():
    o = box('UCX_SM_Q_00', (2.2, 0.7, 0.5), (0.75, 0.0, 0.25))
    o.display_type = 'WIRE'
    return o
STEPS = ('plan', 'pivot', 'hardsurface', 'freeze', 'unwrap')
def to(last, **unwrap):
    for s_ in STEPS[:STEPS.index(last) + 1]:
        r_ = vb.unwrap('#Q', res=256, texel=100, **unwrap) if s_ == 'unwrap' else getattr(vb, s_)('#Q')
        assert not any(w in r_ for w in ('rolled back', 'conflict', 'needs', 'failed')), r_
def fids():
    return sorted(f.id for f in G.checks.run(G.asset.resolve('#Q'))[0])
def has(prefix):
    return [i for i in fids() if i.startswith(prefix)]
def ftext(prefix):
    return [(f.id, f.severity, f.text, f.fix) for f in G.checks.run(G.asset.resolve('#Q'))[0] if f.id.startswith(prefix)]
def edit(obj, fn):
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    fn(bm)
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
def clean():
    box('Box')
    cyl('Can', 64)
    ucx()
"""


class GeometryChecks(BlenderCase):
    def test_clean_asset_silent(self):
        self.assertEqual(self.val("fids()", Q + "clean()\nto('unwrap')\n"), [])

    def test_crate_silent(self):
        r = self.val("[f.id for f in G.checks.run(G.asset.resolve('#Crate'))[0]]", CRATE + (
            "build_crate()\nfor s_ in ('plan', 'pivot', 'hardsurface', 'freeze', 'unwrap'):\n    getattr(vb, s_)('#Crate')\n"))
        self.assertEqual(r, [])

    def test_nonmanifold_fires(self):
        r = self.val("has('topo.nonmanifold')", Q + (
            "clean()\nto('freeze')\n"
            "def fin(bm):\n    e = bm.edges[0]\n    v = bm.verts.new((9.0, 9.0, 9.0))\n"
            "    bm.faces.new((e.verts[0], e.verts[1], v))\n"
            "edit(bpy.data.objects['Box_bake'], fin)\n"))
        self.assertEqual(r, ["topo.nonmanifold:Box_bake"])

    def test_degenerate_fires(self):
        r = self.val("has('topo.degenerate')", Q + (
            "clean()\nto('freeze')\n"
            "def flat(bm):\n    e = bm.edges[0]\n    v = bm.verts.new(e.verts[0].co)\n"
            "    bm.faces.new((e.verts[0], e.verts[1], v))\n"
            "edit(bpy.data.objects['Box_bake'], flat)\n"))
        self.assertEqual(r, ["topo.degenerate:Box_bake"])

    def test_loose_fires(self):
        r = self.val("has('topo.loose')", Q + (
            "clean()\nto('freeze')\nedit(bpy.data.objects['Box_bake'], lambda bm: bm.verts.new((5.0, 5.0, 5.0)))\n"))
        self.assertEqual(r, ["topo.loose:Box_bake"])

    def test_pivot_far_fires(self):
        r = self.val("has('xform.pivot')", Q + (
            "clean()\ne = bpy.data.objects.new('FarPiv', None)\ne.location = (10.0, 0.0, 0.0)\ncol.objects.link(e)\n"
            "vb.asset('#Q', pivots={'SM_Q': 'FarPiv'})\nto('pivot')\n"))
        self.assertEqual(r, ["xform.pivot:SM_Q"])

    def test_fix_line_names_redo_cost(self):
        # spec 16 'Konvergenz ... mit Kostenschätzung': a fix names the steps it runs again when they took long
        r = self.val("(short, long_)", Q + (
            "clean()\ne = bpy.data.objects.new('FarPiv', None)\ne.location = (10.0, 0.0, 0.0)\ncol.objects.link(e)\n"
            "vb.asset('#Q', pivots={'SM_Q': 'FarPiv'})\nto('unwrap')\na = G.asset.resolve('#Q')\nL = G.ledger.current()\n"
            "f = [f for f in G.checks.run(a)[0] if f.id == 'xform.pivot:SM_Q'][0]\nshort = G.checks._cost(a, f, L)\n"
            "L.step(a.uid, 'unwrap')['time'] = 40.0\nL.step(a.uid, 'freeze')['time'] = 25.0\n"
            "long_ = G.checks._cost(a, f, L)\n"))
        self.assertEqual(r[0], "")  # the test chain runs in about a second: nothing to say
        self.assertRegex(r[1], r"^ \(redoes pivot, .*freeze, unwrap: ~6\d s\)$")

    def test_res_fix_cost_scales_with_the_pixels(self):
        # a uv.density fix 256 -> 1024 px redoes the bake at 16x the pixels: the estimate must say so, not the 256 time
        r = self.val("(c, k)", Q + (
            "clean()\nto('unwrap')\na = G.asset.resolve('#Q')\nL = G.ledger.current()\n"
            "L.step(a.uid, 'unwrap')['time'] = 2.0\n"
            "L.asset(a.uid)['steps']['bake/normal/t'] = {'state': 'done', 'time': 30.0}\n"
            "w0 = max(r_['res'][0] for r_ in L.step(a.uid, 'unwrap')['data']['uv'].values())\n"
            "act = G.step.Action('unwrap', 'res', [w0 * 4, w0 * 4])\n"
            "k = G.checks.pixel_ratio(L.asset(a.uid)['steps'], act)\n"
            "c = G.checks._cost(a, G.checks.F('uv.density', 'warn', 'main', 'x', 'y', act), L)\n"))
        self.assertEqual(r[1], 16.0)
        self.assertRegex(r[0], r"^ \(redoes unwrap, bake at 16x the pixels: ~8 min\)$")

    def test_zero_scale_fires(self):
        r = self.val("has('xform.scale')", Q + "clean()\nbpy.data.objects['Box'].scale.z = 0.0\nto('plan')\n")
        self.assertEqual(r, ["xform.scale:Box"])

    def test_socket_scale_fires(self):
        r = self.val("(before, fix)", Q + (
            "clean()\ns = bpy.data.objects.new('SOCKET_Grip', None)\ncol.objects.link(s)\n"
            "s.parent = bpy.data.objects['Box']\ns.scale = (2.0, 2.0, 2.0)\nto('plan')\n"
            "before = has('xform.socket')\na = G.asset.resolve('#Q')\n"
            "f = [f for f in G.checks.run(a)[0] if f.id == 'xform.socket:SOCKET_Grip'][0]\n"
            "exec(f.fix)\nbpy.context.view_layer.update()\nfix = has('xform.socket')\n"))
        self.assertEqual(r, (["xform.socket:SOCKET_Grip"], []))

    def test_shade_flat_fires(self):
        r = self.val("has('shade.flat')", Q + (
            "clean()\nto('freeze')\nme = bpy.data.objects['Box_bake'].data\nfrom mathutils import Vector\n"
            "vn = [Vector() for v in me.vertices]\n"
            "for p in me.polygons:\n    for i in p.vertices:\n        vn[i] += p.normal\n"
            "me.normals_split_custom_set_from_vertices([v.normalized()[:] for v in vn])\nme.update()\n"))
        self.assertEqual(r, ["shade.flat:Box_bake"])

    def test_shade_flat_skips_tube_facets(self):
        r = self.val("(strip, default)", Q + (
            "box('Box')\ncyl('Can', 16, r=0.02, h=0.6)\nucx()\nto('freeze')\n"
            "G.checks.STRIP = 0.0\ntry:\n    strip = has('shade.flat')\nfinally:\n    G.checks.STRIP = 0.1\n"
            "default = has('shade.flat')\n"))
        self.assertEqual(r, (["shade.flat:Can_bake"], []))   # each side quad 6 % of the tube: a 1:75 strip

    def test_shade_faceted_fires(self):
        r = self.val("has('shade.faceted')", Q + (
            "clean()\nvb.asset('#Q', part_workflows={'Can': 'bevelbake'})\nvb.plan('#Q')\nvb.pivot('#Q')\n"
            "vb.hardsurface('#Q', angle=5)\nvb.freeze('#Q')\n"))
        self.assertEqual(r, ["shade.faceted:Can_bake"])

    def test_silhouette_fires(self):
        r = self.val("(has('sil.facets'), line)", Q + (
            "box('Box')\ncyl('Can', 8)\nucx()\nvb.asset('#Q', part_workflows={'Can': 'bevelbake'})\nvb.plan('#Q')\n"
            "vb.pivot('#Q')\nvb.hardsurface('#Q', angle=60)\nvb.freeze('#Q')\n"
            "line = next(f for f in G.checks.run(G.asset.resolve('#Q'))[0] if f.id.startswith('sil.facets')).fix\n"))
        self.assertEqual(r[0], ["sil.facets:Can_bake"])
        self.assertRegex(r[1], r"about \d+x segments")

    def test_tiny_bevel_info(self):
        r = self.val("[(f.id, f.severity) for f in G.checks.run(G.asset.resolve('#Q'))[0] if f.id.startswith('sil.tiny')]",
                     Q + "clean()\nvb.plan('#Q')\nvb.pivot('#Q')\nvb.hardsurface('#Q', width=0.0005)\nvb.freeze('#Q')\n")
        self.assertEqual(r, [("sil.tiny:Box", "info"), ("sil.tiny:Can", "info")])

    def test_budget_fires(self):
        r = self.val("has('budget.tris')", Q + "clean()\nvb.asset('#Q', tris_budget=10)\nto('freeze')\n")
        self.assertEqual(r, ["budget.tris:Q"])

    def test_name_fires(self):
        r = self.val("has('name.parts')", Q + "box('Box.001')\nucx()\nvb.plan('#Q')\n")
        self.assertEqual(r, ["name.parts:Box.001"])

    def test_collision_missing_fires(self):
        r = self.val("has('coll.missing')", Q + "box('Box')\nvb.plan('#Q')\n")
        self.assertEqual(r, ["coll.missing:SM_Q"])

    def test_colorspace_fires(self):
        # spec 16 "Farbräume": data maps in a colour space, colour maps as data; correct ones stay silent
        r = self.val("has('pbr.colorspace')", Q + (
            "clean()\nm = bpy.data.materials.new('MQ')\nm.use_nodes = True\nnt = m.node_tree\n"
            "bsdf = next(n for n in nt.nodes if n.type == 'BSDF_PRINCIPLED')\n"
            "def img(n, cs):\n    i = bpy.data.images.new(n, 4, 4)\n    i.colorspace_settings.name = cs\n"
            "    t = nt.nodes.new('ShaderNodeTexImage')\n    t.image = i\n    return t\n"
            "nt.links.new(img('Rough_srgb', 'sRGB').outputs['Color'], bsdf.inputs['Roughness'])\n"
            "nt.links.new(img('Metal_ok', 'Non-Color').outputs['Color'], bsdf.inputs['Metallic'])\n"
            "nt.links.new(img('Albedo_data', 'Non-Color').outputs['Color'], bsdf.inputs['Base Color'])\n"
            "nm = nt.nodes.new('ShaderNodeNormalMap')\n"
            "nt.links.new(img('Nrm_srgb', 'sRGB').outputs['Color'], nm.inputs['Color'])\n"
            "nt.links.new(nm.outputs['Normal'], bsdf.inputs['Normal'])\n"
            "bpy.data.objects['Box'].data.materials.append(m)\nvb.plan('#Q')\n"))
        self.assertEqual(r, ["pbr.colorspace:Albedo_data", "pbr.colorspace:Nrm_srgb", "pbr.colorspace:Rough_srgb"])

    def test_size_fires(self):
        r = self.val("has('size.plausible')", Q + "box('Box', (100.0, 100.0, 100.0))\nucx()\nvb.plan('#Q')\n")
        self.assertEqual(r, ["size.plausible:Q"])


class AssetLint(BlenderCase):
    def test_names_for_engines_and_files(self):
        r = self.val("sorted((f.id, f.severity) for f in G.checks.run(G.asset.resolve('#Q'))[0] if f.id.startswith('name.engine'))",
                     Q + "box('Box'); cyl('Can', 64)\n"
                     "s = bpy.data.objects.new('SOCKET_Top Handle', None); col.objects.link(s); s.parent = bpy.data.objects['Box']\n"
                     "vb.asset('#Q', merge={'Q_Body': ['Box', 'Can']}, texsets={'main body': ['Q_Body']})\nvb.plan('#Q')\n")
        self.assertEqual(r, [("name.engine:Q_Body", "info"), ("name.engine:SOCKET_Top Handle", "warn"),
                             ("name.engine:main body", "warn")])

    def test_unit_scale(self):
        self.addCleanup(self.ex, "bpy.context.scene.unit_settings.scale_length = 1.0", diff=False)
        r = self.val("has('units.scene')", Q + "bpy.context.scene.unit_settings.scale_length = 0.01\nclean()\nvb.plan('#Q')\n")
        self.assertEqual(r, ["units.scene:Scene"])

    def test_texture_size_budget(self):
        r = self.val("ftext('budget.res')", Q + "clean()\nto('freeze')\nvb.unwrap('#Q', res=3000, texel=100)\n")
        self.assertEqual(len(r), 1)
        self.assertIn("3000x3000 is not a power of two", r[0][2])
        self.assertIn("res=(2048, 2048)", r[0][3])

    def test_texture_size_above_platform_max(self):
        r = self.val("ftext('budget.res')", Q + "clean()\nvb.asset('#Q', platform='mobile')\nto('freeze')\n"
                     "vb.unwrap('#Q', res=4096, texel=100)\n")
        self.assertIn("4096x4096 > 2048 max for mobile", r[0][2])

    def test_texture_size_suggestion_is_a_power_of_two(self):  # halving 6000 gives 3000, which the next run flags again
        r = self.val("ftext('budget.res')", Q + "clean()\nvb.asset('#Q', platform='mobile')\nto('freeze')\n"
                     "vb.unwrap('#Q', res=6000, texel=100)\n")
        self.assertIn("6000x6000 > 2048 max for mobile", r[0][2])
        self.assertIn("res=(2048, 2048)", r[0][3])

    def test_tilted_pivot(self):
        r = self.val("ftext('xform.pivot_tilt')", Q + "import math\nclean()\n"
                     "bpy.data.objects['Box'].rotation_euler.x = math.radians(90)\nto('pivot')\n")
        self.assertEqual([x[0] for x in r], ["xform.pivot_tilt:SM_Q"])
        self.assertIn("90 deg off Z up", r[0][2])
        self.assertIn("vb.apply('Box', 'transforms')", r[0][3])
        self.assertEqual(self.val("has('xform.pivot_tilt')", Q + "import math\nclean()\n"
                                  "bpy.data.objects['Box'].rotation_euler.z = math.radians(30)\nto('pivot')\n"), [])


class Qa(BlenderCase):
    def test_qa_clean_one_line(self):
        r = self.val("vb.qa('#Crate')", CRATE + (
            "build_crate()\nfor s_ in ('plan', 'pivot', 'hardsurface', 'freeze', 'unwrap'):\n    getattr(vb, s_)('#Crate')\n"))
        self.assertRegex(r, r"^qa Crate: clean \(\d+ checks\); 4 wait for bake$")  # bake checks: tests/test_game_bake

    def test_qa_waits_for_steps(self):
        r = self.val("vb.qa('#Q')", Q + "clean()\nvb.plan('#Q')\n")
        self.assertIn("freeze", r.split("wait for ", 1)[1].split(", "))
        self.assertEqual(len(r.splitlines()), 1)

    def test_qa_bad_profile_one_line(self):
        r = self.val("(q1, q2)", Q + (
            "clean()\nto('unwrap')\nvb.asset('#Q', platform='moblie')\nq1 = vb.qa('#Q')\n"
            "vb.asset('#Q', platform='mobile', importance='heroo')\nq2 = vb.qa('#Q')\n"))
        self.assertEqual(r[0], "qa Q: unknown platform 'moblie' (did you mean: mobile)")
        self.assertTrue(r[1].startswith("qa Q: unknown importance 'heroo'"), r[1])

    def test_qa_followup_changes(self):
        r = self.val("(q1, q2, q3)", Q + (
            "clean()\nto('freeze')\nq1 = vb.qa('#Q')\nbk = bpy.data.objects['Box_bake']\n"
            "edit(bk, lambda bm: bm.verts.new((5.0, 5.0, 5.0)))\nq2 = vb.qa('#Q')\n"
            "edit(bk, lambda bm: bm.verts.remove(bm.verts[-1]))\nq3 = vb.qa('#Q')\n"))
        self.assertIn("clean", r[0])
        self.assertTrue(r[1].startswith("qa Q: new 1, fixed 0, left 0"), r[1])
        self.assertIn("topo.loose:Box_bake", r[1])
        self.assertIn("clean", r[2])
        self.assertIn("fixed 1", r[2])

    def test_qa_waive(self):
        r = self.val("(w, q)", Q + (
            "clean()\nto('freeze')\nedit(bpy.data.objects['Box_bake'], lambda bm: bm.verts.new((5.0, 5.0, 5.0)))\n"
            "vb.qa('#Q')\nw = vb.qa_waive('topo.loose:Box_bake', 'test vertex')\nq = vb.qa('#Q')\n"))
        self.assertEqual(r[0], "qa_waive topo.loose:Box_bake: waived (test vertex)")
        self.assertIn("clean", r[1])
        self.assertIn("1 waived", r[1])

    def test_qa_output_capped(self):
        r = self.val("q", Q + "for i in range(20):\n    box(f'B{i:02d}.001', loc=(i * 0.6, 0.0, 0.25))\nvb.plan('#Q')\nq = vb.qa('#Q')\n")
        lines = r.splitlines()
        self.assertTrue(lines[0].startswith("qa Q: 21 findings (21 warn)"), lines[0])
        self.assertLessEqual(len(lines), 12)
        self.assertLessEqual(len(r) / 4, 350)
        self.assertIn("more", lines[-1])

    def test_inspect_lists_every_open_finding(self):
        # the follow-up qa shows only the new finding; inspect qa:Q lists the left ones too, with fixes and waivers
        q1 = self.val("q1", Q + (
            "for i in range(20):\n    box(f'B{i:02d}.001', loc=(i * 0.6, 0.0, 0.25))\nvb.plan('#Q')\n"
            "q0 = vb.qa('#Q')\nvb.qa_waive('name.parts:B03.001', 'kept')\nbox('B99.001', loc=(0.0, 3.0, 0.25))\n"
            "vb.plan('#Q')\nq1 = vb.qa('#Q')\n"))
        t = self.c.call("inspect", target="qa:Q")["text"]
        lines = t.splitlines()
        self.assertTrue(q1.startswith("qa Q: new 1, fixed 0, left 20, 1 waived"), q1)
        self.assertTrue(lines[0].startswith("qa Q: 21 open (21 warn), 1 waived"), lines[0])
        self.assertNotIn("steps ran since", lines[0])
        self.assertEqual(sum(l.startswith("name.parts:") for l in lines), 20, t)
        self.assertIn("waived name.parts:B03.001: kept", lines)
        self.assertEqual(lines[1], "coll.missing:SM_Q: no collision: vb.collision('#Q') or add UCX_SM_Q_00")

    def test_inspect_qa_before_and_after_steps(self):
        r = self.val("(t0, t1)", Q + (
            "clean()\nt0 = G.checks.listing(G.asset.resolve('#Q'))\nto('freeze')\nvb.qa('#Q')\nvb.unwrap('#Q', res=256)\n"
            "t1 = G.checks.listing(G.asset.resolve('#Q'))\n"))
        self.assertEqual(r[0], "qa Q: not run yet (vb.qa('#Q'))")
        self.assertTrue(r[1].startswith("qa Q: clean; steps ran since the last vb.qa"), r[1])


UVQ = CRATE + """build_crate()
vb.asset('#Crate', res=512, texel=180)
for s_ in ('plan', 'pivot', 'hardsurface', 'freeze'):
    getattr(vb, s_)('#Crate')
a = G.asset.resolve('#Crate')
import numpy as np, math
from bpy_extras import mesh_utils
def uvs(name):
    d = bpy.data.objects[name].data.uv_layers.active.data
    x = np.empty(len(d) * 2)
    d.foreach_get('uv', x)
    return x.reshape(-1, 2)
def set_uvs(name, x):
    me = bpy.data.objects[name].data
    me.uv_layers.active.data.foreach_set('uv', np.asarray(x).ravel())
    me.update()
def island(name, k):
    me = bpy.data.objects[name].data
    isls = [sorted(li for p in f for li in me.polygons[p].loop_indices) for f in mesh_utils.mesh_linked_uv_islands(me)]
    return sorted(isls, key=min)[k]
def move_island(name, k, fn):
    x = uvs(name)
    li = island(name, k)
    x[li] = fn(x[li])
    set_uvs(name, x)
def uvfind(prefix='uv.'):
    return sorted(f.id for f in G.checks.run(a)[0] if f.id.startswith(prefix))
def stack(objs, mirror):
    crate_uvs(objs, 'A')
    o = next(x for x in objs if x.name.startswith('Body'))
    me = o.data
    co = np.array([tuple(o.matrix_world @ v.co) for v in me.vertices])
    lo, hi = co.min(axis=0), co.max(axis=0)
    uv = me.uv_layers.active
    for poly in me.polygons:
        n = o.matrix_world.to_3x3() @ poly.normal
        if int(np.argmax(np.abs(n))) != 0 or n[0] > 0:
            continue
        for li in poly.loop_indices:
            s, t = _st('+X' if mirror else '-X', co[me.loops[li].vertex_index], lo, hi)
            uv.data[li].uv = _cell_uv(DIRS.index('+X'), s, t)
def layout_mirror(objs):
    stack(objs, True)
def layout_twin(objs):
    stack(objs, False)
def layout_A(objs):
    crate_uvs(objs, 'A')
"""


class UvChecks(BlenderCase):
    def test_uv_clean_silent(self):
        self.assertEqual(self.val("uvfind()", UVQ + "vb.unwrap('#Crate')\n"), [])

    def test_uv_wait_for_unwrap(self):
        r = self.val("(uvfind(), G.checks.run(a)[1])", UVQ)
        self.assertEqual(r[0], [])
        self.assertIn("unwrap", r[1])

    def test_overlap_fires(self):
        r = self.val("uvfind('uv.overlap')", UVQ + (
            "vb.unwrap('#Crate')\nb0 = uvs('Body_bake')[island('Body_bake', 0)].min(axis=0)\n"
            "move_island('Body_bake', 1, lambda x: x - x.min(axis=0) + b0)\n"))
        self.assertIn("uv.overlap:Body_bake#0/Body_bake#1", r)

    def test_overlap_mirror_stack_silent(self):
        self.assertEqual(self.val("uvfind('uv.overlap')", UVQ + "vb.unwrap('#Crate', layout=layout_mirror)\n"), [])

    def test_overlap_same_winding_stack_fires(self):
        r = self.val("uvfind('uv.overlap')", UVQ + "vb.unwrap('#Crate', layout=layout_twin)\n")
        self.assertEqual(len(r), 1, r)
        self.assertTrue(r[0].startswith("uv.overlap:Body_bake#"), r)

    def test_outside_fires(self):
        r = self.val("uvfind('uv.outside')", UVQ + (
            "vb.unwrap('#Crate')\nmove_island('Body_bake', 2, lambda x: x + (1.2, 0.0))\n"))
        self.assertEqual(r, ["uv.outside:Body_bake"])

    def test_margin_fires(self):
        # layout A: cells 0.04 apart (20 px at 512); the Body +X island (cell 0) moves to 2 px from cell 1
        r = self.val("(uvfind('uv.margin'), uvfind('uv.overlap'))", UVQ + (
            "vb.unwrap('#Crate', layout=layout_A)\nx = uvs('Body_bake')\n"
            "k = next(k for k in range(9) if x[island('Body_bake', k)].min(axis=0).max() < 0.1)\n"
            "move_island('Body_bake', k, lambda y: y + (0.04 - 2.0 / 512, 0.0))\n"))
        self.assertEqual(r[1], [])
        self.assertEqual(len(r[0]), 1, r[0])
        self.assertTrue(r[0][0].startswith("uv.margin:Body_bake#"), r[0])

    def test_use_fires(self):
        r = self.val("uvfind('uv.use')", UVQ + (
            "vb.unwrap('#Crate')\nfor n in ('Body_bake', 'Bracket_bake', 'Lid_bake'):\n    set_uvs(n, uvs(n) * 0.5)\n"))
        self.assertEqual(r, ["uv.use:main"])

    def test_density_island_fires(self):
        r = self.val("uvfind('uv.density')", UVQ + (
            "vb.unwrap('#Crate')\nmove_island('Body_bake', 0, lambda x: (x - x.mean(axis=0)) * 0.5 + x.mean(axis=0))\n"))
        self.assertEqual(r, ["uv.density:main/islands"])

    def test_density_target_fires(self):
        r = self.val("uvfind('uv.density')", UVQ + "vb.unwrap('#Crate', texel=4096)\n")
        self.assertEqual(r, ["uv.density:main"])

    def test_hard_seam(self):
        r = self.val("(clean, uvfind('uv.hard_seam'))", UVQ + (
            "vb.asset('#Crate', workflow='bevelbake')\n"
            "for s_ in ('plan', 'pivot', 'hardsurface', 'freeze', 'unwrap'):\n    getattr(vb, s_)('#Crate')\n"
            "clean = uvfind('uv.hard_seam')\no = bpy.data.objects['Body_bake']\n"
            "co = np.array([tuple(v.co) for v in o.data.vertices])\nlv = np.array([l.vertex_index for l in o.data.loops])\n"
            "set_uvs('Body_bake', (co[lv][:, [0, 2]] - co.min(axis=0)[[0, 2]]) / np.ptp(co, axis=0)[[0, 2]])\n"))
        self.assertEqual(r[0], [])
        self.assertEqual(r[1], ["uv.hard_seam:Body_bake"])

    def test_crate_layout_A_clean(self):
        # layout A: one cell per face direction, so densities differ ~10x between islands (uv.density reports that)
        r = self.val("[i for i in uvfind() if not i.startswith('uv.density')]", UVQ + "vb.unwrap('#Crate', layout=layout_A)\n")
        self.assertEqual(r, [])


class GltfValidator(BlenderCase):
    """gltf.valid: the Khronos validator (a fake script) on the published Godot GLB."""

    def setUp(self):
        super().setUp()
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.exe = make_exe(self.d)
        self.out = os.path.join(self.d, "export")
        os.makedirs(self.out)
        with open(os.path.join(self.out, "Q.glb"), "wb") as f:
            f.write(b"glTF")
        self.addCleanup(self.ex, "import os\nfor k in ('VIBEBLEND_GLTF_VALIDATOR', 'FAKE_GLTF_MODE'): os.environ.pop(k, None)",
                        diff=False)
        self.ex(Q + "clean()\nvb.plan('#Q')\n")

    def env(self, exe, mode=None):
        self.ex("import os\n" + (f"os.environ['VIBEBLEND_GLTF_VALIDATOR'] = {exe!r}\n" if exe else "")
                + (f"os.environ['FAKE_GLTF_MODE'] = {mode!r}\n" if mode else ""), diff=False)

    def publish(self):
        self.ex(f"L_ = G.ledger.current()\nL_.asset(G.asset.resolve('#Q').uid)['steps']['export/godot'] = "
                f"{{'state': 'done', 'data': {{'out': {self.out!r}, 'files': {{'Q.glb': 'h1'}}}}}}", diff=False)

    def test_errors_become_one_finding(self):
        self.env(self.exe, "errors")
        self.assertEqual(self.val("ftext('gltf.valid')"), [])
        self.publish()
        r = self.val("ftext('gltf.valid')")
        self.assertEqual(len(r), 1, r)
        self.assertEqual((r[0][0], r[0][1]), ("gltf.valid:Q.glb", "error"))
        self.assertTrue(r[0][2].startswith("glTF Validator 2.0.0-dev.3.10-fake: 2 errors, 1 warning; "
                                           "first ACCESSOR_MIN_MISMATCH at /accessors/3/min"), r[0][2])
        self.assertTrue(r[0][3].startswith("report: "), r[0][3])

    def test_warnings_only_warn(self):
        self.env(self.exe, "warnings")
        self.publish()
        r = self.val("ftext('gltf.valid')")
        self.assertEqual((r[0][1], r[0][2]), ("warn", "glTF Validator 2.0.0-dev.3.10-fake: 0 errors, 1 warning; "
                                                      "first UNUSED_OBJECT at /textures/0"))

    def test_not_installed_is_silent(self):
        self.publish()
        empty = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, empty, True)
        # PATH is restored in finally: the value is read inside one exec
        r = self.val("res_", "import os\nold_ = os.environ['PATH']\nos.environ['PATH'] = " + repr(empty) + "\n"
                     "os.environ.pop('VIBEBLEND_GLTF_VALIDATOR', None)\n"
                     + "try:\n    res_ = ftext('gltf.valid')\nfinally:\n    os.environ['PATH'] = old_\n")
        self.assertEqual(r, [])

    def test_broken_validator_is_info(self):
        self.publish()
        missing = os.path.join(self.d, "nope", "gltf_validator")
        self.env(missing)
        r = self.val("ftext('gltf.valid')")
        self.assertEqual(r, [("gltf.valid:Q.glb", "info",
                              f"glTF Validator could not check it: VIBEBLEND_GLTF_VALIDATOR: no file {missing}", None)])
        self.env(self.exe, "garbage")
        r = self.val("ftext('gltf.valid')")
        self.assertEqual((r[0][1], r[0][2].endswith("exit 3: Segmentation fault")), ("info", True), r)


if __name__ == "__main__":
    unittest.main()
