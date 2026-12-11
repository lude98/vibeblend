"""Look renders for Look-Abnahme 1 (stage 3): builds the test crate with all three ways (midpoly body, bevelbake lid
r 10 mm, highlow bracket with the V-groove high and the bolt of the test fixture) in a headless Blender of its own,
bakes at 2048 (fix='safe' raises it when the texel density falls short), merges, runs vb.qa(fix='safe') and renders beauty shots (Cycles, 64 samples, GPU) and map crops.

    python scripts/look_etappe3.py [--quick] [--out DIR]

Output: %LOCALAPPDATA%/vibeblend/look/etappe-3/*.png, the Prüfbogen and index.md with one question per image.
--quick: 128 px, 4 samples, 256 px textures with a texel target they meet (64 px/m, no 4096 rebake), grey
world, a temporary folder (the test)."""
import argparse
import os
import socket
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, ROOT)

from tests.test_game_bake import PROJ_SETUP  # noqa: E402  (crate fixture: build_crate, make_high, uv_at)
from vibeblend.client import Client  # noqa: E402
from vibeblend.launcher import start_headless  # noqa: E402

MAPS = ["normal", "ao", "curvature", "thickness", "position", "id", "basecolor", "metallic", "roughness"]
BUSY = ("job ", "call again")

# --quick: a texel target the 256 px textures meet, so vb.qa(fix='safe') does not rebake at 4096 px (40+ min
# on a CPU)
QUICK_TEXEL = ", texel=64"

BUILD = PROJ_SETUP + """
build_crate()
make_high()
vb.asset('#Crate', part_workflows={'Lid': 'bevelbake', 'Bracket': 'highlow'})
for s_ in ('plan', 'pivot', 'hardsurface', 'highpoly', 'lowpoly', 'freeze'):
    r_ = getattr(vb, s_)('#Crate', **({'radius': 0.01} if s_ == 'hardsurface' else {}))
    print(r_.splitlines()[0])
    assert not any(w in r_ for w in ('rolled back', 'conflict', 'needs', 'failed')), r_
r_ = vb.unwrap('#Crate', res=[@RES@, @RES@]@TEXEL@)
print(r_.splitlines()[0])
assert 'rolled back' not in r_, r_
"""

# one call per job wait: a long bake must not hold a single request past the client timeout
AGAIN = PROJ_SETUP + "r_ = @CALL@\nprint('<<' + r_ + '>>')\n"

RENDER = PROJ_SETUP + r'''
import math, os, shutil
import numpy as np
from mathutils import Vector
gpu_ = sys.modules[P.__name__ + '.gpu']
sc = bpy.context.scene
sc.render.engine = 'CYCLES'
dev_ = gpu_.use_gpu(sc)
sc.cycles.samples = @SAMPLES@
sc.cycles.use_denoising = @SAMPLES@ >= 16
sc.render.resolution_x, sc.render.resolution_y = @SIZE@, @SIZE@ * 3 // 4
sc.render.image_settings.file_format = 'PNG'
sc.render.film_transparent = False
world = bpy.data.worlds.new('VB_Look')
world.use_nodes = True
nt_ = world.node_tree
bg_ = nt_.nodes['Background']
sky_ = 'grey'
if @HDRI@:
    try:
        import importlib
        assets_ = importlib.import_module(P.__name__ + '.assets')  # not imported by the add-on itself
        aid_, path_ = assets_.hdri_file('studio_small_09', '1k')
        env_ = nt_.nodes.new('ShaderNodeTexEnvironment')
        env_.image = bpy.data.images.load(path_)
        nt_.links.new(env_.outputs['Color'], bg_.inputs['Color'])
        sky_ = aid_
    except Exception as e_:  # offline: neutral grey
        sky_ = 'grey (' + type(e_).__name__ + ')'
if sky_.startswith('grey'):
    bg_.inputs['Color'].default_value = (0.5, 0.5, 0.5, 1.0)
sc.world = world
keep = ('SM_Crate_Body', 'SM_Crate_Lid')
for o in sc.objects:
    o.hide_render = o.name not in keep
cam = bpy.data.objects.new('VB_LookCam', bpy.data.cameras.new('VB_LookCam'))
sc.collection.objects.link(cam)
sc.camera = cam
done = []

def shot(name, target, direction, dist, lens=50):
    t = Vector(target)
    cam.location = t + Vector(direction).normalized() * dist
    cam.rotation_euler = (t - cam.location).to_track_quat('-Z', 'Y').to_euler()
    cam.data.lens = lens
    sc.render.filepath = os.path.join(@OUT@, name + '.png')
    bpy.ops.render.render(write_still=True)
    done.append(name + '.png')

lid = bpy.data.objects['SM_Crate_Lid']
shot('01_vorne_34', (0.0, 0.0, 0.28), (-1.0, -1.4, 0.9), 2.4)
lid.rotation_euler.x = math.radians(-60.0)  # the lid's origin is the hinge (pivot)
shot('02_hinten_34_deckel_offen', (0.0, 0.05, 0.4), (1.1, 1.4, 1.0), 2.6)
lid.rotation_euler.x = 0.0
shot('03_deckelkante_nah', (0.42, -0.3, 0.53), (0.5, -1.0, 0.45), 0.42, 60)
shot('04_beschlag_nut_bolzen', (0.12, -0.34, 0.25), (0.35, -1.0, 0.4), 0.62, 60)
shot('05_korpusecke_midpoly', (0.5, -0.3, 0.14), (0.9, -0.8, 0.45), 0.55, 60)

def save_png(arr, path):
    h, w = arr.shape[:2]
    im = bpy.data.images.new('VB_LookTmp', w, h, alpha=True)
    rgba = np.ones((h, w, 4), np.float32)
    rgba[..., :arr.shape[2]] = arr[..., :4]
    im.pixels.foreach_set(rgba.ravel())
    im.filepath_raw = path
    im.file_format = 'PNG'
    im.save()
    bpy.data.images.remove(im)

def crop(map_key, part, point, name):
    """A window of a quarter of the atlas around the UV of a world point (baked map of texture set main)."""
    a_ = G.asset.resolve('#Crate')
    iname = G.texset.image_name(a_, 'main', G.bakemaps.MAPS[map_key].image)
    px = img(iname)
    h, w = px.shape[:2]
    u, v = uv_at(bpy.data.objects[part + '_bake'], point)
    half = max(16, w // 8)
    cx, cy = min(max(int(u * w), half), w - half), min(max(int(v * h), half), h - half)
    save_png(px[cy - half:cy + half, cx - half:cx + half], os.path.join(@OUT@, name + '.png'))
    done.append(name + '.png')

crop('ao', 'Body', (0.0, -0.3, 0.30), '06_ao_unter_beschlag')
crop('curvature', 'Lid', (0.45, -0.3, 0.56), '07_curvature_deckelkante')
crop('curvature', 'Bracket', (0.0, -0.34, 0.25), '08_curvature_beschlag')
dens_, _med = G.qaview._density(G.asset.resolve('#Crate'))
save_png(np.asarray(dens_, np.float32), os.path.join(@OUT@, '09_uv_dichte.png'))
done.append('09_uv_dichte.png')
sheet_ = G.qaview.sheet('#Crate')
if sheet_.get('path'):
    shutil.copy(sheet_['path'], os.path.join(@OUT@, '10_pruefbogen.jpg'))
    done.append('10_pruefbogen.jpg')
tex_ = max(max(u_['res']) for u_ in G.checks.QaCtx(G.asset.resolve('#Crate')).uv.values())  # after fix='safe'
print('<<' + repr((done, dev_, sky_, tex_)) + '>>')
'''

QUESTIONS = {
    "01_vorne_34": "Gesamteindruck von vorn: Stimmen Proportionen, Holz/Stahl-Trennung und Kantenschärfe bei {res}?",
    "02_hinten_34_deckel_offen": "Deckel 60° offen: Sitzt er sauber am Scharnier, sind Innen- und Unterseite ohne "
                                 "Schattierungsfehler?",
    "03_deckelkante_nah": "Deckelkante (bevelbake, r 10 mm): Wirkt die Rundung echt? Siehst du gestauchte "
                          "Bevel-Streifen?",
    "04_beschlag_nut_bolzen": "Beschlag (highlow): Lesen sich Nut und Bolzen als echte Geometrie? Passt die AO unter "
                              "dem Beschlag und die Vertex-AO auf ihm?",
    "05_korpusecke_midpoly": "Korpusecke (midpoly smooth-all): Sind die Kanten weich genug, ohne Dellen oder "
                             "Verläufe auf den Flächen?",
    "06_ao_unter_beschlag": "AO-Map unter dem Beschlag: Ist die Verdunkelung plausibel, ohne Flecken oder Kanten?",
    "07_curvature_deckelkante": "Curvature an der Deckelkante: Konvexe Kanten hell, keine Treppen?",
    "08_curvature_beschlag": "Curvature am Beschlag: Ist die Nut (konkav) dunkel, also das Vorzeichen richtig?",
    "09_uv_dichte": "UV-Dichte (grün = Ziel, blau = zu grob, rot = zu fein): gleichmäßig genug?",
    "10_pruefbogen": "Prüfbogen: Ist er als Übersicht für eine Abnahme brauchbar, fehlt dir eine Kachel?",
}


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def run(c, code):
    r = c.call("exec", code=code, diff=False, max_out=1_000_000)
    if not r.get("ok"):
        raise SystemExit("Blender: " + r["text"][-2000:])
    return r["text"]


def until_done(c, call, rounds=200):
    """Call a vb step until it no longer waits for a job (each call holds Blender at most budget_s)."""
    for _ in range(rounds):
        t = run(c, AGAIN.replace("@CALL@", call))
        line = t.split("<<", 1)[1].rsplit(">>", 1)[0]
        if not any(b in line for b in BUSY):
            return line
        time.sleep(1.0)
    raise SystemExit(f"{call}: still waiting after {rounds} rounds")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--quick", action="store_true", help="128 px, 4 samples, 256 px textures, temporary folder")
    ap.add_argument("--out", help="output folder")
    args = ap.parse_args(argv)
    q = args.quick
    out = args.out or (tempfile.mkdtemp(prefix="vb_look3_") if q else
                       os.path.join(os.environ.get("LOCALAPPDATA", tempfile.gettempdir()), "vibeblend", "look",
                                    "etappe-3"))
    os.makedirs(out, exist_ok=True)
    size, samples, res = (128, 4, 256) if q else (1280, 64, 2048)
    port = free_port()
    proc = start_headless(port=port, wait=180)
    c = Client(port=port, timeout=3600.0)
    try:
        c.connect(timeout=10)
        t0 = time.time()
        print(run(c, BUILD.replace("@RES@", str(res)).replace("@TEXEL@", QUICK_TEXEL if q else "")).strip())
        lines = [until_done(c, f"vb.bake('#Crate', maps={MAPS!r}, budget_s=60)"), until_done(c, "vb.merge('#Crate')"),
                 until_done(c, "vb.qa('#Crate', fix='safe', budget_s=60)")]
        for line in lines:
            print(line.splitlines()[0])
        code = (RENDER.replace("@SAMPLES@", str(samples)).replace("@SIZE@", str(size)).replace("@HDRI@", str(not q))
                .replace("@OUT@", repr(out)))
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
    with open(os.path.join(out, "index.md"), "w", encoding="utf-8", newline="\n") as f:
        f.write(f"# Look-Abnahme 1 (Etappe 3)\n\nKiste: Korpus midpoly, Deckel bevelbake (r 10 mm), Beschlag highlow "
                f"(V-Nut-High, Bolzen). Texturen {tex} px (Start {res}), Cycles {samples} Samples ({dev}), Welt: {sky}, "
                f"Bauzeit {time.time() - t0:.0f} s.\n\n")
        f.write("Bake/Merge/QA: " + " | ".join(line.splitlines()[0] for line in lines) + "\n\n")
        for name in done:
            key = os.path.splitext(name)[0]
            f.write(f"## {key}\n\n![{key}]({name})\n\n**Frage:** {QUESTIONS[key].format(res=tex)}\n\n")
    print(f"{len(done)} images + index.md in {out}")
    return out


if __name__ == "__main__":
    main()
