"""QA corrections, convergence, render checks, qa_view and Prüfbogen (stage 3b):
python -m unittest tests.test_game_qa -v (needs VIBEBLEND_BLENDER)."""
import os
import re
import unittest

from tests._blender import G as G_, BlenderCase
from tests.test_game_bake import BK, PROJ, PROJ_SETUP, QB
from tests.test_game_checks import Q

FIX = PROJ_SETUP + QB + (
    "def cage_of(part):\n"
    "    st_ = G.step.REGISTRY['bake']()\n"
    "    c_ = G.step.resolve_params(st_, G.asset.resolve('#Crate'))[0]['cage']\n"
    "    return c_.get(part) if isinstance(c_, dict) else c_\n"
    "def bake_mesh(part):\n"
    "    u_ = G.ids.uid(bpy.data.objects[part])\n"
    "    a_ = G.asset.resolve('#Crate')\n"
    "    return next(o for o in a_.generated() if o.get('vb_part') == u_ and o.name.endswith('_bake')), u_\n"
    "def auto_cage(part):\n"
    "    o_, u_ = bake_mesh(part)\n"
    "    return G.bakemaps.auto_cage(o_, G.bakemaps.high_objects(G.asset.resolve('#Crate'), u_))\n")
SMALL = "a, lb = proj(extra={'texel': 90, 'cage': {'Bracket': 0.0001}})\n"


class FixSafe(BlenderCase):
    def test_fix_safe_cage_converges(self):
        r = self.val("(line, cage_of('Bracket'), G.status.state(a, 'bake'))",
                     FIX + SMALL + "line = vb.qa('#Crate', fix='safe')\n")
        self.assertRegex(r[0], r"^qa Crate: clean \(\d+ checks\); fixed in 1 round: bake cage=\{'Bracket': 0\.\d+\}", r)
        self.assertGreater(r[1], 0.001, r)
        self.assertEqual(r[2], "done", r)

    def test_fix_pivot_before_bake(self):
        r = self.val("line", FIX + (
            "e = bpy.data.objects.new('FarPiv', None)\ne.location = (10.0, 0.0, 0.0)\n"
            "bpy.context.scene.collection.objects.link(e)\n"
            "a, lb = proj(extra={'texel': 90, 'cage': {'Bracket': 0.0001}, "
            "'pivots': {'SM_Crate_Body': 'FarPiv', 'SM_Crate_Lid': 'Hinge'}})\n"
            "assert 'xform.pivot:SM_Crate_Body' in [f.id for f in G.checks.run(a)[0]]\n"
            "line = vb.qa('#Crate', fix='safe')\n"))
        self.assertIn("fixed in 2 rounds: asset pivots=", r)
        self.assertLess(r.index("asset pivots="), r.index("bake cage="), r)
        self.assertIn("'SM_Crate_Body': 'base'", r)

    def test_fix_requires_safe(self):
        r = self.val("vb.qa('#Crate', fix='all')", BK + "a = chain()\n")
        self.assertEqual(r, "qa Crate: fix must be 'safe' (or None)")

    def test_actions_attached(self):
        r = self.val("(acts, round(1.5 * auto_cage('Bracket'), 4))", FIX + SMALL + (
            "acts = [(f.id, tuple(f.action)) for f in G.checks.run(a)[0] if f.id.startswith('bake.miss')]\n"))
        self.assertTrue(r[0], r)
        for fid, act in r[0]:
            self.assertEqual(act, ("bake", "cage", {"Bracket": r[1]}), r)


MARGIN = (  # test checks pulling the unwrap margin; removed in finally (one Blender per class)
    "def margin_now():\n    return G.asset.resolve('#Crate') and G.checks.QaCtx(G.asset.resolve('#Crate')).uv['main']['margin']\n"
    "def want(name, value, when):\n"
    "    def fn(ctx):\n"
    "        m_ = ctx.uv['main']['margin']\n"
    "        if when(m_):\n"
    "            yield G.checks.F(name, 'warn', 'main', f'margin {m_}', None, G.step.Action('unwrap', 'margin_px', value))\n"
    "    G.checks.check(name, 'uv', 'unwrap')(fn)\n"
    "def unwant():\n"
    "    for k_ in [k for k in G.checks.REGISTRY if k.startswith('test.')]:\n        del G.checks.REGISTRY[k_]\n")
FAR = ("e = bpy.data.objects.new('FarPiv', None)\ne.location = (10.0, 0.0, 0.0)\n"
       "bpy.context.scene.collection.objects.link(e)\n")
HOLE = ("h = bpy.data.objects['Bracket_high']\nbm = bmesh.new()\nbm.from_mesh(h.data)\n"
        "gone = [f for f in bm.faces if abs(f.calc_center_median().x) < 0.02 and f.normal.y < -0.5]\n"
        "bmesh.ops.delete(bm, geom=gone, context='FACES_ONLY')\nbm.to_mesh(h.data)\nbm.free()\n"
        "vb.highpoly('#Crate')\nrb = vb.bake('#Crate', budget_s=300)\n")
EDIT = ("bb = bpy.data.objects['Body_bake']\nbb.data.vertices[0].co.x += 0.01\nbb.data.update()\n"
        "co0 = sum(v.co.x + 2 * v.co.y + 3 * v.co.z for v in bb.data.vertices)\n")


class Convergence(BlenderCase):
    def test_opposing_findings_stop(self):  # spec 23: deliberately opposing findings
        r = self.val("(line, m_after)", BK + MARGIN + (
            "a = chain({'texel': 90})\nassert margin_now() == 2, margin_now()\n"
            "want('test.wide', 3, lambda m: m < 3)\nwant('test.narrow', 2, lambda m: m > 2)\n"
            "try:\n    line = vb.qa('#Crate', fix='safe')\n    m_after = margin_now()\nfinally:\n    unwant()\n"))
        self.assertRegex(r[0], r"fix stalled in round 1 \(score 3 -> ([3-9]|\d\d+)\), restored unwrap margin_px")
        self.assertRegex(r[0], r"; it raised (\d+ \S+, )*1 test\.narrow\b")  # what the round set off
        self.assertNotIn("round 2", r[0])
        self.assertEqual(r[1], 2, r)

    def test_stalled_round_undone_without_rerun(self):  # look 3: restoring a 4096 round baked 2048 again (30 min)
        r = self.val("(line, margin_now(), subs, states, tags, uv0 == uv1, im0 == im1, len(im0))", BK + MARGIN + (
            "a = chain({'texel': 90})\nrb = vb.bake('#Crate', maps=['ao'], budget_s=300)\n"
            "L = G.ledger.current()\nFN = G.finalize\n"
            "uvs = lambda: [tuple(round(x, 6) for d_ in o.data.uv_layers.active.data for x in d_.uv)\n"
            "               for o in sorted(a.generated(), key=lambda o: o.name) if o.name.endswith('_bake')]\n"
            "uv0, im0 = uvs(), FN._images(L, L.asset(a.uid)['steps'])\n"
            "subs = []\norig_sub = G.worker.submit\n"
            "def count_sub(kind, *a_, **k_):\n    subs.append(kind)\n    return orig_sub(kind, *a_, **k_)\n"
            "G.worker.submit = count_sub\n"
            "want('test.wide', 3, lambda m: m < 3)\nwant('test.narrow', 2, lambda m: m > 2)\n"
            "try:\n    line = vb.qa('#Crate', fix='safe', budget_s=300)\nfinally:\n"
            "    unwant()\n    G.worker.submit = orig_sub\n"
            "uv1, im1 = uvs(), FN._images(L, L.asset(a.uid)['steps'])\n"
            "states = [G.status.state(a, s_) for s_ in ('unwrap', 'bake')]\n"
            "tags = [h['run'] for h in L.asset(a.uid)['history'] if h.get('round')]\n"))
        line, margin, subs, states, tags, same_uv, same_im, n_im = r
        self.assertIn("fix stalled in round 1", line)
        self.assertEqual(margin, 2)
        self.assertEqual(subs.count("maps"), 1, subs)  # the round's own bake; undoing it bakes nothing
        self.assertEqual(states, ["done", "done"])
        self.assertEqual(tags, [])
        self.assertTrue(same_uv)
        self.assertTrue(same_im and n_im >= 1, r)

    def test_hole_stalls_and_restores(self):
        r = self.val("(line, cage_of('Bracket'), bfind('bake.miss'))", FIX + (
            "a, lb = proj(extra={'texel': 90})\n" + HOLE + "line = vb.qa('#Crate', fix='safe')\n"))
        self.assertIn("fix stalled", r[0])
        self.assertIsNone(r[1], r)
        self.assertTrue(r[2] and r[2][0].startswith("bake.miss:Bracket#"), r)

    def test_fix_stops_at_edited(self):
        r = self.val("(line, co0 == co1, G.status.state(a, 'freeze'))", BK + MARGIN + (
            "a = chain({'texel': 90})\nrb = vb.bake('#Crate', budget_s=300)\n" + EDIT +
            "want('test.six', 6, lambda m: m != 6)\n"
            "try:\n    line = vb.qa('#Crate', fix='safe')\nfinally:\n    unwant()\n"
            "co1 = sum(v.co.x + 2 * v.co.y + 3 * v.co.z for v in bb.data.vertices)\n"))
        # the fix needs a step after the edited freeze (unwrap for test.six; hardsurface first when the edit also
        # raises sil.facets): freeze blocks it either way
        self.assertIn("fix stopped at ", r[0])
        self.assertIn(": freeze edited (fix='safe' never forces)", r[0])
        self.assertTrue(r[1], r)
        self.assertEqual(r[2], "edited", r)

    def test_fix_stops_at_adopted(self):  # Review Focus 2
        r = self.val("(line, co0 == co1, G.status.state(a, 'freeze'))", BK + MARGIN + (
            "a = chain({'texel': 90})\nrb = vb.bake('#Crate', budget_s=300)\n" + EDIT +
            "ad = vb.adopt('Body_bake')\n"
            "want('test.six', 6, lambda m: m != 6)\n"
            "try:\n    line = vb.qa('#Crate', fix='safe')\nfinally:\n    unwant()\n"
            "co1 = sum(v.co.x + 2 * v.co.y + 3 * v.co.z for v in bb.data.vertices)\n"))
        # adopting Body_bake locks its mesh (freeze) and its UVs (unwrap): test.six needs unwrap itself. Only when
        # the edit also raises sil.facets (2 bevel segments, as with the 6 mm chamfers of size_rule v1) does the
        # hardsurface action come first and the locked freeze after it stops the fix
        self.assertRegex(r[0], r"fix stopped at (unwrap: unwrap|hardsurface: freeze) locked "
                               r"\(fix='safe' never forces\)")
        self.assertTrue(r[1], r)
        self.assertEqual(r[2], "locked", r)

    def test_fix_resumes_after_budget(self):  # Review Focus 4
        r = self.val("(l1, l2, cage_of('Bracket'), round(1.5 * auto_cage('Bracket'), 4))", FIX + SMALL + (
            "l1 = vb.qa('#Crate', fix='safe', budget_s=0)\nl2 = vb.qa('#Crate', fix='safe')\n"))
        self.assertRegex(r[0], r"^qa Crate: fix waits for bake(_compare)? \(job \d+\); call again$", r)  # one line
        self.assertIn("fixed in 1 round", r[1])
        self.assertEqual(r[2], r[3], r)

    def test_max_iter_respected(self):
        r = self.val("line", BK + MARGIN + FAR + (
            "a = chain({'texel': 90, 'pivots': {'SM_Crate_Body': 'FarPiv', 'SM_Crate_Lid': 'Hinge'}})\n"
            "want('test.wide', 8, lambda m: m < 8)\n"
            "try:\n    line = vb.qa('#Crate', fix='safe', max_iter=1)\nfinally:\n    unwant()\n"))
        self.assertIn("fixed in 1 round: asset pivots=", r)
        self.assertIn("max_iter reached, 1 fixable left", r)


CMP = PROJ_SETUP + QB + (  # the mixed crate (midpoly body, bevelbake lid, highlow bracket) at 512, normal only
    "def cmp(extra=None, cross=False, uw=None):\n"
    "    build_crate()\n    make_high(cross)\n"
    "    vb.asset('#Crate', part_workflows={'Lid': 'bevelbake', 'Bracket': 'highlow'}, texel=90, **(extra or {}))\n"
    "    for s_ in ('plan', 'pivot', 'hardsurface', 'highpoly', 'lowpoly', 'freeze'):\n"
    "        r_ = getattr(vb, s_)('#Crate', **({'radius': 0.01} if s_ == 'hardsurface' else {}))\n"
    "        assert not any(w in r_ for w in ('rolled back', 'conflict', 'needs', 'failed')), r_\n"
    "    r_ = vb.unwrap('#Crate', **(uw or {'res': [512, 512]}))\n    assert 'rolled back' not in r_, r_\n"
    "    r_ = vb.bake('#Crate', maps=['normal'], budget_s=300)\n    assert 'job' not in r_, r_\n"
    "    return G.asset.resolve('#Crate')\n"
    "def crec():\n    return G.ledger.current().step(G.asset.resolve('#Crate').uid, 'bake_compare') or {}\n"
    "def cfind():\n"
    "    return [(f.id, f.severity, f.fix, tuple(f.action) if f.action else None)\n"
    "            for f in G.checks.run(G.asset.resolve('#Crate'))[0] if f.id.startswith('bake.compare')]\n"
    "def part_of(key):\n    return G.ledger.current().names.get(key.split('#')[0])\n")


FLIP = "a = cmp(cross=True)\nrc = G.step.run('bake_compare', a, faults=['flip_green'])\n"


class BakeCompare(BlenderCase):
    def test_mixed_crate_silent(self):
        r = self.val("(q, cfind(), {k: (part_of(k), v['px']) for k, v in crec()['data']['islands'].items()})",
                     CMP + "a = cmp()\nq = vb.qa('#Crate')\n")
        self.assertEqual(r[1], [], r)
        parts = {p for p, _px in r[2].values()}
        self.assertEqual(parts, {"Lid", "Bracket"}, r)
        for p in parts:
            self.assertGreater(max(px for q, px in r[2].values() if q == p), 100, r)

    def test_udim_tiles_compared(self):  # every tile of the layout: the worker gets a tiled normal map
        r = self.val("(n, tiles, len(maps), {k: part_of(k) for k in crec()['data']['islands']})", CMP + (
            "a = cmp(uw={'udim': True, 'res': [512, 512], 'texel': 900})\nq = vb.qa('#Crate')\n"
            "n = G.ledger.current().step(a.uid, 'unwrap')['data']['uv']['main']['tiles']\n"
            "tiles = {p: G.steps.bake._part_tile(bpy.data.objects[p + '_bake']) for p in ('Lid', 'Bracket')}\n"
            "st = G.step.REGISTRY['bake_compare']()\n"
            "maps = st._payload(a, {'samples': 16}, {}, G.steps.bake_compare._composes(a))[0]['maps']['main']\n"))
        n, tiles, nmaps, islands = r
        self.assertGreaterEqual(n, 2, r)
        self.assertEqual(nmaps, n, r)
        self.assertGreater(max(tiles.values()), 0, r)  # a compared part lies beyond tile 1001
        self.assertEqual(set(islands.values()), {"Lid", "Bracket"}, r)

    def test_small_cage_fires_with_cause(self):
        r = self.val("(q, cfind())", CMP + "a = cmp({'cage': {'Bracket': 0.0001}})\nq = vb.qa('#Crate')\n")
        br = [f for f in r[1] if f[0].startswith("bake.compare:Bracket#")]
        self.assertTrue(br, r)
        self.assertTrue(any(f[2] and f[2].startswith("cage=") and f[3] and f[3][0] == "bake" for f in br), r)

    # the flip tests carve a cross of grooves into the bracket's high: a single groove slopes along one UV axis only,
    # and whether the packer turns its island decides if a flipped green shows (it did not after unwrap v3)
    def test_flip_green_fires(self):
        r = self.val("(rc, cfind())", CMP + FLIP)
        self.assertTrue([f for f in r[1] if f[0].startswith(("bake.compare:Lid#", "bake.compare:Bracket#"))], r)

    def test_flip_green_fires_on_highlow(self):  # final review M10: the relief tolerance must not hide it
        r = self.val("(rc, cfind(), shifts())", CMP + FLIP + (
            "def shifts():\n    d_ = crec()['data']\n    out = {}\n"
            "    for k_ in d_['files'].values():\n"
            "        fr_ = G.bakecompare.load(G.ledger.current().store.path(k_))\n"
            "        for i_, u_ in enumerate(d_['parts']):\n"
            "            sh_ = fr_['shift'][fr_['part'] == i_].astype(float)\n"
            "            out[part_of(u_)] = max(out.get(part_of(u_), 0.0), float(sh_.max()) if sh_.size else 0.0)\n"
            "    return out\n"))
        br = [f for f in r[1] if f[0].startswith("bake.compare:Bracket#")]
        self.assertTrue(br, r)  # the grooves shift some pixels (not counted), the flat faces still show the flip
        self.assertFalse([f for f in br if (f[2] or "").startswith("parallax")], r)  # E6: wrong frontally too
        self.assertGreater(r[2]["Bracket"], 0.0, r[2])  # E6: the bake rays were cast again (highlow, no cage object)
        self.assertEqual(r[2]["Lid"], 0.0, r[2])        # bevelbake: no high, no parallax

    def test_compare_cached(self):
        r = self.val("(j1, j2, q2)", CMP + (
            "a = cmp()\nq1 = vb.qa('#Crate')\nj1 = crec()['data'].get('job')\n"
            "q2 = vb.qa('#Crate')\nj2 = crec()['data'].get('job')\n"))
        self.assertIsNotNone(r[0], r)
        self.assertEqual(r[0], r[1], r)

    def test_compare_all_midpoly_no_job(self):  # Review Focus 1
        r = self.val("(q, crec().get('state'), crec().get('data', {}).get('islands'), crec().get('data', {}).get('job'))",
                     CMP + "a = chain({'texel': 90})\nrb = vb.bake('#Crate', budget_s=300)\nq = vb.qa('#Crate')\n")
        self.assertNotIn("\n", r[0])
        self.assertNotIn("wait", r[0])
        self.assertEqual(r[1:], ("done", {}, None), r)


IMG = (
    "import numpy as np\n"
    "def img_of(d):\n"
    "    im_ = bpy.data.images.load(d['path'])\n    w_, h_ = im_.size\n"
    "    px_ = np.empty(w_ * h_ * 4, np.float32)\n    im_.pixels.foreach_get(px_)\n    bpy.data.images.remove(im_)\n"
    "    return px_.reshape(h_, w_, 4)\n"
    "def count(d, fn):\n    a_ = img_of(d)\n    return int(fn(a_[..., 0], a_[..., 1], a_[..., 2]).sum())\n"
    "def reds(d):\n    return count(d, lambda r, g, b: (r > 0.8) & (g < 0.3) & (b < 0.3))\n"
    "def magentas(d):\n    return count(d, lambda r, g, b: (r > 0.7) & (g < 0.3) & (b > 0.7))\n")
CAGE_CMP = "a = cmp({'cage': {'Bracket': 0.0001}})\nq = vb.qa('#Crate')\n" \
           "fid = next(f[0] for f in cfind() if f[0].startswith('bake.compare:Bracket#'))\n"


FRAME = G_ + (  # synthetic compare renders: strands as a saw of +-40 degree normals, period 8 px
    "import importlib\nimport numpy as np\n"
    "bc = importlib.import_module(G.__name__ + '.bakecompare')\n"
    "def img(nx):\n"
    "    n_ = np.stack([nx, np.zeros_like(nx), np.ones_like(nx)], -1)\n"
    "    n_ /= np.linalg.norm(n_, axis=-1, keepdims=True)\n"
    "    return np.concatenate([n_ * 0.5 + 0.5, np.ones(nx.shape + (1,))], -1)\n"
    "cols = np.tile(np.where(np.arange(32) % 8 < 4, np.tan(np.radians(40)), -np.tan(np.radians(40))), (32, 1))\n"
    "def dev(low, ref, facing=1.0, relief=0.0):\n"
    "    ids = np.ones((32, 32, 4))\n    ids[..., 2] = 1.0 + facing\n"
    "    tol = bc.tolerance(ids, [relief], 1000.0)\n"
    "    fr_ = bc.frame(img(low), img(ref), ids, (0.0, 0.0, -1.0), tol)\n"
    "    return float((fr_['angle'][4:28, 4:28].astype(np.float32) > bc.DEV_DEG).mean())\n")


HALF = (  # one island over 32 x 32 px: left and right half with their own facing and angle
    "def half(fac_l, fac_r, ang_l, ang_r):\n"
    "    left_ = (np.arange(32) < 16)[None].repeat(32, 0)\n"
    "    return {'valid': np.ones((32, 32), bool), 'part': np.zeros((32, 32), np.int16),\n"
    "            'isl': np.zeros((32, 32), np.int16), 'facing': np.where(left_, fac_l, fac_r).astype(np.float16),\n"
    "            'angle': np.where(left_, ang_l, ang_r).astype(np.float16)}\n")


HF = PROJ_SETUP + (  # the bracket high (V-groove, flat faces) with the bolt floater flat- or smooth-shaded
    "def high_flat(smooth_bolt):\n"
    "    build_crate()\n    make_high()\n"
    "    for p_ in bpy.data.objects['Bracket_high_bolt'].data.polygons:\n        p_.use_smooth = smooth_bolt\n"
    "    vb.asset('#Crate', part_workflows={'Bracket': 'highlow'})\n"
    "    for s_ in ('plan', 'pivot', 'hardsurface', 'highpoly'):\n        getattr(vb, s_)('#Crate')\n"
    "    return [(f.id, f.severity) for f in G.checks.run(G.asset.resolve('#Crate'))[0]\n"
    "            if f.id.startswith('bake.high_flat')]\n")


class HighFlat(BlenderCase):
    def test_flat_bolt_warns(self):  # 3c: Look 1 image 04, a flat-shaded sphere bakes its facets
        self.assertEqual(self.val("high_flat(False)", HF), [("bake.high_flat:Bracket_high_bolt", "warn")])

    def test_smooth_bolt_and_flat_groove_silent(self):  # a flat V-groove is hard surface, not tessellated curvature
        self.assertEqual(self.val("high_flat(True)", HF), [])


class CompareFrame(BlenderCase):
    def test_crease_shift_of_one_pixel_tolerated(self):  # 3c: strand creases one render pixel off are no bake error
        r = self.val("dev(cols, np.roll(cols, 1, axis=1))", FRAME)
        self.assertEqual(r, 0.0)

    def test_relief_parallax_tolerated_frontal_not(self):  # 3c: parallax = relief depth * tan(view angle)
        r = self.val("[dev(cols, np.roll(cols, 2, axis=1), f_, 0.003) for f_ in (0.8, 1.0)] + "
                     "[dev(cols, np.roll(cols, 2, axis=1), 0.8, 0.0)]", FRAME)
        self.assertEqual(r[0], 0.0, r)  # 3 mm relief at 37 degrees, 1000 px/m: 1 + 2 px
        self.assertGreater(r[1], 0.2, r)  # frontal: 1 px
        self.assertGreater(r[2], 0.2, r)  # no relief (midpoly, bevelbake): 1 px

    def test_tilt_still_deviates(self):
        r = self.val("dev(np.zeros((32, 32)), np.full((32, 32), np.tan(np.radians(30))))", FRAME)
        self.assertEqual(r, 1.0)

    def test_curved_island_counts_where_frontal(self):  # 3c: a tube's strip faces every view only in part
        r = self.val("[(v['px'], v['dev'], v['view']) for v in (bc.stats({'a': half(1.0, 0.6, 0.0, 40.0), "
                     "'b': half(0.6, 1.0, 40.0, 0.0)}, {0})[(0, 0)], bc.stats({'a': half(0.6, 0.6, 20.0, 20.0)}, "
                     "{0})[(0, 0)])]", FRAME + HALF)
        (px, dev, _v), (px2, dev2, view2) = r
        self.assertGreater(px, 300, r)  # both frontal halves, each in its own view
        self.assertEqual(dev, 0, r)     # the grazing halves (40 degrees off) are not counted
        self.assertEqual((dev2, view2), (px2, "a"), r)  # no frontal view: the most frontal one counts

    def test_parallax_told_from_frontal_pixels(self):  # E6: rope knot islands deviated only at a slant
        r = self.val("[(v['px'], v['dev'], v['front_px'], v['front_dev'], bk.parallax(v)) for v in ("
                     "bc.stats({'a': half(1.0, 0.8, 0.0, 40.0)}, {0})[(0, 0)], "
                     "bc.stats({'a': half(1.0, 0.8, 40.0, 40.0)}, {0})[(0, 0)])] + "
                     "[bk.parallax({'px': 900, 'dev': 300, 'front_px': 20, 'front_dev': 0})]", FRAME + HALF + (
                         "bk = importlib.import_module(G.__name__ + '.bakechecks')\n"))
        (px, dev, fpx, fdev, par), (_px2, dev2, fpx2, fdev2, par2), few = r
        self.assertGreater(dev, 300, r)                # the slanted half deviates ...
        self.assertEqual((fpx > 300, fdev, par), (True, 0, True), r)  # ... the frontal half does not: parallax
        self.assertEqual((fdev2, par2), (fpx2, False), r)  # deviates frontally too: a wrong map, not parallax
        self.assertGreater(dev2, dev, r)
        self.assertFalse(few, r)                       # too few frontal pixels to tell

    def test_parallax_shift_measured_across_the_view(self):  # E6: the bake ray's hit as the camera sees it
        r = self.val("[round(float(bc.shift_px(np.zeros((3, 3)), hit_, fw_[k_], 1000.0)[k_]), 3) for k_ in range(3)]",
                     FRAME + "hit_ = np.array([[0.0, 0.0, -0.003], [0.0, 0.0, -0.003], [np.nan] * 3])\n"
                     "fw_ = [(0.0, 0.0, -1.0), (0.0, 0.7071, -0.7071), (0.0, 0.0, -1.0)]\n")
        self.assertEqual(r, [0.0, 2.121, 0.0], r)  # along the view: none; 3 mm at 45 degrees: 2.1 px; no hit: 0

    def test_pixels_shifted_by_parallax_not_counted(self):  # E6: knot grooves seen at a slant compared other points
        r = self.val("[(v['px'], v['dev']) for v in (bc.stats({'a': fr_}, {0})[(0, 0)], bc.stats({'a': fr2}, {0})"
                     "[(0, 0)])]", FRAME + (
                         "ids = np.ones((32, 32, 4))\nids[..., 2] = 2.0\n"
                         "sh = np.where(np.arange(32) < 16, 0.5, 3.0)[None].repeat(32, 0)\n"
                         "ref = np.where(np.arange(32) < 16, 0.0, np.tan(np.radians(40)))[None].repeat(32, 0)\n"
                         "fr_ = bc.frame(img(np.zeros((32, 32))), img(ref), ids, (0.0, 0.0, -1.0), None, None, sh)\n"
                         "fr2 = bc.frame(img(np.zeros((32, 32))), img(ref), ids, (0.0, 0.0, -1.0))\n"))
        (px, dev), (px2, dev2) = r
        self.assertEqual(dev, 0, r)          # the deviating half is shifted 3 px: not counted ...
        self.assertGreater(px, 300, r)       # ... the other half is
        self.assertGreater(dev2, 300, r)     # without a shift (cage object, no high) every pixel counts

    def test_reference_of_another_part_not_counted(self):  # 3c: a thin high shows the wall behind its low
        r = self.val("[int(fr_['valid'].sum()), bool(fr_['valid'][:, 16:].any()), int(fr2['valid'].sum())]", FRAME + (
            "ids = np.ones((32, 32, 4))\nids[..., 2] = 2.0\nrefid = ids.copy()\nrefid[:, 16:, 0] = 2.0\n"
            "fr_ = bc.frame(img(cols), img(cols), ids, (0.0, 0.0, -1.0), None, refid)\n"
            "fr2 = bc.frame(img(cols), img(cols), ids, (0.0, 0.0, -1.0), None, ids.copy())\n"))
        self.assertEqual(r, [512, False, 1024])


class QaView(BlenderCase):
    def test_qa_view_compare_crop(self):
        r = self.val("(d['text'], img_of(d).shape[:2], reds(d), line)", CMP + IMG + CAGE_CMP + (
            "d = G.qaview.crop(fid)\nline = vb.qa_view(fid)\n"))
        self.assertEqual(tuple(r[1]), (256, 256), r)
        self.assertGreater(r[2], 20, r)
        self.assertIn("front", r[0])
        self.assertLessEqual(len(r[0].split(" file:")[0].split()), 25, r)
        self.assertIn("file:", r[3])

    def test_qa_view_uv_overlap(self):
        r = self.val("(fid, magentas(d))", CMP + IMG + (
            "a = chain(kw={'unwrap': {'res': [256, 256], 'layout': layout_clash}})\nq = vb.qa('#Crate')\n"
            "fid = next(f.id for f in G.checks.run(a)[0] if f.id.startswith('uv.overlap:'))\n"
            "d = G.qaview.crop(fid)\n"))
        self.assertGreater(r[1], 0, r)

    def test_qa_view_generic(self):
        from tests.test_game_checks import Q
        r = self.val("(sorted(d), img_of(d).shape[1])", Q + IMG + (
            "clean()\nto('freeze')\nedit(bpy.data.objects['Box_bake'], lambda bm: bm.verts.new((5.0, 5.0, 5.0)))\n"
            "q = vb.qa('#Q')\nd = G.qaview.crop('topo.loose:Box_bake')\n"))
        self.assertIn("image", r[0])
        self.assertEqual(r[1], 256)

    def test_qa_view_unknown_id(self):  # Review Focus 3
        r = self.val("(d1, d2)", FIX + SMALL + (
            "ids0 = [f.id for f in G.checks.run(a)[0] if f.id.startswith('bake.miss')]\n"
            "q0 = vb.qa('#Crate')\nq1 = vb.qa('#Crate', fix='safe')\n"
            "d1 = G.qaview.crop('bake.miss:Nope#9')\nd2 = G.qaview.crop(ids0[0])\n"))
        for d in r:
            self.assertEqual(sorted(d), ["text"], r)
            self.assertNotIn("\n", d["text"])
            self.assertIn("no finding", d["text"])

    def test_view_mode_qa_via_core(self):
        r = self.val("(sorted(d), d.get('mime'))", CMP + IMG + CAGE_CMP + (
            "d = P.core.handle('view', {'mode': 'qa', 'target': fid})\n"))
        self.assertIn("image", r[0])
        self.assertEqual(r[1], "image/jpeg")


TILES = (
    "def tiles(d):\n    a_ = img_of(d)[::-1]\n    h_, w_ = a_.shape[0] // 2, a_.shape[1] // 2\n"  # reading order
    "    return [a_[:h_, :w_], a_[:h_, w_:], a_[h_:, :w_], a_[h_:, w_:]]\n"
    "def stds(d):\n    return [round(float(t[..., :3].std()), 4) for t in tiles(d)]\n"
    "def colours(t):\n    r_, g_, b_ = t[..., 0], t[..., 1], t[..., 2]\n"
    "    return {'blue': int(((b_ > 0.6) & (r_ < 0.4) & (g_ < 0.6)).sum()),\n"
    "            'green': int(((g_ > 0.6) & (r_ < 0.4) & (b_ < 0.4)).sum()),\n"
    "            'red': int(((r_ > 0.6) & (g_ < 0.4) & (b_ < 0.4)).sum())}\n")


BIG = PROJ_SETUP + (  # 3a ruling: vb.status must stay cheap with a dense high
    "import time\n"
    "build_crate()\nh = make_high()\nm_ = h.modifiers.new('S', 'SUBSURF')\nm_.levels = m_.render_levels = 1\n"
    "while True:\n"
    "    dg_ = bpy.context.evaluated_depsgraph_get()\n"
    "    if len(h.evaluated_get(dg_).data.vertices) >= 500_000:\n        break\n"
    "    m_.levels = m_.render_levels = m_.levels + 1\n"
    "me_ = bpy.data.meshes.new_from_object(h.evaluated_get(dg_), depsgraph=dg_)\n"
    "h.modifiers.clear()\nh.data = me_\n"
    "vb.asset('#Crate', part_workflows={'Bracket': 'highlow'})\n"
    "for s_ in ('plan', 'pivot', 'hardsurface', 'highpoly', 'lowpoly', 'freeze'):\n"
    "    r_ = getattr(vb, s_)('#Crate')\n"
    "    assert not any(w in r_ for w in ('rolled back', 'conflict', 'needs', 'failed')), r_\n"
    "r_ = vb.unwrap('#Crate', res=[256, 256])\nassert 'rolled back' not in r_, r_\n"
    "r_ = vb.bake('#Crate', maps=['normal'], budget_s=600)\nassert 'job' not in r_, r_\n"
    "first = vb.status('#Crate')\nt0 = time.perf_counter()\nsecond = vb.status('#Crate')\n"
    "dt = time.perf_counter() - t0\n")


class StatusBig(BlenderCase):
    def test_status_big_high_fast(self):
        r = self.val("(len(h.data.vertices), dt, first == second, second)", BIG)
        self.assertGreaterEqual(r[0], 500_000, r)
        self.assertTrue(r[2], r)
        self.assertLessEqual(r[1], 1.5, r)

    def test_big_mesh_digest_follows_edits(self):  # the cached digest of a dense mesh must not go stale
        r = self.val("(d1 != d2, d2 == d3, d3 != d4)", G_ + (
            "import bpy\nbpy.ops.mesh.primitive_grid_add(x_subdivisions=600, y_subdivisions=600)\n"
            "me = bpy.context.active_object.data\nassert len(me.vertices) >= 200_000\n"
            "d1 = G.facets.geometry(me)\nme.vertices[123457].co.z += 0.01\nbpy.context.view_layer.update()\n"
            "d2 = G.facets.geometry(me)\nd3 = G.facets.geometry(me)\n"
            "me.vertices[7].co.z += 0.01\n"  # no depsgraph update in between: geometry() evaluates it
            "d4 = G.facets.geometry(me)\n"))
        self.assertEqual(r, (True, True, True))


class LookScript(unittest.TestCase):
    def test_look_script_quick(self):
        import glob
        import sys
        import tempfile
        from tests._blender import run_script
        out = tempfile.mkdtemp(prefix="vb_look_test_")
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        r = run_script([sys.executable, os.path.join(root, "scripts", "look_etappe3.py"), "--quick", "--out", out],
                       timeout=1500)
        self.assertEqual(r.returncode, 0, r.stdout[-2000:] + r.stderr[-3000:])
        pngs = glob.glob(os.path.join(out, "*.png"))
        self.assertGreaterEqual(len(pngs), 8, (pngs, r.stdout[-1500:]))
        with open(os.path.join(out, "index.md"), encoding="utf-8") as f:
            index = f.read()
        for p_ in pngs:
            self.assertIn(os.path.basename(p_), index)
        self.assertGreaterEqual(index.count("**Frage:**"), 8, index)


STOPRUN = (  # unwrap answers 'rolled back' (a stop inside the rerun of an applied round)
    "orig_run = G.step.run\n"
    "def fake_run(name, target, *a_, **k_):\n"
    "    if name == 'unwrap':\n        return 'unwrap Crate: rolled back: test'\n"
    "    return orig_run(name, target, *a_, **k_)\n")


class FinalFixes(BlenderCase):
    """Fixes of the final review of stage 3b."""

    def test_compare_skips_islands_off_the_layout(self):  # I1: islands outside the layout's tiles are not compared
        r = self.val("sorted(vals)", CMP + (
            "import numpy as np\na = cmp()\n"
            "o = next(x for x in a.generated() if x.name == 'Bracket_bake')\n"
            "ctx = G.checks.QaCtx(a)\nisl = G.uvchecks._islands(ctx, o)[0][0]\n"
            "polys = {int(p) for p in np.unique(ctx.arrays(o).lp[isl.loops])}\n"
            "uvl = o.data.uv_layers.active.data\n"
            "for l in isl.loops:\n    uvl[int(l)].uv.x += 1.0\n"
            "o.data.update()\n"
            "st = G.step.REGISTRY['bake_compare']()\n"
            "payload, objs = st._payload(a, {'samples': 16}, {}, G.steps.bake_compare._composes(a))\n"
            "part = next(p for p in payload['parts'] if p['low'] == 'Bracket_bake')\n"
            "vals = {part['isl'][p] for p in polys}\n"))
        self.assertEqual(r, [-1])

    def test_failed_compare_reported_not_resubmitted(self):  # I2: a finding; one retry, then no new job
        r = self.val("([r1[:7], r2[:7], r3[:7]], fids, n2, n3, j2 == j3)", CMP + (
            "a = cmp()\n"
            "def go():\n    return G.step.run('bake_compare', a, faults=['fail'], budget_s=300).split(': ', 1)[-1]\n"
            "r1 = go()\nfids = [f.id for f in G.checks.run(a)[0] if f.id.startswith('bake.compare')]\n"
            "r2 = go()\nn2, j2 = crec().get('fails'), crec().get('failed_job')\n"
            "r3 = go()\nn3, j3 = crec().get('fails'), crec().get('failed_job')\n"))
        self.assertEqual(r[0], ["failed:"] * 3, r)
        self.assertEqual(r[1], ["bake.compare:render"], r)
        self.assertEqual((r[2], r[3], r[4]), (2, 2, True), r)  # the third call submits no job

    def test_fix_waits_for_compare(self):  # I3: a busy comparison pauses the loop instead of scoring zero
        r = self.val("(lines[0], lines[-1], len(lines))", FIX + SMALL + (
            "import time\nlines = [vb.qa('#Crate', fix='safe', budget_s=0)]\n"
            "while 'call again' in lines[-1] and len(lines) < 400:\n"
            "    time.sleep(0.5)\n    lines.append(vb.qa('#Crate', fix='safe', budget_s=0))\n"))
        self.assertRegex(r[0], r"fix waits for bake_compare \(job \d+\); call again", r)
        self.assertIn("fixed in 1 round", r[1], r)

    def test_fix_stop_restores_round(self):  # I4a: a stop inside the rerun puts the round's parameters back
        r = self.val("(line, 'margin_px' in ex)", BK + MARGIN + STOPRUN + (
            "a = chain({'texel': 90})\nwant('test.six', 6, lambda m: m != 6)\nG.step.run = fake_run\n"
            "try:\n    line = vb.qa('#Crate', fix='safe')\nfinally:\n    G.step.run = orig_run\n    unwant()\n"
            "ex = G.asset.resolve('#Crate').explicit.get('step_params', {}).get('unwrap', {}).get('*', {})\n"))
        self.assertIn("fix stopped at unwrap: rolled back", r[0])
        self.assertIn("restored unwrap margin_px", r[0])
        self.assertFalse(r[1], r)

    def test_fix_abandoned_when_params_changed(self):  # I4b: a paused round never overwrites a newer user value
        r = self.val("(l1, l2, cage_of('Bracket'))", FIX + SMALL + (
            "q0 = vb.qa('#Crate')\nl1 = vb.qa('#Crate', fix='safe', budget_s=0)\n"
            "rb0 = vb.bake('#Crate', budget_s=300)\n"  # the round's own job ends first
            "rb = vb.bake('#Crate', cage={'Bracket': 0.02}, budget_s=300)\n"
            "l2 = vb.qa('#Crate', fix='safe')\n"))
        self.assertRegex(r[0], r"fix waits for bake \(job \d+\); call again", r)
        self.assertIn("fix abandoned: bake cage changed", r[1])
        self.assertEqual(r[2], 0.02, r)

    def test_number_cage_expands_to_parts(self):  # I5: a cage number keeps holding for the other parts
        r = self.val("sorted(c[('bake', 'cage')].items())", BK + (
            "a = chain({'part_workflows': {'Lid': 'highlow', 'Bracket': 'highlow'}}, steps=('plan',))\n"
            "a.set(step_params={'bake': {'*': {'cage': 0.02}}})\n"
            "f = G.step.Finding('bake.miss:Bracket#0', 'warn', 'Bracket#0', 't', 'f',\n"
            "                   G.step.Action('bake', 'cage', {'Bracket': 0.05}))\n"
            "c = G.converge.candidates(a, [f], {})\n"))
        self.assertEqual(r, [("Bracket", 0.05), ("Lid", 0.02)])


class Sheet(BlenderCase):
    def test_sheet_four_tiles(self):
        r = self.val("(d['text'], img_of(d).shape[:2], stds(d))", CMP + IMG + TILES + (
            "a = cmp()\nq = vb.qa('#Crate')\nd = G.qaview.sheet('#Crate')\n"))
        self.assertEqual(tuple(r[1]), (600, 600), r)
        for s in r[2]:
            self.assertGreater(s, 0.02, r)
        self.assertLessEqual(len(r[0].split(" 600x600")[0]), 200, r)
        self.assertLessEqual(600 * 600 // 750, 500)  # spec 20: check sheet about 500 tokens
        self.assertRegex(r[0].split("\n")[-2], r"^look: values \d\.\d\d-\d\.\d\d \(median \d\.\d\d\) under the sheet light", r)
        design = r[0].split("\n")[-1]
        self.assertRegex(design, r"^design: \d\.\d\d x \d\.\d\d x \d\.\d\d m, "
                                 r"1 px = \d+\.\d mm at the design camera", r)
        self.assertTrue(design.endswith("(design checklist: game-assets.md)"), r)
        self.assertLessEqual(len(design), 300, r)

    def test_sheet_renders_only_the_asset(self):
        # spec 16: the sheet shows the asset's meshes alone, not sources, LODs or a red box around them
        r = self.val("(reds_beauty, veil.hide_render, hid, len(objs))", CMP + IMG + TILES + (
            "a = cmp()\nq = vb.qa('#Crate')\nobjs = G.qaview._meshes(a)\n"
            "from mathutils import Vector\n"
            "pts = [o.matrix_world @ Vector(c) for o in objs for c in o.bound_box]\n"
            "mid = sum(pts, Vector()) / len(pts)\n"
            "bpy.ops.mesh.primitive_cube_add(size=8.0, location=mid)\nveil = bpy.context.active_object\n"
            "veil.name = 'Veil'\nm = bpy.data.materials.new('VeilRed')\nm.use_nodes = True\n"
            "b = m.node_tree.nodes['Principled BSDF']\nb.inputs['Base Color'].default_value = (1, 0, 0, 1)\n"
            "b.inputs['Emission Color' if 'Emission Color' in b.inputs else 'Emission'].default_value = (1, 0, 0, 1)\n"
            "b.inputs['Emission Strength'].default_value = 1.0\nveil.data.materials.append(m)\n"
            "before = {o.name: o.hide_render for o in bpy.context.scene.objects}\n"
            "d = G.qaview.sheet('#Crate')\n"
            "t = tiles(d)[0]\nreds_beauty = int((t[..., 0] - t[..., 1:3].max(-1) > 0.25).sum())\n"
            "hid = [n for n, h in before.items() if bpy.data.objects[n].hide_render != h]\n"))
        self.assertLess(r[0], 300 * 300 // 100, r)  # without isolation: 89417 of 90000 pixels reddish
        self.assertEqual(r[1:3], (False, []), r)  # hide_render of every object as before
        self.assertGreater(r[3], 0, r)

    def test_look_line(self):
        # synthetic beauty tiles: grey background, the asset a block in the middle
        r = self.val("(look(dark), look(flat), look(good), look(empty))", G_ + (
            "import numpy as np\nlook = G.qaview.look_line\n"
            "def tile(fill):\n    t = np.full((60, 60, 3), 0.25, np.float32)\n    fill(t[15:45, 15:45])\n    return t\n"
            "dark = tile(lambda b: b.__setitem__(Ellipsis, 0.03))\n"
            "flat = tile(lambda b: b.__setitem__(Ellipsis, 0.55))\n"
            "def ramp(b):\n    b[...] = np.linspace(0.1, 0.8, b.shape[1])[None, :, None]\n"
            "good = tile(ramp)\nempty = tile(lambda b: None)\n"))
        self.assertIn("reads dark", r[0])
        self.assertIn("flat values", r[1])
        self.assertTrue(r[2].endswith(", ok"), r[2])
        self.assertEqual(r[3], "look: the asset is not visible on the beauty tile")

    def test_sheet_density_colors(self):
        r = self.val("colours(tiles(d)[2])", CMP + IMG + TILES + (
            "a = chain({'texel': 1024})\nd = G.qaview.sheet('#Crate')\n"))
        self.assertGreater(r["blue"], max(r["green"], r["red"]), r)

    def test_sheet_without_bake(self):
        r = self.val("(d['text'], stds(d)[3])", CMP + IMG + TILES + (
            "a = chain({'texel': 90})\nd = G.qaview.sheet('#Crate')\n"))
        self.assertIn("no bake", r[0])
        self.assertLess(r[1], 0.02, r)

    def test_view_mode_qa_asset_is_sheet(self):
        r = self.val("(sorted(d), d['text'].split(':')[0])", CMP + IMG + (
            "a = chain({'texel': 90})\nd = P.core.handle('view', {'mode': 'qa', 'target': '#Crate'})\n"))
        self.assertIn("image", r[0])
        self.assertEqual(r[1], "check sheet Crate")


DESIGN = Q + "def design():\n    return G.qaview.design_line(G.asset.resolve('#Q'))\n"


class Design(BlenderCase):
    def test_sharp_boxes_and_dense_part(self):
        r = self.val("design()", DESIGN + (
            "box('Box')\nbox('Side', loc=(0.8, 0.0, 0.25))\nd = box('Dense', loc=(1.6, 0.0, 0.25))\n"
            "edit(d, lambda bm: bmesh.ops.subdivide_edges(bm, edges=bm.edges[:], cuts=6, use_grid_fill=True))\n"
            "vb.asset('#Q')\n"))
        self.assertTrue(r.startswith("design: 2.10 x 0.50 x 0.50 m"), r)
        self.assertIn("detail tris/m2 vs median: Dense 49.0x", r)
        self.assertIn("sharp edges without chamfer 100% of the form edges", r)

    def test_chamfered_box_even_detail(self):
        r = self.val("design()", DESIGN + (
            "for n_, x_ in (('Box', 0.0), ('Lid', 0.8)):\n"
            "    edit(box(n_, loc=(x_, 0.0, 0.25)), lambda bm: bmesh.ops.bevel(bm, geom=bm.edges[:] + bm.verts[:], "
            "offset=0.02, segments=1, affect='EDGES'))\n"
            "vb.asset('#Q')\n"))
        self.assertIn("detail even (tris/m2 within 3x of the median)", r)
        self.assertIn("sharp edges without chamfer 0% of the form edges", r)


# synthetic texture sets for the realism checks (lookchecks): a 256 x 256 mm plate at 1 mm per texel with a convex
# 90 degree edge along its left side (column 0) and an occluded strip (AO 0.5) at the bottom
SYN = G_ + (
    "import numpy as np\nLK = G.lookchecks\nN = 256\n"
    "x_ = np.repeat(np.arange(N, dtype=float)[None, :], N, 0) * 0.001 + 0.0005\n"
    "def noise(seed, sigma_mm):\n"
    "    n_ = LK.blur(np.random.default_rng(seed).normal(size=(N, N)), np.ones((N, N), bool), sigma_mm)\n"
    "    return (n_ - n_.mean()) / n_.std()\n"
    "def plate(rough=0.45, rvar=0.0, lum=0.3, cvar=0.0, band=0.0, cav=0.0, tilt=0.0, chamfer=0.0):\n"
    "    R_ = rough * (1.0 + rvar * noise(1, 1.5))\n"
    "    L_ = lum * (1.0 + cvar * noise(2, 20.0)) * np.ones((N, N))\n"
    "    L_ = np.where(x_ < 0.003, L_ + band, L_)\n"   # wear: a band 3 mm wide along the edge
    "    ao_ = np.ones((N, N))\n    ao_[:40] = 0.5\n"
    "    L_ = np.where(ao_ < 0.7, L_ * (1.0 - cav), L_)\n"
    "    t_ = np.radians(np.where(x_ < 0.003, tilt, 0.0))\n"   # the normal map rounds the edge within 3 mm
    "    nrm = np.stack([0.5 - 0.5 * np.sin(t_), np.full((N, N), 0.5), 0.5 + 0.5 * np.cos(t_)], -1)\n"
    "    one = lambda c_: np.concatenate([c_[..., None].repeat(3, -1), np.ones((N, N, 1))], -1).astype(np.float32)\n"
    "    maps = {'BaseColor': one(np.clip(L_, 0, 1)), 'Roughness': one(np.clip(R_, 0, 1)),\n"
    "            'Metallic': one(np.zeros((N, N))), 'Normal': np.concatenate([nrm, np.ones((N, N, 1))], -1)}\n"
    "    deg = 45.0 if chamfer else 90.0\n"
    "    E = {'ta': np.zeros(1, np.int64), 'tb': np.ones(1, np.int64), 'len': np.array([0.256]),\n"
    "         'deg': np.array([deg]), 'convex': np.array([True]), 's': np.array([chamfer or 0.256]),\n"
    "         'mat': np.zeros(1, np.int64)}\n"
    "    return {'maps': maps, 'mat': np.zeros((N, N), np.int64), 'step': np.full((N, N), 0.001), 'dist': x_,\n"
    "            'sharp': x_ if not chamfer else np.full((N, N), np.inf), 'ao': ao_, 'E': E, 'keys': ['Paint'],\n"
    "            'presets': [{'preset': 'painted_metal', 'rough_var': 0.05, 'color_var': 0.08, 'wear': 0.45,\n"
    "                         'dirt': 0.3}], 'objs': []}\n"
    "def preset_plate(name, bakes=False):\n"   # a 0.25 m quad at 1024 px/m, generated from the preset like tests/test_texgen make
    "    res_, size_ = 256, 0.25\n"
    "    uv_ = np.array([[[0, 0], [1, 0], [1, 1]], [[0, 0], [1, 1], [0, 1]]], dtype=np.float64)\n"
    "    P_ = np.concatenate([uv_ * size_, np.zeros((2, 3, 1))], -1)\n"
    "    corner_ = {'P': P_, 'N': np.tile([0.0, 0.0, 1.0], (2, 3, 1)), 'T': np.tile([1.0, 0.0, 0.0], (2, 3, 1)),\n"
    "               'S': np.ones((2, 3))}\n"
    "    tri_, bary_ = G.texgen.rasterize(uv_, res_, res_)\n"
    "    face_ = {'mat': np.array([0, 0]), 'part': np.array([0, 0])}\n"
    "    parts_ = [{'a1': (1.0, 0.0, 0.0), 'a2': (0.0, 1.0, 0.0), 'c': (0.1, 0.12, -0.06)}]\n"
    "    pr_ = G.materials.resolve(name)\n"
    "    bk_ = {}\n"
    "    if bakes:\n"
    "        ao_ = np.ones((N, N), np.float32)\n        ao_[:, -40:] = 0.3\n"
    "        cv_ = np.full((N, N), 0.5, np.float32)\n        cv_[:, :12] = 1.0\n"
    "        bk_ = {'ao': ao_, 'curvature': cv_}\n"
    "    o_ = G.texgen.generate(tri_, bary_, corner_, face_, bk_, [pr_], parts_, res_ / size_)\n"
    "    one_ = lambda c_: np.concatenate([c_[..., None].repeat(3, -1), np.ones((N, N, 1))], -1).astype(np.float32)\n"
    "    d_ = plate()\n"
    "    nrm_ = np.concatenate([o_['normal'], np.ones((N, N, 1))], -1).astype(np.float32)\n"
    "    d_['maps'] = {'BaseColor': np.concatenate([np.clip(o_['basecolor'], 0, 1), np.ones((N, N, 1))], -1).astype(np.float32),\n"
    "                  'Roughness': one_(o_['roughness']), 'Metallic': one_(o_['metallic']), 'Normal': nrm_}\n"
    "    d_['presets'] = [pr_]\n"
    "    return d_\n"
    "class Ctx:\n"
    "    def __init__(self, d_):\n        self._look, self.ppm, self.a = {'main': d_}, 1024.0, None\n"
    "def look(d_):\n"
    "    c_ = Ctx(d_)\n"
    "    f_ = [f for n_ in G.calibrate.LOOK_CHECKS for f in G.checks.REGISTRY[n_].fn(c_) or []]\n"
    "    return sorted(f.id for f in f_), max([len(f'{f.id}: {f.text} -> {f.fix}') for f in f_] or [0])\n"
    "def m(d_):\n"
    "    s_ = LK.measure(d_, 0, 1024.0)\n"
    "    return {k: (round(v, 4) if isinstance(v, float) else v) for k, v in s_.items()}\n")
TOY = "plate()"
REAL = "plate(rvar=0.1, cvar=0.2, band=0.15, cav=0.25, tilt=20.0)"


class LookMetrics(BlenderCase):
    """Realism measures on synthetic plates (docs/kalibrierung.md, 'Realismus')."""

    def test_blur_spread_and_distance(self):
        r = self.val("(b, far, d, sd0, sd1)", SYN + (
            "msk = np.zeros((N, N), bool)\nmsk[:, :20] = True\n"
            "bl = LK.blur(np.full((N, N), 3.0), msk, 4.0)\n"
            "b, far = round(float(bl[5, 25]), 6), bool(np.isnan(bl[5, 200]))\n"
            "d0 = np.full((N, N), np.inf)\nd0[:, 0] = 0.0\n"
            "dd = LK.spread_dist(d0, np.full((N, N), 0.001), np.ones((N, N), bool), 0.02)\n"
            "d = [round(float(dd[100, k]), 6) for k in (0, 5, 19)] + [bool(np.isinf(dd[100, 40]))]\n"
            "sd0 = LK.local_spread(np.full((N, N), 0.4), np.ones((N, N), bool), 0.5, 5.0)\n"
            "sd1 = round(LK.local_spread(0.1 * noise(3, 0.5), np.ones((N, N), bool), 0.0, 25.0), 3)\n"))
        b, far, d, sd0, sd1 = r
        self.assertEqual((b, far), (3.0, True), r)          # a masked mean of a constant stays it; no mask near: nan
        self.assertEqual(d[:3], [0.0, 0.005, 0.019], r)      # chamfer distance along a row of 1 mm texels
        self.assertTrue(d[3], r)                             # beyond the reach: inf
        self.assertAlmostEqual(sd0, 0.0, places=6, msg=r)   # a constant does not vary
        self.assertAlmostEqual(sd1, 0.1, delta=0.02, msg=r)  # the local spread of unit noise times 0.1

    def test_new_presets_have_life(self):
        names = ("stone", "concrete", "plaster", "fabric", "leather", "ceramic")
        r = self.val(f"[look(preset_plate(n_))[0] for n_ in {names!r}]", SYN)
        for name, ids in zip(names, r):
            with self.subTest(name):
                self.assertNotIn("look.gloss:Paint", ids)
                self.assertNotIn("look.color:Paint", ids)

    def test_lightly_worn_ceramic_stays_in_the_polished_band(self):
        """look.color is skipped only while the median roughness is below the gloss band (0.15): a ceramic with
        light wear must stay under it (dirt makes the glaze matte; docs/texturierung.md)."""
        spec = "{'preset': 'ceramic', 'wear': 0.15, 'chip': 0.1}"
        rough, ids = self.val(f"(m(preset_plate({spec}, True))['rough'], look(preset_plate({spec}, True))[0])", SYN)
        self.assertLess(rough, 0.15, rough)
        self.assertNotIn("look.color:Paint", ids)

    def test_toy_plate_lacks_every_cue(self):
        toy, real = self.val(f"(m({TOY}), m({REAL}))", SYN)
        self.assertLess(toy["gloss"], 0.022, toy)            # GLOSS_MIN: one roughness everywhere
        self.assertLess(toy["color"], 0.045, toy)            # COLOR_MIN
        self.assertLess(abs(toy["edge_L"]), 1.0, toy)        # no wear band
        self.assertLess(abs(toy["cav_L"]), 0.01, toy)        # cavities as bright as open surface
        self.assertEqual((toy["sharp_share"], toy["hard_share"]), (1.0, 1.0), toy)  # sharp, the normal map flat
        self.assertGreater(real["gloss"], 0.05, real)
        self.assertGreater(real["color"], 0.1, real)
        self.assertGreater(real["edge_L"], 20.0, real)       # +0.15 linear-ish on 0.3: about 38 sRGB levels
        self.assertLess(real["cav_L"], -0.2, real)
        self.assertGreater(real["nm_tilt"], 15.0, real)
        self.assertEqual(real["sharp_share"], 0.0, real)     # the normal map rounds it over 3 px

    def test_checks_flag_toy_not_real(self):
        r = self.val(f"(look({TOY}), look({REAL}), look(plate(rvar=0.1, cvar=0.2, band=0.15, cav=0.25, "
                     "chamfer=0.002)), look(plate(rvar=0.1, cvar=0.2, band=0.15, cav=0.25, chamfer=0.0005)))", SYN)
        toy, real, chamfered, thin = r
        self.assertEqual(toy[0], ["look.cavity:Paint", "look.color:Paint", "look.edges:Paint", "look.gloss:Paint",
                                  "look.sharp:Paint"], r)
        self.assertLessEqual(toy[1], 96, r)                  # finalize shows qa lines up to 96 characters
        self.assertEqual(real[0], [], r)
        self.assertEqual(chamfered[0], [], r)                # a 2 mm chamfer: 2 px at the design camera
        self.assertEqual(thin[0], ["look.sharp:Paint"], r)   # 0.5 mm: under a pixel

    def test_intent_and_gloss_band_gate(self):
        r = self.val("(look(p0), look(p1), look(p2))", SYN + (
            "p0 = plate()\np0['presets'] = [{'preset': 'plastic', 'wear': 0.0, 'dirt': 0.0}]\n"  # no wear asked
            "p1 = plate(rough=0.08)\n"     # polished: one roughness reads as a mirror, colour shows the scene
            "p2 = plate(rough=0.8)\n"))    # matte: no highlight to vary
        p0, p1, p2 = r
        self.assertEqual(p0[0], ["look.color:Paint", "look.gloss:Paint", "look.sharp:Paint"], r)
        self.assertEqual(p1[0], ["look.cavity:Paint", "look.edges:Paint", "look.sharp:Paint"], r)
        self.assertEqual(p2[0], ["look.cavity:Paint", "look.color:Paint", "look.edges:Paint", "look.sharp:Paint"], r)

    def test_edges_inside_another_part_are_hidden(self):
        # a 2 cm peg half in a 10 cm block (a face set into a hammer head): the 4 edges of its end inside the block
        # are buried, the 4 of its outer end and its sides not, nor any edge of the block
        r = self.val("(int(bur[:na].sum()), int(bur[na:].sum()), sorted(round(float(z), 3) for z in mid))", SYN + (
            "import bpy\n"
            "a_ = vb.mesh('cube', 'Block', size=0.1, loc=(0, 0, 0.05))\n"
            "b_ = vb.mesh('cube', 'Peg', size=0.02, loc=(0, 0, 0.104))\n"
            "bpy.context.view_layer.update()\n"
            "na = len(LK.tri_geometry(a_)[2]['ta'])\n"
            "P_, _a, E_ = LK.geometry([a_, b_])\n"
            "bur = LK.buried(P_, E_)\n"
            "mid = E_['mid'][bur][:, 2]\n"))
        self.assertEqual(r[:2], (0, 4), r)
        self.assertEqual(r[2], [0.094] * 4, r)              # the peg's end 6 mm inside the block


LOOKQ = Q + (  # two 20 cm boxes: Plain (midpoly, 0.5 mm chamfer, a flat preset) and Worn (bevelbake 5 mm, worn)
    "def look_asset():\n"
    "    for n_, x_ in (('Plain', 0.0), ('Worn', 0.4)):\n"
    "        o_ = box(n_, dims=(0.2, 0.2, 0.2), loc=(x_, 0.0, 0.1))\n"
    "        o_.data.materials.append(bpy.data.materials.new(n_ + 'Mat'))\n"
    "    plain = {'preset': 'painted_metal', 'rough_var': 0.0, 'color_var': 0.0, 'wear': 0.05, 'dirt': 0.0,\n"
    "             'scratches': 0.0}\n"
    "    worn = {'preset': 'painted_metal', 'rough_var': 0.15, 'color_var': 0.6, 'wear': 0.8, 'dirt': 0.5}\n"
    "    vb.asset('#Q', res=1024, part_workflows={'Worn': 'bevelbake'},\n"
    "             materials={'PlainMat': plain, 'WornMat': worn})\n"
    "    for s_, kw_ in (('plan', {}), ('pivot', {}), ('hardsurface', {'radius': 0.005, 'width': 0.0005}),\n"
    "                    ('freeze', {}), ('unwrap', {}),\n"
    "                    ('bake', {'maps': ['normal', 'ao', 'curvature'], 'samples': 16, 'curvature_px': 6.0,\n"
    "                              'budget_s': 1500}),\n"
    "                    ('texture', {'budget_s': 600})):\n"
    "        r_ = getattr(vb, s_)('#Q', **kw_)\n"
    "        assert not any(w in r_ for w in ('rolled back', 'conflict', 'needs', 'failed', 'job')), r_\n"
    "    return G.asset.resolve('#Q')\n")


class LookPipeline(BlenderCase):
    """The realism checks on a textured asset: a plain primitive is flagged, a worn and rounded one passes (bake
    and texture: about 6 minutes on 4 CPUs)."""

    def test_plain_box_flagged_worn_box_passes(self):
        r = self.val("(look, qa, view)", LOOKQ + (
            "a = look_asset()\n"
            "look = sorted(f.id for f in G.checks.run(a)[0] if f.id.startswith('look.'))\n"
            "qa = vb.qa('#Q')\n"
            "_i, m_, c_ = G.qaview.WAYS['look.edges'](a, 'PlainMat')\nview = (bool(m_.any()), c_)\n"))
        look, qa, view = r
        self.assertEqual(look, ["look.color:PlainMat", "look.edges:PlainMat", "look.gloss:PlainMat",
                                "look.sharp:PlainMat"], r)
        self.assertNotIn("clean", qa.split("\n")[0], r)  # warn findings stop a plain 'clean'
        self.assertIn("look.sharp:PlainMat: edges sharp: 100 % under 1 px (corpus 0-49 %) -> hardsurface width=0.003",
                      qa, r)
        self.assertRegex(qa, r"look.edges:PlainMat: edge wear 0.5-2 px: \+\d sRGB \(corpus 9.8-45\) -> wear=0.6\n",
                         r)  # wear 0.05 barely shows; the painted_metal wear_width (7 mm) covers the 2 px band
        self.assertEqual(list(view), [True, "qa_view PlainMat: base colour, red = 0.5-2 px off the edges (the wear "
                                            "band)"])


if __name__ == "__main__":
    unittest.main()
