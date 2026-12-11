"""Version consistency and the add-on/bridge version note (no Blender needed)."""
import json
import os
import re
import unittest

from tests import _blender  # noqa: F401  (puts src/ on sys.path)
from vibeblend import __version__
from vibeblend.mcp_server import version_note

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class Versions(unittest.TestCase):
    def test_all_places_agree(self):
        addon = os.path.join("src", "vibeblend", "blender_addon")
        found = {
            "pyproject.toml": re.search(r'^version = "([^"]+)"', _read("pyproject.toml"), re.M).group(1),
            "blender_manifest.toml": re.search(r'^version = "([^"]+)"', _read(addon, "blender_manifest.toml"),
                                               re.M).group(1),
            "bl_info": ".".join(re.search(r'"version": \((\d+), (\d+), (\d+)\)', _read(addon, "__init__.py")).groups()),
            "core.VERSION": re.search(r'^VERSION = "([^"]+)"', _read(addon, "core.py"), re.M).group(1),
            "mcp_spec.VERSION": re.search(r'^VERSION = "([^"]+)"', _read(addon, "mcp_spec.py"), re.M).group(1),
            "plugin.json": json.loads(_read(".claude-plugin", "plugin.json"))["version"],
            "marketplace.json": json.loads(_read(".claude-plugin", "marketplace.json"))["plugins"][0]["version"],
        }
        self.assertEqual({k: v for k, v in found.items() if v != __version__}, {}, __version__)


class VersionNote(unittest.TestCase):
    def test_same_version_is_silent(self):
        self.assertEqual(version_note(f"VibeBlend {__version__} | Blender 5.2.5 | GUI | file: (unsaved)"), "")

    def test_old_addon_says_how_to_update(self):
        note = version_note("VibeBlend 1.2.0 | Blender 5.2.5 | GUI | file: (unsaved)")
        self.assertIn("add-on 1.2.0", note)
        self.assertIn(__version__, note)
        self.assertIn("vibeblend install-addon", note)

    def test_unknown_text_is_silent(self):
        self.assertEqual(version_note(""), "")
        self.assertEqual(version_note(None), "")


if __name__ == "__main__":
    unittest.main()
