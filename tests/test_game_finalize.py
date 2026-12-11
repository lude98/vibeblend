"""Stage 6: vb.finalize with wait budget, resume and atomic runs.
VIBEBLEND_BLENDER=... python -m unittest tests.test_game_finalize -v"""
import re
import unittest

from tests._blender import BlenderCase
from tests.test_game_pipeline import CRATE

FIN = CRATE + (
    "a = None\n"
    "import os, tempfile\n"
    "def fresh(**cfg):\n"  # saved into its own folder: the default export folder sits next to the file
    "    global a\n    build_crate()\n    vb.asset('#Crate', res=256, **cfg)\n"
    "    bpy.ops.wm.save_as_mainfile(filepath=os.path.join(tempfile.mkdtemp(), 'fin.blend'))\n"
    "    a = G.asset.resolve('#Crate')\n    return a\n"
    "def rec(key):\n    return G.ledger.current().step(a.uid, key) or {}\n"
    "def run_of(key):\n    return rec(key).get('run')\n"
    "def ao():\n    im = bpy.data.images['T_Crate_AO']\n    return (bpy.path.abspath(im.filepath), tuple(im.size))\n"
    "def open_run():\n    return G.ledger.current().asset(a.uid).get('finalize')\n"
    "def tagged():\n    return sum('atomic' in h for h in G.ledger.current().asset(a.uid).get('history', []))\n"
    "def bake_job():\n    return rec('bake/job').get('job')\n"
    "def to_job(atomic=False):\n"  # budget 0: each call does one step's work, then the bake job's line comes back
    "    seen_ = []\n"
    "    for _ in range(8):\n"
    "        r_ = vb.finalize('#Crate', budget_s=0, atomic=atomic)\n        seen_.append(r_)\n"
    "        if 'waits for' in r_.split('\\n')[0]:\n            return r_, '\\n'.join(seen_)\n"
    "    raise AssertionError(seen_)\n")


class FullRun(BlenderCase):
    def test_full_run_then_unchanged(self):
        r = self.val("(r1, r2, open_run(), s)", FIN + (
            "fresh()\nr1 = vb.finalize('#Crate', budget_s=300)\nr2 = vb.finalize('#Crate')\n"
            "s = vb.status('#Crate')\n"))
        r1, r2, run, s = r
        lines = r1.split("\n")
        self.assertTrue(lines[0].startswith("finalize Crate: done in "), r1)
        self.assertLessEqual(len(lines), 15, r1)
        self.assertLessEqual(len(r1), 1200, r1)
        names = [ln.split(":")[0].strip() for ln in lines[1:]]
        self.assertEqual(names[0], "plan", r1)
        self.assertIn("bake", names, r1)
        self.assertIn("export", names, r1)
        self.assertIn("qa", names, r1)  # finding lines may follow the qa line
        self.assertTrue(all(len(ln) <= 100 for ln in lines), r1)
        self.assertRegex(r2, r"^finalize Crate: unchanged \(\d+ steps\); qa ")
        self.assertNotIn("\n", r2)
        self.assertIsNone(run)
        self.assertNotIn("finalize run open", s)

    def test_dry_run_lists_downstream(self):
        r = self.val("(d0, d1, d2)", FIN + (
            "fresh()\nd0 = vb.finalize('#Crate', dry_run=True)\nvb.finalize('#Crate', budget_s=300)\n"
            "d1 = vb.finalize('#Crate', dry_run=True)\nvb.asset('#Crate', res=512)\n"
            "d2 = vb.finalize('#Crate', dry_run=True)\n"))
        self.assertTrue(r[0].startswith("finalize Crate: would run plan, pivot, hardsurface, freeze, unwrap, bake, "),
                        r[0])
        self.assertRegex(r[1], r"^finalize Crate: unchanged \(\d+ steps\)$")
        # res is asset config: plan reads it and reruns; the rest runs only where plan's outputs change
        self.assertRegex(r[2], r"^finalize Crate: would run plan, then if their outputs change pivot, .*unwrap, "
                               r"bake, merge, export \(0 unchanged\)$")


class Resume(BlenderCase):
    def test_budget_returns_job_and_resumes_same_job(self):
        r = self.val("(r1, s1, j1, r2, j2, open_run())", FIN + (
            "fresh()\nvb.finalize('#Crate', budget_s=300)\nvb.asset('#Crate', res=512)\n"
            "r1, seen = to_job()\ns1 = vb.status('#Crate')\nj1 = bake_job()\n"
            "r2 = vb.finalize('#Crate', budget_s=300)\nj2 = rec('bake/ao/body').get('job')\n"))
        r1, s1, j1, r2, j2, run = r
        self.assertRegex(r1.split("\n")[0], r"^finalize Crate: waits for bake: job \S+ (queued|running)")
        self.assertIn("call again to resume", r1)
        self.assertIn(f"waits for bake (job {j1})", s1)
        self.assertTrue(r2.startswith("finalize Crate: done in "), r2)
        self.assertIn("  bake: ", r2)
        self.assertNotIn("  unwrap: ", r2)  # done in the first call
        self.assertEqual(j2, j1)            # the same job, not a second bake
        self.assertIsNone(run)

    def test_paused_by_budget_runs_one_step_per_call(self):
        r = self.val("(r1, r2)", FIN + "fresh()\nr1 = vb.finalize('#Crate', budget_s=0)\nr2 = vb.finalize('#Crate', budget_s=0)\n")
        self.assertEqual(r[0].split("\n")[0], "finalize Crate: paused before pivot (budget 0 s used); call again to resume")
        self.assertIn("  plan: ", r[0])
        self.assertTrue(r[1].startswith("finalize Crate: paused before hardsurface"), r[1])

    def test_cancelled_job_ends_the_run(self):
        r = self.val("(r1, c, r2, open_run())", FIN + (
            "fresh()\nvb.finalize('#Crate', budget_s=300)\nvb.asset('#Crate', res=512)\n"
            "r1, _s = to_job()\nc = vb.cancel(bake_job())\nr2 = vb.finalize('#Crate', budget_s=300)\n"))
        self.assertIn("waits for bake", r[0])
        self.assertIn("cancelled", r[1])
        self.assertRegex(r[2], r"^finalize Crate: stopped at bake: job \S+ cancelled")
        self.assertIsNone(r[3])

    def test_other_mode_while_job_runs_is_a_conflict(self):
        r = self.val("(r1, r2, r3)", FIN + (
            "fresh()\nvb.finalize('#Crate', budget_s=300)\nvb.asset('#Crate', res=512)\n"
            "r1, _s = to_job()\nr2 = vb.finalize('#Crate', atomic=True, budget_s=0)\n"
            "r3 = vb.finalize('#Crate', budget_s=300)\n"))
        self.assertIn("waits for bake", r[0])
        self.assertIn("conflict: a run without atomic waits for job", r[1])
        self.assertTrue(r[2].startswith("finalize Crate: done in "), r[2])


class Atomic(BlenderCase):
    def test_failure_discards_the_whole_run(self):
        r = self.val("(r1, u0 == run_of('unwrap'), ao0 == ao(), tagged(), open_run(), m0 == run_of('merge'), "
                     "vb.status('#Crate'))", FIN + (
                         "fresh()\nvb.finalize('#Crate', budget_s=300)\n"
                         "u0, ao0, m0 = run_of('unwrap'), ao(), run_of('merge')\n"
                         "vb.asset('#Crate', res=512, collision='bogus')\n"
                         "r1 = vb.finalize('#Crate', atomic=True, budget_s=300)\n"))
        r1, same_uv, same_ao, n, run, same_merge, s = r
        self.assertRegex(r1, r"^finalize Crate: stopped at collision: .*; atomic run discarded \(\d+ step runs undone")
        self.assertTrue(same_uv and same_ao and same_merge, r)
        self.assertEqual(n, 0)
        self.assertIsNone(run)
        self.assertIn("unwrap stale", s)  # res=512 is still asked for: the old outputs are back, not done

    def test_without_atomic_released_steps_stay(self):
        r = self.val("(r1, u0 != run_of('unwrap'), ao()[1])", FIN + (
            "fresh()\nvb.finalize('#Crate', budget_s=300)\nu0 = run_of('unwrap')\n"
            "vb.asset('#Crate', res=512, collision='bogus')\nr1 = vb.finalize('#Crate', budget_s=300)\n"))
        self.assertRegex(r[0], r"^finalize Crate: stopped at collision: .*; the steps before it stay released")
        self.assertEqual(r[1:], (True, (512, 512)))

    def test_success_releases_and_unpins_history(self):
        r = self.val("(r1, tagged(), open_run(), ao()[1], len(G.ledger.current().asset(a.uid)['history']))", FIN + (
            "fresh()\nvb.finalize('#Crate', budget_s=300)\nvb.asset('#Crate', res=512)\n"
            "r1 = vb.finalize('#Crate', atomic=True, budget_s=300)\n"))
        self.assertIn("; atomic run released", r[0].split("\n")[0])
        self.assertEqual(r[1:4], (0, None, (512, 512)))
        self.assertLessEqual(r[4], 8)

    def test_open_run_shown_resumed_and_discarded_by_rollback(self):
        r = self.val("(r1, s1, r2, jobstate, u0 == run_of('unwrap'), ao0 == ao(), open_run(), w)", FIN + (
            "fresh()\nvb.finalize('#Crate', budget_s=300)\nu0, ao0 = run_of('unwrap'), ao()\n"
            "vb.asset('#Crate', res=512)\nr1, _s = to_job(atomic=True)\nj = bake_job()\n"
            "s1 = vb.status('#Crate')\nw = vb.finalize('#Crate', budget_s=0)\nr2 = vb.rollback('#Crate')\n"
            "jobstate = G.worker.status(j)['state']\n"))
        r1, s1, r2, jobstate, same_uv, same_ao, run, w = r
        self.assertIn("waits for bake", r1)
        self.assertIn("(atomic run open)", r1)
        self.assertIn("finalize atomic run open since", s1)
        n = re.search(r"(\d+) step runs? staged", s1)
        self.assertTrue(n, s1)
        self.assertGreaterEqual(int(n.group(1)), 1)
        self.assertIn("conflict: an atomic run is open", w)
        self.assertEqual(r2, f"rollback Crate: discarded the open atomic finalize run ({n.group(1)} step run"
                             f"{'s' if n.group(1) != '1' else ''} undone)")
        self.assertEqual(jobstate, "cancelled")
        self.assertTrue(same_uv and same_ao)
        self.assertIsNone(run)


class MergeModes(BlenderCase):
    def test_material_full_run(self):
        # one export mesh per slot material, split by rigid group: wood is on the body and on the lid
        r = self.val("(r1, sorted(socks), socks)", FIN + (
            "build_crate()\n"
            "for n_ in ('UCX_SM_Crate_Body_00', 'UCX_SM_Crate_Lid_00'):\n"
            "    bpy.data.objects.remove(bpy.data.objects[n_])\n"
            "vb.asset('#Crate', res=256, merge='material', pivots={'SM_Crate_Wood_lid': 'Hinge'})\n"
            "bpy.ops.wm.save_as_mainfile(filepath=os.path.join(tempfile.mkdtemp(), 'fin.blend'))\n"
            "a = G.asset.resolve('#Crate')\nr1 = vb.finalize('#Crate', budget_s=300)\n"
            "socks = {v_['name']: sorted(v_['sockets']) for v_ in rec('export/unreal')['data']['meshes'].values()}\n"))
        r1, meshes, socks = r
        self.assertTrue(r1.startswith("finalize Crate: done in "), r1)
        self.assertEqual(meshes, ["SM_Crate_Steel", "SM_Crate_Wood_body", "SM_Crate_Wood_lid"], r1)
        self.assertEqual(socks["SM_Crate_Wood_body"], ["SOCKET_Handle"], socks)
        self.assertEqual(socks["SM_Crate_Wood_lid"], ["SOCKET_Hinge"], socks)


if __name__ == "__main__":
    unittest.main()
