"""Windows and macOS behaviour, simulated on any OS: python -m unittest tests.test_platform -v

Pure Python except the cases marked 'bpy' (they run a short script in VIBEBLEND_PYTHON, a python with the bpy module,
or in the Blender that VibeBlend finds; skipped without either)."""
import ctypes
import ctypes.wintypes  # noqa: F401  (imported here, not first under a patched os.name)
import errno
import glob
import importlib.util
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src")
ADDON = os.path.join(SRC, "vibeblend", "blender_addon")
sys.path.insert(0, SRC)

from vibeblend import cli, launcher  # noqa: E402

VB = os.path.join(ROOT, "skills", "blender", "scripts", "vb")
GLOB = glob.glob
SH = shutil.which("sh") if os.name != "nt" else None


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _script(d, name, body):
    p = os.path.join(d, name)
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write("#!/bin/sh\n" + body + "\n")
    os.chmod(p, 0o755)
    return p


# ---------------------------------------------------------------- the sh wrapper (Claude Code's shell on Windows)
@unittest.skipUnless(SH, "needs a POSIX sh")
class Wrapper(unittest.TestCase):
    def setUp(self):
        self.bin = tempfile.mkdtemp(prefix="vb bin ")
        self.addCleanup(shutil.rmtree, self.bin, True)
        # Windows: python3 is the Microsoft Store placeholder; it prints a hint and exits with 9009
        _script(self.bin, "python3", 'echo "Python was not found; run without arguments to install from the '
                                     'Microsoft Store" >&2\nexit 9009')

    def run_vb(self, *args, **env):
        e = dict(os.environ, PATH=self.bin + os.pathsep + os.environ.get("PATH", ""))
        e.pop("PYTHONPATH", None)
        e.update(env)
        return subprocess.run([SH, VB, *args], capture_output=True, env=e, timeout=60)

    def test_store_placeholder_is_skipped(self):
        os.symlink(sys.executable, os.path.join(self.bin, "python"))
        r = self.run_vb("--version")
        self.assertEqual(r.returncode, 0, r.stderr.decode(errors="replace"))
        self.assertEqual(r.stdout.decode().strip(), cli.__version__)

    def test_windows_python_gets_a_windows_pythonpath(self):
        # Git Bash: a Windows python (os.name 'nt') needs C:\...\src and ';' (cygpath converts the checkout path)
        _script(self.bin, "python", 'case "$2" in *os.name*) printf nt; exit 0;; esac\nprintf "%s" "$PYTHONPATH"')
        _script(self.bin, "cygpath", 'printf "%s" "C:\\\\vb\\\\src"')
        r = self.run_vb("status", PYTHONPATH="D:\\lib")
        self.assertEqual(r.returncode, 0, r.stderr.decode(errors="replace"))
        self.assertEqual(r.stdout.decode(), "C:\\vb\\src;D:\\lib")

    def test_posix_pythonpath_unchanged(self):
        _script(self.bin, "python", 'case "$2" in *os.name*) printf posix; exit 0;; esac\nprintf "%s" "$PYTHONPATH"')
        _script(self.bin, "cygpath", "exit 1")  # must not be used for a POSIX python
        r = self.run_vb("status", PYTHONPATH="/lib")
        self.assertEqual(r.stdout.decode(), os.path.join(ROOT, "src") + ":/lib")

    def test_line_endings(self):
        # Git for Windows checks text out with CRLF by default: the sh script must stay LF, the batch file CRLF
        with open(VB, "rb") as f:
            self.assertNotIn(b"\r", f.read())
        if shutil.which("git") is None or not os.path.isdir(os.path.join(ROOT, ".git")) and \
                not os.path.isfile(os.path.join(ROOT, ".git")):
            self.skipTest("no git checkout")
        out = subprocess.run(["git", "check-attr", "eol", "--", "skills/blender/scripts/vb",
                              "skills/blender/scripts/vb.cmd"], cwd=ROOT, capture_output=True, text=True).stdout
        self.assertIn("skills/blender/scripts/vb: eol: lf", out)
        self.assertIn("skills/blender/scripts/vb.cmd: eol: crlf", out)


# ---------------------------------------------------------------- CLI text through a cp1252 pipe
class FakeBlender:
    """Line-JSON server answering like the add-on: ping, and exec with a fixed text (records the code)."""

    def __init__(self, text):
        self.text, self.codes = text, []
        self.srv = socket.create_server(("127.0.0.1", 0))
        self.port = self.srv.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while True:
            try:
                c, _ = self.srv.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(c,), daemon=True).start()

    def _serve(self, c):
        buf = b""
        with c:
            while True:
                chunk = c.recv(1 << 16)
                if not chunk:
                    return
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    req = json.loads(line)
                    if req["cmd"] == "exec":
                        self.codes.append(req["args"]["code"])
                    text = "Blender 5.2 (fake)" if req["cmd"] == "ping" else self.text
                    c.sendall((json.dumps({"id": req["id"], "ok": True, "text": text}) + "\n").encode())

    def close(self):
        self.srv.close()


class CliEncoding(unittest.TestCase):
    TEXT = "Größe → 1.5 m ≈ ✓ · 30°"

    def setUp(self):
        self.blender = FakeBlender(self.TEXT)
        self.addCleanup(self.blender.close)

    def run_cli(self, *args, stdin=b""):
        # PYTHONIOENCODING=cp1252: what Python on Windows uses for a pipe (Claude Code's shell, `| more`, `> f`)
        env = dict(os.environ, PYTHONPATH=SRC, PYTHONIOENCODING="cp1252", VIBEBLEND_PORT=str(self.blender.port),
                   VIBEBLEND_AUTOLAUNCH="0")
        env.pop("PYTHONUTF8", None)
        return subprocess.run([sys.executable, "-m", "vibeblend", *args], input=stdin, capture_output=True, env=env,
                              timeout=60)

    def test_output_and_heredoc_survive_a_cp1252_pipe(self):
        code = "o = vb.mesh('cube', 'Kiste_Größe')\nprint('→ ≈')\n"
        r = self.run_cli("py", stdin=b"\xef\xbb\xbf" + code.encode("utf-8"))  # PowerShell 5 pipes with a BOM
        self.assertEqual(r.returncode, 0, r.stderr.decode(errors="replace"))
        self.assertEqual(r.stdout.decode("utf-8").splitlines(), [self.TEXT])
        self.assertEqual(self.blender.codes, [code])

    def test_script_file_with_bom(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        p = os.path.join(d, "bau.py")
        with open(p, "wb") as f:  # Set-Content -Encoding utf8 (PowerShell 5) / old Notepad
            f.write(b"\xef\xbb\xbfprint('\xc3\xa4')\r\n")
        r = self.run_cli("py", p)
        self.assertEqual(r.returncode, 0, r.stderr.decode(errors="replace"))
        self.assertEqual(self.blender.codes, ["print('ä')\n"])

    def test_ansi_file_falls_back_to_the_locale(self):
        with mock.patch("locale.getpreferredencoding", return_value="cp1252"):
            self.assertEqual(cli._decode_code("Größe".encode("cp1252")), "Größe")

    def test_closed_pipe_on_windows(self):
        # Windows reports a reader that went away (`vibeblend scene | head`) as EINVAL, not EPIPE
        def closed(*_a, **_k):
            raise OSError(errno.EINVAL, "Invalid argument")
        with mock.patch.object(cli, "print", closed, create=True), mock.patch.object(cli.os, "dup2") as dup2, \
                mock.patch.object(cli.os, "open", return_value=99):
            cli._out({"ok": True, "text": "x"})
        dup2.assert_called_once()


# ---------------------------------------------------------------- process liveness without os.kill on Windows
class FakeKernel32:
    def __init__(self, handle, code=259, last_error=0):
        self.closed, self.last_error = [], last_error

        def OpenProcess(access, inherit, pid):
            return handle

        def GetExitCodeProcess(h, ref):
            ref._obj.value = code
            return 1

        def CloseHandle(h):
            self.closed.append(h)
            return 1
        self.OpenProcess, self.GetExitCodeProcess, self.CloseHandle = OpenProcess, GetExitCodeProcess, CloseHandle


class Pids(unittest.TestCase):
    def setUp(self):
        self.pids = _load("vibeblend_pids", os.path.join(ADDON, "pids.py"))

    def windows(self, k32):
        def no_kill(*_a):
            raise AssertionError("os.kill on Windows terminates the process")
        return [mock.patch.object(self.pids.os, "name", "nt"), mock.patch.object(self.pids.os, "kill", no_kill),
                mock.patch.object(ctypes, "WinDLL", lambda *a, **k: k32, create=True),
                mock.patch.object(ctypes, "get_last_error", lambda: k32.last_error, create=True)]

    def check(self, k32, expect, pid=4242):
        ps = self.windows(k32)
        for p in ps:
            p.start()
        try:
            self.assertIs(self.pids.alive(pid), expect)
        finally:
            for p in ps:
                p.stop()

    def test_windows_running_gone_and_foreign(self):
        k = FakeKernel32(handle=0x1c, code=259)
        self.check(k, True)
        self.assertEqual(k.closed, [0x1c])
        self.check(FakeKernel32(handle=0x1c, code=0), False)               # exited, handle still around
        self.check(FakeKernel32(handle=None, last_error=87), False)        # ERROR_INVALID_PARAMETER: no such pid
        self.check(FakeKernel32(handle=None, last_error=5), True)          # access denied: another user's process
        self.check(FakeKernel32(handle=0x1c), False, pid=2 ** 32 + 4)      # not a DWORD: never truncated to pid 4

    def test_posix(self):
        self.assertTrue(self.pids.alive(os.getpid()))
        p = subprocess.Popen([sys.executable, "-c", "pass"])
        p.wait()
        self.assertFalse(self.pids.alive(p.pid))
        self.assertFalse(self.pids.alive("x"))
        self.assertFalse(self.pids.alive(2 ** 40))


# ---------------------------------------------------------------- Blender discovery
class LocalDrives(unittest.TestCase):
    """The Windows drive scan (Blender, engines) asks the drive type instead of touching each root."""

    def fake(self):
        types = {"C": 3, "D": 5, "E": 2, "Z": 4}  # fixed, optical, removable, network (disconnected)

        def GetLogicalDrives():
            return sum(1 << (ord(d) - ord("A")) for d in types)

        def GetDriveTypeW(root):
            return types[root[0]]
        return mock.NonCallableMock(GetLogicalDrives=GetLogicalDrives, GetDriveTypeW=GetDriveTypeW)  # argtypes settable

    def test_network_and_optical_drives_are_skipped(self):
        hosts = _load("vibeblend_hosts_drives", os.path.join(ADDON, "game", "engines", "hosts.py"))
        k = self.fake()
        with mock.patch.object(ctypes, "WinDLL", lambda *a, **kw: k, create=True), \
                mock.patch.object(os.path, "exists", side_effect=AssertionError("touched a drive")):
            self.assertEqual(launcher.local_drives(), ["C:\\", "E:\\"])
            self.assertEqual(hosts.local_drives(), ["C:\\", "E:\\"])


class FindBlender(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="vb find ")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        p = mock.patch.dict(os.environ)
        p.start()
        self.addCleanup(p.stop)
        for k in ("VIBEBLEND_BLENDER", "BLENDER_PATH", "BLENDER"):
            os.environ.pop(k, None)

    def install(self, *parts, version=None):
        exe = os.path.join(self.tmp, *parts)
        os.makedirs(os.path.dirname(exe), exist_ok=True)
        open(exe, "w").close()
        if version:
            os.makedirs(os.path.join(os.path.dirname(exe), version))
        return exe

    def test_steam_install_ranks_by_its_version_folder(self):
        # Steam's path has no version: the folder next to blender.exe says 5.0, newer than the 3.6 under Program Files
        old = self.install("Program Files", "Blender Foundation", "Blender 3.6", "blender.exe", version="3.6")
        steam = self.install("SteamLibrary", "steamapps", "common", "Blender", "blender.exe", version="5.0")
        self.assertEqual(launcher._ver_key(steam), (5, 0))
        self.assertEqual(sorted([steam, old], key=launcher._ver_key)[-1], steam)

    def test_macos_bundle_version_in_resources(self):
        exe = self.install("Blender.app", "Contents", "MacOS", "Blender")
        os.makedirs(os.path.join(self.tmp, "Blender.app", "Contents", "Resources", "4.5"))
        self.assertEqual(launcher._ver_key(exe), (4, 5))

    def test_env_may_name_a_folder_an_app_or_a_quoted_path(self):
        exe = self.install("Blender 5.0", "blender.exe")
        os.environ["VIBEBLEND_BLENDER"] = os.path.dirname(exe)
        self.assertEqual(launcher.find_blender(), exe)
        os.environ["VIBEBLEND_BLENDER"] = f'"{exe}"'  # Explorer's "Copy as path"
        self.assertEqual(launcher.find_blender(), exe)
        app = self.install("Blender.app", "Contents", "MacOS", "Blender")
        os.environ["VIBEBLEND_BLENDER"] = os.path.join(self.tmp, "Blender.app")
        self.assertEqual(launcher.find_blender(), app)

    def test_macos_steam(self):
        exe = self.install("home", "Library", "Application Support", "Steam", "steamapps", "common", "Blender",
                           "Blender.app", "Contents", "MacOS", "Blender")
        home = os.path.join(self.tmp, "home")
        with mock.patch.dict(os.environ, {"HOME": home, "USERPROFILE": home}), \
                mock.patch.object(launcher.platform, "system", return_value="Darwin"), \
                mock.patch.object(launcher.shutil, "which", return_value=None), \
                mock.patch.object(launcher.glob, "glob", side_effect=lambda p: [] if p.startswith("/Applications")
                                  else GLOB(p)):
            # normpath: on a Windows host expanduser joins the simulated macOS path with '/' and '\'
            self.assertEqual(os.path.normpath(launcher.find_blender()), exe)

    def test_windows_headless_has_its_own_hidden_console(self):
        seen = {}

        class Stop(Exception):
            pass

        def popen(cmd, **kw):
            seen.update(kw)
            raise Stop

        exe = self.install("blender.exe")
        os.environ["VIBEBLEND_BLENDER"] = exe
        with mock.patch.object(launcher.platform, "system", return_value="Windows"), \
                mock.patch.object(launcher, "_gpu_ok", return_value=True), \
                mock.patch.object(launcher.subprocess, "Popen", popen), self.assertRaises(Stop):
            launcher.start_headless(port=1, log=os.path.join(self.tmp, "log.txt"))
        self.assertEqual(seen["creationflags"], 0x00000200 | 0x08000000)  # NEW_PROCESS_GROUP | NO_WINDOW
        self.assertNotIn("start_new_session", seen)


# ---------------------------------------------------------------- inside Blender (bpy)
def _bpy_cmd():
    py = launcher.find_bpy_python()
    if py:
        return [py, "-c"]
    exe = launcher.find_blender()
    return [exe, "-b", "--factory-startup", "--python-exit-code", "1", "--python-expr"] if exe else None


PRE = f"""
import json, os, socket, stat, sys, tempfile
from unittest import mock
sys.path.insert(0, {os.path.dirname(ADDON)!r})
import bpy
import blender_addon
from blender_addon import checkpoint, server
from blender_addon.game import ledger
OUT = {{}}
"""
POST = "\nprint('<<OUT' + json.dumps(OUT) + 'OUT>>')\n"


@unittest.skipUnless(_bpy_cmd(), "needs VIBEBLEND_PYTHON (python with bpy) or Blender")
class InBlender(unittest.TestCase):
    def run_bpy(self, code):
        r = subprocess.run(_bpy_cmd() + [PRE + code + POST], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=300, env=dict(os.environ, VIBEBLEND_NO_GPU="1"))
        out = r.stdout
        self.assertIn("<<OUT", out, out[-3000:] + r.stderr[-3000:])
        return json.loads(out.split("<<OUT", 1)[1].split("OUT>>", 1)[0])

    def test_no_port_sharing_on_windows(self):
        # SO_REUSEADDR on Windows lets a second socket bind a port that is being listened on: a second Blender with
        # the add-on (or a new headless one next to a leftover) would share 9877 instead of failing
        out = self.run_bpy("""
for name in ("posix", "nt"):
    with mock.patch.object(os, "name", name):
        gs = server.GuiServer(port=0)
        gs.start()
    OUT[name] = gs.sock.getsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR)
    gs.stop()
""")
        self.assertEqual(out["nt"], 0)
        self.assertNotEqual(out["posix"], 0)  # rebinding after a restart (TIME_WAIT) stays as it was

    def test_first_save_on_another_drive_moves_the_ledger(self):
        # An unsaved file's ledger lives in the temp folder (C:); saving the .blend on D: cannot rename it there.
        # Windows refuses to delete read-only files (the store's), which plain rmtree (shutil.move) does not handle.
        out = self.run_bpy("""
src = os.path.join(tempfile.mkdtemp(), "unsaved_1_ab_0")
os.makedirs(os.path.join(src, "store", "ab"))
f = os.path.join(src, "store", "ab", "abcd.png")
with open(f, "wb") as fh:
    fh.write(b"png")
os.chmod(f, stat.S_IREAD)
with open(os.path.join(src, "ledger.json"), "w", encoding="utf-8") as fh:
    fh.write("{}")
dst = os.path.join(tempfile.mkdtemp(), "Kiste.vibeblend")
unlink = os.unlink

def win_unlink(path, *, dir_fd=None):
    if not os.stat(path, dir_fd=dir_fd).st_mode & stat.S_IWUSR:
        raise PermissionError(13, "Access is denied", path)
    return unlink(path, dir_fd=dir_fd)

def other_drive(a, b, **kw):
    raise OSError(18, "The system cannot move the file to a different disk drive")

try:
    with mock.patch.object(os, "rename", other_drive), mock.patch.object(os, "unlink", win_unlink), \\
            mock.patch.object(os, "remove", win_unlink):
        ledger._move_tree(src, dst, keep_src=False)
    OUT["error"] = None
except OSError as e:
    OUT["error"] = repr(e)
OUT["moved"] = os.path.isfile(os.path.join(dst, "store", "ab", "abcd.png"))
OUT["src_gone"] = not os.path.exists(src)
""")
        self.assertEqual(out, {"error": None, "moved": True, "src_gone": True})

    def test_ledger_save_waits_for_a_reader(self):
        # Windows: os.replace fails while another process (OneDrive, a virus scanner) has ledger.json open
        out = self.run_bpy("""
L = ledger.Ledger(os.path.join(tempfile.mkdtemp(), "t.vibeblend"))
L.save()
real, n = os.replace, [0]

def busy(a, b):
    n[0] += 1
    if n[0] <= 3:
        raise PermissionError(13, "The process cannot access the file because it is being used by another process")
    return real(a, b)

L.data["names"]["x"] = "Kiste"
with mock.patch.object(os, "replace", busy):
    L.save()
with open(L.file, encoding="utf-8") as fh:
    OUT["names"] = json.load(fh)["names"]
OUT["tmp_left"] = [f for f in os.listdir(L.root) if f.endswith(".tmp")]
""")
        self.assertEqual(out, {"names": {"x": "Kiste"}, "tmp_left": []})

    def test_undo_snapshots_of_dead_processes_are_swept_on_windows(self):
        # used to be skipped on Windows (os.kill(pid, 0) would terminate the process there): snapshots of a killed
        # Blender stayed in %TEMP% for good
        out = self.run_bpy("""
import time
from blender_addon import pids
d = tempfile.mkdtemp()
old = time.time() - 13 * 3600
for name in ("_undo_999991_1.blend", "_undo_999992_1.blend", "_safe_999991.json"):
    open(os.path.join(d, name), "w").close()
    os.utime(os.path.join(d, name), (old, old))

def no_kill(*a):
    raise AssertionError("os.kill on Windows terminates the process")

with mock.patch.object(checkpoint, "_DIR", d), mock.patch.object(os, "name", "nt"), \\
        mock.patch.object(os, "kill", no_kill), mock.patch.object(pids, "_alive_windows", lambda pid: pid == 999992):
    checkpoint._sweep_stale()
OUT["left"] = sorted(os.listdir(d))
""")
        self.assertEqual(out["left"], ["_undo_999992_1.blend"])


if __name__ == "__main__":
    unittest.main()
