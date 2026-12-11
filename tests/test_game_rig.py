"""Runde 3c, 13.1: jointed props (VIBEBLEND_BLENDER=... python -m unittest tests.test_game_rig -v)."""
import json
import math
import os
import tempfile
import unittest

from tests._blender import G, BlenderCase
from tests.test_game_pipeline import EXPORTABLE

# the test crate as a jointed prop: body (Body, Bracket) is the root, the lid turns about the Hinge empty's x axis
LID = {"lid": {"parent": "body", "pivot": "Hinge", "axis": "x", "limits": (-110, 0)}}
JOINTED = EXPORTABLE + (
    "def jointed(merged=True, **extra):\n"
    "    global build_crate\n"
    "    orig_ = build_crate\n"
    "    def as_jointed(*a_, **k_):\n"
    "        r_ = orig_(*a_, **k_)\n"
    f"        vb.asset('#Crate', kind='jointed', merge='all', pivots={{'SK_Crate': 'origin'}}, joints={LID!r}, **extra)\n"
    "        return r_\n"
    "    build_crate = as_jointed\n"
    "    try:\n"
    "        if merged:\n"
    "            return textured()\n"
    "        build_crate()\n"
    "        return G.asset.resolve('#Crate')\n"
    "    finally:\n"
    "        build_crate = orig_\n")


class JointedPlan(BlenderCase):
    def test_prop_key_and_records_unchanged(self):
        r = self.val("('kind' in k0, k0 == k1, k2.get('kind'), sorted(d))", JOINTED + (
            "k0 = G.profile.key_config(dict(G.profile.DEFAULTS))\n"
            "k1 = G.profile.key_config({k: v for k, v in G.profile.DEFAULTS.items() if k != 'kind'})\n"
            "k2 = G.profile.key_config(dict(G.profile.DEFAULTS, kind='jointed'))\n"
            "build_crate()\nvb.plan('#Crate')\n"
            "d = G.ledger.current().step(G.asset.resolve('#Crate').uid, 'plan')['data']\n"))
        self.assertEqual(r, (False, True, "jointed", ["groups", "meshes", "parts", "texsets"]))

    def test_jointed_plan(self):
        r = self.val("(line, sorted(d['meshes']), d['joints'], d['root_group'], d['meshes']['SK_Crate']['collision'])",
                     JOINTED + "a = jointed(merged=False)\nline = vb.plan('#Crate')\n"
                               "d = G.ledger.current().step(a.uid, 'plan')['data']\n")
        self.assertTrue(r[0].startswith("plan Crate: 3 parts"), r[0])
        self.assertIn("warn: 2 authored collision objects are not exported for jointed props", r[0])
        self.assertEqual(r[1], ["SK_Crate"])
        self.assertEqual(r[2], {"lid": {"parent": "body", "pivot": "Hinge", "axis": "x", "limits": [-110.0, 0.0]}})
        self.assertEqual(r[3], "body")
        self.assertEqual(r[4], [])

    def test_lod_and_collision_skip_jointed(self):
        r = self.val("(G.step.REGISTRY['lod']().applies(a), G.step.REGISTRY['collision']().applies(a), line)",
                     JOINTED + "a = jointed(merged=False, lods='auto', collision='auto')\nline = vb.plan('#Crate')\n")
        self.assertEqual(r[:2], (False, False))
        self.assertIn("LODs are not made for jointed props yet", r[2])

    def test_joint_errors(self):
        good = dict(LID["lid"])
        cases = {repr({"lidd": good}): "no rigid group 'lidd'",
                 repr({"lid": dict(good, axis="w")}): "axis of lid must be x, y or z",
                 repr({"lid": dict(good, limits=(0, -110))}): "limits of lid must be (low, high) degrees",
                 repr({"lid": dict(good, pivot="Nope")}): "pivot 'Nope' of lid not found",
                 repr({"lid": dict(good, parent="lid")}): "parent loop lid -> lid",
                 repr({"lid": dict(good, parent=["body"])}): "parent ['body'] of lid is no rigid group",
                 "{}": "exactly one group without a joint (the root), found 2: body, lid"}
        r = self.val("out", JOINTED + (
            "a = jointed(merged=False)\nout = {}\n"
            f"for k_ in {list(cases)!r}:\n"
            "    vb.asset('#Crate', joints=eval(k_))\n    out[k_] = vb.plan('#Crate')\n"))
        for k, want in cases.items():
            self.assertIn("rolled back", r[k], k)
            self.assertIn(want, r[k], k)

    def test_kind_rules(self):
        r = self.val("(bad, nokind, onegroup, twomeshes)", JOINTED + (
            "a = jointed(merged=False)\n"
            "try:\n    bad = str(vb.asset('#Crate', kind='jointd'))\nexcept Exception as e_:\n    bad = str(e_)\n"
            "vb.asset('#Crate', kind='prop', merge={'SM_Crate_Body': ['Body', 'Bracket'], 'SM_Crate_Lid': ['Lid']}, pivots={})\n"
            "nokind = vb.plan('#Crate')\n"
            "vb.asset('#Crate', kind='jointed', rigid_groups={'all': ['Body', 'Bracket', 'Lid']}, joints={}, merge='all')\n"
            "onegroup = vb.plan('#Crate')\n"
            "vb.asset('#Crate', rigid_groups={'body': ['Body', 'Bracket'], 'lid': ['Lid']}, joints=" + repr(LID) +
            ", merge={'SK_A': ['Body', 'Bracket'], 'SK_B': ['Lid']})\n"
            "twomeshes = vb.plan('#Crate')\n"))
        self.assertIn("did you mean 'jointed'", r[0])
        self.assertIn("joints need kind='jointed'", r[1])
        self.assertIn("jointed: needs 2 or more rigid groups", r[2])
        self.assertIn("jointed: one skeletal mesh, found 2 (SK_A, SK_B); use merge='all'", r[3])

    def test_sk_prefix_is_the_convention(self):
        r = self.val("[f.id for f in G.checks.run(a)[0] if f.id.startswith('name.engine')]",
                     JOINTED + "a = jointed(merged=False)\nvb.plan('#Crate')\n")
        self.assertEqual(r, [])


RIG = JOINTED + (
    "def rigged():\n"
    "    a_ = jointed()\n"
    "    r_ = vb.rig('#Crate')\n"
    "    assert r_.startswith('rig Crate: 2 bones'), r_\n"
    "    return a_\n"
    "def v3(v):\n    return [round(x, 4) + 0.0 for x in v]\n")


class Rig(BlenderCase):
    def test_bones_from_groups(self):
        r = self.val("(line, o.type, sorted(b.name for b in o.data.bones), o.data.bones['lid'].parent.name, "
                     "v3(o.data.bones['lid'].matrix_local.translation), v3(o.matrix_world.translation), "
                     "o in a.generated(), d['sockets'], d['joints'], o.pose.bones['lid'].rotation_mode, "
                     "[tuple(o.pose.bones[n_].lock_location) for n_ in ('root', 'lid')], "
                     "[tuple(o.pose.bones[n_].lock_rotation) for n_ in ('root', 'lid')])",
                     RIG + "a = jointed()\nline = vb.rig('#Crate')\no = bpy.data.objects['SKEL_Crate']\n"
                           "d = G.ledger.current().step(a.uid, 'rig')['data']\n")
        self.assertEqual(r[0], "rig Crate: 2 bones (root, lid), rigid weights")
        self.assertEqual(r[1:4], ("ARMATURE", ["lid", "root"], "root"))
        self.assertEqual(r[4], [0.0, 0.3, 0.25])
        self.assertEqual(r[5], [0.0, 0.0, 0.25])
        self.assertTrue(r[6])
        self.assertEqual(r[7], {"SOCKET_Handle": "root", "SOCKET_Hinge": "lid"})
        self.assertEqual(r[8], {"lid": {"axis": "x", "limits": [-110.0, 0.0]}})
        self.assertEqual(r[9], "XYZ")
        self.assertEqual(r[10], [(True, True, True)] * 2)
        self.assertEqual(r[11], [(False, False, False), (False, True, True)])

    def test_later_modes_refused(self):
        r = self.val("(vb.rig('#Crate', mode='authored'), vb.rig('#Crate', armature='Rig'))",
                     JOINTED + "jointed(merged=False)\nvb.plan('#Crate')\nvb.pivot('#Crate')\n")
        self.assertIn("mode='authored' arrives in 13.2", r[0])
        self.assertIn("armature= arrives in 13.2", r[1])

    def test_posing_is_no_edit_moving_is(self):
        r = self.val("(s1, s2)", RIG + (
            "a = rigged()\no = bpy.data.objects['SKEL_Crate']\n"
            "o.pose.bones['lid'].rotation_euler.x = -1.0\no.pose.bones['lid'].keyframe_insert('rotation_euler', frame=1)\n"
            "bpy.context.view_layer.update()\ns1 = G.status.state(a, 'rig')\n"
            "o.location.z += 0.1\nbpy.context.view_layer.update()\ns2 = G.status.state(a, 'rig')\n"))
        self.assertEqual(r, ("done", "edited"))

    def test_rerun_keeps_the_animation(self):
        r = self.val("(old != new, n.animation_data.action.name, sorted(b.name for b in n.data.bones), "
                     "len(P.compat.id_fcurves(n)) > 0)", RIG + (
            "a = rigged()\no = bpy.data.objects['SKEL_Crate']\nold = o.as_pointer()\n"
            "act = bpy.data.actions.new('Crate_Open')\nP.compat.assign_action(o, act)\n"
            "o.pose.bones['lid'].keyframe_insert('rotation_euler', frame=1)\n"
            "vb.rig('#Crate', root='base')\nn = bpy.data.objects['SKEL_Crate']\nnew = n.as_pointer()\n"))
        self.assertEqual(r, (True, "Crate_Open", ["base", "lid"], True))

    def test_edit_mode_refused_selection_kept(self):
        r = self.val("(line, made, after)", JOINTED + (
            "a = jointed()\nvl = bpy.context.view_layer\n"
            "probes = []\nfor n_ in ('Probe', 'Probe2'):\n"
            "    me_ = bpy.data.meshes.new(n_)\n    me_.from_pydata([(0, 0, 0)], [], [])\n"
            "    o_ = bpy.data.objects.new(n_, me_)\n    bpy.context.scene.collection.objects.link(o_)\n    probes.append(o_)\n"
            "for o_ in vl.objects:\n    o_.select_set(o_.name == 'Probe2')\n"
            "vl.objects.active = probes[0]\n"
            "with bpy.context.temp_override(active_object=probes[0], object=probes[0], selected_objects=[probes[0]]):\n"
            "    bpy.ops.object.mode_set(mode='EDIT')\n"
            "line = vb.rig('#Crate')\nmade = 'SKEL_Crate' in bpy.data.objects\n"
            "with bpy.context.temp_override(active_object=probes[0], object=probes[0]):\n"
            "    bpy.ops.object.mode_set(mode='OBJECT')\n"
            "ok = vb.rig('#Crate')\n"
            "after = (vl.objects.active.name, sorted(o_.name for o_ in vl.objects if o_.select_get()), probes[0].mode, ok[:16])\n"))
        self.assertIn("rolled back", r[0])
        self.assertIn("object mode", r[0])
        self.assertFalse(r[1])
        self.assertEqual(r[2], ("Probe", ["Probe2"], "OBJECT", "rig Crate: 2 bon"))


class JointedMinors(BlenderCase):
    def test_rig_refused_early_on_static_asset(self):
        r = self.val("(line, G.status.format(a))", EXPORTABLE + "a = textured()\nline = vb.rig('#Crate')\n")
        self.assertEqual(r[0], "rig Crate: only for kind='jointed'")
        self.assertFalse([l for l in r[1].splitlines() if l.startswith("rig ")])

    def test_clear_removes_clips_too(self):
        r = self.val("(n0, n1)", ANIM + "a = rigged()\nvb.skin('#Crate')\nclip()\nvb.animation('#Crate')\n"
                                        "n0 = len(bpy.data.actions)\nvb.clear()\nn1 = len(bpy.data.actions)\n")
        self.assertEqual(r, (1, 0))

    def test_clear_keeps_actions_of_kept_objects(self):
        r = self.val("(sorted(x.name for x in bpy.data.actions), k.animation_data.action.name, "
                     "bpy.data.objects.get('SKEL_Crate'))", ANIM + (
            "a = rigged()\nclip()\nk = bpy.data.objects.new('Keeper', None)\nbpy.context.scene.collection.objects.link(k)\n"
            "k.animation_data_create()\nk.animation_data.action = bpy.data.actions.new('KeeperAct')\n"
            "k.keyframe_insert('location', frame=1)\nbpy.data.actions.new('Orphan')\n"
            "vb.clear(keep=['Keeper'])\n"))
        self.assertEqual(r, (["KeeperAct"], "KeeperAct", None))

    def test_rig_without_pose_fails_clearly(self):
        r = self.val("msg", JOINTED + (
            "import types\narm_ = bpy.data.armatures.new('Orphan')\no_ = bpy.data.objects.new('Orphan', arm_)\n"
            "ctx_ = types.SimpleNamespace(data={'armature': 'Orphan', 'joints': {}})\n"
            "try:\n    G.steps.rig.Rig().after_commit(ctx_)\n    msg = 'no error'\nexcept Exception as e_:\n    msg = str(e_)\n"))
        self.assertIn("no pose", r)
        self.assertNotIn("NoneType", r)

    def test_game_profile_refuses_kind(self):
        r = self.val("(line, 'kind' in G.profile.file_profile())", JOINTED + "line = vb.game_profile(kind='jointed')\n")
        self.assertIn("kind is an asset setting", r[0])
        self.assertFalse(r[1])

    def test_part_in_two_groups(self):
        r = self.val("line", JOINTED + (
            "a = jointed(merged=False)\n"
            "vb.asset('#Crate', rigid_groups={'body': ['Body', 'Bracket', 'Lid'], 'lid': ['Lid']})\n"
            "line = vb.plan('#Crate')\n"))
        self.assertIn("rolled back", r)
        self.assertIn("part Lid is in groups body and lid", r)


ANIM = RIG + (
    "def clip(name='Crate_Open', keys=None):\n"
    "    o_ = bpy.data.objects['SKEL_Crate']\n"
    "    act_ = bpy.data.actions.new(name)\n"
    "    P.compat.assign_action(o_, act_)\n"
    "    vb.animate(o_, 'pose.bones[\"lid\"].rotation_euler', keys or {1: (0, 0, 0), 30: (-90, 0, 0)}, interp='LINEAR')\n"
    "    return act_\n"
    "def lid_front(D):\n"
    "    from mathutils import Matrix, Vector\n"
    "    m_ = Matrix([D[0:4], D[4:8], D[8:12], D[12:16]])\n"
    "    return [round(x, 3) + 0.0 for x in m_ @ Vector((0.0, -0.3, 0.31))]\n")


class Skin(BlenderCase):
    def test_rolled_back_armature_leaves_no_orphan(self):
        r = self.val("(len(bpy.data.armatures), len(bpy.data.armatures) - n0)", RIG + (
            "n0 = len(bpy.data.armatures)\nd_ = bpy.data.armatures.new('VB_tmp')\no_ = bpy.data.objects.new('VB_tmp', d_)\n"
            "G.txn._remove_id(o_)\nG.txn._remove_id(d_)\n"))
        self.assertEqual(r[1], 0)

    def test_rigid_weights_per_group(self):
        r = self.val("(line, groups, (counts[0], counts[-1]), lid_n == len(bpy.data.objects['Lid_bake'].data.vertices), "
                     "mod, G.status.state(a, 'merge'), ranges)", ANIM + (
            "a = rigged()\nline = vb.skin('#Crate')\nsk = bpy.data.objects['SK_Crate']\n"
            "groups = sorted(g.name for g in sk.vertex_groups)\n"
            "counts = sorted(len(v.groups) for v in sk.data.vertices)\n"
            "li = sk.vertex_groups['lid'].index\nlid_n = sum(1 for v in sk.data.vertices if any(g.group == li for g in v.groups))\n"
            "mod = [(m.type, m.object.name) for m in sk.modifiers if m.type == 'ARMATURE']\n"
            "ranges = [r_[2] for r_ in G.ledger.current().step(a.uid, 'merge')['data']['ranges']['SK_Crate']]\n"))
        self.assertEqual(r[0], "skin Crate: 2 bones, 1 influence per vertex, 0 unweighted")
        self.assertEqual(r[1], ["lid", "root"])
        self.assertEqual(r[2], (1, 1))
        self.assertTrue(r[3])
        self.assertEqual(r[4], [("ARMATURE", "SKEL_Crate")])
        self.assertEqual(r[5], "done")
        self.assertEqual(len(r[6]), 3)

    def test_static_merge_has_no_ranges(self):
        r = self.val("'ranges' in G.ledger.current().step(a.uid, 'merge')['data']", EXPORTABLE + "a = textured()\n")
        self.assertFalse(r)

    def test_failed_skin_restores_weights(self):
        r = self.val("(line, [g.name for g in sk.vertex_groups], [m.type for m in sk.modifiers])", ANIM + (
            "a = rigged()\nsk = bpy.data.objects['SK_Crate']\nG.steps.skin.TEST_FAIL = True\n"
            "try:\n    line = vb.skin('#Crate')\nfinally:\n    G.steps.skin.TEST_FAIL = False\n"))
        self.assertIn("rolled back", r[0])
        self.assertEqual(r[1:], ([], []))


    def test_rollback_restores_weights(self):
        r = self.val("(first, after1, mods1, snap1 == snap2, after2, line2, rb2)", ANIM + (
            "def snap_():\n    s_ = bpy.data.objects['SK_Crate']\n"
            "    return ([g.name for g in s_.vertex_groups], [sorted((g.group, round(g.weight, 4)) for g in v.groups) for v in s_.data.vertices])\n"
            "a = rigged()\nvb.skin('#Crate')\nfirst = vb.rollback('#Crate')\n"
            "after1 = snap_()\nsk = bpy.data.objects['SK_Crate']\nmods1 = [m.type for m in sk.modifiers]\n"
            "line2 = vb.skin('#Crate')\nsnap1 = snap_()\nvb.skin('#Crate', max_influences=2)\n"
            "rb2 = vb.rollback('#Crate')\nsnap2 = snap_()\nafter2 = len(snap2[0])\n"))
        self.assertIn("undid skin", r[0])
        self.assertEqual((r[1][0], sum(len(x) for x in r[1][1])), ([], 0))
        self.assertEqual(r[2], [])
        self.assertTrue(r[3])
        self.assertEqual(r[4], 2)
        self.assertEqual(r[5], "skin Crate: 2 bones, 1 influence per vertex, 0 unweighted")


class Animation(BlenderCase):
    def test_clip_registered_with_samples(self):
        r = self.val("(line, c['action'], c['frames'], c['fps'], c['loop'], sorted(c['samples']), "
                     "lid_front(c['samples']['1.2083']['lid']), lid_front(c['samples']['0.0000']['lid']), act.use_fake_user)",
                     ANIM + "a = rigged()\nvb.skin('#Crate')\nact = clip()\nline = vb.animation('#Crate')\n"
                            "c = G.ledger.current().step(a.uid, 'animation')['data']['clips']['Open']\n")
        self.assertEqual(r[0], "animation Crate: 1 clip (Open 1-30, 24 fps)")
        self.assertEqual(r[1:5], ("Crate_Open", [1, 30], 24.0, False))
        self.assertEqual(r[5], ["0.0000", "0.5833", "1.2083"])
        self.assertEqual(r[6], [0.0, 0.36, 0.85])
        self.assertEqual(r[7], [0.0, -0.3, 0.31])
        self.assertTrue(r[8])

    def test_no_clips_is_done(self):
        r = self.val("(vb.animation('#Crate'), G.status.state(a, 'animation'))", ANIM + "a = rigged()\n")
        self.assertEqual(r[0], "animation Crate: no clips (actions Crate_<Clip> on SKEL_Crate)")
        self.assertEqual(r[1], "done")

    def test_animate_action_makes_named_clips(self):
        r = self.val("(line, keys, prev, fake)", ANIM + (
            "a = rigged()\nsk = bpy.data.objects['SKEL_Crate']\nbase = bpy.data.actions.new('Other')\n"
            "P.compat.assign_action(sk, base)\n"
            "p = 'pose.bones[\"lid\"].rotation_euler'\n"
            "vb.animate(sk, p, {1: (0, 0, 0), 30: (-90, 0, 0)}, action='Crate_Open')\n"
            "vb.animate(sk, p, {1: (-90, 0, 0), 20: (0, 0, 0)}, action='Crate_Close')\n"
            "line = vb.animation('#Crate')\n"
            "keys = {n: sorted({int(k.co.x) for f in P.compat.action_fcurves(bpy.data.actions[n]) for k in f.keyframe_points})"
            " for n in ('Crate_Open', 'Crate_Close')}\n"
            "prev = len(P.compat.action_fcurves(base))\n"
            "fake = bpy.data.actions['Crate_Open'].use_fake_user\n"))
        self.assertIn("2 clips", r[0])
        self.assertEqual(r[1], {"Crate_Open": [1, 30], "Crate_Close": [1, 20]})
        self.assertEqual(r[2], 0)   # the action that was active before got no keys
        self.assertTrue(r[3])

    def test_rest_pose_still_samples_the_motion(self):
        r = self.val("(first != last, pp)", ANIM + (
            "a = rigged()\nclip()\nsk = bpy.data.objects['SKEL_Crate']\nsk.data.pose_position = 'REST'\n"
            "vb.animation('#Crate')\n"
            "c = G.ledger.current().step(a.uid, 'animation')['data']['clips']['Open']['samples']\n"
            "ks = sorted(c, key=float)\nfirst, last = c[ks[0]]['lid'], c[ks[-1]]['lid']\npp = sk.data.pose_position\n"))
        self.assertTrue(r[0])
        self.assertEqual(r[1], "REST")

    def test_animate_pose_bone_target_with_action(self):
        r = self.val("(len(P.compat.action_fcurves(bpy.data.actions['Crate_Open'])), sk.animation_data.action.name)", ANIM + (
            "a = rigged()\nsk = bpy.data.objects['SKEL_Crate']\n"
            "vb.animate(sk.pose.bones['lid'], 'rotation_euler', {1: (0, 0, 0), 30: (-90, 0, 0)}, action='Crate_Open')\n"))
        self.assertEqual(r, (3, "Crate_Open"))

    def test_clip_name_must_be_an_engine_name(self):
        r = self.val("(vb.animation('#Crate'), vb.animation('#Crate', actions='Crate_Open Fast'))", ANIM + (
            "a = rigged()\nclip('Crate_Open Fast')\n"))
        for line in r:
            self.assertIn("Crate_Open Fast", line)
            self.assertIn("letters, digits, _ and -", line)

    def test_editing_keys_makes_it_stale(self):
        r = self.val("G.status.state(a, 'animation')", ANIM + (
            "a = rigged()\nact = clip()\nvb.animation('#Crate')\n"
            "P.compat.action_fcurves(act)[0].keyframe_points[-1].co.y = -1.0\n"))
        self.assertEqual(r, "stale")

    def test_object_channels_refused(self):
        r = self.val("vb.animation('#Crate')", ANIM + (
            "a = rigged()\nact = clip()\nvb.animate(bpy.data.objects['SKEL_Crate'], 'location', {1: (0, 0, 0), 5: (0, 0, 1)})\n"))
        self.assertIn("Crate_Open animates location of SKEL_Crate: only pose bones export", r)

    def test_sampling_restores_scene_state(self):
        r = self.val("(bpy.context.scene.frame_current, o.animation_data.action.name, round(o.pose.bones['lid'].rotation_euler.x, 4))",
                     ANIM + "a = rigged()\nclip()\nclip('Crate_Wave', {1: (0, 0, 0), 10: (-20, 0, 0)})\n"
                            "o = bpy.data.objects['SKEL_Crate']\nbpy.context.scene.frame_set(7)\nvb.animation('#Crate')\n")
        self.assertEqual(r[0], 7)
        self.assertEqual(r[1], "Crate_Wave")
        self.assertEqual(r[2], round(math.radians(-20) * 6 / 9, 4))


class AnimationScene(BlenderCase):
    def test_unkeyed_bones_keep_their_pose_with_an_original_action(self):
        r = self.val("(round(o.pose.bones['root'].rotation_euler.z, 4), o.animation_data.action.name, bpy.context.scene.frame_current)",
                     ANIM + "a = rigged()\no = bpy.data.objects['SKEL_Crate']\n"
                            "clip()\nvb.animate(o, 'pose.bones[\"root\"].rotation_euler', {1: (0, 0, 0), 30: (0, 0, 45)})\n"
                            "clip('Crate_Wave', {1: (0, 0, 0), 10: (-20, 0, 0)})\n"
                            "bpy.context.scene.frame_set(4)\no.pose.bones['root'].rotation_euler.z = 0.2\n"
                            "vb.animation('#Crate')\n")
        self.assertEqual(r, (0.2, "Crate_Wave", 4))

    def test_no_original_action_and_no_animation_data(self):
        r = self.val("(o.animation_data is None or o.animation_data.action, round(o.pose.bones['lid'].rotation_euler.x, 4), line[:25])",
                     ANIM + "a = rigged()\no = bpy.data.objects['SKEL_Crate']\nclip()\no.animation_data_clear()\n"
                            "o.pose.bones['lid'].rotation_euler.x = 0.5\nline = vb.animation('#Crate')\n")
        self.assertEqual(r, (True, 0.5, "animation Crate: 1 clip ("))

    def test_failed_sampling_restores_scene(self):
        r = self.val("(line, o.animation_data.action.name, round(o.pose.bones['lid'].rotation_euler.x, 4), bpy.context.scene.frame_current)",
                     ANIM + "a = rigged()\no = bpy.data.objects['SKEL_Crate']\nclip()\nclip('Crate_Wave', {1: (0, 0, 0), 10: (-20, 0, 0)})\n"
                            "bpy.context.scene.frame_set(7)\nsk_ = G.steps.animation.skelcheck\nreal_ = sk_.motion\n"
                            "def boom_(*a_):\n    raise ValueError('boom')\n"
                            "sk_.motion = boom_\n"
                            "try:\n    line = vb.animation('#Crate')\nfinally:\n    sk_.motion = real_\n")
        self.assertIn("rolled back", r[0])
        self.assertEqual(r[1:], ("Crate_Wave", round(math.radians(-20) * 6 / 9, 4), 7))

    def test_no_pose_fails_clearly(self):
        r = self.val("msg", JOINTED + (
            "arm_ = bpy.data.armatures.new('Orphan')\no_ = bpy.data.objects.new('Orphan', arm_)\n"
            "try:\n    with G.steps.animation.keep_scene(o_):\n        pass\n    msg = 'no error'\n"
            "except G.txn.TxnFailed as e_:\n    msg = str(e_)\n"))
        self.assertIn("no pose", r)

    def test_bad_arguments_are_one_line(self):
        r = self.val("out", ANIM + (
            "a = rigged()\nout = [vb.animation('#Crate', actions=5), vb.animation('#Crate', fps='fast'), "
            "vb.animation('#Crate', fps=0), vb.animation('#Crate', loop='yes'), vb.animation('#Crate', actions=['Nope'])]\n"))
        self.assertEqual(r[0], "animation Crate: actions must be an action name or a list of names")
        self.assertEqual(r[1], "animation Crate: fps must be a positive number")
        self.assertEqual(r[2], "animation Crate: fps must be a positive number")
        self.assertEqual(r[3], "animation Crate: loop must be True, False or {clip: bool}")
        self.assertIn("no action 'Nope'", r[4])

    def test_longer_asset_name_owns_its_actions(self):
        r = self.val("(line, bpy.data.actions.get('Crate_Big_Open') is not None)", ANIM + (
            "a = rigged()\nc_ = bpy.data.collections.new('Crate_Big')\nbpy.context.scene.collection.children.link(c_)\n"
            "c_.objects.link(bpy.data.objects.new('BigPart', bpy.data.meshes.new('BigPart')))\nvb.asset('#Crate_Big')\n"
            "clip()\nbpy.data.actions.new('Crate_Big_Open')\nline = vb.animation('#Crate')\n"))
        self.assertEqual(r[0], "animation Crate: 1 clip (Open 1-30, 24 fps)")
        self.assertTrue(r[1])


class RigChecks(BlenderCase):
    PRE = ANIM + "def found(a_, *pre):\n    return sorted((f.id, f.severity, f.text) for f in G.checks.run(a_)[0] if f.id.startswith(pre))\n"

    def test_limits_and_loop_warn(self):
        r = self.val("found(a, 'anim.')", self.PRE + (
            "a = rigged()\nvb.skin('#Crate')\nclip(keys={1: (0, 0, 0), 30: (-120, 5, 0)})\nvb.animation('#Crate', loop=True)\n"))
        self.assertEqual([x[:2] for x in r], [("anim.loop:Open", "warn"), ("anim.range:Open/lid", "warn")])
        self.assertIn("first and last pose differ", r[0][2])
        self.assertIn("lid reaches -120.0 deg about x, limits -110..0", r[1][2])
        self.assertIn("also turns 5.0 deg about y", r[1][2])

    def test_broken_weights_are_errors(self):
        r = self.val("[x[:2] for x in found(a, 'skin.')]", self.PRE + (
            "a = rigged()\nvb.skin('#Crate')\nsk = bpy.data.objects['SK_Crate']\n"
            "sk.vertex_groups['root'].remove([0])\nsk.vertex_groups['root'].add([1], 0.5, 'REPLACE')\n"))
        self.assertEqual(r, [("skin.normalized:SK_Crate", "error"), ("skin.rigid:SK_Crate", "error"),
                             ("skin.unweighted:SK_Crate", "error")])

    def test_bone_names(self):
        r = self.val("[x[:2] for x in found(a, 'rig.')]", self.PRE + (
            "a = rigged()\nd_ = bpy.data.objects['SKEL_Crate'].data\nd_.bones['lid'].name = 'lid hinge'\n"
            "d_.bones['root'].name = 'base'\n"))
        self.assertEqual(r, [("rig.names:SKEL_Crate", "error"), ("rig.root:SKEL_Crate", "error")])


EXPORTED = ANIM + (
    "def animated():\n"
    "    a_ = rigged()\n    vb.skin('#Crate')\n    clip()\n    r_ = vb.animation('#Crate')\n"
    "    assert r_.startswith('animation Crate: 1 clip'), r_\n    return a_\n"
    "def manifest(d_, engine, a_):\n"
    "    return json.load(open(os.path.join(d_, 'manifest.json'), encoding='utf-8'))['exports'][engine + '/' + a_.uid]\n"
    "def node_parents(js_):\n"
    "    return {js_['nodes'][c]['name']: n_['name'] for n_ in js_['nodes'] for c in n_.get('children', [])}\n")


class RigExport(BlenderCase):
    def test_unreal_sk_and_as_files(self):
        d = tempfile.mkdtemp()
        r = self.val("(e, files, sk, an, m['skeleton']['bones']['lid']['parent'], m['animations']['Open']['file'], "
                     "sorted(m['skeleton']['sockets']), 'vertex groups' in json.dumps(m['meshes']))", EXPORTED + (
            f"a = animated()\ne = vb.export_game('#Crate', engine='unreal', out={d!r})\nfiles = sorted(os.listdir({d!r}))\n"
            f"sk = sorted(G.filecheck.fbx_models(os.path.join({d!r}, 'SK_Crate.fbx')))\n"
            f"an = sorted(G.filecheck.fbx_models(os.path.join({d!r}, 'AS_Crate_Open.fbx')))\n"
            f"m = manifest({d!r}, 'unreal', a)\n"))
        self.assertEqual(r[0], "export Crate: unreal SK_Crate.fbx, 1 AS_ FBX, 2 sockets, reimport pass")
        self.assertEqual(r[1], ["AS_Crate_Open.fbx", "SK_Crate.fbx", "T_Crate_BaseColor.png", "T_Crate_Normal.png",
                                "T_Crate_Normal_DX.png", "T_Crate_ORM.png", "manifest.json"])
        self.assertEqual(r[2], [("Armature", "Null"), ("SK_Crate", "Mesh"), ("lid", "LimbNode"), ("root", "LimbNode")])
        self.assertEqual(r[3], [("Armature", "Null"), ("lid", "LimbNode"), ("root", "LimbNode")])
        self.assertEqual(r[4:7], ("root", "AS_Crate_Open.fbx", ["SOCKET_Handle", "SOCKET_Hinge"]))
        self.assertTrue(r[7])

    def test_godot_glb_with_skin_and_clip(self):
        d = tempfile.mkdtemp()
        r = self.val("(e, joints, anims, socks, m['animations']['Open']['name'], m['animations']['Open']['file'])", EXPORTED + (
            f"a = animated()\ne = vb.export_game('#Crate', engine='godot', out={d!r})\n"
            f"js = G.filecheck.glb_json(os.path.join({d!r}, 'Crate.glb'))\n"
            "joints = sorted(js['nodes'][i]['name'] for i in js['skins'][0]['joints'])\n"
            "anims = [x['name'] for x in js.get('animations', [])]\n"
            "socks = {k: v for k, v in node_parents(js).items() if k.startswith('SOCKET_')}\n"
            f"m = manifest({d!r}, 'godot', a)\n"))
        self.assertEqual(r[0], "export Crate: godot 1 GLB, 1 skeletal mesh, 2 bones, 1 animation, 2 sockets, reimport pass")
        self.assertEqual(r[1], ["lid", "root"])
        self.assertEqual(r[2], ["Crate_Open"])
        self.assertEqual(r[3], {"SOCKET_Handle": "root", "SOCKET_Hinge": "lid"})
        self.assertEqual(r[4:], ("Crate_Open", None))

    def test_export_restores_scene_state(self):
        d = tempfile.mkdtemp()
        r = self.val("(sc.frame_start, sc.frame_end, sc.frame_current, sc.render.fps, o.animation_data.action.name, "
                     "o.data.pose_position)", EXPORTED + (
            "sc = bpy.context.scene\nsc.render.fps = 30\na = animated()\n"   # the clip records 30 fps
            "sc.frame_start, sc.frame_end = 5, 50\nsc.frame_set(12)\no = bpy.data.objects['SKEL_Crate']\n"
            "bpy.data.actions['Crate_Open'].use_fake_user = True\nP.compat.assign_action(o, bpy.data.actions.new('Scratch'))\n"
            f"e = vb.export_game('#Crate', engine='unreal', out={d!r})\nassert e.endswith('reimport pass'), e\n"))
        self.assertEqual(r, (5, 50, 12, 30, "Scratch", "POSE"))

    def test_user_object_named_armature_kept(self):
        d = tempfile.mkdtemp()
        r = self.val("(u.name, tuple(round(x, 3) for x in u.location), e)", EXPORTED + (
            "a = animated()\nu = bpy.data.objects.new('Armature', None)\nbpy.context.scene.collection.objects.link(u)\n"
            f"u.location = (3, 2, 1)\ne = vb.export_game('#Crate', engine='unreal', out={d!r})\n"))
        self.assertEqual(r[0], "Armature")
        self.assertEqual(r[1], (3.0, 2.0, 1.0))
        self.assertTrue(r[2].endswith("reimport pass"), r[2])

    def test_bind_pose_is_rest_at_any_frame(self):
        d = tempfile.mkdtemp()
        r = self.val("(e, top)", EXPORTED + (
            "a = animated()\nbpy.context.scene.frame_set(30)\n"
            f"e = vb.export_game('#Crate', engine='godot', out={d!r})\n"
            f"js = G.filecheck.glb_json(os.path.join({d!r}, 'Crate.glb'))\n"
            "sk = js['meshes'][next(n['mesh'] for n in js['nodes'] if n['name'] == 'SK_Crate')]\n"
            "top = round(js['accessors'][sk['primitives'][0]['attributes']['POSITION']]['max'][1], 3)\n"
            "bpy.context.scene.frame_set(1)\n"))
        self.assertTrue(r[0].endswith("reimport pass"), r[0])
        self.assertEqual(r[1], 0.31)


MOTION = EXPORTED + (
    "def reimport_motion(path):\n"
    "    import math\n"
    "    before_ = set(bpy.data.objects)\n"
    "    (bpy.ops.import_scene.fbx if path.endswith('.fbx') else bpy.ops.import_scene.gltf)(filepath=path)\n"
    "    new_ = [o_ for o_ in bpy.data.objects if o_ not in before_]\n"
    "    arm_ = next(o_ for o_ in new_ if o_.type == 'ARMATURE')\n"
    "    ad_ = arm_.animation_data\n"
    "    act_ = ad_.action or ad_.nla_tracks[0].strips[0].action\n"
    "    if ad_.action is None:\n        P.compat.assign_action(arm_, act_)\n"
    "    sc_ = bpy.context.scene\n    keep_ = sc_.frame_current\n    out_ = []\n"
    "    for f_ in (act_.frame_range[0], act_.frame_range[1]):\n"
    "        sc_.frame_set(int(f_))\n"
    "        out_.append(round(math.degrees(arm_.pose.bones['lid'].matrix_basis.to_quaternion().angle), 1))\n"
    "    sc_.frame_set(keep_)\n"
    "    for o_ in new_:\n        bpy.data.objects.remove(o_, do_unlink=True)\n"
    "    return out_\n")


class RigExportMore(BlenderCase):
    def test_clips_really_move_in_both_engines(self):
        d1, d2 = tempfile.mkdtemp(), tempfile.mkdtemp()
        r = self.val("(fbx, glb, js['animations'][0]['name'])", MOTION + (
            "a = animated()\n"
            f"vb.export_game('#Crate', engine='unreal', out={d1!r})\n"
            f"fbx = reimport_motion(os.path.join({d1!r}, 'AS_Crate_Open.fbx'))\n"
            f"vb.export_game('#Crate', engine='godot', out={d2!r})\n"
            f"js, raw, off = G.filecheck._glb(os.path.join({d2!r}, 'Crate.glb'))\n"
            "lid = next(i for i, n in enumerate(js['nodes']) if n['name'] == 'lid')\n"
            "ch = next(c for c in js['animations'][0]['channels'] if c['target']['node'] == lid and c['target']['path'] == 'rotation')\n"
            "q = G.filecheck._accessor(js, raw, off, js['animations'][0]['samplers'][ch['sampler']]['output'])\n"
            "import math\nglb = [round(math.degrees(2 * math.acos(min(1.0, abs(w_)))), 1) for w_ in (q[0][3], q[-1][3])]\n"))
        self.assertEqual(r[0], [0.0, 90.0])
        self.assertEqual(r[1], [0.0, 90.0])
        self.assertEqual(r[2], "Crate_Open")

    def test_two_clips(self):
        d1, d2 = tempfile.mkdtemp(), tempfile.mkdtemp()
        r = self.val("(e1, e2, files, names, lengths, tracks)", EXPORTED + (
            "a = animated()\nclip('Crate_Wave', {1: (0, 0, 0), 10: (-20, 0, 0)})\nvb.animation('#Crate')\n"
            f"e1 = vb.export_game('#Crate', engine='unreal', out={d1!r})\n"
            f"files = sorted(f for f in os.listdir({d1!r}) if f.startswith('AS_'))\n"
            f"e2 = vb.export_game('#Crate', engine='godot', out={d2!r})\n"
            f"js = G.filecheck.glb_json(os.path.join({d2!r}, 'Crate.glb'))\n"
            "names = [x['name'] for x in js['animations']]\n"
            "lengths = [round(js['accessors'][x['samplers'][0]['input']]['max'][0], 4) for x in js['animations']]\n"
            "tracks = len(bpy.data.objects['SKEL_Crate'].animation_data.nla_tracks)\n"))
        self.assertEqual(r[0], "export Crate: unreal SK_Crate.fbx, 2 AS_ FBX, 2 sockets, reimport pass")
        self.assertEqual(r[1], "export Crate: godot 1 GLB, 1 skeletal mesh, 2 bones, 2 animations, 2 sockets, reimport pass")
        self.assertEqual(r[2], ["AS_Crate_Open.fbx", "AS_Crate_Wave.fbx"])
        self.assertEqual(sorted(r[3]), ["Crate_Open", "Crate_Wave"])
        self.assertEqual(sorted(r[4]), [0.375, 1.2083])
        self.assertEqual(r[5], 0)

    def test_user_armature_back_after_a_failed_export(self):
        d = tempfile.mkdtemp()
        r = self.val("(line, u.name, tuple(round(x, 3) for x in u.location), bpy.context.scene.collection.children.get('~vbexp~export'))",
                     EXPORTED + (
            "a = animated()\nu = bpy.data.objects.new('Armature', None)\nbpy.context.scene.collection.objects.link(u)\n"
            "u.location = (3, 2, 1)\nU_ = G.engines.unreal\nreal_ = U_.supported\n"
            "def boom_(*a_):\n    raise ValueError('boom')\n"
            "U_.supported = boom_\n"
            f"try:\n    line = vb.export_game('#Crate', engine='unreal', out={d!r})\nfinally:\n    U_.supported = real_\n"))
        self.assertIn("rolled back", r[0])
        self.assertEqual(r[1:], ("Armature", (3.0, 2.0, 1.0), None))

    def test_static_prop_with_vertex_groups_is_still_reordered(self):
        d = tempfile.mkdtemp()
        r = self.val("(why_static, why_skinned, e)", EXPORTABLE + (
            "a = textured()\nname_ = next(iter(G.ledger.current().step(a.uid, 'plan')['data']['meshes']))\n"
            "o = bpy.data.objects[name_]\no.vertex_groups.new(name='Spare')\n"
            "why_static = G.steps.export._reorder(o, 'probe')[3]\n"
            "why_skinned = G.steps.export._reorder(o, 'probe', True)[3]\n"
            f"e = vb.export_game('#Crate', engine='godot', out={d!r})\n"))
        self.assertNotEqual(r[0], "vertex groups")
        self.assertEqual(r[1], "vertex groups")
        self.assertTrue(r[2].endswith("reimport pass"), r[2])


class RigReimport(BlenderCase):
    # the lid's Lcl Translation in an FBX file (file axes), 2 places
    LID_T = ("def lid_t(p_):\n"
             "    F_ = G.filecheck\n"
             "    objs_ = F_._child(F_._fbx_root(p_), b'Objects')\n"
             "    m_ = next(e_ for e_ in objs_.elems if e_.id == b'Model' and F_._fbx_name(e_) == 'lid')\n"
             "    return [round(float(v_), 2) + 0.0 for v_ in F_._fbx_props(m_)[b'Lcl Translation'][:3]]\n")

    def test_fbx_units_nodes_takes(self):
        """SK_ and AS_ in centimetres (unit scale 1, the lid's rest head 0.3 / 0.25 m written as 30 / 25): Unreal turns a
        file in metres into a root bone scaled by 100, and an AS_ file in metres then moves the bones by 1/100."""
        d = tempfile.mkdtemp()
        r = self.val("(sk['unit_scale'], scales, sk['nodes']['lid']['parent'], sk['nodes']['root']['parent'], sk['clusters'], "
                     "[round(s, 3) for s in an['takes'].values()], m['checks']['skeleton'], an['unit_scale'], "
                     "lid_t(psk), lid_t(pan))", EXPORTED + self.LID_T + (
            f"a = animated()\nvb.export_game('#Crate', engine='unreal', out={d!r})\n"
            f"psk, pan = os.path.join({d!r}, 'SK_Crate.fbx'), os.path.join({d!r}, 'AS_Crate_Open.fbx')\n"
            "sk = G.filecheck.fbx_skeleton(psk)\nan = G.filecheck.fbx_skeleton(pan)\n"
            "scales = sorted({tuple(round(v, 4) for v in n['scale']) for n in sk['nodes'].values()})\n"
            f"m = manifest({d!r}, 'unreal', a)\n"))
        self.assertAlmostEqual(r[0], 1.0, places=6)   # 0.99999998: the exporter's global_scale is single precision
        self.assertAlmostEqual(r[7], 1.0, places=6)
        self.assertEqual(r[1], [(1.0, 1.0, 1.0)])
        self.assertEqual(r[2:5], ("root", "Armature", 2))
        self.assertEqual(r[5], [1.208])
        self.assertEqual(r[6], "pass")
        self.assertEqual(r[8], [0.0, 30.0, 25.0])
        self.assertEqual(r[9], [0.0, 30.0, 25.0])

    def test_slide_clip_in_centimetres(self):
        """A clip with location keys (the lid also slides 10 cm along its bone): the AS_ file carries them scaled like
        the rest, so the reimport samples the rig's motion (unscaled keys would slide it 1 mm)."""
        d = tempfile.mkdtemp()
        r = self.val("(e, m['checks']['skeleton'])", EXPORTED + (
            "a = rigged()\nvb.skin('#Crate')\nclip()\n"
            "vb.animate(bpy.data.objects['SKEL_Crate'], 'pose.bones[\"lid\"].location', {1: (0, 0, 0), 30: (0, 0.1, 0)}, "
            "interp='LINEAR')\nr_ = vb.animation('#Crate')\nassert r_.startswith('animation Crate: 1 clip'), r_\n"
            f"e = vb.export_game('#Crate', engine='unreal', out={d!r})\nm = manifest({d!r}, 'unreal', a)\n"))
        self.assertTrue(r[0].endswith("reimport pass"), r[0])
        self.assertEqual(r[1], "pass")

    def test_glb_skin_and_animation(self):
        d = tempfile.mkdtemp()
        r = self.val("(sorted(s['joints']), s['parents'], s['max_influences'], s['unweighted'], "
                     "{k: round(v['duration'], 3) for k, v in an.items()})", EXPORTED + (
            f"a = animated()\nvb.export_game('#Crate', engine='godot', out={d!r})\n"
            f"s = G.filecheck.glb_skins(os.path.join({d!r}, 'Crate.glb'))\n"
            f"an = G.filecheck.glb_animations(os.path.join({d!r}, 'Crate.glb'))\n"))
        self.assertEqual(r[0], ["lid", "root"])
        self.assertEqual(r[1], {"root": None, "lid": "root"})
        self.assertEqual(r[2:4], (1, 0))
        self.assertEqual(r[4], {"Crate_Open": 1.208})

    def test_broken_variants_fail(self):
        d1, d2 = tempfile.mkdtemp(), tempfile.mkdtemp()
        r = self.val("(e1, e2)", EXPORTED + (
            "a = animated()\n"
            "G.engines.unreal.TEST_SKEL = {'armature_scale': 100.0}\n"
            f"try:\n    e1 = vb.export_game('#Crate', engine='unreal', out={d1!r})\nfinally:\n    G.engines.unreal.TEST_SKEL = {{}}\n"
            "G.engines.godot.TEST_SKEL = {'drop_group': 'lid'}\n"
            f"try:\n    e2 = vb.export_game('#Crate', engine='godot', out={d2!r})\nfinally:\n    G.engines.godot.TEST_SKEL = {{}}\n"))
        self.assertIn("reimport fail", r[0])
        self.assertIn("SK_Crate.fbx: node Armature scale 100.0, expected 1", r[0])
        self.assertIn("reimport fail", r[1])
        self.assertIn("vertices without weight", r[1])

    def test_first_frame_not_rest_keeps_rest_bind(self):
        """A clip that starts at -45 deg: the bound skeleton is still the rest pose (checks pass in both engines)."""
        d1, d2 = tempfile.mkdtemp(), tempfile.mkdtemp()
        r = self.val("(e1, e2, m1['checks']['skeleton'], m2['checks']['skeleton'], top)", EXPORTED + (
            "a = rigged()\nvb.skin('#Crate')\nclip('Crate_Open', {1: (-45, 0, 0), 30: (-90, 0, 0)})\nvb.animation('#Crate')\n"
            f"e1 = vb.export_game('#Crate', engine='unreal', out={d1!r})\n"
            f"e2 = vb.export_game('#Crate', engine='godot', out={d2!r})\n"
            f"m1, m2 = manifest({d1!r}, 'unreal', a), manifest({d2!r}, 'godot', a)\n"
            f"js = G.filecheck.glb_json(os.path.join({d2!r}, 'Crate.glb'))\n"
            "sk = js['meshes'][next(n['mesh'] for n in js['nodes'] if n['name'] == 'SK_Crate')]\n"
            "top = round(js['accessors'][sk['primitives'][0]['attributes']['POSITION']]['max'][1], 3)\n"))
        self.assertTrue(r[0].endswith("reimport pass"), r[0])
        self.assertTrue(r[1].endswith("reimport pass"), r[1])
        self.assertEqual(r[2:4], ("pass", "pass"))
        self.assertEqual(r[4], 0.31)

    def test_worker_clean_purges_armatures_and_actions(self):
        d = tempfile.mkdtemp()
        r = self.val("(before, after)", EXPORTED + (
            "a = animated()\n"
            f"vb.export_game('#Crate', engine='unreal', out={d!r})\n"
            "import importlib.util\n"
            "sp = importlib.util.spec_from_file_location('wm_t', os.path.join(os.path.dirname(G.__file__), 'worker_main.py'))\n"
            "wm = importlib.util.module_from_spec(sp)\nsp.loader.exec_module(wm)\n"
            "wm._clean()\n"
            f"bpy.ops.import_scene.fbx(filepath=os.path.join({d!r}, 'SK_Crate.fbx'))\n"
            f"bpy.ops.import_scene.fbx(filepath=os.path.join({d!r}, 'AS_Crate_Open.fbx'))\n"
            "before = (len(bpy.data.armatures), len(bpy.data.actions))\n"
            "wm._clean()\n"
            "after = (len(bpy.data.armatures), len(bpy.data.actions), len(bpy.data.objects))\n"))
        self.assertGreater(r[0][0], 0)
        self.assertGreater(r[0][1], 0)
        self.assertEqual(r[1], (0, 0, 0))

    def test_weights_pose_and_unit_in_unreal_files(self):
        d1, d2 = tempfile.mkdtemp(), tempfile.mkdtemp()
        r = self.val("(e1, e2, ok)", EXPORTED + (
            "a = animated()\n"
            "G.engines.unreal.TEST_SKEL = {'drop_group': 'lid'}\n"
            f"try:\n    e1 = vb.export_game('#Crate', engine='unreal', out={d1!r})\nfinally:\n    G.engines.unreal.TEST_SKEL = {{}}\n"
            "G.engines.unreal.TEST_SKEL = {'limit_lid_deg': 45}\n"
            f"try:\n    e2 = vb.export_game('#Crate', engine='unreal', out={d2!r})\nfinally:\n    G.engines.unreal.TEST_SKEL = {{}}\n"
            "ok = len(bpy.data.objects['SK_Crate'].vertex_groups)\n"))
        self.assertIn("reimport fail", r[0])
        self.assertIn("1 skin clusters, expected 2", r[0])
        self.assertIn("reimport fail", r[1])
        self.assertIn("clip Open at", r[1])
        self.assertEqual(r[2], 2)

    def test_two_clips_sharing_a_prefix(self):
        d1, d2 = tempfile.mkdtemp(), tempfile.mkdtemp()
        r = self.val("(e1, e2, m1['checks']['skeleton'], m2['checks']['skeleton'])", EXPORTED + (
            "a = animated()\nclip('Crate_Open_Fast', {1: (0, 0, 0), 10: (-60, 0, 0)})\nvb.animation('#Crate')\n"
            f"e1 = vb.export_game('#Crate', engine='unreal', out={d1!r})\n"
            f"e2 = vb.export_game('#Crate', engine='godot', out={d2!r})\n"
            f"m1, m2 = manifest({d1!r}, 'unreal', a), manifest({d2!r}, 'godot', a)\n"))
        self.assertTrue(r[0].endswith("reimport pass"), r[0])
        self.assertTrue(r[1].endswith("reimport pass"), r[1])
        self.assertEqual(r[2:], ("pass", "pass"))

    def test_unreadable_file_is_a_finding(self):
        d = tempfile.mkdtemp()
        r = self.val("e", EXPORTED + (
            "a = animated()\nreal_ = G.filecheck.fbx_skeleton\n"
            "def boom_(p_):\n    raise ValueError('bad file')\n"
            "G.filecheck.fbx_skeleton = boom_\n"
            f"try:\n    e = vb.export_game('#Crate', engine='unreal', out={d!r})\nfinally:\n    G.filecheck.fbx_skeleton = real_\n"))
        self.assertIn("reimport fail (file unreadable: ValueError: bad file", r)


class RigVerify(BlenderCase):
    def verified(self, engine, extra="", busy=True, **kw):
        self.setUp()   # a clean scene: the loops over both engines build the crate once each
        d = tempfile.mkdtemp()
        args = ", ".join(f"{k}={v!r}" for k, v in kw.items())
        # VIBEBLEND_TEST_BUSY: the fake engine runs meta only, the worker renders no Blender references (the machine may be busy)
        return self.val("(line, fr, pp)", EXPORTED + (
            f"a = animated()\n{extra}\nvb.export_game('#Crate', engine={engine!r}, out={d!r})\n"
            "sc = bpy.context.scene\nsc.frame_set(30)\n" + ("os.environ['VIBEBLEND_TEST_BUSY'] = '1'\n" if busy else "") +
            f"try:\n    line = vb.engine_verify('#Crate', engine={engine!r}, fake='mirror', budget_s=900{', ' + args if args else ''})\n"
            "finally:\n    os.environ.pop('VIBEBLEND_TEST_BUSY', None)\n"
            "fr = sc.frame_current\npp = bpy.data.objects['SKEL_Crate'].data.pose_position\nsc.frame_set(1)\n"))

    def test_mirror_passes_both_engines(self):
        for engine in ("unreal", "godot"):
            with self.subTest(engine):
                line, _f, _p = self.verified(engine)
                self.assertIn(f"{engine} meta pass", line)

    def test_unreal_faults_fail_meta(self):
        line, _f, _p = self.verified("unreal", faults=["root_scale_100", "extra_root_bone"])
        self.assertIn("unreal meta fail", line)
        self.assertIn("extra root bone 'Armature' above 'root'", line)
        self.assertIn("bone root: scale 100, expected 1", line)

    def test_unavailable_pose_api_is_a_warning(self):
        line, _f, _p = self.verified("unreal", faults=["no_pose_api"])
        self.assertIn("unreal meta warn (warn: poses unavailable: only bone count checked)", line)

    def test_wrong_triangle_count_fails_meta(self):
        for engine in ("unreal", "godot"):
            with self.subTest(engine):
                line, _f, _p = self.verified(engine, faults=["wrong_tris"])
                self.assertIn(f"{engine} meta fail", line)
                self.assertIn("SK_Crate: 485 triangles, expected 484", line)

    def test_skeletal_unreal_without_views_says_why(self):
        line, _f, _p = self.verified("unreal", busy=False)   # no views are sent: no render of any kind
        self.assertIn("unreal meta pass, material skipped (skeletal: meta only), channels skipped", line)

    def test_input_is_written_with_the_rig_at_rest(self):
        d = tempfile.mkdtemp()
        r = self.val("(seen, pp)", EXPORTED + (
            f"a = animated()\nvb.export_game('#Crate', engine='godot', out={d!r})\n"
            "arm_ = bpy.data.objects['SKEL_Crate']\nbpy.context.scene.frame_set(30)\nseen = []\n"
            "real_ = G.worker.submit\n"
            "def spy_(*a_, **k_):\n    seen.append((arm_.data.pose_position, bpy.context.scene.frame_current))\n"
            "    return real_(*a_, **k_)\n"
            "G.worker.submit = spy_\nos.environ['VIBEBLEND_TEST_BUSY'] = '1'\n"
            "try:\n    vb.engine_verify('#Crate', engine='godot', fake='mirror', budget_s=900)\n"
            "finally:\n    G.worker.submit = real_\n    os.environ.pop('VIBEBLEND_TEST_BUSY', None)\n"
            "pp = arm_.data.pose_position\nbpy.context.scene.frame_set(1)\n"))
        self.assertEqual(r[0], [("REST", 30)])   # at a frame where the lid is open, the job input is written at rest
        self.assertEqual(r[1], "POSE")

    def test_godot_loop_off_fails_meta(self):
        line, _f, _p = self.verified("godot", extra="vb.animation('#Crate', loop=True)", faults=["loop_off"])
        self.assertIn("godot meta fail", line)
        self.assertIn("clip Open: loop off, expected on", line)

    def test_verify_keeps_pose_and_frame(self):
        _l, frame, pose = self.verified("godot")
        self.assertEqual((frame, pose), (30, "POSE"))

    def test_finalize_reruns_only_animation_and_export(self):
        r = self.val("(first, second, [G.status.state(a, s) for s in ('rig', 'skin', 'animation', 'export')])", JOINTED + (
            "a = jointed(merged=False)\nvb.asset('#Crate', res=512)\n"   # engine: the profile default (unreal)
            "first = vb.finalize('#Crate', budget_s=300)\n"
            "o_ = bpy.data.objects['SKEL_Crate']\nact_ = bpy.data.actions.new('Crate_Open')\nP.compat.assign_action(o_, act_)\n"
            "vb.animate(o_, 'pose.bones[\"lid\"].rotation_euler', {1: (0, 0, 0), 30: (-90, 0, 0)}, interp='LINEAR')\n"
            "second = vb.finalize('#Crate', budget_s=300)\n"))
        self.assertIn("SK_Crate.fbx, 0 AS_ FBX", r[0])
        self.assertIn("animation: 1 clip (Open 1-30, 24 fps)", r[1])   # finalize prints '  <step>: <answer>'
        self.assertIn("SK_Crate.fbx, 1 AS_ FBX", r[1])
        self.assertIn("(2 ran, ", r[1])
        self.assertNotIn("  rig:", r[1])
        self.assertNotIn("  skin:", r[1])
        self.assertEqual(r[2], ["done"] * 4)

    def test_fixture_manifests_current(self):
        """tests/fixtures/crate_jointed_<engine>_manifest.json: VIBEBLEND_UPDATE_FIXTURES=1 rewrites them."""
        for engine in ("unreal", "godot"):
            self.setUp()   # a clean scene per engine
            d = tempfile.mkdtemp()
            path = os.path.join(os.path.dirname(__file__), "fixtures", f"crate_jointed_{engine}_manifest.json")
            man = self.val("man", EXPORTED + (
                f"a = animated()\nvb.export_game('#Crate', engine={engine!r}, out={d!r})\n"
                f"man = json.load(open(os.path.join({d!r}, 'manifest.json'), encoding='utf-8'))\n"))
            e = next(iter(man["exports"].values()))
            e["created"] = ""
            if os.environ.get("VIBEBLEND_UPDATE_FIXTURES") == "1":
                with open(path, "w", encoding="utf-8", newline="\n") as f:
                    json.dump(man, f, indent=1, sort_keys=True)
            with open(path, encoding="utf-8") as f:
                fix = next(iter(json.load(f)["exports"].values()))
            self.assertEqual(fix["skeleton"], e["skeleton"])
            self.assertEqual(sorted(fix["animations"]), sorted(e["animations"]))

    def test_internal_check_error_is_not_an_unreadable_file(self):
        d = tempfile.mkdtemp()
        r = self.val("e", EXPORTED + (
            "a = animated()\nreal_ = G.skelcheck.compare\n"
            "def boom_(*a_, **k_):\n    raise KeyError('rest')\n"
            "G.skelcheck.compare = boom_\n"
            f"try:\n    e = vb.export_game('#Crate', engine='godot', out={d!r})\nfinally:\n    G.skelcheck.compare = real_\n"))
        self.assertIn("reimport fail (check error: KeyError: 'rest'", r)
        self.assertNotIn("file unreadable", r)
