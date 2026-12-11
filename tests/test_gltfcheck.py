"""Khronos glTF Validator wrapper (game/gltfcheck.py) against a fake validator script, without Blender:
python -m unittest tests.test_gltfcheck -v"""
import importlib.util
import json
import os
import shutil
import stat
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
GAME = os.path.join(os.path.dirname(HERE), "src", "vibeblend", "blender_addon", "game")
FAKE = os.path.join(HERE, "fixtures", "fake_gltf_validator.py")


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


GC = _load("vb_gltfcheck_test", os.path.join(GAME, "gltfcheck.py"))


def make_exe(dirpath):
    """Write a launcher named gltf_validator that runs the fake script with this Python; return its path."""
    if os.name == "nt":
        p = os.path.join(dirpath, "gltf_validator.cmd")
        body = f'@"{sys.executable}" "{FAKE}" %*\r\n'
    else:
        p = os.path.join(dirpath, "gltf_validator")
        body = f'#!/bin/sh\nexec "{sys.executable}" "{FAKE}" "$@"\n'
    with open(p, "w", encoding="utf-8", newline="") as f:
        f.write(body)
    os.chmod(p, os.stat(p).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return p


class Validator(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.exe = make_exe(self.d)
        self.glb = os.path.join(self.d, "Q.glb")
        with open(self.glb, "wb") as f:
            f.write(b"glTF")
        self.log = os.path.join(self.d, "calls.log")
        self.reports = os.path.join(self.d, "reports")
        saved = {k: os.environ.get(k) for k in ("FAKE_GLTF_MODE", "FAKE_GLTF_LOG", GC.ENV, "PATH")}

        def restore():
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        self.addCleanup(restore)
        os.environ["FAKE_GLTF_LOG"] = self.log
        GC._CACHE.clear()

    def run_fake(self, mode, **kw):
        os.environ["FAKE_GLTF_MODE"] = mode
        kw.setdefault("report_dir", self.reports)
        return GC.validate(self.glb, self.exe, **kw)

    def logged_argv(self):
        if not os.path.isfile(self.log):
            return []
        with open(self.log, encoding="utf-8") as f:
            return [json.loads(line) for line in f if line.strip()]

    def test_find(self):
        os.environ[GC.ENV] = self.exe
        self.assertEqual(GC.find_validator(), (self.exe, None))
        missing = os.path.join(self.d, "nope", "gltf_validator")
        os.environ[GC.ENV] = missing
        self.assertEqual(GC.find_validator(), (None, f"VIBEBLEND_GLTF_VALIDATOR: no file {missing}"))
        os.environ.pop(GC.ENV)
        os.environ["PATH"] = self.d
        found, problem = GC.find_validator()
        self.assertIsNone(problem)
        self.assertEqual(os.path.normcase(os.path.abspath(found)), os.path.normcase(os.path.abspath(self.exe)))
        empty = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, empty, True)
        os.environ["PATH"] = empty
        self.assertEqual(GC.find_validator(), (None, None))

    def test_report_is_parsed(self):
        r = self.run_fake("errors")
        self.assertEqual((r["errors"], r["warnings"], r["version"]), (2, 1, "2.0.0-dev.3.10-fake"))
        self.assertEqual((r["messages"][0]["code"], r["messages"][0]["pointer"]),
                         ("ACCESSOR_MIN_MISMATCH", "/accessors/3/min"))
        self.assertEqual([m["severity"] for m in r["messages"]], [0, 0, 1])
        self.assertTrue(os.path.isfile(r["report"]))
        self.assertEqual(os.path.basename(r["report"]), "Q.glb.report.json")
        self.assertEqual(self.logged_argv(), [[self.glb, "-o"]])

    def test_clean_and_warnings(self):
        r = self.run_fake("ok")
        self.assertEqual((r["errors"], r["warnings"]), (0, 0))
        self.assertEqual(self.run_fake("warnings")["warnings"], 1)

    def test_failures_are_one_reason(self):
        self.assertEqual(self.run_fake("garbage"), {"failed": "exit 3: Segmentation fault"})
        t0 = time.time()
        self.assertEqual(self.run_fake("sleep", timeout=1), {"failed": "timed out after 1 s"})
        self.assertLess(time.time() - t0, 10)

    def test_cannot_start(self):
        r = GC.validate(self.glb, os.path.join(self.d, "missing_exe"), report_dir=self.reports)
        self.assertTrue(r["failed"].startswith("cannot start: "), r)

    def test_cache(self):
        self.run_fake("ok", key="h1")
        self.run_fake("ok", key="h1")
        self.assertEqual(len(self.logged_argv()), 1)
        self.run_fake("ok", key="h2")
        self.assertEqual(len(self.logged_argv()), 2)


if __name__ == "__main__":
    unittest.main()
