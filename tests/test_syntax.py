"""Every source file must compile on the running interpreter (Blender 4.2 ships Python 3.11, so no PEP 701 f-strings).
python -m unittest tests.test_syntax -v"""
import os
import unittest

SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src", "vibeblend")


class Syntax(unittest.TestCase):
    def test_all_sources_compile(self):
        bad = []
        for root, _dirs, files in os.walk(SRC):
            for n in files:
                if n.endswith(".py"):
                    p = os.path.join(root, n)
                    try:
                        with open(p, encoding="utf-8") as f:
                            compile(f.read(), p, "exec")
                    except SyntaxError as e:
                        bad.append(f"{os.path.relpath(p, SRC)}:{e.lineno}: {e.msg}")
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
