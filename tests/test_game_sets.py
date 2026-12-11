"""Cross-asset checks (game/setchecks.py): texel density, unit mix-ups, pivot convention, export names.
VIBEBLEND_BLENDER=... python -m unittest tests.test_game_sets -v"""
import unittest

from tests._blender import G, BlenderCase

SETS = G + (
    "import bpy\n"
    "for o_ in list(bpy.data.objects):\n    bpy.data.objects.remove(o_)\n"
    "for c_ in list(bpy.data.collections):\n    bpy.data.collections.remove(c_)\n"
    "def box_asset(name, size, x, **cfg):\n"
    "    col = bpy.data.collections.new(name)\n"
    "    bpy.context.scene.collection.children.link(col)\n"
    "    bpy.ops.mesh.primitive_cube_add(size=size, location=(x, 0, size / 2))\n"
    "    o = bpy.context.active_object\n    o.name = name + 'Box'\n"
    "    for c in list(o.users_collection):\n        c.objects.unlink(o)\n"
    "    col.objects.link(o)\n"
    "    vb.asset('#' + name, **{'res': 256, **cfg})\n"
    "    for s_ in ('plan', 'pivot', 'hardsurface', 'freeze', 'unwrap'):\n"
    "        r_ = getattr(vb, s_)('#' + name)\n"
    "        assert not any(w in r_ for w in ('failed', 'conflict', 'needs')), r_\n"
    "    return G.asset.resolve('#' + name)\n")


class SetChecks(BlenderCase):
    def test_texel_and_pivot(self):
        r = self.val("[(f.id, f.severity, tuple(f.action) if f.action else None) for f in G.setchecks.run(assets)]",
                     SETS + (
            "assets = [box_asset('A', 0.3, 0.0), box_asset('B', 0.3, 1.0, pivots={'SM_B': 'base'}),\n"
            "          box_asset('C', 0.3, 2.0, texel=1024, res=1024)]  # res caps the density: 4 x the others\n"
            "\n"))
        got = {i: (s, a) for i, s, a in r}
        self.assertEqual(got["set.texel:C"][0], "warn")
        self.assertEqual(got["set.texel:C"][1][:2], ("asset", "texel"))
        self.assertNotIn("set.texel:A", got)
        self.assertEqual(got["set.pivot:B"], ("warn", ("asset", "pivots", {"SM_B": "origin"})))

    def test_units_mix_up(self):
        r = self.val("sorted(f.id for f in G.setchecks.run(assets) if f.id.startswith('set.scale'))", SETS + (
            "assets = [box_asset('A', 0.3, 0.0), box_asset('B', 0.3, 1.0), box_asset('D', 30.0, 50.0)]\n"))
        self.assertEqual(r, ["set.scale:D"])                      # 100 x the median: a cm/m mix-up

    def test_names_in_one_export_folder(self):
        r = self.val("sorted((f.id, f.severity) for f in G.setchecks.run(assets) if f.id.startswith('set.naming'))",
                     SETS + (
            "import tempfile\nd_ = tempfile.mkdtemp()\n"
            "assets = [box_asset('A', 0.3, 0.0, merge={'SM_Box': ['ABox']}, out=d_),\n"
            "          box_asset('B', 0.3, 1.0, merge={'SM_Box': ['BBox']}, out=d_),\n"
            "          box_asset('C', 0.3, 2.0, merge={'Box_C': ['CBox']})]\n"))
        self.assertEqual(r, [("set.naming:SM_Box", "error"), ("set.naming:prefix", "warn")])

    def test_single_asset_is_consistent(self):
        r = self.val("G.setchecks.run([box_asset('A', 0.3, 0.0, texel=256)])", SETS)
        self.assertEqual(r, [])


class FinalizeAll(BlenderCase):
    def tearDown(self):
        self.ex("import re\nfor j_ in set(re.findall(r'job (\\S+) (?:queued|running)', str(globals().get('out', '')))):\n"
                "    vb.cancel(j_)\n", ok=None)

    def test_one_line_per_asset_then_set_findings(self):
        out = self.val("out", SETS + (
            "for n_, s_, x_ in (('A', 0.3, 0.0), ('B', 0.3, 1.0), ('D', 30.0, 50.0)):\n"
            "    box_asset(n_, s_, x_)\n"
            "out = vb.finalize_all(budget_s=0)\n"))
        lines = out.splitlines()
        self.assertRegex(lines[0], r"^finalize_all 3 assets: ")
        self.assertEqual([ln.split(":")[0].strip() for ln in lines[1:4]], ["A", "B", "D"])
        self.assertTrue(any("set.scale:D" in ln for ln in lines[4:]), out)
        self.assertLessEqual(len(lines), 15)
        self.assertLessEqual(len(out), 1200)

    def test_conflict_does_not_stop_the_others(self):
        out = self.val("out", SETS + (
            "a_, b_ = box_asset('A', 0.3, 0.0), box_asset('B', 0.3, 1.0)\nbox_asset('C', 0.3, 2.0)\n"
            "bpy.data.collections['B'].objects.link(bpy.data.objects['ABox'])\n"   # ABox in two assets
            "out = vb.finalize_all(budget_s=0)\n"))
        by = {ln.split(":")[0].strip(): ln for ln in out.splitlines()[1:4]}
        self.assertIn("conflict", by["A"])
        self.assertNotIn("conflict", by["C"])

    def test_no_assets(self):
        self.assertEqual(self.val("vb.finalize_all()", SETS),  # SETS clears the scene first
                         "finalize_all: no assets (vb.asset('#Name') registers one)")


if __name__ == "__main__":
    unittest.main()
