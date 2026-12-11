"""Example assets (spec 23) through scripts/beispiel_assets.py --quick: blockout to checked export for Unreal and
Godot with vb.finalize, within the token budget of spec 20.
VIBEBLEND_BLENDER=... python -m unittest tests.test_examples -v"""
import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import beispiel_assets  # noqa: E402


class Examples(unittest.TestCase):
    def check(self, name, beauty=False):
        out = tempfile.mkdtemp()
        doc = os.path.join(out, "report.md")
        rc = beispiel_assets.main(["--quick", "--only", name, "--out", out, "--doc", doc]
                                  + (["--beauty", os.path.join(out, "bilder")] if beauty else []))
        text = open(doc, encoding="utf-8").read()
        self.assertEqual(rc, 0, text)
        row = next(ln for ln in text.splitlines() if ln.startswith("| ") and "| Weg |" not in ln and "---" not in ln)
        self.assertRegex(row, r"\| `finalize \w+: unchanged \(\d+ steps\); qa ")
        asset = row.split("|")[1].strip()
        for engine, first in (("unreal", f"SM_{asset}"), ("godot", f"{asset}.glb")):
            files = os.listdir(os.path.join(out, "export", engine, asset))
            self.assertTrue(any(f.startswith(first) for f in files), (engine, files))
            self.assertIn("manifest.json", files)
        self.assertIn("reimport pass", text)
        self.assertNotIn("stopped at", text)
        # the part moved 1 cm (a highlow part with its authored high) breaks nothing: the last vb.qa has no error
        with open(os.path.join(out, name + ".vibeblend", "ledger.json"), encoding="utf-8") as f:
            assets = json.load(f)["assets"].values()
        errors = sorted(i for rec in assets for i, r in ((rec.get("qa") or {}).get("last") or {}).items()
                        if r["severity"] == "error")
        self.assertEqual(errors, [], text)
        if beauty:  # the exported GLB rendered (scripts/beauty.py) and shown in the report
            self.assertIn(f"](bilder/beauty_{asset}.jpg)", text)
            self.assertGreater(os.path.getsize(os.path.join(out, "bilder", f"beauty_{asset}.jpg")), 2000)

    def test_midpoly_ammo_box(self):
        self.check("ammo_box")

    def test_bevelbake_toolbox(self):
        self.check("toolbox")

    def test_highlow_gas_canister(self):
        self.check("gas_canister", beauty=True)

    def test_loft_hammer(self):  # a prop without a reference model: every form a vb.loft
        self.check("hammer")


if __name__ == "__main__":
    unittest.main()
