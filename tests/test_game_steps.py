"""Step framework, provenance/protection, status and integration: python -m unittest tests.test_game_steps -v"""
import unittest

from tests._blender import G, BlenderCase

STEP = G + """import bpy
for n in ('Crate',):
    c = bpy.data.collections.get(n)
    if c: bpy.data.collections.remove(c)
col = vb.collection('Crate')
body = vb.mesh('cube', 'Body', coll=col)
lid = vb.mesh('cube', 'Lid', loc=(0, 0, 2), coll=col)

class _T(G.step.Step):
    name = '_test'
    version = 1
    reads = ('geometry',)
    writes = ('modifiers',)
    params = {'width': 0.05, 'fail': False}

    def run(self, ctx):
        for p in ctx.asset.parts:
            m = ctx.own_modifier(p, 'VB_TestBevel', 'BEVEL')
            m.width = ctx.params_for(p)['width']
            ctx.mark(p, m, ('width',))
        o = ctx.txn.new_object('Test_out', ctx.asset.parts[0].data.copy())
        ctx.txn.replace(ctx.previous('Test_out'), o)
        ctx.output('Test_out', ('geometry',))
        return f"{len(ctx.asset.parts)} parts"

    def verify(self, ctx):
        if ctx.params['fail']:
            return [G.step.Finding('t1', 'error', 'Test_out', 'forced failure', None)]
        return []

class _T2(G.step.Step):
    name = '_test2'
    version = 1
    reads = ('geometry',)
    writes = ('modifiers',)
    after = ('_test',)

    def run(self, ctx):
        lid = bpy.data.objects['Lid']
        m = ctx.own_modifier(lid, 'VB_Test2', 'SOLIDIFY')
        ctx.mark(lid, m, ('thickness',))
        o = ctx.txn.new_object('Test2_out', lid.data.copy())
        ctx.txn.replace(ctx.previous('Test2_out'), o)
        ctx.output('Test2_out', ('geometry',))
        return 'ok'

G.step.register(_T)
G.step.register(_T2)
vb.asset('#Crate')
run = lambda **kw: G.step.run('_test', '#Crate', **kw)
state = lambda key='_test': G.status.state(G.asset.resolve('#Crate'), key)
out = lambda: bpy.data.objects['Test_out']
"""


class Steps(BlenderCase):
    def test_step_runs_once_then_unchanged(self):
        self.assertEqual(self.val("(r1, r2, state())", STEP + "r1 = run()\nr2 = run()"),
                         ("_test Crate: 2 parts", "_test Crate: unchanged", "done"))

    def test_stale_after_input_change(self):
        self.assertEqual(self.val("state()", STEP + "run()\nbody.data.vertices[0].co.x += 0.1"), "stale")

    def test_selection_keeps_done(self):
        self.assertEqual(self.val("(state(), run())", STEP + "run()\nfor v in body.data.vertices: v.select = not v.select"),
                         ("done", "_test Crate: unchanged"))

    def test_edited_output_protected_ai(self):
        r = self.val("(r1, round(z1 - z0, 3), r2, round(out().data.vertices[0].co.z - z0, 3), state())", STEP + (
            "run()\nz0 = out().data.vertices[0].co.z\nout().data.vertices[0].co.z += 1\n"
            "r1 = run()\nz1 = out().data.vertices[0].co.z\nr2 = run(force=True)"))
        self.assertIn("edited", r[0])
        self.assertEqual(r[1], 1.0, "a protected output was changed")
        self.assertEqual(r[2:], ("_test Crate: 2 parts", 0.0, "done"))

    def test_human_edit_needs_named_force(self):
        r = self.val("(r1, r2, state())", STEP + (
            "run()\nG.protect.runtime.in_call = False\nout().data.vertices[0].co.z += 1\nout().data.update()\n"
            "bpy.context.view_layer.update()\nG.protect.runtime.in_call = True\n"
            "r1 = run(force=True)\nr2 = run(force=['Test_out'])"))
        self.assertIn("by hand", r[0])
        self.assertIn("force=['Test_out']", r[0])
        self.assertEqual(r[1:], ("_test Crate: 2 parts", "done"))

    def test_verify_error_rolls_back(self):
        r = self.val("(r2, G.ids.uid(out()) == u, len(out().data.vertices), state(), run())", STEP + (
            "run()\nu = G.ids.uid(out())\nr2 = run(fail=True)"))
        self.assertIn("rolled back", r[0])
        self.assertIn("forced failure", r[0])
        self.assertEqual(r[1:4], (True, 8, "failed"))
        self.assertEqual(r[4], "_test Crate: 2 parts", "a failed run must not persist its parameters")

    def test_modifier_param_edit_adopted(self):
        r = self.val("(round(body.modifiers['VB_TestBevel'].width, 4), "
                     "round(G.asset.resolve('#Crate').explicit['step_params']['_test'][G.ids.uid(body)]['width'], 4), state())",
                     STEP + "run()\nbody.modifiers['VB_TestBevel'].width = 0.2\nrun()")
        self.assertEqual(r, (0.2, 0.2, "done"))

    def test_needs_upstream(self):
        self.assertIn("needs _test", self.val("G.step.run('_test2', '#Crate')", STEP))

    def test_rollback_to_step(self):
        r = self.val("(rb, 'Test2_out' in bpy.data.objects, 'Test_out' in bpy.data.objects, "
                     "[m.name for m in lid.modifiers], state('_test2'), state('_test'))",
                     STEP + "run()\nG.step.run('_test2', '#Crate')\nrb = vb.rollback('#Crate', to='_test')")
        self.assertIn("rollback Crate", r[0])
        self.assertEqual(r[1:], (False, True, ["VB_TestBevel"], "todo", "done"))

    def test_gui_undo_step_per_step(self):
        # with a window every step run that changed something is its own undo step (vb.finalize: one per step)
        r = self.val("pushed", STEP + (
            "c_ = sys.modules[P.__name__ + '.compat']\ne_ = sys.modules[P.__name__ + '.executor']\n"
            "hw_, pu_ = c_.has_window, e_.push_undo\npushed = []\n"
            "c_.has_window = lambda: True\ne_.push_undo = pushed.append\n"
            "try:\n    run()\n    run()\n    G.step.run('_test2', '#Crate')\n"
            "    G.step.run('_test', '#Crate', dry_run=True)\n"
            "finally:\n    c_.has_window, e_.push_undo = hw_, pu_\n"))
        self.assertEqual(r, ["VibeBlend _test", "VibeBlend _test2"])

    def test_gui_undo_only_for_calls_that_change_something(self):
        # with a window a call gets the undo step "VibeBlend exec" only if it changed something after its last step:
        # reads (vb.status, prints) must not fill Blender's undo history (32 steps by default)
        r = self.val("pushed", STEP + (
            "c_ = sys.modules[P.__name__ + '.compat']\ne_ = sys.modules[P.__name__ + '.executor']\n"
            "hw_, pu_ = c_.has_window, e_.push_undo\npushed = []\n"
            "c_.has_window = lambda: True\ne_.push_undo = lambda m: pushed.append(m) or True\n"
            "try:\n"
            "    e_.run('x_ = 1 + 1')\n"
            "    e_.run(\"print(vb.status('#Crate'))\")\n"
            "    e_.run(\"vb.mesh('cube', 'UndoBox', loc=(5, 0, 0))\")\n"
            "    e_.run(\"bpy.data.objects['UndoBox']['vb_k'] = 1\")\n"
            "    e_.run(\"G.step.run('_test', '#Crate')\")\n"
            "    e_.run(\"G.step.run('_test2', '#Crate'); bpy.data.objects['UndoBox'].location.x = 6\")\n"
            "finally:\n    c_.has_window, e_.push_undo = hw_, pu_\n"))
        self.assertEqual(r, ["VibeBlend exec", "VibeBlend exec", "VibeBlend _test", "VibeBlend _test2",
                             "VibeBlend exec"])

    def test_status_line_per_step(self):
        t = self.val("vb.status('#Crate')", STEP + "run()\nG.step.run('_test2', '#Crate')")
        lines = t.splitlines()
        self.assertTrue(any(l.startswith("_test done") for l in lines), t)
        self.assertTrue(any(l.startswith("_test2 done") for l in lines), t)
        self.assertLessEqual(len(lines), 12)

    def test_patch_release_is_reported_not_stale(self):
        # spec 13: input keys hold Blender's major.minor; results from another patch release stay done, vb.status
        # names the change once
        r = self.val("(t0, t1, st, v)", STEP + (
            "run()\nt0 = vb.status('#Crate')\nL_ = G.ledger.current()\nu_ = G.asset.resolve('#Crate').uid\n"
            "rec_ = L_.step(u_, '_test')\nv = rec_['blender']\nmaj_, mi_, pa_ = (int(x) for x in v.split('.'))\n"
            "rec_['blender'] = f'{maj_}.{mi_}.{pa_ + 7}'\nt1 = vb.status('#Crate')\n"
            "st = G.status.state(G.asset.resolve('#Crate'), '_test')\n"))
        t0, t1, state, v = r
        self.assertNotIn("patch change", t0)
        maj, mi, pa = v.split(".")
        self.assertIn(f"made with Blender {maj}.{mi}.{int(pa) + 7}, now {v}: patch change, results kept", t1)
        self.assertEqual(state, "done")


class StatusWhy(BlenderCase):
    """vb.status names why a step is not done: what changed (params set by the user, defaults, upstream steps, the
    step's version), which output was edited and by whom; inspect pipeline:<asset>/<step> gives the details."""

    def line(self, code, step='_test'):
        return self.val(f"[l for l in vb.status('#Crate').splitlines() if l.startswith('{step} ')][0]", STEP + code)

    def test_params_set_by_user(self):
        r = self.line("run()\nG.asset.resolve('#Crate').set(step_params={'_test': {'*': {'width': 0.2}}})\n")
        self.assertEqual(r, "_test stale (params changed: width)")

    def test_defaults_changed_and_step_update(self):
        r = self.line("run()\nrec_ = G.ledger.current().step(G.asset.resolve('#Crate').uid, '_test')\n"
                      "rec_['params']['width'] = 0.07\nrec_['version'] = 0\nrec_['input_key'] = 'older'\n")
        self.assertEqual(r, "_test stale (step updated v0->v1; defaults changed: width)")

    def test_upstream_changed(self):
        r = self.line("run()\nG.step.run('_test2', '#Crate')\n"
                      "rec_ = G.ledger.current().step(G.asset.resolve('#Crate').uid, '_test2')\n"
                      "rec_['ups']['_test'] = 'older'\nrec_['input_key'] = 'older'\n", step='_test2')
        self.assertEqual(r, "_test2 stale (_test changed)")

    def test_edited_names_object_and_who(self):
        self.ex(STEP + "run()\nout().data.vertices[0].co.x += 0.5\nout().data.update()\n", diff=False)
        r = self.val("[l for l in vb.status('#Crate').splitlines() if l.startswith('_test ')][0]")
        self.assertEqual(r, "_test edited (Test_out by AI code)")

    def test_summary_cut_at_a_whole_note(self):
        s = "1 set at 256x256, 2 materials, 0.6s, PBR valid; missing bakes: curvature; Wood: wood colour, own (0.5,)"
        r = self.val(f"[G.status.clip(t_, 80) for t_ in ({s!r}, 'short', 'x' * 100)]", G)
        self.assertEqual(r, ["1 set at 256x256, 2 materials, 0.6s, PBR valid; missing bakes: curvature …", "short",
                             "x" * 79 + "…"])

    def test_detail_per_step(self):
        self.ex(STEP + "run(width=0.1)\n", diff=False)
        t = self.c.call("inspect", target="pipeline:Crate/_test")["text"].splitlines()
        self.assertRegex(t[0], r"^_test done [\d.]+s · 2 parts$")
        self.assertEqual(t[1:], ["  params width=0.1", "  outputs Test_out"])
        u = self.c.call("inspect", target="pipeline:Crate/_tset")["text"]
        self.assertTrue(u.startswith("Crate: no step '_tset' (did you mean: _test"), u)


class Schema(BlenderCase):
    """Step params and config keys come from the step register: a typo is refused with a suggestion, never kept."""

    def test_unknown_step_param(self):
        r = self.val("(r, G.asset.resolve('#Crate').explicit.get('step_params'))", STEP + (
            "r = vb.unwrap('#Crate', texle=600)\n"))
        self.assertEqual(r[0], "unwrap Crate: unknown param 'texle' (did you mean: texel); params: angle, layout, "
                               "margin_px, res, texel, udim (vb.help('unwrap'))")
        self.assertIsNone(r[1])

    def test_unknown_config_key(self):
        r = self.val("(r, sorted(G.asset.resolve('#Crate').explicit), p)", STEP + (
            "r = vb.asset('#Crate', texle=600, res=512)\np = vb.game_profile(plattform='mobile')\n"))
        self.assertTrue(r[0].endswith("; unknown key 'texle' (did you mean: texel, texsets) not set"), r[0])
        self.assertIn("res", r[1])
        self.assertNotIn("texle", r[1])
        self.assertTrue(r[2].endswith("; unknown key 'plattform' (did you mean: platform) not set"), r[2])

    def test_help_lists_step_params(self):
        r = self.val("(vb.help('unwrap'), vb.help('unwarp'))", G)
        self.assertIn("\nparams (kept for repeats; also asset config): layout='auto', angle=60.0, margin_px=None", r[0])
        self.assertEqual(r[1], "no vb.unwarp (did you mean: unwrap)")


class Uncaptured(BlenderCase):
    def test_missing_image_is_reported(self):
        # spec 13: an input the step cannot capture (a missing image file) is reported with the run
        r = self.val("r", STEP + (
            "mat = bpy.data.materials.new('M_gone')\nmat.use_nodes = True\n"
            "img = bpy.data.images.new('Gone', 4, 4)\nimg.filepath = '/nonexistent/vb/gone.png'\nimg.source = 'FILE'\n"
            "mat.node_tree.nodes.new('ShaderNodeTexImage').image = img\nbody.data.materials.append(mat)\n"
            "class _T3(G.step.Step):\n    name = '_test3'\n    reads = ('materials',)\n"
            "    def run(self, ctx):\n        return 'ok'\n"
            "G.step.register(_T3)\nr = G.step.run('_test3', '#Crate')\n"
            "a = G.asset.resolve('#Crate')\nwhy = []\ns1 = G.status._key_state(a, '_test3', _T3, why)\n"
            "r2 = G.step.run('_test3', '#Crate')\n"
            "import tempfile, os\np = os.path.join(tempfile.mkdtemp(), 'found.png')\n"
            "im = bpy.data.images.new('Found', 4, 4)\nim.filepath_raw = p\nim.file_format = 'PNG'\nim.save()\n"
            "img.filepath = p\ns2 = G.status.state(a, '_test3')\nr3 = G.step.run('_test3', '#Crate')\n"
            "r = (r, s1, why, r2, s2, r3, G.status.state(a, '_test3'))\n"))
        note = "untracked input: image 'Gone': /nonexistent/vb/gone.png not found"
        self.assertEqual(r, (f"_test3 Crate: ok | {note}: changes to it are not seen, the step stays stale",
                             "stale", [note],  # spec 13: the step is stale while its input cannot be captured
                             f"_test3 Crate: unchanged | {note}: changes to it are not seen, the step stays stale",
                             "stale", "_test3 Crate: ok", "done"))  # found: the input changed, one run makes it done


class Adopt(BlenderCase):
    def test_adopt_unknown_object(self):
        r = self.val("(vb.adopt('X'), vb.adopt('Nope'))", G + "import bpy\nvb.mesh('cube', 'X')\n")
        self.assertEqual(r, ("adopt X: not a VibeBlend output", "adopt Nope: no such object"))


class Integration(BlenderCase):
    def test_inspect_pipeline(self):
        self.ex(STEP + "run()", diff=False)
        t = self.c.call("inspect", target="pipeline:Crate")["text"]
        self.assertIn("_test done", t)
        names = [l.split()[0] for l in t.splitlines()[1:]]
        self.assertEqual(len(names), len(set(names)), t)

    def test_diff_collapses_generated(self):
        self.ex(STEP, diff=False)
        t = self.ex("import sys\nG = sys.modules[vb.__name__.rpartition('.')[0] + '.game']\nG.step.run('_test', '#Crate')")
        lines = t.splitlines()
        self.assertEqual(sum(l.startswith("~Crate.game") for l in lines), 1, t)
        self.assertFalse(any("Test_out" in l for l in lines), t)

    def test_doctor_ignores_generated(self):
        self.ex(STEP + (
            "a = G.asset.resolve('#Crate')\n"
            "for n in ('GenA', 'GenB'):\n"
            "    o = bpy.data.objects.new(n, body.data.copy())\n"
            "    a.link_generated(o, working=False)\n"), diff=False)
        t = self.c.call("inspect", target="check")["text"]
        self.assertNotIn("GenA", t)
        self.assertNotIn("GenB", t)

    def test_reconcile_after_undo(self):
        self.ex(STEP, diff=False)
        self.ex("import sys\nG = sys.modules[vb.__name__.rpartition('.')[0] + '.game']\nG.step.run('_test', '#Crate')", diff=False)
        self.c.call("undo")
        after_undo = self.val("G.status.state(G.asset.resolve('#Crate'), '_test')", G)
        self.c.call("redo")
        after_redo = self.val("G.status.state(G.asset.resolve('#Crate'), '_test')", G)
        self.assertIn(after_undo, ("missing", "stale"))
        self.assertEqual(after_redo, "done")


# synthetic light-difference scenes (64 px): a box face, left half tilted (geometric difference), a bump in the
# middle (normal-map detail), two albedo regions (0.3 and a 0.9 stripe)
SYN = G + """
import numpy as np, tempfile, os
LC = G.lightcheck
def scene(detail=True, flip_v=False, flat=False, scale=1.0, linear=False):
    n = 64
    y, x = np.mgrid[0:n, 0:n].astype(np.float32)
    inside = (x >= 6) & (x < 58) & (y >= 6) & (y < 58)
    tilt = np.where(x < 32, 0.1, 0.0)
    g = np.exp(-((x - 40) ** 2 + (y - 30) ** 2) / 30.0)
    dx, dy = -(x - 40) / 15.0 * g, -(y - 30) / 15.0 * g
    if not detail:
        dx, dy = dx * 0, dy * 0
    alb = np.where((x > 14) & (x < 22), 0.9, 0.3).astype(np.float32)
    def img(v):
        v = np.where(inside, v, 0.0).astype(np.float32)
        return np.repeat(v[..., None], 4, axis=2)
    b = {'h+': img(alb * (0.5 + tilt + 0.2 * dx)), 'h-': img(alb * (0.5 - tilt - 0.2 * dx)),
         'v+': img(alb * (0.5 + 0.2 * dy)), 'v-': img(alb * (0.5 - 0.2 * dy)), 'key': img(alb * 0.8),
         'h+_flat': img(alb * (0.5 + tilt)), 'h-_flat': img(alb * (0.5 - tilt)),
         'v+_flat': img(alb * 0.5), 'v-_flat': img(alb * 0.5), 'key_flat': img(alb * 0.8), 'albedo': img(alb)}
    e = {k: b[k].copy() for k in ('h+', 'h-', 'v+', 'v-', 'key')}
    if flat:
        e.update({k: b[k + '_flat'].copy() for k in ('h+', 'h-', 'v+', 'v-')})
    if flip_v:
        e['v+'], e['v-'] = img(alb * (0.5 - 0.2 * dy)), img(alb * (0.5 + 0.2 * dy))
    if linear:
        e['key'] = img(np.where(alb > 0.5, alb, alb ** (1 / 2.2)) * 0.8)
    return {k: v * scale for k, v in e.items()}, b
def run(**kw):
    e, b = scene(**kw)
    r = LC.compare(e, b)
    return (r['result'], r['normal']['result'], r['ratios']['result'], r['normal'].get('h'), r['normal'].get('v'))
"""


class LightCheck(BlenderCase):
    def test_identical_passes(self):
        r = self.val("run()", SYN)
        self.assertEqual(r[:3], ("pass", "pass", "pass"))
        self.assertGreater(min(r[3], r[4]), 0.95)

    def test_scale_invariant(self):
        self.assertEqual(self.val("run(scale=3.7)", SYN)[:3], ("pass", "pass", "pass"))

    def test_flipped_detail_fails(self):
        r = self.val("run(flip_v=True)", SYN)
        self.assertEqual(r[:2], ("fail", "fail"))
        self.assertLess(r[4], 0.0)
        self.assertGreater(r[3], 0.95)

    def test_flat_engine_fails(self):
        r = self.val("run(flat=True)", SYN)
        self.assertEqual(r[:2], ("fail", "fail"))

    def test_no_detail_skips_normal(self):
        r = self.val("run(detail=False)", SYN)
        self.assertEqual(r[:3], ("pass", "skipped", "pass"))

    def test_linear_basecolor_fails_ratio(self):
        r = self.val("run(linear=True)", SYN)
        self.assertEqual((r[0], r[2]), ("fail", "fail"))

    def test_constant_tilt_is_not_detail(self):
        # an 8-bit flat normal (128/255) tilts every face a little: a constant offset in R, not detail
        r = self.val("(r['normal']['result'], r['result'])", SYN + (
            "e, b = scene(detail=False)\n"
            "for k in ('h+', 'v+'):\n    b[k] = b[k] * 1.03\n"
            "for k in ('h-', 'v-'):\n    b[k] = b[k] * 0.97\n"
            "e = {k: v + np.random.default_rng(3).normal(0, 1e-3, v.shape).astype(np.float32) for k, v in e.items()}\n"
            "r = LC.compare(e, b)\n"))
        self.assertEqual(r, ("skipped", "pass"))

    def test_small_detail_found(self):
        # a groove end of ~80 px in a 160 px image (< 1 % of the lit pixels), flipped in the engine
        r = self.val("(r['normal']['result'], r['normal']['v'], r['normal']['px'])", SYN + (
            "n = 160\ny, x = np.mgrid[0:n, 0:n].astype(np.float32)\n"
            "inside = (x >= 6) & (x < 154) & (y >= 6) & (y < 154)\n"
            "g = np.exp(-((x - 80) ** 2 + (y - 60) ** 2) / 30.0)\ndy = -(y - 60) / 15.0 * g\n"
            "def img(v):\n    v = np.where(inside, v, 0.0).astype(np.float32)\n    return np.repeat(v[..., None], 4, axis=2)\n"
            "alb = np.where(x > 120, 0.9, 0.3)\n"
            "b = {'h+': img(alb * 0.5), 'h-': img(alb * 0.5), 'v+': img(alb * (0.5 + 0.2 * dy)),"
            " 'v-': img(alb * (0.5 - 0.2 * dy)), 'key': img(alb * 0.8), 'albedo': img(alb)}\n"
            "for k in ('h+', 'h-', 'v+', 'v-'):\n    b[k + '_flat'] = img(alb * 0.5)\nb['key_flat'] = img(alb * 0.8)\n"
            "e = {k: b[k].copy() for k in ('h+', 'h-', 'key')}\ne['v+'], e['v-'] = b['v-'].copy(), b['v+'].copy()\n"
            "r = LC.compare(e, b)\n"))
        self.assertEqual(r[0], "fail")
        self.assertLess(r[1], 0.0)
        self.assertLess(r[2], 2000)  # local (the face has 21904 lit px)

    def test_metal_region_not_in_ratios(self):
        # metal has no diffuse albedo: its brightness is specular, which engines render differently; it must not
        # become the reference of the colour-space ratios
        r = self.val("(r['ratios']['result'], len(r['ratios']['regions']))", SYN + (
            "e, b = scene()\nn = 64\ny, x = np.mgrid[0:n, 0:n].astype(np.float32)\n"
            "metal = (x >= 28) & (x < 52) & (y >= 42) & (y < 58)\n"
            "b['albedo'][metal] = 0.0\nb['key'][metal] = 2.0\ne['key'][metal] = 1.2\n"
            "r = LC.compare(e, b)\n"))
        self.assertEqual(r, ("pass", 2))

    def test_engine_texture_filtering_cancels(self):
        # the engine filters the albedo differently (blurred) where an albedo stripe crosses the detail: only the
        # normal map's effect may count, so the engine's own key image must cancel its albedo
        r = self.val("(r['normal']['result'], r['normal']['h'])", SYN + (
            "e, b = scene()\nn = 64\ny, x = np.mgrid[0:n, 0:n].astype(np.float32)\n"
            "inside = (x >= 6) & (x < 58) & (y >= 6) & (y < 58)\n"
            "alb = np.where((x >= 38) & (x <= 42), 0.9, 0.3).astype(np.float32)\n"
            "k = np.ones(3) / 3.0\nblur = np.apply_along_axis(lambda r_: np.convolve(r_, k, mode='same'), 1, alb)\n"
            "old = np.where(inside, np.where((x > 14) & (x < 22), 0.9, 0.3), 1.0)\n"
            "for key in list(b):\n    if key != 'albedo':\n"
            "        b[key] = b[key] / old[..., None] * alb[..., None]\n"
            "for key in list(e):\n    e[key] = e[key] / old[..., None] * blur[..., None]\n"
            "b['albedo'] = np.where(inside, alb, 0.0)[..., None].repeat(4, 2).astype(np.float32)\n"
            "r = LC.compare(e, b)\n"))
        self.assertEqual(r[0], "pass")
        self.assertGreater(r[1], 0.9)

    def test_f32_roundtrip_and_views(self):
        r = self.val("(ok, names, front)", SYN + (
            "a = np.random.default_rng(1).random((5, 7, 4)).astype(np.float32)\n"
            "p = os.path.join(tempfile.mkdtemp(), 'x y.f32')\nLC.write_f32(p, a)\nok = bool(np.array_equal(LC.read_f32(p), a))\n"
            "vs = LC.views((-0.5, -0.34, 0.0), (0.5, 0.3, 0.56))\nnames = [v['name'] for v in vs]\n"
            "f = vs[0]\nfront = (f['forward'], f['up'], f['right'], round(f['size'], 4), [round(c, 4) for c in f['center']],"
            " sorted(f['lights']), [round(c, 3) for c in f['lights']['key']])"))
        self.assertTrue(r[0])
        self.assertEqual(r[1], ["front", "back", "left", "right", "top", "bottom"])
        fwd, up, right, size, center, lights, key = r[2]
        self.assertEqual((fwd, up, right), ([0.0, 1.0, 0.0], [0.0, 0.0, 1.0], [1.0, 0.0, 0.0]))
        self.assertAlmostEqual(size, 1.15, places=3)
        self.assertEqual(center, [0.0, -0.02, 0.28])
        self.assertEqual(lights, ["h+", "h-", "key", "spec", "v+", "v-"])
        self.assertGreater(key[1], 0.5)  # the key light travels into the scene (+Y for the front view)


if __name__ == "__main__":
    unittest.main()
