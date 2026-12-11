"""Pipeline steps on the test crate: VIBEBLEND_BLENDER=... python -m unittest tests.test_game_pipeline -v"""
import math
import os
import tempfile
import unittest

from tests._blender import G, BlenderCase

FIXTURE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "crate.py")
CRATE = G + f"exec(open({FIXTURE!r}, encoding='utf-8').read())\nimport bpy\n"
# stage-1 bakes stay AO only (maps=['ao']): their lines and timings do not grow with the stage-3 default maps
CRATE += ("_build_crate = build_crate\n"
          "def build_crate(*a_, **k_):\n    r_ = _build_crate(*a_, **k_)\n    vb.asset('#Crate', maps=['ao'])\n    return r_\n")
# triangulated world-space copies of the parts (stand-ins for bake meshes before the freeze step exists)
BAKE_COPIES = (
    "import bmesh\nbuild_crate()\nobjs = []\n"
    "for n in ('Body', 'Bracket', 'Lid'):\n"
    "    src = bpy.data.objects[n]\n    me = src.data.copy()\n    me.transform(src.matrix_world)\n"
    "    bm = bmesh.new(); bm.from_mesh(me); bmesh.ops.triangulate(bm, faces=bm.faces); bm.to_mesh(me); bm.free()\n"
    "    o = bpy.data.objects.new(n + '_bake', me); bpy.context.collection.objects.link(o); objs.append(o)\n")


class Fixture(BlenderCase):
    def test_fixture_deterministic(self):
        d1, d2 = tempfile.mkdtemp(), tempfile.mkdtemp()
        r = self.val("(g1 == g2, t1 == t2, sorted(info['parts']), info['groups'])", CRATE + (
            "def geo():\n    return {n: G.facets.geometry(bpy.data.objects[n].data) for n in ('Body', 'Bracket', 'Lid')}\n"
            "info = build_crate()\ng1 = geo()\n"
            f"t1 = {{k: G.facets.file(p) for k, p in crate_textures({d1!r})['files'].items()}}\n"
            "vb.clear()\ninfo = build_crate()\ng2 = geo()\n"
            f"t2 = {{k: G.facets.file(p) for k, p in crate_textures({d2!r})['files'].items()}}\n"))
        self.assertEqual(r, (True, True, ["Body", "Bracket", "Lid"], {"body": ["Body", "Bracket"], "lid": ["Lid"]}))

    def test_fixture_layout(self):
        r = self.val("(round(body.dimensions.z, 3), round(lid.matrix_world.translation.z - lid.dimensions.z / 2, 3), "
                     "hinge.parent.name, sock.parent.name, [s.material.name for s in br.material_slots], "
                     "vb.asset('#Crate'))",
                     CRATE + "build_crate()\nbody, lid, br = (bpy.data.objects[n] for n in ('Body', 'Lid', 'Bracket'))\n"
                             "hinge, sock = bpy.data.objects['Hinge'], bpy.data.objects['SOCKET_Handle']")
        self.assertEqual(r, (0.5, 0.5, "Lid", "Body", ["Steel"], "asset Crate: 3 parts, 2 groups, merge 2 meshes"))

    def test_fixture_uv_layouts(self):
        r = self.val("(in_range, changed_parts, lu_a, lu_b)", CRATE + BAKE_COPIES + (
            "def uvs():\n    return {o.name: [tuple(round(c, 5) for c in d.uv) for d in o.data.uv_layers.active.data] for o in objs}\n"
            "lu_a = tuple(round(c, 4) for c in crate_uvs(objs, 'A')['logo_uv'])\nA = uvs()\n"
            "lu_b = tuple(round(c, 4) for c in crate_uvs(objs, 'B')['logo_uv'])\nB = uvs()\n"
            "in_range = all(0 <= c <= 1 for v in A.values() for uv in v for c in uv)\n"
            "changed_parts = sorted(n for n in A if A[n] != B[n])"))
        self.assertTrue(r[0])
        self.assertEqual(r[1], ["Body_bake"])
        self.assertEqual(r[2], (0.74, 0.0704))
        self.assertNotEqual(r[2], r[3])


ST = "lambda key: G.status.state(G.asset.resolve('#Crate'), key)"


class Geometry(BlenderCase):
    def test_plan_conflict_mixed_groups(self):
        r = self.val("(r, state('plan'), len(G.asset.resolve('#Crate').generated()))",
                     CRATE + f"state = {ST}\nbuild_crate()\nvb.asset('#Crate', merge='all')\nr = vb.plan('#Crate')")
        self.assertIn("conflict", r[0])
        self.assertIn("SM_Crate mixes groups body, lid", r[0])
        self.assertEqual(r[1:], ("conflict", 0))

    def test_plan_ok(self):
        r = self.val("(r, m['SM_Crate_Lid']['pivot'], len(m['SM_Crate_Body']['collision']), len(m['SM_Crate_Lid']['sockets']), "
                     "sorted(p['group'] for p in d['parts'].values()), list(d['texsets']))",
                     CRATE + "build_crate()\nr = vb.plan('#Crate')\na = G.asset.resolve('#Crate')\n"
                             "d = G.ledger.current().step(a.uid, 'plan')['data']\nm = d['meshes']")
        self.assertEqual(r, ("plan Crate: 3 parts (3 midpoly), 2 groups, 2 meshes, 1 texset, target 1024 px/m, res auto",
                             "Hinge", 1, 1,
                             ["body", "body", "lid"], ["main"]))

    def test_plan_unknown_part_in_group(self):
        r = self.val("vb.plan('#Crate')", CRATE + "build_crate()\n"
                     "vb.asset('#Crate', rigid_groups={'body': ['Body', 'Bracket'], 'lid': ['Lid', 'Ghost']})")
        self.assertIn("Ghost", r)

    def test_hardsurface_idempotent(self):
        r = self.val("(r1, r2, {n: sorted(m.type for m in bpy.data.objects[n].modifiers) for n in ('Body', 'Bracket', 'Lid')}, "
                     "round(bpy.data.objects['Body'].modifiers['VB_Bevel'].width, 4), "
                     "round(bpy.data.objects['Bracket'].modifiers['VB_Bevel'].width, 4))",
                     CRATE + "build_crate()\nvb.plan('#Crate')\nr1 = vb.hardsurface('#Crate')\nr2 = vb.hardsurface('#Crate')")
        # size_rule v2: Body 1.5 % of its middle edge (9 mm), Bracket 4 px at the first-person camera (3.9 mm)
        self.assertTrue(r[0].startswith("hardsurface Crate: 3 parts, bevel 3.91-9mm x2-3, +"), r[0])
        self.assertEqual(r[1], "hardsurface Crate: unchanged")
        mods = ["BEVEL", "NODES", "WEIGHTED_NORMAL"]
        self.assertEqual(r[2], {"Body": mods, "Bracket": mods, "Lid": mods})
        self.assertEqual(r[3:], (0.009, 0.0039))

    def test_flat_faces_keep_flat_normals(self):
        # face strength: a vertex on the border of a flat face takes its normal from that face alone. By face area
        # the bracket's 3.9 mm chamfer tilted its 40 and 80 mm sides by up to 1.9 degrees (a gradient on the steel)
        r = self.val("(fs, worst)", CRATE + (
            "import numpy as np\nbuild_crate()\nvb.plan('#Crate')\nvb.hardsurface('#Crate')\nvb.freeze('#Crate')\n"
            "bv = bpy.data.objects['Bracket'].modifiers\n"
            "fs = (bv['VB_Bevel'].face_strength_mode, bv['VB_WeightedNormal'].use_face_influence)\n"
            "ctx = G.checks.QaCtx(G.asset.resolve('#Crate'))\nworst = {}\n"
            "for u, o in ctx.bakes():\n"
            "    A = ctx.arrays(o)\n    _e, f1, f2, dih, _s = A.manifold_info()\n"
            "    lab = G.checks.regions(A.np, f1[dih < 1.0], f2[dih < 1.0])\n"
            "    big = np.bincount(lab, weights=A.pa, minlength=A.np)[lab] >= 0.05 * A.pa.sum()\n"
            "    mx = np.zeros(A.np)\n    np.maximum.at(mx, A.lp, G.checks.angle(A.cn, A.pn[A.lp]))\n"
            "    worst[o.name] = float(mx[big].max())\n"))
        self.assertEqual(r[0], ("FSTR_ALL", True))
        self.assertEqual(sorted(r[1]), ["Body_bake", "Bracket_bake", "Lid_bake"])
        self.assertTrue(all(w < 0.1 for w in r[1].values()), r)  # degrees, between corner and face normals

    def test_freeze_triangulated_and_normals_preserved(self):
        r = self.val("(r, tri_only, hidden, worst < 1e-3, round(bb.matrix_world.translation.length, 6))", CRATE + (
            "import math\nfrom mathutils import Vector\n"
            "build_crate()\nvb.plan('#Crate')\nvb.hardsurface('#Crate')\nr = vb.freeze('#Crate')\n"
            "bb = bpy.data.objects['Body_bake']\nbody = bpy.data.objects['Body']\n"
            "tri_only = all(len(p.vertices) == 3 for p in bb.data.polygons)\nhidden = not bb.visible_get()\n"
            "dg = bpy.context.evaluated_depsgraph_get()\nev = body.evaluated_get(dg)\nem = ev.to_mesh()\n"
            "src = {}\nmw = body.matrix_world\nn3 = mw.to_3x3().inverted().transposed()\n"
            "for l in em.loops:\n"
            "    p = tuple(round(c, 4) for c in mw @ em.vertices[l.vertex_index].co)\n"
            "    src.setdefault(p, []).append((n3 @ em.corner_normals[l.index].vector).normalized())\n"
            "worst = 0.0\n"
            "for l in bb.data.loops:\n"
            "    p = tuple(round(c, 4) for c in bb.matrix_world @ bb.data.vertices[l.vertex_index].co)\n"
            "    n = bb.matrix_world.to_3x3() @ bb.data.corner_normals[l.index].vector\n"
            "    worst = max(worst, min(n.angle(s) for s in src[p]))\n"
            "ev.to_mesh_clear()"))
        self.assertTrue(r[0].startswith("freeze Crate: 3 bake meshes, "), r[0])
        # rigid placement: the bake mesh keeps the part's location/rotation as object transform (scale is applied)
        self.assertEqual(r[1:], (True, True, True, 0.25))

    def test_freeze_applies_scale_keeps_rigid_transform(self):
        r = self.val("(tuple(round(c, 4) for c in bb.scale), round(bb.dimensions.x, 4), outward)", CRATE + (
            "build_crate()\nbody = bpy.data.objects['Body']\nbody.scale = (2.0, 1.0, -1.0)\n"
            "vb.plan('#Crate')\nvb.hardsurface('#Crate')\nvb.freeze('#Crate')\nbb = bpy.data.objects['Body_bake']\n"
            "mw = bb.matrix_world\nc = sum((mw @ v.co for v in bb.data.vertices), mw @ bb.data.vertices[0].co * 0) / len(bb.data.vertices)\n"
            "outward = all((mw.to_3x3() @ p.normal).dot(mw @ p.center - c) > 0 for p in bb.data.polygons)"))
        self.assertEqual(r, ((1.0, 1.0, 1.0), 2.0, True))

    def test_object_scale_keeps_bevel_in_metres(self):
        # the same world shape once as mesh data, once as half-size data with object scale 2: the same bake mesh
        r = self.val("(len(c1) == len(c2), float(np.abs(c1 - c2).max()), f2, r2)", CRATE + (
            "import numpy as np\nfrom mathutils import Matrix\n"
            "def coords():\n"
            "    bb = bpy.data.objects['Body_bake']\n    mw = np.array(bb.matrix_world)\n"
            "    co = np.array([tuple(v.co) + (1.0,) for v in bb.data.vertices]) @ mw.T\n"
            "    co = np.round(co[:, :3], 5)\n    return co[np.lexsort(co.T[::-1])]\n"
            "build_crate()\nvb.plan('#Crate')\nvb.hardsurface('#Crate')\nvb.freeze('#Crate')\nc1 = coords()\n"
            "body = bpy.data.objects['Body']\nbody.data.transform(Matrix.Diagonal((0.5, 1.0, 1.0, 1.0)))\n"
            "body.scale = (2.0, 1.0, 1.0)\nvb.hardsurface('#Crate')\nr2 = vb.freeze('#Crate')\nc2 = coords()\n"
            "a = G.asset.resolve('#Crate')\nf2 = [f.id for f in G.checks.run(a)[0] if f.id.startswith('shade.')]\n"))
        self.assertEqual(r[0], True, r)
        self.assertLess(r[1], 1e-4, r)
        self.assertEqual(r[2], [], r)
        self.assertTrue(r[3].startswith("freeze Crate: 3 bake meshes"), r)

    def test_chamfer_capped_by_thin_plate(self):
        # a 6 mm plate joined to a 20 mm block (the toolbox clasp): the bounding box is 26 mm thin, but chamfers from
        # both faces of the plate meet on its 6 mm edges; wider than 3 mm they fold them into faces of no area
        r = self.val("(round(hs.corner_edge(clasp) * 1000, 3), round(hs.size_rule(clasp) * 1000, 3), "
                     "round(hs.corner_edge(box) * 1000, 3), hs.corner_edge(can) == math.inf)", G + (
                         "import bpy, bmesh, math\nfrom mathutils import Matrix\n"
                         "hs = sys.modules[G.__name__ + '.steps.hardsurface']\n"
                         "def obj(name, *shapes):\n"
                         "    b = bmesh.new()\n"
                         "    for loc, size in shapes:\n"
                         "        bmesh.ops.create_cube(b, size=1.0, matrix=Matrix.LocRotScale(loc, None, size))\n"
                         "    me = bpy.data.meshes.new(name)\n    b.to_mesh(me)\n    b.free()\n"
                         "    o = bpy.data.objects.new(name, me)\n    bpy.context.collection.objects.link(o)\n"
                         "    return o\n"
                         "clasp = obj('Clasp', ((0, 0, 0), (0.3, 0.006, 0.2)), ((0, 0.013, 0), (0.03, 0.02, 0.03)))\n"
                         "box = obj('Box', ((0, 0, 0), (0.3, 0.2, 0.1)))\n"
                         "b = bmesh.new()\n"
                         "bmesh.ops.create_cone(b, cap_ends=True, segments=32, radius1=0.05, radius2=0.05, depth=0.2)\n"
                         "me = bpy.data.meshes.new('Can')\nb.to_mesh(me)\nb.free()\n"
                         "can = bpy.data.objects.new('Can', me)\nbpy.context.collection.objects.link(can)\n"))
        # 1.5 % of the 200 mm middle edge is 3 mm; 0.3 of the 6 mm plate edge keeps 1.8 mm. Smooth rims: no corners
        self.assertEqual(r, (6.0, 1.8, 100.0, True))

    def test_freeze_realizes_geometry_nodes_instances(self):
        # bolts on points (Instance on Points) are geometry the viewport shows: the bake mesh holds them as mesh,
        # the source keeps its stack, and editing the referenced bolt object makes freeze stale
        r = self.val("(n_inst, t_bake == t_eval, t_bake > t_plain, ymin < -0.355, 'VB_Realize' in br.modifiers, "
                     "r2, s3, r3)", CRATE + (
            "build_crate()\nbr = bpy.data.objects['Bracket']\n"
            "bolt = bpy.data.objects.new('Bolt', bpy.data.meshes.new('Bolt'))\n"
            "import bmesh\nbm = bmesh.new(); bmesh.ops.create_cube(bm, size=0.02); bm.to_mesh(bolt.data); bm.free()\n"
            "ng = bpy.data.node_groups.new('Bolts', 'GeometryNodeTree')\n"
            "ng.interface.new_socket('Geometry', in_out='INPUT', socket_type='NodeSocketGeometry')\n"
            "ng.interface.new_socket('Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')\n"
            "n, l = ng.nodes, ng.links\ngi, go = n.new('NodeGroupInput'), n.new('NodeGroupOutput')\n"
            "line = n.new('GeometryNodeMeshLine')\nline.inputs['Count'].default_value = 4\n"
            "line.inputs['Start Location'].default_value = (-0.3, -0.03, 0.0)\n"
            "line.inputs['Offset'].default_value = (0.2, 0.0, 0.0)\n"
            "info = n.new('GeometryNodeObjectInfo')\ninfo.inputs['Object'].default_value = bolt\n"
            "iop = n.new('GeometryNodeInstanceOnPoints')\njoin = n.new('GeometryNodeJoinGeometry')\n"
            "l.new(line.outputs['Mesh'], iop.inputs['Points'])\nl.new(info.outputs['Geometry'], iop.inputs['Instance'])\n"
            "l.new(gi.outputs['Geometry'], join.inputs['Geometry'])\nl.new(iop.outputs['Instances'], join.inputs['Geometry'])\n"
            "l.new(join.outputs['Geometry'], go.inputs['Geometry'])\n"
            "dg = bpy.context.evaluated_depsgraph_get()\nt_plain = G.steps.hardsurface._tris(br, dg)\n"
            "m = br.modifiers.new('Bolts', 'NODES')\nm.node_group = ng\nbpy.context.view_layer.update()\n"
            "n_inst = len(G.realize.instances(br))\n"
            "vb.plan('#Crate')\nvb.hardsurface('#Crate')\nvb.freeze('#Crate')\n"
            "bb = bpy.data.objects['Bracket_bake']\nt_bake = len(bb.data.polygons)\n"
            "t_eval = G.steps.hardsurface._tris(br, bpy.context.evaluated_depsgraph_get())\n"
            "ymin = min((bb.matrix_world @ v.co).y for v in bb.data.vertices)\n"
            "r2 = vb.freeze('#Crate')\n"
            "bolt.data.vertices[0].co.x += 0.005\nbolt.data.update()\nbpy.context.view_layer.update()\n"
            "s3 = G.status.state(G.asset.resolve('#Crate'), 'freeze')\nvb.hardsurface('#Crate')\nr3 = vb.freeze('#Crate')\n"))
        self.assertEqual(r[:5], (4, True, True, True, False), r)
        self.assertEqual(r[5], "freeze Crate: unchanged", r)
        self.assertEqual(r[6], "stale", r)
        self.assertTrue(r[7].startswith("freeze Crate: 3 bake meshes"), r)

    def test_freeze_realizes_collection_instances(self):
        # empties below a part that instance a collection are baked with the part where the viewport shows them
        # (a non-uniform part scale under a rotated empty is a shear); one below no part is reported by plan
        r = self.val("(worst < 1e-4, len(want), extra, 'Loose instances collection' in p, r2, s3, ng_left)", CRATE + (
            "import bmesh\nfrom mathutils import Matrix, kdtree\n"
            "build_crate()\nbr = bpy.data.objects['Bracket']\ncoll = bpy.data.collections['Crate']\n"
            "lib = bpy.data.collections.new('BoltLib')\n"
            "src = bpy.data.objects.new('BoltSrc', bpy.data.meshes.new('BoltSrc'))\n"
            "bm = bmesh.new(); bmesh.ops.create_cube(bm, size=0.02); bm.to_mesh(src.data); bm.free()\n"
            "lib.objects.link(src)\nsrc.location = (5.0, 0.0, 0.0)\nlib.instance_offset = (5.0, 0.0, 0.0)\n"
            "br.scale = (1.0, 1.0, 1.5)\nbpy.context.view_layer.update()\nes = []\n"
            "for k, x in enumerate((-0.3, 0.3)):\n"
            "    e = bpy.data.objects.new(f'Bolt{k}', None); coll.objects.link(e)\n"
            "    e.instance_type = 'COLLECTION'; e.instance_collection = lib; e.parent = br\n"
            "    e.matrix_world = Matrix.Translation((x, -0.35, 0.25)) @ Matrix.Rotation(0.7, 4, 'Z'); es.append(e)\n"
            "loose = bpy.data.objects.new('Loose', None); coll.objects.link(loose)\n"
            "loose.instance_type = 'COLLECTION'; loose.instance_collection = lib; loose.location = (0.0, 0.0, 2.0)\n"
            "bpy.context.view_layer.update()\ndg = bpy.context.evaluated_depsgraph_get()\n"
            "want = [i.matrix_world @ v.co for i in dg.object_instances if i.is_instance and i.parent is not None\n"
            "        and i.parent.original in es for v in i.object.data.vertices]\n"
            "p = vb.plan('#Crate')\nvb.hardsurface('#Crate')\nvb.freeze('#Crate')\n"
            "bb = bpy.data.objects['Bracket_bake']\nco = [bb.matrix_world @ v.co for v in bb.data.vertices]\n"
            "kd = kdtree.KDTree(len(co))\n"
            "for k, c in enumerate(co):\n    kd.insert(c, k)\n"
            "kd.balance()\nworst = max(kd.find(w)[2] for w in want)\n"
            "extra = sum(1 for c in co if (c - loose.matrix_world.translation).length < 0.1)\n"
            "r2 = vb.freeze('#Crate')\n"
            "es[0].location.x += 0.01\nbpy.context.view_layer.update()\n"
            "s3 = G.status.state(G.asset.resolve('#Crate'), 'freeze')\n"
            "ng_left = [g.name for g in bpy.data.node_groups if g.name.startswith('VB_Collections')]\n"))
        self.assertEqual(r[:4], (True, 16, 0, True), r)
        self.assertEqual(r[4:], ("freeze Crate: unchanged", "stale", []), r)

    def test_freeze_rerun_unchanged(self):
        self.assertEqual(self.val("vb.freeze('#Crate')", CRATE + "build_crate()\nvb.plan('#Crate')\nvb.hardsurface('#Crate')\n"
                                                                "vb.freeze('#Crate')"), "freeze Crate: unchanged")

    def test_freeze_needs_hardsurface(self):
        self.assertIn("needs hardsurface", self.val("vb.freeze('#Crate')", CRATE + "build_crate()\nvb.plan('#Crate')"))

    def test_segments_auto_from_profile(self):
        r = self.val("(segs, exp, segs3, line)", CRATE + (
            "import math\nbuild_crate()\nvb.asset('#Crate', distance_m=0.2)\nvb.plan('#Crate')\n"
            "line = vb.hardsurface('#Crate')\n"
            "b = bpy.data.objects['Body']\nm = b.modifiers['VB_Bevel']\nsegs = m.segments\n"
            "exp = G.profile.segments_for(m.width, math.pi / 2, G.asset.resolve('#Crate').config)\n"
            "vb.hardsurface('#Crate', segments=3)\nsegs3 = b.modifiers['VB_Bevel'].segments\n"))
        self.assertEqual(r[:3], (6, 6, 3))
        # the bracket's 1.2 mm (1.5 % of its 80 mm side; 4 px at 0.2 m are less) needs 2 segments, the body's 9 mm 6
        self.assertRegex(r[3], r"^hardsurface Crate: 3 parts, bevel 1.2-9mm x2-6, \+[0-9.k]+ tris$")

    def test_bevelbake_smoothing_only(self):
        r = self.val("(kinds, round(rad, 4), line)", CRATE + (
            "build_crate()\nvb.asset('#Crate', part_workflows={'Lid': 'bevelbake'})\nvb.plan('#Crate')\n"
            "line = vb.hardsurface('#Crate')\nlid = bpy.data.objects['Lid']\n"
            "kinds = sorted(m.type for m in lid.modifiers if m.name.startswith('VB_'))\n"
            "rad = G.ledger.current().step(G.asset.resolve('#Crate').uid, 'hardsurface')['data']['bevel'][G.ids.uid(lid)]\n"))
        self.assertEqual(r[:2], (["NODES"], 0.009))
        self.assertIn("1 bevelbake r 9mm", r[2])

    def test_workflow_switch_removes_bevel(self):
        r = self.val("(after, back, line)", CRATE + (
            "build_crate()\nvb.plan('#Crate')\nvb.hardsurface('#Crate')\nlid = bpy.data.objects['Lid']\n"
            "names = lambda: sorted(m.name for m in lid.modifiers if m.name.startswith('VB_'))\n"
            "vb.asset('#Crate', part_workflows={'Lid': 'bevelbake'})\nvb.plan('#Crate')\n"
            "line = vb.hardsurface('#Crate')\nafter = names()\nvb.rollback('#Crate')\nback = names()\n"))
        self.assertEqual(r[0], ["VB_Smooth"])
        self.assertEqual(r[1], ["VB_Bevel", "VB_Smooth", "VB_WeightedNormal"])
        self.assertNotIn("edited", r[2])

    def test_highlow_smoothing_only(self):
        r = self.val("(kinds, line)", CRATE + (
            "build_crate()\nvb.asset('#Crate', part_workflows={'Bracket': 'highlow'})\nvb.plan('#Crate')\n"
            "line = vb.hardsurface('#Crate')\n"
            "kinds = sorted(m.type for m in bpy.data.objects['Bracket'].modifiers if m.name.startswith('VB_'))\n"))
        self.assertEqual(r[0], ["NODES"])
        self.assertIn("1 highlow smooth", r[1])


PAIR = CRATE + (
    f"state = {ST}\nbuild_crate()\ncol = bpy.data.collections['Crate']\n"
    "add = lambda n: vb.mesh('cube', n, coll=col)\nuid = lambda n: G.ids.uid(bpy.data.objects[n])\n"
    "def part(n):\n"
    "    a_ = G.asset.resolve('#Crate')\n"
    "    return G.ledger.current().step(a_.uid, 'plan')['data']['parts'][uid(n)]\n")


class Pairing(BlenderCase):
    def test_pairs_by_convention(self):
        r = self.val("(line, d['high'] == uid('Body_high'), d['floaters'] == [uid('Body_high_screws')], "
                     "d['cage'] == uid('Body_cage'), d['high_source'], len(G.asset.resolve('#Crate').parts))", PAIR + (
                         "for n in ('Body_high', 'Body_high_screws', 'Body_cage'):\n    add(n)\n"
                         "vb.asset('#Crate', part_workflows={'Body': 'highlow'})\nline = vb.plan('#Crate')\n"
                         "d = part('Body')\n"))
        self.assertIn("1 floater", r[0])
        self.assertEqual(r[1:], (True, True, True, "authored", 3))

    def test_pairs_explicit(self):
        r = self.val("(d['high'] == uid('BodyDetail'), d['floaters'] == [uid('Screw')], d['high_source'], "
                     "sorted(p.name for p in G.asset.resolve('#Crate').parts))", PAIR + (
                         "add('BodyDetail')\nadd('Screw')\n"
                         "vb.asset('#Crate', part_workflows={'Body': 'highlow'}, "
                         "pairs={'Body': {'high': 'BodyDetail', 'floaters': ['Screw']}})\nvb.plan('#Crate')\n"
                         "d = part('Body')\n"))
        self.assertEqual(r, (True, True, "authored", ["Body", "Bracket", "Lid"]))

    def test_orphan_high_reported(self):
        r = self.val("(line, state('plan'))", PAIR + "add('Bdy_high')\nline = vb.plan('#Crate')\n")
        self.assertIn("Bdy_high: no part 'Bdy'", r[0])
        self.assertIn("did you mean: Body", r[0])
        self.assertEqual(r[1], "failed")

    def test_highlow_without_high_is_auto(self):
        r = self.val("(d['high_source'], d['high'])", PAIR + (
            "vb.asset('#Crate', part_workflows={'Lid': 'highlow'})\nvb.plan('#Crate')\nd = part('Lid')\n"))
        self.assertEqual(r, ("auto", None))

    def test_high_ignored_for_midpoly_warns(self):
        r = self.val("(line, part('Body')['high'])", PAIR + "add('Body_high')\nline = vb.plan('#Crate')\n")
        self.assertIn("warn: Body_high ignored: Body is midpoly", r[0])
        self.assertIsNone(r[1])

    def test_unknown_workflow(self):
        r = self.val("(line, state('plan'))", PAIR + (
            "vb.asset('#Crate', part_workflows={'Lid': 'bevel'})\nline = vb.plan('#Crate')\n"))
        self.assertIn("did you mean: bevelbake", r[0])
        self.assertEqual(r[1], "failed")

    def test_plan_reports_profile_errors(self):
        r = self.val("(line, state('plan'))", PAIR + (
            "vb.asset('#Crate', camera='ortho_2_5d', view_height_m=0)\nline = vb.plan('#Crate')\n"))
        self.assertIn("view_height_m must be > 0", r[0])
        self.assertEqual(r[1], "failed")


HL = PAIR + (
    "from mathutils import Vector\n"
    "tris = lambda o: sum(len(p.vertices) - 2 for p in o.data.polygons)\n"
    "bb = lambda o: [tuple(o.matrix_world @ Vector(c)) for c in (o.bound_box[0], o.bound_box[6])]\n"
    "def dup(src, name):\n"
    "    o = bpy.data.objects[src].copy()\n    o.data = o.data.copy()\n"
    "    for k in list(o.keys()):\n        del o[k]\n"
    "    o.name = name\n    col.objects.link(o)\n    return o\n"
    "def human(fn):\n"
    "    G.protect.runtime.in_call = False\n    fn()\n    bpy.context.view_layer.update()\n"
    "    G.protect.runtime.in_call = True\n"
    "def lid_highlow():\n"
    "    vb.asset('#Crate', part_workflows={'Lid': 'highlow'})\n    vb.plan('#Crate')\n")


ROCK = (  # a dense, bumpy rock as the source of a highlow part (20480 triangles)
    "import bmesh, math\nbm = bmesh.new()\nbmesh.ops.create_icosphere(bm, subdivisions=6, radius=0.2)\n"
    "for v in bm.verts:\n"
    "    v.co *= 1.0 + 0.08 * math.sin(15.0 * v.co.x) * math.cos(10.0 * v.co.z)\n"
    "me = bpy.data.meshes.new('Rock')\nbm.to_mesh(me)\nbm.free()\n"
    "rock = bpy.data.objects.new('Rock', me)\nrock.location = (1.2, 0.0, 0.2)\ncol.objects.link(rock)\n"
    "vb.asset('#Crate', part_workflows={'Rock': 'highlow'}, rigid_groups={'body': ['Body', 'Bracket', 'Rock'], "
    "'lid': ['Lid']}, merge={'SM_Crate_Body': ['Body', 'Bracket', 'Rock'], 'SM_Crate_Lid': ['Lid']})\n"
    "vb.plan('#Crate')\nvb.hardsurface('#Crate')\n")


class HighLow(BlenderCase):
    def test_auto_high_subd(self):
        r = self.val("(line, h.hide_get(), h in G.asset.resolve('#Crate').generated(), tris(h) > 20 * tris(lid), "
                     "max(abs(x - y) for p, q in zip(bb(h), bb(lid)) for x, y in zip(p, q)) < 0.002)", HL + (
                         "lid_highlow()\nline = vb.highpoly('#Crate')\n"
                         "h = bpy.data.objects['Lid_high']\nlid = bpy.data.objects['Lid']\n"))
        self.assertTrue(r[0].startswith("highpoly Crate: 1 part subd L2"), r[0])
        self.assertEqual(r[1:], (True, True, True, True))

    def test_auto_high_remesh_warns(self):
        r = self.val("line", HL + "lid_highlow()\nline = vb.highpoly('#Crate', method='remesh')\n")
        self.assertIn("warn:", r)
        self.assertRegex(r, r"Lid: remesh rounds edges by up to [0-9.]+mm \(voxel [0-9.]+mm, [0-9.]+px at the design camera\)")

    def test_auto_high_measured(self):
        # a clean subd high stays within its support bevel; without support edges (angle above every edge) it melts
        r = self.val("(ok, dev, melt)", HL + (
            "lid_highlow()\nok = vb.highpoly('#Crate')\na = G.asset.resolve('#Crate')\n"
            "h = G.ledger.current().step(a.uid, 'highpoly')['data']['highs']\ndev = [v.get('deviation') for v in h.values()]\n"
            "melt = vb.highpoly('#Crate', angle=179.0)\n"))
        self.assertNotIn("warn", r[0])
        self.assertTrue(r[1] and 0 < r[1][0] < 0.012, r)  # within two support-bevel widths of the 6 mm size rule
        self.assertIn("Lid: the subd high is up to", r[2])
        self.assertIn("edges flatter than angle=179 get no support and melt", r[2])

    def test_authored_high_registered(self):
        r = self.val("(line, any(o.name.startswith('Body_high') for o in G.asset.resolve('#Crate').generated()))", HL + (
            "dup('Body', 'Body_high')\nadd('Body_high_a')\nadd('Body_high_b')\n"
            "vb.asset('#Crate', part_workflows={'Body': 'highlow'})\nvb.plan('#Crate')\nline = vb.highpoly('#Crate')\n"))
        self.assertIn("1 authored, 2 floaters", r[0])
        self.assertNotIn("warn", r[0])
        self.assertFalse(r[1])

    def test_authored_high_far_warns(self):
        r = self.val("line", HL + (
            "dup('Body', 'Body_high').location.x += 1\n"
            "vb.asset('#Crate', part_workflows={'Body': 'highlow'})\nvb.plan('#Crate')\nline = vb.highpoly('#Crate')\n"))
        self.assertIn("warn: Body_high is 1 m from Body", r)

    def test_ngon_source_warns(self):
        r = self.val("line", HL + (
            "import bmesh\nme = bpy.data.objects['Lid'].data\nbm = bmesh.new()\nbm.from_mesh(me)\n"
            "bm.edges.ensure_lookup_table()\nbmesh.ops.subdivide_edges(bm, edges=[bm.edges[0]], cuts=1)\nbm.to_mesh(me)\nbm.free()\n"
            "lid_highlow()\nline = vb.highpoly('#Crate')\n"))
        self.assertIn("Lid: 2 ngons, subd may ripple", r)

    def test_high_edited_protected(self):
        r = self.val("line", HL + (
            "lid_highlow()\nvb.highpoly('#Crate')\nh = bpy.data.objects['Lid_high']\n"
            "def move():\n    h.data.vertices[0].co.z += 0.1\n    h.data.update()\n"
            "human(move)\nline = vb.highpoly('#Crate', level=1)\n"))
        self.assertIn("edited by hand: Lid_high (protected)", r)

    def test_lowpoly_from_source(self):
        r = self.val("(line, line2)", HL + (
            "lid_highlow()\nvb.hardsurface('#Crate')\nline = vb.lowpoly('#Crate')\n"
            "bpy.data.objects['Lid'].name = 'Lid_low'\nvb.plan('#Crate')\nvb.hardsurface('#Crate')\n"
            "line2 = vb.lowpoly('#Crate')\n"))
        self.assertEqual(r[0], "lowpoly Crate: 1 part from source, 12 tris")
        self.assertEqual(r[1], "lowpoly Crate: 1 authored (Lid_low), 12 tris")

    def test_lowpoly_over_budget_warns(self):
        r = self.val("line", HL + (
            "vb.asset('#Crate', part_workflows={'Lid': 'highlow'}, tris_budget=10)\nvb.plan('#Crate')\n"
            "vb.hardsurface('#Crate')\nline = vb.lowpoly('#Crate')\n"))
        self.assertIn("warn: lows 12 tris > budget 10", r)

    def test_reduce_source_high(self):  # spec 9: low reduced from the high (a sculpt or scan as the source)
        r = self.val("(h, l, tris(red), tris(bake), err, l2, f, red.hide_get())", HL + ROCK + (
            "h = vb.highpoly('#Crate', method={'Rock': 'source'})\nl = vb.lowpoly('#Crate')\n"
            "f = vb.freeze('#Crate')\nl2 = vb.lowpoly('#Crate')\n"
            "red = bpy.data.objects['Rock_reduced']\nbake = bpy.data.objects['Rock_bake']\n"
            "a = G.asset.resolve('#Crate')\nppm = G.profile.px_per_m(G.profile.camera(a.config))\n"
            "err = G.ledger.current().step(a.uid, 'lowpoly')['data']['lows'][uid('Rock')]['error'] * ppm\n"))
        self.assertIn("1 part as the high", r[0])
        self.assertRegex(r[1], r"^lowpoly Crate: 1 reduced from high \(Rock 20\.5k->\S+ [\d.]+px\), ", r)
        self.assertLess(r[2], 20480 // 4, r)
        self.assertEqual(r[3], r[2], r)  # freeze bakes onto the reduced low
        self.assertLessEqual(r[4], 0.5, r)  # the silhouette error of pc_high
        self.assertIn("unchanged", r[5])
        self.assertTrue(r[7])

    def test_reduce_to_triangles(self):
        r = self.val("(l, tris(bpy.data.objects['Rock_reduced']), v)", HL + ROCK + (
            "vb.highpoly('#Crate', method={'Rock': 'source'})\nl = vb.lowpoly('#Crate', reduce={'Rock': 600})\n"
            "v = vb.freeze('#Crate')\n"))
        self.assertIn("1 reduced from high", r[0])
        self.assertTrue(500 <= r[1] <= 700, r)
        self.assertNotIn("needs", r[2])

    def test_coarse_reduction_suggests_max_px(self):
        r = self.val("acts", HL + ROCK + (
            "vb.highpoly('#Crate', method={'Rock': 'source'})\nvb.lowpoly('#Crate', max_px=6)\nvb.pivot('#Crate')\n"
            "vb.freeze('#Crate')\n"
            "acts = [(f.fix, tuple(f.action)) for f in G.checks.run(G.asset.resolve('#Crate'))[0]\n"
            "        if f.id == 'sil.facets:Rock_bake']\n"))
        self.assertEqual(len(r), 1, r)
        fix, act = r[0]
        self.assertEqual(act[:2], ("lowpoly", "max_px"), r)
        self.assertLess(act[2], 6, r)
        self.assertEqual(fix, f"lowpoly max_px={act[2]:g}")

    def test_freeze_needs_the_reduced_low(self):
        r = self.val("(f, s)", HL + ROCK + (
            "vb.highpoly('#Crate', method={'Rock': 'source'})\nf = vb.freeze('#Crate')\n"
            "s = vb.lowpoly('#Crate', max_px=4)\n"))
        self.assertEqual(r[0], "freeze Crate: needs lowpoly (todo)")
        self.assertIn("1 reduced from high", r[1])

    def test_status_hides_unused_steps(self):
        r = self.val("(mid, hl)", HL + (
            "vb.plan('#Crate')\nmid = vb.status('#Crate')\nlid_highlow()\nhl = vb.status('#Crate')\n"))
        self.assertNotIn("highpoly", r[0])
        self.assertNotIn("lowpoly", r[0])
        self.assertIn("highpoly todo", r[1])
        self.assertIn("lowpoly todo", r[1])


FROZEN = CRATE + (
    "build_crate()\nvb.plan('#Crate')\nvb.hardsurface('#Crate')\nvb.freeze('#Crate')\n"
    "a = G.asset.resolve('#Crate')\n"
    "def layout_A(objs):\n    crate_uvs(objs, 'A')\n"
    "def layout_B(objs):\n    crate_uvs(objs, 'B')\n"
    "uvrec = lambda: G.ledger.current().step(a.uid, 'unwrap')['data']['uv']['main']\n"
    "bake_uv = lambda: G.facets.uv_layout(bpy.data.objects['Body_bake'].data)\n")
UNW = FROZEN + (
    "import math\n"
    "def chain(**cfg):\n"
    "    vb.asset('#Crate', **cfg)\n"
    "    for s_ in ('plan', 'pivot', 'hardsurface', 'freeze', 'unwrap'):\n"
    "        r_ = getattr(vb, s_)('#Crate')\n"
    "    return r_\n")
PROT = FROZEN + (
    "import numpy as np\nfrom bpy_extras import mesh_utils\n"
    "vb.pivot('#Crate')\nvb.unwrap('#Crate')\n"
    "def human(fn):\n"
    "    G.protect.runtime.in_call = False\n    fn()\n    bpy.context.view_layer.update()\n"
    "    G.protect.runtime.in_call = True\n"
    "ST = lambda key: G.status.state(G.asset.resolve('#Crate'), key)\n"
    "bk = bpy.data.objects['Body_bake']\n"
    "def uvarr(o):\n"
    "    d = o.data.uv_layers['UVMap'].data\n    x = np.empty(len(d) * 2)\n    d.foreach_get('uv', x)\n"
    "    return x.reshape(-1, 2)\n"
    "adopted = lambda key: 'adopted' in G.ledger.current().step(a.uid, key)['outputs']['Body_bake']\n")


class Protection(BlenderCase):
    def test_adopt_keeps_hand_uvs(self):
        r = self.val("(s1, ad, s2, r, h0 == h1, ov)", PROT + (
            "isl = sorted(([l for p in f for l in bk.data.polygons[p].loop_indices]\n"
            "              for f in mesh_utils.mesh_linked_uv_islands(bk.data)), key=min)[0]\n"
            "def nudge():\n"
            "    x = uvarr(bk)\n    x[isl] += (0.003, 0.0)\n"
            "    bk.data.uv_layers['UVMap'].data.foreach_set('uv', x.ravel())\n    bk.data.update()\n"
            "human(nudge)\ns1 = ST('unwrap')\nad = vb.adopt('Body_bake')\ns2 = (ST('unwrap'), ST('freeze'))\n"
            "h0 = G.facets.uv_layout(bk.data, 'UVMap')\nr = vb.unwrap('#Crate', angle=50)\n"
            "h1 = G.facets.uv_layout(bk.data, 'UVMap')\n"
            "ov = [f.id for f in G.checks.run(G.asset.resolve('#Crate'))[0] if f.id.startswith('uv.overlap')]\n"))
        self.assertEqual(r[0], "edited")
        self.assertEqual(r[1], "adopt Body_bake: authored for freeze, unwrap (frozen when inputs change)")
        self.assertEqual(r[2], ("locked", "locked"))
        self.assertTrue(r[3].startswith("unwrap Crate: ") and "rolled back" not in r[3], r[3])
        self.assertTrue(r[4], "the adopted UVs moved")
        self.assertEqual(r[5], [])

    def test_stamps_protect_without_the_ledger(self):
        # spec 13: provenance lives in the file too: a .blend whose ledger folder is lost keeps hand edits protected
        r = self.val("(s0, why, f1, g0 == g1, s1, f2, g0 != g2)", PROT + (
            "def nudge():\n    bk.data.vertices[0].co.z += 0.01\n    bk.data.update()\n"
            "human(nudge)\ng0 = G.facets.geometry(bk.data)\n"
            "L = G.ledger.current()\nfor k_ in list(L.asset(a.uid).get('steps', {})):\n    L.drop_step(a.uid, k_)\n"
            "why = []\ns0 = G.status._key_state(a, 'freeze', G.step.REGISTRY['freeze'], why)\n"
            "for s_ in ('plan', 'pivot', 'hardsurface'):\n    getattr(vb, s_)('#Crate')\n"
            "f1 = vb.freeze('#Crate')\ng1 = G.facets.geometry(bpy.data.objects['Body_bake'].data)\n"
            "s1 = ST('freeze')\nf2 = vb.freeze('#Crate', force=['Body_bake'])\n"
            "g2 = G.facets.geometry(bpy.data.objects['Body_bake'].data)\n"))
        self.assertEqual(r[:2], ("edited", ["Body_bake by hand, no ledger record"]), r)
        self.assertIn("edited by hand: Body_bake (protected)", r[2])
        self.assertEqual(r[3:5], (True, "edited"), r)  # kept, and the step says why
        self.assertTrue(r[5].startswith("freeze Crate: "), r[5])
        self.assertTrue(r[6], r)  # force replaces it

    def test_unknown_origin_counts_as_hand(self):
        # spec 15: a change made before loading (no edit seen in this session) is protected as human, the status says so
        r = self.val("(ST('freeze'), why, f)", PROT + (
            "bk.data.vertices[0].co.z += 0.01\nbk.data.update()\nbpy.context.view_layer.update()\n"
            "G.protect.runtime.edits.clear()\n"  # as after loading the file
            "why = []\nG.status._key_state(a, 'freeze', G.step.REGISTRY['freeze'], why)\nf = vb.freeze('#Crate')\n"))
        self.assertEqual(r[:2], ("edited", ["Body_bake by hand (origin unknown)"]), r)
        self.assertIn("edited by hand: Body_bake (protected)", r[2])

    def test_adopted_freeze_frozen(self):
        r = self.val("(r, g0 == g1, s, u)", PROT + (
            "vb.adopt('Body_bake')\ng0 = G.facets.geometry(bk.data)\n"
            "body = bpy.data.objects['Body']\nbody.data.vertices[0].co.x -= 0.01\nbody.data.update()\n"
            "for s_ in ('plan', 'pivot', 'hardsurface'):\n    getattr(vb, s_)('#Crate')\n"
            "r = vb.freeze('#Crate')\ng1 = G.facets.geometry(bpy.data.objects['Body_bake'].data)\n"
            "s = ST('freeze')\nu = vb.unwrap('#Crate')\n"))
        self.assertIn("frozen: adopted Body_bake (inputs changed); force=['Body_bake'] regenerates", r[0])
        self.assertTrue(r[1], "the adopted mesh changed")
        self.assertEqual(r[2], "frozen")
        self.assertTrue(r[3].startswith("unwrap Crate: ") and "needs" not in r[3], r[3])

    def test_force_named_unadopts(self):
        r = self.val("(r, g_new != g_hand, ad_after, rb, g_back == g_hand, adopted('freeze'))", PROT + (
            "def dent():\n    bk.data.vertices[0].co.z += 0.05\n    bk.data.update()\n"
            "human(dent)\nvb.adopt('Body_bake')\ng_hand = G.facets.geometry(bk.data)\n"
            "r = vb.freeze('#Crate', force=['Body_bake'])\n"
            "g_new = G.facets.geometry(bpy.data.objects['Body_bake'].data)\nad_after = adopted('freeze')\n"
            "rb = vb.rollback('#Crate')\ng_back = G.facets.geometry(bpy.data.objects['Body_bake'].data)\n"))
        self.assertTrue(r[0].startswith("freeze Crate: ") and "frozen" not in r[0], r[0])
        self.assertTrue(r[1], "force did not regenerate the adopted mesh")
        self.assertFalse(r[2])
        self.assertTrue(r[4], r[3])
        self.assertTrue(r[5])

    SWAP = (
        "isl = sorted(([l for p in f for l in bk.data.polygons[p].loop_indices]\n"
        "              for f in mesh_utils.mesh_linked_uv_islands(bk.data)), key=min)[0]\n"
        "def nudge():\n"
        "    x = uvarr(bk)\n    x[isl] += (0.003, 0.0)\n"
        "    bk.data.uv_layers['UVMap'].data.foreach_set('uv', x.ravel())\n    bk.data.update()\n"
        "def change_body():\n"
        "    body = bpy.data.objects['Body']\n    body.data.vertices[0].co.x -= 0.01\n    body.data.update()\n"
        "    for s_ in ('plan', 'pivot', 'hardsurface'):\n        getattr(vb, s_)('#Crate')\n"
        "uid0 = bk.session_uid\n")

    def test_freeze_keeps_hand_uvs(self):
        r = self.val("(r, h0 == G.facets.uv_layout(bk.data, 'UVMap'), ST('freeze'), bpy.data.objects['Body_bake'].session_uid == uid0)",
                     PROT + self.SWAP + (
                         "human(nudge)\nh0 = G.facets.uv_layout(bk.data, 'UVMap')\nchange_body()\nr = vb.freeze('#Crate')\n"))
        self.assertTrue(r[0].startswith("freeze Crate: conflict: Body_bake has hand-edited uv (unwrap)"), r[0])
        for way in ("uv='transfer'", "adopt('Body_bake')", "force=['Body_bake']"):
            self.assertIn(way, r[0])
        self.assertEqual(r[1:], (True, "conflict", True))

    def test_freeze_ai_uv_edit_needs_force(self):
        r = self.val("(r1, r2, bpy.data.objects['Body_bake'].session_uid != uid0)", PROT + self.SWAP + (
            "nudge()\nchange_body()\nr1 = vb.freeze('#Crate')\nr2 = vb.freeze('#Crate', force=True)\n"))
        self.assertTrue(r[0].startswith("freeze Crate: conflict: Body_bake has uv edited by AI code (unwrap)"), r[0])
        self.assertIn("force=True", r[0])
        self.assertNotIn("uv='transfer'", r[0])
        self.assertTrue(r[1].startswith("freeze Crate: ") and "conflict" not in r[1], r[1])
        self.assertTrue(r[2])

    def test_force_replaces_and_rollback_restores(self):
        r = self.val("(r, new, rb, back, hb == h0)", PROT + self.SWAP + (
            "human(nudge)\nh0 = G.facets.uv_layout(bk.data, 'UVMap')\nchange_body()\n"
            "r = vb.freeze('#Crate', force=['Body_bake'])\nnew = bpy.data.objects['Body_bake'].session_uid != uid0\n"
            "rb = vb.rollback('#Crate')\nb = bpy.data.objects['Body_bake']\nback = b.session_uid == uid0\n"
            "hb = G.facets.uv_layout(b.data, 'UVMap')\n"))
        self.assertTrue(r[0].startswith("freeze Crate: ") and "conflict" not in r[0], r[0])
        self.assertTrue(r[1])
        self.assertTrue(r[3], r[2])
        self.assertTrue(r[4], "rollback lost the hand UVs")

    def test_force_keeps_paint_protection(self):
        # spec 15: releasing geometry with force does not release paint layers bound to the old UV layout
        d = tempfile.mkdtemp()
        r = self.val("(r, ST('unwrap'))", PROT + (
            f"tex = crate_textures({d!r}, layout='A')\n"
            "vb.unwrap('#Crate', layout=layout_A)\nh_a = uvrec()['hash']\n"
            "G.paint.add_layer(a, 'main', 'BaseColor', tex['files']['paint_logo'], h_a, 512)\n"
            "r = vb.unwrap('#Crate', layout='auto', force=True)\n"))
        self.assertIn("conflict", r[0])
        self.assertIn("paint_logo", r[0])
        self.assertEqual(r[1], "conflict")

    def test_single_part_conflict_then_adopt(self):
        # one part: after adopt every freeze output is adopted, so freeze builds nothing; it must still be usable
        r = self.val("(f1, ad, f2, ST('freeze'), u)", CRATE + (
            "import numpy as np\ncol = bpy.data.collections.new('Solo')\nbpy.context.scene.collection.children.link(col)\n"
            "vb.mesh('cube', 'Box', coll=col)\nvb.asset('#Solo', res=512, texel=200)\n"
            "for s_ in ('plan', 'pivot', 'hardsurface', 'freeze', 'unwrap'):\n    getattr(vb, s_)('#Solo')\n"
            "ST = lambda key: G.status.state(G.asset.resolve('#Solo'), key)\nbk = bpy.data.objects['Box_bake']\n"
            "def nudge():\n"
            "    d = bk.data.uv_layers['UVMap'].data\n    x = np.empty(len(d) * 2)\n    d.foreach_get('uv', x)\n"
            "    d.foreach_set('uv', x * 0.999)\n    bk.data.update()\n"
            "G.protect.runtime.in_call = False\nnudge()\nbpy.context.view_layer.update()\nG.protect.runtime.in_call = True\n"
            "box = bpy.data.objects['Box']\nbox.data.vertices[0].co.x -= 0.01\nbox.data.update()\n"
            "for s_ in ('plan', 'pivot', 'hardsurface'):\n    getattr(vb, s_)('#Solo')\n"
            "f1 = vb.freeze('#Solo')\nad = vb.adopt('Box_bake')\nf2 = vb.freeze('#Solo')\nu = vb.unwrap('#Solo')\n"))
        self.assertIn("conflict: Box_bake has hand-edited uv", r[0])
        self.assertTrue(r[1].startswith("adopt Box_bake: authored for "), r[1])
        self.assertIn(r[3], ("locked", "frozen"), r)
        self.assertFalse(r[4].startswith("needs"), r[4])

    def test_edit_after_adopt_names_adopt(self):
        r = self.val("(ad, u)", PROT + self.SWAP + (
            "human(nudge)\nad = vb.adopt('Body_bake')\nhuman(nudge)\nu = vb.unwrap('#Crate', angle=50)\n"))
        self.assertIn("edited by hand: Body_bake (protected)", r[1])
        self.assertIn("adopt('Body_bake') keeps it", r[1])
        self.assertIn("force=['Body_bake'] replaces it", r[1])

    def test_adopt_then_force_freeze_reunwraps(self):
        # the frozen hint's force=['Body_bake'] rebuilds the mesh: unwrap must not pin the new mesh's leftover UVs
        r = self.val("(f, u, inside, outside)", PROT + self.SWAP + (
            "human(nudge)\nvb.adopt('Body_bake')\nchange_body()\nf = vb.freeze('#Crate', force=['Body_bake'])\n"
            "u = vb.unwrap('#Crate')\nx = uvarr(bpy.data.objects['Body_bake'])\n"
            "inside = bool((x >= -1e-6).all() and (x <= 1 + 1e-6).all())\n"
            "outside = [f_.id for f_ in G.checks.run(a)[0] if f_.id.startswith('uv.outside')]\n"))
        self.assertTrue(r[0].startswith("freeze Crate: ") and "conflict" not in r[0], r[0])
        self.assertNotIn("adopted Body_bake", r[1])
        self.assertTrue(r[2], r[1])
        self.assertEqual(r[3], [])

    def test_unwrap_rejects_adopted_uvs_outside_tile(self):
        r = self.val("(u, ST('unwrap'))", PROT + self.SWAP + (
            "def away():\n"
            "    x = uvarr(bk)\n    x[isl] += (1.5, 0.0)\n"
            "    bk.data.uv_layers['UVMap'].data.foreach_set('uv', x.ravel())\n    bk.data.update()\n"
            "human(away)\nvb.adopt('Body_bake')\nu = vb.unwrap('#Crate', angle=50)\n"))
        self.assertEqual(r[0], "unwrap Crate: rolled back: verify: main: Body_bake has UVs outside the 0-1 tile; "
                               "move them back or force=['Body_bake'] re-unwraps it")
        self.assertEqual(r[1], "failed")

    def test_adopt_refuses_merge_output(self):
        r = self.val("(ad, 'adopted' in G.ledger.current().step(a.uid, 'merge')['outputs']['SM_Crate_Body'])", PIPE + (
            "build_crate()\npipeline()\nvb.merge('#Crate')\na = G.asset.resolve('#Crate')\n"
            "ad = vb.adopt('SM_Crate_Body')\n"))
        self.assertEqual(r[0], "adopt SM_Crate_Body: merge rebuilds it from its inputs; adopt keeps outputs of "
                               "highpoly, lowpoly, freeze and unwrap")   # clean: intake assets only
        self.assertFalse(r[1])


TRANS = PROT + (
    "from mathutils.bvhtree import BVHTree\nfrom mathutils import Vector, geometry\n"
    "def hit(o, point):\n"
    "    me = o.data\n    me.calc_loop_triangles()\n    verts = [o.matrix_world @ v.co for v in me.vertices]\n"
    "    tree = BVHTree.FromPolygons(verts, [tuple(t.vertices) for t in me.loop_triangles])\n"
    "    loc, _n, i, _d = tree.find_nearest(Vector(point))\n    return me, verts, loc, me.loop_triangles[i]\n"
    "def uv_at(o, point):\n"
    "    me, verts, loc, t = hit(o, point)\n    uvl = me.uv_layers['UVMap'].data\n"
    "    uv = geometry.barycentric_transform(loc, *[verts[v] for v in t.vertices], *[uvl[l].uv.to_3d() for l in t.loops])\n"
    "    return (uv.x, uv.y)\n"
    "_me, _v, _l, _t = hit(bk, LOGO['world'])\n"
    "front = [l for f in mesh_utils.mesh_linked_uv_islands(bk.data) if _t.polygon_index in f\n"
    "         for p in f for l in bk.data.polygons[p].loop_indices]\n"
    "def nudge():\n"
    "    x = uvarr(bk)\n    x[front] += (0.006, 0.0)\n"
    "    bk.data.uv_layers['UVMap'].data.foreach_set('uv', x.ravel())\n    bk.data.update()\n"
    "human(nudge)\nuid0 = bk.session_uid\nh0 = G.facets.uv_layout(bk.data, 'UVMap')\nlogo0 = uv_at(bk, LOGO['world'])\n"
    "close = lambda p, q, tol: max(abs(x - y) for x, y in zip(p, q)) < tol\n")


class UvTransfer(BlenderCase):
    def test_transfer_keeps_logo(self):
        r = self.val("(r, new, same_logo, u, h1 == h2, ov)", TRANS + (
            "vb.hardsurface('#Crate', width=0.008)\nr = vb.freeze('#Crate', uv='transfer')\n"
            "nb = bpy.data.objects['Body_bake']\nnew = nb.session_uid != uid0\n"
            "same_logo = close(uv_at(nb, LOGO['world']), logo0, 1e-3)\n"
            "h1 = G.facets.uv_layout(nb.data, 'UVMap')\nu = vb.unwrap('#Crate')\nh2 = G.facets.uv_layout(nb.data, 'UVMap')\n"
            "ov = [f.id for f in G.checks.run(G.asset.resolve('#Crate'))[0] if f.id.startswith('uv.overlap')]\n"))
        self.assertTrue(r[0].startswith("freeze Crate: ") and "conflict" not in r[0], r[0])
        self.assertTrue(r[1], "freeze kept the old mesh: the bevel change did not reach it")
        self.assertTrue(r[2], "the logo point moved in UV")
        self.assertTrue(r[3].startswith("unwrap Crate: ") and "rolled back" not in r[3], r[3])
        self.assertTrue(r[4], "unwrap moved the transferred islands")
        self.assertEqual(r[5], [])

    def test_transfer_ambiguous_safe_stop(self):
        r = self.val("(r, bpy.data.objects['Body_bake'].session_uid == uid0, "
                     "G.facets.uv_layout(bpy.data.objects['Body_bake'].data, 'UVMap') == h0, ST('freeze'))", TRANS + (
                         "body = bpy.data.objects['Body']\nbody.scale.y = 0.65 / 0.6\n"
                         "for s_ in ('plan', 'pivot', 'hardsurface'):\n    getattr(vb, s_)('#Crate')\n"
                         "r = vb.freeze('#Crate', uv='transfer')\n"))
        self.assertRegex(r[0], r"^freeze Crate: conflict: uv transfer Body_bake: \d+ faces without a unique match \(")
        self.assertIn("force=['Body_bake'] re-unwraps", r[0])
        self.assertEqual(r[1:], (True, True, "conflict"))

    def test_transfer_unit_seams(self):
        r = self.val("(res['ambiguous'], res['mapped'] == len(dst.data.polygons), err < 1e-5, seams > 0)", TRANS + (
            "dst = bk.copy()\ndst.data = bk.data.copy()\nfor k in list(dst.keys()):\n    del dst[k]\n"
            "bpy.context.scene.collection.objects.link(dst)\n"
            "dst.data.uv_layers['UVMap'].data.foreach_set('uv', np.zeros(len(dst.data.loops) * 2))\n"
            "res = G.transfer.uvs(bk, dst)\nerr = float(np.abs(uvarr(dst) - uvarr(bk)).max())\n"
            "x = uvarr(bk)\nlv = np.array([l.vertex_index for l in bk.data.loops])\n"
            "seams = sum(1 for v in set(lv.tolist()) if len({tuple(np.round(x[i], 6)) for i in np.nonzero(lv == v)[0]}) > 1)\n"))
        self.assertEqual(r, ([], True, True, True))

    def test_rollback_after_transfer(self):
        r = self.val("(r, rb, b.session_uid == uid0, G.facets.uv_layout(b.data, 'UVMap') == h0)", TRANS + (
            "vb.hardsurface('#Crate', width=0.008)\nr = vb.freeze('#Crate', uv='transfer')\n"
            "rb = vb.rollback('#Crate', to='unwrap')\nb = bpy.data.objects['Body_bake']\n"))
        self.assertTrue(r[0].startswith("freeze Crate: ") and "conflict" not in r[0], r[0])
        self.assertTrue(r[2], r[1])
        self.assertTrue(r[3], "rollback lost the hand UVs")

    def test_second_change_after_transfer(self):
        # after transfer + unwrap the hand UVs are adopted by unwrap: a plain freeze must not drop them silently
        r = self.val("(r2, same, r3, u, same_logo, bad)", TRANS + (
            "vb.hardsurface('#Crate', width=0.008)\nvb.freeze('#Crate', uv='transfer')\nvb.unwrap('#Crate')\n"
            "uid1 = bpy.data.objects['Body_bake'].session_uid\n"
            "vb.hardsurface('#Crate', width=0.010)\nr2 = vb.freeze('#Crate')\n"
            "same = bpy.data.objects['Body_bake'].session_uid == uid1\n"
            "r3 = vb.freeze('#Crate', uv='transfer')\nu = vb.unwrap('#Crate')\n"
            "same_logo = close(uv_at(bpy.data.objects['Body_bake'], LOGO['world']), logo0, 1e-3)\n"
            "bad = [f.id for f in G.checks.run(G.asset.resolve('#Crate'))[0] if f.severity == 'error']\n"))
        self.assertTrue(r[0].startswith("freeze Crate: conflict: Body_bake "), r[0])
        self.assertIn("uv='transfer'", r[0])
        self.assertTrue(r[1], "the conflicting freeze replaced the mesh")
        self.assertTrue(r[2].startswith("freeze Crate: ") and "conflict" not in r[2], r[2])
        self.assertTrue(r[3].startswith("unwrap Crate: ") and "rolled back" not in r[3], r[3])
        self.assertTrue(r[4], "the logo point moved in UV")
        self.assertEqual(r[5], [])


SEAMS = G + (  # unwrap's seam rules on loose meshes: islands after _seams + unfold
    "import bpy, bmesh, math\nfrom bpy_extras import mesh_utils\nU = G.steps.unwrap\n"
    "def islands(bm, angle=60.0, thin=0.0):\n"
    "    me = bpy.data.meshes.new('vb_seam_t')\n    bm.to_mesh(me)\n    bm.free()\n"
    "    for p_ in me.polygons:\n        p_.use_smooth = True\n"
    "    me.uv_layers.new(name='UVMap')\n    o = bpy.data.objects.new('vb_seam_t', me)\n"
    "    bpy.context.scene.collection.objects.link(o)\n    U._seams(o, angle, thin)\n    U._edit([o], U._unfold)\n"
    "    n_ = len(mesh_utils.mesh_linked_uv_islands(me))\n    bpy.data.objects.remove(o)\n    bpy.context.view_layer.update()\n    return n_\n"
    "def tube():  # a capped 16-sided tube: straight, a 90 degree bend (radius 40 mm), straight\n"
    "    bm = bmesh.new()\n"
    "    pts = [(0.0, 0.0, 0.3), (0.0, 0.0, 0.17)]\n"
    "    pts += [(0.04 + 0.04 * math.cos(a), 0.0, 0.04 + 0.04 * math.sin(a))\n"
    "            for a in [math.pi * (1 + k / 24) for k in range(13)]]\n"
    "    pts += [(0.17, 0.0, 0.0), (0.3, 0.0, 0.0)]\n"
    "    rings = []\n    for i, p in enumerate(pts):\n"
    "        a_, b_ = pts[max(i - 1, 0)], pts[min(i + 1, len(pts) - 1)]\n"
    "        t = [b_[k] - a_[k] for k in range(3)]\n        L = math.sqrt(sum(x * x for x in t))\n"
    "        t = [x / L for x in t]\n        n = (0.0, 1.0, 0.0)\n"
    "        b = (t[1] * n[2] - t[2] * n[1], t[2] * n[0] - t[0] * n[2], t[0] * n[1] - t[1] * n[0])\n"
    "        rings.append([bm.verts.new([p[k] + 0.01 * (math.cos(2 * math.pi * j / 16) * n[k]\n"
    "                                   + math.sin(2 * math.pi * j / 16) * b[k]) for k in range(3)]) for j in range(16)])\n"
    "    for r0, r1 in zip(rings, rings[1:]):\n        for j in range(16):\n"
    "            bm.faces.new((r0[j], r0[(j + 1) % 16], r1[(j + 1) % 16], r1[j]))\n"
    "    bm.faces.new(rings[0][::-1])\n    bm.faces.new(rings[-1])\n    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])\n"
    "    return bm\n"
    "def slab():  # 400 x 400 x 4 mm: four 4 mm wide sides\n"
    "    bm = bmesh.new()\n    bmesh.ops.create_cube(bm, size=1.0)\n"
    "    bmesh.ops.scale(bm, vec=(0.4, 0.4, 0.004), verts=bm.verts)\n    return bm\n")


class Unwrap(BlenderCase):
    def test_unwrap_reports_density_and_hash(self):
        r = self.val("(r, len(rec['hash']), rec['islands'] > 6, 0.45 < rec['use'] < 1.0, rec['res'])",
                     FROZEN + "r = vb.unwrap('#Crate')\nrec = uvrec()")
        import re
        self.assertRegex(r[0], r"^unwrap Crate: \d+ islands, \d+ px/m \(target 1024\), UV use \d+%, 4096x2048, margin 32px$")
        self.assertEqual(r[1:], (32, True, True, [4096, 2048]))

    def test_tube_unrolls_into_one_strip(self):  # box charts: four strips per piece, plus pieces at the bend
        self.assertEqual(self.val("islands(tube())", SEAMS), 3)  # the strip and both caps

    def test_thin_sides_join_a_face(self):
        r = self.val("(islands(slab()), islands(slab(), thin=0.01))", SEAMS)
        self.assertEqual(r, (6, 2))

    def test_box_sides_stay_apart(self):
        # unfolded without a gap, a side could lie against its front with equal UVs on the seam: one island
        r = self.val("[islands(box(d)) for d in ((1, 1, 1), (0.34, 0.16, 0.46), (0.5, 0.5, 0.2))]", SEAMS + (
            "def box(d):\n    bm = bmesh.new()\n    bmesh.ops.create_cube(bm, size=1.0)\n"
            "    bmesh.ops.scale(bm, vec=d, verts=bm.verts)\n    bmesh.ops.triangulate(bm, faces=bm.faces[:])\n"
            "    return bm\n"))
        self.assertEqual(r, [6, 6, 6])

    def test_texel_target_from_profile(self):
        r = self.val("(r1, r2)", UNW + "r1 = vb.unwrap('#Crate')\nr2 = chain(camera='third_person')\n")
        self.assertIn("(target 1024)", r[0])
        self.assertIn("(target 512)", r[1])

    def test_ortho_target_in_unwrap(self):
        r = self.val("(r1, r2)", UNW + (
            "r1 = chain(camera='ortho_2_5d', image_px=1080, view_height_m=6)\nr2 = chain(view_height_m=3)\n"))
        self.assertIn("(target 180)", r[0])
        self.assertIn("(target 360)", r[1])

    def test_auto_res_crate(self):
        r = self.val("(r, rec['res'], rec['density'] >= 0.9 * rec['target'], rec['target'], rec['tiles'], rec['capped'])",
                     UNW + "r = vb.unwrap('#Crate')\nrec = uvrec()\n")
        self.assertIn("4096x2048", r[0])
        self.assertEqual(r[1:], ([4096, 2048], True, 1024, 1, False))

    def test_nonsquare_isotropic(self):
        r = self.val("(r, ratios)", UNW + (
            "import numpy as np\nr = chain(res=[1024, 512])\nratios = []\n"
            "for o in [x for x in a.generated() if x.name.endswith('_bake')]:\n"
            "    me = o.data\n    uv = me.uv_layers['UVMap'].data\n    me.calc_loop_triangles()\n"
            "    for t in me.loop_triangles:\n"
            "        if t.area < 0.02:  # faces; bevel strips carry the unwrapper's own stretch (uv checks)\n"
            "            continue\n"
            "        p0, p1, p2 = [np.array(me.vertices[v].co) for v in t.vertices]\n"
            "        q0, q1, q2 = [np.array(uv[l].uv) * (1024, 512) for l in t.loops]\n"
            "        e1, e2 = p1 - p0, p2 - p0\n        x = e1 / np.linalg.norm(e1)\n"
            "        y = np.cross(np.cross(e1, e2), e1)\n        y /= np.linalg.norm(y)\n"
            "        E = np.array([[e1 @ x, e2 @ x], [e1 @ y, e2 @ y]])\n        Q = np.column_stack([q1 - q0, q2 - q0])\n"
            "        s = np.linalg.svd(Q @ np.linalg.inv(E), compute_uv=False)\n"
            "        ratios.append(float(s[1] / s[0]))\n"
            "ratios.sort()\nratios = (ratios[len(ratios) // 10], ratios[len(ratios) // 2], len(ratios))\n"))
        self.assertIn("1024x512", r[0])
        self.assertGreater(r[1][2], 20)
        # pixel map per triangle: same scale along every direction (without the V stretch: about 0.5)
        self.assertGreater(r[1][0], 0.9, r[1])
        self.assertGreater(r[1][1], 0.95, r[1])

    def test_auto_res_capped_names_alternatives(self):
        r = self.val("(r1, r2)", UNW + (
            "for o in bpy.data.collections['Crate'].all_objects:\n"
            "    if o.parent is None:\n        o.location = o.location * 10\n        o.scale = o.scale * 10\n"
            "r1 = chain(platform='mobile')\nr2 = chain(engine='godot')\n"))
        self.assertIn("2048x2048", r[0])
        self.assertIn("warn: res capped at 2048 (max for mobile)", r[0])
        self.assertIn("udim=True (unreal)", r[0])
        self.assertIn("warn: res capped", r[1])
        self.assertNotIn("udim", r[1])

    def test_udim_unreal_tiles(self):
        r = self.val("(r, rec['tiles'], bad, lo, hi)", UNW + (
            "from bpy_extras import mesh_utils\nr = vb.unwrap('#Crate', udim=True, res=512)\nrec = uvrec()\n"
            "bad, lo, hi = 0, [9.0, 9.0], [-9.0, -9.0]\n"
            "for o in [x for x in a.generated() if x.name.endswith('_bake')]:\n"
            "    uv = o.data.uv_layers['UVMap'].data\n"
            "    for isl in mesh_utils.mesh_linked_uv_islands(o.data):\n"
            "        us = [uv[i].uv.x for f in isl for i in o.data.polygons[f].loop_indices]\n"
            "        vs = [uv[i].uv.y for f in isl for i in o.data.polygons[f].loop_indices]\n"
            "        bad += int(math.floor(min(us)) != math.floor(max(us) - 1e-9))\n"
            "        lo = [min(lo[0], min(us)), min(lo[1], min(vs))]\n        hi = [max(hi[0], max(us)), max(hi[1], max(vs))]\n"))
        self.assertGreaterEqual(r[1], 2)
        self.assertIn(f"{r[1]} UDIM tiles", r[0])
        self.assertEqual(r[2], 0)
        self.assertGreaterEqual(min(r[3]), 0.0)
        self.assertLess(r[4][0], r[1])
        self.assertLess(r[4][1], 1.0)

    def test_udim_godot_refused(self):
        r = self.val("r", UNW + "chain(engine='godot')\nr = vb.unwrap('#Crate', udim=True)\n")
        self.assertIn("udim: Godot has no UDIM; use more texsets or a lower texel density", r)

    def test_bake_reads_unwrap_res(self):
        r = self.val("(tuple(bpy.data.images['T_Crate_AO'].size), rb)", PIPE + (
            "build_crate()\n"
            "for s_ in ('plan', 'pivot', 'hardsurface', 'freeze'):\n    getattr(vb, s_)('#Crate')\n"
            "vb.unwrap('#Crate', res=[512, 256])\nrb = vb.bake('#Crate', budget_s=300)\n"))
        self.assertEqual(r[0], (512, 256), r[1])

    def test_unwrap_margin_follows_resolution(self):
        # margin in pixels matched to the mip levels (spec 6): res/128 -> 4 px at 512, unless set explicitly
        r = self.val("(r1, r2)", CRATE + (
            "build_crate()\nvb.asset('#Crate', res=512)\n"
            "for s in ('plan', 'pivot', 'hardsurface', 'freeze'):\n    getattr(vb, s)('#Crate')\n"
            "r1 = vb.unwrap('#Crate')\nr2 = vb.unwrap('#Crate', margin_px=8)"))
        self.assertTrue(r[0].endswith("512x512, margin 4px"), r[0])
        self.assertTrue(r[1].endswith("512x512, margin 8px"), r[1])

    def test_unwrap_rerun_same_hash(self):
        r = self.val("(h1 == h2, r2, r3)", FROZEN + (
            "vb.unwrap('#Crate')\nh1 = uvrec()['hash']\nr2 = vb.unwrap('#Crate')\n"
            "r3 = vb.unwrap('#Crate', force=True)\nh2 = uvrec()['hash']"))
        self.assertTrue(r[0], "unwrap is not deterministic")
        self.assertEqual(r[1], "unwrap Crate: unchanged")
        self.assertTrue(r[2].startswith("unwrap Crate: "), r[2])

    def test_unwrap_layout_callable(self):
        r = self.val("(r.startswith('unwrap Crate: '), G.status.state(a, 'unwrap'), abs(lu[0] - 0.74) < 1e-4)",
                     FROZEN + "r = vb.unwrap('#Crate', layout=layout_A)\n"
                              "lu = tuple(bpy.data.objects['Body_bake'].data.uv_layers.active.data[0].uv) and logo_uv('A')")
        self.assertEqual(r, (True, "done", True))

    def test_painted_island_move_conflict(self):
        d = tempfile.mkdtemp()
        r = self.val("(r, bake_uv() == uv_a, uvrec()['hash'] == h_a, [l.uv for l in G.paint.layers(a, 'main')] == [h_a], "
                     "G.status.state(a, 'unwrap'))",
                     FROZEN + (
                         f"tex = crate_textures({d!r}, layout='A')\n"
                         "vb.unwrap('#Crate', layout=layout_A)\nh_a = uvrec()['hash']\nuv_a = bake_uv()\n"
                         "G.paint.add_layer(a, 'main', 'BaseColor', tex['files']['paint_logo'], h_a, 512)\n"
                         "r = vb.unwrap('#Crate', layout=layout_B)"))
        self.assertIn("conflict", r[0])
        self.assertIn("paint_logo", r[0])
        self.assertIn("paint='transfer'", r[0])
        self.assertEqual(r[1:], (True, True, True, "conflict"))

    def test_paint_transfer_moves_layer(self):  # stage 4: the layer follows the surface (tests.test_game_texture)
        d = tempfile.mkdtemp()
        r = self.val("(r, [l.uv == uvrec()['hash'] for l in G.paint.layers(a, 'main')])", FROZEN + (
            f"tex = crate_textures({d!r}, layout='A')\n"
            "vb.unwrap('#Crate', layout=layout_A)\n"
            "G.paint.add_layer(a, 'main', 'BaseColor', tex['files']['paint_logo'], uvrec()['hash'], 512)\n"
            "r = vb.unwrap('#Crate', layout=layout_B, paint='transfer')"))
        self.assertIn("paint moved: paint_logo", r[0])
        self.assertEqual(r[1], [True])


PIPE = CRATE + (
    "import re\nimport numpy as np\n"
    "def pipeline(extra=None, bake=True):\n"
    "    vb.asset('#Crate', res=512, **(extra or {}))\n"
    "    for s_ in ('plan', 'pivot', 'hardsurface', 'freeze', 'unwrap'):\n"
    "        r_ = getattr(vb, s_)('#Crate')\n"
    "        assert not any(w in r_ for w in ('rolled back', 'conflict', 'needs')), r_\n"
    "    return vb.bake('#Crate', budget_s=300) if bake else None\n"
    "def ao_at(point):\n"
    "    from mathutils.bvhtree import BVHTree\n"
    "    from mathutils import Vector, geometry\n"
    "    bb = bpy.data.objects['Body_bake']\n    me = bb.data\n    me.calc_loop_triangles()\n"
    "    verts = [bb.matrix_world @ v.co for v in me.vertices]\n"
    "    tree = BVHTree.FromPolygons(verts, [tuple(t.vertices) for t in me.loop_triangles])\n"
    "    loc, _n, i, _d = tree.find_nearest(Vector(point))\n"
    "    t = me.loop_triangles[i]\n    uvl = me.uv_layers['UVMap'].data\n"
    "    uv = geometry.barycentric_transform(loc, *[verts[v] for v in t.vertices], *[uvl[l].uv.to_3d() for l in t.loops])\n"
    "    img = bpy.data.images['T_Crate_AO']\n    w, h = img.size\n"
    "    px = np.empty(w * h * 4, np.float32)\n    img.pixels.foreach_get(px)\n"
    "    return float(px.reshape(h, w, 4)[int(uv.y * h), int(uv.x * w), 0])\n"
    "def ao_mean():\n"
    "    img = bpy.data.images['T_Crate_AO']\n    px = np.empty(len(img.pixels), np.float32)\n"
    "    img.pixels.foreach_get(px)\n    return float(px.reshape(-1, 4)[:, 0].mean())\n")
BEHIND_BRACKET = (0.0, -0.3, 0.25)


class Bake(BlenderCase):
    def test_ao_bracket_darkens_body(self):
        r = self.val("(r1, with_br, without_br)", PIPE + (
            f"build_crate()\nr1 = pipeline()\nwith_br = ao_at({BEHIND_BRACKET})\n"
            "vb.clear()\nbuild_crate()\nbpy.data.objects.remove(bpy.data.objects['Bracket'])\n"
            "pipeline({'rigid_groups': {'body': ['Body'], 'lid': ['Lid']}, "
            "'merge': {'SM_Crate_Body': ['Body'], 'SM_Crate_Lid': ['Lid']}})\n"
            f"without_br = ao_at({BEHIND_BRACKET})"))
        self.assertRegex(r[0], r"^bake Crate: 1 map, 2 AO groups, 512x512 \(ss 2\), (HIP|CUDA|OPTIX|ONEAPI|METAL|CPU), "
                               r"[\d.]+s$")
        self.assertGreaterEqual(r[2] - r[1], 0.1, r)

    def test_ao_lid_open_does_not_change_body(self):
        r = self.val("(rf.startswith('freeze Crate: '), ru, rb, h1 == h2, G.status.state(a, 'bake/ao/body'), lid_kept)",
                     PIPE + (
            "from mathutils import Matrix\nbuild_crate()\npipeline()\na = G.asset.resolve('#Crate')\n"
            "L = G.ledger.current()\nh1 = L.step(a.uid, 'bake/ao/body')['files']['t0.img']\n"
            "lid = bpy.data.objects['Lid']\nlb = bpy.data.objects['Lid_bake'].session_uid\n"
            "hinge = Matrix.Translation((0.0, 0.3, 0.5))\n"
            "lid.matrix_world = hinge @ Matrix.Rotation(-1.5708, 4, 'X') @ hinge.inverted() @ lid.matrix_world\n"
            "rf = vb.freeze('#Crate')\nru = vb.unwrap('#Crate')\nrb = vb.bake('#Crate', budget_s=300)\n"
            "h2 = L.step(a.uid, 'bake/ao/body')['files']['t0.img']\n"
            "lid_kept = bpy.data.objects['Lid_bake'].session_uid == lb"))
        self.assertEqual(r, (True, "unwrap Crate: unchanged", "bake Crate: unchanged", True, "done", True))

    def test_ao_file_backed_and_rollback_safe(self):
        r = self.val("(in_store, packed, before > 0.3, abs(after - before) < 1e-3)", PIPE + (
            "import os, sys\nbuild_crate()\npipeline()\n"
            "cp = sys.modules[G.__name__.rsplit('.', 1)[0] + '.checkpoint']\nimg = bpy.data.images['T_Crate_AO']\n"
            "root = os.path.normcase(os.path.abspath(G.ledger.current().root))\n"
            "in_store = os.path.normcase(os.path.abspath(bpy.path.abspath(img.filepath))).startswith(root)\n"
            "packed = img.packed_file is not None\nbefore = ao_mean()\n"
            "cp.save('ao_t')\ncp.restore('ao_t')\nafter = ao_mean()"))
        self.assertEqual(r, (True, False, True, True))

    def test_rollback_undoes_the_bake_run(self):
        # spec 14: vb.rollback right after vb.bake undoes that bake (records, images, its parameters), not the run
        # before it; a bake over several calls (budget) is one run
        r = self.val("(rb, h1 == h3, h1 != h2, abs(m3 - m1) < 1e-6, abs(m2 - m1) > 1e-6, u1 == u3, st, again, rb2, st2, "
                     "'T_Crate_AO' in bpy.data.images)",
                     PIPE + (
            "build_crate()\npipeline()\na = G.asset.resolve('#Crate')\nL = G.ledger.current()\n"
            "h = lambda: L.step(a.uid, 'bake/ao/body')['files']['t0.img']\n"
            "u = lambda: L.step(a.uid, 'unwrap')['output_digest']\n"
            "h1, m1, u1 = h(), ao_mean(), u()\n"
            "r2 = vb.bake('#Crate', samples=7, budget_s=0.01)\nassert 'job' in r2, r2\n"
            "r2 = vb.bake('#Crate', budget_s=300)\nassert r2.startswith('bake Crate: 1 map'), r2\n"
            "h2, m2 = h(), ao_mean()\nrb = vb.rollback('#Crate')\nh3, m3, u3 = h(), ao_mean(), u()\n"
            "st = G.status.state(a, 'bake/ao/body')\nagain = vb.bake('#Crate', budget_s=300)\n"
            "rb2 = vb.rollback('#Crate')\nst2 = G.status.state(a, 'bake/ao/body')\n"))
        self.assertEqual(r, ("rollback Crate: undid bake", True, True, True, True, True, "done", "bake Crate: unchanged",
                             "rollback Crate: undid bake", "todo", False))  # then the first bake: nothing baked

    def test_bake_budget_resume_single_release(self):
        r = self.val("(r1, jid, r2, stat, s['state'], r3, r4, done_state, r6, cstate)", PIPE + (
            "build_crate()\npipeline(bake=False)\n"
            "r1 = vb.bake('#Crate', budget_s=0.01, samples=1024)\njid = re.search(r'job (\\d+)', r1).group(1)\n"
            "r2 = vb.bake('#Crate', budget_s=0.01, samples=1024)\nstat = vb.status('#Crate')\n"
            "s = G.worker.wait(jid, 300)\n"
            "r3 = vb.bake('#Crate', budget_s=300)\nr4 = vb.bake('#Crate', budget_s=300)\n"
            "done_state = G.worker.status(jid)['state']\n"
            "r5 = vb.bake('#Crate', budget_s=0.01, samples=2048)\njid2 = re.search(r'job (\\d+)', r5).group(1)\n"
            "bpy.data.objects['Body'].data.vertices[0].co.x -= 0.01\n"
            "r6 = vb.bake('#Crate', budget_s=0.01)\ncstate = G.worker.status(jid2)['state']"))
        r1, jid, r2, stat, sstate, r3, r4, done_state, r6, cstate = r
        self.assertRegex(r1, r"^bake Crate: job \d+ (queued|running)")
        self.assertIn(f"job {jid} ", r2 + " ")
        self.assertIn(f"job {jid} ", stat)
        self.assertEqual(sstate, "ready")
        self.assertRegex(r3, r"^bake Crate: 1 map, 2 AO groups, 512x512 ")
        self.assertEqual(r4, "bake Crate: unchanged")
        self.assertEqual(done_state, "done")
        self.assertIn("conflict", r6)
        self.assertEqual(cstate, "conflict")


PIV = "lambda m: [round(v, 4) + 0.0 for v in G.steps.pivot.matrix(G.asset.resolve('#Crate'), m).translation]"


class Pivot(BlenderCase):
    def test_pivot_modes(self):
        r = self.val("(line, lid, line2, piv('SM_Crate_Body'))", CRATE + (
            f"piv = {PIV}\nbuild_crate()\n"
            "vb.asset('#Crate', pivots={'SM_Crate_Body': 'base', 'SM_Crate_Lid': 'Hinge'})\nvb.plan('#Crate')\n"
            "line = vb.pivot('#Crate')\nlid = piv('SM_Crate_Lid')\n"
            "vb.asset('#Crate', pivots={'SM_Crate_Body': 'center', 'SM_Crate_Lid': 'Hinge'})\nvb.plan('#Crate')\n"
            "line2 = vb.pivot('#Crate')\n"))
        self.assertEqual(r[0], "pivot Crate: SM_Crate_Body base, SM_Crate_Lid Hinge")
        self.assertEqual(r[1], [0.0, 0.3, 0.5])
        self.assertEqual(r[2], "pivot Crate: SM_Crate_Body center, SM_Crate_Lid Hinge")
        self.assertEqual(r[3], [0.0, -0.02, 0.25])

    def test_dry_run_on_every_step(self):
        # spec 7: dry_run=True on single steps writes nothing (pivot, freeze, export_game too)
        r = self.val("(d1, d2, d3, st, d4)", CRATE + (
            f"st_ = {ST}\nbuild_crate()\nvb.plan('#Crate')\nd1 = vb.pivot('#Crate', dry_run=True)\n"
            "st = st_('pivot')\nvb.pivot('#Crate')\nd2 = vb.pivot('#Crate', dry_run=True)\nvb.hardsurface('#Crate')\n"
            "d3 = vb.freeze('#Crate', dry_run=True)\nd4 = vb.export_game('#Crate', dry_run=True)\n"))
        self.assertEqual(r[:4], ("pivot Crate: would run", "pivot Crate: unchanged", "freeze Crate: would run",
                                 "todo"))
        self.assertTrue(r[4].startswith("export Crate: "), r[4])
        self.assertNotIn("published", r[4])

    def test_pivot_base_values(self):
        r = self.val("piv('SM_Crate_Body')", CRATE + (
            f"piv = {PIV}\nbuild_crate()\nvb.asset('#Crate', pivots={{'SM_Crate_Body': 'base', 'SM_Crate_Lid': 'Hinge'}})\n"
            "vb.plan('#Crate')\nvb.pivot('#Crate')\n"))
        self.assertEqual(r, [0.0, -0.02, 0.0])

    def test_merge_needs_pivot(self):
        self.assertEqual(self.val("vb.merge('#Crate')", CRATE + "build_crate()\nvb.plan('#Crate')\n"),
                         "merge Crate: needs pivot (todo)")

    def test_base_pivot_follows_rigid_move(self):
        r = self.val("(local0 == local1, round(sm.matrix_world.to_euler().x, 4), line)", PIPE + (
            "from mathutils import Matrix\nimport math\nbuild_crate()\n"
            "vb.asset('#Crate', pivots={'SM_Crate_Lid': 'base'})\npipeline()\nvb.merge('#Crate')\n"
            "loc = lambda: [tuple(round(c, 5) + 0.0 for c in v.co) for v in bpy.data.objects['SM_Crate_Lid'].data.vertices]\n"
            "local0 = loc()\nlid = bpy.data.objects['Lid']\nh = Matrix.Translation((0.0, 0.3, 0.5))\n"
            "lid.matrix_world = h @ Matrix.Rotation(-math.pi / 2, 4, 'X') @ h.inverted() @ lid.matrix_world\n"
            "bpy.context.view_layer.update()\n"
            "for s_ in ('pivot', 'freeze', 'unwrap'):\n    getattr(vb, s_)('#Crate')\n"
            "vb.bake('#Crate', budget_s=300)\nline = vb.merge('#Crate')\n"
            "sm = bpy.data.objects['SM_Crate_Lid']\nlocal1 = loc()\n"))
        self.assertTrue(r[0], "the lid mesh data changed with the rigid move")
        self.assertEqual(r[1], round(-math.pi / 2, 4))
        self.assertTrue(r[2].startswith("merge Crate: SM_"), r[2])


MERGED = PIPE + (
    "build_crate()\npipeline()\na = G.asset.resolve('#Crate')\n"
    "def world(o):\n"
    "    m3 = o.matrix_world.to_3x3()\n"
    "    co = [tuple(o.matrix_world @ v.co) for v in o.data.vertices]\n"
    "    nrm = [m3 @ n.vector for n in o.data.corner_normals]\n"
    "    uv = [tuple(d.uv) for d in o.data.uv_layers['UVMap'].data]\n"
    "    return co, nrm, uv, [l.vertex_index for l in o.data.loops]\n")


class Merge(BlenderCase):
    def test_merge_no_weld_exact_normals(self):
        r = self.val("(r, nv_sm, nv_parts, max_d, max_ang < 1e-3, uv_same, tri_only)", MERGED + (
            "r = vb.merge('#Crate')\nsm = bpy.data.objects['SM_Crate_Body']\n"
            "parts = [bpy.data.objects['Body_bake'], bpy.data.objects['Bracket_bake']]\n"
            "nv_sm, nv_parts = len(sm.data.vertices), sum(len(p.data.vertices) for p in parts)\n"
            "co, nrm, uv, vi = world(sm)\nmax_d = 0.0\nmax_ang = 0.0\nuv_same = True\nvo = lo = 0\n"
            "for p in parts:\n"
            "    pco, pn, puv, pvi = world(p)\n"
            "    for i, c in enumerate(pco):\n"
            "        max_d = max(max_d, max(abs(x - y) for x, y in zip(c, co[vo + i])))\n"
            "    for j in range(len(pn)):\n"
            "        max_ang = max(max_ang, pn[j].angle(nrm[lo + j], 0.0))\n"
            "        uv_same = uv_same and puv[j] == uv[lo + j] and pvi[j] + vo == vi[lo + j]\n"
            "    vo += len(pco)\n    lo += len(pn)\n"
            "max_d = round(max_d, 6)\ntri_only = all(len(p.vertices) == 3 for p in sm.data.polygons)"))
        self.assertRegex(r[0], r"^merge Crate: SM_Crate_Body \+ SM_Crate_Lid, [\d.]+k? tris, 1 mat$")
        self.assertEqual(r[1], r[2])
        self.assertEqual(r[3:], (0.0, True, True, True))

    def test_merge_lid_pivot_hinge(self):
        r = self.val("(lid_o, body_o, max_d, len(sm.material_slots))", MERGED + (
            "vb.merge('#Crate')\nsm = bpy.data.objects['SM_Crate_Lid']\n"
            "lid_o = tuple(round(c, 6) for c in sm.matrix_world.translation)\n"
            "body_o = tuple(round(c, 6) for c in bpy.data.objects['SM_Crate_Body'].matrix_world.translation)\n"
            "co, _n, _u, _v = world(sm)\npco, _n, _u, _v = world(bpy.data.objects['Lid_bake'])\n"
            "max_d = round(max(abs(x - y) for c, d in zip(co, pco) for x, y in zip(c, d)), 6)"))
        self.assertEqual(r, ((0.0, 0.3, 0.5), (0.0, 0.0, 0.25), 0.0, 1))

    def test_game_material_wiring(self):
        d = tempfile.mkdtemp()
        r = self.val("(mat.name, len(sm.material_slots), base, nrm, nmap_in, rough, metal, occl, sep_in, orm_r_is_ao)",
                     MERGED + (
            f"tex = crate_textures({d!r}, res=512)\n"
            "h = G.ledger.current().step(a.uid, 'unwrap')['data']['uv']['main']['hash']\n"
            "for m in ('BaseColor', 'Normal', 'ORM'):\n    G.texset.set_authored(a, 'main', m, tex['files'][m], h)\n"
            "vb.merge('#Crate')\nsm = bpy.data.objects['SM_Crate_Body']\nmat = sm.material_slots[0].material\n"
            "nt = mat.node_tree\nbsdf = next(n for n in nt.nodes if n.type == 'BSDF_PRINCIPLED')\n"
            "def src(node, sock):\n"
            "    l = node.inputs[sock].links\n"
            "    if not l:\n        return None\n"
            "    f = l[0].from_node\n"
            "    img = (f.image.name, f.image.colorspace_settings.name) if f.type == 'TEX_IMAGE' else None\n"
            "    return (f.type, l[0].from_socket.name, img)\n"
            "base = src(bsdf, 'Base Color')\nnrm = src(bsdf, 'Normal')\n"
            "nmap = bsdf.inputs['Normal'].links[0].from_node\nnmap_in = src(nmap, 'Color')\n"
            "rough = src(bsdf, 'Roughness')\nmetal = src(bsdf, 'Metallic')\n"
            "grp = next(n for n in nt.nodes if n.type == 'GROUP' and n.node_tree.name == 'glTF Material Output')\n"
            "occl = src(grp, 'Occlusion')\nsep_in = src(bsdf.inputs['Roughness'].links[0].from_node, 'Color')\n"
            "def px(name):\n"
            "    im = bpy.data.images[name]\n    a_ = np.empty(len(im.pixels), np.float32)\n    im.pixels.foreach_get(a_)\n"
            "    return a_.reshape(-1, 4)\n"
            "orm_r_is_ao = bool(abs(px('T_Crate_ORM')[:, 0].mean() - px('T_Crate_AO')[:, 0].mean()) < 0.01)"))
        self.assertEqual(r, (
            "M_Crate_main", 1,
            ("TEX_IMAGE", "Color", ("T_Crate_BaseColor", "sRGB")),
            ("NORMAL_MAP", "Normal", None),
            ("TEX_IMAGE", "Color", ("T_Crate_Normal", "Non-Color")),
            ("SEPARATE_COLOR", "Green", None),
            ("SEPARATE_COLOR", "Blue", None),
            ("SEPARATE_COLOR", "Red", None),
            ("TEX_IMAGE", "Color", ("T_Crate_ORM", "Non-Color")),
            True))


EXPORTABLE = PIPE + (
    "import os, json\n"
    "def textured(layout=None, segments=None):\n"
    "    build_crate()\n    vb.asset('#Crate', res=512)\n"
    "    for s_ in ('plan', 'pivot', 'hardsurface', 'freeze'):\n"
    "        getattr(vb, s_)('#Crate', **({'segments': segments} if segments and s_ == 'hardsurface' else {}))\n"
    "    vb.unwrap('#Crate', layout=layout) if layout else vb.unwrap('#Crate')\n"
    "    vb.bake('#Crate', budget_s=300)\n"
    "    a_ = G.asset.resolve('#Crate')\n"
    "    tex = crate_textures(tempfile.mkdtemp(), res=512)\n"
    "    h = G.ledger.current().step(a_.uid, 'unwrap')['data']['uv']['main']['hash']\n"
    "    for m in ('BaseColor', 'Normal', 'ORM'):\n        G.texset.set_authored(a_, 'main', m, tex['files'][m], h)\n"
    "    r_ = vb.merge('#Crate')\n    assert r_.startswith(('merge Crate: SM_', 'merge Crate: SK_')), r_\n    return a_\n"
    "def layout_A(objs):\n    crate_uvs(objs, 'A')\n"
    "import tempfile\n")


class Compress(BlenderCase):
    def test_manifest_carries_quality_and_platform(self):
        d = tempfile.mkdtemp()
        r = self.val("(e['compress']['ORM'], e['compress']['Normal'], e['platform'], bad)", EXPORTABLE + (
            "vb.game_profile(platform='mobile')\na = textured()\nvb.asset('#Crate', compress={'ORM': 'high'})\n"
            f"line = vb.export_game('#Crate', engine='godot', out={d!r})\nassert 'reimport pass' in line, line\n"
            f"e = json.load(open(os.path.join({d!r}, 'manifest.json'), encoding='utf-8'))['exports']['godot/' + a.uid]\n"
            "vb.asset('#Crate', compress={'ORM': 'ultra'})\n"
            f"bad = vb.export_game('#Crate', engine='godot', out={d!r})\n"))
        self.assertEqual(r[:3], ("high", "normal", "mobile"))
        self.assertIn("'ultra'", r[3])

    def test_export_game_accepts_compress(self):
        d = tempfile.mkdtemp()
        r = self.val("(line, e['compress']['ORM'], e['compress']['Normal'])", EXPORTABLE + (
            "a = textured()\n"
            f"line = vb.export_game('#Crate', engine='godot', out={d!r}, compress={{'ORM': 'high'}})\n"
            "assert 'reimport pass' in line, line\n"
            f"e = json.load(open(os.path.join({d!r}, 'manifest.json'), encoding='utf-8'))['exports']['godot/' + a.uid]\n"))
        self.assertEqual(r[1:], ("high", "normal"))

    def test_default_table_spelled_out_is_the_same_export(self):
        d = tempfile.mkdtemp()
        r = self.val("(first, again)", EXPORTABLE + (
            "a = textured()\n"
            f"first = vb.export_game('#Crate', engine='godot', out={d!r})\n"
            "vb.asset('#Crate', compress={'ORM': 'normal'})\n"
            f"again = vb.export_game('#Crate', engine='godot', out={d!r})\n"))
        self.assertIn("reimport pass", r[0])
        self.assertTrue(r[1].endswith("unchanged"), r[1])


class Export(BlenderCase):
    def test_export_unreal_files_and_manifest(self):
        d = tempfile.mkdtemp()
        r = self.val("(r, files, body, lid, sorted(man['meshes'][k]['name'] for k in man['meshes']), man['checks']['reimport'])",
                     EXPORTABLE + (
            f"a = textured()\nr = vb.export_game('#Crate', engine='unreal', out={d!r})\nfiles = sorted(os.listdir({d!r}))\n"
            f"body = sorted(G.filecheck.fbx_models(os.path.join({d!r}, 'SM_Crate_Body.fbx')))\n"
            f"lid = sorted(G.filecheck.fbx_models(os.path.join({d!r}, 'SM_Crate_Lid.fbx')))\n"
            f"man = json.load(open(os.path.join({d!r}, 'manifest.json'), encoding='utf-8'))['exports']['unreal/' + a.uid]"))
        self.assertEqual(r[0], "export Crate: unreal 2 base FBX, 2 UCX, 2 sockets, reimport pass")
        self.assertEqual(r[1], ["SM_Crate_Body.fbx", "SM_Crate_Lid.fbx", "T_Crate_BaseColor.png", "T_Crate_Normal.png",
                                "T_Crate_Normal_DX.png", "T_Crate_ORM.png", "manifest.json"])
        self.assertEqual(r[2], [("SM_Crate_Body", "Mesh"), ("SOCKET_Handle", "Null"), ("UCX_SM_Crate_Body_00", "Mesh")])
        self.assertEqual(r[3], [("SM_Crate_Lid", "Mesh"), ("SOCKET_Hinge", "Null"), ("UCX_SM_Crate_Lid_00", "Mesh")])
        self.assertEqual(r[4:], (["SM_Crate_Body", "SM_Crate_Lid"], "pass"))

    def test_plain_export_key_has_no_provenance_piece(self):  # the key of a plain asset stays what it was
        d = tempfile.mkdtemp()
        r = self.val("(len(keys) > 0, pieces[-1].startswith('compress:'), any('provenance' in str(p) for p in pieces), "
                     "G.intake.manifest_source(a))", EXPORTABLE + (
            "a = textured()\nF_ = G.facets\nseen = []\norig = F_.combine\n"
            "def spy(*parts):\n    if parts and parts[0] == 'export':\n        seen.append(parts)\n    return orig(*parts)\n"
            "F_.combine = spy\n"
            f"try:\n    r = vb.export_game('#Crate', engine='unreal', out={d!r})\nfinally:\n    F_.combine = orig\n"
            "keys = {p for p in seen if str(p[-1]).startswith('compress:')}\npieces = [x for k_ in keys for x in k_]\n"))
        self.assertEqual(r, (True, True, False, None))

    def test_unreal_sockets_parented_to_mesh(self):
        # Unreal's Interchange attaches a socket to a mesh only when it is a child of the mesh node (UCX in the file)
        d = tempfile.mkdtemp()
        r = self.val("parents", EXPORTABLE + (
            f"a = textured()\nr = vb.export_game('#Crate', engine='unreal', out={d!r})\nassert 'reimport pass' in r, r\n"
            "parents = {}\n"
            "for f in ('SM_Crate_Body', 'SM_Crate_Lid'):\n"
            "    before = set(bpy.data.objects)\n"
            f"    bpy.ops.import_scene.fbx(filepath=os.path.join({d!r}, f + '.fbx'))\n"
            "    for o in set(bpy.data.objects) - before:\n"
            "        if o.name.startswith('SOCKET_'):\n"
            "            parents[o.name.split('.')[0]] = o.parent.name.split('.')[0] if o.parent else None\n"
            "    for o in set(bpy.data.objects) - before:\n"
            "        bpy.data.objects.remove(o, do_unlink=True)\n"))
        self.assertEqual(r, {"SOCKET_Handle": "SM_Crate_Body", "SOCKET_Hinge": "SM_Crate_Lid"})

    def test_manifest_expect_values(self):
        d = tempfile.mkdtemp()
        r = self.val("(e['SM_Crate_Lid'], e['SM_Crate_Body'], dig, ntri)", EXPORTABLE + (
            f"a = textured()\nr = vb.export_game('#Crate', engine='unreal', out={d!r})\nassert 'reimport pass' in r, r\n"
            f"man = json.load(open(os.path.join({d!r}, 'manifest.json'), encoding='utf-8'))['exports']['unreal/' + a.uid]\n"
            "e = {m['name']: m['expect'] for m in man['meshes'].values()}\n"
            "dig = (len(man['export']['digest']), len(man['export']['files']))\n"
            "me_ = bpy.data.objects['SM_Crate_Lid'].data\nme_.calc_loop_triangles()\nntri = len(me_.loop_triangles)"))
        lid, body, dig, ntri = r

        def near(a, b, tol=1e-4):
            if isinstance(a, (list, tuple)):
                return len(a) == len(b) and all(near(x, y, tol) for x, y in zip(a, b))
            return abs(a - b) <= tol
        self.assertTrue(near(lid["bbox"], [[-0.5, -0.6, 0.0], [0.5, 0.0, 0.06]]), lid["bbox"])
        self.assertTrue(near(lid["sockets"]["SOCKET_Hinge"], [0.0, 0.0, 0.0]), lid["sockets"])
        ucx = lid["collision"]["UCX_SM_Crate_Lid_00"]
        self.assertTrue(near(ucx["rays"]["+z"], 0.06) and near(ucx["rays"]["-z"], 0.0), ucx["rays"])
        self.assertTrue(near(ucx["rays"]["-y"], -0.6) and near(ucx["rays"]["+y"], 0.0), ucx["rays"])
        self.assertEqual((lid["tris"], lid["uvs"], lid["slots"]), (ntri, 1, ["M_Crate_main"]))
        self.assertTrue(near(body["sockets"]["SOCKET_Handle"], [0.0, -0.36, 0.1]), body["sockets"])
        self.assertTrue(near(body["collision"]["UCX_SM_Crate_Body_00"]["rays"]["-y"], -0.34), body["collision"])
        self.assertTrue(near(body["bbox"], [[-0.5, -0.34, -0.25], [0.5, 0.3, 0.25]]), body["bbox"])
        self.assertEqual(dig, (32, 6))

    def test_export_godot_glb(self):
        d = tempfile.mkdtemp()
        r = self.val("(r, files, nodes, embedded, mats)", EXPORTABLE + (
            f"a = textured()\nr = vb.export_game('#Crate', engine='godot', out={d!r})\nfiles = sorted(os.listdir({d!r}))\n"
            f"js = G.filecheck.glb_json(os.path.join({d!r}, 'Crate.glb'))\n"
            "nodes = sorted(n['name'] for n in js['nodes'])\n"
            "embedded = all('uri' not in i and 'bufferView' in i for i in js['images']) and len(js['images']) == 3\n"
            "m = js['materials'][0]\n"
            "mats = (m['name'], 'occlusionTexture' in m, 'normalTexture' in m, "
            "sorted(m['pbrMetallicRoughness']))"))
        self.assertEqual(r[0], "export Crate: godot 1 GLB, 2 meshes, 2 collision, 2 sockets, reimport pass")
        self.assertEqual(r[1], ["Crate.glb", "manifest.json"])
        self.assertEqual(r[2], ["SM_Crate_Body", "SM_Crate_Lid", "SOCKET_Handle", "SOCKET_Hinge",
                                "UCX_SM_Crate_Body_00-convcolonly", "UCX_SM_Crate_Lid_00-convcolonly"])
        self.assertTrue(r[3])
        self.assertEqual(r[4], ("M_Crate_main", True, True, ["baseColorTexture", "metallicRoughnessTexture"]))

    def test_optional_maps_exported(self):
        d1, d2 = tempfile.mkdtemp(), tempfile.mkdtemp()
        r = self.val("(em, f1, man_t, scl, f2, emi)", EXPORTABLE + (
            "a = textured()\nimport numpy as np\ntd = tempfile.mkdtemp()\n"
            "h = G.ledger.current().step(a.uid, 'unwrap')['data']['uv']['main']['hash']\n"
            "glow = np.zeros((64, 64, 4), np.float32)\nglow[..., 0] = 1.0\nglow[..., 3] = 1.0\n"
            "G.texset.set_authored(a, 'main', 'Emissive', G.raster.save(os.path.join(td, 'e.png'), glow, srgb=True), h)\n"
            "G.texset.set_authored(a, 'main', 'Height', G.raster.save(os.path.join(td, 'h.png'), "
            "np.full((64, 64), 0.5, np.float32), bits=16), h)\n"
            "r_ = vb.merge('#Crate')\nassert r_.startswith('merge Crate: SM_'), r_\n"
            "b = next(n for n in bpy.data.materials['M_Crate_main'].node_tree.nodes if n.type == 'BSDF_PRINCIPLED')\n"
            "em = ([l.from_node.label for l in b.inputs['Emission Color'].links], "
            "b.inputs['Emission Strength'].default_value)\n"
            f"r1 = vb.export_game('#Crate', engine='unreal', out={d1!r})\nassert 'reimport pass' in r1, r1\n"
            f"f1 = sorted(os.listdir({d1!r}))\n"
            f"e1 = json.load(open(os.path.join({d1!r}, 'manifest.json'), encoding='utf-8'))['exports']['unreal/' + a.uid]\n"
            "man_t, scl = sorted(e1['textures']), e1['texture_scales']\n"
            f"r2 = vb.export_game('#Crate', engine='godot', out={d2!r})\nassert 'reimport pass' in r2, r2\n"
            f"f2 = sorted(os.listdir({d2!r}))\n"
            f"emi = 'emissiveTexture' in G.filecheck.glb_json(os.path.join({d2!r}, 'Crate.glb'))['materials'][0]\n"))
        em, f1, man_t, scl, f2, emi = r
        self.assertEqual(em, (["Emissive"], 1.0))                       # authored: strength 1
        self.assertTrue({"T_Crate_Emissive.png", "T_Crate_Height.png"} <= set(f1), f1)
        self.assertTrue({"T_Crate_Emissive.png", "T_Crate_Height.png"} <= set(man_t), man_t)
        self.assertEqual(scl, {"main": {"alpha": ["opaque", 0.5]}})      # no texture step: only merge's opaque alpha
        self.assertEqual(f2, ["Crate.glb", "T_Crate_Height.png", "manifest.json"])  # glTF has no height map
        self.assertTrue(emi)

    def test_nanite_in_manifest_and_job(self):
        d = tempfile.mkdtemp()
        r = self.val("(n0, st, n1, job)", EXPORTABLE + (
            "a = textured()\nimport json\n"
            f"man = lambda: json.load(open(os.path.join({d!r}, 'manifest.json'), encoding='utf-8'))"
            "['exports']['unreal/' + a.uid]\n"
            f"r1 = vb.export_game('#Crate', engine='unreal', out={d!r})\nassert 'reimport pass' in r1, r1\n"
            "n0 = man().get('nanite')\nvb.asset('#Crate', nanite=True)\n"  # export only: earlier steps stay done
            "st = tuple(G.status.state(a, s_) for s_ in ('plan', 'unwrap', 'merge', 'export/unreal'))\n"
            f"r2 = vb.export_game('#Crate', engine='unreal', out={d!r})\nassert 'reimport pass' in r2, r2\n"
            f"n1 = man().get('nanite')\n"
            f"job = json.load(open(G.engines.hosts.make_job('unreal', {d!r}, os.path.join({d!r}, 'job')), "
            "encoding='utf-8'))['nanite']\n"))
        self.assertEqual(r, (None, ("done", "done", "done", "stale"), True, True))

    def test_reimport_detects_wrong_scale(self):
        d = tempfile.mkdtemp()
        r = self.val("(r, os.listdir(" + repr(d) + "))", EXPORTABLE + (
            "a = textured()\nU = sys.modules[G.__name__ + '.engines.unreal']\nU.TEST_SCALE = 0.01\n"
            f"try:\n    r = vb.export_game('#Crate', engine='unreal', out={d!r})\nfinally:\n    U.TEST_SCALE = None\n"))
        self.assertIn("rolled back", r[0])
        self.assertIn("reimport: dims", r[0])
        self.assertEqual(r[1], [])

    def test_tangents_match_including_mirrored_island(self):
        r = self.val("(mirrored > 0, unmirrored > 0, cu, cg)", EXPORTABLE + (
            "a = textured(layout_A)\n"
            "for e in ('unreal', 'godot'):\n"
            "    r_ = vb.export_game('#Crate', engine=e, out=tempfile.mkdtemp())\n    assert 'reimport pass' in r_, r_\n"
            "me = bpy.data.objects['SM_Crate_Lid'].data\nme.calc_tangents(uvmap='UVMap')\n"
            "mirrored = sum(l.bitangent_sign < 0 for l in me.loops)\nunmirrored = sum(l.bitangent_sign > 0 for l in me.loops)\n"
            "L = G.ledger.current()\n"
            "def chk(e):\n"
            "    c = L.step(a.uid, 'export/' + e)['data']['checks']['SM_Crate_Lid']\n"
            "    return (c['normal_deg'] < 1.0, c['tangent_deg'] < 2.0, c['sign_errors'], c['unmatched'])\n"
            "cu, cg = chk('unreal'), chk('godot')"))
        self.assertEqual(r, (True, True, (True, True, 0, 0), (True, True, 0, 0)))


STEPS = ("plan", "pivot", "hardsurface", "freeze", "unwrap", "bake", "merge", "export")
FLOW = EXPORTABLE + '''
def layout_B(objs):
    crate_uvs(objs, 'B')
def states():
    a_ = G.asset.resolve('#Crate')
    return tuple(G.status.state(a_, s) for s in %r)
def uvhash():
    return G.ledger.current().step(G.asset.resolve('#Crate').uid, 'unwrap')['data']['uv']['main']['hash']
def run_all(out, engines=('unreal',), **unwrap):
    lines = [getattr(vb, s)('#Crate') for s in ('plan', 'pivot', 'hardsurface', 'freeze')]
    lines.append(vb.unwrap('#Crate', **unwrap))
    lines += [vb.bake('#Crate', budget_s=300), vb.merge('#Crate')]
    lines += [vb.export_game('#Crate', engine=e, out=out) for e in engines]
    return lines
def ran(lines):
    return tuple(not l.endswith(': unchanged') for l in lines)
''' % (STEPS,)


class Flow(BlenderCase):
    def test_crate_end_to_end(self):
        d = tempfile.mkdtemp()
        lines = self.val("lines", FLOW + (
            "build_crate()\nvb.asset('#Crate', res=512)\n"
            f"lines = run_all({d!r}, engines=('unreal', 'godot'), layout=layout_A)\n"))
        bad = [l for l in lines if any(w in l for w in ("conflict", "failed", "rolled back", "needs ", "edited"))]
        self.assertEqual(bad, [])
        self.assertEqual([l.split(" ", 1)[0] for l in lines], list(STEPS[:-1]) + ["export", "export"])
        self.assertTrue(lines[-2].endswith("reimport pass") and lines[-1].endswith("reimport pass"), lines[-2:])
        insp = self.c.call("inspect", target="pipeline:Crate")["text"].splitlines()
        self.assertEqual(insp[0], "Crate: 3 parts")
        self.assertEqual([l.split(" · ")[0] for l in insp[1:]],
                         ["plan done", "pivot done", "hardsurface done", "freeze done", "unwrap done", "bake 3/3 done", "merge done",
                          "export 2/2 done"])

    def test_incremental(self):
        d = tempfile.mkdtemp()
        r = self.val("res", FLOW + (
            "build_crate()\n"
            "mount = bpy.data.objects.new('Mount', None)\nbpy.context.scene.collection.objects.link(mount)\n"
            "mount.location = (0.0, -0.32, 0.25)\nbr = bpy.data.objects['Bracket']\nbr.parent = mount\n"
            "br.location = (0.0, 0.0, 0.0)\nbpy.context.view_layer.update()\n"
            "vb.asset('#Crate', res=512)\n"
            f"first = run_all({d!r})\nassert not any('conflict' in l or 'rolled' in l for l in first), first\n"
            "a = G.asset.resolve('#Crate')\n"
            "tex = crate_textures(tempfile.mkdtemp(), res=512)\n"
            "for m in ('BaseColor', 'Normal', 'ORM'):\n    G.texset.set_authored(a, 'main', m, tex['files'][m], uvhash())\n"
            f"run_all({d!r})\nassert states() == ('done',) * 8, states()\n"
            "res = {}\n"
            "def case(name, change, force_merge=False):\n"
            "    change()\n    bpy.context.view_layer.update()\n    s = states()\n"
            f"    lines = run_all({d!r})\n"
            "    if force_merge:\n"
            "        lines.append(vb.merge('#Crate', force=True))\n"
            f"        lines.append(vb.export_game('#Crate', engine='unreal', out={d!r}))\n"
            "    res[name] = (s, ran(lines), [l for l in lines if l.startswith('bake ')][0], states(), lines[6])\n"
            "def mount_move():\n    mount.location.x += 0.01\n"
            "def seam():\n    bpy.data.objects['Lid'].data.edges[0].use_seam = True\n"
            "def bevel():\n    bpy.data.objects['Lid'].modifiers['VB_Bevel'].width = 0.003\n"
            "def source_link():\n"
            "    nt = bpy.data.materials['Wood'].node_tree\n    rgb = nt.nodes.new('ShaderNodeRGB')\n"
            "    nt.links.new(rgb.outputs[0], nt.nodes['Principled BSDF'].inputs['Base Color'])\n"
            "def game_link():\n"
            "    nt = bpy.data.materials['M_Crate_main'].node_tree\n"
            "    nt.links.remove(next(l for l in nt.links if l.to_socket.name == 'Roughness'))\n"
            "def pixels():\n"
            "    img = bpy.data.images['T_Crate_BaseColor']\n    img.pixels[0:4] = (1.0, 0.0, 0.0, 1.0)\n"
            "def selection():\n"
            "    for o in bpy.context.view_layer.objects:\n        o.select_set(o.name == 'Lid')\n"
            "    bpy.context.view_layer.objects.active = bpy.data.objects['Body']\n"
            "case('mount', mount_move)\ncase('seam', seam)\ncase('bevel', bevel)\ncase('source_link', source_link)\n"
            "case('game_link', game_link, True)\ncase('pixels', pixels, True)\ncase('selection', selection)\n"))
        D, S = "done", "stale"
        T, F = True, False
        ok = ("done",) * 8
        self.assertEqual(r["mount"][:2], ((D, S, D, S, S, S, S, S), (F, T, F, T, F, T, T, T)))
        self.assertIn("1/2 units baked", r["mount"][2])  # only the body group (with the bracket) is baked again
        # the seam runs along the border of the lid's chamfer strip, inside a chart: the islands stay the same, but
        # the angle-based unwrap (midpoly parts in every Blender since unwrap 4, before only 4.2) lays the lid out a
        # few 1e-6 apart, enough for the pack to arrange the atlas anew (other UVs for every part, the authored maps
        # no longer fit): the export runs again. The minimum-stretch unwrap returned the same UVs
        self.assertEqual(r["seam"][:2], ((D, D, D, S, S, S, S, S), (F, F, F, T, T, T, T, T)))
        self.assertEqual(r["bevel"][:2], ((D, D, S, S, S, S, S, S), (F, F, T, T, T, T, T, T)))
        self.assertIn("2 AO groups,", r["bevel"][2])  # the auto layout repacks the shared atlas: both groups bake
        self.assertNotIn("units baked", r["bevel"][2])
        self.assertEqual(r["source_link"][:2], (ok, (F,) * 8))
        for k in ("game_link", "pixels"):
            self.assertEqual(r[k][0], (D, D, D, D, D, D, "edited", S), k)
            # merge refuses (protected), export needs it; force rebuilds the material as exported: export unchanged
            self.assertEqual(r[k][1], (F, F, F, F, F, F, T, T, T, F), k)
            self.assertTrue(r[k][4].startswith("merge Crate: edited by AI code: SM_Crate_Body, SM_Crate_Lid"), r[k][4])
        self.assertEqual(r["selection"][:2], (ok, (F,) * 8))
        for k, v in r.items():
            self.assertEqual(v[3], ok, k)

    def test_second_layout_conflict_then_reference(self):
        d = tempfile.mkdtemp()
        r = self.val("(r1, st, same_uv, layers, same_files, r2, uvhash() == hB, lines[-2:])", FLOW + (
            "import glob\nbuild_crate()\nvb.asset('#Crate', res=512)\n"
            "for s_ in ('plan', 'pivot', 'hardsurface', 'freeze'):\n    getattr(vb, s_)('#Crate')\n"
            "vb.unwrap('#Crate', layout=layout_B)\nhB = uvhash()\nvb.unwrap('#Crate', layout=layout_A)\nhA = uvhash()\n"
            "a = G.asset.resolve('#Crate')\n"
            "tA, tB = crate_textures(tempfile.mkdtemp(), layout='A'), crate_textures(tempfile.mkdtemp(), layout='B')\n"
            "G.paint.add_layer(a, 'main', 'BaseColor', tA['files']['paint_logo'], hA, 512)\n"
            f"run_all({d!r}, layout=layout_A)\n"
            f"def files():\n    return {{os.path.basename(p): G.facets.file(p) for p in glob.glob(os.path.join({d!r}, '*'))}}\n"
            "f0, uv0 = files(), G.facets.uv_layout(bpy.data.objects['Body_bake'].data)\n"
            "r1 = vb.unwrap('#Crate', layout=layout_B)\nst = G.status.state(a, 'unwrap')\n"
            "same_uv = G.facets.uv_layout(bpy.data.objects['Body_bake'].data) == uv0 and uvhash() == hA\n"
            "layers = [(l.name, l.uv == hA) for l in G.paint.layers(a, 'main')]\nsame_files = files() == f0\n"
            "G.paint.add_layer(a, 'main', 'BaseColor', tB['files']['paint_logo'], hB, 512)\n"
            "r2 = vb.unwrap('#Crate', layout=layout_B)\n"
            f"lines = run_all({d!r}, engines=('unreal', 'godot'), layout=layout_B)\n"))
        self.assertTrue(r[0].startswith("unwrap Crate: conflict: texset main: new UV layout"), r[0])
        self.assertEqual(r[1:5], ("conflict", True, [("paint_logo", True)], True))
        self.assertNotIn("conflict", r[5])
        self.assertTrue(r[6])
        self.assertTrue(all(l.endswith("reimport pass") for l in r[7]), r[7])


class ReviewFixes(BlenderCase):
    """Regression tests from the final review of stage 1a (C1, C2, I1-I8)."""

    def test_undo_of_second_run_is_stale(self):  # C1
        self.ex(FLOW + "build_crate()\nvb.asset('#Crate', res=512)\nfor s_ in ('plan', 'pivot', 'hardsurface', 'freeze'):\n"
                       "    getattr(vb, s_)('#Crate')\n", diff=False)
        self.ex("import bpy\nme = bpy.data.objects['Lid'].data\nfor v in me.vertices:\n    v.co.x *= 1.5\nme.update()",
                diff=False)
        self.val("[vb.hardsurface('#Crate'), vb.freeze('#Crate')]", G)
        self.c.call("undo")
        r = self.val("(G.status.state(G.asset.resolve('#Crate'), 'freeze'), vb.freeze('#Crate'), "
                     "round(bpy.data.objects['Lid_bake'].dimensions.x, 2))", G + "import bpy\n")
        self.assertEqual(r[0], "stale")
        self.assertNotEqual(r[1], "freeze Crate: unchanged")
        self.assertEqual(r[2], 1.5)

    def test_pivot_move_reruns_merge(self):  # C2
        d = tempfile.mkdtemp()
        r = self.val("(lines[6].endswith('unchanged'), tuple(round(v, 4) for v in sm.matrix_world.translation), states())",
                     FLOW + ("build_crate()\nvb.asset('#Crate', res=512)\n"
                             f"run_all({d!r}, layout=layout_A)\n"
                             "h = bpy.data.objects['Hinge']\nh.location.y -= 0.1\nbpy.context.view_layer.update()\n"
                             f"lines = run_all({d!r})\nsm = bpy.data.objects['SM_Crate_Lid']\n"))
        self.assertEqual(r, (False, (0.0, 0.2, 0.5), ("done",) * 8))

    def test_reimport_detects_misplaced_socket(self):  # C2 (placement check)
        r = self.val("r", EXPORTABLE + (
            "a = textured()\nU = sys.modules[G.__name__ + '.engines.unreal']\norig = U.export\n"
            "def shifted(mesh_obj, collision, sockets, dir, pivot=None, **kw):\n"
            "    for s in sockets:\n        s.location.x += 0.05\n"
            "    bpy.context.view_layer.update()\n"
            "    try:\n        return orig(mesh_obj, collision, sockets, dir, pivot, **kw)\n"
            "    finally:\n        for s in sockets:\n            s.location.x -= 0.05\n"
            "        bpy.context.view_layer.update()\n"
            "U.export = shifted\n"
            "try:\n    r = vb.export_game('#Crate', engine='unreal', out=tempfile.mkdtemp())\nfinally:\n    U.export = orig\n"))
        self.assertIn("rolled back", r)
        self.assertIn("reimport: socket SOCKET_", r)

    def test_two_engines_one_folder_keep_files(self):  # I1
        d = tempfile.mkdtemp()
        r = self.val("(sorted(os.listdir(d)), sorted(e['engine'] for e in man['exports'].values()), st, again, "
                     "os.path.isfile(os.path.join(d, 'SM_Crate_Lid.fbx')))", FLOW + (
            f"d = {d!r}\nbuild_crate()\nvb.asset('#Crate', res=512)\nrun_all(d, engines=('unreal', 'godot'), layout=layout_A)\n"
            "man = json.load(open(os.path.join(d, 'manifest.json'), encoding='utf-8'))\n"
            "os.remove(os.path.join(d, 'SM_Crate_Lid.fbx'))\n"
            "st = G.status.state(G.asset.resolve('#Crate'), 'export/unreal')\n"
            "again = vb.export_game('#Crate', engine='unreal', out=d)\n"))
        self.assertEqual(r[0], ["Crate.glb", "SM_Crate_Body.fbx", "SM_Crate_Lid.fbx", "T_Crate_ORM.png", "manifest.json"])
        self.assertEqual(r[1], ["godot", "unreal"])
        self.assertEqual(r[2], "stale")
        self.assertTrue(r[3].endswith("reimport pass"), r[3])
        self.assertTrue(r[4])

    def test_rollback_brings_the_exported_files_back(self):
        # spec 2, 14: vb.rollback of an export writes back the files it replaced and its manifest entry
        d = tempfile.mkdtemp()
        r = self.val("(o1 != o2, rb, o3 == o1, e3 == e1, files3 == files1, rbs)", FLOW + (
            f"d = {d!r}\nbuild_crate()\nvb.asset('#Crate', res=512)\nrun_all(d, layout=layout_A)\n"
            "orm = lambda: open(os.path.join(d, 'T_Crate_ORM.png'), 'rb').read()\n"
            "entry = lambda: json.load(open(os.path.join(d, 'manifest.json'), encoding='utf-8'))['exports']\n"
            "o1, e1, files1 = orm(), entry(), sorted(os.listdir(d))\n"
            "vb.bake('#Crate', samples=7, budget_s=300)\nvb.merge('#Crate')\n"
            "e2 = vb.export_game('#Crate', engine='unreal', out=d)\nassert e2.endswith('reimport pass'), e2\n"
            "o2 = orm()\nrb = vb.rollback('#Crate')\no3, e3, files3 = orm(), entry(), sorted(os.listdir(d))\n"
            "rbs = [vb.rollback('#Crate') for _ in range(3)]\n"))  # merge, bake, then the first export
        self.assertEqual(r[:5], (True, "rollback Crate: undid export/unreal", True, True, True))
        self.assertEqual(r[5][2], "rollback Crate: undid export/unreal", r)
        self.assertEqual(sorted(os.listdir(d)), [], r)  # the first export goes back to an empty folder

    def test_job_of_ended_session_fails(self):  # I2
        r = self.val("(s['state'], s['error'])", G + (
            "import os, time\nWK = G.worker\nL = G.ledger.current()\n"
            "L.jobs['9001'] = {'kind': 'ao', 'asset': 'zz', 'key': 'k', 'txn_mode': 'step', 'state': 'running', "
            "'dir': os.path.join(WK.session_dir(), '..', 'worker_4000000002', 'jobs', '9001'), 'created': time.time(), "
            "'limit_s': 14400, 'pid': 4000000002}\n"
            "s = WK.status('9001')\n"))
        self.assertEqual(r[0], "failed")
        self.assertIn("session ended", r[1])

    def test_hand_set_bevel_angle_adopted(self):  # I3
        r = self.val("(line.endswith('adopted Lid.VB_Bevel'), round(math.degrees(bv.angle_limit), 2), bv.harden_normals, "
                     "G.status.state(a, 'hardsurface'))", FLOW + (
            "import math\nbuild_crate()\nvb.asset('#Crate', res=512)\nvb.plan('#Crate')\nvb.hardsurface('#Crate')\n"
            "bv = bpy.data.objects['Lid'].modifiers['VB_Bevel']\nbv.angle_limit = math.radians(45)\nbv.harden_normals = False\n"
            "bpy.context.view_layer.update()\na = G.asset.resolve('#Crate')\nline = vb.hardsurface('#Crate')\n"
            "bv = bpy.data.objects['Lid'].modifiers['VB_Bevel']\n"))
        self.assertEqual(r, (True, 45.0, False, "done"))

    def test_rename_part_replaces_bake_mesh(self):  # I4
        r = self.val("(sorted(o.name for o in a.generated()), lines[-1].split(':')[1].split(',')[0].strip(), st)", FLOW + (
            "build_crate()\nvb.asset('#Crate', res=512)\n"
            "for s_ in ('plan', 'pivot', 'hardsurface', 'freeze', 'unwrap'):\n    getattr(vb, s_)('#Crate')\n"
            "bpy.data.objects['Lid'].name = 'Deckel'\n"
            "vb.asset('#Crate', rigid_groups={'body': ['Body', 'Bracket'], 'lid': ['Deckel']}, "
            "merge={'SM_Crate_Body': ['Body', 'Bracket'], 'SM_Crate_Lid': ['Deckel']})\n"
            "lines = [getattr(vb, s_)('#Crate') for s_ in ('plan', 'pivot', 'hardsurface', 'freeze', 'unwrap')]\n"
            "a = G.asset.resolve('#Crate')\n"
            "bpy.data.collections['Crate'].name = 'Kiste'\nst = G.status.state(G.asset.resolve('#Kiste'), 'plan')\n"))
        # 6 + 6 + 2 (the bracket's thin sides join its faces), not a fourth mesh's islands on top
        self.assertEqual(r, (["Body_bake", "Bracket_bake", "Deckel_bake"], "14 islands", "stale"))

    def test_list_assets_shared_object_conflict(self):  # I5
        r = self.val("(c1, c2, 'conflict' in l2, round(bv.width, 4) == w0)", G + (
            "import bpy\nx = vb.mesh('cube', 'X')\ny = vb.mesh('cube', 'Y', loc=(3, 0, 0))\n"
            "s = vb.mesh('cube', 'Shared', loc=(6, 0, 0))\n"
            "vb.asset([x, s])\nvb.plan([x, s])\nvb.hardsurface([x, s])\nbv = s.modifiers['VB_Bevel']\nw0 = round(bv.width, 4)\n"
            "vb.asset([y, s])\nc1 = G.asset.resolve([x, s]).conflicts\nc2 = G.asset.resolve([y, s]).conflicts\n"
            "l2 = vb.hardsurface([y, s], width=0.011)\n"))
        self.assertEqual(r, (["Shared"], ["Shared"], True, True))

    def test_export_out_follows_first_save(self):  # I6
        d = tempfile.mkdtemp()
        blend = os.path.join(d, "t.blend").replace("\\", "/")
        r = self.val("(os.path.normcase(out1) == os.path.normcase(os.path.join(os.path.dirname(bpy.data.filepath), "
                     "'export', 'unreal', 'Crate')), os.path.isfile(os.path.join(out1, 'SM_Crate_Body.fbx')), line)", FLOW + (
            "build_crate()\nvb.asset('#Crate', res=512)\n"
            "for s_ in ('plan', 'pivot', 'hardsurface', 'freeze'):\n    getattr(vb, s_)('#Crate')\n"
            "vb.unwrap('#Crate', layout=layout_A)\nvb.bake('#Crate', budget_s=300)\nvb.merge('#Crate')\n"
            "vb.export_game('#Crate', engine='unreal')\n"
            f"bpy.ops.wm.save_as_mainfile(filepath={blend!r})\n"
            "line = vb.export_game('#Crate', engine='unreal')\na = G.asset.resolve('#Crate')\n"
            "out1 = G.ledger.current().step(a.uid, 'export/unreal')['data']['out']\n"))
        self.ex("import bpy\nbpy.ops.wm.read_homefile(app_template='')\nvb.clear()", diff=False)
        self.assertEqual(r[:2], (True, True), r)

    def test_save_copy_keeps_images(self):  # I7
        d = tempfile.mkdtemp()
        blend = os.path.join(d, "t.blend").replace("\\", "/")
        cp = os.path.join(d, "c.blend").replace("\\", "/")
        r = self.val("(p1 == p0, os.path.isfile(p1), os.path.isdir(os.path.join(" + repr(d) + ", 'c.vibeblend', 'store')))",
                     FLOW + ("build_crate()\nvb.asset('#Crate', res=512)\n"
                             "for s_ in ('plan', 'pivot', 'hardsurface', 'freeze'):\n    getattr(vb, s_)('#Crate')\n"
                             "vb.unwrap('#Crate', layout=layout_A)\nvb.bake('#Crate', budget_s=300)\n"
                             f"bpy.ops.wm.save_as_mainfile(filepath={blend!r})\n"
                             "img = bpy.data.images['T_Crate_AO']\np0 = bpy.path.abspath(img.filepath)\n"
                             f"bpy.ops.wm.save_as_mainfile(filepath={cp!r}, copy=True)\n"
                             "p1 = bpy.path.abspath(img.filepath)\n"))
        self.ex("import bpy\nbpy.ops.wm.read_homefile(app_template='')\nvb.clear()", diff=False)
        self.assertEqual(r, (True, True, True))

    def test_save_copy_of_unsaved_file_keeps_images(self):  # a copy of an unsaved session: images stay valid
        d = tempfile.mkdtemp()
        cp = os.path.join(d, "c.blend").replace("\\", "/")
        r = self.val("(p1 == p0, os.path.isfile(p1), os.path.isfile(os.path.join(" + repr(d) + ", 'c.vibeblend', "
                     "'ledger.json')), G.status.state(G.asset.resolve('#Crate'), 'bake'), bpy.data.filepath)",
                     FLOW + ("build_crate()\nvb.asset('#Crate', res=512)\n"
                             "for s_ in ('plan', 'pivot', 'hardsurface', 'freeze'):\n    getattr(vb, s_)('#Crate')\n"
                             "vb.unwrap('#Crate', layout=layout_A)\nvb.bake('#Crate', budget_s=300)\n"
                             "img = bpy.data.images['T_Crate_AO']\np0 = bpy.path.abspath(img.filepath)\n"
                             f"bpy.ops.wm.save_as_mainfile(filepath={cp!r}, copy=True)\n"
                             "p1 = bpy.path.abspath(img.filepath)\n"))
        self.ex("import bpy\nbpy.ops.wm.read_homefile(app_template='')\nvb.clear()", diff=False)
        self.assertEqual(r, (True, True, True, "done", ""))

    def test_publish_failure_is_reported(self):  # I8
        d = tempfile.mkdtemp()
        os.makedirs(os.path.join(d, "SM_Crate_Body.fbx"))  # a folder where a file must go: the publish fails
        r = self.val("(r, G.status.state(G.asset.resolve('#Crate'), 'export/unreal'), sorted(os.listdir(d)))", FLOW + (
            f"d = {d!r}\nbuild_crate()\nvb.asset('#Crate', res=512)\n"
            "r = run_all(d, layout=layout_A)[-1]\n"))
        self.assertIn("failed", r[0])
        self.assertIn("publish", r[0])
        self.assertEqual(r[1], "failed")
        self.assertEqual(r[2], ["SM_Crate_Body.fbx"])  # nothing half-published, no temp files, no manifest



VERIFY = FLOW + '''
def exported(engine='unreal'):
    d_ = tempfile.mkdtemp(prefix='vb verify ')
    a_ = textured(layout=layout_A)
    r_ = vb.export_game('#Crate', engine=engine, out=d_)
    assert r_.endswith('reimport pass'), r_
    return a_, d_
def entry(d_, engine='unreal'):
    a_ = G.asset.resolve('#Crate')
    return json.load(open(os.path.join(d_, 'manifest.json'), encoding='utf-8'))['exports'][engine + '/' + a_.uid]
def vstate(engine='unreal'):
    return G.status.state(G.asset.resolve('#Crate'), 'engine_verify/' + engine)
'''


class EngineVerify(BlenderCase):
    def test_fake_mirror_passes(self):
        r = self.val("(r, e['verify'], e['export']['digest'], e['checks'], vstate())", VERIFY + (
            "a, d = exported()\nr = vb.engine_verify('#Crate', engine='unreal', fake='mirror', budget_s=900)\n"
            "e = entry(d)\n"))
        line, verify, dig, checks, state = r
        self.assertEqual(line, "engine_verify Crate: unreal meta pass, material pass, channels pass")
        self.assertEqual(verify["material"]["default"], "pass")
        self.assertEqual((verify["meta"], verify["channels"], verify["for"], verify["engine"]),
                         ("pass", {"default": "pass"}, dig, "fake (test build)"))  # engines report build strings
        self.assertEqual((checks["meta"], checks["material"], checks["channels"]), ("pass", "pass", "pass"))
        self.assertEqual(state, "done")

    def test_busy_skips_render(self):
        r = self.val("(r, e['verify']['material'], e['verify']['why'].get('material'))", VERIFY + (
            "a, d = exported()\nos.environ['VIBEBLEND_TEST_BUSY'] = '1'\n"
            "try:\n    r = vb.engine_verify('#Crate', engine='unreal', fake='mirror', budget_s=900)\n"
            "finally:\n    os.environ.pop('VIBEBLEND_TEST_BUSY', None)\ne = entry(d)\n"))
        self.assertEqual(r[0], "engine_verify Crate: unreal meta pass, material skipped (user busy (test)), "
                               "channels skipped")
        self.assertEqual(r[1], {"default": "skipped"})
        self.assertEqual(r[2], {"default": "user busy (test)"})

    def test_engine_missing(self):
        r = self.val("(r, vstate())", VERIFY + (
            "a, d = exported()\nos.environ['VIBEBLEND_UE'] = tempfile.mkdtemp()\n"
            "try:\n    r = vb.engine_verify('#Crate', engine='unreal')\n"
            "finally:\n    os.environ.pop('VIBEBLEND_UE', None)\n"))
        self.assertEqual(r, ("engine_verify Crate: unreal not found (set VIBEBLEND_UE)", "failed"))

    def test_fake_engine_crash(self):
        r = self.val("(r1, s1, r2, vstate(), 'verify' in entry(d))", VERIFY + (
            "a, d = exported()\nr1 = vb.engine_verify('#Crate', engine='unreal', fake='crash', budget_s=900)\n"
            "s1 = vstate()\nr2 = vb.engine_verify('#Crate', engine='unreal', fake='mirror', budget_s=900)\n"))
        r1, s1, r2, s2, has_verify = r
        self.assertTrue(r1.startswith("engine_verify Crate: unreal failed: engine run ended without a report "
                                      "(exit code 3); log: "), r1)
        self.assertEqual(s1, "failed")
        self.assertEqual(r2, "engine_verify Crate: unreal meta pass, material pass, channels pass")
        self.assertEqual((s2, has_verify), ("done", True))

    def test_reexport_makes_verify_stale(self):
        r = self.val("(s0, s1, r2, s2, 'verify' in e, e['checks']['meta'])", VERIFY + (
            "a, d = exported()\nvb.engine_verify('#Crate', engine='unreal', fake='mirror', budget_s=900)\n"
            "s0 = vstate()\nbpy.data.objects['SOCKET_Handle'].location.x += 0.02\nbpy.context.view_layer.update()\n"
            "s1 = vstate()\nr2 = run_all(d)[-1]\ns2 = vstate()\ne = entry(d)\n"))
        self.assertEqual(r[:2], ("done", "stale"))
        self.assertTrue(r[2].endswith("reimport pass"), r[2])
        self.assertEqual(r[3:], ("stale", False, "not_run"))

    def test_unchanged_second_call(self):
        r = self.val("(r1, r2)", VERIFY + (
            "a, d = exported()\nr1 = vb.engine_verify('#Crate', engine='unreal', fake='mirror', budget_s=900)\n"
            "r2 = vb.engine_verify('#Crate', engine='unreal', fake='mirror', budget_s=900)\n"))
        self.assertEqual(r[0], "engine_verify Crate: unreal meta pass, material pass, channels pass")
        self.assertEqual(r[1], "engine_verify Crate: unchanged")

    def test_busy_run_renders_when_free(self):
        # a render skipped while the user was busy stays open: the next call, with the user free, renders
        r = self.val("(r1, r2)", VERIFY + (
            "a, d = exported()\nos.environ['VIBEBLEND_TEST_BUSY'] = '1'\n"
            "try:\n    r1 = vb.engine_verify('#Crate', engine='unreal', fake='mirror', budget_s=900)\n"
            "finally:\n    os.environ.pop('VIBEBLEND_TEST_BUSY', None)\n"
            "r2 = vb.engine_verify('#Crate', engine='unreal', fake='mirror', budget_s=900)\n"))
        self.assertIn("material skipped (user busy (test))", r[0])
        self.assertEqual(r[1], "engine_verify Crate: unreal meta pass, material pass, channels pass")

    def test_busy_late_stops_renders(self):
        # the user starts a game after the job began: no further renders (Blender references, engine), meta runs
        r = self.val("(r, res['views'])", VERIFY + (
            "a, d = exported()\nos.environ['VIBEBLEND_TEST_BUSY'] = 'after:1'\n"
            "try:\n    r = vb.engine_verify('#Crate', engine='unreal', fake='mirror', budget_s=900)\n"
            "finally:\n    os.environ.pop('VIBEBLEND_TEST_BUSY', None)\n"
            "L_ = G.ledger.current()\nrec = L_.step(G.asset.resolve('#Crate').uid, 'engine_verify/unreal')\n"
            "res = json.load(open(L_.store.path(rec['files']['result']), encoding='utf-8'))\n"))
        self.assertEqual(r[0], "engine_verify Crate: unreal meta pass, material skipped (user busy (test)), "
                               "channels skipped")
        self.assertEqual(r[1], {})

    def test_busy_first_unreal_run_waits(self):
        # the first Unreal run in the test project compiles shaders (minutes, all cores): not while the user plays
        r = self.val("(r, vstate(), entry(d)['checks']['meta'])", VERIFY + (
            "a, d = exported()\nos.environ['VIBEBLEND_TEST_BUSY'] = '1'\n"
            "try:\n    r = vb.engine_verify('#Crate', engine='unreal', fake='unprepared', budget_s=900)\n"
            "finally:\n    os.environ.pop('VIBEBLEND_TEST_BUSY', None)\n"))
        self.assertEqual(r[0], "engine_verify Crate: unreal meta skipped (user busy (test); first run compiles "
                               "shaders), material skipped (user busy (test)), channels skipped")
        self.assertEqual(r[1:], ("done", "skipped"))

    def test_channel_faults(self):
        # substitute-material passes against Blender's: swapped ORM channels and BaseColor without sRGB fail, by name
        r = self.val("(r1, w1, r2, w2, vstate(), e['checks']['channels'])", VERIFY + (
            "a, d = exported()\n"
            "def why_():\n"
            "    L_ = G.ledger.current()\n"
            "    return L_.step(G.asset.resolve('#Crate').uid, 'engine_verify/unreal')['data']['why']['channels']\n"
            "r1 = vb.engine_verify('#Crate', engine='unreal', fake='mirror', faults=['orm_swapped'], budget_s=900)\n"
            "w1 = why_()\n"
            "r2 = vb.engine_verify('#Crate', engine='unreal', fake='mirror', faults=['basecolor_linear'], "
            "budget_s=900)\nw2 = why_()\ne = entry(d)\n"))
        r1, w1, r2, w2, state, checks = r
        self.assertEqual(r1, "engine_verify Crate: unreal meta pass, material pass, channels fail")
        self.assertIn("ORM channels swapped?", w1["default"])
        self.assertEqual(r2, "engine_verify Crate: unreal meta pass, material pass, channels fail")
        self.assertIn("read as linear: sRGB off?", w2["default"])
        self.assertEqual((state, checks), ("failed", "fail"))

    def test_gloss_fault(self):
        # the engine shows no highlight under the 'spec' light: the steel region (metallic, roughness 0.35) is duller
        # than Blender's, the wood (roughness 0.65) stays within the tolerance; the channels still pass
        r = self.val("(r, w, g, e['checks']['material'])", VERIFY + (
            "a, d = exported()\n"
            "r = vb.engine_verify('#Crate', engine='unreal', fake='mirror', faults=['no_specular'], budget_s=900)\n"
            "L_ = G.ledger.current()\ns_ = L_.step(G.asset.resolve('#Crate').uid, 'engine_verify/unreal')\n"
            "w = s_['data']['why']['material']\n"
            "res_ = json.load(open(L_.store.path(s_['files']['result']), encoding='utf-8'))\n"
            "g = res_['views']['default']['front']['gloss']\ne = entry(d)\n"))
        line, why, gloss, checks = r
        self.assertEqual(line, "engine_verify Crate: unreal meta pass, material fail, channels pass")
        self.assertIn("gloss: roughness 0.35, metal", why["default"])
        self.assertIn("engine duller", why["default"])
        self.assertNotIn("roughness 0.65", why["default"])
        self.assertEqual(gloss["result"], "fail")
        self.assertEqual(checks, "fail")


S2 = EXPORTABLE + (
    "def chain2():\n"
    "    build_crate()\n"
    "    vb.asset('#Crate', part_workflows={'Lid': 'bevelbake', 'Bracket': 'highlow'})\n"
    "    out = [getattr(vb, s_)('#Crate') for s_ in ('plan', 'pivot', 'hardsurface', 'highpoly', 'lowpoly', 'freeze')]\n"
    "    out.append(vb.unwrap('#Crate', res=512))\n"
    "    return out\n"
    "def snap():\n"
    "    a_ = G.asset.resolve('#Crate')\n"
    "    return {o.name: (G.facets.geometry(o.data), G.facets.uv_layout(o.data) if o.data.uv_layers else None)\n"
    "            for o in a_.generated() if o.type == 'MESH' and o.name.endswith(('_bake', '_high'))}\n"
    "BAD = ('failed', 'conflict', 'rolled back', 'needs')\n")


class Stage2(BlenderCase):
    def test_three_workflows_to_export(self):
        r = self.val("(lines, errs)", S2 + (
            "lines = chain2()\nlines.append(vb.bake('#Crate', budget_s=300))\na_ = G.asset.resolve('#Crate')\n"
            "tex = crate_textures(tempfile.mkdtemp(), res=512)\n"
            "h = G.ledger.current().step(a_.uid, 'unwrap')['data']['uv']['main']['hash']\n"
            "for m in ('BaseColor', 'Normal', 'ORM'):\n    G.texset.set_authored(a_, 'main', m, tex['files'][m], h)\n"
            "lines.append(vb.merge('#Crate'))\n"
            "lines.append(vb.export_game('#Crate', engine='unreal', out=tempfile.mkdtemp()))\n"
            "lines.append(vb.export_game('#Crate', engine='godot', out=tempfile.mkdtemp()))\n"
            "errs = [f.id for f in G.checks.run(a_)[0] if f.severity == 'error']\n"))
        lines, errs = r
        for line in lines:
            self.assertFalse(any(w in line for w in ("failed", "conflict", "rolled back", "needs")), line)
        self.assertTrue(lines[3].startswith("highpoly Crate: 1 part subd L2"), lines[3])
        self.assertTrue(lines[4].startswith("lowpoly Crate: 1 part from source"), lines[4])
        self.assertIn("reimport pass", lines[-2])
        self.assertIn("reimport pass", lines[-1])
        self.assertEqual(errs, [])

    def test_determinism_geometry(self):
        # object uids are random per build (and part of the input keys): the outputs and lines must match
        r = self.val("(l1 == l2, s1 == s2, len(s1), [a for a, b in zip(l1, l2) if a != b])", S2 + (
            "l1 = chain2()\ns1 = snap()\nvb.clear()\nl2 = chain2()\ns2 = snap()\n"))
        self.assertTrue(r[0], r[3])
        self.assertTrue(r[1])
        self.assertEqual(r[2], 4)  # Body_bake, Bracket_bake, Lid_bake, Bracket_high

    def test_stage2_output_budget(self):
        r = self.val("(lines, st, len(G.status._step_names(G.asset.resolve('#Crate'))))", S2 + (
            "lines = chain2()\nst = vb.status('#Crate')\n"))
        lines, st, n = r
        for line in lines:
            self.assertLessEqual(len(line), 160, line)
        self.assertLessEqual(sum(len(l) for l in lines) / 4, 400, lines)
        names = [l.split()[0] for l in st.splitlines()[1:]]
        self.assertEqual(len(names), n, st)
        self.assertEqual(len(set(names)), n, st)
        self.assertIn("highpoly", names)


class Lightmap(BlenderCase):
    def test_merge_adds_the_layer(self):
        r = self.val("(names, act, st, rec)", EXPORTABLE + (
            "a = textured()\nvb.asset('#Crate', lightmap=128)\nr_ = vb.merge('#Crate')\n"
            "assert r_.startswith('merge Crate: SM_'), r_\n"
            "o = bpy.data.objects['SM_Crate_Body']\nnames = [l.name for l in o.data.uv_layers]\n"
            "act = (o.data.uv_layers.active.name, [l.name for l in o.data.uv_layers if l.active_render])\n"
            "st = G.lightmap.stats(o.data, 128)\n"
            "rec = G.ledger.current().step(a.uid, 'merge')['data']['lightmap']\n"))
        names, act, st, rec = r
        self.assertEqual(names, ["UVMap", "UVLightmap"])
        self.assertEqual(act, ("UVMap", ["UVMap"]))           # the game material and bakes keep reading UVMap
        self.assertEqual((st["overlap_px"], st["close"]), (0, 0), st)
        self.assertGreater(st["spread"][0], 0.6, st)
        self.assertLess(st["spread"][1], 1.67, st)
        self.assertEqual(rec, {"SM_Crate_Body": 128, "SM_Crate_Lid": 128})

    def test_off_again_drops_the_layer(self):
        r = self.val("(names, rec)", EXPORTABLE + (
            "a = textured()\nvb.asset('#Crate', lightmap=True)\nvb.merge('#Crate')\n"
            "vb.asset('#Crate', lightmap=False)\nvb.merge('#Crate')\n"
            "names = [l.name for l in bpy.data.objects['SM_Crate_Body'].data.uv_layers]\n"
            "rec = G.ledger.current().step(a.uid, 'merge')['data']['lightmap']\n"))
        self.assertEqual(r, (["UVMap"], {}))

    def test_check_flags_overlap_and_close_islands(self):
        r = self.val("(clean, bad, worse)", EXPORTABLE + (
            "a = textured()\nvb.asset('#Crate', lightmap=64)\nvb.merge('#Crate')\n"
            "ids = lambda: sorted(f.id for f in G.checks.run(a)[0] if f.id.startswith('uv2.'))\n"
            "clean = ids()\n"
            "o = bpy.data.objects['SM_Crate_Lid']\nl = o.data.uv_layers['UVLightmap']\n"
            "for d in l.data:\n    d.uv = (d.uv[0] * 0.2, d.uv[1] * 0.2)\n"   # everything into one corner: gaps under 2 px
            "bad = [(f.id, f.severity) for f in G.checks.run(a)[0] if f.id.startswith('uv2.')]\n"
            "for d in l.data:\n    d.uv = (d.uv[0] % 0.04, d.uv[1] % 0.04)\n"   # folded onto each other
            "worse = [(f.id, f.severity) for f in G.checks.run(a)[0] if f.id.startswith('uv2.')]\n"))
        clean, bad, worse = r
        self.assertEqual(clean, [])
        self.assertEqual(bad, [("uv2.lightmap:SM_Crate_Lid", "warn")])
        self.assertEqual(worse, [("uv2.lightmap:SM_Crate_Lid", "error")])

    def test_check_is_silent_without_lightmap(self):
        r = self.val("ids", EXPORTABLE + (
            "a = textured()\nvb.merge('#Crate')\n"
            "ids = [f.id for f in G.checks.run(a)[0] if f.id.startswith('uv2.')]\n"))
        self.assertEqual(r, [])

    def test_check_follows_the_merge_call_parameter(self):
        r = self.val("(clean, bad)", EXPORTABLE + (
            "a = textured()\nvb.merge('#Crate', lightmap=64)\n"
            "assert a.config.get('lightmap') is None, a.config\n"
            "ids = lambda: [(f.id, f.severity) for f in G.checks.run(a)[0] if f.id.startswith('uv2.')]\n"
            "clean = ids()\n"
            "l = bpy.data.objects['SM_Crate_Lid'].data.uv_layers['UVLightmap']\n"
            "for d in l.data:\n    d.uv = (d.uv[0] * 0.2, d.uv[1] * 0.2)\n"
            "bad = ids()\n"))
        self.assertEqual(r, ([], [("uv2.lightmap:SM_Crate_Lid", "warn")]))

    def test_export_counts_two_uv_channels(self):
        d = tempfile.mkdtemp()
        r = self.val("(r, uvs, lm)", EXPORTABLE + (
            f"a = textured()\nvb.asset('#Crate', lightmap=64)\nvb.merge('#Crate')\nr = vb.export_game('#Crate', engine='godot', out={d!r})\nassert 'reimport pass' in r, r\n"
            f"e = json.load(open(os.path.join({d!r}, 'manifest.json'), encoding='utf-8'))['exports']['godot/' + a.uid]\n"
            "uvs = sorted(m['expect']['uvs'] for m in e['meshes'].values())\nlm = e['lightmap']\n"))
        self.assertTrue(r[0].endswith("reimport pass"), r[0])
        self.assertEqual(r[1:], ([2, 2], {"SM_Crate_Body": 64, "SM_Crate_Lid": 64}))

    def test_stacked_islands_are_separated(self):
        r = self.val("(st['islands'], st['overlap_px'], st['close'])", G + (
            "import bpy, bmesh\nbm = bmesh.new()\n"
            "bmesh.ops.create_grid(bm, x_segments=2, y_segments=1, size=0.5)\n"
            "me = bpy.data.meshes.new('Stack')\nbm.to_mesh(me)\nbm.free()\n"
            "uv = me.uv_layers.new(name='UVMap')\n"
            "for p in me.polygons:\n"
            "    for k, li in enumerate(p.loop_indices):\n"
            "        uv.data[li].uv = ((0, 0), (1, 0), (1, 1), (0, 1))[k]\n"   # both quads on the same island spot
            "o = bpy.data.objects.new('Stack', me)\nbpy.context.scene.collection.objects.link(o)\n"
            "G.lightmap.make(o, 64)\nst = G.lightmap.stats(o.data, 64)\n"))
        self.assertEqual(r, (2, 0, 0))


class MeshOpt(BlenderCase):
    def test_export_reorders_copies_only(self):
        d = tempfile.mkdtemp()
        r = self.val("(line, acmr, same, tris)", EXPORTABLE + (
            "a = textured()\nsm = bpy.data.objects['SM_Crate_Body']\n"
            "before = [tuple(p.vertices) for p in sm.data.polygons]\n"
            f"line = vb.export_game('#Crate', engine='unreal', out={d!r})\nassert 'reimport pass' in line, line\n"
            f"e = json.load(open(os.path.join({d!r}, 'manifest.json'), encoding='utf-8'))['exports']['unreal/' + a.uid]\n"
            "acmr = {m['name']: m['checks']['acmr'] for m in e['meshes'].values()}\n"
            "same = before == [tuple(p.vertices) for p in sm.data.polygons]\n"
            "tris = {m['name']: m['expect']['tris'] for m in e['meshes'].values()}\n"
            "leak = [m.name for m in bpy.data.meshes if '~vbopt~' in m.name]\nassert not leak, leak\n"))
        line, acmr, same, tris = r
        self.assertEqual(line, "export Crate: unreal 2 base FBX, 2 UCX, 2 sockets, reimport pass")
        self.assertTrue(same)                                    # the scene mesh is untouched
        for name, (b, a) in acmr.items():
            self.assertLessEqual(a, b + 1e-9, name)
        self.assertEqual(sorted(tris), ["SM_Crate_Body", "SM_Crate_Lid"])

    def test_files_name_meshes_plainly_and_godot_reports_file_acmr(self):
        d, g = tempfile.mkdtemp(), tempfile.mkdtemp()
        r = self.val("(fbx, glb, acmr_u, acmr_g, read, names, back)", EXPORTABLE + (
            "a = textured()\n"
            "orig = {o.name: o.data.name for o in (bpy.data.objects['SM_Crate_Body'], bpy.data.objects['SM_Crate_Lid'])}\n"
            f"assert 'reimport pass' in vb.export_game('#Crate', engine='unreal', out={d!r})\n"
            f"assert 'reimport pass' in vb.export_game('#Crate', engine='godot', out={g!r})\n"
            "fbx = sorted(G.filecheck.fbx_corners(os.path.join(" + repr(d) + ", 'SM_Crate_Body.fbx')))\n"
            f"glbp = [os.path.join({g!r}, f) for f in os.listdir({g!r}) if f.endswith('.glb')][0]\n"
            "glb = sorted(G.filecheck.glb_indices(glbp))\n"
            f"eu = json.load(open(os.path.join({d!r}, 'manifest.json'), encoding='utf-8'))['exports']['unreal/' + a.uid]\n"
            f"eg = json.load(open(os.path.join({g!r}, 'manifest.json'), encoding='utf-8'))['exports']['godot/' + a.uid]\n"
            "acmr_u = [len(m['checks']['acmr']) for m in eu['meshes'].values()]\n"
            "acmr_g = [len(m['checks']['acmr']) for m in eg['meshes'].values()]\n"
            "bufs = G.filecheck.glb_indices(glbp)\n"
            "read = {}\n"
            "for m in eg['meshes'].values():\n"
            "    bs = bufs[m['name']]\n"
            "    t = sum(len(b) // 3 for b in bs)\n"
            "    read[m['name']] = (m['checks']['acmr'][2], sum(G.meshopt.acmr(b.reshape(-1, 3)) * (len(b) // 3) for b in bs) / t)\n"
            "names = sorted(m.name for m in bpy.data.meshes if '~vb' in m.name)\n"
            "back = {o: bpy.data.objects[o].data.name for o in orig} == orig\n"))
        fbx, glb, acmr_u, acmr_g, read, names, back = r
        self.assertIn("SM_Crate_Body", fbx)
        self.assertEqual([n for n in fbx + glb if "~vb" in n], [])
        self.assertEqual([n for n in glb if not n.startswith("UCX_")], ["SM_Crate_Body", "SM_Crate_Lid"])
        self.assertEqual((acmr_u, acmr_g), ([2, 2], [3, 3]))
        for name, (shown, got) in read.items():
            self.assertAlmostEqual(shown, got, delta=0.0006, msg=name)
        self.assertEqual(names, [])
        self.assertTrue(back)                                    # the data blocks have their own names again

    def test_shape_keys_keep_the_original(self):
        r = self.val("(skipped, has, names)", G + (
            "import bpy\nbpy.ops.mesh.primitive_uv_sphere_add(segments=16, ring_count=8)\no = bpy.context.object\no.name = 'Morph'\n"
            "o.shape_key_add(name='Basis')\nk = o.shape_key_add(name='Big')\n"
            "for p in k.data:\n    p.co *= 1.2\n"
            "me0 = o.data\nS = G.steps.export\n"
            "with S._optimized([o]) as d:\n"
            "    skipped, has = dict(d.skipped), 'Morph' in d\n"
            "names = [m.name for m in bpy.data.meshes if '~vb' in m.name]\n"))
        self.assertEqual(r, ({"Morph": "shape keys"}, False, []))

    def test_copy_carries_every_attribute(self):
        r = self.val("(res, leak)", G + (
            "import bpy, random\nrandom.seed(7)\nn = 24\n"
            "co = [(i, j, 0.1 * ((i * 7 + j * 3) % 5)) for j in range(n + 1) for i in range(n + 1)]\n"
            "faces = [(j * (n + 1) + i, j * (n + 1) + i + 1, (j + 1) * (n + 1) + i + 1, (j + 1) * (n + 1) + i)\n"
            "         for j in range(n) for i in range(n)]\n"
            "random.shuffle(faces)\n"
            "me = bpy.data.meshes.new('Rich')\nme.from_pydata(co, [], faces)\n"
            "me.polygons.foreach_set('use_smooth', [k % 3 != 0 for k in range(len(faces))])\n"
            "for k, p in enumerate(me.polygons):\n    p.material_index = k % 2\n"
            "mats = [bpy.data.materials.new('MA'), bpy.data.materials.new('MB')]\n"
            "for m_ in mats:\n    me.materials.append(m_)\n"
            "u1 = me.uv_layers.new(name='UVMap')\nu2 = me.uv_layers.new(name='UVLightmap')\n"
            "for li, lp in enumerate(me.loops):\n"
            "    x, y, _z = me.vertices[lp.vertex_index].co\n"
            "    u1.data[li].uv = (x / n, y / n)\n    u2.data[li].uv = (y / n * 0.5, x / n * 0.5 + li % 2 * 0.001)\n"
            "col = me.color_attributes.new('Col', 'BYTE_COLOR', 'CORNER')\n"
            "for li in range(len(me.loops)):\n    col.data[li].color = ((li % 7) / 7, 0.5, 0.25, 1.0)\n"
            "w = me.attributes.new('weight_test', 'FLOAT', 'POINT')\n"
            "for vi in range(len(me.vertices)):\n    w.data[vi].value = vi * 0.5\n"
            "me.update()\n"
            "me.edges[5].use_edge_sharp = True\n"
            "import mathutils\n"
            "me.normals_split_custom_set([mathutils.Vector((me.vertices[lp.vertex_index].co.x / n - 0.5, 0.3, 1.0)).normalized()\n"
            "                             for lp in me.loops])\n"
            "o = bpy.data.objects.new('Rich', me)\nbpy.context.scene.collection.objects.link(o)\n"
            "S = G.steps.export\n"
            "def sig(m):\n"
            "    out = []\n"
            "    u1_, u2_, c_ = m.uv_layers['UVMap'].data, m.uv_layers['UVLightmap'].data, m.color_attributes['Col'].data\n"
            "    wt = m.attributes['weight_test'].data\n"
            "    for p in m.polygons:\n"
            "        cen = tuple(round(x, 4) for x in p.center)\n"
            "        li = p.loop_indices[0]\n"
            "        out.append((cen, p.material_index, p.use_smooth, tuple(round(x, 4) for x in u1_[li].uv),\n"
            "                    tuple(round(x, 4) for x in u2_[li].uv), tuple(round(x, 3) for x in c_[li].color),\n"
            "                    wt[m.loops[li].vertex_index].value))\n"
            "    return sorted(out)\n"
            "with S._optimized([o]) as d:\n"
            "    cp = d.get('Rich')\n"
            "    b, a = d.acmr['Rich']\n"
            "    res = (d.skipped, cp is not None, a < b, sig(cp) == sig(me) if cp else None,\n"
            "           [u.name for u in cp.uv_layers] if cp else None, [m_.name for m_ in cp.materials] if cp else None,\n"
            "           sum(e.use_edge_sharp for e in cp.edges) == sum(e.use_edge_sharp for e in me.edges) if cp else None,\n"
            "           len(cp.polygons) == len(me.polygons) if cp else None, cp.has_custom_normals if cp else None)\n"
            "leak = [m_.name for m_ in bpy.data.meshes if '~vbopt~' in m_.name]\n"))
        self.assertEqual(r[0], ({}, True, True, True, ["UVMap", "UVLightmap"], ["MA", "MB"], True, True, True))
        self.assertEqual(r[1], [])

    def test_copy_shows_the_exact_custom_normals(self):
        # a LOD level: custom normals per corner (lod.build); re-set on the copy they were re-encoded and moved by
        # ~0.003 deg, which MikkTSpace turned into 1 deg of tangent at a badly conditioned fan (test_game_budgets)
        r = self.val("(res, leak)", G + (
            "import bpy, random, numpy as np\nrandom.seed(3)\nn = 24\n"
            "co = np.array([(i, j, 0.1 * ((i * 7 + j * 3) % 5)) for j in range(n + 1) for i in range(n + 1)], float)\n"
            "tri = []\n"
            "for j in range(n):\n    for i in range(n):\n"
            "        q_ = (j * (n + 1) + i, j * (n + 1) + i + 1, (j + 1) * (n + 1) + i + 1, (j + 1) * (n + 1) + i)\n"
            "        tri += [(q_[0], q_[1], q_[2]), (q_[0], q_[2], q_[3])]\n"
            "random.shuffle(tri)\ntri = np.array(tri)\nk_ = np.arange(tri.size)\n"
            "nrm = np.stack([co[tri.ravel(), 0] / n - 0.5 + 0.03 * (k_ % 5), 0.3 + 0.02 * (k_ % 3), np.ones(tri.size)], 1)\n"
            "nrm /= np.linalg.norm(nrm, axis=1, keepdims=True)\n"
            "me = G.steps.lod.build('Level', {'co': co, 'tri': tri, 'uv': co[tri.ravel(), :2] / n,\n"
            "                                 'mat': np.zeros(len(tri), int)}, nrm.reshape(-1, 3, 3), [])\n"
            "o = bpy.data.objects.new('Level', me)\nbpy.context.scene.collection.objects.link(o)\n"
            "S, FC = G.steps.export, G.filecheck\n"
            "def corners(m):\n"   # per corner, in an order both share: (its triangle's centre, its point)
            "    c = FC.mesh_corners(m)\n"
            "    key = np.concatenate([c['pos'].reshape(-1, 3, 3).mean(1).repeat(3, 0), c['pos']], 1)\n"
            "    order = np.lexsort(key.T)\n"
            "    return {k: v[order] for k, v in c.items()}\n"
            "with S._optimized([o]) as d:\n"
            "    cp = d.get('Level')\n"
            "    res = (d.skipped, cp is not None and cp.has_custom_normals)\n"
            "    if cp is not None:\n"
            "        a_, b_ = corners(me), corners(cp)\n"
            "        res += (bool(np.array_equal(a_['pos'], b_['pos']) and np.array_equal(a_['uv'], b_['uv'])),\n"
            "                int((a_['n'] != b_['n']).any(1).sum()), float(FC._angles(a_['t'], b_['t']).max()) < 1e-3,\n"
            "                int((a_['sign'] != b_['sign']).sum()))\n"
            "leak = [m_.name for m_ in bpy.data.meshes if '~vb' in m_.name]\n"))
        self.assertEqual(r[0], ({}, True, True, 0, True, 0))   # bit for bit the mesh's normals, the same tangents
        self.assertEqual(r[1], [])


if __name__ == "__main__":
    unittest.main()
