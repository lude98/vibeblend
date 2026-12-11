"""Permission guard inside a real headless Blender: tiers, allowlist, file operators, export step, ping.

Run pinned: python -m unittest tests.test_guard_blender -v
"""
import json
import os
import shutil
import subprocess
import unittest

from tests._blender import G, PKG, BlenderCase, Client, free_port, start_headless

HERE = os.path.dirname(os.path.abspath(__file__))
TMP = os.path.join(HERE, ".guard_bl_tmp", str(os.getpid()))  # not the system temp dir (a managed folder);
# one folder per process: run_tests.py runs each class of this module in its own process, side by side
ALLOWED_DIR = os.path.join(TMP, "allowed")
OUTSIDE_DIR = os.path.join(TMP, "outside")
OUTSIDE = os.path.join(OUTSIDE_DIR, "x.txt")
OUTSIDE_BLEND = os.path.join(OUTSIDE_DIR, "x.blend")
_PREV_LOG = None
SEED = os.path.join(OUTSIDE_DIR, "seed.blend")      # a saved file outside every allowed folder
LOG_DIR = os.path.join(TMP, "logs")                 # the exec log of every Blender started here goes in here


def setUpModule():
    shutil.rmtree(TMP, ignore_errors=True)
    global _PREV_LOG
    _PREV_LOG = os.environ.get("VIBEBLEND_LOG_DIR")
    os.environ["VIBEBLEND_LOG_DIR"] = LOG_DIR
    for d in (ALLOWED_DIR, OUTSIDE_DIR):
        os.makedirs(d)
    port = free_port()                                # default tier: may save the seed file
    proc = start_headless(port=port, wait=180)
    c = Client(port=port)
    try:
        c.connect(timeout=10)
        c.call("exec", code=f"bpy.ops.wm.save_as_mainfile(filepath={SEED!r})")
        c.call("quit")
    finally:
        c.close()
        try:
            proc.wait(timeout=20)
        except Exception:
            proc.kill()


def tearDownModule():
    if _PREV_LOG is None:
        os.environ.pop("VIBEBLEND_LOG_DIR", None)
    else:
        os.environ["VIBEBLEND_LOG_DIR"] = _PREV_LOG
    shutil.rmtree(TMP, ignore_errors=True)
    try:
        os.rmdir(os.path.dirname(TMP))   # the shared parent, once the last process is done
    except OSError:
        pass


def _log_rows():
    rows = []
    for f in sorted(os.listdir(LOG_DIR)):
        with open(os.path.join(LOG_DIR, f), encoding="utf-8") as fh:
            rows += [json.loads(ln) for ln in fh]
    return rows


def _crate(name):
    return G + (f"c_ = bpy.data.collections.new('{name}')\nbpy.context.scene.collection.children.link(c_)\n"
                f"c_.objects.link(vb.mesh('cube', '{name}Box', size=0.2))\nvb.asset('#{name}')\n")


class SceneTier(BlenderCase):
    ENV = {"VIBEBLEND_TIER": "scene"}

    def test_write_outside_is_refused_with_a_reason(self):
        out = self.ex(f"open({OUTSIDE!r}, 'w').write('x')", ok=False)
        self.assertIn("refused: write", out)
        self.assertIn("tier scene", out)
        self.assertFalse(os.path.exists(OUTSIDE))

    def test_save_operator_is_checked(self):
        out = self.ex(f"bpy.ops.wm.save_as_mainfile(filepath={OUTSIDE_BLEND!r})", ok=False)
        self.assertIn("refused: write", out)
        self.assertFalse(os.path.exists(OUTSIDE_BLEND))

    def test_relative_save_path_is_resolved_first(self):
        # '//x.blend' means "next to the open file"; unsaved, that is no allowed folder: refused, never a crash
        out = self.ex("bpy.ops.wm.save_as_mainfile(filepath='//rel_scene.blend')", ok=False)
        self.assertIn("refused: write", out)

    def test_export_step_refuses_before_work(self):
        r = self.val("r", _crate("X") + "r = vb.export_game('#X', engine='godot')\n")
        self.assertEqual(r, "export X: refused: tier scene, needs files (VIBEBLEND_TIER)")

    def test_ping_names_the_tier(self):
        self.assertIn("| tier scene", self.c.call("ping")["text"])

    def test_inspect_expression_is_guarded(self):
        text = self.c.call("inspect", target=f"open({OUTSIDE!r}, 'w').close()")["text"]
        self.assertIn("refused: write", text)
        self.assertFalse(os.path.exists(OUTSIDE))

    def test_user_code_cannot_lift_the_guard_helpers(self):
        out = self.ex("with P.guard.trusted():\n    open(%r, 'w').close()" % OUTSIDE, ok=False)
        self.assertIn("refused: trusted from outside the add-on", out)
        self.assertFalse(os.path.exists(OUTSIDE))
        out = self.ex("P.guard.add_managed(%r)" % OUTSIDE_DIR, ok=False)
        self.assertIn("refused: add_managed from outside the add-on", out)
        out = self.ex("open(%r, 'w').close()" % OUTSIDE, ok=False)
        self.assertIn("refused: write", out)

    def test_lone_surrogate_in_a_refusal_does_not_break_the_call(self):
        r = self.c.call("exec", code="open(%r + '\\udcff', 'w')" % (OUTSIDE + "_s"))      # path with a lone surrogate
        self.assertFalse(r["ok"])
        self.assertNotIn("UnicodeEncodeError", r["text"])
        self.assertIn("refused", r["text"])
        self.assertTrue(any(w.startswith("write ") and "x.txt_s" in w for row in _log_rows() for w in row["refused"]))

    def test_guarded_operator_keeps_its_doc(self):
        self.assertTrue(self.val("(lambda d: bool(d) and 'permission check' not in d)(bpy.ops.object.select_all.__doc__)"))

    def test_slashes_are_rewritten_only_for_checked_operators(self):
        r = self.val("(P._ops_gate('mesh.primitive_cube_add', {'filepath': '//x'}), "
                     "P._ops_gate('wm.open_mainfile', {'filepath': '//x'}))")
        self.assertEqual(r[0], {"filepath": "//x"})
        self.assertFalse(r[1]["filepath"].startswith("//"))

    def test_opengl_animation_is_checked(self):
        out = self.ex("bpy.context.scene.render.filepath = %r\nbpy.ops.render.opengl(animation=True)"
                      % (OUTSIDE_DIR + os.sep), ok=False)
        self.assertIn("refused: write", out)

    def test_ops_patch_is_idempotent_and_removable(self):
        probe = ("def wrapped():\n    o = vars(bpy.ops)\n    c = o.get('_BPyOpsSubModOp')\n"
                 "    f = c.__call__ if c else o['_bpy_ops_submodule__getattr__']\n"
                 "    return f, hasattr(f, '_vb_orig')\n")
        r = self.val("res", probe + "P._install_ops_patch()\nP._install_ops_patch()\n"
                     "f, on = wrapped()\nnested = hasattr(f._vb_orig, '_vb_orig')\n"
                     "P._remove_ops_patch()\noff = not wrapped()[1]\nP._install_ops_patch()\n"
                     "res = (on, nested, off, wrapped()[1])")
        self.assertEqual(r, (True, False, True, True))

    def test_unregister_takes_the_patch_off(self):
        stubs = ("P.server.stop", "P.game.remove_handlers", "bpy.utils.unregister_class")
        probe = ("def wrapped():\n    o = vars(bpy.ops)\n    c = o.get('_BPyOpsSubModOp')\n"
                 "    f = c.__call__ if c else o['_bpy_ops_submodule__getattr__']\n"
                 "    return hasattr(f, '_vb_orig')\n"
                 "saved = (P.server.stop, P.game.remove_handlers, bpy.utils.unregister_class)\n"
                 "P.server.stop = lambda *a: None\nP.game.remove_handlers = lambda: None\n"
                 "bpy.utils.unregister_class = lambda c: None\n"
                 "P._install_ops_patch()\nbefore = wrapped()\n"
                 "try:\n    P.unregister()\nfinally:\n"
                 "    P.server.stop, P.game.remove_handlers, bpy.utils.unregister_class = saved\n"
                 "after = wrapped()\nP._install_ops_patch()\n")
        self.assertEqual(self.val("(before, after)", PKG + probe), (True, False))

    def test_scene_edits_and_views_still_work(self):
        self.assertEqual(self.val("vb.mesh('cube', 'Ok').name"), "Ok")

    def test_refused_export_is_no_success_even_with_an_old_done_record(self):
        r = self.val("r", _crate("F1") + (
            "a_ = G.asset.resolve('#F1')\nL_ = G.ledger.current()\n"
            "c_ = G.step.REGISTRY['export']\n"
            "for k_ in G.finalize._keys(c_, a_):\n    L_.set_step(a_.uid, k_, {'state': 'done'})\n"
            "body_ = 'refused: tier scene, needs files (VIBEBLEND_TIER)'\n"
            "r = (G.finalize._outcome(a_, c_, body_), bool(G.finalize.STOP.search(body_)), "
            "bool(G.converge.STOP.search(body_)))\n"))
        self.assertEqual(r, ("stop", True, True))

    def test_finalize_all_counts_a_refused_export_as_stopped(self):
        r = self.val("r", _crate("F2") + (
            "a_ = G.asset.resolve('#F2')\nL_ = G.ledger.current()\n"
            "c_ = G.step.REGISTRY['export']\n"
            "for k_ in G.finalize._keys(c_, a_):\n    L_.set_step(a_.uid, k_, {'state': 'done'})\n"
            "r = vb.finalize_all('#F2', budget_s=300)\n"))
        self.assertRegex(r.split("\n")[0], r"1 assets: 0 changed, \d+ up to date, 0 waiting, 1 stopped", r)

    def test_finalize_all_single_string_is_one_target(self):
        r = self.val("vb.finalize_all('#F3', budget_s=0)", _crate("F3"))
        self.assertTrue(r.startswith("finalize_all 1 assets: "), r)

    def test_rollback_of_an_export_is_refused_and_keeps_the_history(self):
        r = self.val("r", _crate("R1") + (
            "a_ = G.asset.resolve('#R1')\nL_ = G.ledger.current()\n"
            "h_ = L_.asset(a_.uid).setdefault('history', [])\n"
            f"h_.append({{'step': 'export', 'key': 'export/godot', 'run': 'r1', 'replaced': {{}}, 'mods': {{}}, "
            f"'marks': {{}}, 'restore': {{'out': {OUTSIDE_DIR!r}, 'files': {{}}, 'entry': None, "
            "'key': 'export/godot'}})\n"
            "msg_ = vb.rollback('#R1')\n"
            "r = (msg_, len(h_))\n"))
        self.assertEqual(r[0], "rollback R1: refused: tier scene, needs files (VIBEBLEND_TIER)")
        self.assertEqual(r[1], 1)

    def test_render_of_another_scene_is_judged_by_that_scene(self):
        out = self.ex(PKG + "import os, tempfile\nbpy.context.scene.render.filepath = tempfile.gettempdir() + os.sep\n"
                      "o_ = bpy.data.scenes.new('OtherSc')\n"
                      f"o_.render.filepath = {os.path.join(OUTSIDE_DIR, 'other_')!r}\n"
                      "P._ops_gate('render.render', {'write_still': True, 'scene': 'OtherSc'})", ok=False)
        self.assertIn("refused: write", out)

    def test_home_and_userpref_writers_need_files(self):
        for op in ("save_homefile", "save_userpref"):
            self.assertIn("needs files", self.ex(f"bpy.ops.wm.{op}()", ok=False))

    def test_path_writers_are_checked(self):
        for op, kw in (("text.save_as", "filepath"), ("sound.mixdown", "filepath"), ("screen.screenshot", "filepath")):
            out = self.ex(PKG + "P._ops_gate(%r, {%r: %r})" % (op, kw, OUTSIDE), ok=False)
            self.assertIn("refused: write", out)


class SavedOutside(BlenderCase):
    """The open file lies outside the allowed folders: operators that fall back to its path are judged by it."""
    ENV = {"VIBEBLEND_TIER": "scene"}

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.c.call("exec", code=f"bpy.ops.wm.open_mainfile(filepath={SEED!r})")

    def test_save_as_without_filepath_is_checked(self):
        before = os.path.getmtime(SEED)
        out = self.ex("bpy.ops.wm.save_as_mainfile()", ok=False)
        self.assertIn("refused: write", out)
        self.assertEqual(os.path.getmtime(SEED), before)

    def test_save_without_filepath_is_checked(self):
        self.assertIn("refused: write", self.ex("bpy.ops.wm.save_mainfile()", ok=False))

    def test_animation_render_is_checked(self):
        out = self.ex("sc = bpy.context.scene\nsc.render.engine = 'BLENDER_WORKBENCH'\nsc.frame_start = sc.frame_end = 1\n"
                      "sc.render.resolution_x = sc.render.resolution_y = 16\n"
                      f"sc.render.filepath = {os.path.join(OUTSIDE_DIR, 'anim_')!r}\n"
                      "bpy.ops.render.render(animation=True)", ok=False)
        self.assertIn("refused: write", out)
        self.assertEqual([f for f in os.listdir(OUTSIDE_DIR) if f.startswith("anim_")], [])


class ReadTier(BlenderCase):
    ENV = {"VIBEBLEND_TIER": "read"}

    def test_changes_are_undone_and_reported(self):
        n = self.val("len(bpy.data.objects)")
        out = self.ex("vb.mesh('cube', 'Gone')")
        self.assertIn("read-only: changes undone", out)
        self.assertEqual(self.val("len(bpy.data.objects)"), n)
        self.assertIsNone(self.val("bpy.data.objects.get('Gone')"))

    def test_snapshot_note_comes_once(self):
        self.ex(PKG + "P.executor._RO_NOTED.clear()\nP.checkpoint._AUTO['budget'] = -1")      # every snapshot is "too slow"
        try:
            notes = [self.ex("1 + 1").count("auto undo snapshots off") for _ in range(3)]
        finally:
            self.ex(PKG + "P.checkpoint._AUTO['budget'] = 0.35")
        self.assertEqual(sum(notes), 1, notes)

    def test_changes_are_undone_without_diff(self):
        out = self.ex("vb.mesh('cube', 'Gone2')", diff=False)
        self.assertIn("read-only: changes undone", out)
        self.assertIsNone(self.val("bpy.data.objects.get('Gone2')"))

    def test_vertex_move_is_undone(self):
        pos = "tuple(round(c, 3) for c in bpy.data.meshes[0].vertices[0].co)"
        was = self.val(pos)
        out = self.ex("bpy.data.meshes[0].vertices[0].co.x += 5")
        self.assertIn("read-only: changes undone", out)
        self.assertEqual(self.val(pos), was)

    def test_custom_property_is_undone(self):
        out = self.ex("bpy.context.scene['vb_probe'] = 1")
        self.assertIn("read-only: changes undone", out)
        self.assertFalse(self.val("'vb_probe' in bpy.context.scene.keys()"))

    def test_array_property_change_is_seen(self):
        r = self.val("r", PKG + "ex = P.executor\nsc = bpy.context.scene\nsc['vb_arr'] = [1.0, 2.0, 3.0]\n"
                          "a = ex._props_fingerprint()\nsc['vb_arr'][1] = 9.0\nb = ex._props_fingerprint()\n"
                          "sc['vb_grp'] = {'k': [1, 2]}\nc = ex._props_fingerprint()\nsc['vb_grp']['k'][0] = 5\n"
                          "d = ex._props_fingerprint()\nr = (a != b, c != d)\n")
        self.assertEqual(r, (True, True))

    def test_read_reason_decision(self):
        r = self.val("r", PKG + "ex = P.executor\n"
                          "r = (ex.read_reason('Cube moved', False, True), ex.read_reason('', True, False),\n"
                          "     ex.read_reason('', False, True), ex.read_reason('', False, False))\n")
        self.assertEqual(r, ("Cube moved", "custom properties changed", "scene data changed", ""))

    def test_recover_is_refused(self):
        r = self.c.call("recover", path="x")
        self.assertFalse(r["ok"])
        self.assertIn("tier read", r["text"])

    def test_redo_cannot_bring_changes_back(self):
        self.ex("vb.mesh('cube', 'Gone3')")
        r = self.c.call("redo")
        self.assertFalse(r["ok"])
        self.assertIn("tier read", r["text"])
        self.assertIsNone(self.val("bpy.data.objects.get('Gone3')"))
        self.assertFalse(self.c.call("undo")["ok"])
        self.assertFalse(self.c.call("checkpoint", action="restore")["ok"])

    def test_undo_that_does_not_happen_is_not_claimed(self):
        r = self.val("r", PKG + "cp = P.checkpoint\nold = cp.undo\ncp.undo = lambda n: 'nothing to undo'\ntry:\n"
                          "    r = P.executor._undo_readonly('x', None, True)\nfinally:\n    cp.undo = old\n")
        self.assertIn("could NOT be undone", r)
        self.assertIn("nothing to undo", r)

    def test_window_undo_loop_is_bounded_and_checked(self):
        r = self.val("r", PKG + "ex = P.executor\nn = []\n"
                          "ok1 = ex.undo_window(lambda: len(n) >= 2, 5, lambda: n.append(1))\nc1 = len(n)\nn.clear()\n"
                          "ok2 = ex.undo_window(lambda: False, 3, lambda: n.append(1))\nr = (ok1, c1, ok2, len(n))\n")
        self.assertEqual(r, (True, 2, False, 3))

    def test_file_loading_operators_are_refused(self):
        for op in ("read_homefile", "read_factory_settings", "revert_mainfile", "recover_last_session"):
            out = self.ex(f"bpy.ops.wm.{op}()", ok=False)
            self.assertIn("needs scene", out)

    def test_pipeline_step_is_refused_up_front(self):
        r = self.val("r", _crate("S1") + "r = (G.step.run('plan', '#S1'), vb.finalize('#S1'))\n")
        self.assertEqual(r[0], "plan S1: refused: tier read, needs scene (VIBEBLEND_TIER)")
        self.assertIn("stopped at plan: refused", r[1])

    def test_reading_leaves_no_note(self):
        self.assertNotIn("read-only", self.ex("len(bpy.data.objects)"))


class AllowList(BlenderCase):
    ENV = {"VIBEBLEND_TIER": "files", "VIBEBLEND_ALLOW": ALLOWED_DIR}

    def test_export_out_must_be_allowed(self):
        r = self.val("r", _crate("Y") + f"r = vb.export_game('#Y', engine='godot', out={OUTSIDE_DIR!r})\n")
        self.assertIn("not in the allowlist", r)

    def test_recorded_out_outside_is_refused_without_out(self):
        r = self.val("r", _crate("Z") + (
            "a_ = G.asset.resolve('#Z')\nL_ = G.ledger.current()\n"
            f"L_.set_step(a_.uid, 'export/godot', {{'data': {{'out': {OUTSIDE_DIR!r}, 'out_explicit': True}}}})\n"
            "r = vb.export_game('#Z', engine='godot')\n"))
        self.assertIn("not in the allowlist", r)
        self.assertIn(OUTSIDE_DIR, r)

    def test_rollback_of_an_export_outside_the_allowlist_keeps_the_history(self):
        def entry(out):
            return ("{'step': 'export', 'key': 'export/godot', 'run': 'r1', 'replaced': {}, 'mods': {}, 'marks': {}, 'prev': None, "
                    f"'restore': {{'out': {out!r}, 'files': {{}}, 'entry': None, 'key': 'export/godot'}}}}")
        r = self.val("r", _crate("R2") + (
            "a_ = G.asset.resolve('#R2')\nL_ = G.ledger.current()\n"
            "h_ = L_.asset(a_.uid).setdefault('history', [])\n"
            f"h_.append({entry(OUTSIDE_DIR)})\n"
            "m1_ = vb.rollback('#R2')\nn1_ = len(h_)\n"
            f"h_[0] = {entry(os.path.join(ALLOWED_DIR, 'exp'))}\n"
            "m2_ = vb.rollback('#R2')\n"
            "r = (m1_, n1_, m2_, len(h_))\n"))
        self.assertIn("refused: ", r[0])
        self.assertIn("not in the allowlist", r[0])
        self.assertEqual(r[1], 1)
        self.assertEqual(r[2], "rollback R2: undid export/godot")
        self.assertEqual(r[3], 0)

    def test_ping_names_the_allowlist(self):
        self.assertIn("| tier files allow 1 dirs", self.c.call("ping")["text"])


class ExportFolderFollowsRecord(BlenderCase):
    ENV = {"VIBEBLEND_TIER": "files", "VIBEBLEND_ALLOW": ALLOWED_DIR}

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.c.call("exec", code=f"bpy.ops.wm.open_mainfile(filepath={SEED!r})")

    def test_recorded_allowed_out_is_not_refused_later(self):
        # the .blend folder is not allowed, but the earlier explicit out was: a later call without out follows it
        r = self.val("r", _crate("W") + (
            "a_ = G.asset.resolve('#W')\nL_ = G.ledger.current()\n"
            f"L_.set_step(a_.uid, 'export/godot', {{'data': {{'out': {os.path.join(ALLOWED_DIR, 'exp')!r}, "
            "'out_explicit': True}})\n"
            "r = vb.export_game('#W', engine='godot')\n"))
        self.assertNotIn("not in the allowlist", r)

    def test_default_folder_outside_is_refused(self):
        r = self.val("r", _crate("V") + "r = vb.export_game('#V', engine='godot')\n")
        self.assertIn("not in the allowlist", r)


class PrefsLive(BlenderCase):
    ENV = {"VIBEBLEND_TIER": "files", "VIBEBLEND_ALLOW": ALLOWED_DIR}

    def test_changed_preference_applies_and_is_reset_while_user_code_runs(self):
        r = self.val("r", PKG + (
            "import types\ng = P.guard\nstub = types.SimpleNamespace(tier='read', allow='*')\n"
            "P._prefs_update(stub, None)\n"                         # user code running: refused, property reset
            "back = (stub.tier, stub.allow == g.state()['allow'] or stub.allow)\n"
            "g._user_depth -= 1\n"                                  # as a click in the window: no user code running
            "try:\n    stub2 = types.SimpleNamespace(tier='scene', allow='*')\n    P._prefs_update(stub2, None)\n"
            "    now = g.state()['tier']\n    stub3 = types.SimpleNamespace(tier='files', allow='*')\n"
            "    P._prefs_update(stub3, None)\n    env_back = g.state()['tier']\nfinally:\n    g._user_depth += 1\n"
            "r = (back[0], now, env_back)\n"))
        self.assertEqual(r, ("files", "scene", "files"))


class RelativePaths(BlenderCase):
    ENV = {"VIBEBLEND_TIER": "files", "VIBEBLEND_ALLOW": ALLOWED_DIR}

    def test_double_slash_paths_follow_the_blend_folder(self):
        self.ex(f"bpy.ops.wm.save_as_mainfile(filepath={os.path.join(ALLOWED_DIR, 'base.blend')!r})")
        self.ex("bpy.ops.wm.save_as_mainfile(filepath='//rel.blend')")                  # allowed folder: fine
        self.assertTrue(os.path.isfile(os.path.join(ALLOWED_DIR, "rel.blend")))
        out = self.ex("bpy.ops.wm.save_as_mainfile(filepath='//../outside/rel.blend')", ok=False)
        self.assertIn("refused: write", out)
        self.assertFalse(os.path.exists(os.path.join(OUTSIDE_DIR, "rel.blend")))


class Log(BlenderCase):
    ENV = {"VIBEBLEND_LOG_DIR": LOG_DIR}

    def test_exec_and_inspect_are_logged(self):
        self.ex("print('hello log')")
        self.c.call("inspect", target="bpy.data.objects")
        rows = self._rows()
        self.assertTrue(any(r["cmd"] == "exec" and "hello log" in r["code"] for r in rows))
        self.assertTrue(any(r["cmd"] == "inspect" for r in rows))

    def test_resource_lookups_are_not_logged(self):
        self.ex("vb.mesh('cube', 'LogProbe')")
        n = len(self._rows())
        self.c.call("resource", kind="object", name="LogProbe")
        self.assertEqual(len(self._rows()), n)

    def _rows(self):
        return _log_rows()


class BadTier(unittest.TestCase):
    def test_bad_env_tier_fails_with_one_clear_line(self):
        from vibeblend.launcher import HEADLESS, find_blender
        exe = os.environ.get("VIBEBLEND_BLENDER") or find_blender()
        r = subprocess.run([exe, "-b", "--factory-startup", "--python", HEADLESS, "--", "--port", "0"],
                           capture_output=True, text=True, timeout=180, env=dict(os.environ, VIBEBLEND_TIER="admin"))
        out = r.stdout + r.stderr
        self.assertNotEqual(r.returncode, 0, out)
        self.assertEqual(out.count("is not a tier (read, scene, files)"), 1, out)
        self.assertNotIn("Traceback", out)


class DefaultTier(BlenderCase):
    def test_default_ping_has_no_tier(self):
        self.assertNotIn("tier", self.c.call("ping")["text"])

    def test_finalize_all_single_string_is_one_target(self):
        r = self.val("vb.finalize_all('#Crate2', budget_s=0)", _crate("Crate2"))
        self.assertTrue(r.startswith("finalize_all 1 assets: "), r)

    def test_default_writes_anywhere(self):
        self.ex(f"open({OUTSIDE!r}, 'w').write('x')")
        self.assertTrue(os.path.exists(OUTSIDE))
        os.remove(OUTSIDE)


if __name__ == "__main__":
    unittest.main()
