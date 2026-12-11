"""Exec log tests: plain Python, no Blender. Run: python -m unittest tests.test_execlog -v"""
import importlib.util
import json
import os
import shutil
import tempfile
import time
import unittest
from unittest import mock

ADDON = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src", "vibeblend", "blender_addon")


def load_execlog():
    spec = importlib.util.spec_from_file_location("vb_execlog", os.path.join(ADDON, "execlog.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class ExecLog(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.env = mock.patch.dict(os.environ, {"VIBEBLEND_LOG_DIR": self.dir, "VIBEBLEND_LOG": "1"})
        self.env.start()
        self.L = load_execlog()          # fresh module per test: the once-per-process note resets

    def tearDown(self):
        self.env.stop()
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_one_line_per_block(self):
        self.assertIsNone(self.L.write("exec", "print(1)", True, 3.2, "files", []))
        self.assertIsNone(self.L.write("exec", "x" * 30000, False, 1.0, "scene", ["write C:/a.txt"]))
        files = os.listdir(self.dir)
        self.assertEqual(len(files), 1)
        self.assertRegex(files[0], r"^exec-\d{8}\.jsonl$")
        rows = [json.loads(ln) for ln in open(os.path.join(self.dir, files[0]), encoding="utf-8")]
        self.assertEqual([r["code"][:8] for r in rows], ["print(1)", "xxxxxxxx"])
        self.assertEqual(len(rows[1]["code"]), self.L.MAX_CODE)
        self.assertEqual((rows[1]["ok"], rows[1]["tier"], rows[1]["refused"]), (False, "scene", ["write C:/a.txt"]))

    def test_old_files_go(self):
        old = os.path.join(self.dir, "exec-20200101.jsonl")
        open(old, "w").close()
        t = time.time() - 15 * 86400
        os.utime(old, (t, t))
        self.L.write("exec", "pass", True, 0.1, "files", [])
        self.assertFalse(os.path.exists(old))

    def test_off_switch(self):
        with mock.patch.dict(os.environ, {"VIBEBLEND_LOG": "0"}):
            self.assertIsNone(self.L.write("exec", "pass", True, 0.1, "files", []))
        self.assertEqual(os.listdir(self.dir), [])

    def test_switch_is_captured_at_configure(self):
        self.L.guard.configure("files", "*", managed=[])          # VIBEBLEND_LOG=1 here
        with mock.patch.dict(os.environ, {"VIBEBLEND_LOG": "0"}):    # user code switching it off later
            self.assertIsNone(self.L.write("exec", "pass", True, 0.1, "files", []))
        self.assertEqual(len(os.listdir(self.dir)), 1)

    def test_unwritable_dir_warns_once(self):
        blocker = os.path.join(self.dir, "file")
        open(blocker, "w").close()
        with mock.patch.dict(os.environ, {"VIBEBLEND_LOG_DIR": os.path.join(blocker, "sub")}):
            first = self.L.write("exec", "pass", True, 0.1, "files", [])
            second = self.L.write("exec", "pass", True, 0.1, "files", [])
        self.assertTrue(first.startswith("exec log off: "), first)
        self.assertIsNone(second)

    def _rows(self):
        out = []
        for f in os.listdir(self.dir):
            with open(os.path.join(self.dir, f), "rb") as fh:
                out += [json.loads(ln) for ln in fh.read().decode("utf-8").split("\n") if ln]
        return out

    def test_lone_surrogates_never_break_the_call(self):
        self.assertIsNone(self.L.write("exec", "x = '\ud800'", True, 1.0, "files", ["write C:/\udcff"]))
        row = self._rows()[0]
        self.assertEqual(row["code"], "x = '\ud800'")          # read back as the same lone surrogate
        self.assertEqual(row["refused"], ["write C:/\udcff"])

    def test_line_separators_stay_inside_one_line(self):
        self.L.write("exec", "a\u2028b\u2029c\nd", True, 1.0, "files", [])
        raw = open(os.path.join(self.dir, os.listdir(self.dir)[0]), "rb").read().decode("utf-8")
        self.assertEqual(len(raw.splitlines()), 1)
        self.assertEqual(self._rows()[0]["code"], "a\u2028b\u2029c\nd")

    def test_truncation_is_marked(self):
        self.L.write("exec", "x" * 30000, True, 1.0, "files", [])
        code = self._rows()[0]["code"]
        self.assertEqual(len(code), self.L.MAX_CODE)
        self.assertTrue(code.endswith("[truncated, 30000 chars]"), code[-40:])


if __name__ == "__main__":
    unittest.main()
