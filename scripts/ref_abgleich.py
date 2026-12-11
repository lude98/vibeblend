"""Reference comparison (stages 3c to 5, docs/referenz.md): builds the recreation of Poly Haven 'wooden_crate_01'
(tests/fixtures/ref_crate.py) in a headless Blender of its own, bakes, textures (vb.texture with the presets wood,
rope and iron in the reference's mean colours and roughness), merges, makes LODs and collision (vb.lod,
vb.collision), runs vb.qa(fix='safe') and vb.ref_compare,
imports the reference and renders the same views of both side by side (left the recreation, right the reference) as
Clay, Clay + normal map and material.

    python scripts/ref_abgleich.py [--quick] [--out DIR] [--no-render] [--save FILE.blend] [--res 4096]

Output: %LOCALAPPDATA%/vibeblend/look/referenz/*.png, qa.txt (the qa report of the fix run, then every open
finding) and index.md with the ref_compare line and one question per image. --quick: 128 px, 4 samples, 256 px
textures with a texel target they meet (128 px/m, no 4096 rebake), grey world, a temporary folder (the
test). --no-render: stop after vb.ref_compare (numbers and qa.txt
only). --save: a copy of the .blend after qa (objects and images, not the ledger) to look at the findings. --res:
the starting texture size (default 2048; the acceptance asks for 4096, which wants a GPU)."""
import argparse
import os
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from look_etappe3 import free_port, run, until_done  # noqa: E402
from tests._blender import G as PRE  # noqa: E402
from vibeblend.client import Client  # noqa: E402
from vibeblend.launcher import start_headless  # noqa: E402

REF = "wooden_crate_01"
FIXTURE = os.path.join(ROOT, "tests", "fixtures", "ref_crate.py")
BAD = ("rolled back", "conflict", "needs", "failed")
# presets in the reference's texture averages (linear colour, roughness), as in the fixture's materials; the iron
# preset is blackened (dielectric) iron, the reference's is bare metal (metallic 0.75 on average): metallic 1, rust and
# dirt turn patches dielectric again
MATERIALS = {"RefWood": {"preset": "wood", "color": (0.166, 0.062, 0.022), "roughness": 0.61},
             "RefRope": {"preset": "rope", "color": (0.153, 0.095, 0.055), "roughness": 0.92},
             "RefIron": {"preset": "iron", "color": (0.075, 0.073, 0.071), "roughness": 0.59, "metallic": 1.0}}

# --quick: a texel target the 256 px textures meet, so vb.qa(fix='safe') does not rebake at 4096 px (40+ min
# on a CPU)
QUICK_TEXEL = ", texel=128"

BUILD = PRE + f"exec(open({FIXTURE!r}, encoding='utf-8').read())\nimport bpy\n" + """
build_ref_crate()
for s_ in ('plan', 'pivot', 'hardsurface', 'highpoly', 'lowpoly', 'freeze'):
    r_ = getattr(vb, s_)('#RefCrate')
    print(r_.splitlines()[0])
    assert not any(w in r_ for w in @BAD@), r_
r_ = vb.unwrap('#RefCrate', res=[@RES@, @RES@]@TEXEL@)
print(r_.splitlines()[0])
assert 'rolled back' not in r_, r_
"""

# camera views: name, label, target, direction from the target, distance (m), lens (mm)
VIEWS = [("vorne_34", "Vorn 3/4", (0.0, 0.0, 0.17), (-1.0, -1.4, 0.9), 1.9, 50),
         ("ecke_nah", "Korpusecke nah", (0.31, -0.17, 0.27), (0.8, -1.0, 0.6), 0.42, 50),
         ("seil", "Seilgriff", (0.39, 0.0, 0.11), (1.0, -0.55, 0.35), 0.62, 50),
         ("ueberfall", "Überfall", (0.0, -0.2, 0.29), (0.3, -1.0, 0.35), 0.36, 50)]
MODES = {"clay": "Clay: Stimmen Silhouette, Proportionen und Kantenrundung?",
         "normal": "Clay + Normal-Map: Liest sich die Detailstruktur (Fugen, Nägel, Litzen, Kantenrundung) so "
                   "dicht und an denselben Stellen wie rechts?",
         "material": "Material: Der Nachbau trägt die Texturen aus vb.texture (Holz, Seil, Eisen in den "
                     "Mittelwerten der Referenz, mit Maserung, Kantenabnutzung, Schmutz und Rost). Stimmen Farbe, "
                     "Helligkeit, Glanz und Streuung je Material, folgt die Maserung den Brettern, sitzen Abnutzung "
                     "und Schmutz an glaubhaften Stellen, und wirkt das Ganze so plastisch wie rechts?"}

# every open finding of the last qa run (the report itself lists only the new ones after the first run)
ALL_QA = PRE + """
a_ = G.asset.resolve('#RefCrate')
last_ = (G.ledger.current().asset(a_.uid).get('qa') or {}).get('last') or {}
print('<<' + '\\n'.join(f"{v['severity']} {k}: {v['text']}" for k, v in sorted(last_.items())) + '>>')
"""

RENDER = PRE + r'''
import math, os
import numpy as np
from mathutils import Vector
gpu_ = sys.modules[P.__name__ + '.gpu']
sc = bpy.context.scene
sc.render.engine = 'CYCLES'
dev_ = gpu_.use_gpu(sc)
sc.cycles.samples = @SAMPLES@
sc.cycles.use_denoising = @SAMPLES@ >= 16
sc.render.resolution_x, sc.render.resolution_y = @SIZE@, @SIZE@ * 3 // 4
sc.render.resolution_percentage = 100
sc.render.image_settings.file_format = 'PNG'
sc.render.film_transparent = False
world = bpy.data.worlds.new('VB_Ref')
world.use_nodes = True
nt_ = world.node_tree
bg_ = nt_.nodes['Background']
sky_ = 'grey'
if @HDRI@:
    try:
        import importlib
        assets_ = importlib.import_module(P.__name__ + '.assets')
        aid_, path_ = assets_.hdri_file('studio_small_09', '1k')
        env_ = nt_.nodes.new('ShaderNodeTexEnvironment')
        env_.image = bpy.data.images.load(path_)
        nt_.links.new(env_.outputs['Color'], bg_.inputs['Color'])
        sky_ = aid_
    except Exception as e_:
        sky_ = 'grey (' + type(e_).__name__ + ')'
if sky_.startswith('grey'):
    bg_.inputs['Color'].default_value = (0.5, 0.5, 0.5, 1.0)
sc.world = world
before_ = G.calibrate._snapshot()
rid_, refs_ = G.refcompare.load(@REF@)
ours_ = [bpy.data.objects[n] for n in ('SM_RefCrate_Body', 'SM_RefCrate_Lid')]
both_ = ours_ + list(refs_)
cam = bpy.data.objects.new('VB_RefCam', bpy.data.cameras.new('VB_RefCam'))
sc.collection.objects.link(cam)
sc.camera = cam
clay_ = bpy.data.materials.new('VB_RefClay')
clay_.use_nodes = True
bsdf_ = next(n for n in clay_.node_tree.nodes if n.type == 'BSDF_PRINCIPLED')
bsdf_.inputs['Base Color'].default_value = (0.6, 0.6, 0.6, 1.0)
bsdf_.inputs['Roughness'].default_value = 0.55

nclay_ = {}

def with_normal(img):
    if img.name not in nclay_:
        m_ = clay_.copy()
        nt = m_.node_tree
        tx = nt.nodes.new('ShaderNodeTexImage')
        tx.image = img
        nm = nt.nodes.new('ShaderNodeNormalMap')
        nt.links.new(tx.outputs['Color'], nm.inputs['Color'])
        b_ = next(n for n in nt.nodes if n.type == 'BSDF_PRINCIPLED')
        nt.links.new(nm.outputs['Normal'], b_.inputs['Normal'])
        nclay_[img.name] = m_

    return nclay_[img.name]

orig_ = {o.name: [s.material for s in o.material_slots] for o in both_}
nimg_ = {o.name: G.refcompare._images(o)[1] for o in both_}  # before any mode replaces the materials

def mode(m):
    for o in both_:
        nimg = nimg_[o.name] if m == 'normal' else None
        for i, s in enumerate(o.material_slots):
            s.material = orig_[o.name][i] if m == 'material' else (with_normal(nimg) if nimg else clay_)

def render(objs, path, target, direction, dist, lens):
    for o in sc.objects:
        o.hide_render = o not in objs
    t = Vector(target)
    cam.location = t + Vector(direction).normalized() * dist
    cam.rotation_euler = (t - cam.location).to_track_quat('-Z', 'Y').to_euler()
    cam.data.lens = lens
    sc.render.filepath = path
    bpy.ops.render.render(write_still=True)
    im = bpy.data.images.load(path, check_existing=False)
    w, h = im.size
    px = np.empty(w * h * 4, np.float32)
    im.pixels.foreach_get(px)
    bpy.data.images.remove(im)
    os.remove(path)
    return px.reshape(h, w, 4)

def save_png(arr, path):
    h, w = arr.shape[:2]
    im = bpy.data.images.new('VB_RefTmp', w, h, alpha=True)
    im.pixels.foreach_set(np.ascontiguousarray(arr, np.float32).ravel())
    im.filepath_raw = path
    im.file_format = 'PNG'
    im.save()
    bpy.data.images.remove(im)

done = []
try:
    for k, (view, _label, target, direction, dist, lens) in enumerate(@VIEWS@):
        for m in @MODES@:
            mode(m)
            tmp = os.path.join(@OUT@, '_tmp.png')
            a_ = render(ours_, tmp, target, direction, dist, lens)
            b_ = render(list(refs_), tmp, target, direction, dist, lens)
            sep = np.ones((a_.shape[0], 4, 4), np.float32)
            name = f'{k + 1:02d}_{view}_{m}.png'
            save_png(np.concatenate([a_, sep, b_], axis=1), os.path.join(@OUT@, name))
            done.append(name)
finally:
    mode('material')
    G.calibrate._clear(before_)  # also removes the camera and the clay materials made after the snapshot
for o in ours_:
    o.hide_render = False
tex_ = max(max(u_['res']) for u_ in G.checks.QaCtx(G.asset.resolve('#RefCrate')).uv.values())
print('<<' + repr((done, dev_, sky_, tex_)) + '>>')
'''


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--quick", action="store_true", help="128 px, 4 samples, 256 px textures, temporary folder")
    ap.add_argument("--out", help="output folder")
    ap.add_argument("--no-render", action="store_true", help="stop after vb.ref_compare")
    ap.add_argument("--save", help="save a copy of the .blend here after qa")
    ap.add_argument("--res", type=int, help="starting texture size (default 2048, --quick 256)")
    args = ap.parse_args(argv)
    q = args.quick
    out = args.out or (tempfile.mkdtemp(prefix="vb_ref_") if q else
                       os.path.join(os.environ.get("LOCALAPPDATA", tempfile.gettempdir()), "vibeblend", "look",
                                    "referenz"))
    os.makedirs(out, exist_ok=True)
    size, samples, res = (128, 4, 256) if q else (960, 64, 2048)
    res = args.res or res
    maps = ["normal", "ao", "curvature"] if q else ["normal", "ao", "curvature", "basecolor", "roughness", "metallic"]
    port = free_port()
    proc = start_headless(port=port, wait=180)
    c = Client(port=port, timeout=3600.0)
    try:
        c.connect(timeout=10)
        t0 = time.time()
        build = BUILD.replace("@RES@", str(res)).replace("@TEXEL@", QUICK_TEXEL if q else "")
        print(run(c, build.replace("@BAD@", repr(BAD))).strip())
        lines = [until_done(c, f"vb.bake('#RefCrate', maps={maps!r}, budget_s=60)"),
                 until_done(c, f"vb.texture('#RefCrate', materials={MATERIALS!r}, budget_s=60)"),
                 until_done(c, "vb.merge('#RefCrate')"),
                 until_done(c, "vb.lod('#RefCrate')"),
                 until_done(c, "vb.collision('#RefCrate')"),
                 until_done(c, "vb.qa('#RefCrate', fix='safe', budget_s=60)")]
        for line in lines:
            print(line.splitlines()[0])
        every = run(c, ALL_QA).split("<<", 1)[1].rsplit(">>", 1)[0]
        with open(os.path.join(out, "qa.txt"), "w", encoding="utf-8", newline="\n") as f:
            f.write(lines[-1] + "\n")  # the qa report: findings, fixes, waiting checks
            f.write(f"\nopen findings ({len(every.splitlines())}):\n{every}\n" if every else "\nopen findings: none\n")
        if args.save:
            run(c, f"import bpy\nbpy.ops.wm.save_as_mainfile(filepath={os.path.abspath(args.save)!r}, copy=True)")
        cmp_ = until_done(c, f"vb.ref_compare('#RefCrate', {REF!r})")
        print(cmp_)
        if " vs " not in cmp_:
            print(f"reference not available: {cmp_}")
            return 2
        if args.no_render:
            with open(os.path.join(out, "qa.txt"), "a", encoding="utf-8", newline="\n") as f:
                f.write(f"\n{cmp_}\n")
            return 0
        code = (RENDER.replace("@SAMPLES@", str(samples)).replace("@SIZE@", str(size)).replace("@HDRI@", str(not q))
                .replace("@OUT@", repr(out)).replace("@REF@", repr(REF)).replace("@VIEWS@", repr(VIEWS))
                .replace("@MODES@", repr(list(MODES))))
        t = run(c, code)
        done, dev, sky, tex = eval(t.split("<<", 1)[1].rsplit(">>", 1)[0])
    finally:
        try:
            c.call("quit")
        except Exception:
            pass
        c.close()
        try:
            proc.wait(timeout=30)
        except Exception:
            proc.kill()
    labels = {v[0]: v[1] for v in VIEWS}
    with open(os.path.join(out, "index.md"), "w", encoding="utf-8", newline="\n") as f:
        f.write(f"# Referenzabgleich {REF} (Etappe 4)\n\nLinks der Nachbau (tests/fixtures/ref_crate.py), rechts die "
                f"Referenz (Poly Haven, CC0, 4k). Texturen {tex} px (Start {res}), Cycles {samples} Samples ({dev}), "
                f"Welt: {sky}, Bauzeit {time.time() - t0:.0f} s.\n\n")
        f.write(f"`{cmp_}`\n\n")
        f.write("Bake/Texture/Merge/LOD/Collision/QA: " + " | ".join(line.splitlines()[0] for line in lines) + "\n\n")
        for name in done:
            key = os.path.splitext(name)[0]
            view, m = key[3:].rsplit("_", 1)
            f.write(f"## {key}\n\n![{key}]({name})\n\n**Frage:** {labels[view]}, {MODES[m]}\n\n")
    print(f"{len(done)} images + index.md in {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
