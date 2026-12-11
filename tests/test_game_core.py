"""Game pipeline core against headless Blender: VIBEBLEND_BLENDER=... python -m unittest tests.test_game_core -v"""
import os
import tempfile
import unittest

from tests._blender import G, BlenderCase

CUBE = G + "import bpy\no = vb.mesh('cube', 'A')\nme = o.data\n"


class Core(BlenderCase):
    # --- ids
    def test_uid_stable_on_rename(self):
        u0, u1 = self.val("(u, G.ids.uid(o))", CUBE + "u = G.ids.uid(o)\no.name = 'X'")
        self.assertEqual(u0, u1)
        self.assertRegex(u0, r"^[0-9a-f]{12}$")

    def test_duplicate_gets_new_uid(self):
        n, same, differs = self.val(
            "(n, G.ids.uid(o) == u, G.ids.uid(c) != u)",
            CUBE + "u = G.ids.uid(o)\nc = o.copy()\nbpy.context.collection.objects.link(c)\nn = G.ids.repair_duplicates()")
        self.assertEqual((n, same, differs), (1, True, True))

    def test_find_by_uid(self):
        self.assertEqual(self.val("G.ids.find(G.ids.uid(o)).name", CUBE), "A")

    # --- facets
    def test_geometry_hash_ignores_selection(self):
        same, moved = self.val("(h1 == h0, h2 != h0)", CUBE + (
            "h0 = G.facets.geometry(me)\n"
            "for v in me.vertices: v.select = not v.select\n"
            "for p in me.polygons: p.select = not p.select\n"
            "h1 = G.facets.geometry(me)\n"
            "me.vertices[0].co.x += 1e-4\n"
            "h2 = G.facets.geometry(me)"))
        self.assertTrue(same, "selection changed the geometry hash")
        self.assertTrue(moved, "a 0.1 mm vertex move did not change the geometry hash")

    def test_geometry_hash_sees_sharp_and_seam(self):
        a, b = self.val("(h1 != h0, h2 != h1)", CUBE + (
            "h0 = G.facets.geometry(me)\n"
            "me.edges[0].use_seam = True\n"
            "h1 = G.facets.geometry(me)\n"
            "me.edges[1].use_edge_sharp = True\n"
            "h2 = G.facets.geometry(me)"))
        self.assertTrue(a and b)

    def test_geometry_hash_without_seams_ignores_them(self):
        # Blender 4.2 keeps seams in the internal .uv_seam attribute: seams=False must skip it too
        same = self.val("h1 == h0", CUBE + (
            "h0 = G.facets.geometry(me, seams=False)\n"
            "me.edges[0].use_seam = True\n"
            "h1 = G.facets.geometry(me, seams=False)"))
        self.assertTrue(same, "a seam changed the seam-free shape hash")

    def test_geometry_hash_cleared_flags_equal_absent(self):
        # an all-False uv_seam / sharp_edge attribute means the same as none (left behind after clearing seams)
        same = self.val("h1 == h0", CUBE + (
            "h0 = G.facets.geometry(me)\n"
            "me.edges[0].use_seam = True\nme.edges[1].use_edge_sharp = True\n"
            "me.edges[0].use_seam = False\nme.edges[1].use_edge_sharp = False\n"
            "h1 = G.facets.geometry(me)"))
        self.assertTrue(same, "a cleared seam/sharp flag changed the geometry hash")

    def test_uv_hash_changes_on_uv_edit(self):
        changed, geo_same = self.val("(u1 != u0, g1 == g0)", CUBE + (
            "uv = me.uv_layers.active or me.uv_layers.new()\n"
            "u0, g0 = G.facets.uv_layout(me), G.facets.geometry(me)\n"
            "uv.data[0].uv.x += 0.01\n"
            "u1, g1 = G.facets.uv_layout(me), G.facets.geometry(me)"))
        self.assertTrue(changed)
        self.assertTrue(geo_same, "UV edit must not change the geometry facet")

    def test_modifier_hash_exclude(self):
        added, excluded = self.val("(h1 != h0, h2 == h0)", CUBE + (
            "h0 = G.facets.modifiers(o)\n"
            "m = o.modifiers.new('B', 'BEVEL')\n"
            "h1 = G.facets.modifiers(o)\n"
            "h2 = G.facets.modifiers(o, exclude={G.facets.mod_key(m)})"))
        self.assertTrue(added and excluded)

    def test_modifier_param_change_changes_hash(self):
        self.assertTrue(self.val("h1 != h0", CUBE + (
            "m = o.modifiers.new('B', 'BEVEL')\nh0 = G.facets.modifiers(o)\nm.width = 0.123\nh1 = G.facets.modifiers(o)")))

    def test_material_hash_ignores_node_location(self):
        moved, value = self.val("(h1 == h0, h2 != h0)", G + (
            "m = vb.mat('M', color=(1, 0, 0))\n"
            "h0 = G.facets.material(m)\n"
            "for n in m.node_tree.nodes: n.location.x += 100\n"
            "h1 = G.facets.material(m)\n"
            "b = next(n for n in m.node_tree.nodes if n.type == 'BSDF_PRINCIPLED')\n"
            "b.inputs['Roughness'].default_value = 0.123\n"
            "h2 = G.facets.material(m)"))
        self.assertTrue(moved, "moving nodes changed the material hash")
        self.assertTrue(value, "a socket value change did not change the material hash")

    def test_material_hash_ignores_exporter_marks(self):
        # the glTF exporter of Blender 4.2 leaves node['used'] on exported image nodes: not an edit by hand
        marked, other = self.val("(h1 == h0, h2 != h0)", G + (
            "import bpy\n"
            "m = vb.mat('M', color=(1, 0, 0))\n"
            "t = m.node_tree.nodes.new('ShaderNodeTexImage')\n"
            "t.image = bpy.data.images.new('I', 4, 4)\n"
            "h0 = G.facets.material(m)\n"
            "t['used'] = True\n"
            "h1 = G.facets.material(m)\n"
            "t['foo'] = 1\n"
            "h2 = G.facets.material(m)"))
        self.assertTrue(marked, "the exporter's 'used' mark changed the material hash")
        self.assertTrue(other, "a custom node property did not change the material hash")

    def test_dirty_image_hashes_pixels(self):
        self.assertTrue(self.val("h1 != h0", G + (
            "import bpy\nimg = bpy.data.images.new('I', 8, 8)\nh0 = G.facets.image(img)\n"
            "px = list(img.pixels)\npx[0] = 0.5\nimg.pixels = px\nh1 = G.facets.image(img)")))

    # --- store / ledger
    def test_store_roundtrip(self):
        p = os.path.join(tempfile.mkdtemp(), "x.png")
        with open(p, "wb") as f:
            f.write(b"vibeblend-store-test")
        h1, h2, exists, data = self.val(
            "(h1, h2, os.path.exists(st.path(h1)), open(st.path(h1), 'rb').read())",
            G + f"import os\nst = G.ledger.current().store\nh1 = st.put_file({p!r})\nh2 = st.put_file({p!r})")
        self.assertEqual(h1, h2)
        self.assertRegex(h1, r"^[0-9a-f]{32}$")
        self.assertTrue(exists)
        self.assertEqual(data, b"vibeblend-store-test")

    def test_unsaved_ledger_moves_on_save(self):
        d = tempfile.mkdtemp()
        blend = os.path.join(d, "t.blend").replace("\\", "/")
        root0, root1, name, gone = self.val(
            "(root0, L2.root, L2.asset('u1')['name'], not os.path.exists(root0))",
            G + "import os, bpy\nL = G.ledger.current()\nroot0 = L.root\nL.asset('u1')['name'] = 'Crate'\nL.save()\n"
                f"bpy.ops.wm.save_as_mainfile(filepath={blend!r})\nL2 = G.ledger.current()")
        self.assertIn("unsaved_", root0)
        self.assertEqual(os.path.normcase(os.path.normpath(root1)), os.path.normcase(os.path.join(d, "t.vibeblend")))
        self.assertEqual(name, "Crate")
        self.assertTrue(gone)

    def test_unsaved_ledger_of_recycled_pid_not_loaded(self):  # 3c: Windows reuses PIDs; old sessions leave theirs
        r = self.val("(stale_, list(G.ledger.current().data['assets']))", G + (
            "import os, json, tempfile, bpy\n"
            "bpy.ops.wm.read_homefile(use_empty=True)\n"  # the test before saved its file: unsaved again
            "n_ = G.ledger._STATE['session'] + 1\n"
            "stale_ = os.path.join(tempfile.gettempdir(), 'vibeblend', 'unsaved_%d_%d' % (os.getpid(), n_))\n"
            "os.makedirs(stale_, exist_ok=True)\n"
            "json.dump({'schema': 1, 'assets': {'ghost': {'name': 'Ghost'}}, 'jobs': {}, 'names': {}},\n"
            "          open(os.path.join(stale_, 'ledger.json'), 'w'))\n"
            "G.ledger.on_load_post()\n"))
        self.assertNotIn("ghost", r[1], r)


CRATE = G + """import bpy
for n in ('A1', 'A2', 'Crate', 'Box'):
    c = bpy.data.collections.get(n)
    if c: bpy.data.collections.remove(c)
col = vb.collection('Crate')
body = vb.mesh('cube', 'Body', coll=col)
lid = vb.mesh('cube', 'Lid', loc=(0, 0, 2), coll=col)
"""


class Assets(BlenderCase):
    def test_resolve_collection_and_root(self):
        name, parts = self.val("(a.name, sorted(o.name for o in a.parts))", CRATE + "a = G.asset.resolve('#Crate')")
        self.assertEqual((name, parts), ("Crate", ["Body", "Lid"]))
        name, parts = self.val("(a.name, sorted(o.name for o in a.parts))", G + (
            "r = vb.add('empty', 'Root')\nk = vb.mesh('cube', 'Kid', parent=r)\nk2 = vb.mesh('cube', 'Kid2', parent=k)\n"
            "a = G.asset.resolve('Root')"))
        self.assertEqual((name, parts), ("Root", ["Kid", "Kid2"]))

    def test_resolve_unknown_suggests(self):
        r = self.ex(CRATE + "G.asset.resolve('#Crat')", ok=False)
        self.assertIn("Crate", r)

    def test_config_explicit_vs_default(self):
        explicit, texel, res, engine = self.val(
            "(a.explicit, a.config['texel'], a.config['res'], a.config['engine'])",
            CRATE + "a = G.asset.resolve('#Crate')\na.set(texel=2048)\na = G.asset.resolve('#Crate')")
        self.assertEqual(explicit, {"texel": 2048})
        self.assertEqual((texel, res, engine), (2048, "auto", "unreal"))

    def test_file_profile_between_defaults_and_explicit(self):
        engine, texel = self.val("(a.config['engine'], a.config['texel'])", CRATE + (
            "G.profile.set_file_profile(engine='godot', texel=512)\n"
            "a = G.asset.resolve('#Crate')\na.set(texel=2048)\na = G.asset.resolve('#Crate')"))
        self.ex("import bpy\nbpy.context.scene.pop('vb_game_profile', None)", diff=False)
        self.assertEqual((engine, texel), ("godot", 2048))

    def test_authored_by_convention(self):
        coll, sockets, parts = self.val(
            "({k: sorted(o.name for o in v) for k, v in a.authored['collision'].items()},"
            " {k: sorted(o.name for o in v) for k, v in a.authored['sockets'].items()},"
            " sorted(o.name for o in a.parts))",
            CRATE + (
                "vb.mesh('cube', 'UCX_SM_Crate_Body_00', coll=col)\n"
                "vb.mesh('cube', 'UCX_SM_Crate_Lid_00', coll=col)\n"
                "vb.add('empty', 'SOCKET_Handle', parent=body, coll=col)\n"
                "vb.add('empty', 'SOCKET_Hinge', parent=lid, coll=col)\n"
                "G.asset.resolve('#Crate').set(merge={'SM_Crate_Body': ['Body'], 'SM_Crate_Lid': ['Lid']})\n"
                "a = G.asset.resolve('#Crate')"))
        self.assertEqual(coll, {"SM_Crate_Body": ["UCX_SM_Crate_Body_00"], "SM_Crate_Lid": ["UCX_SM_Crate_Lid_00"]})
        self.assertEqual(sockets, {"SM_Crate_Body": ["SOCKET_Handle"], "SM_Crate_Lid": ["SOCKET_Hinge"]})
        self.assertEqual(parts, ["Body", "Lid"])

    def test_godot_collision_names(self):
        # spec 15: '...-col' (also -colonly, -convcolonly) after a part or an export mesh is authored collision
        coll, parts = self.val(
            "({k: sorted(o.name for o in v) for k, v in a.authored['collision'].items()}, sorted(o.name for o in a.parts))",
            CRATE + (
                "vb.mesh('cube', 'Body-col', coll=col)\n"
                "vb.mesh('cube', 'SM_Crate_Lid-convcolonly.001', coll=col)\n"
                "G.asset.resolve('#Crate').set(merge={'SM_Crate_Body': ['Body'], 'SM_Crate_Lid': ['Lid']})\n"
                "a = G.asset.resolve('#Crate')"))
        self.assertEqual(coll, {"SM_Crate_Body": ["Body-col"], "SM_Crate_Lid": ["SM_Crate_Lid-convcolonly.001"]})
        self.assertEqual(parts, ["Body", "Lid"])

    def test_shared_object_is_conflict(self):
        self.assertEqual(self.val("G.asset.resolve('#A1').conflicts", G + (
            "import bpy\nc1 = vb.collection('A1')\nc2 = vb.collection('A2')\n"
            "s = vb.mesh('cube', 'Shared', coll=c1)\nc2.objects.link(s)\nvb.mesh('cube', 'Own', coll=c2)\n"
            "vb.asset('#A1')\nvb.asset('#A2')")), ["Shared"])

    def test_nested_asset_only_as_input(self):
        # spec 8: a sub-collection asset is not part of its parent, unless the parent takes it in as an input
        r = self.val("(before, after, a1c, bolts_c, bad, typo)", G + (
            "import bpy\nc1 = vb.collection('Shelf')\nsub = bpy.data.collections.new('Bolts')\nc1.children.link(sub)\n"
            "vb.mesh('cube', 'Board', coll=c1)\nvb.mesh('cube', 'Bolt', coll=sub)\n"
            "vb.asset('#Bolts')\nvb.asset('#Shelf')\n"
            "before = sorted(o.name for o in G.asset.resolve('#Shelf').parts)\n"
            "vb.asset('#Shelf', inputs=['#Bolts'])\n"
            "after = sorted(o.name for o in G.asset.resolve('#Shelf').parts)\n"
            "a1c, bolts_c = G.asset.resolve('#Shelf').conflicts, G.asset.resolve('#Bolts').conflicts\n"
            "bad = vb.asset('#Shelf', inputs=['#Bolt'])\n"
            "typo = vb.asset('#Shelf', input=['#Bolts'])\n"))
        before, after, a1c, bolts_c, bad, typo = r
        self.assertEqual((before, after), (["Board"], ["Board", "Bolt"]))
        self.assertEqual((a1c, bolts_c), ([], []))  # shared as an input: no membership conflict
        self.assertIn("inputs: 'Bolt' is no asset nested in Shelf (did you mean: Bolts)", bad)
        self.assertIn("unknown key 'input' (did you mean: inputs", typo)

    def test_rename_and_duplicate_keep_identity(self):
        same, gen_name, n_parts, unique = self.val(
            "(a2.uid == u, a2.gen_collection().name, len(a2.parts), len({G.ids.uid(p) for p in a2.parts}))",
            CRATE + (
                "vb.asset('#Crate')\na = G.asset.resolve('#Crate')\nu = a.uid\ng = a.gen_collection()\n"
                "col.name = 'Box'\nc = body.copy()\ncol.objects.link(c)\na2 = G.asset.resolve('#Box')"))
        self.assertTrue(same)
        self.assertEqual(gen_name, "Box.game")
        self.assertEqual((n_parts, unique), (3, 3))

    def test_gen_collection_hidden(self):
        work_vis, work_flag, in_gen, out_vis = self.val(
            "(w.visible_get(), w.get('vb_gen'), w.name in g.objects, e.visible_get())",
            CRATE + (
                "import bpy\na = G.asset.resolve('#Crate')\ng = a.gen_collection()\n"
                "w = bpy.data.objects.new('Body_bake', bpy.data.meshes.new('Body_bake'))\na.link_generated(w, working=True)\n"
                "e = bpy.data.objects.new('SM_Crate', bpy.data.meshes.new('SM_Crate'))\na.link_generated(e, working=False)"))
        self.assertEqual((work_vis, work_flag, in_gen, out_vis), (False, True, True, True))

    def test_vb_asset_summary(self):
        t = self.val("vb.asset('#Crate', rigid_groups={'body': ['Body'], 'lid': ['Lid']}, "
                     "merge={'SM_Crate_Body': ['Body'], 'SM_Crate_Lid': ['Lid']})", CRATE)
        self.assertEqual(t, "asset Crate: 2 parts, 2 groups, merge 2 meshes")

    MATS = CRATE + (
        "handle = vb.mesh('cube', 'Handle', loc=(0, 0, 4), coll=col)\n"
        "wood, steel = bpy.data.materials.new('Wood'), bpy.data.materials.new('Steel.001')\n"
        "body.data.materials.append(steel)\nbody.data.materials.append(wood)\n"
        "for i, f in enumerate(body.data.polygons):\n    f.material_index = 0 if i < 2 else 1\n"  # mostly wood
        "lid.data.materials.append(steel)\n"
        "names = lambda: {m: [p.name for p in ps] for m, ps in G.asset.resolve('#Crate').meshes().items()}\n")

    def test_merge_by_material(self):
        line, plain, split, unknown = self.val("(line, plain, split, unknown)", self.MATS + (
            "line = vb.asset('#Crate', merge='material')\nplain = names()\n"
            "lid.data.materials[0] = wood\n"
            "vb.asset('#Crate', rigid_groups={'body': ['Body', 'Handle'], 'lid': ['Lid']})\nsplit = names()\n"
            "unknown = vb.asset('#Crate', merge='materials')\n"))
        self.assertEqual(plain, {"SM_Crate": ["Handle"], "SM_Crate_Steel_001": ["Lid"], "SM_Crate_Wood": ["Body"]})
        self.assertEqual(line, "asset Crate: 3 parts, 1 groups, merge 3 meshes "
                               "(SM_Crate, SM_Crate_Steel_001, SM_Crate_Wood)")
        # one rigid group per export mesh: wood on the body and on the lid gives two meshes
        self.assertEqual(split, {"SM_Crate": ["Handle"], "SM_Crate_Wood_body": ["Body"], "SM_Crate_Wood_lid": ["Lid"]})
        self.assertIn("unknown merge 'materials' (did you mean: material", unknown)

    def test_merge_by_collection(self):
        r = self.val("names()", self.MATS + (
            "sub = bpy.data.collections.new('Crate_Lid')\ncol.children.link(sub)\n"
            "hw = bpy.data.collections.new('Hard ware')\nsub.children.link(hw)\n"
            "col.objects.unlink(lid)\nsub.objects.link(lid)\ncol.objects.unlink(handle)\nhw.objects.link(handle)\n"
            "vb.asset('#Crate', merge='collection')\n"))
        self.assertEqual(r, {"SM_Crate": ["Body"], "SM_Crate_Hard_ware": ["Handle"], "SM_Crate_Lid": ["Lid"]})

    def test_plan_follows_material_grouping(self):
        r = self.val("(first, same, moved, meshes)", self.MATS + (
            "vb.asset('#Crate', merge='material')\nfirst = vb.plan('#Crate')\nsame = vb.plan('#Crate')\n"
            "lid.data.materials[0] = wood\nmoved = vb.plan('#Crate')\n"
            "a = G.asset.resolve('#Crate')\n"
            "meshes = sorted(G.ledger.current().step(a.uid, 'plan')['data']['meshes'])\n"))
        self.assertTrue(r[1].endswith(": unchanged"), r)
        self.assertFalse(r[2].endswith(": unchanged"), r)
        self.assertEqual(r[3], ["SM_Crate", "SM_Crate_Wood"])

    def test_plan_names_unknown_meshes(self):
        r = self.val("vb.plan('#Crate')", self.MATS + (
            "vb.asset('#Crate', merge='material', pivots={'SM_Crate_Wod': 'base'}, "
            "texsets={'main': ['SM_Crate', 'SM_Crate_Steel_001', 'SM_Crate_Wood', 'SM_Lid']})\n"))
        self.assertIn("pivots: no export mesh 'SM_Crate_Wod' (did you mean: SM_Crate_Wood", r)
        self.assertIn("texsets main: no export mesh 'SM_Lid'", r)

    def test_plan_names_unique_in_the_engine(self):
        # spec 17: Unreal FNames and Windows file names ignore case; ' ' and '.' become _
        r = self.val("(r1, r2)", self.MATS + (
            "vb.asset('#Crate', merge={'SM_Crate': ['Body'], 'sm crate': ['Lid']})\nr1 = vb.plan('#Crate')\n"
            "vb.asset('#Crate', merge={'SM Crate': ['Body', 'Handle'], 'SM_Lid': ['Lid']})\nr2 = vb.plan('#Crate')\n"))
        self.assertIn("export meshes SM_Crate and sm crate: one name in the engine (sm_crate;", r[0])
        self.assertIn("warn: SM Crate: becomes SM_Crate in the engine", r[1])
        self.assertNotIn("one name in the engine", r[1])


PROF = "import bpy, math\nP = G.profile\nR = lambda **kw: P.resolve(dict(kw))\n"


class Profiles(BlenderCase):
    def test_px_per_m_perspective(self):
        r = self.val("(round(P.px_per_m(P.camera(R()))), round(P.px_per_m(P.camera(R(camera='third_person')))), "
                     "round(P.px_per_m({'type': 'persp', 'image_px': 1080, 'distance_m': 1.0, 'fov_v_deg': 90})))",
                     G + PROF)
        self.assertEqual(r[0], 1024)
        self.assertAlmostEqual(r[1], 512, delta=1)
        self.assertEqual(r[2], 540)

    def test_ortho_distance_independent(self):
        r = self.val("(ppm(6), ppm(3), cam_ppm(6, 5), cam_ppm(6, 50), cam_ppm(3, 5))", G + PROF + (
            "ppm = lambda h: round(P.px_per_m(P.camera(R(camera='ortho_2_5d', image_px=1080, view_height_m=h))))\n"
            "sc = bpy.context.scene\nsc.render.resolution_x, sc.render.resolution_y = 1920, 1080\n"
            "sc.render.resolution_percentage = 100\n"
            "cd = bpy.data.cameras.new('OrthoCam')\ncd.type = 'ORTHO'\nco = bpy.data.objects.new('OrthoCam', cd)\n"
            "sc.collection.objects.link(co)\n"
            "def cam_ppm(h, dist):\n"
            "    cd.ortho_scale = h * 16 / 9\n    co.location = (0, -dist, 1)\n"
            "    return round(P.px_per_m(P.camera(R(camera='ortho_2_5d', camera_object='OrthoCam'))))\n"))
        self.assertEqual(r, (180, 360, 180, 180, 360))

    def test_ortho_rejects_nonpositive(self):
        r = self.val("(line, err(0), err_img())", CRATE + PROF + (
            "line = vb.asset('#Crate', camera='ortho_2_5d', view_height_m=0)\n"
            "def err(h):\n"
            "    try:\n        P.texel_target(R(camera='ortho_2_5d', view_height_m=h, texel='auto'))\n"
            "    except ValueError as e:\n        return str(e)\n"
            "def err_img():\n"
            "    try:\n        P.px_per_m(P.camera(R(camera='ortho_2_5d', image_px=-1)))\n"
            "    except ValueError as e:\n        return str(e)\n"))
        self.assertIn("view_height_m must be > 0", r[0])
        self.assertIn("view_height_m must be > 0", r[1])
        self.assertIn("image_px must be > 0", r[2])

    def test_texel_target_importance(self):
        r = self.val("(t('hero'), t('standard'), t('background'), round(P.texel_target(R(texel=800))))", G + PROF + (
            "t = lambda i: round(P.texel_target(R(texel='auto', importance=i)))\n"))
        self.assertEqual(r, (2048, 1024, 512, 800))

    def test_segments_for(self):
        r = self.val("(P.segments_for(0.02, math.pi / 2, R()), P.segments_for(0.02, math.pi / 2, R(platform='mobile')), "
                     "P.segments_for(0.006, math.pi / 2, R()))", G + PROF)
        self.assertEqual(r, (4, 3, 2))

    def test_auto_res(self):
        r = self.val("(P.auto_res(4.27, 1021, R()), P.auto_res(100, 1021, R(platform='mobile')), "
                     "P.tri_budget(R()), P.tri_budget(R(tris_budget=10)), P.max_res(R(platform='mobile')))", G + PROF)
        self.assertEqual(r, ((4096, 2048, False), (2048, 2048, True), 20000, 10, 2048))

    def test_unknown_names_suggest(self):
        r = self.val("(clean, vb.asset('#Crate', camera='orth'), vb.game_profile(platform='mobil'))",
                     CRATE + PROF + "clean = P.validate(R())\n")
        self.assertEqual(r[0], [])
        self.assertIn("unknown camera 'orth'", r[1])
        self.assertIn("did you mean: ortho_2_5d", r[1])
        self.assertIn("did you mean: mobile", r[2])


TXN = CRATE + """import bmesh, os, glob
a = G.asset.resolve('#Crate')
a.register()
def cube_data(name, size):
    me = bpy.data.meshes.new(name)
    bm = bmesh.new(); bmesh.ops.create_cube(bm, size=size); bm.to_mesh(me); bm.free()
    return me
def png(path, value):
    img = bpy.data.images.new('tmp_png', 4, 4)
    img.pixels = [value, value, value, 1.0] * 16
    img.filepath_raw = path; img.file_format = 'PNG'; img.save(); bpy.data.images.remove(img)
    return path
staging_dir = lambda: os.path.join(G.ledger.current().root, 'staging')
leftovers = lambda: [i.name for coll in (bpy.data.objects, bpy.data.meshes, bpy.data.images) for i in coll if 'vbtmp' in i.name]
"""


class Transactions(BlenderCase):
    def test_commit_swaps_and_links(self):
        r = self.val("(old_gone, n.name, n.name in a.gen_collection().objects, len(n.data.vertices), uid_kept, leftovers())",
                     TXN + (
                         "with G.txn.begin(a, 'test') as t:\n"
                         "    o = t.new_object('Body_bake', cube_data('x', 1))\n"
                         "    t.replace(None, o)\n"
                         "first = bpy.data.objects['Body_bake']\nu = G.ids.uid(first)\nsid = first.data.session_uid\n"
                         "with G.txn.begin(a, 'test') as t:\n"
                         "    o = t.new_object('Body_bake', cube_data('y', 2))\n"
                         "    t.replace(first, o)\n"
                         "n = bpy.data.objects['Body_bake']\n"
                         "old_gone = sid not in {m.session_uid for m in bpy.data.meshes}\nuid_kept = G.ids.uid(n) == u"))
        self.assertEqual(r, (True, "Body_bake", True, 8, True, []))

    def test_rollback_on_exception_restores_everything(self):
        r = self.val(
            "(caught, bpy.data.objects['Body_bake'].data.name == bake_data, G.facets.modifiers(body) == mods0,"
            " G.facets.uv_layout(body.data) == uv0, sorted(glob.glob(store_glob)) == store0,"
            " G.facets.geometry(other.data) == other0, leftovers(), os.listdir(staging_dir()) if os.path.isdir(staging_dir()) else [],"
            " 'T_Crate_AO' in bpy.data.images)",
            TXN + (
                "other = vb.mesh('cube', 'Other')\nother0 = G.facets.geometry(other.data)\n"
                "body.data.uv_layers.active or body.data.uv_layers.new(name='UVMap')\n"
                "body.modifiers.new('Keep', 'SUBSURF')\n"
                "with G.txn.begin(a, 'test') as t:\n"
                "    o = t.new_object('Body_bake', cube_data('first', 1))\n"
                "    t.replace(None, o)\n"
                "bake_data = bpy.data.objects['Body_bake'].data.name\n"
                "mods0, uv0 = G.facets.modifiers(body), G.facets.uv_layout(body.data)\n"
                "store_glob = os.path.join(G.ledger.current().root, 'store', '*', '*')\n"
                "store0 = sorted(glob.glob(store_glob))\n"
                "src_png = png(os.path.join(G.ledger.current().root, 'src_ao.png'), 0.7)\n"
                "caught = False\n"
                "try:\n"
                "    with G.txn.begin(a, 'test') as t:\n"
                "        t.backup_modifiers(body)\n"
                "        body.modifiers.new('VB_Bevel', 'BEVEL')\n"
                "        body.modifiers['Keep'].levels = 3\n"
                "        t.backup_uv(body.data, body.data.uv_layers.active.name)\n"
                "        body.data.uv_layers.active.data[0].uv.x += 0.5\n"
                "        o = t.new_object('Body_bake', cube_data('second', 3))\n"
                "        t.replace(bpy.data.objects['Body_bake'], o)\n"
                "        t.new_image_file('T_Crate_AO', src_png)\n"
                "        raise RuntimeError('boom')\n"
                "except G.txn.TxnFailed as e:\n"
                "    caught = 'boom' in str(e)\n"))
        self.assertEqual(r, (True, True, True, True, True, True, [], [], False))

    def test_committed_image_is_file_backed(self):
        r = self.val("(img.filepath.startswith(G.ledger.current().root.replace(chr(92), '/')) or "
                     "bpy.path.abspath(img.filepath).startswith(G.ledger.current().root), round(img.pixels[0], 2), img.colorspace_settings.name, res['T_Crate_AO'] == h)",
                     TXN + (
                         "src_png = png(os.path.join(G.ledger.current().root, 'src_ao.png'), 0.7)\n"
                         "h = G.facets.file(src_png)\n"
                         "with G.txn.begin(a, 'test') as t:\n"
                         "    t.new_image_file('T_Crate_AO', src_png)\n"
                         "res = t.result\n"
                         "img = bpy.data.images['T_Crate_AO']"))
        self.assertEqual(r[1:], (0.7, "Non-Color", True))
        self.assertTrue(r[0])

    def test_committed_image_survives_checkpoint(self):
        self.ex(TXN + (
            "src_png = png(os.path.join(G.ledger.current().root, 'src_ao.png'), 0.7)\n"
            "with G.txn.begin(a, 'test') as t:\n"
            "    t.new_image_file('T_Crate_AO', src_png)\n"), diff=False)
        self.c.call("checkpoint", action="save", name="txnimg")
        self.ex("import bpy\nbpy.data.images['T_Crate_AO'].name = 'changed'", diff=False)
        self.c.call("checkpoint", action="restore", name="txnimg")
        self.assertEqual(self.val("round(bpy.data.images['T_Crate_AO'].pixels[0], 2)", "import bpy"), 0.7)

    def test_committed_image_follows_first_save(self):
        d = tempfile.mkdtemp()
        blend = os.path.join(d, "img.blend").replace("\\", "/")
        inside, exists, px = self.val(
            "(p.startswith(os.path.join(os.path.dirname(bpy.data.filepath), 'img.vibeblend')), os.path.exists(p), round(img.pixels[0], 2))",
            TXN + (
                "src_png = png(os.path.join(G.ledger.current().root, 'src_ao.png'), 0.7)\n"
                "with G.txn.begin(a, 'test') as t:\n"
                "    t.new_image_file('T_Crate_AO', src_png)\n"
                f"bpy.ops.wm.save_as_mainfile(filepath={blend!r})\n"
                "img = bpy.data.images['T_Crate_AO']\nimg.reload()\n"
                "p = os.path.normpath(bpy.path.abspath(img.filepath))"))
        self.assertEqual((inside, exists, px), (True, True, 0.7))
        self.ex("import bpy\nbpy.ops.wm.read_homefile(app_template='')\nvb.clear()", diff=False)

    def test_overhead_heavy_scene(self):
        ms = self.val("t.elapsed_overhead_ms", TXN + (
            "big = bpy.data.meshes.new('big')\nbm = bmesh.new()\n"
            "bmesh.ops.create_grid(bm, x_segments=1000, y_segments=1000, size=10)\nbm.to_mesh(big); bm.free()\n"
            "bpy.context.collection.objects.link(bpy.data.objects.new('Big', big))\n"
            "bpy.data.images.new('Huge', 4096, 4096)\n"
            "with G.txn.begin(a, 'test') as t:\n"
            "    o = t.new_object('Small_bake', cube_data('s', 1))\n"
            "    t.replace(None, o)\n"))
        print(f"\n   txn overhead with 1M-quad mesh + 4K image in scene: {ms:.1f} ms")
        self.assertLess(ms, 50)


R = G + "import bpy\nimport numpy as np\nR = G.raster\n"


def _uv_mesh(corners, uvs):
    """Code for a one-face mesh me with the given 3D corners and UVs."""
    return (f"me = bpy.data.meshes.new('uvm')\nme.from_pydata({corners!r}, [], [list(range({len(corners)}))])\n"
            f"uv = me.uv_layers.new(name='UVMap')\nfor i, c in enumerate({uvs!r}):\n    uv.data[i].uv = c\n")


class Raster(BlenderCase):
    def test_coverage_square(self):
        full, half = self.val("(full, half)", R + (
            _uv_mesh([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], [(0, 0), (1, 0), (1, 1), (0, 1)]) +
            "full = bool(R.coverage(me, (64, 64)).all())\n" +
            _uv_mesh([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [(0, 0), (1, 0), (0, 1)]) +
            "half = float(R.coverage(me, (64, 64)).mean())"))
        self.assertTrue(full)
        self.assertAlmostEqual(half, 0.5, delta=0.03)

    def test_coverage_orientation(self):
        # row index = v (Blender pixel order, bottom row first), column = u
        r = self.val("(m.shape, bool(m[2, 12]), bool(m[12, 2]))", R + (
            _uv_mesh([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], [(0.5, 0), (1, 0), (1, 0.5), (0.5, 0.5)]) +
            "m = R.coverage(me, (16, 16))"))
        self.assertEqual(r, ((16, 16), True, False))

    def test_dilate_fills_margin_keeps_island(self):
        r = self.val("(island, margin1, margin2, far, other)", R + (
            "img = np.zeros((16, 16, 4), np.float32)\nmask = np.zeros((16, 16), bool)\n"
            "img[4:8, 4:8] = (1, 0, 0, 1)\nmask[4:8, 4:8] = True\n"
            "img[12:14, 12:14] = (0, 1, 0, 1)\nmask[12:14, 12:14] = True\n"
            "out = R.dilate(img, mask, 2)\n"
            "island = bool((out[4:8, 4:8] == img[4:8, 4:8]).all() and (out[12:14, 12:14] == img[12:14, 12:14]).all())\n"
            "margin1 = out[8, 5].tolist()\nmargin2 = out[2, 5].tolist()\nfar = out[0, 0].tolist()\nother = out[11, 13].tolist()"))
        self.assertEqual(r, (True, [1, 0, 0, 1], [1, 0, 0, 1], [0, 0, 0, 0], [0, 1, 0, 1]))

    def test_composite_conflict_count(self):
        r = self.val("(n, int(m.sum()), img[0, 0].tolist(), img[1, 0].tolist(), img[2, 0].tolist(), img[3, 0].tolist())", R + (
            "def buf(rows, col):\n"
            "    i = np.zeros((4, 4, 4), np.float32); k = np.zeros((4, 4), bool)\n"
            "    i[rows] = col; k[rows] = True\n    return i, k\n"
            "img, m, n = R.composite([buf(slice(0, 2), (1, 0, 0, 1)), buf(slice(1, 3), (0, 0, 1, 1)), "
            "buf(slice(0, 1), (1, 0, 0, 1))])"))
        self.assertEqual(r, (4, 12, [1, 0, 0, 1], [1, 0, 0, 1], [0, 0, 1, 1], [0, 0, 0, 0]))

    def test_save_load_roundtrip(self):
        d = tempfile.mkdtemp()
        r = self.val("(e8 <= 1 / 255 + 1e-6, e16 <= 2 / 65535, a.shape, row0)", R + (
            "v, u = np.mgrid[0:8, 0:16] / 16.0\n"
            "arr = np.stack([u, v, (u + v) / 2, np.ones_like(u)], -1).astype(np.float32)\n"
            f"R.save({os.path.join(d, 'g8.png')!r}, arr, bits=8)\nR.save({os.path.join(d, 'g16.png')!r}, arr, bits=16)\n"
            f"a = R.load({os.path.join(d, 'g8.png')!r})\nb = R.load({os.path.join(d, 'g16.png')!r})\n"
            "e8 = float(np.abs(a - arr).max())\ne16 = float(np.abs(b - arr).max())\n"
            "row0 = bool(np.allclose(b[0, :, 1], 0, atol=1e-4))"))
        self.assertEqual(r, (True, True, (8, 16, 4), True))


WK = G + "import time\nWK = G.worker\n"
UNTIL_RUNNING = "t0 = time.time()\nwhile WK.status(j)['state'] != 'running' and time.time() - t0 < 60:\n    time.sleep(0.05)\n"


class Worker(BlenderCase):
    def test_job_runs_and_reports(self):
        r = self.val("(s['state'], s['done'], s['total'], s['alive'], len(s['outputs']))", WK + (
            "j = WK.submit('sleep', {'s': 1.0, 'units': 4}, set(), 'asset-run', 'k1', 'step')\n"
            "s = WK.wait(j, 30)"))
        self.assertEqual(r, ("ready", 4, 4, True, 4))

    def test_budget_returns_running_and_resume_same_job(self):
        r = self.val("(s1['state'], dt < 1.5, j2 == j, pid1 == pid0, 'conflict' in c, s2['state'])", WK + (
            "WK.wait(WK.submit('sleep', {'s': 0}, set(), 'asset-warm', 'w', 'step'), 60)\npid0 = WK.ensure()\n"
            "j = WK.submit('sleep', {'s': 2.0, 'units': 4}, set(), 'asset-budget', 'k1', 'step')\n"
            "t = time.time()\ns1 = WK.wait(j, 0.5)\ndt = time.time() - t\n"
            "j2 = WK.submit('sleep', {'s': 2.0, 'units': 4}, set(), 'asset-budget', 'k1', 'step')\npid1 = WK.ensure()\n"
            "try:\n    WK.submit('sleep', {'s': 2.0}, set(), 'asset-budget', 'k2', 'step')\n    c = 'no conflict'\n"
            "except WK.JobConflict as e:\n    c = str(e)\n"
            "s2 = WK.wait(j, 30)"))
        self.assertEqual(r, ("running", True, True, True, True, "ready"))

    def test_cancel_prevents_ready(self):
        r = self.val("(r, s['state'], s['done'] < 8, s2['state'])", WK + (
            "j = WK.submit('sleep', {'s': 2.0, 'units': 8}, set(), 'asset-cancel', 'k', 'step')\n" + UNTIL_RUNNING +
            "r = vb.cancel(j)\ns = WK.wait(j, 30)\ntime.sleep(0.5)\ns2 = WK.status(j)"))
        self.assertIn("cancel", r[0])
        self.assertEqual(r[1:], ("cancelled", True, "cancelled"))

    def test_worker_crash_marks_failed_and_restarts(self):
        r = self.val("(s['state'], s['alive'], j2 != j, pid1 != pid0, s2['state'])", WK + (
            "j = WK.submit('sleep', {'s': 5.0, 'units': 10}, set(), 'asset-crash', 'k', 'step')\n" + UNTIL_RUNNING +
            "pid0 = WK.ensure()\nWK._W['proc'].kill()\nWK._W['proc'].wait()\ns = WK.status(j)\n"
            "j2 = WK.submit('sleep', {'s': 0.2}, set(), 'asset-crash', 'k', 'step')\npid1 = WK.ensure()\n"
            "s2 = WK.wait(j2, 60)"))
        self.assertEqual(r, ("failed", False, True, True, "ready"))

    def test_worker_exits_mid_job_when_controller_gone(self):  # orphans ran their bake on for minutes
        # a gone controller holds no handle: its worker.log is closed too (Windows deletes no open file)
        r = self.val("(exited, proc.returncode, os.path.isdir(qd))", WK + (
            "import os\nj = WK.submit('sleep', {'s': 30.0, 'units': 4}, set(), 'asset-orphan', 'k', 'step')\n" +
            UNTIL_RUNNING + "proc = WK._W['proc']\nqd = WK.session_dir()\nWK._W['log'].close()\n"
            "proc.stdin.close()\nt0 = time.time()\n"
            "while proc.poll() is None and time.time() - t0 < 20:\n    time.sleep(0.1)\n"
            "exited = proc.poll() is not None\n"))
        self.assertEqual(r, (True, 0, False))

    def test_worker_idle_exit(self):
        r = self.val("(exited, proc.returncode)", WK + (
            "old = WK.IDLE_S\nWK.IDLE_S = 1\np = WK._W.get('proc')\n"
            "if p is not None and p.poll() is None:\n    p.kill()\n    p.wait()\n"
            "WK.ensure()\nproc = WK._W['proc']\nt0 = time.time()\n"
            "while proc.poll() is None and time.time() - t0 < 60:\n    time.sleep(0.1)\n"
            "exited = proc.poll() is not None\nWK.IDLE_S = old"))
        self.assertEqual(r, (True, 0), "worker did not exit cleanly after idle time (crash at exit?)")

    def test_sweep_removes_old_unsaved_ledgers_of_dead_sessions(self):
        r = self.val("(n, os.path.isdir(old), os.path.isdir(fresh), os.path.isdir(own))", G + (
            "import os, tempfile, time\nbase = os.path.join(tempfile.gettempdir(), 'vibeblend')\n"
            "own = G.ledger.current().root\nos.makedirs(own, exist_ok=True)\n"
            "old = os.path.join(base, 'unsaved_4000000001_abcd1234_0')\n"
            "fresh = os.path.join(base, 'unsaved_4000000002_abcd1234_0')\n"
            "for d in (old, fresh):\n    os.makedirs(d, exist_ok=True)\n"
            "t = time.time() - 2 * G.ledger.UNSAVED_KEEP_S\nos.utime(old, (t, t))\nos.utime(own, (t, t))\n"
            "n = G.ledger.sweep_unsaved()\n"))
        self.assertEqual(r[1:], (False, True, True))   # old and dead: gone; fresh: kept a day; own session: kept
        self.assertGreaterEqual(r[0], 1)
        self.val("0", G + "import shutil, os, tempfile\nshutil.rmtree(os.path.join(tempfile.gettempdir(), 'vibeblend', "
                 "'unsaved_4000000002_abcd1234_0'), ignore_errors=True)")

    def test_sweep_removes_dead_sessions(self):
        r = self.val("(os.path.isdir(dead), os.path.isdir(own))", WK + (
            "import os, tempfile\nown = WK.session_dir()\n"
            "dead = os.path.join(tempfile.gettempdir(), 'vibeblend', 'worker_4000000001')\n"
            "os.makedirs(os.path.join(dead, 'jobs', '1'), exist_ok=True)\nWK.sweep()"))
        self.assertEqual(r, (False, True))


if __name__ == "__main__":
    unittest.main()
