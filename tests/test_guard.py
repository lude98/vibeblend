"""Guard core tests: plain Python, no Blender. Each case runs in a fresh `python -I` subprocess."""
import os
import shutil
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ADDON = os.path.join(ROOT, "src", "vibeblend", "blender_addon")
TMP = os.path.join(ROOT, "tests", ".guard_tmp")
MANAGED = os.path.join(TMP, "managed")
ALLOWED = os.path.join(TMP, "allowed")
OTHER_DIR = os.path.join(TMP, "other")
OUT_FILE = os.path.join(OTHER_DIR, "out.txt")
READ_FILE = os.path.join(OTHER_DIR, "read.txt")


def setUpModule():
    shutil.rmtree(TMP, ignore_errors=True)
    for d in (MANAGED, ALLOWED, OTHER_DIR):
        os.makedirs(d)
    with open(READ_FILE, "w") as f:
        f.write("data")


def tearDownModule():
    shutil.rmtree(TMP, ignore_errors=True)


def guarded(body, tier="scene", allow="", env=None, addon=True):
    """Run body inside guard.user_code() in a fresh interpreter; returns (stdout lines, stderr).

    The body stands in for add-on code (it calls trusted() / add_managed()): it is compiled under a file name inside
    the add-on folder. addon=False compiles it as "<string>", so it is "user code" to those two calls."""
    pre = (f"import importlib.util, json, os, shutil, subprocess, sys\n"
           f"s = importlib.util.spec_from_file_location('guard', {os.path.join(ADDON, 'guard.py')!r})\n"
           "guard = importlib.util.module_from_spec(s)\ns.loader.exec_module(guard)\n"
           f"guard.configure({tier!r}, {allow!r}, managed=[{MANAGED!r}])\n"
           "def tryit(fn):\n"
           "    try:\n        fn()\n        print('ok')\n"
           "    except PermissionError as e:\n        print('refused', e)\n")
    fname = os.path.join(ADDON, "_fake_addon_code.py") if addon else "<string>"
    run = f"exec(compile({body!r}, {fname!r}, 'exec'))\n"
    r = subprocess.run([sys.executable, "-I", "-c", pre + run], capture_output=True, text=True, timeout=60,
                       env=dict(os.environ, **(env or {})))
    return r.stdout.splitlines(), r.stderr


class Guard(unittest.TestCase):
    def test_default_changes_nothing(self):
        out, err = guarded(f"with guard.user_code():\n    tryit(lambda: open({OUT_FILE!r}, 'w').close())\n"
                           "    tryit(lambda: subprocess.run([sys.executable, '-c', 'pass']))\n", tier="files",
                           allow="*")
        self.assertEqual(out, ["ok", "ok"], err)

    def test_scene_tier_writes_only_managed(self):
        out, err = guarded(
            "with guard.user_code() as rec:\n"
            f"    tryit(lambda: open({OUT_FILE!r}, 'w').close())\n"
            f"    tryit(lambda: open(os.path.join({MANAGED!r}, 'x.txt'), 'w').close())\n"
            f"    tryit(lambda: open({READ_FILE!r}).read())\n"
            f"    tryit(lambda: os.remove({READ_FILE!r}))\n"
            "print(len(rec.refused))\n")
        self.assertEqual([ln.split()[0] for ln in out[:4]], ["refused", "ok", "ok", "refused"], err)
        self.assertIn("tier scene", out[0])
        self.assertEqual(out[4], "2")

    def test_files_tier_allowlist_and_processes(self):
        out, err = guarded(
            "with guard.user_code():\n"
            f"    tryit(lambda: open(os.path.join({ALLOWED!r}, 'a.txt'), 'w').close())\n"
            f"    tryit(lambda: open({OUT_FILE!r}, 'w').close())\n"
            f"    tryit(lambda: shutil.rmtree({OTHER_DIR!r}))\n"
            f"    tryit(lambda: os.rename({READ_FILE!r}, os.path.join({ALLOWED!r}, 'b.txt')))\n"
            "    tryit(lambda: subprocess.run([sys.executable, '-c', 'pass']))\n"
            "    with guard.trusted():\n"
            "        tryit(lambda: subprocess.run([sys.executable, '-c', 'pass']))\n", tier="files", allow=ALLOWED)
        self.assertEqual([ln.split()[0] for ln in out], ["ok", "refused", "refused", "refused", "refused", "ok"], err)

    def test_path_spellings(self):
        sneaky = os.path.join(ALLOWED, "..", os.path.basename(OTHER_DIR), "x.txt")
        upper = os.path.join(ALLOWED.upper(), "c.txt") if os.name == "nt" else os.path.join(ALLOWED, "c.txt")
        out, err = guarded(
            "with guard.user_code():\n"
            f"    tryit(lambda: open({sneaky!r}, 'w').close())\n"
            f"    tryit(lambda: open({upper!r}, 'w').close())\n"
            f"    tryit(lambda: open({ALLOWED + os.sep + 'd.txt'!r}, 'w').close())\n",
            tier="files", allow=ALLOWED + os.sep)
        self.assertEqual([ln.split()[0] for ln in out], ["refused", "ok", "ok"], err)

    def test_hook_off_after_an_exception(self):
        out, err = guarded(
            "try:\n    with guard.user_code():\n        raise ValueError('user bug')\n"
            "except ValueError:\n    pass\n"
            f"tryit(lambda: open({OUT_FILE!r}, 'w').close())\n")
        self.assertEqual(out, ["ok"], err)

    def test_configure_inside_user_code_is_refused(self):
        out, err = guarded("with guard.user_code():\n    tryit(lambda: guard.configure('files', '*'))\n")
        self.assertEqual(out[0].split()[0], "refused", err)

    def test_require_and_ops_check(self):
        out, err = guarded(
            "print(guard.require('files', 'export Crate'))\n"
            "print(guard.require('scene', 'texture Crate'))\n"
            f"print(guard.ops_check('export_scene.fbx', {OUT_FILE!r}))\n"
            f"print(guard.ops_check('export_scene.fbx', os.path.join({MANAGED!r}, 'a.fbx')))\n"
            "print(guard.ops_check('wm.open_mainfile', None))\n")
        self.assertEqual(out[0], "export Crate: refused: tier scene, needs files (VIBEBLEND_TIER)", err)
        self.assertEqual(out[1], "None")
        self.assertTrue(out[2].startswith("refused: write"), out)
        self.assertEqual(out[3:], ["None", "None"])

    def test_log_dir_rule_and_managed(self):
        out, err = guarded(
            "print(guard.log_dir())\n"
            "print(guard._norm(guard.log_dir()) in [guard._norm(m) for m in guard._default_managed()])\n",
            env={"VIBEBLEND_LOG_DIR": os.path.join(TMP, "logs")})
        self.assertEqual(out, [os.path.join(TMP, "logs"), "True"], err)
        out, err = guarded("print(guard.log_dir())\n", env={"VIBEBLEND_LOG_DIR": "", "LOCALAPPDATA": "X:\\L"})
        if os.name == "nt":
            self.assertEqual(out, [os.path.join("X:\\L", "vibeblend", "logs")], err)
        else:
            self.assertTrue(out[0].endswith(os.path.join(".local", "state", "vibeblend", "logs")), out)

    def test_import_bytecode_is_no_refusal(self):
        mods = os.path.join(OTHER_DIR, "mods")
        os.makedirs(mods, exist_ok=True)
        with open(os.path.join(mods, "guard_probe_mod.py"), "w") as f:
            f.write("X = 1\n")
        out, err = guarded(
            f"sys.path.insert(0, {mods!r})\n"
            "with guard.user_code() as rec:\n"
            "    import guard_probe_mod\n"
            "print(guard_probe_mod.X, rec.refused)\n")
        self.assertEqual(out, ["1 []"], err)

    def test_pycache_name_is_no_exemption(self):
        pyc_dir = os.path.join(OTHER_DIR, "__pycache__")
        os.makedirs(pyc_dir, exist_ok=True)
        os.makedirs(os.path.join(OTHER_DIR, "new"), exist_ok=True)       # the parent exists: only the name is probed
        out, err = guarded(
            "with guard.user_code() as rec:\n"
            f"    tryit(lambda: os.mkdir(os.path.join({OTHER_DIR!r}, 'new', '__pycache__')))\n"
            f"    tryit(lambda: open(os.path.join({pyc_dir!r}, 'x.pyc'), 'wb').close())\n"
            "print(len(rec.refused))\n")
        self.assertEqual([ln.split()[0] for ln in out[:2]], ["refused", "refused"], err)
        self.assertEqual(out[2], "2")
        self.assertFalse(os.path.exists(os.path.join(OTHER_DIR, "new", "__pycache__")))

    def test_write_through_a_symlink_is_refused(self):
        link = os.path.join(MANAGED, "link_out")
        probe = os.path.join(TMP, "probe_link")
        try:
            os.symlink(OTHER_DIR, probe, target_is_directory=True)       # outside user_code: needs the right itself
        except (OSError, NotImplementedError) as e:
            self.skipTest("no symlink right on this machine: %s" % e)
        os.remove(probe)
        target = os.path.join(OTHER_DIR, "via_link.txt")
        try:
            out, err = guarded(
                "with guard.user_code() as rec:\n"
                f"    tryit(lambda: os.symlink({OTHER_DIR!r}, {link!r}, target_is_directory=True))\n"
                f"    tryit(lambda: open(os.path.join({link!r}, 'via_link.txt'), 'w').close())\n"
                "print(len(rec.refused))\n")
            self.assertEqual([ln.split()[0] for ln in out[:2]], ["ok", "refused"], err)
            self.assertEqual(out[2], "1")
            self.assertFalse(os.path.exists(target))
        finally:
            if os.path.islink(link):
                os.remove(link)
            elif os.path.isdir(link):
                os.rmdir(link)

    def test_configure_from_a_worker_thread_is_refused(self):
        out, err = guarded(
            "import threading\nres = []\n"
            "def work():\n"
            "    try:\n        guard.configure('files', '*')\n        res.append('lifted')\n"
            "    except PermissionError:\n        res.append('refused')\n"
            "with guard.user_code():\n"
            "    t = threading.Thread(target=work)\n    t.start()\n    t.join()\n"
            "print(res[0], guard.is_default())\n")
        self.assertEqual(out, ["refused False"], err)

    def test_managed_defaults_are_a_snapshot(self):
        out, err = guarded(
            "import tempfile\n"
            "guard.configure('scene', '')\n"
            "with guard.user_code() as rec:\n"
            f"    os.environ['VIBEBLEND_CACHE'] = {OTHER_DIR!r}\n"
            f"    tempfile.tempdir = {OTHER_DIR!r}\n"
            f"    tryit(lambda: open({OUT_FILE!r}, 'w').close())\n"
            "print(len(rec.refused))\n")
        self.assertEqual([out[0].split()[0], out[-1]], ["refused", "1"], err)
        out, err = guarded(
            "import tempfile\n"
            f"guard.add_managed({ALLOWED!r})\n"
            f"os.environ['VIBEBLEND_CACHE'] = {OTHER_DIR!r}\n"
            f"tempfile.tempdir = {OTHER_DIR!r}\n"
            f"print(guard._norm({OTHER_DIR!r}) in guard._managed())\n")
        self.assertEqual(out, ["False"], err)

    def test_star_among_paths_means_everything(self):
        out, err = guarded(
            "print(guard.state()['allow'], guard.is_default())\n"
            "with guard.user_code():\n"
            f"    tryit(lambda: open({OUT_FILE!r}, 'w').close())\n", tier="files",
            allow="*" + os.pathsep + ALLOWED)
        self.assertEqual(out, ["* True", "ok"], err)

    def test_dont_write_bytecode_restored(self):
        out, err = guarded(
            "print(sys.dont_write_bytecode)\n"
            "with guard.user_code():\n"
            "    print(sys.dont_write_bytecode)\n"
            "    with guard.user_code():\n        pass\n"
            "    print(sys.dont_write_bytecode)\n"
            "print(sys.dont_write_bytecode)\n"
            "try:\n    with guard.user_code():\n        raise ValueError('x')\n"
            "except ValueError:\n    pass\n"
            "print(sys.dont_write_bytecode)\n", env={"PYTHONDONTWRITEBYTECODE": ""})
        self.assertEqual(out, ["False", "True", "True", "False", "False"], err)

    @unittest.skipUnless(os.name == "nt", "spawn start method is Windows-specific")
    def test_multiprocessing_start_is_refused(self):
        out, err = guarded(
            "import multiprocessing\n"
            "with guard.user_code() as rec:\n"
            "    tryit(lambda: multiprocessing.get_context('spawn').Process(target=print).start())\n"
            "print(len(rec.refused))\n")
        self.assertEqual(out[0].split()[0], "refused", err)
        self.assertEqual(out[-1], "1")

    def test_resolve_dir_fd(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("guard_t", os.path.join(ADDON, "guard.py"))
        g = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(g)
        base = os.path.abspath(os.sep + "base")
        self.assertEqual(g._resolve("x", 5, fd_path=lambda fd: base), os.path.join(base, "x"))
        self.assertIsNone(g._resolve("x", 5, fd_path=lambda fd: None))
        self.assertEqual(g._resolve("x", None), "x")
        self.assertEqual(g._resolve("x", -1), "x")
        absolute = os.path.abspath("y")
        self.assertEqual(g._resolve(absolute, 5, fd_path=lambda fd: None), absolute)

    @unittest.skipIf(os.name == "nt", "dir_fd is POSIX only")
    def test_dir_fd_relative_operations(self):
        out, err = guarded(
            f"fd_ok = os.open({MANAGED!r}, os.O_RDONLY)\n"
            f"fd_bad = os.open({OTHER_DIR!r}, os.O_RDONLY)\n"
            "with guard.user_code() as rec:\n"
            "    tryit(lambda: os.mkdir('sub', dir_fd=fd_ok))\n"
            "    tryit(lambda: os.rmdir('sub', dir_fd=fd_ok))\n"
            "    tryit(lambda: os.mkdir('sub', dir_fd=fd_bad))\n"
            f"    tryit(lambda: shutil.rmtree(os.path.join({MANAGED!r}, 'nothing'), ignore_errors=True))\n"
            "print(len(rec.refused))\n")
        self.assertEqual([ln.split()[0] for ln in out[:4]], ["ok", "ok", "refused", "ok"], err)
        self.assertEqual(out[4], "1")

    def test_trusted_and_add_managed_refuse_user_code(self):
        body = ("with guard.user_code() as rec:\n"
                "    def f():\n        with guard.trusted():\n            pass\n"
                "    tryit(f)\n"
                f"    tryit(lambda: guard.add_managed({OTHER_DIR!r}))\n"
                "print(len(rec.refused), guard._norm(" + repr(OTHER_DIR) + ") in guard._managed())\n")
        out, err = guarded(body, addon=False)
        self.assertEqual([ln.split()[0] for ln in out[:2]], ["refused", "refused"], err)
        self.assertEqual(out[2], "2 False")
        out, err = guarded(body, addon=True)             # add-on code keeps working
        self.assertEqual(out, ["ok", "ok", "0 True"], err)

    def test_trusted_refuses_user_code_at_the_default_tier_too(self):
        out, err = guarded("with guard.user_code():\n    tryit(lambda: guard.add_managed(%r))\n" % OTHER_DIR,
                           tier="files", allow="*", addon=False)
        self.assertEqual(out[0].split()[0], "refused", err)
        out, err = guarded("with guard.trusted():\n    print('ok')\n", tier="files", allow="*", addon=False)
        self.assertIn("PermissionError", err)

    def test_working_folder_is_no_add_on_folder(self):
        body = ("os.chdir(%r)\nwith guard.user_code():\n    def f():\n        with guard.trusted():\n"
                "            pass\n    tryit(f)\n" % ADDON)
        out, err = guarded(body, addon=False)
        self.assertEqual(out[0].split()[0], "refused", err)

    def test_log_folder_is_captured_at_configure(self):
        out, err = guarded("os.environ['VIBEBLEND_LOG_DIR'] = %r\nprint(guard.logs_folder())\n" % OTHER_DIR,
                           env={"VIBEBLEND_LOG_DIR": os.path.join(TMP, "logs")})
        self.assertEqual(out, [os.path.join(TMP, "logs")], err)

    def test_checked_operators(self):
        out, err = guarded("print(guard.checked('wm.save_mainfile'), guard.checked('import_scene.fbx'), "
                           "guard.checked('render.opengl'), guard.checked('mesh.primitive_cube_add'))\n")
        self.assertEqual(out, ["True True True False"], err)

    def test_file_loading_and_setup_writers(self):
        loads = ("wm.read_homefile", "wm.read_factory_settings", "wm.revert_mainfile", "wm.recover_last_session",
                 "wm.recover_auto_save")
        out, err = guarded("print([guard.ops_check(o, None) for o in %r])\n" % (loads,), tier="read")
        self.assertTrue(all("needs scene" in x for x in eval(out[0])), (out, err))
        out, err = guarded("print([guard.ops_check(o, None) for o in %r])\n" % (loads,), tier="scene")
        self.assertEqual(out, [str([None] * 5)], err)
        out, err = guarded("print(guard.ops_check('wm.save_homefile', None), guard.ops_check('wm.save_userpref', None))\n")
        self.assertEqual(out[0].count("needs files"), 2, (out, err))
        out, err = guarded("print(guard.ops_check('wm.save_homefile', None))\n", tier="files", allow="*")
        self.assertEqual(out, ["None"], err)
        out, err = guarded("print([guard.ops_check(o, %r) for o in ('text.save_as', 'screen.screenshot_area', "
                           "'sound.mixdown')])\n" % OUT_FILE)
        self.assertEqual(out[0].count("refused: write"), 3, (out, err))

    def test_log_switch_is_captured_at_configure(self):
        out, err = guarded("os.environ['VIBEBLEND_LOG'] = '1'\nprint(guard.log_enabled())\n",
                           env={"VIBEBLEND_LOG": "0"})
        self.assertEqual(out, ["False"], err)
        out, err = guarded("os.environ['VIBEBLEND_LOG'] = '0'\nprint(guard.log_enabled())\n",
                           env={"VIBEBLEND_LOG": "1"})
        self.assertEqual(out, ["True"], err)

    def test_opengl_write_is_checked(self):
        out, err = guarded(f"print(guard.ops_check('render.opengl', {OUT_FILE!r}))\n")
        self.assertIn("refused: write", out[0], err)

    def test_default_user_code_leaves_bytecode_flag_alone(self):
        out, err = guarded("seen = []\nwith guard.user_code():\n    seen.append(sys.dont_write_bytecode)\n"
                           "print(seen)\n", tier="files", allow="*")
        self.assertEqual(out, ["[False]"], err)
        out, err = guarded("with guard.user_code():\n    print(sys.dont_write_bytecode)\n")
        self.assertEqual(out, ["True"], err)

    def test_check_env(self):
        out, err = guarded("guard.check_env()\nprint('not reached')\n", env={"VIBEBLEND_TIER": "admin"})
        self.assertEqual(out, [])
        self.assertIn("ValueError: VIBEBLEND_TIER", err)
        self.assertIn("read, scene, files", err)
        out, err = guarded("guard.check_env()\nprint('fine')\n", env={"VIBEBLEND_TIER": "scene"})
        self.assertEqual(out, ["fine"], err)

    def test_bad_tier(self):
        out, err = guarded("tryit(lambda: None)\n", tier="admin")
        self.assertIn("ValueError", err)
        self.assertIn("read, scene, files", err)


if __name__ == "__main__":
    unittest.main()
