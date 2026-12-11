"""Engine scripts against a stand-in engine (no Unreal needed): ue_verify.py runs to its report with a permissive
`unreal` stub and the job of a real crate export. This checks VibeBlend's own code (names, arguments, report
structure, files written), not the Unreal API: python -m unittest tests.test_engine_scripts -v"""
import importlib.util
import json
import os
import runpy
import shutil
import struct
import sys
import tempfile
import types
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
GAME = os.path.join(HERE, "..", "src", "vibeblend", "blender_addon", "game")
UE_VERIFY = os.path.join(GAME, "engines", "scripts", "ue_verify.py")
MANIFEST = os.path.join(HERE, "fixtures", "crate_unreal_manifest.json")
JOINTED_UE = os.path.join(HERE, "fixtures", "crate_jointed_unreal_manifest.json")
RES = 4


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


H = _load("vb_hosts_scripts_test", os.path.join(GAME, "engines", "hosts.py"))
LC = _load("vb_lightcheck_scripts_test", os.path.join(GAME, "lightcheck.py"))
NOTHING = object()


class Stub(float):
    """Any engine object: attributes and calls give stubs, numbers read as 0, sequences are empty, JSON writes 0.0.
    CALLS (by method name) gives chosen answers; every call is logged in `calls`."""

    def __new__(cls, name, calls, log):
        o = float.__new__(cls, 0.0)
        o.__dict__.update(_name=name, _calls=calls, _log=log)
        return o

    def __getattr__(self, k):
        if k.startswith("__"):
            raise AttributeError(k)
        return Stub(f"{self._name}.{k}", self._calls, self._log)

    def __call__(self, *a, **kw):
        leaf = self._name.rsplit(".", 1)[-1]
        self._log.append((leaf, a))
        f = self._calls.get(leaf)
        r = f(*a, **kw) if f else NOTHING
        return Stub(self._name + "()", self._calls, self._log) if r is NOTHING else r

    def __iter__(self):
        return iter(())

    def __len__(self):
        return 0

    def __getitem__(self, k):
        return Stub(f"{self._name}[{k!r}]", self._calls, self._log)

    def __contains__(self, k):
        return False

    def __bool__(self):
        return True

    def __str__(self):
        return self._name


def fake_unreal(log):
    pixel = types.SimpleNamespace(r=0.5, g=0.25, b=0.125, a=1.0)
    holder = {}

    def prop(name, *_a):
        if name == "static_materials":  # one slot per mesh: the material and channel instances get assigned
            return [Stub("slot", calls, log)]
        return NOTHING
    calls = {"does_asset_exist": lambda *_a: False,  # every shared asset is created: the first run's paths
             "get_engine_version": lambda: "5.9.0-stub",
             "read_render_target_raw": lambda *_a: [pixel] * (RES * RES),
             "get_editor_property": prop}
    holder["unreal"] = Stub("unreal", calls, log)
    return holder["unreal"]


class UeVerify(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="vb ue stub ")
        shutil.copy(MANIFEST, os.path.join(self.tmp, "manifest.json"))
        self.out = os.path.join(self.tmp, "out")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_script(self, nanite=False, faults=(), save=False, udim=0, lods=False, extra=None, expect=None,
                   manifest=MANIFEST):
        with open(manifest, encoding="utf-8") as f:
            man = json.load(f)
        e = next(iter(man["exports"].values()))
        e["nanite"] = nanite
        e.update(extra or {})
        for m in e["meshes"].values():
            m["expect"].update(expect or {})
        if lods:  # one LOD level per mesh, as export_game writes it (<mesh>_LOD1.fbx, a switch size)
            for m in e["meshes"].values():
                m["files"][m["name"] + "_LOD1.fbx"] = "h"
                m["expect"]["lods"] = [{"name": m["name"] + "_LOD1", "tris": m["expect"]["tris"] // 2,
                                        "bbox": m["expect"]["bbox"], "screen": 0.4, "distance_m": 3.0,
                                        "error_m": 0.001}]
        if udim:  # the same textures as UDIM tiles T_Crate_<Map>.1001.png, ...
            e["textures"] = {f"{os.path.splitext(n)[0]}.{1001 + k}.png": h for n, h in e["textures"].items()
                             for k in range(udim)}
            e["udim"] = {"main": udim}
        with open(os.path.join(self.tmp, "manifest.json"), "w", encoding="utf-8") as f:
            json.dump(man, f)
        bbox = [[min(m["expect"]["bbox"][0][i] + m["install"][i * 4 + 3] for m in e["meshes"].values())
                 for i in range(3)],
                [max(m["expect"]["bbox"][1][i] + m["install"][i * 4 + 3] for m in e["meshes"].values())
                 for i in range(3)]]
        job = H.make_job("unreal", self.tmp, self.out, views=() if save else LC.views(*bbox), res=RES, faults=faults,
                         save=save, dest="/Game/Props/Crate" if save else None)
        log = []
        with mock.patch.dict(sys.modules, {"unreal": fake_unreal(log)}), \
                mock.patch.dict(os.environ, {"VB_JOB": job}):
            runpy.run_path(UE_VERIFY, run_name="vb_ue_verify_stub")
        with open(os.path.join(self.out, "report.json"), encoding="utf-8") as f, open(job, encoding="utf-8") as g:
            return json.load(f), json.load(g), log

    def test_skeletal_job(self):
        rep, job, log = self.run_script(manifest=JOINTED_UE)
        self.assertIsNone(rep["error"], rep["error"])
        self.assertEqual(sorted(job["skeleton"]["bones"]), ["lid", "root"])
        self.assertTrue({"bones", "clips", "physics_asset", "sockets", "poses"} <= set(rep["meta"]["values"]["SK_Crate"]))
        # every skeletal import goes through vb_import_file, which reads the file through Interchange's source data
        files = [os.path.basename(str(a[0])) for leaf, a in log if leaf == "create_source_data"]
        self.assertEqual(files, ["SK_Crate.fbx", "AS_Crate_Open.fbx"])

    def manifest_meshes(self):
        with open(MANIFEST, encoding="utf-8") as f:
            return list(next(iter(json.load(f)["exports"].values()))["meshes"].values())

    def test_lightmap_job_uses_the_own_uv2(self):
        names = [m["name"] for m in self.manifest_meshes()]
        rep, job, log = self.run_script(extra={"lightmap": {n: 64 for n in names}}, expect={"uvs": 2})
        self.assertIsNone(rep["error"], rep["error"])
        sets = [a for leaf, a in log if leaf == "set_editor_property" and a]
        self.assertIn(("generate_lightmap_u_vs", False), [tuple(a[:2]) for a in sets])
        self.assertEqual([a[1] for a in sets if a[0] == "light_map_coordinate_index"], [1] * len(names))
        self.assertEqual([a[1] for a in sets if a[0] == "light_map_resolution"], [64] * len(names))

    def test_alpha_slots_take_the_masked_and_translucent_masters(self):
        slot = self.manifest_meshes()[0]["expect"]["slots"][0]
        rep, _job, log = self.run_script(expect={"alpha": {slot: ["mask", 0.4]}})
        self.assertIsNone(rep["error"], rep["error"])
        made = [a[0] for leaf, a in log if leaf == "create_asset" and a]
        self.assertIn("M_VB_Master_Masked", made)
        modes = [a[1] for leaf, a in log if leaf == "set_editor_property" and a and a[0] == "blend_mode"]
        self.assertTrue(modes and all("MASKED" in str(m) for m in modes), modes)
        props = [a[0] for leaf, a in log if leaf == "set_editor_property" and a]
        self.assertIn("opacity_mask_clip_value", props)           # the master clips at 0.5
        self.assertIn("base_property_overrides", props)           # the instance overrides 0.4

    def test_compress_high_sets_bc7_on_orm(self):
        rep, job, log = self.run_script(extra={"compress": {"ORM": "high"}})
        self.assertIsNone(rep["error"], rep["error"])
        self.assertEqual(job["compress"]["unreal"]["ORM"], "TC_BC7")
        comp = [str(a[1]) for leaf, a in log if leaf == "set_editor_property" and a and a[0] == "compression_settings"]
        self.assertTrue(any("TC_BC7" in c for c in comp), comp)

    def test_old_manifest_keeps_todays_settings(self):
        _rep, job, log = self.run_script()
        self.assertEqual(job["compress"]["unreal"]["ORM"], "TC_MASKS")

    def test_no_lightmap_leaves_the_import_alone(self):
        _rep, _job, log = self.run_script()
        self.assertFalse([a for leaf, a in log if leaf == "set_editor_property" and a and "light" in str(a[0])])

    def f32_ok(self, fn):
        with open(os.path.join(self.out, fn), "rb") as f:
            magic, w, h, c = struct.unpack("<4sIII", f.read(16))
            body = f.read()
        return (magic, w, h, c, len(body)) == (b"VBF1", RES, RES, 4, RES * RES * 16)

    def test_runs_to_report_with_lights_and_channels(self):
        rep, job, log = self.run_script()
        self.assertIsNone(rep["error"], rep["error"])
        self.assertIsNone(rep.get("channels_error"), rep.get("channels_error"))
        self.assertEqual(rep["engine_version"], "5.9.0-stub")
        views = [v["name"] for v in job["views"]]
        imgs, chans = rep["images"]["deferred"], rep["channels"]["deferred"]
        self.assertEqual(sorted(imgs), sorted(views))
        self.assertEqual(sorted(chans), sorted(views))
        for v in views:
            self.assertEqual(sorted(imgs[v]), ["h+", "h-", "key", "spec", "v+", "v-"])
            self.assertEqual(sorted(chans[v]), sorted(("one", "basecolor", "normal", "roughness", "metallic", "ao")))
            for fn in list(imgs[v].values()) + list(chans[v].values()):
                self.assertTrue(self.f32_ok(fn), fn)
        self.assertEqual(sorted(rep["meta"]["values"]), ["SM_Crate_Body", "SM_Crate_Lid", "textures"])
        made = [a[0] for leaf, a in log if leaf == "create_asset" and a]
        self.assertIn("M_VB_Channels", made)  # the channel master and one instance per slot
        self.assertTrue(any(str(n).startswith("MIC_") for n in made), made)

    def test_captures_show_lod0(self):
        # Blender's references show the export meshes themselves: every actor the light and the channel captures see
        # has LOD0 forced (ForcedLodModel 1), else Unreal picks the LOD by the screen size of the capture view
        rep, job, log = self.run_script(lods=True)
        self.assertIsNone(rep["error"], rep["error"])
        self.assertIsNone(rep.get("channels_error"), rep.get("channels_error"))
        self.assertTrue(all(m["expect"]["lods"] for m in job["meshes"]))
        self.assertEqual(sum(leaf == "import_lod" for leaf, _a in log), len(job["meshes"]))
        n = len(job["meshes"])
        forced = [i for i, (leaf, _a) in enumerate(log) if leaf == "set_forced_lod_model"]
        self.assertEqual([log[i][1] for i in forced], [(1,)] * (2 * n))  # light and channel actors: LOD0
        caps = [i for i, (leaf, _a) in enumerate(log) if leaf == "capture_scene"]
        lights = [c for c in caps if forced[n - 1] < c < forced[n]]  # after all light actors are placed
        passes = [c for c in caps if c > forced[-1]]  # after all channel actors are placed
        want = (sum(len(v["lights"]) for v in job["views"]), 6 * len(job["views"]))
        self.assertEqual((len(lights), len(passes), len(caps)), want + (sum(want),))

    def test_nanite_job_sets_explicit_tangents(self):
        rep, job, log = self.run_script(nanite=True)
        self.assertTrue(job["nanite"])
        self.assertIsNone(rep["error"], rep["error"])
        leaves = {leaf for leaf, _a in log}
        self.assertTrue({"set_nanite_settings", "set_editor_property"} & leaves)
        self.assertTrue(any(leaf == "set_editor_property" and a and a[0] == "build_nanite" for leaf, a in log)
                        or any(leaf == "set_editor_property" and a and a[0] == "explicit_tangents" for leaf, a in log),
                        sorted(leaves)[:40])

    def test_import_mode_saves_without_renders(self):
        # vibeblend ue-import: the same script with save=True and no views, into the user's project
        rep, job, log = self.run_script(save=True)
        self.assertIsNone(rep["error"], rep["error"])
        self.assertEqual((job["render"], rep["images"], rep.get("channels")), (False, {}, None))
        saved = [a[0] for leaf, a in log if leaf == "save_directory" and a]
        self.assertIn("/Game/Props/Crate", saved)
        self.assertFalse(any(leaf == "new_level" for leaf, _a in log))  # the user's level stays

    def test_faults_reach_the_texture_settings(self):
        rep, _job, log = self.run_script(faults=["flip_green", "basecolor_linear"])
        self.assertIsNone(rep["error"], rep["error"])
        flips = [a for leaf, a in log if leaf == "set_editor_property" and a and a[0] == "flip_green_channel"]
        self.assertIn(True, [a[1] for a in flips])
        srgb = [a[1] for leaf, a in log if leaf == "set_editor_property" and a and a[0] == "srgb"]
        self.assertIn(False, srgb)

    def test_udim_set_takes_the_virtual_masters(self):
        rep, job, log = self.run_script(udim=2)
        self.assertIsNone(rep["error"], rep["error"])
        self.assertEqual(job["udim"], {"main": 2})
        self.assertEqual(job["texsets"]["main"], {"BaseColor": "T_Crate_BaseColor.1001.png",
                                                  "Normal": "T_Crate_Normal_DX.1001.png",
                                                  "ORM": "T_Crate_ORM.1001.png"})
        made = [a[0] for leaf, a in log if leaf == "create_asset" and a]
        self.assertIn("M_VB_Master_VT", made)
        self.assertIn("M_VB_Channels_VT", made)
        self.assertTrue(any(leaf == "get_console_variable_bool_value" and a == ("r.VirtualTextures",)
                            for leaf, a in log))
        vt = [a for leaf, a in log if leaf == "set_editor_property" and a and a[0] == "virtual_texture_streaming"]
        self.assertTrue(vt and all(a[1] is True for a in vt), vt)  # the _VT defaults
        samplers = {str(a[1]) for leaf, a in log if leaf == "set_editor_property" and a and a[0] == "sampler_type"}
        self.assertTrue({"unreal.MaterialSamplerType.SAMPLERTYPE_VIRTUAL_COLOR",
                         "unreal.MaterialSamplerType.SAMPLERTYPE_VIRTUAL_NORMAL",
                         "unreal.MaterialSamplerType.SAMPLERTYPE_VIRTUAL_MASKS"} <= samplers, samplers)

    def test_single_tile_job_has_no_virtual_master(self):
        _rep, job, log = self.run_script()
        self.assertEqual(job["udim"], {})
        made = [a[0] for leaf, a in log if leaf == "create_asset" and a]
        self.assertNotIn("M_VB_Master_VT", made)


class TextureSets(unittest.TestCase):
    def test_udim_tiles_give_the_first_tile(self):
        files = ["T_Box_BaseColor.1001.png", "T_Box_BaseColor.1002.png", "T_Box_Normal_DX.1001.png",
                 "T_Box_Normal_DX.1002.png", "T_Box_Normal.1001.png", "T_Box_lid_ORM.png"]
        self.assertEqual(H.texture_sets("Box", files, "unreal"),
                         {"main": {"BaseColor": "T_Box_BaseColor.1001.png", "Normal": "T_Box_Normal_DX.1001.png"},
                          "lid": {"ORM": "T_Box_lid_ORM.png"}})


if __name__ == "__main__":
    unittest.main()
