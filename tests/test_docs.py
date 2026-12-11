"""Every ```python block in the skill docs must run on every supported Blender version.

    VIBEBLEND_PYTHON=/path/to/python-with-bpy python -m unittest tests.test_docs
Blocks containing '# requires 5.0' are skipped on older versions; '# no-test' skips a block.
"""
import os
import re
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from vibeblend.client import Client  # noqa: E402
from vibeblend.launcher import start_headless  # noqa: E402

from tests.test_e2e import free_port  # noqa: E402

DOCS = ["skills/blender/SKILL.md", "skills/blender/reference/recipes.md", "skills/blender/reference/api-changes-5x.md"]
RX = re.compile(r"```python\n(.*?)```", re.S)


def blocks():
    for doc in DOCS:
        with open(os.path.join(ROOT, doc), encoding="utf-8") as f:
            text = f.read()
        for i, m in enumerate(RX.finditer(text)):
            line = text[:m.start()].count("\n") + 2
            yield f"{os.path.basename(doc)}:{line}", m.group(1)


class Docs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.port = free_port()
        cls.proc = start_headless(port=cls.port, wait=180)
        cls.c = Client(port=cls.port)
        cls.c.connect(timeout=10)
        cls.version = tuple(int(x) for x in re.search(r"Blender (\d+)\.(\d+)", cls.c.call("ping")["text"]).groups())

    @classmethod
    def tearDownClass(cls):
        try:
            cls.c.call("quit")
        except Exception:
            pass
        cls.c.close()
        try:
            cls.proc.wait(timeout=20)
        except Exception:
            cls.proc.kill()

    def test_blocks(self):
        n = 0
        for where, code in blocks():
            with self.subTest(where):
                if "# no-test" in code:
                    continue
                m = re.search(r"# requires (\d+)\.(\d+)", code)
                if m and self.version < (int(m.group(1)), int(m.group(2))):
                    continue
                self.c.call("exec", code="vb.clear()", diff=False)
                r = self.c.call("exec", code=code, diff=False)
                self.assertTrue(r["ok"], f"{where}\n{r['text']}")
                self.assertNotIn("Traceback", r["text"])
                n += 1
        self.assertGreater(n, 15)


class SkillCommands(unittest.TestCase):
    def test_skill_lists_stage2_commands(self):
        with open(os.path.join(ROOT, "skills/blender/SKILL.md"), encoding="utf-8") as f:
            sec = f.read().split("## Game assets", 1)[1].split("## ", 1)[0]
        for cmd in ("vb.game_profile", "vb.pivot", "vb.highpoly", "vb.lowpoly", "vb.qa(", "vb.qa_waive", "vb.adopt",
                    "uv='transfer'", "docs/geometrie.md"):
            self.assertIn(cmd, sec)
        self.assertLessEqual(len(sec) / 4, 400)

    def test_skill_lists_bake(self):
        with open(os.path.join(ROOT, "skills/blender/SKILL.md"), encoding="utf-8") as f:
            sec = f.read().split("## Game assets", 1)[1].split("## ", 1)[0]
        for cmd in ("maps=", "supersample", "cage=", "docs/bake.md"):
            self.assertIn(cmd, sec)
        self.assertLessEqual(len(sec) / 4, 400)
        self.assertTrue(os.path.isfile(os.path.join(ROOT, "docs/bake.md")))

    def test_skill_lists_qa(self):
        with open(os.path.join(ROOT, "skills/blender/SKILL.md"), encoding="utf-8") as f:
            sec = f.read().split("## Game assets", 1)[1].split("## ", 1)[0]
        for cmd in ("fix='safe'", "qa_view", "mode='qa'", "docs/qa.md"):
            self.assertIn(cmd, sec)
        self.assertLessEqual(len(sec) / 4, 400)
        self.assertTrue(os.path.isfile(os.path.join(ROOT, "docs/qa.md")))

    def test_skill_leads_with_finalize(self):
        with open(os.path.join(ROOT, "skills/blender/SKILL.md"), encoding="utf-8") as f:
            text = f.read()
        sec = text.split("## Game assets", 1)[1].split("## ", 1)[0]
        self.assertIn("vb.finalize('#Crate')", sec)
        self.assertIn("reference/game-assets.md", sec)
        self.assertIn("Unreal/Godot", text.split("---", 2)[1])  # the description names game assets

    def test_game_reference_lists_every_preset(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("vb_mat_docs", os.path.join(
            ROOT, "src/vibeblend/blender_addon/game/materials.py"))
        mat = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mat)
        with open(os.path.join(ROOT, "skills/blender/reference/game-assets.md"), encoding="utf-8") as f:
            ref = f.read()
        sec = ref.split("## Material presets", 1)[1].split("\n## ", 1)[0]
        for name in mat.PRESETS:
            self.assertIn(f"`{name}`", sec)
        self.assertLessEqual(len(ref) / 4, 3000)

    def test_game_reference(self):
        """reference/game-assets.md (spec 21): <= 3000 tokens, its step table lists every pipeline step."""
        import glob
        import re
        with open(os.path.join(ROOT, "skills/blender/reference/game-assets.md"), encoding="utf-8") as f:
            ref = f.read()
        self.assertLessEqual(len(ref) / 4, 3000)
        for head in ("## Flow", "## Three bake ways", "## Steps (pipeline order)", "## Budgets", "## Planned stops",
                     "## Engine conventions", "## Design checklist", "## Typical findings", "paint='transfer'"):
            self.assertIn(head, ref)
        steps = set()
        for p in glob.glob(os.path.join(ROOT, "src/vibeblend/blender_addon/game/steps/*.py")):
            with open(p, encoding="utf-8") as f:
                src = f.read()
            for cls in re.split(r"\nclass ", src)[1:]:
                m = re.search(r'\n    name = "(\w+)"', cls)
                if m and re.search(r"\n    pipeline = True", cls) and not re.search(r'\n    doc_page = "intake"', cls):
                    steps.add(m.group(1))  # doc_page = "intake": listed in reference/intake.md
        self.assertGreater(len(steps), 10)
        table = ref.split("## Steps (pipeline order)", 1)[1].split("## ", 1)[0]
        for n in sorted(steps):
            self.assertIn(f"`{n}`", table, f"{n}: run tools/gen_docs.py")

    def test_intake_reference(self):
        import glob
        import re
        with open(os.path.join(ROOT, "skills/blender/reference/intake.md"), encoding="utf-8") as f:
            ref = f.read()
        self.assertLessEqual(len(ref) / 4, 1200)
        for head in ("## Flow", "## Steps", "## Clean stages", "## Light", "## Checks", "## Sources and licences",
                     "vb.intake(", "delight=", "CC BY 4.0", "EU"):
            self.assertIn(head, ref)
        ids = set()
        for p in glob.glob(os.path.join(ROOT, "src/vibeblend/blender_addon/game/intakechecks.py")):
            with open(p, encoding="utf-8") as f:
                ids |= set(re.findall(r'@check\("(intake\.\w+)"', f.read()))
        self.assertEqual(len(ids), 9)
        for i in sorted(ids):
            self.assertIn(f"`{i}`", ref)
        self.assertIn("`clean`", ref.split("## Steps", 1)[1].split("## ", 1)[0])

    def test_skill_intake_section(self):
        with open(os.path.join(ROOT, "skills/blender/SKILL.md"), encoding="utf-8") as f:
            sec = f.read().split("## AI-generated meshes", 1)[1].split("## ", 1)[0]
        self.assertIn("vb.intake(", sec)
        self.assertIn("reference/intake.md", sec)
        self.assertLessEqual(len(sec) / 4, 100)

    def test_rigs_reference(self):
        with open(os.path.join(ROOT, "skills/blender/SKILL.md"), encoding="utf-8") as f:
            sec = f.read().split("## Game assets", 1)[1].split("## ", 1)[0]
        self.assertIn("reference/rigs.md", sec)
        self.assertLessEqual(len(sec) / 4, 400)
        with open(os.path.join(ROOT, "skills/blender/reference/rigs.md"), encoding="utf-8") as f:
            ref = f.read()
        for s in ("kind='jointed'", "joints=", "vb.rig", "vb.skin", "vb.animation", "<Asset>_<Clip>", "SKEL_",
                  "SK_", "AS_", "anim.range", "skin.unweighted", "13.2", "Blender 5.2.2"):
            self.assertIn(s, ref)
        self.assertLessEqual(len(ref) / 4, 800)


if __name__ == "__main__":
    unittest.main()
