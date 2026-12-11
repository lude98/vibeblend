"""AI mesh intake on real files (Runde 3c-1, spec 16.2 (5)):
python -m unittest tests.test_intake_corpus -v (needs VIBEBLEND_BLENDER).
CC0 runs the cached CC0 corpus (never downloads; VIBEBLEND_CORPUS=1 stays the opt-in of tests.test_calibration);
Own runs the files of the folder named by VIBEBLEND_INTAKE_CORPUS and prints the table."""
import json
import os
import unittest

from tests._blender import G, BlenderCase

MANIFEST = os.path.join(os.path.dirname(os.path.abspath(__file__)), "corpus", "manifest.json")

# one row per file: (name, triangles, up, [intake finding ids]); a failing file shows its traceback line instead
RUN = G + (
    "import traceback\n"
    "def one(path, name):\n"
    "    try:\n"
    "        vb.intake(path, name=name)\n"
    "        vb.plan('#' + name)\n"
    "        vb.clean('#' + name)\n"
    "        a = G.asset.resolve('#' + name)\n"
    "        fs, _w, _n = G.checks.run(a)\n"
    "        rec = G.intake.record(a) or {}\n"
    "        tris = sum(r['tris'] for r in G.ledger.current().step(a.uid, 'clean')['data']['parts'].values())\n"
    "        return [name, tris, rec.get('up'), sorted((f.id, f.severity) for f in fs if f.id.startswith('intake.'))]\n"
    "    except Exception:\n"
    "        return [name, 0, None, [('error', traceback.format_exc().strip().splitlines()[-1])]]\n"
    "rows = [one(p, 'CC%d' % i) for i, p in enumerate(paths)]\n")


def _table(rows):
    out = [f"{'name':8} {'tris':>8} {'up':>4}  intake.*"]
    for name, tris, up, ids in rows:
        out.append(f"{name:8} {tris:8d} {str(up):>4}  " + (", ".join(f"{i}({s})" for i, s in ids) or "-"))
    return "\n".join(out)


class CC0(BlenderCase):
    def test_false_alarms(self):
        with open(MANIFEST, encoding="utf-8") as f:
            man = json.load(f)
        paths = self.val("[G.calibrate.entry_path(e) for e in man['assets']]", G + f"man = {man!r}\n")
        missing = sum(1 for p in paths if p is None)
        if missing:
            self.skipTest(f"{missing} corpus assets not cached (VIBEBLEND_CORPUS=1 downloads them)")
        rows = self.val("rows", RUN.replace("import traceback", f"paths = {paths!r}\nimport traceback", 1))
        print("\n" + _table(rows))
        n = len(rows)
        self.assertEqual([r for r in rows if r[3] and r[3][0][0] == "error"], [], "files that raised")
        self.assertGreaterEqual(sum(1 for r in rows if r[2] == "+Z") / n, 0.9, "up == +Z")
        expect = [e.get("expect", []) for e in man["assets"]]  # findings the file really has (shelves: 21 m in the file)
        bad = [r for r, ex in zip(rows, expect)
               if any(i.startswith("intake.") and s in ("warn", "error") and i.split(":")[0] not in ex
                      for i, s in r[3])]
        self.assertLessEqual(len(bad) / n, 0.10, "false alarms: " + ", ".join(r[0] for r in bad))


class Own(BlenderCase):
    def test_report(self):
        folder = os.environ.get("VIBEBLEND_INTAKE_CORPUS")
        if not folder or not os.path.isdir(folder):
            self.skipTest("VIBEBLEND_INTAKE_CORPUS names no folder")
        paths = sorted(os.path.join(folder, f) for f in os.listdir(folder)
                       if f.lower().endswith((".glb", ".gltf", ".obj", ".fbx")))
        if not paths:
            self.skipTest("no mesh files in " + folder)
        rows = self.val("rows", RUN.replace("import traceback", f"paths = {paths!r}\nimport traceback", 1))
        print("\n" + _table(rows))
        self.assertEqual([r for r in rows if r[3] and r[3][0][0] == "error"], [], "files that raised")
