"""Calibration of the threshold checks on the CC0 corpus (stage 3b, spec 16):
python -m unittest tests.test_calibration -v (needs VIBEBLEND_BLENDER; the corpus test needs the cached corpus or
VIBEBLEND_CORPUS=1, which downloads it)."""
import json
import os
import unittest

from tests._blender import G, BlenderCase
from tests.test_game_checks import Q, UVQ

MANIFEST = os.path.join(os.path.dirname(os.path.abspath(__file__)), "corpus", "manifest.json")

GLB = G + (
    "import os, tempfile\nimport bpy\n"
    "d_ = tempfile.mkdtemp()\n"
    "def glb(name, uv):\n"
    "    for o_ in list(bpy.data.objects):\n        bpy.data.objects.remove(o_)\n"
    "    bpy.ops.mesh.primitive_cube_add(size=1.0)\n    o_ = bpy.context.active_object\n    o_.name = name\n"
    "    if not uv:\n"
    "        while o_.data.uv_layers:\n            o_.data.uv_layers.remove(o_.data.uv_layers[0])\n"
    "    p_ = os.path.join(d_, name + '.glb')\n"
    "    bpy.ops.export_scene.gltf(filepath=p_, export_format='GLB', use_selection=False)\n"
    "    bpy.data.objects.remove(o_)\n    return p_\n")


class Calibration(BlenderCase):
    def test_calibrate_skips_broken_entries(self):  # Review Focus 5
        r = self.val("(rep['assets'], rep['skipped'], rep['topo.loose']['assets'])", GLB + (
            "man = {'assets': [{'path': os.path.join(d_, 'gone.glb')}, {'path': glb('nouv', False)},"
            " {'path': glb('cube', True)}], 'known': []}\n"
            "rep = G.calibrate.run(man)\n"))
        self.assertEqual(r[0], 1, r)
        self.assertEqual(sorted(s[1] for s in r[1]), ["file missing", "no UVs"], r)
        self.assertEqual(r[2], 1, r)

    def test_false_alarm_rates(self):
        with open(MANIFEST, encoding="utf-8") as f:
            man = json.load(f)
        fetch = os.environ.get("VIBEBLEND_CORPUS") == "1"
        missing = self.val("sum(1 for e in man['assets'] if G.calibrate.entry_path(e) is None)",
                           G + f"man = {man!r}\n")
        if missing and not fetch:
            self.skipTest(f"{missing} corpus assets not cached (VIBEBLEND_CORPUS=1 downloads them)")
        rep = self.val("{k: (v if k in ('skipped', 'assets') else (v['assets'], v['false'], v['rate'])) "
                       "for k, v in rep.items()}", G + f"man = {man!r}\nrep = G.calibrate.run(man, fetch={fetch})\n")
        self.assertGreaterEqual(rep["assets"], 10, rep)
        for c in [k for k in rep if k not in ("skipped", "assets")]:
            self.assertLessEqual(rep[c][2], 0.10, (c, rep))


class LookCalibration(BlenderCase):
    """The realism checks (look.*) on the corpus, separately: <= 5 % false alarms; edges and cavity, which judge
    only materials whose preset asks for wear / dirt, separate worn from clean corpus materials when every material
    is judged (docs/kalibrierung.md, 'Realismus'). Skipped without the cached corpus (VIBEBLEND_CORPUS=1)."""

    def test_look_false_alarms_and_separation(self):
        with open(MANIFEST, encoding="utf-8") as f:
            man = json.load(f)
        fetch = os.environ.get("VIBEBLEND_CORPUS") == "1"
        missing = self.val("sum(1 for e in man['assets'] if G.calibrate.entry_path(e) is None)",
                           G + f"man = {man!r}\n")
        if missing and not fetch:
            self.skipTest(f"{missing} corpus assets not cached (VIBEBLEND_CORPUS=1 downloads them)")
        rep, look = self.val("({c: (rep[c]['assets'], rep[c]['false'], rep[c]['rate'], rep[c]['fired']) "
                             "for c in G.calibrate.LOOK_CHECKS}, look)",
                             G + f"man = {man!r}\nlook = {{}}\nrep = G.calibrate.run(man, fetch={fetch}, look=look)\n")
        for c, (n, false, rate, fired) in rep.items():
            self.assertGreaterEqual(n, 10, (c, rep))
            self.assertLessEqual(rate, 0.05, (c, fired))
        judged = {(a, k): m for a, ms in look.items() for k, m in ms.items() if m is not None}
        self.assertGreaterEqual(len(judged), 14, sorted(judged))  # the tiling shelf (36 mm texels) is left out
        unworn = sorted(a for (a, _k), m in judged.items() if m["edge_L"] is not None
                        and m["edge_L"] < 5.0 and m["edge_R"] < 0.04)  # lookchecks.EDGE_L, EDGE_R
        self.assertEqual(unworn, ["WetFloorSign_01", "wooden_table_02"], judged)
        clean = sorted(a for (a, _k), m in judged.items() if m["cav_L"] is not None
                       and abs(m["cav_L"]) < 0.05 and m["cav_R"] < 0.03)  # lookchecks.CAVITY_L, CAVITY_R
        self.assertEqual(clean, ["WetFloorSign_01"], judged)  # the cassette body's cavities are 13 % lighter
        self.assertLess(max(m["sharp_share"] for m in judged.values()), 0.7, judged)  # SHARP_SHARE


class Calibrated(BlenderCase):
    """Check fixes the corpus showed (docs/kalibrierung.md)."""

    def test_island_on_tile_border_silent(self):  # boombox: islands ending at u = 1 + float noise
        r = self.val("uvfind('uv.outside')", UVQ + (
            "vb.unwrap('#Crate')\nmove_island('Body_bake', 0, lambda x: x + ((1.0 + 5e-7) - x[:, 0].max(), 0.0))\n"
            "move_island('Body_bake', 1, lambda x: x * (0.0, 1.0))\n"))  # squashed onto the u = 0 border
        self.assertEqual(r, [])

    def test_small_shaped_faces_not_degenerate(self):  # cassette_player: 0.2 mm faces with a sound shape
        r = self.val("has('topo.degenerate')", Q + (
            "clean()\nto('freeze')\n"
            "def tiny(bm):\n    vs = [bm.verts.new((2.0 + x, 0.0, z)) for x, z in ((0, 0), (1.5e-4, 0), (0.75e-4, 1.2e-4))]\n"
            "    bm.faces.new(vs)\n"
            "edit(bpy.data.objects['Box_bake'], tiny)\n"))
        self.assertEqual(r, [])

    def test_collapsed_island_no_density_or_margin(self):  # boombox: islands shrunk to a point pick one colour
        r = self.val("uvfind('uv.density') + uvfind('uv.margin')", UVQ + (
            "vb.unwrap('#Crate')\nb = uvs('Body_bake')[island('Body_bake', 1)].mean(axis=0)\n"
            "move_island('Body_bake', 0, lambda x: x * 0.0 + b)\n"))
        self.assertEqual(r, [])


    def test_margin_alarm_scales_with_res(self):  # final review I7: 2.5 px at 1k, 5 px at 2k (margin 16 px)
        uvq = UVQ.replace("res=512, texel=180", "res=2048, texel=720")
        r = self.val("uvfind('uv.margin')", uvq + (
            "vb.unwrap('#Crate', layout=layout_A)\nx = uvs('Body_bake')\n"
            "k = next(k for k in range(9) if x[island('Body_bake', k)].min(axis=0).max() < 0.1)\n"
            "move_island('Body_bake', k, lambda y: y + (0.04 - 3.0 / 2048, 0.0))\n"))
        self.assertEqual(len(r), 1, r)
        self.assertTrue(r[0].startswith("uv.margin:Body_bake#"), r)

    def test_density_no_action_when_max_cannot_reach(self):  # 3c final review I2: a round that cannot clear it
        uvq = UVQ.replace("res=512, texel=180", "res=256, texel=2048")
        r = self.val("acts", uvq + (
            "vb.unwrap('#Crate')\n"
            "acts = [tuple(f.action) if f.action else None for f in G.checks.run(a)[0] if f.id.startswith('uv.density')]\n"))
        self.assertTrue(r, r)
        self.assertEqual([x for x in r if x], [], r)

    def test_texture_data_reads_author_maps(self):  # PBR calibration: ARM (packed), glass left out, cutouts
        r = self.val("res", G + (
            "import os, tempfile\nimport bpy\nimport numpy as np\n"
            "for o_ in list(bpy.data.objects):\n    bpy.data.objects.remove(o_)\n"
            "d_ = tempfile.mkdtemp()\n"
            "def img(name, rgba, alpha=None):\n"
            "    a_ = np.zeros((16, 16, 4), np.float32)\n    a_[...] = rgba\n"
            "    if alpha is not None:\n        a_[..., 3] = alpha\n"
            "    p_ = os.path.join(d_, name + '.png')\n    G.raster.save(p_, a_)\n"
            "    return bpy.data.images.load(p_)\n"
            "def mat(name, blend=False, alpha=None):\n"
            "    m_ = bpy.data.materials.new(name)\n    m_.use_nodes = True\n    nt = m_.node_tree\n"
            "    b_ = next(n for n in nt.nodes if n.type == 'BSDF_PRINCIPLED')\n"
            "    t_ = nt.nodes.new('ShaderNodeTexImage')\n    t_.image = img(name + '_d', (0.8, 0.6, 0.4, 1.0), alpha)\n"
            "    nt.links.new(t_.outputs['Color'], b_.inputs['Base Color'])\n"
            "    if alpha is not None:\n        nt.links.new(t_.outputs['Alpha'], b_.inputs['Alpha'])\n"
            "    arm = nt.nodes.new('ShaderNodeTexImage')\n    arm.image = img(name + '_arm', (1.0, 0.3, 0.9, 1.0))\n"
            "    arm.image.pack()\n    os.remove(bpy.path.abspath(arm.image.filepath))\n"  # as in a GLB
            "    sep = nt.nodes.new('ShaderNodeSeparateColor')\n    nt.links.new(arm.outputs['Color'], sep.inputs[0])\n"
            "    nt.links.new(sep.outputs['Green'], b_.inputs['Roughness'])\n"
            "    nt.links.new(sep.outputs['Blue'], b_.inputs['Metallic'])\n"
            "    if blend:\n        m_.surface_render_method = 'BLENDED'\n"
            "    return m_\n"
            "rows = np.zeros((16, 16))\nrows[1::2] = 1.0\n"
            "bpy.ops.mesh.primitive_cube_add(size=1.0)\nc_ = bpy.context.active_object\n"
            "for m_ in (mat('A'), mat('B', blend=True), mat('C', alpha=rows), mat('D', alpha=np.ones((16, 16)))):\n"
            "    c_.data.materials.append(m_)\n"
            "for i_, p_ in enumerate(c_.data.polygons):\n    p_.material_index = (0, 0, 1, 2, 2, 3)[i_]\n"
            "td = G.calibrate.texture_data(G.calibrate.bake_copies([c_]))\n"
            "A, C = td['A'], td['C']\n"
            "mA = A['mask']\n"
            "res = [sorted(td), [round(float(A['maps'][k][mA][:, 0].mean()), 2) for k in ('Metallic', 'Roughness')],\n"
            "       [round(float(x), 2) for x in A['maps']['BaseColor'][mA][:, :3].mean(0)],\n"
            "       bool(C['mask'].any()), sorted({int(y) % 2 for y in np.nonzero(C['mask'])[0]})]\n"))
        self.assertEqual(r[0], ["A", "C"])  # B is glass (BLENDED), D's cutout file has no alpha
        self.assertEqual(r[1], [0.9, 0.3])  # ARM: metal from blue, roughness from green
        self.assertEqual(r[2], [0.8, 0.6, 0.4])
        self.assertEqual(r[3:], [True, [1]])  # only the rows the cutout keeps

    def test_density_action_smallest_res_reaching_target(self):  # 3c: 74% at 512 -> 1024x512, not 1024x1024
        r = self.val("[density_act(f_) for f_ in (0.74, 0.5, 0.64)]", UVQ + (
            "import re\n"
            "def unwrap_at(texel):\n"
            "    vb.asset('#Crate', res=512, texel=texel)\n"
            "    for s_ in ('plan', 'pivot', 'hardsurface', 'freeze'):\n        getattr(vb, s_)('#Crate')\n"
            "    l_ = vb.unwrap('#Crate')\n    assert ' px/m' in l_, l_\n    return l_\n"
            "def density_act(frac):\n"
            "    got_ = float(re.search(r'(\\d+) px/m', unwrap_at(1)).group(1))\n"
            "    unwrap_at(round(got_ / frac))\n"
            "    a_ = G.asset.resolve('#Crate')\n"
            "    return [tuple(f.action) for f in G.checks.run(a_)[0] if f.id.startswith('uv.density') and f.action]\n"))
        self.assertEqual(r[0], [("unwrap", "res", [1024, 512])], r)
        self.assertEqual(r[1], [("unwrap", "res", [1024, 1024])], r)
        self.assertEqual(r[2], [("unwrap", "res", [1024, 1024])], r)  # I2: 2:1 packs worse, so it needs headroom


if __name__ == "__main__":
    unittest.main()
