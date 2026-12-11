"""Beauty renders of exported assets (spec 23: the finish shows beauty renders): each GLB in an empty scene, LOD0
only (LOD levels and collision hidden), Cycles with the studio HDRI (offline: grey), a ground plane, two views
(front 3/4 from above, back 3/4) side by side in one JPEG per asset. What is rendered is what the engine gets.

    python scripts/beauty.py export/godot/AmmoBox/AmmoBox.glb [...] --out DIR [--size 640] [--samples 48]

Runs in a headless Blender of its own; prints one line per image."""
import argparse
import os
import re
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from vibeblend.client import Client  # noqa: E402
from vibeblend.launcher import start_headless  # noqa: E402

HIDDEN = re.compile(r"(_LOD\d+$|_col(_\d+)?$|-col(only)?$|^UCX_)")  # LOD levels and collision of the export
VIEWS = ((0.9, -1.4, 0.85), (-1.1, 1.2, 0.55))  # front 3/4 from above (assets face -Y), back 3/4

CODE = r'''
import os, sys, importlib
import numpy as np
import bpy
from mathutils import Vector
P = sys.modules[vb.__name__.rpartition('.')[0]]
gpu_ = importlib.import_module(P.__name__ + '.gpu')
vb.clear()
sc = bpy.context.scene
before_ = set(bpy.data.objects)
bpy.ops.import_scene.gltf(filepath=@GLB@)
new_ = [o for o in bpy.data.objects if o not in before_]
objs_ = [o for o in new_ if o.type == 'MESH' and not __import__('re').search(@HIDDEN@, o.name)]
for o in new_:
    o.hide_render = o not in objs_ and o.type == 'MESH'
sc.render.engine = 'CYCLES'
dev_ = gpu_.use_gpu(sc)
sc.cycles.samples = @SAMPLES@
sc.cycles.use_denoising = True
sc.render.resolution_x, sc.render.resolution_y = @SIZE@, @SIZE@ * 3 // 4
sc.render.resolution_percentage = 100
sc.render.image_settings.file_format = 'PNG'
sc.render.film_transparent = False
world = bpy.data.worlds.new('VB_Beauty')
world.use_nodes = True
nt_ = world.node_tree
bg_ = nt_.nodes['Background']
sky_ = 'grey'
try:
    assets_ = importlib.import_module(P.__name__ + '.assets')
    aid_, path_ = assets_.hdri_file('studio_small_09', '1k')
    env_ = nt_.nodes.new('ShaderNodeTexEnvironment')
    env_.image = bpy.data.images.load(path_)
    nt_.links.new(env_.outputs['Color'], bg_.inputs['Color'])
    sky_ = aid_
except Exception as e_:
    bg_.inputs['Color'].default_value = (0.5, 0.5, 0.5, 1.0)
    sky_ = 'grey (' + type(e_).__name__ + ')'
sc.world = world
pts_ = [o.matrix_world @ Vector(c) for o in objs_ for c in o.bound_box]
lo_ = Vector([min(p[i] for p in pts_) for i in range(3)])
hi_ = Vector([max(p[i] for p in pts_) for i in range(3)])
c_ = (lo_ + hi_) / 2
r_ = max((hi_ - lo_).length / 2, 1e-3)
ground_ = vb.mesh('plane', 'VB_BeautyGround', size=r_ * 40, loc=(c_.x, c_.y, lo_.z),
                  mat=vb.mat('VB_BeautyGround', color=(0.18, 0.18, 0.18), rough=0.7))
cam_ = bpy.data.objects.new('VB_BeautyCam', bpy.data.cameras.new('VB_BeautyCam'))
sc.collection.objects.link(cam_)
sc.camera = cam_
cam_.data.lens = 50
shots_ = []
tmp_ = os.path.join(@OUT@, '_beauty_tmp.png')
for d_ in @VIEWS@:
    cam_.location = c_ + Vector(d_).normalized() * r_ * 10
    vb.frame_camera(cam_, objs_, margin=1.2)
    sc.render.filepath = tmp_
    bpy.ops.render.render(write_still=True)
    im_ = bpy.data.images.load(tmp_, check_existing=False)
    w_, h_ = im_.size
    px_ = np.empty(w_ * h_ * 4, np.float32)
    im_.pixels.foreach_get(px_)
    bpy.data.images.remove(im_)
    os.remove(tmp_)
    shots_.append(px_.reshape(h_, w_, 4))
sep_ = np.ones((shots_[0].shape[0], 6, 4), np.float32)
out_ = np.concatenate([shots_[0], sep_, shots_[1]], axis=1)
im_ = bpy.data.images.new('VB_BeautyOut', out_.shape[1], out_.shape[0], alpha=False)
im_.pixels.foreach_set(np.ascontiguousarray(out_).ravel())
im_.filepath_raw = @JPG@
im_.file_format = 'JPEG'
im_.save(quality=88)
bpy.data.images.remove(im_)
tris_ = 0
for o in objs_:
    o.data.calc_loop_triangles()
    tris_ += len(o.data.loop_triangles)
print('<<' + repr((len(objs_), tris_, dev_, sky_)) + '>>')
'''


def render_one(c, glb, out, size, samples):
    name = os.path.splitext(os.path.basename(glb))[0]
    jpg = os.path.join(out, f"beauty_{name}.jpg")
    code = (CODE.replace("@GLB@", repr(os.path.abspath(glb))).replace("@HIDDEN@", repr(HIDDEN.pattern))
            .replace("@SAMPLES@", str(samples)).replace("@SIZE@", str(size)).replace("@OUT@", repr(out))
            .replace("@VIEWS@", repr(VIEWS)).replace("@JPG@", repr(jpg)))
    r = c.call("exec", code=code, diff=False, max_out=100_000)
    if not r.get("ok"):
        raise SystemExit(f"{name}: render failed: " + r["text"][-2000:])
    meshes, tris, dev, sky = eval(r["text"].split("<<", 1)[1].rsplit(">>", 1)[0])  # noqa: S307 (own output)
    return jpg, f"beauty {name}: {meshes} meshes, {tris} tris, Cycles {samples} samples ({dev}), {sky} -> {jpg}"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("glb", nargs="+", help="exported .glb files")
    ap.add_argument("--out", help="folder for the JPEGs (default: a temporary folder)")
    ap.add_argument("--size", type=int, default=640, help="width of one view in px")
    ap.add_argument("--samples", type=int, default=48)
    args = ap.parse_args(argv)
    out = os.path.abspath(args.out or tempfile.mkdtemp(prefix="vb_beauty_"))
    os.makedirs(out, exist_ok=True)
    port = _free_port()
    proc = start_headless(port=port, wait=180)
    c = Client(port=port)
    c.connect(timeout=10)
    files = []
    try:
        for g in args.glb:
            jpg, line = render_one(c, g, out, args.size, args.samples)
            files.append(jpg)
            print(line, flush=True)
    finally:
        try:
            c.call("quit")
        except Exception:  # noqa: BLE001
            pass
        c.close()
        try:
            proc.wait(timeout=30)
        except Exception:  # noqa: BLE001
            proc.kill()
    return files


def _free_port():
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


if __name__ == "__main__":
    main()
    sys.exit(0)
