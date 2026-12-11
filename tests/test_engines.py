"""Engine host module (no Blender, no engine needed): python -m unittest tests.test_engines -v"""
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
HOSTS = os.path.join(HERE, "..", "src", "vibeblend", "blender_addon", "game", "engines", "hosts.py")


def load_hosts():
    spec = importlib.util.spec_from_file_location("vb_hosts_test", HOSTS)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


H = load_hosts()
ENV_KEYS = ("VIBEBLEND_UE", "VIBEBLEND_GODOT", "VIBEBLEND_ENGINE_HOME", "VIBEBLEND_TEST_BUSY")


def _alive(pid):
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except OSError:
            return False
        return True
    import ctypes
    k = ctypes.windll.kernel32
    h = k.OpenProcess(0x1000, False, pid)
    if not h:
        return False
    code = ctypes.c_ulong()
    k.GetExitCodeProcess(h, ctypes.byref(code))
    k.CloseHandle(h)
    return code.value == 259


class Base(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(os.environ, {})
        self.env.start()
        for k in ENV_KEYS:
            os.environ.pop(k, None)
        self.tmp = tempfile.mkdtemp(prefix="vb engines ")

    def tearDown(self):
        self.env.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)


class Find(Base):
    def _ue_tree(self):
        root = os.path.join(self.tmp, "UE_5.9")
        win = os.path.join(root, "Engine", "Binaries", "Win64")
        os.makedirs(win)
        open(os.path.join(win, "UnrealEditor-Cmd.exe"), "w").close()
        os.makedirs(os.path.join(root, "Engine", "Build"))
        with open(os.path.join(root, "Engine", "Build", "Build.version"), "w") as f:
            json.dump({"MajorVersion": 5, "MinorVersion": 9, "PatchVersion": 0}, f)
        return root, os.path.join(win, "UnrealEditor-Cmd.exe")

    def test_find_unreal_env(self):
        root, exe = self._ue_tree()
        for value in (root, exe):
            os.environ["VIBEBLEND_UE"] = value
            ue = H.find_unreal()
            self.assertEqual((ue["version"], os.path.normcase(ue["cmd"])), ("5.9.0", os.path.normcase(exe)))

    def test_find_unreal_env_invalid(self):
        os.environ["VIBEBLEND_UE"] = self.tmp
        self.assertIsNone(H.find_unreal())

    def test_find_godot_env_missing(self):
        os.environ["VIBEBLEND_GODOT"] = os.path.join(self.tmp, "nope.exe")
        self.assertIsNone(H.find_godot())

    def test_find_godot_version_from_name(self):
        exe = os.path.join(self.tmp, "Godot_v4.7.2-stable_win64.exe")
        open(exe, "w").close()
        open(os.path.join(self.tmp, "Godot_v4.7.2-stable_win64_console.exe"), "w").close()
        os.environ["VIBEBLEND_GODOT"] = os.path.join(self.tmp, "Godot_v4.7.2-stable_win64_console.exe")
        g = H.find_godot()
        self.assertEqual((g["version"], os.path.basename(g["exe"])), ("4.7.2", "Godot_v4.7.2-stable_win64.exe"))

    def test_find_godot_own_copy(self):
        # after one run with VIBEBLEND_GODOT, VibeBlend's own copy is found without the variable
        os.environ["VIBEBLEND_ENGINE_HOME"] = self.tmp
        d = os.path.join(self.tmp, "godot-4.7.2")
        os.makedirs(d)
        open(os.path.join(d, "Godot_v4.7.2-stable_win64.exe"), "w").close()
        with mock.patch.object(H, "_drives", return_value=[]):
            g = H.find_godot()
        self.assertEqual(g["version"], "4.7.2")

    def test_busy_test_hook(self):
        os.environ["VIBEBLEND_TEST_BUSY"] = "1"
        self.assertEqual(H.busy(), "user busy (test)")

    def test_busy_fake_engine_ignores_desktop(self):
        # runs with a fake engine are tests: the hook makes them busy, never the desktop of a user who plays
        def game(p):
            p._obj.value = 3  # QUNS_RUNNING_D3D_FULL_SCREEN
            return 0
        with mock.patch.object(H.os, "name", "nt"), mock.patch("ctypes.windll", create=True) as w:
            w.shell32.SHQueryUserNotificationState.side_effect = game
            self.assertEqual((H.busy(), H.busy(real=False)), ("user busy (fullscreen game)", None))
            os.environ["VIBEBLEND_TEST_BUSY"] = "1"
            self.assertEqual(H.busy(real=False), "user busy (test)")


class RunHidden(Base):
    def test_run_hidden_exit_code(self):
        r = H.run_hidden([sys.executable, "-c", "import sys; sys.exit(3)"], timeout=60)
        self.assertEqual((r["rc"], r["timed_out"], r["fg_changes"]), (3, False, 0))

    def test_run_hidden_env_and_log(self):
        log = os.path.join(self.tmp, "run log.txt")
        r = H.run_hidden([sys.executable, "-c", "import os; print('got', os.environ['VB_X'])"], timeout=60,
                         env={"VB_X": "ÄÖ 42"}, log=log)
        self.assertEqual(r["rc"], 0)
        with open(log, encoding="utf-8", errors="replace") as f:
            self.assertIn("got", f.read())

    def test_run_hidden_timeout_kills(self):
        pidfile = os.path.join(self.tmp, "pid.txt")
        child = ("import subprocess, sys, time\n"
                 "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
                 f"open({pidfile!r}, 'w').write(str(p.pid))\n"
                 "time.sleep(60)\n")
        t0 = time.time()
        r = H.run_hidden([sys.executable, "-c", child], timeout=4)
        self.assertTrue(r["timed_out"])
        self.assertLess(time.time() - t0, 20)
        with open(pidfile) as f:
            grandchild = int(f.read())
        for _ in range(50):
            if not _alive(grandchild):
                break
            time.sleep(0.1)
        self.assertFalse(_alive(grandchild))

    def test_run_hidden_stop_kills(self):
        # vb.cancel or a replacing job: the stop callback ends the run (and its children) long before the timeout
        t0 = time.time()
        r = H.run_hidden([sys.executable, "-c", "import time; time.sleep(60)"], timeout=60,
                         stop=lambda: time.time() - t0 > 1.0)
        self.assertTrue(r["stopped"])
        self.assertFalse(r["timed_out"])
        self.assertLess(time.time() - t0, 10)


class Checks(Base):
    def test_busy_test_hook_after(self):
        os.environ["VIBEBLEND_TEST_BUSY"] = "after:1"  # free at the first check, busy from the second on
        h = load_hosts()
        self.assertEqual((h.busy(), h.busy(), h.busy()), (None, "user busy (test)", "user busy (test)"))

    def test_error_line(self):
        tb = 'Traceback (most recent call last):\n  File "ue_verify.py", line 9\n    x()\nAttributeError: no x\n\n'
        self.assertEqual(H.error_line({"error": tb, "log": "C:/l.log"}), "AttributeError: no x (log: C:/l.log)")
        self.assertEqual(H.error_line({"error": "ended without a report (exit code 3); log: C:/l.log", "log": "x"}),
                         "ended without a report (exit code 3); log: C:/l.log")

    def test_render_blocked(self):
        self.assertEqual(H.render_blocked("godot", "posix"), "no hidden desktop")  # Godot renders in a window
        self.assertIsNone(H.render_blocked("godot", "nt"))
        self.assertIsNone(H.render_blocked("unreal", "posix"))  # commandlet rendering has no window

    def test_make_job_several_texsets(self):
        man = {"exports": {"unreal/u1": {"asset": "Crate", "asset_uid": "u1", "export": {"digest": "d"},
                                         "meshes": {"m": {"name": "SM_Crate", "files": {"SM_Crate.fbx": "h"},
                                                          "install": [1] * 16}},
                                         "textures": {f"T_Crate_{m}.png": "h" for m in
                                                      ("BaseColor", "ORM", "Normal_DX", "trim_BaseColor",
                                                       "trim_ORM", "trim_Normal_DX")}}}}
        with open(os.path.join(self.tmp, "manifest.json"), "w") as f:
            json.dump(man, f)
        with open(H.make_job("unreal", self.tmp, os.path.join(self.tmp, "out")), encoding="utf-8") as f:
            job = json.load(f)
        self.assertEqual(job["texsets"], {t: {k: f"T_Crate_{p}{k if k != 'Normal' else 'Normal_DX'}.png"
                                              for k in ("BaseColor", "ORM", "Normal")}
                                          for t, p in (("main", ""), ("trim", "trim_"))})
        self.assertEqual(job["textures"], job["texsets"]["main"])
        self.assertEqual(H.texture_sets("Crate", ["T_Crate_Normal.png", "T_Crate_Normal_DX.png",
                                                  "T_Crate_a_b_ORM.png", "T_Other_ORM.png"], "godot"),
                         {"main": {"Normal": "T_Crate_Normal.png"}, "a_b": {"ORM": "T_Crate_a_b_ORM.png"}})

    def test_make_job_optional_maps_and_scales(self):
        man = {"exports": {"unreal/u1": {"asset": "Crate", "asset_uid": "u1", "export": {"digest": "d"},
                                         "meshes": {"m": {"name": "SM_Crate", "files": {"SM_Crate.fbx": "h"},
                                                          "install": [1] * 16}},
                                         "textures": {f"T_Crate_{m}.png": "h" for m in
                                                      ("BaseColor", "Emissive", "Height", "lamp_Emissive")},
                                         "texture_scales": {"main": {"emission": 3.0, "height_m": 0.004}}}}}
        with open(os.path.join(self.tmp, "manifest.json"), "w") as f:
            json.dump(man, f)
        with open(H.make_job("unreal", self.tmp, os.path.join(self.tmp, "out")), encoding="utf-8") as f:
            job = json.load(f)
        self.assertEqual(job["texsets"], {"main": {"BaseColor": "T_Crate_BaseColor.png",
                                                   "Emissive": "T_Crate_Emissive.png", "Height": "T_Crate_Height.png"},
                                          "lamp": {"Emissive": "T_Crate_lamp_Emissive.png"}})
        self.assertEqual(job["scales"], {"main": {"emission": 3.0, "height_m": 0.004}})
        self.assertFalse(job["nanite"])
        man["exports"]["unreal/u1"]["nanite"] = True  # profile nanite=True: the import builds Nanite
        with open(os.path.join(self.tmp, "manifest.json"), "w") as f:
            json.dump(man, f)
        with open(H.make_job("unreal", self.tmp, os.path.join(self.tmp, "out")), encoding="utf-8") as f:
            self.assertTrue(json.load(f)["nanite"])

    def test_make_job_base_fbx_with_lods(self):
        lods = [{"name": "SM_Crate_LOD1", "tris": 50, "screen": 0.4}]
        man = {"exports": {"unreal/u1": {"asset": "Crate", "asset_uid": "u1", "export": {"digest": "d"},
                                         "meshes": {"m": {"name": "SM_Crate", "install": [1] * 16,
                                                          "files": {"SM_Crate_LOD1.fbx": "h", "SM_Crate.fbx": "h"},
                                                          "expect": {"tris": 100, "lods": lods}}},
                                         "textures": {}}}}
        with open(os.path.join(self.tmp, "manifest.json"), "w") as f:
            json.dump(man, f)
        with open(H.make_job("unreal", self.tmp, os.path.join(self.tmp, "out")), encoding="utf-8") as f:
            m = json.load(f)["meshes"][0]
        self.assertEqual((m["file"], m["expect"]["lods"]), ("SM_Crate.fbx", lods))


class Projects(Base):
    def test_ensure_godot_copies_with_sc(self):
        os.environ["VIBEBLEND_ENGINE_HOME"] = os.path.join(self.tmp, "home")
        src = os.path.join(self.tmp, "src")
        os.makedirs(src)
        with open(os.path.join(src, "Godot_v4.7.2-stable_win64.exe"), "wb") as f:
            f.write(b"fake godot")
        g = H.ensure_godot({"exe": os.path.join(src, "Godot_v4.7.2-stable_win64.exe"), "console": None,
                            "version": "4.7.2"})
        d = os.path.join(os.environ["VIBEBLEND_ENGINE_HOME"], "godot-4.7.2")
        self.assertEqual(os.path.dirname(g["exe"]), d)
        self.assertTrue(os.path.isfile(os.path.join(d, "._sc_")))
        self.assertTrue(os.path.isfile(os.path.join(g["project"], "project.godot")))
        self.assertTrue(os.path.isfile(os.path.join(g["project"], "vibeblend", "vb_post_import.gd")))

    def test_unreal_prepared(self):
        os.environ["VIBEBLEND_ENGINE_HOME"] = os.path.join(self.tmp, "home")
        ue = {"cmd": "x", "version": "5.9.0", "root": "x"}
        self.assertFalse(H.unreal_prepared(ue))  # no master material yet: the first run compiles shaders
        master = os.path.join(os.path.dirname(H.ensure_unreal_project(ue)), "Content", "VibeBlend", "M_VB_Master.uasset")
        os.makedirs(os.path.dirname(master))
        open(master, "wb").close()
        self.assertFalse(H.unreal_prepared(ue))  # a master without its revision note is upgraded first
        with open(os.path.join(os.path.dirname(master), "vb_master_rev.txt"), "w", encoding="utf-8") as f:
            f.write(str(H.MASTER_REV))
        self.assertTrue(H.unreal_prepared(ue))

    def test_ensure_unreal_project_ini(self):
        os.environ["VIBEBLEND_ENGINE_HOME"] = os.path.join(self.tmp, "home")
        p = H.ensure_unreal_project({"cmd": "x", "version": "5.9.0", "root": "x"})
        self.assertTrue(p.endswith(os.path.join("ue-5.9", "VBVerify", "VBVerify.uproject")))
        with open(p) as f:
            up = json.load(f)
        self.assertIn("PythonScriptPlugin", [x["Name"] for x in up["Plugins"]])
        with open(os.path.join(os.path.dirname(p), "Config", "DefaultEngine.ini")) as f:
            ini = f.read()
        for line in ("r.DynamicGlobalIlluminationMethod=0", "r.ReflectionMethod=0", "r.AntiAliasingMethod=0",
                     "r.Shadow.Virtual.Enable=0", "r.DefaultFeature.AutoExposure=False"):
            self.assertIn(line, ini)


class UnrealCmd(Base):
    def cmd_for(self, **job):
        proj = os.path.join(self.tmp, "P", "P.uproject")
        out = os.path.join(self.tmp, "out")
        os.makedirs(os.path.dirname(proj), exist_ok=True)
        os.makedirs(out, exist_ok=True)
        path = os.path.join(out, "job.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(dict({"out": out, "project": proj, "render": False, "save": False}, **job), f)
        seen = []

        def fake(cmd, timeout, env=None, **kw):
            seen.append(cmd)
            return {"rc": 1, "timed_out": False, "s": 0.0, "fg_changes": 0}
        with mock.patch.object(H, "run_hidden", fake):
            H.run_unreal(path, ue={"cmd": "UE.exe", "version": "5.9.0", "root": self.tmp})
        return seen[0], proj

    def test_unreal_rhi_for_materials(self):
        cmd, proj = self.cmd_for()
        self.assertIn("-AllowCommandletRendering", cmd)  # no master material yet: compiling it needs an RHI
        master = os.path.join(os.path.dirname(proj), "Content", "VibeBlend", "M_VB_Master.uasset")
        os.makedirs(os.path.dirname(master))
        open(master, "wb").close()
        # a master from before the current revision is upgraded: that compiles, so the run needs an RHI
        self.assertIn("-AllowCommandletRendering", self.cmd_for()[0])
        rev = os.path.join(os.path.dirname(master), "vb_master_rev.txt")
        with open(rev, "w", encoding="utf-8") as f:
            f.write(str(H.MASTER_REV - 1))
        self.assertIn("-AllowCommandletRendering", self.cmd_for()[0])
        with open(rev, "w", encoding="utf-8") as f:
            f.write(str(H.MASTER_REV))
        self.assertIn("-nullrhi", self.cmd_for()[0])
        self.assertIn("-AllowCommandletRendering", self.cmd_for(save=True)[0])  # an import compiles its instances
        self.assertIn("-AllowCommandletRendering", self.cmd_for(render=True, views=[{}])[0])

    def test_a_run_with_a_renderer_notes_the_master_revision(self):
        proj = os.path.join(self.tmp, "P", "P.uproject")
        master = os.path.join(os.path.dirname(proj), "Content", "VibeBlend", "M_VB_Master.uasset")
        os.makedirs(os.path.dirname(master))
        open(master, "wb").close()
        with mock.patch.object(H, "_report", lambda out, run, log: {"meta": {"result": "pass"}}):
            self.cmd_for()
        self.assertIn("-nullrhi", self.cmd_for()[0])   # noted: the next check-only run goes without a renderer


class ProjectLock(Base):
    def dead_pid(self):
        import subprocess
        p = subprocess.Popen([sys.executable, "-c", "pass"])
        p.wait()
        return p.pid

    def write_lock(self, d, pid, host=None, age=0.0):
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, H.LOCK_NAME)
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"pid": pid, "host": host or H._hostname(), "t": time.time() - age}, f)
        if age:
            os.utime(path, (time.time() - age, time.time() - age))
        return path

    def test_lock_held_and_released(self):
        d = os.path.join(self.tmp, "P")
        with H.project_lock(d) as path:
            self.assertTrue(os.path.isfile(path))
            with self.assertRaises(H.ProjectBusy) as cm:
                with H.project_lock(d, wait=0):
                    pass
            self.assertIn(f"pid {os.getpid()}", str(cm.exception))
        self.assertFalse(os.path.exists(path))

    def test_lock_of_a_gone_process_is_taken_over(self):
        d = os.path.join(self.tmp, "P")
        self.write_lock(d, self.dead_pid())
        with H.project_lock(d, wait=0) as path:
            with open(path, encoding="utf-8") as f:
                self.assertEqual(json.load(f)["pid"], os.getpid())

    def test_lock_of_another_host_waits_until_stale(self):
        d = os.path.join(self.tmp, "P")
        self.write_lock(d, self.dead_pid(), host="other-pc")  # its pid cannot be asked: only the age counts
        with self.assertRaises(H.ProjectBusy):
            with H.project_lock(d, wait=0):
                pass
        self.write_lock(d, 1, host="other-pc", age=H.LOCK_STALE + 60)
        with H.project_lock(d, wait=0):
            pass

    def test_cancel_ends_the_wait(self):
        d = os.path.join(self.tmp, "P")
        self.write_lock(d, os.getpid())
        t0 = time.time()
        with self.assertRaises(H.ProjectBusy) as cm:
            with H.project_lock(d, wait=60, stop=lambda: True):
                pass
        self.assertIn("cancelled", str(cm.exception))
        self.assertLess(time.time() - t0, 5)

    def test_busy_project_gives_an_error_report(self):
        proj = os.path.join(self.tmp, "P", "P.uproject")
        out = os.path.join(self.tmp, "out")
        os.makedirs(out, exist_ok=True)
        self.write_lock(os.path.dirname(proj), os.getpid())
        path = os.path.join(out, "job.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"out": out, "project": proj, "render": False, "save": False}, f)
        with mock.patch.object(H, "LOCK_WAIT", 0), mock.patch.object(H, "run_hidden", None):
            rep = H.run_unreal(path, ue={"cmd": "UE.exe", "version": "5.9.0", "root": self.tmp})
        self.assertIn("engine project busy", rep["error"])
        self.assertIn("engine project busy", H.error_line(rep))


class Cli(Base):
    def cli(self, *args):
        import contextlib
        import io
        sys.path.insert(0, os.path.join(HERE, "..", "src"))
        from vibeblend import cli
        out = io.StringIO()
        code = 0
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try:
                cli.main(list(args))
            except SystemExit as e:
                code = e.code or 0
        return code, out.getvalue()

    def test_cli_help_lists_imports(self):
        _code, text = self.cli()
        self.assertIn("ue-import", text)
        self.assertIn("godot-import", text)
        code, text = self.cli("ue-import", "--help")
        self.assertEqual(code, 0)
        self.assertIn("--project", text)
        self.assertIn("--dest", text)

    def test_import_cli_bad_paths(self):
        code, text = self.cli("ue-import", self.tmp, "--project", os.path.join(self.tmp, "No.uproject"))
        self.assertEqual((code, text.strip()), (1, f"ue-import: no project {os.path.join(self.tmp, 'No.uproject')}"))
        code, text = self.cli("godot-import", self.tmp, "--project", self.tmp)
        self.assertEqual((code, text.strip()), (1, f"godot-import: no project.godot in {self.tmp}"))
        with open(os.path.join(self.tmp, "project.godot"), "w") as f:
            f.write("config_version=5\n")
        code, text = self.cli("godot-import", self.tmp, "--project", self.tmp)
        self.assertEqual((code, text.strip()), (1, f"godot-import: no manifest.json in {self.tmp}"))

    def projects(self, ue_assoc, godot_features):
        """An export folder with one asset for both engines, a .uproject and a Godot project, and a host module
        whose engine search finds UE 5.9.0 / Godot 4.7.2 (no engine is started: the checks come first)."""
        sys.path.insert(0, os.path.join(HERE, "..", "src"))
        exp = os.path.join(self.tmp, "export")
        os.makedirs(exp)
        with open(os.path.join(exp, "manifest.json"), "w") as f:
            json.dump({"exports": {"unreal/u1": {"asset": "Crate", "asset_uid": "u1"},
                                   "godot/u1": {"asset": "Crate", "asset_uid": "u1"}}}, f)
        up = os.path.join(self.tmp, "G", "G.uproject")
        os.makedirs(os.path.dirname(up))
        with open(up, "w") as f:
            json.dump({"EngineAssociation": ue_assoc, "Plugins": [{"Name": "PythonScriptPlugin", "Enabled": True}]}, f)
        gd = os.path.join(self.tmp, "gd")
        os.makedirs(gd)
        with open(os.path.join(gd, "project.godot"), "w") as f:
            f.write("config_version=5\n\n[application]\n\nconfig/name=\"G\"\n"
                    f"config/features=PackedStringArray({godot_features})\n")
        h = load_hosts()
        h.find_unreal = lambda: {"cmd": "UE.exe", "version": "5.9.0", "root": self.tmp}
        h.find_godot = lambda: {"exe": "godot.exe", "console": None, "version": "4.7.2"}
        h.busy = lambda: None
        h.run_unreal = h.run_godot = None  # a check that lets the run start fails the test with a TypeError
        return exp, up, gd, h

    def test_import_cli_engine_version_must_match(self):
        from vibeblend import cli
        exp, up, gd, h = self.projects("5.8", '"4.6", "Forward Plus"')
        with mock.patch.object(cli, "_hosts", lambda: h):
            code, text = self.cli("ue-import", exp, "--project", up)
            self.assertEqual((code, text.strip()), (1, "ue-import: project is for Unreal 5.8, found 5.9.0 "
                                                       "(set VIBEBLEND_UE)"))
            code, text = self.cli("godot-import", exp, "--project", gd)
            self.assertEqual((code, text.strip()), (1, "godot-import: project is for Godot 4.6, found 4.7.2 "
                                                       "(set VIBEBLEND_GODOT)"))

    def test_import_cli_refuses_while_busy(self):
        from vibeblend import cli
        exp, up, gd, h = self.projects("5.9", '"4.7", "Forward Plus"')
        h.busy = lambda: "user busy (game)"
        with mock.patch.object(cli, "_hosts", lambda: h):
            for cmd, proj in (("ue-import", up), ("godot-import", gd)):
                code, text = self.cli(cmd, exp, "--project", proj)
                self.assertEqual((code, text.strip()), (1, f"{cmd}: user busy (game): nothing imported, run again "
                                                           f"later"))

    def test_import_cli_warn_exits_zero_fail_exits_one(self):
        from vibeblend import cli
        exp, up, gd, h = self.projects("5.9", '"4.7", "Forward Plus"')
        jp = os.path.join(self.tmp, "job.json")
        with open(jp, "w") as f:
            json.dump({"dest": "/Game/VibeBlend/Crate"}, f)
        h.make_job = lambda *a, **k: jp
        for result, want in (("warn", 0), ("fail", 1)):
            h.run_unreal = lambda job, eng, r=result: {"meta": {"result": r, "findings": ["warn: poses unavailable"]}}
            with mock.patch.object(cli, "_hosts", lambda: h):
                code, text = self.cli("ue-import", exp, "--project", up)
            self.assertEqual(code, want, text)
            self.assertIn(f"meta {result} ->", text)
            self.assertIn("warn: poses unavailable", text)


if __name__ == "__main__":
    unittest.main()
