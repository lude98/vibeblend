"""Bake worker: one persistent background process per session that runs queued jobs one after another.

Started by worker.ensure() as  blender -b --factory-startup --python worker_main.py -- --queue DIR --idle S
--watch-stdin  (with pip-bpy:  python worker_main.py --queue DIR ...). A job is a directory DIR/<id>/ with
job.json (kind, payload, input), optional input.blend, status.json (written by the worker: heartbeat every
HEARTBEAT_S and after every unit) and out/ (complete files only). A 'cancel' file stops the job after the running
unit. The worker exits after S seconds without work, or at once when the controlling process goes away (stdin
closes), a running job included.

The controller (worker.py) imports this module only for read_json / write_json / file_hash."""
import hashlib
import importlib.util
import json
import os
import sys
import threading
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
HEARTBEAT_S = 0.4
KINDS = {}
NO_GPU = {"sleep", "reimport", "texture"}


def write_json(path, data):
    """Atomic write; retries while a reader holds the target open (Windows)."""
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f)
    for _ in range(100):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(0.01)
    os.replace(tmp, path)


def read_json(path, default=None):
    for _ in range(100):
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            return default
        except (PermissionError, ValueError):
            time.sleep(0.01)
    return default


def file_hash(path):
    h = hashlib.blake2b(digest_size=16)
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_module(path, name):
    """Load a sibling module by file path (no package import: the worker has no add-on registered)."""
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def kind(name):
    def deco(fn):
        KINDS[name] = fn
        return fn
    return deco


class Job:
    """What a job kind sees: payload, out dir, progress reporting, cancel check."""

    def __init__(self, d, spec):
        self.dir, self.spec = d, spec
        self.id, self.kind, self.payload = spec["id"], spec["kind"], spec.get("payload") or {}
        self.out = os.path.join(d, "out")
        os.makedirs(self.out, exist_ok=True)
        now = time.time()
        self.status = {"state": "running", "unit": "", "done": 0, "total": 0, "outputs": {}, "error": None,
                       "pid": os.getpid(), "started": now, "heartbeat": now, "last_progress": now}
        self._lock = threading.Lock()

    def cancelled(self):
        return os.path.exists(os.path.join(self.dir, "cancel"))

    def write(self):
        with self._lock:
            self.status["heartbeat"] = time.time()
            write_json(os.path.join(self.dir, "status.json"), self.status)

    def total(self, n):
        self.status["total"] = int(n)
        self.write()

    def unit(self, name):
        self.status["unit"] = name
        self.write()

    def output(self, name, path):
        """Register a complete file in out/ (write it under a temporary name and rename it first)."""
        self.status["outputs"][name] = {"file": os.path.relpath(path, self.out).replace(os.sep, "/"),
                                        "hash": file_hash(path)}

    def unit_done(self):
        self.status["done"] += 1
        self.status["last_progress"] = time.time()
        self.write()


@kind("sleep")
def _sleep(job):
    """Test job: sleeps payload['s'] seconds in payload['units'] units, one small output file per unit."""
    n = int(job.payload.get("units", 4))
    s = float(job.payload.get("s", 1.0))
    job.total(n)
    for i in range(n):
        if job.cancelled():
            return
        job.unit(f"sleep {i + 1}/{n}")
        time.sleep(s / n)
        p = os.path.join(job.out, f"unit_{i}.txt")
        with open(p + ".part", "w") as f:
            f.write(str(i))
        os.replace(p + ".part", p)
        job.output(f"unit_{i}", p)
        job.unit_done()


def _next_job(queue):
    found = []
    for name in os.listdir(queue):
        d = os.path.join(queue, name)
        spec = read_json(os.path.join(d, "job.json"))
        if not spec or spec.get("state") != "queued":
            continue
        if os.path.exists(os.path.join(d, "cancel")):
            spec["state"] = "cancelled"
            write_json(os.path.join(d, "job.json"), spec)
            write_json(os.path.join(d, "status.json"), {"state": "cancelled", "done": 0, "total": 0, "outputs": {}})
            continue
        found.append((spec.get("created", 0), d, spec))
    return min(found, key=lambda t: t[0])[1:] if found else None


_GPU = {"done": False}


def _gpu_once():
    if _GPU["done"]:
        return _GPU.get("mod")
    _GPU["done"] = True
    try:
        mod = load_module(os.path.join(os.path.dirname(HERE), "gpu.py"), "vb_worker_gpu")
        mod.setup()
        _GPU["mod"] = mod
    except Exception:  # noqa: BLE001 - CPU fallback, the job decides
        traceback.print_exc()
    return _GPU.get("mod")


def _clean():
    """Clean slate: one empty scene, no objects or data (no open_mainfile: the preferences, e.g. GPU, stay)."""
    import bpy
    sc = bpy.data.scenes[0]
    for s in list(bpy.data.scenes)[1:]:
        bpy.data.scenes.remove(s)
    junk = [*bpy.data.objects, *bpy.data.meshes, *bpy.data.materials, *bpy.data.images, *bpy.data.collections,
            *bpy.data.node_groups, *bpy.data.cameras, *bpy.data.lights, *bpy.data.worlds,
            *bpy.data.armatures, *bpy.data.actions]   # an importer's skeletons and clips: nothing of them outlives a file
    if junk:
        bpy.data.batch_remove(junk)
    return sc


def _import(f):
    import bpy
    if f.lower().endswith(".fbx"):
        bpy.ops.import_scene.fbx(filepath=f)
    else:
        bpy.ops.import_scene.gltf(filepath=f)


def _unit(m):
    """A matrix as a flat row-major list of 16 floats in metres: rotation columns normalized (an importer's unit
    scale is part of the object, not of the bone), 5 places."""
    c = [m.col[j].to_3d().normalized() for j in range(3)]
    return [round(float(x), 5) + 0.0 for x in (
        c[0][0], c[1][0], c[2][0], m[0][3], c[0][1], c[1][1], c[2][1], m[1][3],
        c[0][2], c[1][2], c[2][2], m[2][3], 0.0, 0.0, 0.0, 1.0)]


def _read_rig(paths, fps, clips=None, names=None):
    """What the importers make of a skeletal export, in the shape skelcheck.compare reads (armature space as the file
    puts it): per bone its parent and global rest matrix; per clip its length and, at the times of clips[<clip>]
    (sample keys of the clip named like it), the motion pose * rest^-1 of every bone. An FBX set is the SK_ file
    first, then AS_ files played on their own armature (each is renamed to names[<AS_ path>]: an FBX
    take is named after the scene); a GLB brings its clips along."""
    import bpy
    compat = load_module(os.path.join(os.path.dirname(HERE), "compat.py"), "vb_worker_compat")
    skelcheck = load_module(os.path.join(HERE, "skelcheck.py"), "vb_worker_skelcheck")
    sc = bpy.context.scene
    keep = (sc.render.fps, sc.render.fps_base, sc.frame_current)
    clips = clips or {}
    try:
        sc.render.fps, sc.render.fps_base = int(round(fps)), 1.0
        _clean()
        _import(paths[0])
        arm = next((o for o in bpy.context.scene.objects if o.type == "ARMATURE"), None)
        if arm is None:
            return {"bones": {}, "clips": {}}
        posed = [(a, arm) for a in bpy.data.actions]   # (clip, the armature that plays it)
        for f in paths[1:]:
            before, objs = set(bpy.data.actions), set(bpy.data.objects)
            _import(f)
            arm2 = next((o for o in bpy.data.objects if o not in objs and o.type == "ARMATURE"), None)
            new = [a for a in bpy.data.actions if a not in before][:1]
            for a in new:
                a.name = (names or {}).get(f, a.name)   # an FBX take is named after the scene
                posed.append((a, arm2))
        for a, _o in posed:
            a.use_fake_user = True
        # An AS_ file's bones are bound at the pose of its first frame (the FBX nodes carry the exported pose), so its
        # action is relative to that. Its own armature plays it; the absolute pose is read there and set against the
        # SK_ rest, which is the true bind pose.
        for _a, o in posed:
            o.data.pose_position = "POSE"
        arm.data.pose_position = "POSE"
        mw = arm.matrix_world
        got = {"bones": {}, "clips": {}}
        for b in arm.data.bones:
            got["bones"][b.name] = {"parent": b.parent.name if b.parent else None, "rest": _unit(mw @ b.matrix_local)}
        for a, o in posed:
            name = skelcheck.match_clip(a.name, list(clips))
            if name is None:   # not one of the exported clips: left out, so a clip nothing matched is reported missing
                continue
            start, end = a.frame_range
            rec = {"length": round((end - start) / float(fps), 5), "loop": None, "samples": {}}
            got["clips"][a.name] = rec
            compat.assign_action(o, a)
            for key in clips[name]:
                f = skelcheck.frame_of(key, start, fps)
                sc.frame_set(int(f // 1), subframe=f - f // 1)
                bpy.context.view_layer.update()
                rec["samples"][key] = {pb.name: skelcheck.motion(_unit(o.matrix_world @ pb.matrix),
                                                                  got["bones"][pb.name]["rest"])
                                       for pb in o.pose.bones if pb.name in got["bones"]}
        return got
    finally:
        sc.render.fps, sc.render.fps_base = keep[0], keep[1]
        sc.frame_set(keep[2])


@kind("reimport")
def _reimport(job):
    """Import each exported file into a fresh scene and report what an importer sees: per object name, type,
    parent, dimensions, triangles, material slots and UV channels (report.json). With payload['rig'] ({files, fps,
    clips}) the skeleton read by _read_rig follows under the key 'rig'."""
    import bpy
    files = job.payload["files"]
    rig = job.payload.get("rig")
    job.total(len(files) + (1 if rig else 0))
    report = {}
    for f in files:
        if job.cancelled():
            return
        job.unit(f"reimport {os.path.basename(f)}")
        _clean()
        _import(f)
        for o in bpy.context.scene.objects:  # a skinned mesh is measured as bound, not at the clip's first frame
            if o.type == "ARMATURE":
                o.data.pose_position = "REST"
        bpy.context.view_layer.update()
        objs = []
        for o in bpy.context.scene.objects:
            e = {"name": o.name, "type": o.type, "parent": o.parent.name if o.parent else None,
                 "loc": [round(v, 6) for v in o.matrix_world.translation]}
            if o.type == "MESH":
                import numpy as np
                me = o.data
                co = np.empty(len(me.vertices) * 3, dtype=np.float64)
                me.vertices.foreach_get("co", co)
                mw = np.array(o.matrix_world, dtype=np.float64)
                w = co.reshape(-1, 3) @ mw[:3, :3].T + mw[:3, 3]
                e.update(dims=[round(v, 6) for v in o.dimensions], slots=len(o.material_slots),
                         tris=sum(len(p.vertices) - 2 for p in me.polygons), uvs=len(me.uv_layers),
                         bbox=[[round(float(v), 6) for v in w.min(0)], [round(float(v), 6) for v in w.max(0)]]
                         if len(w) else None)
            objs.append(e)
        report[os.path.basename(f)] = objs
        job.unit_done()
    if rig:
        job.unit("reimport skeleton")
        report["rig"] = _read_rig(rig["files"], rig["fps"], rig.get("clips"), rig.get("names"))
        job.unit_done()
    path = os.path.join(job.out, "report.json")
    write_json(path, report)
    job.output("report", path)


def _load_input(path):
    """Clean slate, then append every object of the job's input file (meshes and materials come along), their
    geometry-nodes instances realized (realize.py). Returns {name: object}. No open_mainfile: the input has no
    scene, and the preferences (GPU) stay."""
    import bpy
    sc = _clean()
    with bpy.data.libraries.load(path, link=False) as (src, dst):
        dst.objects = list(src.objects)
    sc.world = bpy.data.worlds.new("vb_worker")
    objs = [o for o in dst.objects if o is not None]
    _place(objs)
    # geometry-nodes instances (an authored high's bolts) are baked and measured as mesh: the worker's own copies
    load_module(os.path.join(HERE, "realize.py"), "vb_worker_realize").add_all(objs, sc)
    return {o.name: o for o in objs}


def _world(o):
    """o's world matrix from its own transform and its parents'. An appended object has no evaluated matrix_world:
    since Blender 4.1 that lives at runtime only, and nothing evaluates the input's objects before a job reads them
    (the texture job did: its patterns, heights and grips were in each part's local frame)."""
    m = o.matrix_basis.copy()
    if o.parent is not None:
        m = _world(o.parent) @ o.matrix_parent_inverse @ m
    return m


def _place(objs):
    """Every object at its world placement as sent, without parents (a parent outside the input moves nothing)."""
    w = {o.name: _world(o) for o in objs}
    for o in objs:
        o.parent = None
        o.matrix_world = w[o.name]  # sets the runtime matrix too, not only location, rotation and scale


@kind("maps")
def _maps(job):
    """Bake units (bakemaps/bakers): per unit and UDIM tile a buffer and its UV coverage mask at the target
    resolution, written to out/ as <safe key>.t<tile>.img / .mask (/ .hit for pair normals; 16-bit / 8-bit PNG)."""
    import bpy
    import numpy as np
    raster = load_module(os.path.join(HERE, "raster.py"), "vb_worker_raster")
    bakers = load_module(os.path.join(HERE, "bakers.py"), "vb_worker_bakers")
    units = job.payload["units"]
    job.total(len(units))
    sc = bpy.context.scene
    sc.render.engine = "CYCLES"
    gpu = _GPU.get("mod")
    device = gpu.use_gpu(sc, True) if gpu else "CPU"
    backend = getattr(gpu, "BACKEND", None) or "CPU"
    tmp = os.path.join(job.out, "tmp")
    os.makedirs(tmp, exist_ok=True)
    t0 = time.time()  # the objects are at their world placement, without parents (_load_input)
    for u in units:
        if job.cancelled():
            return
        job.unit(u["key"])
        files = []
        for k, img, mask, hit in bakers.bake_unit(job, u, raster):
            files += [(f".t{k}.img", img, 16), (f".t{k}.mask", mask.astype(np.float32), 8)]
            if hit is not None:
                files.append((f".t{k}.hit", hit, 8))
        for suffix, arr, bits in files:
            name = u["safe"] + suffix
            part = raster.save(os.path.join(tmp, name + ".png"), arr, bits=bits)
            final = os.path.join(job.out, name + ".png")
            os.replace(part, final)
            job.output(name, final)
        job.unit_done()
    job.status["info"] = {"device": device, "backend": backend if device == "GPU" else "CPU",
                          "seconds": round(time.time() - t0, 2)}


@kind("texture")
def _texture(job):
    """Texture sets (steps/texture.py, texgen): per set the bake meshes rasterized in UV space with world positions,
    corner normals, preset index per face (slot -> preset, -1 keeps the baked values) and piece index (connected
    parts: grain frames); the layers on the baked AO, curvature and normal; edge padding by the set's margin. Writes
    out/<set>.BaseColor (sRGB), .Normal (16-bit), .Roughness, .Metallic; .Emissive (sRGB, the colour over the set's
    strength) where something glows; .Height (16-bit, 0.5 = the low's surface, 0 and 1 = -/+ the set's height_m) with
    payload height; .Opacity (linear, 1 = opaque) where the set's alpha_mode is not 'opaque'. With UDIM ('tiles' > 1) every map once per tile: <set>.<map>.<1001 + k>, the
    islands of tile k moved to 0..1 (the scales stay the set's). info: per set 'emission' (strength), 'height_m' and 'tiles'."""
    import numpy as np
    raster = load_module(os.path.join(HERE, "raster.py"), "vb_worker_raster")
    texgen = load_module(os.path.join(HERE, "texgen.py"), "vb_worker_texgen")
    p = job.payload
    presets, consts = p["presets"], p["constants"]
    job.total(len(p["sets"]))
    t0 = time.time()
    missing = set()
    res = None
    scales, tiles = {}, {}
    bases = {}  # preset index -> its base texture at full resolution (linear colour)
    for i, t in (p.get("textures") or {}).items():
        if t.get("id") == "projected":  # the baked colour of the selected texels (texgen.generate)
            bases[int(i)] = {"projected": True, "rough": bool(t.get("rough")), "metal": bool(t.get("metal"))}
            continue
        b = {"size": t["size"], "px_per_m": float(t["px_per_m"])}
        for role, path in t["files"].items():
            a = raster.load(path)
            if role == "color":
                c = a[..., :3]
                b[role] = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4).astype(np.float32)
            else:
                b[role] = a[..., 0].astype(np.float32)
        bases[int(i)] = b
    span = float(p.get("height_span") or 0.5)
    for s in p["sets"]:
        if job.cancelled():
            return
        job.unit(f"texture {s['texset']}")
        w, h = s["res"]
        uvs, Ps, Ns, mats, falls, labels = [], [], [], [], [], []
        off = 0
        for ob in s["objects"]:
            o = job.objects[ob["name"]]
            me = o.data
            me.calc_loop_triangles()
            n = len(me.loop_triangles)
            loops = np.empty(n * 3, dtype=np.int32)
            me.loop_triangles.foreach_get("loops", loops)
            mi = np.empty(n, dtype=np.int32)
            me.loop_triangles.foreach_get("material_index", mi)
            uv = np.empty(len(me.loops) * 2, dtype=np.float32)
            me.uv_layers["UVMap"].data.foreach_get("uv", uv)
            vi = np.empty(len(me.loops), dtype=np.int32)
            me.loops.foreach_get("vertex_index", vi)
            co = np.empty(len(me.vertices) * 3, dtype=np.float64)
            me.vertices.foreach_get("co", co)
            cn = np.empty(len(me.loops) * 3, dtype=np.float64)
            me.corner_normals.foreach_get("vector", cn)
            mw = np.array(o.matrix_world, dtype=np.float64)
            rot = mw[:3, :3]
            v3 = vi[loops].reshape(n, 3)
            Ps.append((co.reshape(-1, 3)[v3] @ rot.T + mw[:3, 3]))
            Ns.append(cn.reshape(-1, 3)[loops].reshape(n, 3, 3) @ rot.T)
            uvs.append(uv.reshape(-1, 2)[loops].reshape(n, 3, 2))
            slot = np.clip(mi, 0, len(ob["slots"]) - 1)
            mats.append(np.asarray(ob["slots"], dtype=np.int64)[slot])
            falls.append(np.asarray(ob["fallback"], dtype=np.int64)[slot])
            lab = texgen.components(v3)
            labels.append(lab + off)
            off += int(lab.max()) + 1 if n else 0
        uv = np.concatenate(uvs).astype(np.float64) if uvs else np.zeros((0, 3, 2))
        P_all, N_all = np.concatenate(Ps), np.concatenate(Ns)
        label_all = np.concatenate(labels)
        mat_all, fall_all = np.concatenate(mats), np.concatenate(falls)
        parts = texgen.frames(P_all, label_all)  # over every tile: a piece keeps its grain frame
        ntiles = int(s.get("tiles") or 1)
        tiles[s["texset"]] = ntiles
        tile_of = np.floor(uv[:, :, 0].mean(axis=1)) if len(uv) else np.zeros(0)  # unwrap keeps islands in a tile
        tex = {}
        for i, b in bases.items():  # down to at most twice the set's texel density (no aliasing)
            if b.get("projected"):
                tex[i] = b
                continue
            f = 1
            while b["px_per_m"] / (2 * f) >= 2.0 * float(s["density"]):
                f *= 2
            tex[i] = {k: (texgen.mip(v, f) if k in ("color", "rough", "metal", "disp") else v) for k, v in b.items()}

        def write(name, k, arr, bits, srgb, fill, mask, grown):
            img = raster.dilate(arr, mask, s["margin"])
            fl = np.broadcast_to(fill, arr.shape)
            img = np.where(grown[..., None] if arr.ndim == 3 else grown, img, fl)
            if name == "Normal":
                v = img * 2.0 - 1.0
                img = v / np.maximum(np.linalg.norm(v, axis=-1, keepdims=True), 1e-9) * 0.5 + 0.5
            oname = f"{s['texset']}.{name}" + (f".{1001 + k}" if ntiles > 1 else "")
            final = os.path.join(job.out, oname + ".png")
            os.replace(raster.save(os.path.join(job.out, "tmp", oname + ".png"), img, bits=bits, srgb=srgb), final)
            job.output(oname, final)

        held = []  # per tile what needs the set's scale first: (k, mask, grown, emissive or None, height or None)
        for k in range(ntiles):
            if job.cancelled():
                return
            idx = np.nonzero(tile_of == k)[0]
            uvk = uv[idx] - np.array([float(k), 0.0])
            tri, bary = texgen.rasterize(uvk, w, h)
            P, N, label = P_all[idx], N_all[idx], label_all[idx]
            mat, fall = mat_all[idx], fall_all[idx]
            if "uv_noise" in p.get("faults", ()) and len(P):  # test fault: patterns in UV space (break at seams)
                # twice the set's size: coarse enough that the pattern still runs on within one side of a seam
                # over the check's distance (Blender 5.2: within 0.74-0.88, across 0.04-0.06); at four times it was
                # so fine that the body's sides lost it too (within 0.30) and its break went unseen
                size = 2.0 * float(np.ptp(P.reshape(-1, 3), axis=0).max())
                P = np.concatenate([uvk * size, np.zeros(uvk.shape[:2] + (1,))], -1)
            maps = {}
            for m, path in s["maps"].items():
                a = raster.load(path[k] if isinstance(path, list) else path)
                if a.shape[:2] != (h, w):
                    ys, xs = np.arange(h) * a.shape[0] // h, np.arange(w) * a.shape[1] // w
                    a = a[ys][:, xs]
                if m == "basecolor":
                    c = a[..., :3]
                    maps[m] = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4).astype(np.float32)
                elif m == "normal":
                    maps[m] = a[..., :3]
                elif m == "height":  # metres: the bake's encoding (bakemaps.HEIGHT_SPAN_M)
                    maps[m] = (a[..., 0] - 0.5) * span
                else:
                    maps[m] = a[..., 0]
            fpx = texgen.gather(tri, fall, 0)
            ctab = np.array([c["color"] for c in consts], dtype=np.float32).reshape(-1, 3)
            for m, val in (("basecolor", ctab), ("roughness", np.array([c["roughness"] for c in consts], np.float32)),
                           ("metallic", np.array([c["metallic"] for c in consts], np.float32))):
                if m not in maps:  # not baked: the slot material's values
                    maps[m] = val[fpx]
            etab = np.array([c.get("emission", (0.0, 0.0, 0.0)) for c in consts], dtype=np.float32).reshape(-1, 3)
            if etab.max() > 0.0:
                maps["emission"] = etab[fpx]
            out = texgen.generate(tri, bary, {"P": P, "N": N}, {"mat": mat, "part": label}, maps, presets, parts,
                                  s["density"], tex)
            missing |= set(out["missing"])
            mask = out["mask"]
            grown = raster.dilate(mask.astype(np.float32), mask, s["margin"]) > 0.5
            for name, arr, bits, srgb, fill in (
                    ("BaseColor", out["basecolor"], 8, True, maps["basecolor"]),
                    ("Normal", out["normal"], 16, False, np.float32([0.5, 0.5, 1.0])),
                    ("Roughness", out["roughness"], 8, False, maps["roughness"]),
                    ("Metallic", out["metallic"], 8, False, maps["metallic"])):
                write(name, k, arr, bits, srgb, fill, mask, grown)
            if s.get("alpha_mode", "opaque") != "opaque":
                write("Opacity", k, out["opacity"], 8, False, np.float32(1.0), mask, grown)
            e = out["emissive"]
            held.append((k, mask, grown, e if mask.any() and float(e[mask].max()) > 1e-4 else None,
                         out["height"] if p.get("height") else None))
        sc = scales.setdefault(s["texset"], {})
        glow = max([float(e[m_].max()) for _k, m_, _g, e, _h in held if e is not None] or [0.0])
        if glow > 1e-4:  # an 8-bit colour over the strength (glTF: emissive texture times emissive_strength)
            sc["emission"] = round(max(1.0, glow), 4)
            for k, m_, g_, e, _h in held:
                write("Emissive", k, (e if e is not None else np.zeros((h, w, 3), np.float32)) / sc["emission"], 8,
                      True, np.float32([0.0, 0.0, 0.0]), m_, g_)
        if p.get("height"):
            top = max([float(np.abs(hm[m_]).max()) for _k, m_, _g, _e, hm in held if m_.any()] or [0.0])
            sc["height_m"] = float(f"{max(top, 1e-6):.3g}")
            for k, m_, g_, _e, hm in held:
                write("Height", k, np.clip(0.5 + hm / (2.0 * sc["height_m"]), 0.0, 1.0), 16, False, np.float32(0.5),
                      m_, g_)
        res = [w, h]
        job.unit_done()
    job.status["info"] = {"seconds": round(time.time() - t0, 1), "missing": sorted(missing), "res": res,
                          "scales": scales, "tiles": tiles}


def _emission_mat(name, build):
    """Material whose surface is an emission; build(nt, emission_color_socket) wires the colour."""
    import bpy
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    e = nt.nodes.new("ShaderNodeEmission")
    nt.links.new(e.outputs[0], out.inputs["Surface"])
    build(nt, e.inputs["Color"])
    return m


def _as_colour(nt, vec_out, sock):
    """A world normal (-1..1) to a colour (0..1)."""
    mul = nt.nodes.new("ShaderNodeVectorMath")
    mul.operation = "MULTIPLY_ADD"
    mul.inputs[1].default_value = (0.5, 0.5, 0.5)
    mul.inputs[2].default_value = (0.5, 0.5, 0.5)
    nt.links.new(vec_out, mul.inputs[0])
    nt.links.new(mul.outputs[0], sock)


def _world_tree(objs):
    """One BVH tree in world space over the evaluated meshes of objs (the highs of a part)."""
    import bpy
    import numpy as np
    from mathutils.bvhtree import BVHTree
    dg = bpy.context.evaluated_depsgraph_get()
    vs, fs = [], []
    for o in objs:
        oe = o.evaluated_get(dg)
        me = oe.to_mesh()
        try:
            co = np.empty(len(me.vertices) * 3, dtype=np.float64)
            me.vertices.foreach_get("co", co)
            mw = np.array(o.matrix_world, dtype=np.float64)
            co = co.reshape(-1, 3) @ mw[:3, :3].T + mw[:3, 3]
            me.calc_loop_triangles()
            tri = np.empty(len(me.loop_triangles) * 3, dtype=np.int64)
            me.loop_triangles.foreach_get("vertices", tri)
            fs += (tri.reshape(-1, 3) + len(vs)).tolist()
            vs += co.tolist()
        finally:
            oe.to_mesh_clear()
    return BVHTree.FromPolygons(vs, fs, all_triangles=True)


def _parallax(bc, shots, trees, lo, span, forward, px_per_m):
    """Per pixel the parallax (px, bakecompare.shift_px) of the highlow parts in trees ({part index: (tree of its
    highs, extrusion)}): each pixel's bake ray again, from the low point (shot 'pos') out along its shading normal
    (shot 'nrm') by the extrusion and back through the highs for twice that; 0 elsewhere."""
    import numpy as np
    ids_, pos, nrm = shots["id"], shots["pos"], shots["nrm"]
    out = np.zeros(ids_.shape[:2], dtype=np.float64)
    part = np.rint(ids_[..., 0]).astype(np.int64) - 1
    ok = (ids_[..., 3] > 0.999) & (pos[..., 3] > 0.999) & (nrm[..., 3] > 0.999)
    ok &= ids_[..., 2] - 1.0 >= bc.FACING_MIN
    P = np.asarray(lo, dtype=np.float64) + pos[..., :3].astype(np.float64) * span
    N = nrm[..., :3].astype(np.float64) * 2.0 - 1.0
    N /= np.maximum(np.linalg.norm(N, axis=-1, keepdims=True), 1e-9)
    for idx, (tree, ext) in trees.items():
        ys, xs = np.nonzero(ok & (part == idx))
        if not len(ys):
            continue
        p_, n_ = P[ys, xs], N[ys, xs]
        hit = np.full(p_.shape, np.nan)
        for j, (o, d) in enumerate(zip((p_ + n_ * ext).tolist(), (-n_).tolist())):
            h = tree.ray_cast(o, d, 2.0 * ext)
            if h[0] is not None:
                hit[j] = h[0]
        out[ys, xs] = bc.shift_px(p_, hit, forward, px_per_m)
    return out


@kind("bakecmp")
def _bakecmp(job):
    """Bake comparison renders (bakecompare): per view an emission render of the lows with their baked normal maps
    (world normals), of the reference (highs for highlow, the bevel shader for bevelbake, the low elsewhere) and of
    the ids (part + 1, island + 1, 1 + facing) and of the reference's part (part + 1); out/<view>.npz holds
    bakecompare.frame of the four. With highlow parts whose extrusion is known (no cage object) two more renders give
    the lows' positions and shading normals, from which _parallax casts every pixel's bake ray again. UDIM: the
    normal map's tiles (a list in payload maps) become one tiled image."""
    import shutil

    import bpy
    import numpy as np
    from mathutils import Matrix, Vector
    bc = load_module(os.path.join(HERE, "bakecompare.py"), "vb_worker_bakecompare")
    p = job.payload
    if "fail" in p.get("faults", ()):  # test fault: a crashing comparison
        raise RuntimeError("test fault: fail")
    sc = bpy.context.scene
    sc.render.engine = "CYCLES"
    gpu = _GPU.get("mod")
    if gpu:
        gpu.use_gpu(sc, True)
    sc.cycles.use_denoising = False
    sc.cycles.seed = 0
    sc.render.resolution_x = sc.render.resolution_y = int(p["res"])
    sc.render.resolution_percentage = 100
    sc.render.film_transparent = True
    sc.render.image_settings.file_format = "OPEN_EXR"
    sc.render.image_settings.color_depth = "32"
    sc.view_settings.view_transform = "Standard"
    coll = sc.collection
    for o in job.objects.values():
        if o.name not in coll.objects:
            coll.objects.link(o)
        o.hide_render = True
    images = {}
    for t, path in p["maps"].items():
        tiles = path if isinstance(path, list) else [path]  # UDIM: the tiles' files, 1001 first
        d = os.path.join(job.out, "tiles", t)
        os.makedirs(d, exist_ok=True)
        for k, src in enumerate(tiles):
            if len(tiles) > 1 and "flip_green" not in p.get("faults", ()):
                shutil.copyfile(src, os.path.join(d, f"normal.{1001 + k}.png"))  # as baked (16 bit)
                continue
            img = bpy.data.images.load(src)
            img.colorspace_settings.name = "Non-Color"
            if "flip_green" in p.get("faults", ()):  # test fault: the other green convention
                px = np.empty(len(img.pixels), dtype=np.float32)
                img.pixels.foreach_get(px)
                px = px.reshape(-1, 4)
                px[:, 1] = 1.0 - px[:, 1]
                img.pixels.foreach_set(px.ravel())
                # written and read back: Cycles of Blender 4.2 renders the file, not the edited pixels
                out = os.path.join(d, f"normal.{1001 + k}.png")
                img.filepath_raw, img.file_format = out, "PNG"
                img.save()
                bpy.data.images.remove(img)
                img = bpy.data.images.load(out)
                img.colorspace_settings.name = "Non-Color"
            if len(tiles) == 1:
                images[t] = img
                break
            img.filepath_raw, img.file_format = os.path.join(d, f"normal.{1001 + k}.png"), "PNG"
            img.save()  # Blender reads a tiled image's tiles from one folder by name
            bpy.data.images.remove(img)
        else:
            images[t] = _load_image(os.path.join(d, "normal.<UDIM>.png"))
            images[t].colorspace_settings.name = "Non-Color"

    def geo_normal(nt, sock):
        g = nt.nodes.new("ShaderNodeNewGeometry")
        _as_colour(nt, g.outputs["Normal"], sock)

    def mapped(img):
        def build(nt, sock):
            tx = nt.nodes.new("ShaderNodeTexImage")
            tx.image = img
            nm = nt.nodes.new("ShaderNodeNormalMap")
            nm.space = "TANGENT"
            nm.uv_map = "UVMap"
            nt.links.new(tx.outputs["Color"], nm.inputs["Color"])
            _as_colour(nt, nm.outputs["Normal"], sock)
        return build

    def bevel(radius):
        def build(nt, sock):
            bv = nt.nodes.new("ShaderNodeBevel")
            bv.samples = 16
            bv.inputs["Radius"].default_value = float(radius)
            _as_colour(nt, bv.outputs["Normal"], sock)
        return build

    def ident(index):
        def build(nt, sock):
            at = nt.nodes.new("ShaderNodeAttribute")
            at.attribute_type = "GEOMETRY"
            at.attribute_name = "vb_isl"
            g = nt.nodes.new("ShaderNodeNewGeometry")
            dot = nt.nodes.new("ShaderNodeVectorMath")
            dot.operation = "DOT_PRODUCT"
            nt.links.new(g.outputs["True Normal"], dot.inputs[0])
            nt.links.new(g.outputs["Incoming"], dot.inputs[1])
            add_i = nt.nodes.new("ShaderNodeMath")
            add_i.inputs[1].default_value = 1.0
            nt.links.new(at.outputs["Fac"], add_i.inputs[0])
            add_f = nt.nodes.new("ShaderNodeMath")
            add_f.inputs[1].default_value = 1.0
            nt.links.new(dot.outputs["Value"], add_f.inputs[0])
            cx = nt.nodes.new("ShaderNodeCombineXYZ")
            cx.inputs["X"].default_value = float(index + 1)
            nt.links.new(add_i.outputs[0], cx.inputs["Y"])
            nt.links.new(add_f.outputs[0], cx.inputs["Z"])
            nt.links.new(cx.outputs[0], sock)
        return build

    def constant(value):
        def build(nt, sock):
            sock.default_value = (float(value), 0.0, 0.0, 1.0)
        return build

    def position(lo, span):
        def build(nt, sock):
            g = nt.nodes.new("ShaderNodeNewGeometry")
            sub = nt.nodes.new("ShaderNodeVectorMath")
            sub.operation = "SUBTRACT"
            sub.inputs[1].default_value = lo
            mul = nt.nodes.new("ShaderNodeVectorMath")
            mul.operation = "MULTIPLY"
            mul.inputs[1].default_value = (1.0 / span,) * 3
            nt.links.new(g.outputs["Position"], sub.inputs[0])
            nt.links.new(sub.outputs["Vector"], mul.inputs[0])
            nt.links.new(mul.outputs["Vector"], sock)
        return build

    geo = _emission_mat("vb_cmp_geo", geo_normal)
    passes = {"low": [], "ref": [], "id": [], "refid": []}  # (object, material) per pass
    n_ref = 0
    for part in p["parts"]:
        low = job.objects[part["low"]]
        me = low.data
        at = me.attributes.get("vb_isl") or me.attributes.new("vb_isl", "FLOAT", "FACE")
        isl = part.get("isl") or [-1] * len(me.polygons)
        at.data.foreach_set("value", [float(x) for x in isl])
        img = images.get(part.get("texset"))
        passes["low"].append((low, _emission_mat("vb_cmp_low", mapped(img)) if img and part["way"] != "midpoly"
                              else geo))
        passes["id"].append((low, _emission_mat("vb_cmp_id", ident(part["index"]))))
        if part["way"] == "highlow" and part.get("highs"):
            passes["ref"] += [(job.objects[h], geo) for h in part["highs"] if h in job.objects]
        elif part["way"] == "bevelbake" and part.get("bevel"):
            passes["ref"].append((low, _emission_mat("vb_cmp_bevel", bevel(part["bevel"]))))
        else:
            passes["ref"].append((low, geo))
        refid = _emission_mat("vb_cmp_refid", constant(part["index"] + 1))
        passes["refid"] += [(o, refid) for o, _m in passes["ref"][n_ref:]]
        n_ref = len(passes["ref"])
    trees = {}  # highlow parts whose bake rays are known (no cage object): parallax per pixel
    for part in p["parts"]:
        highs = [job.objects[h] for h in part.get("highs") or () if h in job.objects]
        if part["way"] == "highlow" and highs and part.get("ext"):
            trees[part["index"]] = (_world_tree(highs), float(part["ext"]))
    lo, span = (0.0, 0.0, 0.0), 1.0
    if trees:
        corners = np.array([o.matrix_world @ Vector(c) for o in job.objects.values() for c in o.bound_box])
        lo = tuple(float(x) for x in corners.min(0) - 0.01)
        span = float((corners.max(0) - corners.min(0)).max()) + 0.02
        enc = _emission_mat("vb_cmp_pos", position(lo, span))
        passes["pos"] = [(job.objects[q["low"]], enc) for q in p["parts"]]
        passes["nrm"] = [(job.objects[q["low"]], geo) for q in p["parts"]]

    def show(which):
        for o in job.objects.values():
            o.hide_render = True
        for o, m in passes[which]:
            o.hide_render = False
            for i in range(len(o.material_slots)):
                o.material_slots[i].link = "OBJECT"
                o.material_slots[i].material = m
            if not o.material_slots:
                o.data.materials.append(m)
    cam = bpy.data.objects.new("vb_cmp_cam", bpy.data.cameras.new("vb_cmp_cam"))
    coll.objects.link(cam)
    sc.camera = cam
    cam.data.type = "ORTHO"
    tmp = os.path.join(job.out, "tmp_cmp.exr")

    def shot():
        sc.render.filepath = tmp
        bpy.ops.render.render(write_still=True)
        img = bpy.data.images.load(tmp)
        px = np.empty(len(img.pixels), dtype=np.float32)
        img.pixels.foreach_get(px)
        h_, w_ = img.size[1], img.size[0]
        bpy.data.images.remove(img)
        return px.reshape(h_, w_, 4)[::-1].copy()
    job.total(len(p["views"]))
    for v in p["views"]:
        if job.cancelled():
            return
        job.unit(f"compare {v['name']}")
        f, u, r = Vector(v["forward"]), Vector(v["up"]), Vector(v["right"])
        size = float(v["size"])
        cam.data.ortho_scale = size
        cam.data.clip_start, cam.data.clip_end = 0.01, size * 10.0 + 10.0
        rot = Matrix((r, u, -f)).transposed()
        cam.matrix_world = Matrix.Translation(Vector(v["center"]) - f * (size * 4.0 + 2.0)) @ rot.to_4x4()
        shots = {}
        todo = [("low", p["samples"]), ("ref", p["samples"]), ("id", 1), ("refid", 1)]
        for which, samples in todo + ([("pos", 1), ("nrm", 1)] if trees else []):
            sc.cycles.samples = int(samples)
            show(which)
            shots[which] = shot()
        relief = [float(q.get("relief") or 0.0) for q in sorted(p["parts"], key=lambda q: q["index"])]
        tol = bc.tolerance(shots["id"], relief, int(p["res"]) / size)
        shift = _parallax(bc, shots, trees, lo, span, v["forward"], int(p["res"]) / size) if trees else None
        fr = bc.frame(shots["low"], shots["ref"], shots["id"], v["lights"]["key"], tol, shots["refid"], shift)
        final = os.path.join(job.out, f"{v['name']}.npz")
        bc.save(final + ".part", fr)
        os.replace(final + ".part", final)
        job.output(v["name"], final)
        job.unit_done()
    if os.path.exists(tmp):
        os.remove(tmp)


ENGINE_ENV = ("VIBEBLEND_UE", "VIBEBLEND_GODOT", "VIBEBLEND_ENGINE_HOME", "VIBEBLEND_TEST_BUSY")
PAIR_LIGHTS = ("h+", "h-", "v+", "v-")


def _load_image(path):
    """Image of a texture file; a path with <UDIM> is a tiled image of the tiles next to it (1001, 1002, ...)."""
    import glob
    import bpy
    if "<UDIM>" not in path:
        return bpy.data.images.load(path, check_existing=True)
    img = next((i for i in bpy.data.images if i.source == "TILED" and i.filepath == path), None)
    if img is not None:
        return img
    head, tail = path.split("<UDIM>", 1)
    found = glob.glob(glob.escape(head) + "[0-9]" * 4 + glob.escape(tail))
    nums = sorted(int(f[len(head):len(f) - len(tail)]) for f in found)
    img = bpy.data.images.load(head + str(nums[0]) + tail, check_existing=False)
    img.source = "TILED"
    img.filepath = path
    for num in nums[1:]:
        img.tiles.new(tile_number=num)
    img.reload()
    return img


def _ref_materials(mats, variant):
    """Game material per slot from the texture files, as the engines get it: BaseColor (sRGB) -> Base Color,
    ORM (G roughness, B metallic; occlusion only affects ambient light, of which there is none), Normal
    (OpenGL) -> Normal Map (strength 0 for 'flat'). 'albedo': emission of base colour x (1 - metallic)."""
    import bpy
    out = {}
    for name, maps in mats.items():
        m = bpy.data.materials.new(f"vb_ref_{variant}_{name}")
        m.use_nodes = True
        nt = m.node_tree
        nt.nodes.clear()
        o = nt.nodes.new("ShaderNodeOutputMaterial")

        def tex(kind, cs):
            if kind not in maps:
                return None
            n = nt.nodes.new("ShaderNodeTexImage")
            n.image = _load_image(maps[kind])
            n.image.colorspace_settings.name = cs
            return n
        base, orm = tex("BaseColor", "sRGB"), tex("ORM", "Non-Color")
        sep = None
        if orm is not None:
            sep = nt.nodes.new("ShaderNodeSeparateColor")
            nt.links.new(orm.outputs["Color"], sep.inputs["Color"])
        if variant == "albedo":
            em = nt.nodes.new("ShaderNodeEmission")
            em.inputs["Strength"].default_value = 1.0
            mix = nt.nodes.new("ShaderNodeMix")
            mix.data_type = "RGBA"
            mix.inputs["B"].default_value = (0.0, 0.0, 0.0, 1.0)
            if base is not None:
                nt.links.new(base.outputs["Color"], mix.inputs["A"])
            else:
                mix.inputs["A"].default_value = (0.8, 0.8, 0.8, 1.0)
            if sep is not None:
                nt.links.new(sep.outputs["Blue"], mix.inputs["Factor"])
            else:
                mix.inputs["Factor"].default_value = 0.0
            nt.links.new(mix.outputs["Result"], em.inputs["Color"])
            nt.links.new(em.outputs["Emission"], o.inputs["Surface"])
        else:
            bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
            nt.links.new(bsdf.outputs["BSDF"], o.inputs["Surface"])
            if base is not None:
                nt.links.new(base.outputs["Color"], bsdf.inputs["Base Color"])
            if sep is not None:
                nt.links.new(sep.outputs["Green"], bsdf.inputs["Roughness"])
                nt.links.new(sep.outputs["Blue"], bsdf.inputs["Metallic"])
            nimg = tex("Normal", "Non-Color")
            if nimg is not None:
                nm = nt.nodes.new("ShaderNodeNormalMap")
                nm.space, nm.uv_map = "TANGENT", "UVMap"
                nm.inputs["Strength"].default_value = 0.0 if variant == "flat" else 1.0
                nt.links.new(nimg.outputs["Color"], nm.inputs["Color"])
                nt.links.new(nm.outputs["Normal"], bsdf.inputs["Normal"])
        out[name] = m
    return out


CH_MAPS = {"one": None, "basecolor": "BaseColor", "normal": None, "normal_flat": None, "roughness": "ORM",
           "metallic": "ORM", "ao": "ORM"}  # pass -> map it needs (None: always rendered)


def _alpha_materials(mats, alpha):
    """Emission material per slot for the alpha mask: white on see-through or cut-out materials (alpha blend / mask),
    black elsewhere. The references render every material opaque, so these pixels leave both sides of the
    comparisons (meta checks the blend modes)."""
    import bpy
    out = {}
    for name in mats:
        m = bpy.data.materials.new(f"vb_ref_alpha_{name}")
        m.use_nodes = True
        nt = m.node_tree
        nt.nodes.clear()
        o = nt.nodes.new("ShaderNodeOutputMaterial")
        em = nt.nodes.new("ShaderNodeEmission")
        em.inputs["Strength"].default_value = 1.0
        em.inputs["Color"].default_value = (1.0, 1.0, 1.0, 1.0) if name in alpha else (0.0, 0.0, 0.0, 1.0)
        nt.links.new(em.outputs["Emission"], o.inputs["Surface"])
        out[name] = m
    return out


def _drop_alpha(ref, files, *imgs, lc):
    """Pixels of alpha materials (the 'alpha' mask, grown by 2 px) set to 0 in every image of every dict given: they
    leave the comparison on both sides. Returns the number of pixels dropped."""
    import numpy as np
    f = (files or {}).get("alpha")
    if not f:
        return 0
    a = np.asarray(lc.read_f32(os.path.join(ref, f)))
    m = a[..., :3].max(axis=-1) > 0.5
    for _ in range(2):
        g = m.copy()
        g[1:] |= m[:-1]
        g[:-1] |= m[1:]
        g[:, 1:] |= m[:, :-1]
        g[:, :-1] |= m[:, 1:]
        m = g
    for d in imgs:
        for k in d:
            if np.asarray(d[k]).shape[:2] == m.shape:
                d[k] = np.array(d[k], copy=True)
                d[k][m] = 0.0
    return int(m.sum())


def _channel_materials(mats, pas):
    """Emission material per slot for one channel pass (spec 17 'channels', see chancheck): the working maps as the
    engines read them, the world normal as n * 0.5 + 0.5."""
    import bpy
    out = {}
    for name, maps in mats.items():
        m = bpy.data.materials.new(f"vb_ref_ch_{pas}_{name}")
        m.use_nodes = True
        nt = m.node_tree
        nt.nodes.clear()
        o = nt.nodes.new("ShaderNodeOutputMaterial")
        em = nt.nodes.new("ShaderNodeEmission")
        em.inputs["Strength"].default_value = 1.0
        nt.links.new(em.outputs["Emission"], o.inputs["Surface"])

        def tex(kind, cs):
            n = nt.nodes.new("ShaderNodeTexImage")
            n.image = _load_image(maps[kind])
            n.image.colorspace_settings.name = cs
            return n
        if pas == "one":
            em.inputs["Color"].default_value = (1.0, 1.0, 1.0, 1.0)
        elif pas == "basecolor":
            if "BaseColor" in maps:
                nt.links.new(tex("BaseColor", "sRGB").outputs["Color"], em.inputs["Color"])
        elif pas in ("normal", "normal_flat"):
            enc = nt.nodes.new("ShaderNodeVectorMath")
            enc.operation = "MULTIPLY_ADD"
            enc.inputs[1].default_value = (0.5, 0.5, 0.5)
            enc.inputs[2].default_value = (0.5, 0.5, 0.5)
            if pas == "normal" and "Normal" in maps:
                nm = nt.nodes.new("ShaderNodeNormalMap")
                nm.space, nm.uv_map = "TANGENT", "UVMap"
                nt.links.new(tex("Normal", "Non-Color").outputs["Color"], nm.inputs["Color"])
                nt.links.new(nm.outputs["Normal"], enc.inputs[0])
            else:
                nt.links.new(nt.nodes.new("ShaderNodeNewGeometry").outputs["Normal"], enc.inputs[0])
            nt.links.new(enc.outputs["Vector"], em.inputs["Color"])
        elif "ORM" in maps:
            sep = nt.nodes.new("ShaderNodeSeparateColor")
            nt.links.new(tex("ORM", "Non-Color").outputs["Color"], sep.inputs["Color"])
            nt.links.new(sep.outputs[{"ao": "Red", "roughness": "Green", "metallic": "Blue"}[pas]], em.inputs["Color"])
        out[name] = m
    return out


def channel_passes(mats):
    """The passes this asset gets: 'one' and the normals always, the others when a material has their map (the
    engines render every pass; one without a map here has no reference and is not compared, see _channels)."""
    have = {k for maps in mats.values() for k in maps}
    return [ps for ps, need in CH_MAPS.items() if need is None or need in have]


def _references(job, p, lc, ref, free=lambda: True):
    """Blender references per view (Cycles, direct light only, black world, sharp sun): the five lights, the four
    grazing lights and the key light with normal-map strength 0 (<light>_flat) and the albedo; linear .f32 in ref."""
    import bpy
    import numpy as np
    from mathutils import Matrix, Vector
    sc = bpy.context.scene
    sc.render.engine = "CYCLES"
    sc.cycles.samples = int(p["samples"])
    sc.cycles.use_denoising = False
    sc.cycles.max_bounces = 0  # the engines run without global illumination
    gpu = _GPU.get("mod")
    if gpu:
        gpu.use_gpu(sc, True)
    sc.render.resolution_x = sc.render.resolution_y = int(p["res"])
    sc.render.resolution_percentage = 100
    sc.render.film_transparent = False
    sc.render.image_settings.file_format = "OPEN_EXR"
    sc.render.image_settings.color_depth = "32"
    w = sc.world
    w.color = (0.0, 0.0, 0.0)
    for n in (w.node_tree.nodes if getattr(w, "node_tree", None) else []):
        if n.type == "BACKGROUND":
            n.inputs["Strength"].default_value = 0.0
    coll = sc.collection
    objs = []
    for m in p["meshes"]:
        o = job.objects[m["name"]]
        if o.name not in coll.objects:
            coll.objects.link(o)
        o.matrix_world = Matrix([m["install"][i * 4:i * 4 + 4] for i in range(4)])
        o.hide_render = False
        objs.append(o)
        for md in o.modifiers:  # a skinned mesh renders bound, as the engines show it without a playing clip (not at
            if md.type == "ARMATURE" and md.object is not None:   # the clip's first frame, which may be posed)
                md.object.data.pose_position = "REST"
    slots = [(o, i, s.material.name) for o in objs for i, s in enumerate(o.material_slots) if s.material]
    variants = {v: _ref_materials(p["materials"], v) for v in ("lit", "flat", "albedo")}
    if p.get("alpha_mats"):
        variants["alpha"] = _alpha_materials(p["materials"], set(p["alpha_mats"]))
    passes = channel_passes(p["materials"]) if p.get("channels") else []
    variants.update({"ch_" + ps: _channel_materials(p["materials"], ps) for ps in passes})

    def use(variant):
        for o, i, name in slots:
            if name in variants[variant]:
                o.material_slots[i].material = variants[variant][name]
    cam = bpy.data.objects.new("vb_ref_cam", bpy.data.cameras.new("vb_ref_cam"))
    coll.objects.link(cam)
    sc.camera = cam
    cam.data.type = "ORTHO"
    sun = bpy.data.objects.new("vb_ref_sun", bpy.data.lights.new("vb_ref_sun", "SUN"))
    coll.objects.link(sun)
    sun.data.angle = 0.0
    sun.data.energy = 3.0
    tmp = os.path.join(job.out, "tmp_ref.exr")
    os.makedirs(ref, exist_ok=True)
    files = {}

    def shot(fn):
        sc.render.filepath = tmp
        bpy.ops.render.render(write_still=True)
        img = bpy.data.images.load(tmp)
        px = np.empty(len(img.pixels), dtype=np.float32)
        img.pixels.foreach_get(px)
        h_, w_ = img.size[1], img.size[0]
        bpy.data.images.remove(img)
        lc.write_f32(os.path.join(ref, fn), px.reshape(h_, w_, 4)[::-1])
        return fn
    for v in p["views"]:
        if job.cancelled() or not free():  # cancelled, or the user started a fullscreen app: no more renders
            return files
        job.unit(f"blender {v['name']}")
        f, u, r = Vector(v["forward"]), Vector(v["up"]), Vector(v["right"])
        size = float(v["size"])
        cam.data.ortho_scale = size
        cam.data.clip_start, cam.data.clip_end = 0.01, size * 10.0 + 10.0
        rot = Matrix((r, u, -f)).transposed()
        cam.matrix_world = Matrix.Translation(Vector(v["center"]) - f * (size * 4.0 + 2.0)) @ rot.to_4x4()
        mine = files.setdefault(v["name"], {})
        sun.hide_render = False
        for variant, lights in (("lit", list(v["lights"])), ("flat", list(PAIR_LIGHTS) + ["key"])):
            use(variant)
            for ln in lights:
                sun.rotation_euler = Vector(v["lights"][ln]).to_track_quat("-Z", "Y").to_euler()
                key = ln if variant == "lit" else ln + "_flat"
                mine[key] = shot(f"{v['name']}_{key}.f32")
        sun.hide_render = True
        use("albedo")
        mine["albedo"] = shot(f"{v['name']}_albedo.f32")
        if "alpha" in variants:
            use("alpha")
            mine["alpha"] = shot(f"{v['name']}_alpha.f32")
        for ps in passes:  # channel passes (emission only: the sun stays off)
            use("ch_" + ps)
            mine["ch_" + ps] = shot(f"{v['name']}_ch_{ps}.f32")
        job.unit_done()
    if os.path.exists(tmp):
        os.remove(tmp)
    return files


FAKE_UNSET = {"basecolor": 0.2159, "roughness": 0.5, "metallic": 0.0, "ao": 1.0}  # Unreal's default textures


def _fake_engine(p, hosts, out, ref_files, render, stop=None, lc=None):
    """Test engine: 'mirror' reports meta pass and returns the Blender lit renders as its images and Blender's
    channel passes as its own (faults orm_swapped / basecolor_linear change them; no_specular: the 'spec' light
    shows the key light's diffuse brightness / cos 30 deg, as if roughness were 1 and metallic 0). Like the engines
    it renders every channel pass (chancheck.PASSES): one Blender has no map for shows the substitute material's
    value for an unset texture (FAKE_UNSET, over the 'one' pass). 'crash' and 'hang' run a process that exits with
    code 3 / outlives a 3 s limit, through the real process runner."""
    import math
    import shutil
    import numpy as np
    os.makedirs(out, exist_ok=True)
    log = os.path.join(out, "fake.log")
    if p["fake"] in ("crash", "hang"):
        code = "import sys; sys.exit(3)" if p["fake"] == "crash" else "import time; time.sleep(600)"
        run = hosts.run_hidden([sys.executable, "-c", code], 3.0 if p["fake"] == "hang" else 60.0, log=log,
                               stop=stop)
        return hosts._report(out, run, log)
    images = {}
    faults = set(p.get("faults") or [])
    if render:
        for v in p["views"]:
            for ln in v["lights"]:
                f = ref_files[v["name"]][ln]
                src = os.path.join(os.path.dirname(out), "blender", f)
                if ln == "spec" and "no_specular" in faults:
                    key = lc.read_f32(os.path.join(os.path.dirname(out), "blender", ref_files[v["name"]]["key"]))
                    lc.write_f32(os.path.join(out, f), key / math.cos(math.radians(lc.KEY_DEG)))
                else:
                    shutil.copyfile(src, os.path.join(out, f))
                images.setdefault("default", {}).setdefault(v["name"], {})[ln] = f
    channels = {}
    passes = load_module(os.path.join(HERE, "chancheck.py"), "vb_worker_chancheck").PASSES
    for v in p["views"] if render else []:
        src = {k[3:]: f for k, f in ref_files[v["name"]].items() if k.startswith("ch_") and k != "ch_normal_flat"}
        if "orm_swapped" in faults and {"roughness", "metallic"} <= set(src):
            src["roughness"], src["metallic"] = src["metallic"], src["roughness"]
        mine = channels.setdefault("default", {}).setdefault(v["name"], {})
        for ps in passes if src else ():  # Blender rendered no channel passes: nothing to mirror
            fn = f"{v['name']}_ch_{ps}.f32"
            if ps in src:
                a = lc.read_f32(os.path.join(os.path.dirname(out), "blender", src[ps]))
            else:  # no map in Blender: the unset texture
                a = lc.read_f32(os.path.join(os.path.dirname(out), "blender", src["one"])) * FAKE_UNSET[ps]
            if ps == "basecolor" and "basecolor_linear" in faults:  # sRGB off: the encoded values shown as linear
                a = np.where(a <= 0.0031308, 12.92 * a, 1.055 * np.power(np.clip(a, 0, None), 1 / 2.4) - 0.055)
            lc.write_f32(os.path.join(out, fn), a)
            mine[ps] = fn
    meta = {"result": "pass", "findings": [], "values": {}}
    _fake_skeleton(p, hosts, out, faults, meta)
    hard = [f for f in meta["findings"] if not f.startswith("warn: ")]
    meta["result"] = "fail" if hard else ("warn" if meta["findings"] else "pass")
    return {"engine_version": "fake (test build)", "meta": meta,
            "images": images, "channels": channels,
            "posed": {}, "error": None, "run": {"rc": 0, "timed_out": False, "s": 0.0, "fg_changes": 0}}


def _file_mesh():
    """(triangles, material slots) of the skinned mesh the last import left in the scene."""
    import bpy
    o = next((x for x in bpy.context.scene.objects if x.type == "MESH"), None)
    if o is None:
        return 0, 0
    return sum(len(p.vertices) - 2 for p in o.data.polygons), len(o.material_slots)


def _fake_skeleton(p, hosts, out, faults, meta):
    """The fake engine's skeleton check of a jointed prop: what the importers make of the export files (_read_rig) goes
    through skelcheck.compare like the real engines' readings, after the test faults root_scale_100 (the root's 3x3
    times 100), extra_root_bone ('Armature' above the root) and loop_off (every loop off, Godot only) are applied.
    Godot reports the loops of the job, Unreal none. Findings and values[<SK>] go into meta."""
    skelcheck = load_module(os.path.join(HERE, "skelcheck.py"), "vb_worker_skelcheck")
    engine = p.get("engine")
    if not engine or not p.get("export_dir"):
        return   # no export behind this run (e.g. a channel test): nothing to read
    man = read_json(os.path.join(p["export_dir"], "manifest.json"), {})
    entry = next((e for k, e in man.get("exports", {}).items()
                  if k.startswith(engine + "/") and (not p.get("asset_uid") or e.get("asset_uid") == p["asset_uid"])), None)
    if not (entry or {}).get("skeleton"):
        return   # a static asset: no job to make
    job = read_json(hosts.make_job(engine, p["export_dir"], out, asset_uid=p.get("asset_uid")))
    skel, anim = job.get("skeleton"), job.get("animations")
    if not skel:
        return
    mesh = job["meshes"][0]
    sk_name = mesh["name"]
    ex = mesh["expect"]
    files = [os.path.join(p["export_dir"], mesh["file"])]
    names = {}
    clips = {}
    for c, a in (anim or {}).items():
        clips[c] = {"name": a["name"], "length": a["length"], "loop": a["loop"], "samples": a["samples"], "fps": a["fps"]}
        if engine == "unreal":
            files.append(os.path.join(p["export_dir"], a["file"]))
            names[files[-1]] = a["name"]
    fps = next((a["fps"] for a in (anim or {}).values()), 24.0)
    got = _read_rig(files, fps, {a["name"]: list(a["samples"]) for a in (anim or {}).values()}, names)
    gb = got["bones"]
    if "no_pose_api" in faults:   # test fault: the engine build lacks the pose API (as ue_verify.py reports it)
        meta["findings"].append("warn: poses unavailable: only bone count checked")
    tris, slots = _file_mesh()
    if "wrong_tris" in faults:   # test fault: the imported mesh lost a triangle
        tris += 1
    if tris != int(ex["tris"]):
        meta["findings"].append(f"{sk_name}: {tris} triangles, expected {int(ex['tris'])}")
    if slots != len(ex["slots"]):
        meta["findings"].append(f"{sk_name}: {slots} material slots, expected {len(ex['slots'])}")
    if "root_scale_100" in faults and skel["root"] in gb:
        r = gb[skel["root"]]["rest"] = list(gb[skel["root"]]["rest"])
        for k in (0, 1, 2, 4, 5, 6, 8, 9, 10):
            r[k] *= 100.0
    if "extra_root_bone" in faults and skel["root"] in gb:
        gb["Armature"] = {"parent": None, "rest": [1.0, 0, 0, 0, 0, 1.0, 0, 0, 0, 0, 1.0, 0, 0, 0, 0, 1.0]}
        gb[skel["root"]]["parent"] = "Armature"
    loops = {a["name"]: a["loop"] for a in clips.values()}
    for k, rec in got["clips"].items():
        n = skelcheck.match_clip(k, list(loops))
        rec["loop"] = None if engine == "unreal" else (False if "loop_off" in faults else bool(loops.get(n)))
    found = skelcheck.compare({"root": skel["root"], "bones": skel["bones"]}, clips, got, scale=True,
                              loop=engine == "godot")
    meta["findings"] += [f"{sk_name}: {t}" for t in found]   # (the caller sets 'fail', 'warn' or 'pass')
    meta["values"][sk_name] = {
        "bones": len(gb), "clips": {c: {"length": r["length"], "loop": r["loop"]} for c, r in got["clips"].items()},
        "physics_asset": None, "sockets": sorted(skel.get("sockets") or {}), "poses": "checked"}


def _channels(p, rep, res, out, ref, ref_files, skip, lc):
    """Channel passes per renderer and view (chancheck): res['channels'] {renderer: state}, why per renderer,
    numbers per view under res['views'][renderer][view]['channels']. The engines render every pass, Blender only the
    ones its materials have a map for: a pass without one has no reference (the engine shows its default for an
    unset texture, which says nothing about the export) and is listed as skipped with the map it lacks."""
    cc = load_module(os.path.join(HERE, "chancheck.py"), "vb_worker_chancheck")
    axes = "blender" if p.get("fake") else p["engine"]  # the fake engine mirrors Blender's own passes
    res["channels"], why = {}, {}
    for rnd in p["renderers"]:
        if skip or not p.get("channels"):
            res["channels"][rnd] = "skipped" if skip else "not_run"
            if skip:
                why[rnd] = skip
            continue
        err = rep.get("channels_error") or ((rep.get("channels_errors") or {}).get(rnd))
        if err:  # the engine script could not render the passes
            res["channels"][rnd], why[rnd] = "fail", "engine: " + err.strip().splitlines()[-1][:200]
            continue
        views = (rep.get("channels") or {}).get(rnd) or {}
        states, whys = [], []
        for v in p["views"]:
            want = {k[3:]: f for k, f in (ref_files.get(v["name"]) or {}).items() if k.startswith("ch_")}
            imgs = views.get(v["name"]) or {}
            lost = [ps for ps in want if ps != "normal_flat" and ps not in imgs]
            if not want or lost:
                states.append("fail")
                whys.append(f"{v['name']}: engine channel images missing" + (f" ({', '.join(lost)})" if lost else ""))
                continue
            e = {ps: lc.read_f32(os.path.join(out, f)) for ps, f in imgs.items() if ps in want}
            b = {ps: lc.read_f32(os.path.join(ref, f)) for ps, f in want.items()}
            _drop_alpha(ref, ref_files.get(v["name"]), e, b, lc=lc)
            c = cc.compare(e, b, axes)
            states.append(c["result"])
            if c["result"] == "fail":
                whys.append(f"{v['name']}: {c['why']}")
            unref = {ps: {"result": "skipped", "why": f"no {CH_MAPS[ps]} map in Blender" if CH_MAPS.get(ps)
                          else "no Blender pass"} for ps in imgs if ps not in want}
            res["views"].setdefault(rnd, {}).setdefault(v["name"], {})["channels"] = {
                "result": c["result"], "silhouette": c["silhouette"], "channels": dict(c["channels"], **unref)}
        st = "fail" if "fail" in states else ("pass" if "pass" in states else "skipped")
        res["channels"][rnd] = st
        if st == "fail":
            why[rnd] = "; ".join(whys[:3])
        elif st == "skipped":
            why[rnd] = "too few interior pixels"
    if why:
        res["why"]["channels"] = why


@kind("engine_verify")
def _engine_verify(job):
    """Blender references, the engine run (meta always, renders only while the user is not busy), comparison per
    renderer and view; result.json: meta, material per renderer, why, per-view numbers."""
    p = job.payload
    for k in ENGINE_ENV:  # the controller's engine configuration at submit time
        if k in p.get("env", {}):
            os.environ[k] = p["env"][k]
        else:
            os.environ.pop(k, None)
    hosts = load_module(os.path.join(HERE, "engines", "hosts.py"), "vb_worker_hosts")
    lc = load_module(os.path.join(HERE, "lightcheck.py"), "vb_worker_lightcheck")
    real = not p.get("fake")  # a fake engine is a test: only the test hook makes it busy
    busy = hosts.busy(real)
    engine = p["engine"]
    blocked = None if p.get("fake") else hosts.render_blocked(engine)
    render = not busy and not blocked and bool(p["views"])
    # the first Unreal run compiles the shaders (minutes, all cores): only while the user is free
    first = bool(busy) and engine == "unreal" and (
        p.get("fake") == "unprepared" if p.get("fake") else not hosts.unreal_prepared(p["engine_info"]))
    job.total((len(p["views"]) if render else 0) + 2)
    t0 = time.time()
    ref = os.path.join(job.out, "blender")
    late = []

    def free():  # the user may start a game while the job runs: checked before every render
        b = hosts.busy(real)
        if b:
            late.append(b)
        return not b
    ref_files = _references(job, p, lc, ref, free) if render else {}
    if job.cancelled():
        return
    if render and not late:
        free()
    if late:
        busy, render, ref_files = late[0], False, {}
    job.unit(f"{engine} run")
    out = os.path.join(job.out, engine)
    if first:
        rep = {"engine_version": None, "meta": {"result": "skipped", "findings": []}, "images": {}, "posed": {},
               "error": None, "run": None}
    elif p.get("fake"):
        rep = _fake_engine(p, hosts, out, ref_files, render, stop=job.cancelled, lc=lc)
    else:
        jp = hosts.make_job(engine, p["export_dir"], out, views=p["views"] if render else [], res=p["res"],
                            faults=p.get("faults", []), asset_uid=p["asset_uid"])
        if engine == "unreal":
            rep = hosts.run_unreal(jp, ue=p["engine_info"], stop=job.cancelled)
        else:
            rep = hosts.run_godot(jp, godot=p["engine_info"], renderers=tuple(p["renderers"]), stop=job.cancelled)
    if job.cancelled():
        return
    if rep.get("error"):
        raise RuntimeError(hosts.error_line(rep))
    job.unit_done()
    job.unit("compare")
    meta = (rep.get("meta") or {}).get("result") or "fail"
    key = "fake" if p.get("fake") else p["engine_info"]["version"]  # the version the step's input key uses
    res = {"engine_version": rep.get("engine_version") or key, "engine_key": key,
           "meta": meta, "channels": {}, "material": {}, "why": {}, "views": {}, "posed": rep.get("posed", {}),
           "run": rep.get("run"), "seconds": None, "view_defs": p["views"], "render_px": p["res"], "busy": busy or None}
    found = "; ".join((rep.get("meta") or {}).get("findings", [])[:5])
    if first:
        res["why"]["meta"] = f"{busy}; first run compiles shaders" + (f"; {found}" if meta != "pass" and found else "")
    elif meta != "pass":
        res["why"]["meta"] = found
    why_mat = {}
    for rnd in p["renderers"]:
        if busy or blocked:
            res["material"][rnd], why_mat[rnd] = "skipped", busy or blocked
            continue
        if p.get("meta_only"):   # no views were sent: the engine script renders static meshes only
            res["material"][rnd], why_mat[rnd] = "skipped", "skeletal: meta only"
            continue
        views = (rep.get("images") or {}).get(rnd) or {}
        states, whys = [], []
        for v in p["views"]:
            imgs = views.get(v["name"]) or {}
            if sorted(imgs) != sorted(v["lights"]):
                states.append("fail")
                whys.append(f"{v['name']}: engine images missing")
                continue
            e = {ln: lc.read_f32(os.path.join(out, f)) for ln, f in imgs.items()}
            b = {k: lc.read_f32(os.path.join(ref, f)) for k, f in ref_files[v["name"]].items()
                 if k != "alpha" and (not k.startswith("ch_") or k in ("ch_roughness", "ch_metallic"))}
            b.update({k[3:]: b.pop(k) for k in ("ch_roughness", "ch_metallic") if k in b})  # gloss regions
            dropped = _drop_alpha(ref, ref_files[v["name"]], e, b, lc=lc)
            c = lc.compare(e, b)
            states.append(c["result"])
            if c["result"] == "fail":
                whys.append(f"{v['name']}: {c['why']}")
            n = c["normal"]
            res["views"].setdefault(rnd, {})[v["name"]] = {
                "result": c["result"], "alpha_px": dropped,
                "normal": {k: n.get(k) for k in ("result", "h", "v", "px", "amp")},
                "ratios": {k: c["ratios"].get(k) for k in ("result", "regions")},
                "gloss": {k: c["gloss"].get(k) for k in ("result", "regions")}}
        st = "fail" if "fail" in states else ("pass" if "pass" in states else "skipped")
        res["material"][rnd] = st
        if st == "fail":
            why_mat[rnd] = "; ".join(whys[:3])
        elif st == "skipped":
            why_mat[rnd] = "no normal detail or albedo regions"
    if why_mat:
        res["why"]["material"] = why_mat
    skip = busy or blocked or ("skeletal: meta only" if p.get("meta_only") else None)
    _channels(p, rep, res, out, ref, ref_files, skip, lc)
    res["seconds"] = round(time.time() - t0, 1)
    path = os.path.join(job.out, "result.json")
    write_json(path + ".part", res)
    os.replace(path + ".part", path)
    job.output("result", path)
    job.unit_done()


def run_job(d, spec):
    spec["state"] = "running"  # never picked up again, even if this process dies
    write_json(os.path.join(d, "job.json"), spec)
    job = Job(d, spec)
    job.write()
    stop = threading.Event()

    def beat():
        while not stop.wait(HEARTBEAT_S):
            job.write()

    t = threading.Thread(target=beat, daemon=True)
    t.start()
    state, err = "ready", None
    try:
        if spec["kind"] not in NO_GPU:
            _gpu_once()
        job.objects = _load_input(os.path.join(d, spec["input"])) if spec.get("input") else {}
        fn = KINDS.get(spec["kind"])
        if fn is None:
            raise ValueError(f"unknown job kind {spec['kind']!r}")
        fn(job)
        if job.cancelled():
            state = "cancelled"
    except Exception as e:  # noqa: BLE001 - reported to the controller
        state, err = "failed", f"{type(e).__name__}: {e}"
        traceback.print_exc()
    finally:
        stop.set()
        t.join()
        job.status["state"], job.status["error"] = state, err
        job.write()
        spec["state"] = state
        write_json(os.path.join(d, "job.json"), spec)
    print(f"job {spec['id']} {state}", flush=True)


def main(argv):
    opts = {"--queue": None, "--idle": "300"}
    watch = "--watch-stdin" in argv
    for i, a in enumerate(argv):
        if a in opts and i + 1 < len(argv):
            opts[a] = argv[i + 1]
    queue, idle = opts["--queue"], float(opts["--idle"])
    gone = threading.Event()
    if watch:
        def watch_stdin():
            try:
                while sys.stdin.buffer.read(1):
                    pass
            except (OSError, ValueError, AttributeError):
                pass
            gone.set()
            # the controlling process is gone: nothing can be released any more, a running job included (a bake
            # would otherwise run on for minutes after its Blender ended)
            print(f"worker {os.getpid()} exits (controller gone)", flush=True)
            # stdout and stderr write into the session dir's worker.log, and Windows deletes no open file: point
            # them at the null device (closing them crashes Blender's C side on its next print, 0xC0000409)
            try:
                null = os.open(os.devnull, os.O_WRONLY)
                os.dup2(null, 1)
                os.dup2(null, 2)
            except OSError:
                pass
            import shutil
            shutil.rmtree(os.path.dirname(os.path.abspath(queue)), ignore_errors=True)
            os._exit(0)
        threading.Thread(target=watch_stdin, daemon=True).start()
    print(f"worker {os.getpid()} queue {queue} idle {idle}s", flush=True)
    idle_since = time.time()
    while not gone.is_set():
        nxt = _next_job(queue) if os.path.isdir(queue) else None
        if nxt is None:
            if time.time() - idle_since > idle:
                break
            time.sleep(0.1)
            continue
        run_job(*nxt)
        idle_since = time.time()
    print(f"worker {os.getpid()} exits", flush=True)
    if gone.is_set():  # the controlling process is gone: nothing here can be released any more
        import shutil
        shutil.rmtree(os.path.dirname(os.path.abspath(queue)), ignore_errors=True)
    # no interpreter shutdown: the stdin watcher is blocked in read(), and finalising Python under it crashes
    # Blender (0xC0000005). Everything is written already.
    sys.stdout.flush()
    os._exit(0)


if __name__ == "__main__":
    main(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else sys.argv[1:])
