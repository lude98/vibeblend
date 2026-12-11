"""Shared harness for tests against a real headless Blender (one server per test class)."""
import ast
import os
import re
import socket
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))

from vibeblend.client import Client  # noqa: E402
from vibeblend.launcher import start_headless  # noqa: E402

# code prefix giving test snippets the add-on package (P) and the game package (G)
PKG = "import sys\nP = sys.modules[vb.__name__.rpartition('.')[0]]\n"
G = PKG + "G = sys.modules[P.__name__ + '.game']\n"

# Pretends capture.py has a GPU without touching one: views take the Workbench / EEVEE path, but its
# bpy.ops.render.render only records (engine, Workbench colour type, single colour) in `seen` and writes a black
# image of the render size. Run `fake_gpu(True)` after this code, `fake_gpu(False)` to undo.
FAKE_GPU = '''
import os, sys, types, bpy
_cap = sys.modules[vb.__name__.rpartition('.')[0] + '.capture']
seen = []

class _BpyProxy:
    def __init__(self, ops):
        self.ops = ops
    def __getattr__(self, k):
        return getattr(bpy, k)

def _fake_render(**kw):
    sc = bpy.context.scene
    r, s = sc.render, sc.display.shading
    seen.append((r.engine, s.color_type, tuple(round(c, 3) for c in s.single_color)))
    im = bpy.data.images.new('.vb_fake', r.resolution_x * r.resolution_percentage // 100,
                             r.resolution_y * r.resolution_percentage // 100)
    try:
        im.filepath_raw = r.filepath
        im.file_format = 'JPEG'
        im.save()
    finally:
        bpy.data.images.remove(im)

def fake_gpu(on):
    _cap.NO_GPU = (not on) and os.environ.get('VIBEBLEND_NO_GPU') == '1'
    _cap.bpy = _BpyProxy(types.SimpleNamespace(render=types.SimpleNamespace(render=_fake_render))) if on else bpy
'''


def run_script(cmd, timeout):
    """subprocess.run(cmd, capture_output=True, text=True) for scripts that start their own headless Blender. That
    Blender runs in its own session, so killing the script alone on a timeout left it (and its bake worker) running
    for good; here its direct children go too, and the failure shows where the script was."""
    import signal
    import subprocess
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                         errors="replace")
    try:
        out, err = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        kids = []
        if os.name != "nt":
            try:
                kids = [int(x) for x in subprocess.run(["pgrep", "-P", str(p.pid)], capture_output=True,
                                                       text=True).stdout.split()]
            except (OSError, ValueError):
                pass
        p.kill()
        for k in kids:
            try:
                os.kill(k, signal.SIGKILL)
            except OSError:
                pass
        out, err = p.communicate()
        raise AssertionError(f"{os.path.basename(cmd[1])} timed out after {timeout:.0f}s (stopped with "
                             f"{len(kids)} child processes); last output:\n{out[-1500:]}\n{err[-1000:]}") from None
    return subprocess.CompletedProcess(cmd, p.returncode, out, err)


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class BlenderCase(unittest.TestCase):
    ENV = {}  # extra environment for this class's Blender process

    @classmethod
    def setUpClass(cls):
        saved = {k: os.environ.get(k) for k in cls.ENV}
        os.environ.update(cls.ENV)
        try:
            cls.port = free_port()
            cls.proc = start_headless(port=cls.port, wait=180)
        finally:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        cls.c = Client(port=cls.port)
        cls.c.connect(timeout=10)
        info = cls.c.call("ping")["text"]
        cls.version = tuple(int(x) for x in re.search(r"Blender (\d+)\.(\d+)", info).groups())

    @classmethod
    def tearDownClass(cls):
        try:
            cls.c.call("quit")
        except Exception:
            pass
        cls.c.close()
        try:
            cls.proc.wait(timeout=20)
        except Exception:
            cls.proc.kill()

    def ex(self, code, ok=True, **kw):
        r = self.c.call("exec", code=code, **kw)
        if ok is not None:
            self.assertEqual(r["ok"], ok, r["text"])
        return r["text"]

    def val(self, expr, pre=""):
        """Evaluate expr in Blender (after statements pre) and return the python value via repr."""
        # printed between markers: exec shows long strings raw and truncates reprs, print output is kept whole
        t = self.ex(f"{pre}\nprint('<<VAL' + repr({expr}) + 'VAL>>')", diff=False, max_out=1_000_000)
        m = re.search(r"<<VAL(.*)VAL>>", t, re.S)
        self.assertIsNotNone(m, t)
        return ast.literal_eval(m.group(1))

    def setUp(self):
        self.ex("vb.clear()\nimport bpy\nbpy.context.scene.frame_set(1)", diff=False)
