"""Blender discovery (no Blender needed): python -m unittest tests.test_launcher -v"""
import os
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))

from vibeblend import launcher  # noqa: E402

ENV_KEYS = ("VIBEBLEND_BLENDER", "BLENDER_PATH", "BLENDER")


class FindBlenderWindows(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(os.environ, {k: "" for k in ENV_KEYS})
        self.env.start()
        for k in ENV_KEYS:
            os.environ.pop(k, None)
        self.sys = mock.patch.object(launcher.platform, "system", return_value="Windows")
        self.sys.start()
        self.which = mock.patch.object(launcher.shutil, "which", return_value=None)
        self.which.start()

    def tearDown(self):
        mock.patch.stopall()

    def _fake_fs(self, files, registry=None):
        files = [os.path.normcase(f) for f in files]

        def fake_glob(pattern):
            import fnmatch
            pat = os.path.normcase(pattern)
            return [f for f in files if fnmatch.fnmatch(f, pat)]

        def fake_exists(p):
            p = os.path.normcase(p)
            return p in files or any(f.startswith(p.rstrip("\\") + "\\") for f in files)

        mock.patch.object(launcher.glob, "glob", side_effect=fake_glob).start()
        mock.patch.object(launcher.os.path, "exists", side_effect=fake_exists).start()
        mock.patch.object(launcher, "_registry_blend_exe", return_value=registry).start()
        # the drives of the fake files, not the host's (GetLogicalDrives: a G: library on a PC without G:)
        drives = sorted({f[:3].upper() for f in files if f[1:3] == ":\\"} | {"C:\\"})
        mock.patch.object(launcher, "local_drives", return_value=drives).start()

    def test_drive_root_found(self):
        exe = r"D:\Blender\blender-5.2.2-windows-x64\blender.exe"
        self._fake_fs([exe])
        self.assertEqual(os.path.normcase(launcher.find_blender()), os.path.normcase(exe))

    def test_registry_association(self):
        reg = r"E:\Tools\Blender 5.1\blender.exe"
        self._fake_fs([reg], registry=reg)
        self.assertEqual(os.path.normcase(launcher.find_blender()), os.path.normcase(reg))

    def test_env_wins(self):
        exe = r"D:\Blender\blender-5.2.2-windows-x64\blender.exe"
        mine = r"F:\my\blender.exe"
        self._fake_fs([exe, mine])
        os.environ["VIBEBLEND_BLENDER"] = mine
        self.assertEqual(launcher.find_blender(), mine)

    def test_highest_version_wins(self):
        old = r"D:\Blender\blender-4.2.9-windows-x64\blender.exe"
        new = r"D:\Blender\blender-5.2.2-windows-x64\blender.exe"
        self._fake_fs([old, new])
        self.assertEqual(os.path.normcase(launcher.find_blender()), os.path.normcase(new))

    def test_steam_library_on_other_drive(self):
        exe = r"G:\SteamLibrary\steamapps\common\Blender\blender.exe"
        self._fake_fs([exe])
        self.assertEqual(os.path.normcase(launcher.find_blender()), os.path.normcase(exe))

    def test_steam_library_in_any_folder(self):
        # spec 19: libraries listed in Steam's libraryfolders.vdf, wherever the user put them
        exe = r"D:\Games\Steam Library\steamapps\common\Blender\blender.exe"
        self._fake_fs([exe])
        mock.patch.object(launcher, "steam_libraries",
                          return_value=[r"C:\Program Files (x86)\Steam", r"D:\Games\Steam Library"]).start()
        self.assertEqual(os.path.normcase(launcher.find_blender()), os.path.normcase(exe))


NEW_VDF = r"""
"libraryfolders"
{
	"0"
	{
		"path"		"C:\\Program Files (x86)\\Steam"
		"label"		""
		"contentid"		"4213790405262315536"
		"apps"
		{
			"228980"		"435193655"
		}
	}
	"1"
	{
		"path"		"D:\\Games\\Steam Library"
		"apps"
		{
			"365670"		"1150206211"
		}
	}
}
"""
OLD_VDF = r"""
"LibraryFolders"
{
	"TimeNextStatsReport"		"1561832478"
	"ContentStatsID"		"-158337411110787451"
	"1"		"E:\\SteamLibrary"
}
"""


class SteamLibraries(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = tempfile.mkdtemp(prefix="vb steam ")
        os.makedirs(os.path.join(self.tmp, "a", "steamapps"))
        os.makedirs(os.path.join(self.tmp, "b", "config"))

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_new_and_old_vdf(self):
        a, b = os.path.join(self.tmp, "a"), os.path.join(self.tmp, "b")
        with open(os.path.join(a, "steamapps", "libraryfolders.vdf"), "w", encoding="utf-8") as f:
            f.write(NEW_VDF)
        with open(os.path.join(b, "config", "libraryfolders.vdf"), "w", encoding="utf-8") as f:
            f.write(OLD_VDF)
        libs = launcher.steam_libraries([a, b, os.path.join(self.tmp, "missing"), None])
        self.assertEqual(libs, [a, r"C:\Program Files (x86)\Steam", r"D:\Games\Steam Library", b, r"E:\SteamLibrary",
                                os.path.join(self.tmp, "missing")])


if __name__ == "__main__":
    unittest.main()
