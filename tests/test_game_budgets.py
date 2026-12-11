"""Spec 20 token budgets on the example asset (text ~ chars/4): every tool output from the rough shape to the checked
export, measured here so a longer line fails the suite instead of slipping into the benchmark table.
VIBEBLEND_BLENDER=... python -m unittest tests.test_game_budgets -v"""
import unittest

from tests._blender import BlenderCase
from tests.test_game_finalize import FIN

STEP_TOKENS = 40         # a single step or job status: 1 line
FINALIZE_TOKENS = 300    # vb.finalize, full run: <= 15 lines
PIPELINE_TOKENS = 250    # inspect pipeline: <= 1 line per step
QA_TOKENS = 350          # vb.qa with findings: <= 12 lines
EXAMPLE_TOKENS = 3000    # the example asset, rough shape to checked export, all outputs without images

RUN = FIN + (
    "import sys\nP_ = sys.modules[vb.__name__.rpartition('.')[0]]\n"
    "fresh()\nouts = []\n"
    "def call(name, fn):\n    outs.append((name, fn()))\n"
    "for s_ in ('plan', 'pivot', 'hardsurface', 'freeze', 'unwrap'):\n"
    "    call(s_, lambda: getattr(vb, s_)('#Crate'))\n"
    "call('bake', lambda: vb.bake('#Crate', budget_s=300))\n"
    "call('texture', lambda: vb.texture('#Crate', materials={'Wood': 'wood', 'Steel': 'steel'}, budget_s=300))\n"
    "for s_ in ('merge', 'collision', 'lod'):\n    call(s_, lambda: getattr(vb, s_)('#Crate'))\n"
    "call('export', lambda: vb.export_game('#Crate', engine='unreal', out=os.path.join(tempfile.mkdtemp(), 'ue')))\n"
    "call('qa', lambda: vb.qa('#Crate'))\n"
    "call('pipeline', lambda: vb.status('#Crate'))\n"
    "call('finalize unchanged', lambda: vb.finalize('#Crate'))\n"
    "s_ = bpy.data.objects['SOCKET_Handle']\ns_.scale = (1.0, 1.0, 2.0)\n"  # a finding: scaled socket
    "bpy.data.objects['Bracket'].location.x += 0.01\n"
    "call('finalize full', lambda: vb.finalize('#Crate', budget_s=300))\n"
    "call('qa findings', lambda: vb.qa('#Crate'))\n"
    "call('qa again', lambda: vb.qa('#Crate'))\n")


def tok(s):
    return len(s) / 4


class Budgets(BlenderCase):
    def test_example_asset_within_the_spec_budgets(self):
        outs = dict(self.val("outs", RUN))
        report = "\n".join(f"{k} ({tok(v):.0f} tok): {v}" for k, v in outs.items())
        for k in ("plan", "pivot", "hardsurface", "freeze", "unwrap", "bake", "texture", "merge", "collision", "lod",
                  "export", "finalize unchanged"):
            self.assertNotIn("\n", outs[k], report)
            self.assertLessEqual(tok(outs[k]), STEP_TOKENS, f"{k}:\n{report}")
        qa = outs["qa"]  # first run: every finding with its fix
        self.assertLessEqual(len(qa.split("\n")), 12, report)
        self.assertLessEqual(tok(qa), QA_TOKENS, report)
        pipe = outs["pipeline"].split("\n")
        self.assertLessEqual(len(pipe), 16, report)  # header + one line per step
        self.assertLessEqual(tok(outs["pipeline"]), PIPELINE_TOKENS, report)
        full = outs["finalize full"]
        self.assertLessEqual(len(full.split("\n")), 15, report)
        self.assertLessEqual(tok(full), FINALIZE_TOKENS, report)
        self.assertIn("xform.socket", full, report)
        for k in ("qa findings", "qa again"):  # follow-up runs: changes only
            self.assertRegex(outs[k], r"^qa Crate: new \d+, fixed \d+, left \d+$", report)
        self.assertLessEqual(sum(tok(v) for v in outs.values()), EXAMPLE_TOKENS, report)
        print("\n" + report)


if __name__ == "__main__":
    unittest.main()
