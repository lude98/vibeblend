"""VibeBlend import and check script, run inside Unreal Editor (Python commandlet):
    UnrealEditor-Cmd <uproject> -run=pythonscript -script="<this file>" ...   with VB_JOB=<job.json>

Imports every base FBX on its own (Interchange: normals and tangents from the file, MikkTSpace, collision by UCX
name, sockets), the LOD files <mesh>_LOD<n>.fbx into its LOD slots with the manifest's screen sizes, imports every
texture set with the right settings (normal map without a further green flip, linear ORM), creates the master
material once and one material instance per slot with the textures of its set (slot M_<Asset>_<texset>). Then it checks the metadata against the
manifest values (job["meshes"][i]["expect"], Blender coordinates: UE = (x, -y, z) * 100) and, when job["render"],
captures each view under each light (orthographic SceneCapture2D, scene colour HDR, fixed exposure) as .f32 files,
every mesh at LOD0 like Blender's references (Unreal would pick the LOD by screen size).
Then, with the substitute material M_VB_Channels (unlit, the same imported textures and tangents), each view once
per channel pass (1, BaseColor, world normal, roughness, metallic, AO) for the channels check.
UDIM sets (job["udim"]: texset -> tiles): Unreal imports the tiles <name>.1001.png, ... as one virtual texture <name>;
their slots take M_VB_Master_VT / M_VB_Channels_VT (virtual samplers), and virtual textures must be on in the project.
Jointed props (job["skeleton"], job["animations"]) take a separate path, meta only: SK_<Asset>.fbx imports as a skeletal
mesh with its skeleton and a Physics Asset, each AS_<Asset>_<Clip>.fbx as animations on that skeleton (vb_import_file);
the sockets are created on the skeletal mesh and read back; bones and parents, rest heads, the root's scale, the play
lengths and the sampled poses are checked (check_skeletal). An Unreal API the build lacks gives poses "unavailable"
and the fallback to bone count, rest pose and length, never a crash.
Writes <out>/report.json. job["faults"] (tests only): flip_green, no_normal, basecolor_linear."""
import array
import json
import math
import os
import struct
import tempfile
import time
import traceback
import zlib

import unreal

with open(os.environ["VB_JOB"], encoding="utf-8") as _f:
    JOB = json.load(_f)
OUT = JOB["out"]
T0 = time.time()
REPORT = {"engine": "unreal", "engine_version": unreal.SystemLibrary.get_engine_version(),
          "renderer": "deferred", "meta": {"result": "fail", "findings": [], "values": {}}, "images": {},
          "posed": {}, "error": None}
TOL_CM, TOL_RAY_CM = 0.05, 0.1
ROOT = "/Game/VibeBlend"
tools = unreal.AssetToolsHelpers.get_asset_tools()
eal = unreal.EditorAssetLibrary


def save_report():
    REPORT["s"] = round(time.time() - T0, 1)
    with open(os.path.join(OUT, "report.json"), "w", encoding="utf-8") as f:
        json.dump(REPORT, f, indent=1)


def finding(text):
    REPORT["meta"]["findings"].append(text)


def warn(text):
    """A finding that leaves the result at 'warn' (a check that could not run), not 'fail'."""
    REPORT["meta"]["findings"].append("warn: " + text)


def meta_result():
    found = REPORT["meta"]["findings"]
    if any(not f.startswith("warn: ") for f in found):
        return "fail"
    return "warn" if found else "pass"


# ---------------------------------------------------------------- coordinates
def ue_pt(p):
    return unreal.Vector(p[0] * 100.0, -p[1] * 100.0, p[2] * 100.0)


def ue_dir(d):
    return unreal.Vector(d[0], -d[1], d[2])


def bl_pt(v):
    return [v.x / 100.0, -v.y / 100.0, v.z / 100.0]


def mat4(flat):
    return [list(flat[i * 4:i * 4 + 4]) for i in range(4)]


def mul(a, b):
    return [[sum(a[i][k] * b[k][j] for k in range(4)) for j in range(4)] for i in range(4)]


def apply(m, p):
    return [sum(m[i][k] * p[k] for k in range(3)) + m[i][3] for i in range(3)]


def unscaled(m):
    """m with its rotation columns normalized: the rigid part of a scaled 4x4."""
    n = [math.sqrt(sum(m[i][j] ** 2 for i in range(3))) or 1.0 for j in range(3)]
    return [[m[i][j] / n[j] for j in range(3)] + [m[i][3]] for i in range(3)] + [list(m[3])]


def inv_rigid(m):
    r = [[m[j][i] for j in range(3)] for i in range(3)]
    t = [-sum(r[i][k] * m[k][3] for k in range(3)) for i in range(3)]
    return [r[0] + [t[0]], r[1] + [t[1]], r[2] + [t[2]], [0.0, 0.0, 0.0, 1.0]]


def rot_x(deg):
    c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    return [[1, 0, 0, 0], [0, c, -s, 0], [0, s, c, 0], [0, 0, 0, 1]]


def ue_transform(m):
    """Blender world matrix (rigid) -> unreal.Transform."""
    x = ue_dir([m[0][0], m[1][0], m[2][0]])
    z = ue_dir([m[0][2], m[1][2], m[2][2]])
    rot = unreal.MathLibrary.make_rot_from_xz(x, z)
    return unreal.Transform(ue_pt([m[0][3], m[1][3], m[2][3]]), rot, unreal.Vector(1, 1, 1))


def far_off(a, b, tol):
    return any(abs(x - y) > tol for x, y in zip(a, b))


# ---------------------------------------------------------------- assets
def png(path, rgba, n=4):
    raw = b"".join(b"\x00" + bytes(rgba) * n for _ in range(n))

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", n, n, 8, 6, 0, 0, 0))
                + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


DEFAULTS = {"T_VB_Default_Color": ((128, 128, 128, 255), None, True),
            "T_VB_Default_Normal": ((128, 128, 255, 255), "TC_NORMALMAP", False),
            "T_VB_Default_ORM": ((255, 128, 0, 255), "TC_MASKS", False),
            "T_VB_Default_Black": ((0, 0, 0, 255), None, True)}
WANT = {"BaseColor": (None, True), "Normal": ("TC_NORMALMAP", False), "ORM": ("TC_MASKS", False),
        "Emissive": (None, True), "Height": ("TC_GRAYSCALE", False)}  # compression, sRGB


def import_textures(files, dest):
    tasks = []
    for f in files:
        t = unreal.AssetImportTask()
        t.filename, t.destination_path = f, dest
        t.automated, t.replace_existing, t.save = True, True, False
        tasks.append(t)
    tools.import_asset_tasks(tasks)


def compression_for(map_name):
    """TextureCompressionSettings name of a map: the job's table (JOB['compress']), else today's WANT; None leaves
    the importer's choice alone."""
    comp = ((JOB.get("compress") or {}).get("unreal") or {}).get(map_name)
    return comp or WANT[map_name][0]


def set_texture(tex, compression, srgb, flip_green=False):
    if compression:
        tex.set_editor_property("compression_settings", getattr(unreal.TextureCompressionSettings, compression))
    tex.set_editor_property("srgb", srgb)
    tex.set_editor_property("flip_green_channel", flip_green)


def defaults(vt=False):
    """The default textures of the masters' parameters (by DEFAULTS name); vt: virtual-texture copies <name>_VT for
    the UDIM masters (a virtual sampler takes virtual textures only)."""
    sfx = "_VT" if vt else ""
    missing = [n for n in DEFAULTS if not eal.does_asset_exist(f"{ROOT}/{n}{sfx}")]
    if missing:
        d = tempfile.mkdtemp()
        for n in missing:
            png(os.path.join(d, n + sfx + ".png"), DEFAULTS[n][0], 256 if vt else 4)  # at least one VT tile
        import_textures([os.path.join(d, n + sfx + ".png") for n in missing], ROOT)
    out = {}
    for n, (_c, comp, srgb) in DEFAULTS.items():
        tex = unreal.load_asset(f"{ROOT}/{n}{sfx}")
        if n in missing:
            set_texture(tex, comp, srgb)
            if vt:
                tex.set_editor_property("virtual_texture_streaming", True)
        out[n] = tex
    return out


def sampler(kind, vt):
    """Sampler type for 'COLOR', 'NORMAL' or 'MASKS'; the virtual one for UDIM (virtual) textures."""
    return getattr(unreal.MaterialSamplerType, f"SAMPLERTYPE_{'VIRTUAL_' if vt else ''}{kind}")


def emissive(m, dflt, vt=False):
    """Emissive texture times the scalar EmissiveStrength into Emissive Color (a master from before both lacks them)."""
    mel = unreal.MaterialEditingLibrary
    if "Emissive" in [str(n) for n in mel.get_texture_parameter_names(m)]:
        return False
    e = mel.create_material_expression(m, unreal.MaterialExpressionTextureSampleParameter2D, -600, 900)
    e.set_editor_property("parameter_name", "Emissive")
    e.set_editor_property("sampler_type", sampler("COLOR", vt))
    e.set_editor_property("texture", dflt["T_VB_Default_Black"])
    k = mel.create_material_expression(m, unreal.MaterialExpressionScalarParameter, -600, 1200)
    k.set_editor_property("parameter_name", "EmissiveStrength")
    k.set_editor_property("default_value", 1.0)
    mul = mel.create_material_expression(m, unreal.MaterialExpressionMultiply, -300, 1000)
    mel.connect_material_expressions(e, "RGB", mul, "A")
    mel.connect_material_expressions(k, "", mul, "B")
    mel.connect_material_property(mul, "", unreal.MaterialProperty.MP_EMISSIVE_COLOR)
    return True


def master(dflt, vt=False, mode="opaque"):
    """M_VB_Master (M_VB_Master_VT with virtual samplers for UDIM sets): BaseColor, Normal, ORM, Emissive. mode
    'mask' gives M_VB_Master_Masked (blend mode Masked, the BaseColor's alpha into the opacity mask, clip 0.5),
    'blend' M_VB_Master_Translucent (blend mode Translucent, the alpha into opacity); VT variants end in _VT."""
    name = "M_VB_Master" + {"mask": "_Masked", "blend": "_Translucent"}.get(mode, "") + ("_VT" if vt else "")
    path = f"{ROOT}/{name}"
    mel = unreal.MaterialEditingLibrary
    if eal.does_asset_exist(path):
        m = unreal.load_asset(path)
        if emissive(m, dflt, vt):
            mel.recompile_material(m)
            eal.save_loaded_asset(m)
        return m
    m = tools.create_asset(name, ROOT, unreal.Material, unreal.MaterialFactoryNew())

    def tex(name, sampler, default, y):
        e = mel.create_material_expression(m, unreal.MaterialExpressionTextureSampleParameter2D, -600, y)
        e.set_editor_property("parameter_name", name)
        e.set_editor_property("sampler_type", sampler)
        e.set_editor_property("texture", default)
        return e
    bc = tex("BaseColor", sampler("COLOR", vt), dflt["T_VB_Default_Color"], 0)
    nm = tex("Normal", sampler("NORMAL", vt), dflt["T_VB_Default_Normal"], 300)
    orm = tex("ORM", sampler("MASKS", vt), dflt["T_VB_Default_ORM"], 600)
    mel.connect_material_property(bc, "RGB", unreal.MaterialProperty.MP_BASE_COLOR)
    mel.connect_material_property(nm, "RGB", unreal.MaterialProperty.MP_NORMAL)
    mel.connect_material_property(orm, "R", unreal.MaterialProperty.MP_AMBIENT_OCCLUSION)
    mel.connect_material_property(orm, "G", unreal.MaterialProperty.MP_ROUGHNESS)
    mel.connect_material_property(orm, "B", unreal.MaterialProperty.MP_METALLIC)
    emissive(m, dflt, vt)
    if mode == "mask":
        m.set_editor_property("blend_mode", unreal.BlendMode.BLEND_MASKED)
        m.set_editor_property("opacity_mask_clip_value", 0.5)
        mel.connect_material_property(bc, "A", unreal.MaterialProperty.MP_OPACITY_MASK)
    elif mode == "blend":
        m.set_editor_property("blend_mode", unreal.BlendMode.BLEND_TRANSLUCENT)
        mel.connect_material_property(bc, "A", unreal.MaterialProperty.MP_OPACITY)
    mel.recompile_material(m)
    return m


def pipeline():
    pl = unreal.InterchangeGenericAssetsPipeline()
    pl.material_pipeline.import_materials = False
    pl.material_pipeline.texture_pipeline.import_textures = False
    cm = pl.common_meshes_properties
    cm.recompute_normals = False
    cm.recompute_tangents = False
    cm.use_mikk_t_space = True
    cm.import_sockets = True
    cm.remove_degenerates = False
    cm.use_high_precision_tangent_basis = True
    cm.use_full_precision_u_vs = True
    pl.mesh_pipeline.import_collision_according_to_mesh_name = True
    if hasattr(unreal, "InterchangeMeshCollision"):  # the file's UCX_ bodies are the collision; a mesh without them
        # gets none (Unreal's default generates an 18-DOP hull, PC row 21)
        set_props(pl.mesh_pipeline, fallback_collision_type=unreal.InterchangeMeshCollision.NONE)
    pl.mesh_pipeline.build_nanite = bool(JOB.get("nanite"))
    if JOB.get("lightmap"):  # the file carries its own lightmap UV2: no generated one
        pl.mesh_pipeline.set_editor_property("generate_lightmap_u_vs", False)
    return pl


def import_meshes(dest):
    im = unreal.InterchangeManager.get_interchange_manager_scripted()
    for m in JOB["meshes"]:
        src = unreal.InterchangeManager.create_source_data(os.path.join(JOB["export_dir"], m["file"]))
        p = unreal.ImportAssetParameters()
        p.is_automated = True
        if hasattr(p, "replace_existing"):
            p.replace_existing = True
        p.override_pipelines.append(unreal.SoftObjectPath(pipeline().get_path_name()))
        im.import_asset(dest, src, p)


def lightmaps(dest):
    """Lightmap UV2 from the file (spec 18): the lightmap UVs are channel 1 at the exported resolution."""
    for name, res in sorted((JOB.get("lightmap") or {}).items()):
        sm = unreal.load_asset(f"{dest}/{name}")
        if sm is None:
            finding(f"{name}: not loaded, lightmap settings not set")
            continue
        try:
            sm.set_editor_property("light_map_coordinate_index", 1)
            sm.set_editor_property("light_map_resolution", int(res))
        except Exception as e:  # reported; the meta check fails on what it reads back
            finding(f"{name}: lightmap settings not set ({type(e).__name__}: {e})"[:300])
            continue
        REPORT["meta"]["values"].setdefault(name, {})["lightmap"] = {"coordinate_index": 1, "resolution": int(res)}


def _lod_sub():
    """The static-mesh editor functions: the subsystem, else (a commandlet in UE 5.9 has no instance of it) its
    class default object, else the deprecated library."""
    sub = unreal.get_editor_subsystem(unreal.StaticMeshEditorSubsystem)
    if sub is None:
        sub = unreal.StaticMeshEditorSubsystem.get_default_object()
    return sub if sub is not None else unreal.EditorStaticMeshLibrary


def _post_edit(obj):
    """PostEditChange where this build exposes it to Python (UE 5.9 does not; set_editor_property notifies anyway)."""
    f = getattr(obj, "post_edit_change", None)
    if callable(f):
        f()


def _apply_nanite(sm, ns, sub):
    """Write the Nanite settings back and rebuild."""
    if hasattr(sub, "set_nanite_settings"):
        sub.set_nanite_settings(sm, ns, True)
    else:
        sm.set_editor_property("nanite_settings", ns)
        _post_edit(sm)


def nanite_tangents(dest):
    """Profile nanite=True (spec 17): Nanite on and explicit tangents, so Nanite shades with the file's MikkTSpace
    tangents (the ones the normal map was baked against) instead of deriving its own."""
    if not JOB.get("nanite"):
        return
    sub = _lod_sub()
    for m in JOB["meshes"]:
        sm = unreal.load_asset(f"{dest}/{m['name']}")
        if sm is None:
            continue
        try:
            ns = sm.get_editor_property("nanite_settings")
            ns.set_editor_property("enabled", True)
            ns.set_editor_property("explicit_tangents", True)
            _apply_nanite(sm, ns, sub)
        except Exception as e:  # reported; meta then fails on what it reads back
            finding(f"{m['name']}: Nanite settings not set ({type(e).__name__}: {e})"[:300])


def nanite_capture_fallback(dest):
    """Profile nanite=True, captures of the verify project only (nothing is saved): the fallback mesh becomes the input
    mesh (100 % of the triangles, error 0). The verify project renders at SM5, below Nanite, so the captures draw the
    fallback mesh. UE 5.9 builds the reduced fallback of an explicit-tangent mesh with zero tangents (NaniteBuilder,
    BuildCoarseRepresentation: it computes tangents only for meshes without explicit ones), and a zero tangent frame
    drops the normal map. The input mesh carries the file's tangents, the ones Nanite shades with."""
    if not JOB.get("nanite") or JOB.get("save"):
        return
    sub = _lod_sub()
    for m in JOB["meshes"]:
        sm = unreal.load_asset(f"{dest}/{m['name']}")
        if sm is None:
            continue
        try:
            ns = sm.get_editor_property("nanite_settings")
            ns.set_editor_property("fallback_target", unreal.NaniteFallbackTarget.PERCENT_TRIANGLES)
            ns.set_editor_property("fallback_percent_triangles", 1.0)
            ns.set_editor_property("fallback_relative_error", 0.0)
            _apply_nanite(sm, ns, sub)
        except Exception as e:  # noqa: BLE001 - the material check then shows the reduced fallback without detail
            REPORT.setdefault("notes", []).append(
                f"{m['name']}: full fallback for the captures not set ({type(e).__name__}: {e})"[:300])
            continue
        REPORT.setdefault("notes", []).append(
            f"{m['name']}: the captures show the Nanite fallback built from the input mesh with the file's tangents "
            f"(the reduced fallback of an explicit-tangent mesh has none in UE 5.9)")


def check_nanite(sm, name, v):
    """Nanite and explicit tangents as the job asks (only checked when it asks for Nanite)."""
    if not JOB.get("nanite"):
        return
    try:
        ns = sm.get_editor_property("nanite_settings")
        v["nanite"] = bool(ns.get_editor_property("enabled"))
        v["explicit_tangents"] = bool(ns.get_editor_property("explicit_tangents"))
    except Exception as e:
        finding(f"{name}: Nanite settings not readable ({type(e).__name__}: {e})"[:300])
        return
    if not v["nanite"]:
        finding(f"{name}: Nanite off, expected on (profile nanite=True)")
    elif not v["explicit_tangents"]:
        finding(f"{name}: Nanite without explicit tangents: it derives its own, the normal map then shades off")


def import_lods(dest):
    """LOD files <mesh>_LOD<n>.fbx (job expect lods) into the LOD slots of their base mesh; the screen sizes of the
    manifest replace Unreal's automatic ones."""
    sub = _lod_sub()
    for m in JOB["meshes"]:
        levels = m["expect"].get("lods") or []
        if not levels:
            continue
        sm = unreal.load_asset(f"{dest}/{m['name']}")
        if sm is None:
            continue
        for k, lv in enumerate(levels, 1):
            got = sub.import_lod(sm, k, os.path.join(JOB["export_dir"], lv["name"] + ".fbx"))
            if got != k:
                finding(f"{m['name']}: LOD {k} from {lv['name']}.fbx not imported ({got})")
        sizes = [1.0] + [float(lv["screen"]) for lv in levels]
        try:
            sm.set_editor_property("auto_compute_lod_screen_size", False)
            if hasattr(sub, "set_lod_screen_sizes"):
                sub.set_lod_screen_sizes(sm, sizes)
            else:  # the source models carry the screen size per LOD
                models = sm.get_editor_property("source_models")
                for i, sz in enumerate(sizes[:len(models)]):
                    pf = models[i].get_editor_property("screen_size")
                    pf.set_editor_property("default", sz)
                    models[i].set_editor_property("screen_size", pf)
                sm.set_editor_property("source_models", models)
        except Exception as e:  # noqa: BLE001 - reported; meta then fails on the screen sizes it reads back
            if "Failed to find property" in str(e):  # UE 5.9: neither property is exposed to Python any more
                NO_SCREEN.add(m["name"])
                warn(f"{m['name']}: LOD screen sizes unavailable: this build has no setter for them (set them in the "
                     f"Static Mesh editor: LOD Settings, Auto Compute LOD Distances off, then {sizes[1:]})")
            else:
                finding(f"{m['name']}: LOD screen sizes not set ({type(e).__name__}: {e})"[:300])
        _post_edit(sm)


NO_SCREEN = set()   # meshes whose LOD screen sizes this build cannot set (warned once, not compared)


def check_lods(sm, name, ex, v):
    """LOD count, triangles per LOD and screen sizes against the manifest."""
    levels = ex.get("lods") or []
    v["lods"] = sm.get_num_lods()
    if v["lods"] != 1 + len(levels):
        finding(f"{name}: {v['lods']} LODs, expected {1 + len(levels)}")
        return
    v["lod_tris"] = [sm.get_num_triangles(k) for k in range(v["lods"])]
    for k, lv in enumerate(levels, 1):
        if v["lod_tris"][k] != lv["tris"]:
            finding(f"{name}: LOD {k} has {v['lod_tris'][k]} triangles, expected {lv['tris']}")
    sub = _lod_sub()
    if levels and hasattr(sub, "get_lod_screen_sizes") and name not in NO_SCREEN:
        got = [round(float(x), 4) for x in sub.get_lod_screen_sizes(sm)]
        v["lod_screen"] = got
        want = [1.0] + [float(lv["screen"]) for lv in levels]
        if len(got) != len(want) or any(abs(a - b) > 1e-3 for a, b in zip(got[1:], want[1:])):
            finding(f"{name}: LOD screen sizes {got}, expected {want}")


def slot_texset(slot, sets):
    """The texture set of a slot: the game material M_<Asset>_<texset> names it; else 'main' (or the only set)."""
    pre = f"M_{JOB['asset']}_"
    t = slot[len(pre):] if slot.startswith(pre) else None
    return t if t in sets else "main" if "main" in sets else min(sets) if sets else None


def load_texture(dest, path):
    """The imported texture of a file; a UDIM tile file <name>.1001.png gives the texture <name> with all tiles."""
    stem = os.path.splitext(os.path.basename(path))[0]
    head, _dot, num = stem.rpartition(".")
    if head and num == "1001" and eal.does_asset_exist(f"{dest}/{head}"):
        return unreal.load_asset(f"{dest}/{head}")
    return unreal.load_asset(f"{dest}/{stem}")


def materials(dest, base, base_vt=None):
    """Import every texture set, then one material instance per slot with its set's textures (a UDIM set: parent
    base_vt, its textures virtual). Returns the instances by slot and the textures by key ('BaseColor', or
    '<texset>/BaseColor' for the other sets)."""
    faults = set(JOB["faults"])
    dflt = defaults()
    udim = JOB.get("udim") or {}
    sets, tex = {}, {}
    for t, maps in (JOB.get("texsets") or {"main": JOB["textures"]}).items():
        files = {k: os.path.join(JOB["export_dir"], v) for k, v in maps.items()}
        import_textures(list(files.values()), dest)
        got = {k: load_texture(dest, v) for k, v in files.items()}
        lost = sorted(k for k, v in got.items() if v is None)
        if lost:
            finding(f"{t}: textures not imported: {', '.join(lost)}")
            got = {k: v for k, v in got.items() if v is not None}
        if "BaseColor" in got:
            set_texture(got["BaseColor"], compression_for("BaseColor"), "basecolor_linear" not in faults)
        if "Normal" in got:
            set_texture(got["Normal"], compression_for("Normal"), False, flip_green="flip_green" in faults)
        if "ORM" in got:
            set_texture(got["ORM"], compression_for("ORM"), False)
        if "Emissive" in got:
            set_texture(got["Emissive"], compression_for("Emissive"), True)
        if "Height" in got:  # for parallax or displacement in the project's own materials; the master leaves it out
            set_texture(got["Height"], compression_for("Height"), False)
        sets[t] = got
        tex.update({(k if t == "main" else f"{t}/{k}"): v for k, v in got.items()})
    mel = unreal.MaterialEditingLibrary
    mis = {}
    masters = {}  # (vt, mode) -> master of the see-through variants, made when a slot needs it
    alpha = {}
    for m in JOB["meshes"]:
        alpha.update(m["expect"].get("alpha") or {})

    def parent(slot, vt):
        mode = (alpha.get(slot) or ["opaque"])[0]
        if mode == "opaque":
            return base_vt if vt and base_vt else base
        if (vt, mode) not in masters:
            masters[(vt, mode)] = master(defaults(vt=vt), vt=vt, mode=mode)
            eal.save_loaded_asset(masters[(vt, mode)], only_if_is_dirty=True)
        return masters[(vt, mode)]
    for m in JOB["meshes"]:
        for slot in m["expect"].get("slots", []):
            if slot in mis:
                continue
            name = "MI_" + (slot[2:] if slot.startswith("M_") else slot)
            path = f"{dest}/{name}"
            mi = unreal.load_asset(path) if eal.does_asset_exist(path) else tools.create_asset(
                name, dest, unreal.MaterialInstanceConstant, unreal.MaterialInstanceConstantFactoryNew())
            mel.set_material_instance_parent(mi, parent(slot, slot_texset(slot, sets) in udim and bool(base_vt)))
            if (alpha.get(slot) or ["opaque"])[0] == "mask":  # the master clips at 0.5; another cutoff is an override
                cut = float(alpha[slot][1])
                ov = unreal.MaterialInstanceBasePropertyOverrides()
                ov.set_editor_property("override_opacity_mask_clip_value", abs(cut - 0.5) > 1e-6)
                ov.set_editor_property("opacity_mask_clip_value", cut)
                mi.set_editor_property("base_property_overrides", ov)
            mine = sets.get(slot_texset(slot, sets)) or {}
            for p in ("BaseColor", "Normal", "ORM", "Emissive"):
                t = mine.get(p)
                if p == "Normal" and "no_normal" in faults:
                    t = dflt["T_VB_Default_Normal"]
                if t is not None:
                    mel.set_material_instance_texture_parameter_value(mi, p, t)
            strength = (JOB.get("scales") or {}).get(slot_texset(slot, sets) or "main", {}).get("emission")
            if mine.get("Emissive") is not None and strength:
                mel.set_material_instance_scalar_parameter_value(mi, "EmissiveStrength", float(strength))
            mis[slot] = mi
    for m in JOB["meshes"]:
        sm = unreal.load_asset(f"{dest}/{m['name']}")
        if sm is None:
            continue
        for i, st in enumerate(sm.get_editor_property("static_materials")):
            slot = str(st.get_editor_property("material_slot_name"))
            mi = mis.get(slot) or (list(mis.values())[i] if i < len(mis) else None)
            if mi is not None:
                sm.set_material(i, mi)
    return mis, tex


# ---------------------------------------------------------------- checks
def check_textures(tex, faults):
    want = WANT
    vals = {}
    udim = JOB.get("udim") or {}
    for k, t in tex.items():
        comp = str(t.get_editor_property("compression_settings")).split(".")[-1].upper()
        srgb = bool(t.get_editor_property("srgb"))
        flip = bool(t.get_editor_property("flip_green_channel"))
        vals[k] = {"compression": comp, "srgb": srgb, "flip_green": flip}
        if (k.split("/")[0] if "/" in k else "main") in udim:
            vt = bool(t.get_editor_property("virtual_texture_streaming"))
            vals[k]["virtual"] = vt
            if not vt:
                finding(f"{k}: UDIM texture is not virtual: its tiles are lost (virtual textures on in the project?)")
        _, ws = want[k.split("/")[-1]]
        wc = compression_for(k.split("/")[-1])
        if wc and wc not in comp:
            finding(f"{k}: compression {comp}, expected {wc}")
        if not faults and srgb != ws:
            finding(f"{k}: sRGB {srgb}, expected {ws}")
    REPORT["meta"]["values"]["textures"] = vals


def check_mesh(m, dest, mis, world, eas):
    name, ex = m["name"], m["expect"]
    sm = unreal.load_asset(f"{dest}/{name}")
    v = REPORT["meta"]["values"].setdefault(name, {})  # lightmaps() may have recorded its part
    if sm is None:
        finding(f"{name}: not imported")
        return
    bb = sm.get_bounding_box()
    got = [[bb.min.x, bb.min.y, bb.min.z], [bb.max.x, bb.max.y, bb.max.z]]
    lo, hi = ex["bbox"]
    want = [[lo[0] * 100, -hi[1] * 100, lo[2] * 100], [hi[0] * 100, -lo[1] * 100, hi[2] * 100]]
    v["bbox_cm"] = got
    if far_off(got[0], want[0], TOL_CM) or far_off(got[1], want[1], TOL_CM):
        finding(f"{name}: bounds {got}, expected {want} (cm)")
    v["tris"] = sm.get_num_triangles(0)
    if JOB.get("nanite") and hasattr(sm, "get_num_nanite_triangles"):  # LOD 0 is then Nanite's reduced fallback
        v["fallback_tris"], v["tris"] = v["tris"], sm.get_num_nanite_triangles()
    if v["tris"] != ex["tris"]:
        finding(f"{name}: {v['tris']} triangles, expected {ex['tris']}")
    v["uvs"] = sm.get_num_tex_coords(0)
    if v["uvs"] != ex["uvs"]:
        finding(f"{name}: {v['uvs']} UV channels, expected {ex['uvs']}")
    check_lods(sm, name, ex, v)
    check_nanite(sm, name, v)
    slots = []
    for st in sm.get_editor_property("static_materials"):
        mi = st.get_editor_property("material_interface")
        slots.append([str(st.get_editor_property("material_slot_name")), mi.get_name() if mi else None])
    v["slots"] = slots
    v["blend_modes"] = {}
    for slot_name, mi_name in slots:
        want_mi = mis.get(slot_name)
        if want_mi is None or mi_name != want_mi.get_name():
            finding(f"{name}: slot {slot_name} has {mi_name}")
        else:  # the master behind the instance carries the blend mode
            par = want_mi.get_editor_property("parent")
            got = str(par.get_editor_property("blend_mode")).split(".")[-1].upper() if par else "none"
            v["blend_modes"][slot_name] = got
            if slot_name in (ex.get("alpha") or {}):
                want_bm = "MASKED" if ex["alpha"][slot_name][0] == "mask" else "TRANSLUCENT"
                if want_bm not in got:
                    finding(f"{name}: slot {slot_name} blend mode {got}, expected {want_bm}")
    # sockets: Unreal names a socket after the part behind SOCKET_
    socks = {str(s.get_editor_property("socket_name")): s for s in sm.get_sockets_by_tag("")}
    v["sockets"] = {}
    for sname, pos in ex.get("sockets", {}).items():
        short = sname[7:] if sname.startswith("SOCKET_") else sname
        s = sm.find_socket(short)
        if s is None:
            finding(f"{name}: socket {short} missing (sockets: {sorted(socks)})")
            continue
        loc = s.get_editor_property("relative_location")
        v["sockets"][short] = bl_pt(loc)
        if far_off([loc.x, loc.y, loc.z], [pos[0] * 100, -pos[1] * 100, pos[2] * 100], TOL_CM):
            finding(f"{name}: socket {short} at {bl_pt(loc)}, expected {pos}")
    extra = sorted(set(socks) - {s[7:] if s.startswith("SOCKET_") else s for s in ex.get("sockets", {})})
    if extra:
        finding(f"{name}: unexpected sockets {extra}")
    # collision: convex count from the body setup, placement from traces along the axis lines through the pivot
    bs = sm.get_editor_property("body_setup")
    n_convex = len(bs.get_editor_property("agg_geom").get_editor_property("convex_elems")) if bs else 0
    v["convex"] = n_convex
    if n_convex != len(ex.get("collision", {})):
        finding(f"{name}: {n_convex} convex collision bodies, expected {len(ex.get('collision', {}))}")
    install = mat4(m["install"])
    actor = eas.spawn_actor_from_class(unreal.StaticMeshActor, unreal.Vector(0, 0, 0))
    actor.static_mesh_component.set_static_mesh(sm)
    actor.set_actor_transform(ue_transform(install), False, False)
    span = max(max(abs(c) for c in ex["bbox"][0] + ex["bbox"][1]), 0.1) * 4 + 1.0
    inv = inv_rigid(install)
    v["rays"] = {}
    for body, want in ex.get("collision", {}).items():
        centre = want.get("center", [0.0, 0.0, 0.0])
        got_rays = {}
        for ax, (k, sign) in {"+x": (0, 1), "-x": (0, -1), "+y": (1, 1), "-y": (1, -1), "+z": (2, 1),
                              "-z": (2, -1)}.items():
            a, b = list(centre), list(centre)
            a[k], b[k] = sign * span, -sign * span
            hit = unreal.SystemLibrary.line_trace_single(world, ue_pt(apply(install, a)), ue_pt(apply(install, b)),
                                                         unreal.TraceTypeQuery.TRACE_TYPE_QUERY1, False, [],
                                                         unreal.DrawDebugTrace.NONE, True)
            got_rays[ax] = None if hit is None else round(apply(inv, bl_pt(hit.to_tuple()[4]))[k], 5)
            d = want["rays"].get(ax)
            if (d is None) != (got_rays[ax] is None) or (d is not None and abs(got_rays[ax] - d) * 100 > TOL_RAY_CM):
                finding(f"{name}: collision {body} ray {ax} hits {got_rays[ax]}, expected {d}")
        v["rays"][body] = got_rays
    # pose: parts of a later rigid group turn 90 degrees about their pivot's X axis; sockets must follow
    first_group = JOB["meshes"][0].get("group")
    if m.get("group") != first_group and ex.get("sockets"):
        posed = mul(install, rot_x(90.0))
        actor.set_actor_transform(ue_transform(posed), False, False)
        out = {}
        for sname, pos in ex["sockets"].items():
            short = sname[7:] if sname.startswith("SOCKET_") else sname
            got = bl_pt(actor.static_mesh_component.get_socket_location(short))
            want_w = apply(posed, pos)
            out[short] = {"got": [round(x, 5) for x in got], "want": [round(x, 5) for x in want_w]}
            if far_off(got, want_w, TOL_CM / 100.0):
                finding(f"{name}: posed socket {short} at {got}, expected {want_w}")
        REPORT["posed"][name] = out
    eas.destroy_actor(actor)


# ---------------------------------------------------------------- renders
def write_f32(path, w, h, pixels):
    a = array.array("f")
    for p in pixels:
        a.extend((p.r, p.g, p.b, p.a))
    with open(path, "wb") as f:
        f.write(struct.pack("<4sIII", b"VBF1", w, h, 4))
        f.write(a.tobytes())


def read_raw(world, rt):
    """The render target's float pixels as rendered. normalize=False: by default Unreal divides an image whose
    maximum exceeds 1 by that maximum, so one metal highlight (14x under the 'spec' light) dims the whole image and
    the light ratios between images break."""
    return unreal.RenderingLibrary.read_render_target_raw(world, rt, False)


def place(eas, sm, m):
    """An actor with the mesh at its install transform for the captures, LOD0 forced: Blender's references show the
    export mesh itself, Unreal would pick the LOD by the screen size it computes for the capture view."""
    a = eas.spawn_actor_from_class(unreal.StaticMeshActor, unreal.Vector(0, 0, 0))
    a.static_mesh_component.set_static_mesh(sm)
    a.static_mesh_component.set_forced_lod_model(1)  # 1 = LOD0 (0: automatic)
    a.set_actor_transform(ue_transform(mat4(m["install"])), False, False)
    return a


def render(dest, world, eas):
    res = int(JOB["res"])
    nanite_capture_fallback(dest)  # after the meta check: that reads the asset as imported
    actors = [place(eas, unreal.load_asset(f"{dest}/{m['name']}"), m) for m in JOB["meshes"]]
    unreal.AutomationLibrary.finish_loading_before_screenshot()
    rt = unreal.RenderingLibrary.create_render_target2d(world, res, res, unreal.TextureRenderTargetFormat.RTF_RGBA32F)
    images = {}
    for view in JOB["views"]:
        c, f, u, size = view["center"], view["forward"], view["up"], view["size"]
        dist = size * 4 + 2.0
        cam_pos = [c[i] - f[i] * dist for i in range(3)]
        cap = eas.spawn_actor_from_class(unreal.SceneCapture2D, ue_pt(cam_pos),
                                         unreal.MathLibrary.make_rot_from_xz(ue_dir(f), ue_dir(u)))
        cc = cap.capture_component2d
        cc.texture_target = rt
        cc.capture_source = unreal.SceneCaptureSource.SCS_SCENE_COLOR_HDR
        cc.projection_type = unreal.CameraProjectionMode.ORTHOGRAPHIC
        cc.ortho_width = size * 100.0
        pp = cc.get_editor_property("post_process_settings")
        pp.set_editor_property("override_auto_exposure_method", True)
        pp.set_editor_property("auto_exposure_method", unreal.AutoExposureMethod.AEM_MANUAL)
        pp.set_editor_property("override_auto_exposure_bias", True)
        pp.set_editor_property("auto_exposure_bias", 0.0)
        cc.set_editor_property("post_process_settings", pp)
        cc.post_process_blend_weight = 1.0
        images[view["name"]] = {}
        for light, travel in view["lights"].items():
            sun = eas.spawn_actor_from_class(unreal.DirectionalLight, unreal.Vector(0, 0, 0),
                                             unreal.MathLibrary.make_rot_from_x(ue_dir(travel)))
            cc.capture_scene()
            px = read_raw(world, rt)
            fn = f"{view['name']}_{light}.f32"
            write_f32(os.path.join(OUT, fn), res, res, px)
            images[view["name"]][light] = fn
            eas.destroy_actor(sun)
        eas.destroy_actor(cap)
    for a in actors:
        eas.destroy_actor(a)
    REPORT["images"] = {"deferred": images}


# ---------------------------------------------------------------- channel passes (spec 17 'channels')
CH_PASSES = ("one", "basecolor", "normal", "roughness", "metallic", "ao")
CH_WEIGHTS = {p: "W_" + p for p in CH_PASSES}


def channel_master(dflt, vt=False):
    """M_VB_Channels: unlit, Emissive = sum of weight x channel: 1, BaseColor, the world normal (the imported normal
    map through the mesh's tangents) as n * 0.5 + 0.5, ORM G / B / R. One weight at 1 per pass. vt: M_VB_Channels_VT
    with virtual samplers (UDIM sets)."""
    name = "M_VB_Channels_VT" if vt else "M_VB_Channels"
    path = f"{ROOT}/{name}"
    if eal.does_asset_exist(path):
        return unreal.load_asset(path)
    mel = unreal.MaterialEditingLibrary
    m = tools.create_asset(name, ROOT, unreal.Material, unreal.MaterialFactoryNew())
    m.set_editor_property("shading_model", unreal.MaterialShadingModel.MSM_UNLIT)

    def node(cls, x, y, **props):
        e = mel.create_material_expression(m, cls, x, y)
        for k, v in props.items():
            e.set_editor_property(k, v)
        return e
    bc = node(unreal.MaterialExpressionTextureSampleParameter2D, -900, 0, parameter_name="BaseColor",
              sampler_type=sampler("COLOR", vt), texture=dflt["T_VB_Default_Color"])
    nm = node(unreal.MaterialExpressionTextureSampleParameter2D, -900, 300, parameter_name="Normal",
              sampler_type=sampler("NORMAL", vt), texture=dflt["T_VB_Default_Normal"])
    orm = node(unreal.MaterialExpressionTextureSampleParameter2D, -900, 600, parameter_name="ORM",
               sampler_type=sampler("MASKS", vt), texture=dflt["T_VB_Default_ORM"])
    tr = node(unreal.MaterialExpressionTransform, -600, 300,
              transform_source_type=unreal.MaterialVectorCoordTransformSource.TRANSFORMSOURCE_TANGENT,
              transform_type=unreal.MaterialVectorCoordTransform.TRANSFORM_WORLD)
    mel.connect_material_expressions(nm, "RGB", tr, "")
    half = node(unreal.MaterialExpressionMultiply, -450, 300, const_b=0.5)
    mel.connect_material_expressions(tr, "", half, "A")
    enc = node(unreal.MaterialExpressionAdd, -300, 300, const_b=0.5)
    mel.connect_material_expressions(half, "", enc, "A")
    one = node(unreal.MaterialExpressionConstant, -450, -200, r=1.0)
    sources = {"one": (one, ""), "basecolor": (bc, "RGB"), "normal": (enc, ""), "roughness": (orm, "G"),
               "metallic": (orm, "B"), "ao": (orm, "R")}
    total = None
    for i, p in enumerate(CH_PASSES):
        w = node(unreal.MaterialExpressionScalarParameter, -450, 900 + 150 * i, parameter_name=CH_WEIGHTS[p],
                 default_value=0.0)
        mul = node(unreal.MaterialExpressionMultiply, -150, 150 * i)
        src, out = sources[p]
        mel.connect_material_expressions(src, out, mul, "A")
        mel.connect_material_expressions(w, "", mul, "B")
        if total is None:
            total = mul
        else:
            add = node(unreal.MaterialExpressionAdd, 0, 150 * i)
            mel.connect_material_expressions(total, "", add, "A")
            mel.connect_material_expressions(mul, "", add, "B")
            total = add
    mel.connect_material_property(total, "", unreal.MaterialProperty.MP_EMISSIVE_COLOR)
    mel.recompile_material(m)
    return m


def render_channels(dest, world, eas, chm, tex, chm_vt=None):
    """Each view once per channel pass with the substitute material on every slot (no lights: unlit); linear
    .f32 like the light renders. The material check's own instances stay assigned afterwards."""
    mel = unreal.MaterialEditingLibrary
    res = int(JOB["res"])
    sets = {}
    for key, t in tex.items():
        ts, k = key.split("/", 1) if "/" in key else ("main", key)
        sets.setdefault(ts, {})[k] = t
    mics, actors = {}, []
    for m in JOB["meshes"]:
        sm = unreal.load_asset(f"{dest}/{m['name']}")
        if sm is None:
            continue
        a = place(eas, sm, m)
        for i, st in enumerate(sm.get_editor_property("static_materials")):
            slot = str(st.get_editor_property("material_slot_name"))
            if slot not in mics:
                path = f"{dest}/VBChannels/MIC_{slot}"  # the verify project keeps them between runs
                mi = unreal.load_asset(path) if eal.does_asset_exist(path) else tools.create_asset(
                    "MIC_" + slot, f"{dest}/VBChannels", unreal.MaterialInstanceConstant,
                    unreal.MaterialInstanceConstantFactoryNew())
                mel.set_material_instance_parent(mi, chm_vt if slot_texset(slot, sets) in (JOB.get("udim") or {})
                                                 and chm_vt else chm)
                for k, t in (sets.get(slot_texset(slot, sets)) or {}).items():
                    if k in ("BaseColor", "Normal", "ORM"):
                        mel.set_material_instance_texture_parameter_value(mi, k, t)
                mics[slot] = mi
            a.static_mesh_component.set_material(i, mics[slot])
        actors.append(a)
    rt = unreal.RenderingLibrary.create_render_target2d(world, res, res, unreal.TextureRenderTargetFormat.RTF_RGBA32F)
    images = {}
    for view in JOB["views"]:
        c, f, u, size = view["center"], view["forward"], view["up"], view["size"]
        cam_pos = [c[i] - f[i] * (size * 4 + 2.0) for i in range(3)]
        cap = eas.spawn_actor_from_class(unreal.SceneCapture2D, ue_pt(cam_pos),
                                         unreal.MathLibrary.make_rot_from_xz(ue_dir(f), ue_dir(u)))
        cc = cap.capture_component2d
        cc.texture_target = rt
        cc.capture_source = unreal.SceneCaptureSource.SCS_SCENE_COLOR_HDR
        cc.projection_type = unreal.CameraProjectionMode.ORTHOGRAPHIC
        cc.ortho_width = size * 100.0
        pp = cc.get_editor_property("post_process_settings")
        pp.set_editor_property("override_auto_exposure_method", True)
        pp.set_editor_property("auto_exposure_method", unreal.AutoExposureMethod.AEM_MANUAL)
        pp.set_editor_property("override_auto_exposure_bias", True)
        pp.set_editor_property("auto_exposure_bias", 0.0)
        cc.set_editor_property("post_process_settings", pp)
        cc.post_process_blend_weight = 1.0
        images[view["name"]] = {}
        for p in CH_PASSES:
            for mi in mics.values():
                for q in CH_PASSES:
                    mel.set_material_instance_scalar_parameter_value(mi, CH_WEIGHTS[q], 1.0 if q == p else 0.0)
                mel.update_material_instance(mi)
            unreal.AutomationLibrary.finish_loading_before_screenshot()
            cc.capture_scene()
            px = read_raw(world, rt)
            fn = f"{view['name']}_ch_{p}.f32"
            write_f32(os.path.join(OUT, fn), res, res, px)
            images[view["name"]][p] = fn
        eas.destroy_actor(cap)
    for a in actors:
        eas.destroy_actor(a)
    REPORT["channels"] = {"deferred": images}


# ---------------------------------------------------------------- jointed props
# thresholds: same as skelcheck.py (metres there, here centimetres)
SK_HEAD_CM = 0.1       # bone head
SK_POSE_CM = 0.1       # translation of a sampled motion
SK_POSE_DEG = 0.5      # rotation of a sampled motion
SK_SCALE_TOL = 0.01    # scale of the root's reference pose
SK_FRAME_TOL = 1.0     # clip length, in frames


POSE_GAPS = []   # what kept the pose check from running (an API or an import setting this build lacks)


def set_props(obj, **props):
    """set_editor_property for each; the names this Unreal build lacks come back (they are no failure of the import)."""
    missing = []
    for k, v in props.items():
        try:
            obj.set_editor_property(k, v)
        except Exception:  # noqa: BLE001 - an Interchange property of another engine version
            missing.append(k)
    return missing


def vb_import_file(path, dest, skeleton=None):
    """Interchange import of one skeletal file into dest: the SK_ file brings the skeletal mesh, its skeleton and a
    Physics Asset; with `skeleton` the file is an AS_ file whose animations play on that skeleton
    (import_only_animations)."""
    pl = pipeline()
    missing = set_props(pl.mesh_pipeline, import_static_meshes=False, import_skeletal_meshes=skeleton is None,
                        create_physics_asset=skeleton is None)
    common = getattr(pl, "common_skeletal_meshes_and_animations_properties", None)
    if skeleton is not None and common is not None:
        missing += set_props(common, import_only_animations=True, skeleton=skeleton)
    elif skeleton is not None:
        missing.append("common_skeletal_meshes_and_animations_properties")
    if missing:
        REPORT.setdefault("notes", []).append(f"{os.path.basename(path)}: no pipeline property {sorted(set(missing))}")
        if skeleton is not None:   # the animation import could not be set up: the poses cannot be trusted
            POSE_GAPS.append(f"{os.path.basename(path)} pipeline")
    src = unreal.InterchangeManager.create_source_data(path)
    p = unreal.ImportAssetParameters()
    p.is_automated = True
    if hasattr(p, "replace_existing"):
        p.replace_existing = True
    p.override_pipelines.append(unreal.SoftObjectPath(pl.get_path_name()))
    unreal.InterchangeManager.get_interchange_manager_scripted().import_asset(dest, src, p)


def quat_matrix(q):
    """unreal.Quat -> 3x3 (rows); the axes it turns the basis into."""
    x, y, z, w = q.x, q.y, q.z, q.w
    n = math.sqrt(x * x + y * y + z * z + w * w) or 1.0
    x, y, z, w = x / n, y / n, z / n, w / n
    return [[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
            [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
            [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]]


def transform_matrix(t, scaled=False):
    """unreal.Transform -> 4x4 (rows), centimetres: rigid, or with `scaled` its scale in the rotation columns."""
    r, tr = quat_matrix(t.rotation), t.translation
    if scaled:
        s = (t.scale3d.x, t.scale3d.y, t.scale3d.z)
        r = [[r[i][j] * s[j] for j in range(3)] for i in range(3)]
    return [r[0] + [tr.x], r[1] + [tr.y], r[2] + [tr.z], [0.0, 0.0, 0.0, 1.0]]


def ue_motion(m):
    """Blender motion (rigid 4x4 in metres) in Unreal's axes: y mirrored (conjugation), translation x 100."""
    c = (1.0, -1.0, 1.0)
    return [[c[i] * c[j] * m[i][j] for j in range(3)] + [c[i] * m[i][3] * 100.0] for i in range(3)] + [[0, 0, 0, 1.0]]


def turn_deg(a, b):
    """Angle (degrees) of the rotation taking a to b."""
    r = [[sum(a[k][i] * b[k][j] for k in range(3)) for j in range(3)] for i in range(3)]
    return math.degrees(math.acos(max(-1.0, min(1.0, (r[0][0] + r[1][1] + r[2][2] - 1.0) / 2.0))))


def match_clip(action, names):
    """skelcheck.match_clip (standalone copy): exact, else the longest name it starts with, else one it ends with after
    an importer's 'Armature|' prefix. None when nothing fits."""
    if action in names:
        return action
    pre = [n for n in names if action.startswith(n)]
    if pre:
        return max(pre, key=len)
    suf = [n for n in names if action.endswith("|" + n)]
    return max(suf, key=len) if suf else None


def find_sequence(dest, name, a):
    """The imported animation of a clip: <dest>/<file stem>, else an AnimSequence of dest named after the clip."""
    asset = unreal.load_asset(f"{dest}/{os.path.splitext(a['file'])[0]}")
    if asset is not None:
        return asset
    want = a.get("name", name)   # the action's name; the other clips' names keep Crate_Open_Fast from being Crate_Open
    names = [want, *[o["name"] for o in (JOB.get("animations") or {}).values() if o.get("name") != want]]
    for path in eal.list_assets(dest, True, False):
        stem = str(path).rsplit("/", 1)[-1].split(".")[0]
        stem = stem[3:] if stem.startswith("AS_") else stem
        if match_clip(stem, names) == want:
            asset = unreal.load_asset(str(path))
            if asset is not None and asset.get_class().get_name() == "AnimSequence":
                return asset
    return None


def make_sockets(sm, skel, bones):
    """The job's sockets on the skeletal mesh (bone, location in the bone's space), read back; the names found."""
    found = []
    for sname, s in sorted((skel.get("sockets") or {}).items()):
        short = sname[7:] if sname.startswith("SOCKET_") else sname
        mat = mat4(s["matrix"])
        local = [mat[0][3], mat[1][3], mat[2][3]]
        if s.get("bone") in bones:   # in the bone's space
            local = apply(inv_rigid(mat4(bones[s["bone"]]["rest"])), local)
        try:
            sock = unreal.new_object(unreal.SkeletalMeshSocket, outer=sm)
            try:
                sock.set_editor_property("socket_name", short)
            except Exception as e:  # noqa: BLE001 - UE 5.9: SocketName is read-only to Python, nothing names one
                if "read-only" not in str(e):
                    raise
                warn(f"sockets unavailable: {unreal.SkeletalMeshSocket.__name__}.socket_name is read-only from "
                     f"Python in this build; {len(skel['sockets'])} socket(s) stay in the manifest, not checked")
                return found
            if hasattr(sock, "set_socket_parent"):
                sock.set_socket_parent(sm, s["bone"] or "")
            else:
                sock.set_editor_property("bone_name", s["bone"] or "")
            sock.set_editor_property("relative_location", ue_pt(local))
            sm.add_socket(sock)
            got = sm.find_socket(short)
            loc = got.get_editor_property("relative_location")
        except Exception as e:  # noqa: BLE001 - reported
            finding(f"{sm.get_name()}: socket {short} not created ({type(e).__name__}: {e})"[:300])
            continue
        want = ue_pt(local)
        if far_off([loc.x, loc.y, loc.z], [want.x, want.y, want.z], SK_HEAD_CM):
            finding(f"{sm.get_name()}: socket {short} at {bl_pt(loc)}, expected {local}")
        found.append(short)
    return found


def reference_world(skeleton):
    """{bone: 4x4 (cm) in the reference pose of a Skeleton, its world scale kept (the root's scale check reads it: a
    file in metres gives the root bone a scale of 100)} through AnimPoseExtensions; None when this build lacks the
    API."""
    ape = unreal.AnimPoseExtensions
    if not (hasattr(ape, "get_reference_pose") and hasattr(ape, "get_bone_pose") and hasattr(ape, "get_bone_names")):
        return None
    ref = ape.get_reference_pose(skeleton)
    return {str(n): transform_matrix(ape.get_bone_pose(ref, n, unreal.AnimPoseSpaces.WORLD), scaled=True)
            for n in ape.get_bone_names(ref)}


def bone_count(sm):
    """Bones of a skeletal mesh's skeleton without the pose API (0 when even that is missing)."""
    try:
        return len(sm.get_editor_property("skeleton").get_editor_property("bone_tree"))
    except Exception:  # noqa: BLE001 - not exposed in this build
        return 0


def check_skeletal(m, dest):
    skel, anims = JOB["skeleton"], JOB.get("animations") or {}
    name, bones, root = skel["mesh"], skel["bones"], skel["root"]
    v = REPORT["meta"]["values"].setdefault(name, {})
    v.update(bones=0, clips={}, physics_asset=None, sockets=[], poses="unavailable")
    sm = unreal.load_asset(f"{dest}/{name}")
    if sm is None:
        finding(f"{name}: not imported")
        return
    pa = sm.get_editor_property("physics_asset")
    v["physics_asset"] = pa is not None
    if pa is None:
        finding(f"{name}: no Physics Asset")
    ex = m["expect"]   # triangles and material slots of the skinned mesh (frame, UVs and tangents are not checked here)
    if hasattr(sm, "get_num_triangles"):
        v["tris"] = sm.get_num_triangles(0)
        if v["tris"] != ex["tris"]:
            finding(f"{name}: {v['tris']} triangles, expected {ex['tris']}")
    else:
        warn("tris unavailable: SkeletalMesh.get_num_triangles missing in this build")
    v["slots"] = [str(st.get_editor_property("material_slot_name")) for st in sm.get_editor_property("materials")]
    if v["slots"] != ex["slots"]:
        finding(f"{name}: material slots {v['slots']}, expected {ex['slots']}")
    seqs = {c: find_sequence(dest, c, a) for c, a in anims.items()}
    ref = None
    try:   # the reference pose comes from the skeleton (UE 5.9: GetReferencePose takes a Skeleton)
        skeleton = sm.get_editor_property("skeleton")
        if skeleton is not None:
            ref = reference_world(skeleton)
    except Exception as e:  # noqa: BLE001 - the pose API differs between engine versions
        REPORT.setdefault("notes", []).append(f"pose API: {type(e).__name__}: {e}"[:300])
    api = ref is not None and not POSE_GAPS
    if ref is None:
        POSE_GAPS.append("pose API")
    if POSE_GAPS:   # the parent check and the poses need these: one finding, the result is 'warn'
        warn("poses unavailable: only bone count checked")
    if ref is None:
        v["bones"] = bone_count(sm)
        if v["bones"] != len(bones):
            finding(f"{name}: {v['bones']} bones, expected {len(bones)}")
    if ref is not None:
        v["bones"] = len(ref)
        for b, want in bones.items():
            if b not in ref:
                finding(f"{name}: bone {b}: missing")
                continue
            head = [ref[b][i][3] for i in range(3)]
            wp = ue_pt([want["rest"][3], want["rest"][7], want["rest"][11]])
            if far_off(head, [wp.x, wp.y, wp.z], SK_HEAD_CM):
                finding(f"{name}: bone {b}: rest head {bl_pt(unreal.Vector(*head))}, expected "
                        f"{[want['rest'][3], want['rest'][7], want['rest'][11]]}")
        for b in ref:
            if b not in bones:
                finding(f"{name}: bone {b}: not in the export")
        if root in ref:
            sc = max(math.sqrt(sum(ref[root][i][j] ** 2 for i in range(3))) for j in range(3))
            if abs(sc - 1.0) > SK_SCALE_TOL:
                finding(f"{name}: bone {root}: scale {sc:.0f}, expected 1")
    v["sockets"] = make_sockets(sm, skel, bones)
    for c, a in anims.items():
        seq = seqs[c]
        if seq is None:
            finding(f"{name}: clip {c}: missing")
            continue
        length = float(seq.get_play_length())
        v["clips"][c] = {"length": length, "loop": None}
        if abs(length - float(a["length"])) > SK_FRAME_TOL / float(a["fps"]):
            finding(f"{name}: clip {c}: {length:.3f} s, expected {float(a['length']):.3f} s")
        if api:
            check_poses(name, c, a, seq, ref)
    if api:
        v["poses"] = "checked"


def check_poses(name, c, a, seq, ref):
    ape = unreal.AnimPoseExtensions
    opts = unreal.AnimPoseEvaluationOptions()
    for t, bs in sorted(a["samples"].items()):
        pose = ape.get_anim_pose_at_time(seq, float(t), opts)
        for b, motion in bs.items():
            if b not in ref:
                continue
            # against the rest's rigid part: a scaled root is a finding of its own (check_skeletal)
            got = mul(transform_matrix(ape.get_bone_pose(pose, b, unreal.AnimPoseSpaces.WORLD)),
                      inv_rigid(unscaled(ref[b])))
            want = ue_motion(mat4(motion))
            deg = turn_deg(want, got)
            dist = math.sqrt(sum((got[i][3] - want[i][3]) ** 2 for i in range(3)))
            if deg > SK_POSE_DEG or dist > SK_POSE_CM:
                finding(f"{name}: clip {c} at {t} s: {b} off by {deg:.1f} deg, {dist / 100.0:.3f} m")


def main_skeletal(dest):
    skel, anims = JOB["skeleton"], JOB.get("animations") or {}
    m = JOB["meshes"][0]
    vb_import_file(os.path.join(JOB["export_dir"], m["file"]), dest)
    sm = unreal.load_asset(f"{dest}/{skel['mesh']}")
    skeleton = sm.get_editor_property("skeleton") if sm is not None else None
    for c, a in sorted(anims.items()):
        if skeleton is None:
            break
        vb_import_file(os.path.join(JOB["export_dir"], a["file"]), dest, skeleton)
    check_skeletal(m, dest)
    REPORT["meta"]["result"] = meta_result()
    if JOB.get("save"):
        eal.save_directory(dest, only_if_is_dirty=True, recursive=True)


def main():
    os.makedirs(OUT, exist_ok=True)
    dest = JOB["dest"]
    if JOB.get("skeleton"):   # a jointed prop: skeletal mesh and animations, meta only
        main_skeletal(dest)
        return
    dflt = defaults()
    base = master(dflt)
    chm = channel_master(dflt)
    shared = list(dflt.values()) + [base, chm]
    base_vt = chm_vt = None
    if JOB.get("udim"):  # UDIM sets: virtual textures, masters with virtual samplers
        if not unreal.SystemLibrary.get_console_variable_bool_value("r.VirtualTextures"):
            finding("UDIM needs virtual textures: Project Settings > Engine > Rendering > Virtual Textures > Enable "
                    "virtual texture support, then restart the editor")
        dvt = defaults(vt=True)
        base_vt, chm_vt = master(dvt, vt=True), channel_master(dvt, vt=True)
        shared += list(dvt.values()) + [base_vt, chm_vt]
    for a in shared:  # saved in every project: later runs need no material compile
        eal.save_loaded_asset(a, only_if_is_dirty=True)
    import_meshes(dest)
    lightmaps(dest)
    import_lods(dest)
    nanite_tangents(dest)
    mis, tex = materials(dest, base, base_vt)
    unreal.AutomationLibrary.finish_loading_before_screenshot()
    les = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)
    eas = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    if not JOB.get("save"):  # verify project: a fixed scratch map (the host deletes it before each run)
        les.new_level(f"{ROOT}/VerifyMap")
    world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()  # user project: transient
    check_textures(tex, JOB["faults"])
    for m in JOB["meshes"]:
        check_mesh(m, dest, mis, world, eas)
    REPORT["meta"]["result"] = meta_result()
    if JOB.get("render") and JOB.get("views"):
        render(dest, world, eas)
        try:
            render_channels(dest, world, eas, chm, tex, chm_vt)
        except Exception:  # the material check stands on its own; channels then fail with the reason
            REPORT["channels_error"] = traceback.format_exc()[-1500:]
    if JOB.get("save"):
        eal.save_directory(dest, only_if_is_dirty=True, recursive=True)
        eal.save_directory(ROOT, only_if_is_dirty=True, recursive=False)


try:
    main()
except Exception:
    REPORT["error"] = traceback.format_exc()[-2000:]
save_report()
