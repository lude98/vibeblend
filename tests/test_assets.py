"""Poly Haven downloads without network or Blender: assets.py loaded with a stand-in bpy, urlopen faked.
Parallel fetches, size/MD5 checks, cached files, offline mode: python -m unittest tests.test_assets -v"""
import hashlib
import importlib.util
import io
import os
import shutil
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ASSETS = os.path.join(HERE, "..", "src", "vibeblend", "blender_addon", "assets.py")


def _load():
    fake = types.ModuleType("bpy")
    fake.app = types.SimpleNamespace(background=True, online_access=True)
    with mock.patch.dict(sys.modules, {"bpy": fake}):
        spec = importlib.util.spec_from_file_location("vb_assets_test", ASSETS)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    return mod


A = _load()
DL = "https://dl.polyhaven.org/file/ph-assets/"


class Server:
    """Fake dl.polyhaven.org: url -> bytes; each fetch takes `delay` s; counts calls and the peak of parallel ones."""

    def __init__(self, files, delay=0.0, serve=None):
        self.files, self.delay, self.serve = files, delay, serve or {}
        self.calls, self.now, self.peak = [], 0, 0
        self.lock = threading.Lock()

    def entry(self, url):
        data = self.files[url]
        return {"url": url, "size": len(data), "md5": hashlib.md5(data).hexdigest()}

    def urlopen(self, req, timeout=None):
        url = req.full_url
        with self.lock:
            self.calls.append(url)
            self.now += 1
            self.peak = max(self.peak, self.now)
        try:
            time.sleep(self.delay)
        finally:
            with self.lock:
                self.now -= 1
        return io.BytesIO(self.serve.get(url, self.files[url]))


class Downloads(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="vb_assets_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        env = mock.patch.dict(os.environ, {"VIBEBLEND_CACHE": self.tmp, "VIBEBLEND_OFFLINE": ""})
        env.start()
        self.addCleanup(env.stop)

    def serve(self, srv):
        p = mock.patch.object(A.urllib.request, "urlopen", srv.urlopen)
        p.start()
        self.addCleanup(p.stop)

    def texture_listing(self, srv, aid="planks"):
        files = {}
        for key, tag in (("Diffuse", "diff"), ("Rough", "rough"), ("nor_gl", "nor_gl"), ("Metal", "metal")):
            url = f"{DL}Textures/jpg/1k/{aid}/{aid}_{tag}_1k.jpg"
            files[key] = {"1k": {"jpg": srv.entry(url)}}
        listing = {"assets?t=textures": {aid: {"name": aid}}, f"files/{aid}": files}
        p = mock.patch.object(A, "_json", lambda q, max_age=0: listing[q])
        p.start()
        self.addCleanup(p.stop)

    def files(self, aid="planks", n=4):
        tags = ("diff", "rough", "nor_gl", "metal")[:n]
        return {f"{DL}Textures/jpg/1k/{aid}/{aid}_{t}_1k.jpg": (t * 5000).encode() for t in tags}

    def test_texture_maps_download_in_parallel(self):
        srv = Server(self.files(), delay=0.3)
        self.serve(srv)
        self.texture_listing(srv)
        t0 = time.monotonic()
        aid, maps = A.texture_files("planks", "1k")
        took = time.monotonic() - t0
        self.assertEqual(aid, "planks")
        self.assertEqual(sorted(maps), ["color", "metal", "normal", "rough"])
        self.assertGreater(srv.peak, 1)
        self.assertLess(took, 4 * 0.3 * 0.8, "four maps took as long as one after another")
        for role, path in maps.items():
            with open(path, "rb") as f:
                self.assertEqual(f.read(), srv.files[[u for u in srv.files if os.path.basename(u) ==
                                                      os.path.basename(path)][0]])
        self.assertEqual([n for n in os.listdir(os.path.dirname(maps["color"])) if n.endswith(".part")], [])

    def test_cached_files_are_not_fetched_again(self):
        srv = Server(self.files())
        self.serve(srv)
        self.texture_listing(srv)
        A.texture_files("planks")
        self.assertEqual(len(srv.calls), 4)
        A.texture_files("planks")
        self.assertEqual(len(srv.calls), 4)

    def test_cut_off_cache_file_is_fetched_again(self):
        srv = Server(self.files())
        self.serve(srv)
        self.texture_listing(srv)
        _aid, maps = A.texture_files("planks")
        with open(maps["rough"], "r+b") as f:  # an old download that stopped half-way
            f.truncate(100)
        _aid, maps = A.texture_files("planks")
        self.assertEqual(len(srv.calls), 5)
        self.assertEqual(os.path.getsize(maps["rough"]), len(srv.files[srv.calls[-1]]))

    def test_broken_download_is_not_cached(self):
        files = self.files()
        bad = next(u for u in files if "_rough_" in u)
        html = b"<html>proxy login</html>"  # the size of the real file: only the MD5 tells
        srv = Server(files, serve={bad: html + b"x" * (len(files[bad]) - len(html))})
        self.serve(srv)
        self.texture_listing(srv)
        with self.assertRaisesRegex(ConnectionError, r"download broken \(MD5 differs from the listing\)"):
            A.texture_files("planks")
        folder = os.path.join(self.tmp, "polyhaven", "textures", "planks", "1k")
        names = sorted(os.listdir(folder))
        self.assertNotIn(os.path.basename(bad), names)
        self.assertEqual([n for n in names if n.endswith(".part")], [])
        self.assertEqual(len(names), 3, names)  # the good maps stay cached
        srv.serve = {}
        A.texture_files("planks")  # the next call only fetches the broken one
        self.assertEqual(srv.calls[-1], bad)
        self.assertEqual(len(srv.calls), 5)

    def test_short_download_names_the_sizes(self):
        files = self.files(n=1)
        url = next(iter(files))
        srv = Server(files, serve={url: files[url][:10]})
        self.serve(srv)
        with self.assertRaisesRegex(ConnectionError, rf"\(10 bytes, listed {len(files[url])}\)"):
            A._download(srv.entry(url), os.path.join(self.tmp, "x", "a.jpg"))

    def test_offline_uses_the_cache_and_refuses_new_downloads(self):
        srv = Server(self.files())
        self.serve(srv)
        self.texture_listing(srv)
        A.texture_files("planks")
        with mock.patch.dict(os.environ, {"VIBEBLEND_OFFLINE": "1"}):
            _aid, maps = A.texture_files("planks")
            self.assertEqual(len(maps), 4)
            with self.assertRaisesRegex(PermissionError, "VIBEBLEND_OFFLINE"):
                A._download(srv.entry(next(iter(srv.files))), os.path.join(self.tmp, "new", "a.jpg"))
        self.assertEqual(len(srv.calls), 4)

    def test_model_with_its_textures(self):
        base = f"{DL}Models/gltf/1k/chair/"
        files = {base + "chair_1k.gltf": b'{"asset": 1}', base + "chair.bin": b"\0" * 300,
                 base + "textures/chair_diff_1k.jpg": b"d" * 900, base + "textures/chair_nor_gl_1k.jpg": b"n" * 900}
        srv = Server(files, delay=0.2)
        self.serve(srv)
        g = dict(srv.entry(base + "chair_1k.gltf"),
                 include={rel: srv.entry(base + rel) for rel in
                          ("chair.bin", "textures/chair_diff_1k.jpg", "textures/chair_nor_gl_1k.jpg")})
        listing = {"assets?t=models": {"chair": {}}, "files/chair": {"gltf": {"1k": {"gltf": g}}}}
        with mock.patch.object(A, "_json", lambda q, max_age=0: listing[q]):
            aid, main = A.model_file("chair")
        self.assertTrue(main.endswith(os.path.join("chair", "1k", "chair_1k.gltf")))
        self.assertTrue(os.path.isfile(os.path.join(os.path.dirname(main), "textures", "chair_nor_gl_1k.jpg")))
        self.assertGreater(srv.peak, 1)


if __name__ == "__main__":
    unittest.main()
