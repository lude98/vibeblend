"""Intake bakes (Runde 3c-1): python -m unittest tests.test_intake_bake -v (needs VIBEBLEND_BLENDER)."""
import os
import unittest

import numpy as np

from tests._blender import BlenderCase
from tests.test_game_bake import BK, STEEL, WOOD, srgb
from tests.test_intake import FIX

IB = BK + (
    f"exec(open({os.path.join(FIX, 'ki_crate.py')!r}, encoding='utf-8').read())\n"
    "import os, tempfile\nd_ = tempfile.mkdtemp()\n"
    "def ki_chain(name, **kw):\n"
    "    p_ = os.path.join(d_, name.lower() + '.glb')\n    t_ = build_ki_crate(p_, **kw)\n"
    "    vb.intake(p_, name=name, dims=tuple(t_['dims']), up='+Y', tool='trellis2', license='MIT')\n"
    "    for s_ in ('plan', 'clean', 'highpoly', 'lowpoly', 'freeze'):\n"
    "        r_ = getattr(vb, s_)('#' + name)\n        assert 'rolled back' not in r_, r_\n"
    "    r_ = vb.unwrap('#' + name, res=[256, 256])\n    assert 'rolled back' not in r_, r_\n"
    "    return t_\n"
    "def at(t_, p_):  # a truth point in the asset frame\n"
    "    return tuple(np.subtract(p_, t_['base_centre']))\n")
WOOD_AT = ((-0.3, -0.3, 0.1), (0.3, -0.3, 0.42), (-0.5, 0.0, 0.25), (0.5, 0.1, 0.2), (-0.2, 0.3, 0.3),
           (0.0, 0.0, 0.56), (-0.3, 0.1, 0.56))
STEEL_AT = ((0.0, -0.34, 0.25), (0.3, -0.34, 0.25))


class Bake(BlenderCase):
    def test_intake_set_from_the_import(self):
        r = self.val("(line, [sample('T_B1_BaseColor_Baked', 'B1', at(t, q))[:3] for q in W], "
                     "[sample('T_B1_BaseColor_Baked', 'B1', at(t, q))[:3] for q in S], "
                     "[sample('T_B1_Normal_Baked', 'B1', at(t, q))[:3] for q in W])", IB + (
            f"W, S = {WOOD_AT!r}, {STEEL_AT!r}\nt = ki_chain('B1')\nline = vb.bake('#B1', budget_s=600)\n"))
        self.assertTrue(r[0].startswith("bake B1: 5 maps, "), r[0])
        for px in r[1]:
            self.assertGreater(px[0] - px[2], 0.1, r[1])             # wood hue, not the 0.906 fill
        for px in r[2]:
            self.assertLess(abs(px[0] - px[1]), 0.05, r[2])           # steel grey
        for px in r[3]:
            n = np.array(px) * 2 - 1
            self.assertLess(np.degrees(np.arccos(n[2] / np.linalg.norm(n))), 5.0, r[3])

    def test_filled_hole_takes_the_surrounding_colour(self):
        # clean closes the import's hole; rays from the low pass through the hole and hit the inner wall's back face,
        # which made a dark patch: those texels take the colour around them
        r = self.val("(hole, near)", IB + (
            "t = ki_chain('H1')\nvb.bake('#H1', budget_s=600)\n"
            "hole = sample('T_H1_BaseColor_Baked', 'H1', at(t, (0.2, 0.3, 0.2)))[:3]\n"
            "near = sample('T_H1_BaseColor_Baked', 'H1', at(t, (0.1, 0.3, 0.2)))[:3]\n"))
        hole, near = r
        self.assertGreater(hole[0] - hole[2], 0.1, r)                # wood hue, not the inner wall's shadow
        self.assertLess(float(np.abs(np.subtract(hole, near)).mean()), 0.08, r)

    def test_spikes_do_not_raise_the_cage(self):
        r = self.val("(G.bakemaps.auto_cage(low, hs, q=G.bakemaps.CAGE_Q), G.bakemaps.auto_cage(low, hs))", IB + (
            "t = ki_chain('B2', spikes=20, fragments=0)\na = G.asset.resolve('#B2')\n"
            "u = G.ids.uid(bpy.data.objects['B2'])\n"
            "low = bpy.data.objects['B2_bake']\nhs = G.bakemaps.high_objects(a, u, color=True)\n"))
        self.assertLess(r[0], 0.5 * r[1], r)
        self.assertLess(r[0], 0.01, r)

    def test_colour_cage_is_measured_on_the_clean_high(self):  # fragments and spikes live only in the import
        r = self.val("(ext_c, ext_h, G.bakemaps.auto_cage(low, imp, G.bakemaps.CAGE_Q), "
                     "[sample('T_B3_BaseColor_Baked', 'B3', at(t, q))[:3] for q in W], "
                     "[sample('T_B3_BaseColor_Baked', 'B3', at(t, q))[:3] for q in S])", IB + (
            f"W, S = {WOOD_AT!r}, {STEEL_AT!r}\nt = ki_chain('B3', tris=3000, fragments=3, spikes=0)\n"
            "a = G.asset.resolve('#B3')\nu = G.ids.uid(bpy.data.objects['B3'])\n"
            "st = G.steps.bake.Bake()\nparams = G.step.resolve_params(st, a)[0]\nbk = G.steps.bake._bake_objects(a)\n"
            "ext_c = st.pair_of(a, u, params, bk, color=True)[2]\next_h = st.pair_of(a, u, params, bk)[2]\n"
            "low, imp = bk[u], G.bakemaps.high_objects(a, u, color=True)\n"
            "vb.bake('#B3', budget_s=600)\n"))
        self.assertEqual(r[0], r[1], r)                               # the colour unit's cage is the clean one
        self.assertGreater(r[2], r[0], r)                             # and the raw import would have given a larger one
        self.assertLess(r[0], 0.01, r)                                # not raised by fragments or spikes
        for px in r[3]:
            self.assertGreater(px[0] - px[2], 0.1, r[3])              # wood hue
        for px in r[4]:
            self.assertLess(abs(px[0] - px[1]), 0.05, r[4])           # steel grey

    def test_reintake_keeps_the_users_map_list(self):
        r = self.val("(kept, fresh)", IB + (
            "t = ki_chain('B4')\na = G.asset.resolve('#B4')\nsp = {'bake': {'*': {'maps': ['normal']}}}\n"
            "a.set(step_params=sp)\nG.intake._config(a)\nkept = a.explicit['step_params']['bake']['*']['maps']\n"
            "a.set(step_params={})\nG.intake._config(a)\nfresh = a.explicit['step_params']['bake']['*']['maps']\n"))
        self.assertEqual(r[0], ["normal"])
        self.assertEqual(r[1], ["basecolor", "roughness", "metallic", "normal", "ao"])

    def test_cage_warning_quotes_the_bake_cage(self):
        r = self.val("(fix, G.bakemaps.auto_cage(low, hs, G.bakemaps.CAGE_Q), G.bakemaps.cage_quantile(a, u))", IB + (
            "t = ki_chain('B5', spikes=20, fragments=0)\nvb.bake('#B5', cage=0.00001, budget_s=600)\n"
            "a = G.asset.resolve('#B5')\nu = G.ids.uid(bpy.data.objects['B5'])\n"
            "low, hs = bpy.data.objects['B5_bake'], G.bakemaps.high_objects(a, u)\n"
            "for h in hs:\n    h.scale = (1.02, 1.02, 1.02)\nbpy.context.view_layer.update()\n"
            "fix = [f.fix for f in G.bakechecks._cage(G.checks.QaCtx(a))]  # the check itself: scaling the high makes the run wait\n"))
        self.assertEqual(len(r[0]), 1, r)
        self.assertIn(str(r[1]), r[0][0], r)
        self.assertEqual(r[2], 0.995)


class Delight(BlenderCase):
    def test_auto_removes_light_and_none_keeps_it(self):
        r = self.val("(rec['delight'], units_same, lum_on, lum_off, 'lit:T_D1_BaseColor_Baked' in rec['files'])", IB + (
            "t = ki_chain('D1')\nvb.bake('#D1', budget_s=600)\nL = G.ledger.current()\na = G.asset.resolve('#D1')\n"
            "rec = L.step(a.uid, 'bake/basecolor')\nu0 = unit_files()\n"
            "ao = img('T_D1_AO')[..., 0]\ncov = coverage('D1', ao)\ndark = cov & (ao < 0.8)\n"
            "lum = lambda: float(img('T_D1_BaseColor_Baked')[..., :3][dark].mean())\nlum_on = lum()\n"
            "vb.bake('#D1', delight=None, budget_s=600)\nlum_off = lum()\nunits_same = unit_files() == u0\n"))
        d, units_same, on, off, kept = r
        self.assertGreaterEqual(d["r"], 0.5, d)
        self.assertEqual(d["applied"], 1.0)
        self.assertTrue(0.5 <= d["k"] <= 2.5, d)                     # fixture light_k 1.5, its own AO
        self.assertTrue(units_same)                                  # only the compose ran again
        self.assertGreater(on, off * 1.05)
        self.assertTrue(kept)


    def test_no_light_stores_no_lit_file(self):   # also a numeric strength: nothing to remove, nothing to review
        r = self.val("(rec0.get('delight'), rec1.get('delight'), lit0, lit1)", IB + (
            "t = ki_chain('D2', light_k=0.0, tris=3000, fragments=0)\nvb.bake('#D2', budget_s=600)\n"
            "L = G.ledger.current()\na = G.asset.resolve('#D2')\nrec0 = L.step(a.uid, 'bake/basecolor')\n"
            "lit0 = [k for k in rec0['files'] if k.startswith('lit:')]\n"
            "vb.bake('#D2', delight=0.5, budget_s=600)\nrec1 = L.step(a.uid, 'bake/basecolor')\n"
            "lit1 = [k for k in rec1['files'] if k.startswith('lit:')]\n"))
        self.assertEqual((r[0]["applied"], r[1]["applied"]), (0.0, 0.0), r)
        self.assertEqual((r[2], r[3]), ([], []), r)

    def test_delight_none_removes_lit_and_applied_strength(self):  # the fit stays on record, strength 0
        r = self.val("(had, lit_on, rec.get('delight'), lit_off)", IB + (
            "t = ki_chain('D3', tris=3000, fragments=0)\nvb.bake('#D3', budget_s=600)\n"
            "L = G.ledger.current()\na = G.asset.resolve('#D3')\n"
            "lit_on = [k for k in L.step(a.uid, 'bake/basecolor')['files'] if k.startswith('lit:')]\n"
            "had = L.step(a.uid, 'bake/basecolor').get('delight') is not None\n"
            "vb.bake('#D3', delight=None, budget_s=600)\nrec = L.step(a.uid, 'bake/basecolor')\n"
            "lit_off = [k for k in rec['files'] if k.startswith('lit:')]\n"))
        self.assertTrue(r[0])
        self.assertEqual(len(r[1]), 1, r)
        self.assertEqual(r[2]["applied"], 0.0, r)
        self.assertGreaterEqual(r[2]["r"], 0.5, r)
        self.assertEqual(r[3], [], r)


COLOR_TOL, NORMAL_TOL_DEG, LIGHT_GAIN = 0.05, 5.0, 0.6   # calibrated in Task 14 (measured values: commit message)


class Truth(BlenderCase):
    def test_back_projection_against_the_truth(self):
        r = self.val("(err_on, err_off, ang, light_on, light_off)", IB + (
            f"W, S = {WOOD_AT!r}, {STEEL_AT!r}\nt = ki_chain('T1')\nvb.bake('#T1', budget_s=600)\n"
            f"wood, steel = {[srgb(c) for c in WOOD]!r}, {[srgb(c) for c in STEEL]!r}\n"
            "def errs():\n"
            "    e_ = [abs(np.subtract(sample('T_T1_BaseColor_Baked', 'T1', at(t, q))[:3], wood)).mean() for q in W]\n"
            "    e_ += [abs(np.subtract(sample('T_T1_BaseColor_Baked', 'T1', at(t, q))[:3], steel)).mean() for q in S]\n"
            "    ao_ = img('T_T1_AO')[..., 0]\n    bc_ = img('T_T1_BaseColor_Baked')[..., :3]\n"
            "    dk_ = coverage('T1', ao_) & (ao_ < 0.8) & (bc_[..., 0] - bc_[..., 2] > 0.1)\n"
            "    return float(np.mean(e_)), float(np.abs(bc_[dk_] - wood).mean())\n"
            "def angle(q):\n    n_ = np.array(sample('T_T1_Normal_Baked', 'T1', at(t, q))[:3]) * 2 - 1\n"
            "    return float(np.degrees(np.arccos(n_[2] / np.linalg.norm(n_))))\n"
            "ang = float(np.mean([angle(q) for q in W]))\n"
            "fs, _w, _n = G.checks.run(G.asset.resolve('#T1'))\n"
            "light_on = [f.severity for f in fs if f.id.startswith('intake.light')]\n"
            "err_on = errs()\nvb.bake('#T1', delight=None, budget_s=600)\nerr_off = errs()\n"
            "fs, _w, _n = G.checks.run(G.asset.resolve('#T1'))\n"
            "light_off = [f.severity for f in fs if f.id.startswith('intake.light')]\n"
            "print('truth: colour', err_on, err_off, 'normal deg', ang)\n"))
        (mean_on, dark_on), (mean_off, dark_off), ang, light_on, light_off = r
        self.assertLessEqual(mean_on, COLOR_TOL, r)
        self.assertLessEqual(dark_on, LIGHT_GAIN * dark_off, r)    # light removed where AO is dark
        self.assertLessEqual(ang, NORMAL_TOL_DEG, r)
        self.assertEqual((light_on, light_off), (["info"], ["warn"]))


class Projected(BlenderCase):
    def test_texture_projected(self):
        r = self.val("(delit, col, rough)", IB + (
            f"W = {WOOD_AT!r}\nt = ki_chain('P1')\nvb.bake('#P1', budget_s=600)\n"
            "r_ = vb.texture('#P1', materials={'P1': {'preset': 'plastic', 'texture': 'projected', 'wear': 0, "
            "'dirt': 0, 'rough_var': 0}}, budget_s=600)\nassert r_.startswith('texture') and 'projected' not in r_, r_\nL = G.ledger.current()\na = G.asset.resolve('#P1')\nfiles = L.step(a.uid, 'texture')['files']\n"
            "for k_, cs_ in (('BaseColor', 'sRGB'), ('Roughness', 'Non-Color')):\n"
            "    im_ = bpy.data.images.load(L.store.path(files['main.' + k_]))\n    im_.name = 'X_' + k_\n"
            "    im_.colorspace_settings.name = cs_\n"
            "delit = [sample('T_P1_BaseColor_Baked', 'P1', at(t, q))[:3] for q in W]\n"
            "col = [sample('X_BaseColor', 'P1', at(t, q))[:3] for q in W]\n"
            "rough = [sample('X_Roughness', 'P1', at(t, q))[0] for q in W]\n"))
        for d, c in zip(r[0], r[1]):
            self.assertLessEqual(max(abs(x - y) for x, y in zip(d, c)), 2 / 255 + 1e-6, r)
        want = 0.5                                                    # the plastic preset (Roughness is linear)
        for x in r[2]:
            self.assertAlmostEqual(x, want, delta=2 / 255 + 1e-6, msg=r[2])


class Manifest(BlenderCase):
    def test_source_in_manifest(self):
        r = self.val("(line, man.get('provenance'), plain, sha_, ordinary, os.path.basename(src), again, man2)", IB + (
            "import hashlib, json, tempfile\n"
            "def export_of(name, d, mats):\n"
            "    r_ = vb.bake('#' + name, budget_s=600)\n    r_ = vb.pivot('#' + name)\n"
            "    assert 'rolled back' not in r_, r_\n"
            "    r_ = vb.texture('#' + name, materials=mats, budget_s=600)\n"
            "    r_ = vb.merge('#' + name)\n    assert r_.startswith('merge'), r_\n"
            "    line_ = vb.export_game('#' + name, engine='godot', out=d)\n"
            "    key_ = 'godot/' + G.asset.resolve('#' + name).uid\n"
            "    return line_, json.load(open(os.path.join(d, 'manifest.json'), encoding='utf-8'))['exports'][key_]\n"
            "t = ki_chain('E1')\nsrc = os.path.join(d_, 'e1.glb')\nsha_ = hashlib.sha256(open(src, 'rb').read()).hexdigest()\n"
            "d1_ = tempfile.mkdtemp()\n"
            "line, man = export_of('E1', d1_, {'E1': {'preset': 'plastic', 'texture': 'projected'}})\n"
            "vb.intake(src, name='E1', dims=tuple(t['dims']), up='+Y', license='CC0')  # only the record changes\n"
            "again = vb.export_game('#E1', engine='godot', out=d1_)\n"
            "man2 = json.load(open(os.path.join(d1_, 'manifest.json'), encoding='utf-8'))['exports']['godot/' + "
            "G.asset.resolve('#E1').uid]['provenance']\n"
            "build_crate()\nvb.asset('#Crate', res=256)\n"
            "for s_ in ('plan', 'pivot', 'hardsurface', 'freeze'):\n    getattr(vb, s_)('#Crate')\n"
            "vb.unwrap('#Crate', res=[256, 256])\n"
            "line2, m2 = export_of('Crate', tempfile.mkdtemp(), {'Wood': 'wood', 'Steel': 'steel'})\nplain = 'provenance' in m2\nordinary = line2\n"))
        prov = r[1]
        self.assertEqual(prov["sha256"], r[3], r)
        self.assertEqual((prov["file"], prov["tool"], prov["license"]), ("e1.glb", "trellis2", "MIT"), r)
        self.assertFalse(r[2], r)
        self.assertFalse(r[6].endswith(": unchanged"), r)              # a new licence reaches the manifest
        self.assertEqual((r[7]["license"], r[7]["tool"]), ("CC0", "trellis2"), r)

    def test_finalize_runs_a_ki_crate_to_export(self):  # docs/intake.md: intake, then finalize
        r = self.val("(line, qa, man.get('provenance'), errs)", IB + (
            "import json\n"
            "p_ = os.path.join(d_, 'f1.glb')\nt = build_ki_crate(p_)\n"
            "vb.intake(p_, name='F1', dims=tuple(t['dims']), up='+Y', tool='trellis2', license='MIT')\n"
            "a = G.asset.resolve('#F1')\n"
            "vb.asset('#F1', res=256, engine='godot')\n"
            "sp = dict(a.explicit['step_params'])\n"
            "sp['lowpoly'] = {'*': {'max_px': 1.5}}\n"
            "sp['bake'] = {'*': dict(sp['bake']['*'], samples=8)}\n"
            "a.set(step_params=sp)\n"
            "line = vb.finalize('#F1', budget_s=900)\n"
            "qa = [l for l in line.split('\\n') if l.strip().startswith('qa')]\n"
            "E_ = sys.modules[G.__name__ + '.steps.export']\n"
            "out_ = E_.default_out(a, 'godot')\n"
            "man = json.load(open(os.path.join(out_, 'manifest.json'), encoding='utf-8'))['exports']['godot/' + a.uid]\n"
            "errs = [f.id for f in G.checks.run(a)[0] if f.severity == 'error']\n"))
        self.assertIn("finalize F1: done", r[0].split("\n")[0], r)
        self.assertEqual(r[3], [], r)
        self.assertEqual((r[2] or {}).get("license"), "MIT", r)
        self.assertEqual(len(r[1]), 1, r)


if __name__ == "__main__":
    unittest.main()
