"""Measure VibeBlend's token footprint and latency against a running (or auto-started) Blender.

    python tools/benchmark.py [--port 9878] [--out docs/benchmark.md] [--section all|core|game]

Token counts are estimates: text ≈ chars/4, images ≈ width*height/750 (Anthropic's published
approximation; large images are downscaled by the API to ≤1.15 MP ≈ 1600 tokens).
"Naive" baselines are what a plain exec/JSON bridge returns for the same information.
"""
import argparse
import json
import os
import statistics
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from vibeblend.client import Client, try_connect  # noqa: E402
from vibeblend.mcp_server import INSTRUCTIONS, TOOLS  # noqa: E402


def tok(s):
    return round(len(s) / 4)


def img_tok(w, h):
    """Anthropic's estimate: tokens ≈ w*h/750 after downscaling to ≤1568 px long side and ≤1.15 MP."""
    f = min(1.0, 1568 / max(w, h), (1.15e6 / (w * h)) ** 0.5)
    return round((w * f) * (h * f) / 750)


NAIVE_SCENE = r'''
import json
out = []
for o in bpy.context.scene.objects:
    out.append({"name": o.name, "type": o.type, "location": list(o.location), "rotation_euler": list(o.rotation_euler),
                "scale": list(o.scale), "dimensions": list(o.dimensions), "parent": o.parent.name if o.parent else None,
                "materials": [s.material.name for s in o.material_slots if s.material],
                "modifiers": [{"name": m.name, "type": m.type} for m in o.modifiers],
                "collection": [c.name for c in o.users_collection], "visible": o.visible_get()})
json.dumps({"scene": bpy.context.scene.name, "frame": bpy.context.scene.frame_current, "objects": out}, indent=2)
'''

BUILD = r'''
vb.clear()
vb.studio()
for i in range(40):
    kind = ('cube', 'uvsphere', 'cylinder', 'cone', 'torus')[i % 5]
    o = vb.mesh(kind, f'Prop{i:02d}', size=.6, radius=.3, depth=.6, loc=((i % 8) * 1.5 - 5, (i // 8) * 1.5 - 3, .3),
                mat=vb.mat(f'M{i % 6}', ('#c0392b', '#2980b9', '#27ae60', '#f39c12', '#8e44ad', '#7f8c8d')[i % 6]))
    if i % 3 == 0:
        vb.mod(o, 'BEVEL', width=.03, segments=2)
'''

DSL = """noise = TexNoise; Scale=6; Detail=8
ramp = ValToRGB; ramp=[(0.35,'#3b1d0e'),(0.7,'#b5651d')]
noise.Fac > ramp.Fac
ramp.Color > bsdf.Base Color
noise.Fac > bsdf.Roughness"""

BPY_EQUIV = """import bpy
mat = bpy.data.materials.get("Rust") or bpy.data.materials.new("Rust")
mat.use_nodes = True
nt = mat.node_tree
bsdf = nt.nodes.get("Principled BSDF")
noise = nt.nodes.new("ShaderNodeTexNoise")
noise.name = "noise"
noise.inputs["Scale"].default_value = 6.0
noise.inputs["Detail"].default_value = 8.0
ramp = nt.nodes.new("ShaderNodeValToRGB")
ramp.name = "ramp"
el = ramp.color_ramp.elements
el[0].position = 0.35
el[0].color = (0.0423, 0.0123, 0.0047, 1.0)
el[1].position = 0.7
el[1].color = (0.4621, 0.1329, 0.0123, 1.0)
nt.links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
nt.links.new(noise.outputs["Fac"], bsdf.inputs["Roughness"])
noise.location = (-600, 0)
ramp.location = (-300, 0)"""

NAIVE_ERR = r'''
import traceback, io, contextlib
src = "import bpy\nob = bpy.data.objects['Prop01']\nob.locaton.z += 1\n"
try:
    exec(compile(src, "<string>", "exec"), {})
    r = "ok"
except Exception:
    r = traceback.format_exc()
r
'''


FIXTURE = os.path.join(ROOT, "tests", "fixtures", "crate.py")
GAME = r'''
import sys, os, time, tempfile
P = sys.modules[vb.__name__.rpartition('.')[0]]
G = sys.modules[P.__name__ + '.game']
exec(open(FIXTURE, encoding='utf-8').read())
import bmesh
def layout_A(objs):
    crate_uvs(objs, 'A')
def timed(fn):
    t = time.perf_counter(); line = fn()
    return line, round(time.perf_counter() - t, 3)
def run_all(out, first=False):
    calls = [('plan', lambda: vb.plan('#Crate')), ('pivot', lambda: vb.pivot('#Crate')),
             ('hardsurface', lambda: vb.hardsurface('#Crate')),
             ('freeze', lambda: vb.freeze('#Crate')),
             ('unwrap', lambda: vb.unwrap('#Crate', layout=layout_A) if first else vb.unwrap('#Crate')),
             ('bake', lambda: vb.bake('#Crate', budget_s=600)), ('merge', lambda: vb.merge('#Crate')),
             ('export unreal', lambda: vb.export_game('#Crate', engine='unreal', out=os.path.join(out, 'ue'))),
             ('export godot', lambda: vb.export_game('#Crate', engine='godot', out=os.path.join(out, 'godot')))]
    return [(n,) + timed(f) for n, f in calls]
def kill_worker():
    p = G.worker._W.get('proc')
    if p is not None and p.poll() is None:
        p.kill(); p.wait(10)
vb.clear()
build_crate()
vb.asset('#Crate', res=RES)
out = tempfile.mkdtemp()
full = run_all(out, first=True)
status = vb.status('#Crate')
again = run_all(out)
fin_same = timed(lambda: vb.finalize('#Crate', budget_s=600))
bpy.data.objects['Bracket'].location.x += 0.01
moved = run_all(out)
bpy.data.objects['Bracket'].location.x -= 0.01
fin_moved = timed(lambda: vb.finalize('#Crate', budget_s=600))
a = G.asset.resolve('#Crate')
def overhead(name):
    me = bpy.data.meshes.new('bench'); bm = bmesh.new(); bmesh.ops.create_cube(bm, size=0.1); bm.to_mesh(me); bm.free()
    with G.txn.begin(a, 'bench') as t:
        t.replace(None, t.new_object(name, me))
    return round(t.elapsed_overhead_ms, 2)
light = overhead('BenchLight_bake')
big = bpy.data.meshes.new('big'); bm = bmesh.new()
bmesh.ops.create_grid(bm, x_segments=1000, y_segments=1000, size=10); bm.to_mesh(big); bm.free()
bpy.context.scene.collection.objects.link(bpy.data.objects.new('Big', big))
bpy.data.images.new('Huge', 4096, 4096)
heavy = overhead('BenchHeavy_bake')
bakes = []
for res in (RES, 2048):
    if res != RES:
        vb.asset('#Crate', res=res)
        for s_ in ('plan', 'hardsurface', 'freeze', 'unwrap'):
            getattr(vb, s_)('#Crate')
    for dev in ('GPU', 'CPU'):
        kill_worker()
        os.environ['VIBEBLEND_GPU'] = '1' if dev == 'GPU' else '0'
        bakes.append((res, dev) + timed(lambda: vb.bake('#Crate', budget_s=900, force=True)))
kill_worker()
os.environ['VIBEBLEND_GPU'] = '1'
result = (full, status, again, moved, light, heavy, bakes, fin_same, fin_moved)
'''


def game(c, res=512):
    """Game-asset pipeline on the test crate: per step time and output tokens, incremental reruns, transaction
    overhead, AO bake GPU vs CPU."""
    import ast
    code = GAME.replace("FIXTURE", repr(FIXTURE)).replace("RES", str(res))
    r = c.call("exec", code=code + "\nprint(repr(result))", diff=False, max_out=10 ** 6)
    if not r["ok"]:
        raise SystemExit("game benchmark failed:\n" + r["text"])
    row = next(ln for ln in reversed(r["text"].splitlines()) if ln.startswith("(["))
    full, status, again, moved, light, heavy, bakes, fin_same, fin_moved = ast.literal_eval(row)
    total_tok = sum(tok(line) for _n, line, _s in full) + tok(status)
    lines = ["", f"## Game-asset pipeline (test crate, {res}x{res} texture set)", "",
             "Fixture -> plan, pivot, hardsurface, freeze, unwrap (layout A), AO bake (bake worker), merge, export "
             "Unreal + Godot with reimport check. Tokens = what the AI reads back.", "",
             "| Step | s | Tokens | Output |", "|---|---:|---:|---|"]
    for n, line, s in full:
        lines.append(f"| {n} | {s:.2f} | {tok(line)} | `{line}` |")
    lines.append(f"| status (`inspect pipeline:Crate`) | | {tok(status)} | {len(status.splitlines())} lines |")
    lines += [f"| **total** | **{sum(s for _n, _l, s in full):.2f}** | **{total_tok}** | |", "",
              "| Incremental run | s | Steps that ran |", "|---|---:|---|"]
    for what, runs in (("nothing changed", again), ("Bracket moved 1 cm", moved)):
        ran = [n for n, line, _s in runs if not line.endswith(": unchanged")]
        lines.append(f"| {what} | {sum(s for _n, _l, s in runs):.2f} | {', '.join(ran) or '–'} |")
    lines += ["", "| `vb.finalize` (all steps in one call, unreal export) | s | Tokens | Lines | First line |",
              "|---|---:|---:|---:|---|"]
    for what, (line, s) in (("nothing changed", fin_same), ("Bracket moved back 1 cm", fin_moved)):
        lines.append(f"| {what} | {s:.2f} | {tok(line)} | {len(line.splitlines())} | `{line.splitlines()[0]}` |")
    steps = [tok(line) for _n, line, _s in full]
    fin_full = fin_moved[0]
    budget = [("step line", f"max {max(steps):.0f} tokens", "<= 40 tokens", max(steps) <= 40),
              ("`inspect pipeline`", f"{tok(status):.0f} tokens, {len(status.splitlines())} lines", "<= 250 tokens",
               tok(status) <= 250),
              ("`vb.finalize` unchanged", f"{len(fin_same[0].splitlines())} line", "1 line",
               len(fin_same[0].splitlines()) == 1),
              ("`vb.finalize` after a change", f"{tok(fin_full):.0f} tokens, {len(fin_full.splitlines())} lines",
               "<= 300 tokens, <= 15 lines", tok(fin_full) <= 300 and len(fin_full.splitlines()) <= 15),
              ("rough shape to checked export", f"{total_tok} tokens", "<= 3000 tokens", total_tok <= 3000)]
    lines += ["", "| Spec 20 budget | Measured | Target | |", "|---|---:|---:|---|"]
    lines += [f"| {what} | {got} | {want} | {'ok' if ok else 'OVER'} |" for what, got, want, ok in budget]
    lines += ["", "tests/test_game_budgets.py checks the same budgets (plus texture, collision, lod, qa) "
              "in the suite."]
    lines += ["", "| Measurement | Value |", "|---|---:|",
              f"| transaction overhead, crate scene | {light} ms |",
              f"| transaction overhead, + 1M-quad mesh and 4K image | {heavy} ms |"]
    for bres, dev, line, s in bakes:
        lines.append(f"| AO bake step, {bres}², {dev} (`{line.split(': ', 1)[1]}`) | {s:.2f} s |")
    lines += ["", "Bake step time includes the job hand-over (input file, worker start, compose); the time in the "
              "line is the bake itself. At 512² setup dominates, so GPU and CPU are close."]
    return lines


def dims(text):
    import re
    m = re.search(r"(\d+)x(\d+) ~", text)
    return (int(m.group(1)), int(m.group(2))) if m else (512, 288)


def median_ms(fn, n):
    ts = []
    for _ in range(n):
        t = time.perf_counter()
        fn()
        ts.append((time.perf_counter() - t) * 1000)
    return statistics.median(ts)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=None)
    ap.add_argument("--out", default=None)
    ap.add_argument("--section", choices=("all", "core", "game"), default="all")
    a = ap.parse_args()
    if a.port:
        c = Client(port=a.port)
        c.connect()
    else:
        c = try_connect()
        if c is None:
            from vibeblend.launcher import start_headless
            t = time.perf_counter()
            start_headless(port=9878)
            print(f"cold start headless: {time.perf_counter() - t:.1f}s")
            c = Client(port=9878)
            c.connect()
    info = c.call("ping")["text"]
    if a.section == "game":
        out = "\n".join([f"# VibeBlend benchmark (game section)\n", f"`{info}`"] + game(c)) + "\n"
        print(out)
        if a.out:
            with open(a.out, "w", encoding="utf-8") as f:
                f.write(out)
        return
    rows = []

    def row(what, vb, naive, note=""):
        rows.append((what, vb, naive, note))

    schema = json.dumps(TOOLS, separators=(",", ":"))
    row("MCP tool schemas (6 tools)", tok(schema), None, "loaded lazily by Claude Code's tool search")
    row("MCP server instructions", tok(INSTRUCTIONS), None, "loaded at session start")

    c.call("exec", code=BUILD, diff=False)
    scene = c.call("scene")["text"]
    naive_scene = c.call("exec", code=NAIVE_SCENE, diff=False, max_out=10 ** 7)["text"]
    row("Scene overview, 45 objects", tok(scene), tok(naive_scene), "naive = JSON dump of the same fields (indent=2)")

    r = c.call("exec", code="o = vb.dup('Prop03', loc=(7,0,.3)); vb.mod(o, 'SUBSURF', levels=2)")
    after = c.call("scene")["text"]
    row("Verify one edit", tok(r["text"]), tok(after), "diff in the result vs. re-reading the (already compact) scene")

    c.call("exec", code="vb.mat('Rust', '#8a4b2a')", diff=False)
    r = c.call("exec", code=f"vb.shader('Rust', '''{DSL}''')", diff=False)
    assert r["ok"], r["text"]
    row("Write shader graph (noise→ramp→BSDF)", tok(DSL), tok(BPY_EQUIV), "node DSL vs. equivalent bpy code")
    dump = c.call("inspect", target="mat:Rust")["text"]
    row("Read shader graph", tok(dump), None, "DSL dump, round-trippable")

    err = c.call("exec", code="ob = D.objects['Prop01']\nob.locaton.z += 1", diff=False)["text"]
    naive_err = c.call("exec", code=NAIVE_ERR, diff=False)["text"]
    row("Error feedback (typo)", tok(err), tok(naive_err), "naive traceback has no fix hint: usually costs an extra dir()/docs round trip")

    v = c.call("view", view="persp", size=512)
    w, h = dims(v["text"])
    full = img_tok(1920, 1080)
    row(f"Visual check ({w}x{h} JPEG)", img_tok(w, h), full, "naive = full-HD screenshot (after API downscaling)")
    vq = c.call("view", view="quad", size=512)
    qw, qh = dims(vq["text"])
    row("4 views in one image (quad)", img_tok(qw, qh), 4 * full, "naive = 4 separate full-HD screenshots")
    c.call("exec", code="if not C.scene.camera: vb.camera((14,-14,9),(0,0,0))", diff=False)
    ft = c.call("view", mode="text")["text"]
    vc = c.call("view", view="camera", size=512)
    cw, ch = dims(vc["text"])
    row("Check framing (text report vs camera image)", tok(ft), img_tok(cw, ch),
        "report: in/cut/outside per object, fill %, margins, fixes; image needs visual estimation")

    lat = median_ms(lambda: c.call("exec", code="1+1", diff=False, undo=False), 50)
    lat_undo = median_ms(lambda: c.call("exec", code="1+1", diff=False), 20)
    lat_diff = median_ms(lambda: c.call("exec", code="D.objects['Prop00'].location.z += 0.0", diff=True), 20)
    flip = [0.01]

    def move():
        flip[0] = -flip[0]
        return c.call("exec", code=f"D.objects['Prop00'].location.z += {flip[0]}", diff=True)
    lat_check = median_ms(move, 20)
    lat_scene = median_ms(lambda: c.call("scene"), 20)
    lat_view = median_ms(lambda: c.call("view", view="persp", size=512), 5)
    lat_api = median_ms(lambda: c.call("api", query="node SetPosition"), 5)

    lines = [f"# VibeBlend benchmark\n", f"`{info}`\n",
             "Token estimates: text ≈ chars/4, images ≈ w·h/750. Lower is better.\n",
             "| Task | VibeBlend | Naive | Saving | How measured |", "|---|---:|---:|---:|---|"]
    for what, vbt, nv, note in rows:
        sav = f"{(1 - vbt / nv) * 100:.0f}%" if nv else ""
        lines.append(f"| {what} | {vbt} | {nv if nv is not None else '–'} | {sav} | {note} |")
    lines += ["", "| Latency (median) | ms |", "|---|---:|",
              f"| exec round trip (`1+1`) | {lat:.1f} |",
              f"| exec incl. headless undo snapshot (45 objects) | {lat_undo:.1f} |", f"| exec + scene diff (45 objects) | {lat_diff:.1f} |",
              f"| exec moving an object: diff + automatic check (45 objects) | {lat_check:.1f} |",
              f"| scene overview | {lat_scene:.1f} |", f"| api lookup (node sockets) | {lat_api:.1f} |",
              f"| view 512 px | {lat_view:.0f} |"]
    if a.section == "all":
        lines += game(c)
    out = "\n".join(lines) + "\n"
    print(out)
    if a.out:
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        with open(a.out, "w", encoding="utf-8") as f:
            f.write(out)


if __name__ == "__main__":
    main()
