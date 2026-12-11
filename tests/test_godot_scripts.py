"""The Godot scripts without Godot: syntax and gdlint (gdtoolkit), and the contract between the scripts and the host
(hosts.py, godot.py): job keys, environment, report files and keys, node extras, socket names, collision suffixes.

The host side comes from the code itself: real jobs from hosts.make_job over the manifests of real Godot exports
(tests/fixtures/*_godot_manifest.json: the crate with sockets and two groups, the props with two LODs), and
hosts.run_godot running against a stand-in Godot that writes the reports the scripts write (file names and keys as
read from their parse trees). The script side comes from their parse trees (tests/_gdscript.py: an abstract reader
that follows job values, containers and calls without running anything).

gdtoolkit (pip install gdtoolkit; a GDScript 4 parser and linter in pure Python) is used from this Python when it
imports here, else from the Python VIBEBLEND_GDTOOLKIT names (or its venv folder, or its gdparse); without either the
tests are skipped:
    VIBEBLEND_GDTOOLKIT=/path/to/venv/bin/python python -m unittest tests.test_godot_scripts -v"""
import ast
import glob
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from tests import _gdscript as GD

HERE = os.path.dirname(os.path.abspath(__file__))
GAME = os.path.join(HERE, "..", "src", "vibeblend", "blender_addon", "game")
ENGINES = os.path.join(GAME, "engines")
SCRIPTS = os.path.join(ENGINES, "scripts", "godot")
FIXTURES = {n: os.path.join(HERE, "fixtures", f"{n}_godot_manifest.json") for n in ("crate", "props", "crate_jointed")}
RENDERERS = ("forward_plus", "mobile")
LINT = {"max-line-length": 120,  # the repo's line length (flake8 --max-line-length 120)
        # members first, then constants: vb_render.gd keeps its shader source next to the functions that use it
        "disable": ["class-definitions-order"]}

# Godot knowledge the code cannot tell: what Godot's scene importer builds for a node name suffix on a mesh
GODOT_SHAPES = {"-convcolonly": "ConvexPolygonShape3D",  # a convex hull of the mesh
                "-colonly": "ConcavePolygonShape3D"}  # the mesh's triangles (primitives only for empties)
GLTF_EXTRAS_META = "extras"  # Godot's glTF importer keeps a node's glTF extras as this metadata entry
# job keys a Godot run does not use, with the reason
IGNORED_JOB_KEYS = {
    ("meshes", "*", "expect", "lods", "*"): {"bbox": "vb_meta.gd checks a level's triangles and visibility range",
                                             "screen": "Unreal's switch size (Godot switches by distance_m)",
                                             "error_m": "the simplification error, information only"},
    ("meshes", "*", "expect", "collision", "*"): {"center": "where ue_verify.py's traces start",
                                                  "rays": "ue_verify.py traces them; vb_meta.gd compares hull bounds"},
    ("views", "*"): {"right": "follows from forward and up (Camera3D.look_at_from_position)"},
    ("skeleton",): {"joints": "limits are checked in Blender (anim.range)"},
    ("skeleton", "bones", "*"): {"group": "Blender's rigid group; Godot reads the bone names and their transforms"},
    ("animations", "*"): {"file": "Unreal's AS_ file; the GLB holds every clip",
                          "frames": "Blender frames; Godot reads 'length' (seconds)"},
}
# job objects all of whose keys a Godot run should use (besides IGNORED_JOB_KEYS)
CHECKED_JOB_OBJECTS = (("meshes", "*"), ("meshes", "*", "expect"), ("meshes", "*", "expect", "lods", "*"),
                       ("meshes", "*", "expect", "collision", "*"), ("views", "*"),
                       ("skeleton",), ("skeleton", "bones", "*"), ("skeleton", "sockets", "*"), ("animations", "*"))
# report keys hosts.py does not read, with the reason
UNREAD_REPORT_KEYS = {("meta.json", "engine"): "describes the file for a reader; hosts.py sets rep['engine'] itself"}


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


H = _load("vb_hosts_godot_scripts_test", os.path.join(ENGINES, "hosts.py"))
LC = _load("vb_lightcheck_godot_scripts_test", os.path.join(GAME, "lightcheck.py"))
CC = _load("vb_chancheck_godot_scripts_test", os.path.join(GAME, "chancheck.py"))
TC = _load("vb_texcomp_godot_scripts_test", os.path.join(GAME, "texcomp.py"))


# ---------------------------------------------------------------- gdtoolkit
def _python_for(value):
    """The Python behind VIBEBLEND_GDTOOLKIT: that Python itself, a virtual environment folder, or a gdtoolkit
    command (gdparse, gdlint) next to its Python or naming it in its #! line."""
    if os.path.isdir(value):
        return [os.path.join(value, *p) for p in (("bin", "python3"), ("bin", "python"), ("Scripts", "python.exe"))]
    if not os.path.basename(value).lower().startswith(("gdparse", "gdlint", "gdformat")):
        return [value]
    out = []
    try:
        with open(value, "rb") as f:
            first = f.readline().decode("utf-8", "replace")
        if first.startswith("#!"):
            out.append(first[2:].strip().split()[0])
    except OSError:
        pass
    d = os.path.dirname(os.path.abspath(value))
    return out + [os.path.join(x, n) for x in (d, os.path.dirname(d)) for n in ("python3", "python", "python.exe")]


def gdtoolkit_python():
    """None when gdtoolkit imports in this Python, else the Python that has it (VIBEBLEND_GDTOOLKIT). Skips without
    either; a VIBEBLEND_GDTOOLKIT that cannot import gdtoolkit is an error."""
    try:
        import gdtoolkit.linter  # noqa: F401
        import gdtoolkit.parser  # noqa: F401
        return None
    except ImportError:
        pass
    value = os.environ.get("VIBEBLEND_GDTOOLKIT")
    if not value:
        raise unittest.SkipTest("gdtoolkit (GDScript 4 parser) not importable here and VIBEBLEND_GDTOOLKIT not set: "
                                "pip install gdtoolkit, or set VIBEBLEND_GDTOOLKIT to a Python that has it")
    tried = []
    for py in _python_for(value):
        if not os.path.isfile(py):
            continue
        r = subprocess.run([py, "-I", "-c", "import gdtoolkit.parser, gdtoolkit.linter"], capture_output=True,
                           text=True)
        if r.returncode == 0:
            return py
        tried.append(f"{py}: {(r.stderr.strip().splitlines() or ['exit code %d' % r.returncode])[-1]}")
    raise RuntimeError(f"VIBEBLEND_GDTOOLKIT={value}: no Python with gdtoolkit ({'; '.join(tried) or 'none found'})")


def parse(files, lint=None):
    """gdtoolkit results per file (see _gdscript.parse_and_lint), in this Python or in VIBEBLEND_GDTOOLKIT's."""
    request = {"files": [os.path.abspath(f) for f in files], "lint": lint}
    if TOOL["python"] is None:
        return GD.parse_and_lint(request)
    r = subprocess.run([TOOL["python"], "-I", os.path.join(HERE, "_gdscript.py")], input=json.dumps(request),
                       capture_output=True, text=True, encoding="utf-8")
    if r.returncode:
        raise RuntimeError(f"gdtoolkit in {TOOL['python']} failed:\n{r.stderr[-2000:]}")
    return json.loads(r.stdout)


TOOL = {}
SCRIPT_FILES = sorted(os.path.join(SCRIPTS, f) for f in os.listdir(SCRIPTS) if f.endswith(".gd"))


def setUpModule():
    TOOL["python"] = gdtoolkit_python()
    TOOL["results"] = {os.path.basename(r["path"]): r for r in parse(SCRIPT_FILES, lint=LINT)}


class GodotSyntax(unittest.TestCase):
    def test_scripts_parse(self):
        self.assertEqual(sorted(TOOL["results"]), ["vb_meta.gd", "vb_post_import.gd", "vb_render.gd"])
        errors = [f"{n}: {r['error']}" for n, r in sorted(TOOL["results"].items()) if "error" in r]
        self.assertFalse(errors, "\n".join(errors))

    def test_parser_catches_a_syntax_error(self):
        # broken copies of vb_render.gd: a missing parenthesis, a missing colon; each error at its line
        with open(os.path.join(SCRIPTS, "vb_render.gd"), encoding="utf-8") as f:
            lines = f.read().split("\n")
        breaks = [(re.compile(r"^func \w+\(.*\)"), lambda ln: ln.replace(")", "", 1)),
                  (re.compile(r"^\t+if .+:$"), lambda ln: ln[:-1])]
        tmp = tempfile.mkdtemp(prefix="vb gd broken ")
        try:
            files, at = [], []
            for i, (rx, spoil) in enumerate(breaks):
                n = next(k for k, ln in enumerate(lines) if rx.match(ln))
                path = os.path.join(tmp, f"broken_{i}.gd")
                with open(path, "w", encoding="utf-8") as f:
                    f.write("\n".join(lines[:n] + [spoil(lines[n])] + lines[n + 1:]))
                files.append(path)
                at.append(n + 1)
            results = parse(files)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        for r, line in zip(results, at):
            self.assertIn("error", r, f"{os.path.basename(r['path'])}: the syntax error at line {line} went through")
            self.assertEqual(r["line"], line, r["error"])

    def test_gdlint_clean(self):
        problems = [f"{n}:{p[0]}: {p[2]}: {p[3]}" for n, r in sorted(TOOL["results"].items())
                    for p in r.get("problems", [])]
        self.assertFalse(problems, "\n".join(problems))


# ---------------------------------------------------------------- the host side, recorded
class Rec(dict):
    """A JSON object that logs every key read from it as (file, path); list elements are '*' in paths."""

    def __init__(self, items, file, path, log):
        super().__init__(items)
        self._at = (file, path, log)

    def _seen(self, k):
        file, path, log = self._at
        log.add((file, path + (k,)))

    def __getitem__(self, k):
        self._seen(k)
        return super().__getitem__(k)

    def get(self, k, default=None):
        self._seen(k)
        return super().get(k, default)

    def __contains__(self, k):
        self._seen(k)
        return super().__contains__(k)


def recorded(data, file, log, path=()):
    if isinstance(data, dict):
        return Rec({k: recorded(v, file, log, path + (k,)) for k, v in data.items()}, file, path, log)
    if isinstance(data, list):
        return [recorded(v, file, log, path + ("*",)) for v in data]
    return data


class RecordingJson:
    """hosts.py's json module: what it loads logs the keys hosts.py reads."""

    def __init__(self, log):
        self.log = log

    def load(self, f, **kw):
        return recorded(json.load(f, **kw), os.path.basename(f.name), self.log)

    def __getattr__(self, k):
        return getattr(json, k)


def placeholder(schema):
    if "dict" in schema:
        return {k: placeholder(v) for k, v in schema["dict"].items() if k != "*"}
    if "list" in schema:
        return []
    return schema["leaf"][0] if schema["leaf"] else "stub"


class FakeGodot:
    """Godot behind hosts.run_hidden: finds the VibeBlend script a command runs (for --import the post-import script
    the .import files name, else --script) in the project, records it with its environment and job, and writes the
    JSON reports that script writes: the file names and keys the abstract reader found (silent: scripts that write
    nothing, as after a crash)."""

    def __init__(self, readers, silent=()):
        self.readers, self.silent = readers, set(silent)
        self.runs, self.written, self.problems = [], [], []
        self.out_at_start = None  # the output folder when the first engine process starts

    def __call__(self, cmd, timeout, env=None, cwd=None, log=None, stop=None):
        env, args = dict(env or {}), list(cmd[1:])
        project = args[args.index("--path") + 1]
        with open(env["VB_JOB"], encoding="utf-8") as f:
            job = json.load(f)
        if self.out_at_start is None:
            self.out_at_start = sorted(os.listdir(job["out"]))
        if "--import" in args:
            scripts = [self.script(project, res) for res in self.post_import(project, job)]
        else:
            scripts = [self.script(project, args[args.index("--script") + 1])]
        for s in filter(None, scripts):
            self.runs.append((s, env, job))
            if s not in self.silent:
                self.reports(s, env, job)
        return {"rc": 0, "timed_out": False, "stopped": False, "s": 0.0, "fg_changes": 0}

    def post_import(self, project, job):
        dest = os.path.join(project, *job["dest"][len("res://"):].split("/"))
        out = []
        for f in sorted({m["file"] for m in job["meshes"]}):
            with open(os.path.join(dest, f + ".import"), encoding="utf-8") as fh:
                m = re.search(r'^import_script/path="([^"]*)"', fh.read(), re.M)
            if m:
                out.append(m.group(1))
            else:
                self.problems.append(f"{f}.import names no post-import script")
        return out

    def script(self, project, res):
        path = os.path.join(project, *res[len("res://"):].split("/")) if res.startswith("res://") else res
        if not os.path.isfile(path):
            self.problems.append(f"hosts.py runs {res}, which is not in the project ({path})")
            return None
        if os.path.basename(path) not in self.readers:
            self.problems.append(f"hosts.py runs {res}, which is not a script of {SCRIPTS}")
            return None
        return os.path.basename(path)

    def reports(self, script, env, job):
        for fvals, schema, line in self.readers[script].reports():
            name = GD.concrete(fvals, job, env)
            if name is None:
                self.problems.append(f"{script}:{line} writes a report whose file name the test cannot work out")
                continue
            path = os.path.normpath(name)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(placeholder(schema), f)
            self.written.append((script, os.path.relpath(path, job["out"]), schema, line))


def reach(data, path):
    """The values at path in data ('[]', '*': every element of a list, '*': every value of a dict)."""
    cur = [data]
    for k in path:
        nxt = []
        for d in cur:
            if isinstance(d, list) and k in ("[]", "*"):
                nxt += d
            elif isinstance(d, dict) and k == "*":
                nxt += list(d.values())
            elif isinstance(d, dict) and k in d:
                nxt.append(d[k])
        cur = nxt
    return cur


def norm(path):
    return tuple("*" if k == "[]" else k for k in path)


def show(path):
    return "".join("[*]" if k in ("[]", "*") else f'["{k}"]' for k in path)


def schema_at(schema, path):
    for k in path:
        d = schema.get("dict")
        if d is None or (k not in d and "*" not in d):
            return None
        schema = d[k] if k in d else d["*"]
    return schema


class GodotContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="vb godot contract ")
        cls.env = mock.patch.dict(os.environ, {"VIBEBLEND_ENGINE_HOME": os.path.join(cls.tmp, "home")})
        cls.env.start()
        try:
            cls.prepare()
        except BaseException:
            cls.tearDownClass()
            raise

    @classmethod
    def prepare(cls):
        exe = os.path.join(cls.tmp, "Godot_v4.7.2-stable_win64.exe")
        with open(exe, "wb") as f:
            f.write(b"stand-in")
        cls.godot = {"exe": exe, "console": None, "version": "4.7.2"}
        cls.jobs, cls.exports = {}, {}
        for name, manifest in FIXTURES.items():
            export = cls.exports[name] = os.path.join(cls.tmp, name)
            os.makedirs(export)
            shutil.copy(manifest, os.path.join(export, "manifest.json"))
            with open(manifest, encoding="utf-8") as f:
                e = next(iter(json.load(f)["exports"].values()))
            for m in e["meshes"].values():
                for fn in m["files"]:
                    open(os.path.join(export, fn), "wb").close()
            ms = list(e["meshes"].values())
            lo = [min(m["expect"]["bbox"][0][i] + m["install"][i * 4 + 3] for m in ms) for i in range(3)]
            hi = [max(m["expect"]["bbox"][1][i] + m["install"][i * 4 + 3] for m in ms) for i in range(3)]
            cls.jobs[name] = H.make_job("godot", export, os.path.join(cls.tmp, f"{name} out"), views=LC.views(lo, hi),
                                        res=4)
        made = []
        for p in cls.jobs.values():
            with open(p, encoding="utf-8") as f:
                made.append(json.load(f))

        def shape(path):
            return {"dict" if isinstance(v, dict) else "list" for j in made for v in reach(j, path)
                    if isinstance(v, (dict, list))}
        cls.readers = {n: GD.Reader(GD.tree(r["tree"]), shape) for n, r in TOOL["results"].items() if "tree" in r}
        if len(cls.readers) != len(TOOL["results"]):
            raise unittest.SkipTest("a script does not parse (GodotSyntax)")
        # engine_verify for both assets, the crate once more (stale reports), godot-import into a user project, and
        # a run whose metadata check writes nothing
        cls.verify = {n: cls.run_hosts(p) for n, p in cls.jobs.items()}
        cls.again = cls.run_hosts(cls.jobs["crate"])
        user = os.path.join(cls.tmp, "user project")
        os.makedirs(user)
        with open(os.path.join(user, "project.godot"), "w", encoding="utf-8") as f:
            f.write("config_version=5\n")
        imp = H.make_job("godot", cls.exports["props"], os.path.join(cls.tmp, "import out"), render=False, save=True,
                         dest="res://props/props", project=user)
        cls.imported = cls.run_hosts(imp, renderers=())
        cls.silent = cls.run_hosts(cls.jobs["props"], silent=("vb_meta.gd",))
        cls.all = list(cls.verify.values()) + [cls.again, cls.imported]

    @classmethod
    def tearDownClass(cls):
        cls.env.stop()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    @classmethod
    def run_hosts(cls, job, renderers=RENDERERS, silent=()):
        fake, log, tried = FakeGodot(cls.readers, silent), set(), []
        read_json = H._read_json

        def reading(path):
            tried.append(os.path.relpath(path, os.path.dirname(job)))
            return read_json(path)
        with mock.patch.object(H, "run_hidden", fake), mock.patch.object(H, "json", RecordingJson(log)), \
                mock.patch.object(H, "_read_json", reading):
            rep = H.run_godot(job, godot=cls.godot, renderers=renderers)
        return {"rep": rep, "fake": fake, "log": log, "tried": tried}

    def runs(self):
        return [r for run in self.all for r in run["fake"].runs]

    # -- job
    def test_job_keys_the_scripts_read_exist(self):
        missing = []
        for script, reader in sorted(self.readers.items()):
            jobs = [job for s, _env, job in self.runs() if s == script]
            self.assertTrue(jobs, f"hosts.py never runs {script}")
            for path, how, line in sorted(reader.reads, key=lambda r: (r[2], r[0])):
                if not any(reach(j, path) for j in jobs):
                    there = sorted({k for j in jobs for d in reach(j, path[:-1]) if isinstance(d, dict) for k in d})
                    missing.append(f"{script}:{line} reads job{show(path)} ({how}), which the job hosts.py passes "
                                   f"does not have (there: {', '.join(there) or 'nothing'})")
        self.assertFalse(missing, "\n" + "\n".join(sorted(set(missing))))

    def test_job_keys_hosts_writes_are_read(self):
        read = {norm(p) for r in self.readers.values() for p, _how, _line in r.reads}
        read |= {p for run in self.all for f, p in run["log"] if f == "job.json"}
        jobs = [job for _s, _env, job in self.runs()]
        problems = []
        for obj in CHECKED_JOB_OBJECTS:
            have = {k for j in jobs for d in reach(j, obj) if isinstance(d, dict) for k in d}
            used = {p[len(obj)] for p in read if len(p) > len(obj) and p[:len(obj)] == obj}
            ignored = IGNORED_JOB_KEYS.get(obj, {})
            for k in sorted(have - used - set(ignored)):
                problems.append(f"the job carries job{show(obj + (k,))}, which no Godot script (nor hosts.py's Godot "
                                f"run) reads: check it in the scripts or list it in IGNORED_JOB_KEYS with the reason")
            for k in sorted(set(ignored) & used):
                problems.append(f"IGNORED_JOB_KEYS lists job{show(obj + (k,))}, which is read now")
            for k in sorted(set(ignored) - have):
                problems.append(f"IGNORED_JOB_KEYS lists job{show(obj + (k,))}, which the job no longer has")
        self.assertFalse(problems, "\n" + "\n".join(problems))

    def test_lightmap_sets_static_light_baking(self):
        imps = glob.glob(os.path.join(self.tmp, "home", "**", "*.glb.import"), recursive=True)
        texts = [open(p, encoding="utf-8").read() for p in imps]
        props = [t for t in texts if "meshes/light_baking" in t]
        self.assertEqual(len(props), 1, imps)                  # the props fixture asks for it, the crate not
        self.assertIn("meshes/light_baking=1", props[0])
        self.assertNotIn("lightmap_texel_size", props[0])       # only read with meshes/light_baking=2 (new UV2)

    def test_lightmap_resolution_is_a_size_hint_per_mesh(self):
        with open(os.path.join(SCRIPTS, "vb_post_import.gd"), encoding="utf-8") as f:
            src = f.read()
        self.assertRegex(src, r"node\.mesh\.lightmap_size_hint = Vector2i\(r, r\)")
        self.assertIn('job.get("lightmap"', src)
        with open(self.jobs["props"], encoding="utf-8") as f:
            self.assertTrue(json.load(f)["lightmap"])           # {mesh name: resolution}, as the script reads it

    def test_blend_accepts_the_importers_depth_prepass(self):
        with open(os.path.join(SCRIPTS, "vb_meta.gd"), encoding="utf-8") as f:
            src = f.read()
        self.assertIn("TRANSPARENCY_ALPHA_DEPTH_PRE_PASS", src)   # glTF BLEND imports as 4, not 1

    # -- processes
    def test_environment(self):
        reads = {s: {n for n, _l in r.env} for s, r in self.readers.items()}
        problems, passed = set(), set()
        for script, env, _job in self.runs():
            given = {k for k in env if k.startswith("VB_")}
            passed |= given
            for n in sorted(reads[script] - given):
                problems.add(f"{script} reads {n}, but hosts.py starts it with {', '.join(sorted(given))}")
        for n in sorted(passed - set().union(*reads.values())):
            problems.add(f"hosts.py passes {n} to Godot, which no script reads")
        self.assertFalse(problems, "\n" + "\n".join(sorted(problems)))

    def test_hosts_runs_every_script_from_the_project(self):
        problems = [p for run in self.all + [self.silent] for p in run["fake"].problems]
        self.assertFalse(problems, "\n" + "\n".join(sorted(set(problems))))
        ran = {s for s, _env, _job in self.runs()}
        self.assertEqual(sorted(set(self.readers) - ran), [], "scripts in scripts/godot that hosts.py never runs")
        self.assertEqual(sorted({s for s, _e, _j in self.imported["fake"].runs}), ["vb_meta.gd", "vb_post_import.gd"])

    # -- reports
    def test_report_files_and_keys(self):
        problems = set()
        for run in self.all:
            written = {rel: (script, schema, line) for script, rel, schema, line in run["fake"].written}
            for rel in sorted(set(run["tried"]) - set(written)):
                problems.add(f"hosts.py reads {rel}, which no script writes (written: {', '.join(sorted(written))})")
            for rel, (script, _schema, line) in sorted(written.items()):
                if rel not in run["tried"]:
                    problems.add(f"{script}:{line} writes {rel}, which hosts.py never reads")
            by_name = {os.path.basename(rel): w for rel, w in written.items()}
            for f, path in sorted(run["log"]):
                if f in by_name and schema_at(by_name[f][1], path) is None:
                    problems.add(f"hosts.py reads {show(path)} from {f}, which {by_name[f][0]} does not write")
            for rel, (script, schema, line) in written.items():
                key = re.sub(r"^render_.*\.json$", "render_<renderer>.json", os.path.basename(rel))
                seen = {p[0] for f, p in run["log"] if f == os.path.basename(rel)}
                for k in sorted(set(schema.get("dict", {})) - seen):
                    if (key, k) not in UNREAD_REPORT_KEYS:
                        problems.add(f"{script}:{line} writes {show((k,))} into {key}, which hosts.py never reads")
        self.assertFalse(problems, "\n" + "\n".join(sorted(problems)))
        self.assertIsNone(self.verify["crate"]["rep"]["error"])
        self.assertEqual(sorted(self.verify["crate"]["rep"]["images"]), sorted(RENDERERS))

    def test_meta_report_matches_the_hosts_fallback(self):
        rep = self.silent["rep"]
        self.assertIn("metadata check ended without a report", rep["error"] or "",
                      "hosts.py found a meta.json although vb_meta.gd wrote none (left from the run before?)")
        meta = next(schema for s, rel, schema, _l in self.verify["crate"]["fake"].written if s == "vb_meta.gd")
        self.assertEqual(sorted(schema_at(meta, ("meta",))["dict"]), sorted(rep["meta"]),
                         "vb_meta.gd's 'meta' and the one hosts.py fills in without a report")

    def test_stale_reports_are_removed(self):
        before = {rel for _s, rel, _schema, _l in self.verify["crate"]["fake"].written}
        left = sorted(before & set(self.again["fake"].out_at_start))
        self.assertFalse(left, f"reports of the previous run still in the output folder when Godot starts: {left}")

    # -- names
    def test_node_extras(self):
        with open(os.path.join(ENGINES, "godot.py"), encoding="utf-8") as f:
            tree = ast.parse(f.read())
        written = {t.slice.value for a in ast.walk(tree) if isinstance(a, ast.Assign) for tgt in a.targets
                   for t in (tgt.elts if isinstance(tgt, ast.Tuple) else [tgt])
                   if isinstance(t, ast.Subscript) and isinstance(t.slice, ast.Constant)
                   and isinstance(t.slice.value, str)}
        self.assertTrue(written, "godot.py writes no node extras (obj['key'] = ...)")
        metas = {(s, m, line) for s, r in self.readers.items() for m, line in r.meta}
        self.assertEqual({m for _s, m, _l in metas}, {GLTF_EXTRAS_META},
                         f"metadata the scripts read: {sorted(metas)}")
        read = {}
        for s, r in sorted(self.readers.items()):
            for _m, k, line in sorted(r.extras):
                read.setdefault(k, f"{s}:{line}")
        problems = [f"godot.py writes node extra {k}, which no Godot script reads" for k in sorted(written - set(read))]
        problems += [f"{where} reads node extra {k}, which godot.py never writes"
                     for k, where in sorted(read.items()) if k not in written]
        self.assertFalse(problems, "\n" + "\n".join(problems))

    def test_socket_prefix(self):
        sockets = sorted({k for _s, _e, job in self.runs() for m in job["meshes"]
                          for k in m["expect"].get("sockets", {})})
        self.assertTrue(sockets, "no sockets in the fixture jobs")
        problems, used = [], {}
        for script in ("vb_meta.gd", "vb_post_import.gd"):
            calls = GD.method_calls(GD.tree(TOOL["results"][script]["tree"]))
            pre = {GD.literal(a[0].kids[0]) for _f, m, _r, a, _l in calls if m == "begins_with" and a
                   and isinstance(a[0], GD.Node) and a[0].rule == "string"}
            mine = {p for p in pre if any(s.startswith(p) for s in sockets)}
            used[script] = mine
            if not mine:
                problems.append(f"{script} tests no name for the prefix of the sockets {sockets}")
            for p in sorted(mine):
                problems += [f"{script} takes {p!r} for the socket prefix, but the job has socket {s}"
                             for s in sockets if not s.startswith(p)]
        if len(set().union(*used.values())) > 1:
            problems.append(f"the scripts disagree on the socket prefix: {used}")
        self.assertFalse(problems, "\n" + "\n".join(problems))

    def test_substr_cuts_the_tested_prefix(self):
        problems = []
        for script, r in sorted(TOOL["results"].items()):
            calls = list(GD.method_calls(GD.tree(r["tree"])))
            for fn, m, recv, args, line in calls:
                if m != "substr" or len(args) != 1 or not isinstance(args[0], GD.Tok):
                    continue
                n = int(args[0].value)
                tested = {GD.literal(a[0].kids[0]) for f2, m2, r2, a, _l in calls if f2 == fn and m2 == "begins_with"
                          and r2 == recv and a and isinstance(a[0], GD.Node) and a[0].rule == "string"}
                if not any(len(p) == n for p in tested):
                    problems.append(f"{script}:{line}: {recv}.substr({n}) cuts {n} characters, but {fn}() tests "
                                    f"{recv}.begins_with() for {sorted(tested) or 'nothing'}")
        self.assertFalse(problems, "\n" + "\n".join(problems))

    def test_collision_suffixes(self):
        with open(os.path.join(ENGINES, "godot.py"), encoding="utf-8") as f:
            tree = ast.parse(f.read())
        fn = next(a for a in ast.walk(tree) if isinstance(a, ast.FunctionDef) and a.name == "_suffix")

        def results(e):  # the strings an expression can give (not the ones its conditions test)
            if isinstance(e, ast.IfExp):
                return results(e.body) | results(e.orelse)
            return {e.value} if isinstance(e, ast.Constant) and isinstance(e.value, str) else set()
        suffixes = set().union(*(results(r.value) for r in ast.walk(fn) if isinstance(r, ast.Return)))
        self.assertTrue(suffixes, "godot._suffix returns no suffix")
        types = self.readers["vb_meta.gd"].types
        shapes = sorted(t for t in types if t.endswith("Shape3D") and not t.startswith("Collision"))
        problems = []
        for s in sorted(suffixes):
            shape = GODOT_SHAPES.get(s)
            if shape is None:
                problems.append(f"godot.py writes the collision suffix {s}: GODOT_SHAPES lacks what Godot builds")
            elif shape not in types:
                problems.append(f"godot.py names collision bodies <name>{s}, for which Godot builds a {shape}; "
                                f"vb_meta.gd reads the points of {shapes} only, so such a body shows as missing")
        self.assertFalse(problems, "\n" + "\n".join(problems))
        cols = {k for _s, _e, job in self.runs() for m in job["meshes"] for k in m["expect"].get("collision", {})}
        self.assertTrue(cols, "no collision bodies in the fixture jobs")

    def test_render_shows_lod0(self):
        # Blender's references show the export meshes themselves (LOD0). vb_render.gd's camera stands size * 4 + 2 m
        # away, for the props beyond LOD0's switch distance (Godot would show SM_Props_LOD1): the script switches the
        # visibility ranges off on every geometry node and hides the LOD levels the job names, before the first
        # capture; and it renders the full mesh, not the importer's generated LODs
        path = ("meshes", "*", "expect", "lods", "*", "name")
        with open(self.jobs["props"], encoding="utf-8") as f:
            job = json.load(f)
        self.assertEqual(reach(job, path), ["SM_Props_LOD1", "SM_Props_LOD2"])
        self.assertGreater(min(v["size"] for v in job["views"]) * 4.0 + 2.0,
                           job["meshes"][0]["expect"]["lods"][0]["distance_m"], "the case this test is about")
        r = self.readers["vb_render.gd"]
        root = GD.tree(TOOL["results"]["vb_render.gd"]["tree"])
        self.assertIn(path, {norm(p) for p, _how, _line in r.reads}, "vb_render.gd reads no LOD level names")

        def holds_names(fn, name):  # the variable is an array of the job's LOD level names
            vals = r.locals.get(fn, {}).get(name) or r.members.get(name) or set()
            return any(v[0] == "job" and norm(v[1]) == path
                       for site in vals if site[0] == "arr" for v in r.boxes.get(site, {}).get("[]", ()))

        def geometry(loops, recv):  # recv runs over the scene's GeometryInstance3D nodes
            it = dict(loops).get(recv)
            calls = GD.method_calls(it) if it is not None else ()
            return any(m == "find_children" and '"GeometryInstance3D"' in map(GD.text, args)
                       for _f, m, _r, args, _l in calls)
        done = {}
        for fn, target, value, conds, loops, line in GD.assignments(root):
            if not (isinstance(target, GD.Node) and target.rule == "getattr"):
                continue
            recv, attr, val = "".join(GD.text(k) for k in target.kids[:-2]), target.kids[-1].value, GD.text(value)
            if attr in ("visibility_range_begin", "visibility_range_end") and val in ("0", "0.0") and not conds \
                    and geometry(loops, recv):
                done.setdefault(attr, set()).add(fn)
            elif attr == "visible" and val == "false" and geometry(loops, recv) and any(
                    f"{recv}.name" in GD.text(c) and any(isinstance(t, GD.Tok) and t.kind == "NAME"
                                                         and holds_names(fn, t.value) for t in GD.walk(c))
                    for c in conds):
                done.setdefault(attr, set()).add(fn)
            elif attr == "mesh_lod_threshold" and val in ("0", "0.0") and fn == "_init":
                done.setdefault(attr, set()).add(fn)
        self.assertEqual(sorted(done), ["mesh_lod_threshold", "visibility_range_begin", "visibility_range_end",
                                        "visible"], "what vb_render.gd does for LOD0 (see the comment above)")
        fns = done["visibility_range_begin"] & done["visibility_range_end"] & done["visible"]
        self.assertEqual(len(fns), 1, done)
        fn = fns.pop()
        init = next(n for n in root.kids if isinstance(n, GD.Node) and n.rule == "func_def"
                    and n.kids[0].kids[0].value == "_init")
        made = [line for _f, m, _r, _a, line in GD.method_calls(init) if m == "instantiate"]
        called = [n.line for n in GD.walk(init) if isinstance(n, GD.Node) and n.rule == "standalone_call"
                  and n.kids[0].value == fn]
        self.assertTrue(made and called and min(called) > min(made),
                        f"_init must call {fn}() after instantiating the scene (instantiate: {made}, {fn}: {called})")

    def test_channel_passes(self):
        passes = self.readers["vb_render.gd"].const_strings("PASSES")
        self.assertEqual(sorted(passes or []), sorted(CC.PASSES), "vb_render.gd's PASSES and chancheck.PASSES")


class MetaAcmr(unittest.TestCase):
    def test_meta_script_reports_acmr(self):
        with open(os.path.join(SCRIPTS, "vb_meta.gd"), encoding="utf-8") as f:
            src = f.read()
        self.assertRegex(src, r"\nfunc _acmr\(indices: PackedInt32Array, cache := 16\) -> float:")
        self.assertRegex(src, r'\["acmr"\] = ')


class TextureParams(unittest.TestCase):
    def write(self, d, name, body="[remap]\n\nimporter=\"texture\"\n\n[params]\n\ncompress/mode=0\n"):
        with open(os.path.join(d, name), "w", encoding="utf-8") as f:
            f.write(body)

    def test_sets_the_table_per_map(self):
        d = tempfile.mkdtemp()
        for n in ("Crate_T_Crate_Normal.png.import", "Crate_T_Crate_ORM.png.import", "icon.svg.import"):
            self.write(d, n)
        params = {m: TC.godot(m, "high" if m == "ORM" else "normal") for m in TC.MAPS}
        changed = H._texture_params(d, params)
        self.assertEqual(sorted(os.path.basename(p) for p in changed),
                         ["Crate_T_Crate_Normal.png.import", "Crate_T_Crate_ORM.png.import"])
        orm = open(os.path.join(d, "Crate_T_Crate_ORM.png.import"), encoding="utf-8").read()
        self.assertIn("compress/mode=2", orm)
        self.assertIn("compress/high_quality=true", orm)
        self.assertIn("compress/normal_map=1", open(os.path.join(d, "Crate_T_Crate_Normal.png.import"),
                                                    encoding="utf-8").read())

    def test_user_project_keeps_existing_texture_settings(self):
        d = tempfile.mkdtemp()
        self.write(d, "Crate_T_Crate_ORM.png.import", "[params]\n\ncompress/mode=3\n")
        changed = H._texture_params(d, {"ORM": TC.godot("ORM", "normal")}, only=set())
        self.assertEqual(changed, [])
        self.assertIn("compress/mode=3", open(os.path.join(d, "Crate_T_Crate_ORM.png.import"), encoding="utf-8").read())

    def test_second_identical_pass_changes_nothing(self):
        d = tempfile.mkdtemp()
        self.write(d, "Crate_T_Crate_ORM.png.import")
        params = {"ORM": TC.godot("ORM", "high")}
        self.assertEqual(len(H._texture_params(d, params)), 1)
        self.assertEqual(H._texture_params(d, params), [])
        self.assertFalse(H._set_import_param(os.path.join(d, "Crate_T_Crate_ORM.png.import"), "compress/mode", "2"))

    def test_run_godot_second_run_does_no_second_import(self):
        tmp = tempfile.mkdtemp()
        export = os.path.join(tmp, "export")
        os.makedirs(export)
        shutil.copy(FIXTURES["crate"], os.path.join(export, "manifest.json"))
        with open(FIXTURES["crate"], encoding="utf-8") as f:
            e = next(iter(json.load(f)["exports"].values()))
        for m in e["meshes"].values():
            for fn in m["files"]:
                open(os.path.join(export, fn), "wb").close()
        user = os.path.join(tmp, "user")
        os.makedirs(user)
        open(os.path.join(user, "project.godot"), "w", encoding="utf-8").write("config_version=5\n")
        job = H.make_job("godot", export, os.path.join(tmp, "out"), render=False, dest="res://c", project=user)
        imports = []

        def fake(cmd, timeout, env=None, cwd=None, log=None, stop=None):
            if "--import" in cmd:
                imports.append(1)
                p = os.path.join(user, "c", "Crate_T_Crate_ORM.png.import")
                if not os.path.isfile(p):   # the first import extracts the texture
                    self.write(os.path.dirname(p), os.path.basename(p))
            return {"rc": 0, "timed_out": False, "stopped": False, "s": 0.0, "fg_changes": 0}
        godot = {"exe": os.path.join(tmp, "Godot.exe"), "console": None, "version": "4.7.2"}
        open(godot["exe"], "wb").close()
        with mock.patch.object(H, "run_hidden", fake), mock.patch.dict(os.environ, {"VIBEBLEND_ENGINE_HOME": tmp}):
            H.run_godot(job, godot=godot, renderers=())
            first = len(imports)
            H.run_godot(job, godot=godot, renderers=())
        self.assertEqual(first, 2)                   # import, set the table, reimport
        self.assertEqual(len(imports) - first, 1)    # nothing to change: one import only
        # a user-project job never writes the shared verify project's project.godot (it could flip a verify run)
        self.assertFalse(os.path.exists(os.path.join(tmp, "godot-4.7.2", "project", "project.godot")))

    def test_hosts_and_texcomp_load_without_numpy(self):
        code = ("import sys, importlib.util, json, os\n"
                "sys.modules['numpy'] = None\n"
                "def load(n, p):\n"
                "    s = importlib.util.spec_from_file_location(n, p); m = importlib.util.module_from_spec(s)\n"
                "    s.loader.exec_module(m); return m\n"
                "h = load('vb_hosts', sys.argv[1])\n"
                "load('vb_texcomp', sys.argv[2])\n"
                "d = sys.argv[3]\n"
                "p = h.make_job('godot', d, os.path.join(d, 'out'))\n"
                "print(json.load(open(p))['compress']['unreal']['ORM'])\n")
        tmp = tempfile.mkdtemp()
        shutil.copy(FIXTURES["crate"], os.path.join(tmp, "manifest.json"))
        r = subprocess.run([sys.executable, "-I", "-c", code, os.path.join(ENGINES, "hosts.py"),
                            os.path.join(GAME, "texcomp.py"), tmp], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "TC_MASKS")

    def test_mobile_turns_on_etc2_astc_in_the_verify_project(self):
        self.assertIn("import_etc2_astc=true", H.godot_project_text(True))
        self.assertIn("import_etc2_astc=false", H.godot_project_text(False))


if __name__ == "__main__":
    unittest.main()
