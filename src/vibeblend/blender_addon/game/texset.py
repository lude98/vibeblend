"""Texture sets: authored input maps (bound to a UV layout version), ORM packing and the game material.

Image names: T_<Asset>_<Map> for the texture set 'main', T_<Asset>_<texset>_<Map> for others.
Maps: BaseColor (sRGB), Normal (Non-Color, OpenGL: +green = +v), ORM (Non-Color: R occlusion, G roughness,
B metallic); optional Emissive (sRGB, times the material's emission strength) and Height (Non-Color, 0.5 = the low's
surface, 0 and 1 = -/+ height_m); Opacity (Non-Color, 1 = opaque) is only an input: merge packs it into the BaseColor's
alpha (pack_alpha)."""
import numpy as np

import bpy

from . import ledger, raster

MAPS = ("BaseColor", "Normal", "ORM", "Emissive", "Height", "Opacity")
COLORSPACE = {"BaseColor": "sRGB", "Normal": "Non-Color", "ORM": "Non-Color", "Emissive": "sRGB", "Height": "Non-Color",
              "Opacity": "Non-Color"}
GLTF_GROUP = "glTF Material Output"  # the glTF exporter reads occlusion from this group's 'Occlusion' input
DEFAULT_ROUGHNESS, DEFAULT_METALLIC = 0.5, 0.0


def image_name(asset, texset, map):
    return f"T_{asset.name}_{map}" if texset == "main" else f"T_{asset.name}_{texset}_{map}"


def set_authored(asset, texset, map, path, uv_hash):
    """Register a hand-made (or reference) map for texset, bound to the UV layout uv_hash; copied into the store."""
    if map not in MAPS:
        raise ValueError(f"map must be one of {MAPS}")
    L = ledger.current()
    h = L.store.put_file(path)
    L.asset(asset.uid).setdefault("authored_tex", {}).setdefault(texset, {})[map] = {"file": h, "uv": uv_hash}
    L.save()
    return h


def authored(asset, texset):
    return ledger.current().asset(asset.uid).get("authored_tex", {}).get(texset, {})


def _resample(arr, h, w):
    """Nearest-neighbour resize to (h, w)."""
    if arr.shape[:2] == (h, w):
        return arr
    ys = np.arange(h) * arr.shape[0] // h
    xs = np.arange(w) * arr.shape[1] // w
    return arr[ys][:, xs]


def assemble_orm(out_path, ao=None, orm=None, roughness=None, metallic=None, size=(1024, 1024)):
    """ORM (paths of PNGs, each optional) at the resolution of the first given of ao, orm, roughness, metallic (else
    size = (w, h)): R = baked AO (else 1), G/B = roughness/metallic from the authored ORM, else from the baked
    roughness/metallic maps, else the constants."""
    first = next((p for p in (ao, orm, roughness, metallic) if p), None)
    if first:
        h, w = raster.load(first).shape[:2]
    else:
        w, h = size
    chan = lambda p, c: _resample(raster.load(p), h, w)[..., c]  # noqa: E731
    r = chan(ao, 0) if ao else np.ones((h, w), dtype=np.float32)
    g = chan(orm, 1) if orm else chan(roughness, 0) if roughness else np.full((h, w), DEFAULT_ROUGHNESS, np.float32)
    b = chan(orm, 2) if orm else chan(metallic, 0) if metallic else np.full((h, w), DEFAULT_METALLIC, np.float32)
    return raster.save(out_path, np.stack([r, g, b, np.ones_like(r)], axis=-1), bits=8)


def has_alpha(path):
    """True when the PNG at path has a texel with alpha below 1."""
    a = raster.load(path)
    return a.ndim == 3 and a.shape[2] == 4 and float(a[..., 3].min()) < 1.0


def pack_alpha(base_path, opacity_path, out_path):
    """BaseColor (RGB or RGBA PNG) with its alpha set to the Opacity map (one channel; None = 1: authored alpha is
    dropped) -> RGBA PNG at out_path, at the BaseColor's resolution. The colour channels stay as they are."""
    base = raster.load(base_path)
    h, w = base.shape[:2]
    rgb = base[..., :3] if base.ndim == 3 else np.repeat(base[..., None], 3, axis=-1)
    a = _resample(raster.load(opacity_path), h, w)[..., 0] if opacity_path else np.ones((h, w), np.float32)
    return raster.save(out_path, np.concatenate([rgb, a[..., None]], axis=-1).astype(np.float32), bits=8)


def _gltf_group():
    ng = bpy.data.node_groups.get(GLTF_GROUP)
    if ng is None:
        ng = bpy.data.node_groups.new(GLTF_GROUP, "ShaderNodeTree")
        occ = ng.interface.new_socket("Occlusion", in_out="INPUT", socket_type="NodeSocketFloat")
        occ.default_value = 1.0
        ng.nodes.new("NodeGroupInput")
    return ng


def game_material(asset, texset, emission=1.0, height_m=None, images=None, alpha=None):
    """M_<Asset>_<texset>: Principled BSDF fed by the texture set's images that exist: BaseColor (sRGB) -> Base
    Color; Normal (Non-Color) -> Normal Map node (tangent, UVMap) -> Normal; ORM (Non-Color) -> Separate Color:
    G -> Roughness, B -> Metallic, R -> 'glTF Material Output'.Occlusion; Emissive (sRGB) -> Emission Color with
    Emission Strength = emission (the glTF exporter writes emissive_strength). Height (Non-Color) gets an image node
    without links (the normal map carries the relief; engines read it for parallax) and height_m as the material's
    'vb_height_m'. images: the image names to use (merge: those of this run), None for all that exist. Rebuilt on
    every call (derived data). alpha = (mode, cutoff): 'blend' links the BaseColor's Alpha to the BSDF (render method
    BLENDED), 'mask' sends it through LESS_THAN cutoff and 1 - x (the pattern the glTF exporter writes as alphaMode
    MASK with alphaCutoff; DITHERED); else no Alpha link (DITHERED)."""
    name = f"M_{asset.name}_{texset}"
    mat = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    mat.use_nodes = True
    mat["vb_gen"] = True
    nt = mat.node_tree
    nt.nodes.clear()
    links = nt.links
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    out.location = (400, 0)
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    def image_node(map, y):
        img = bpy.data.images.get(image_name(asset, texset, map))
        if img is None or (images is not None and img.name not in images):
            return None
        img.colorspace_settings.name = COLORSPACE[map]
        n = nt.nodes.new("ShaderNodeTexImage")
        n.image, n.label, n.location = img, map, (-700, y)
        return n

    base = image_node("BaseColor", 300)
    if base is not None:
        links.new(base.outputs["Color"], bsdf.inputs["Base Color"])
    mode, cutoff = alpha if alpha else ("opaque", 0.5)
    if hasattr(mat, "surface_render_method"):
        mat.surface_render_method = "BLENDED" if mode == "blend" else "DITHERED"
    if base is not None and mode == "blend":
        links.new(base.outputs["Alpha"], bsdf.inputs["Alpha"])
    elif base is not None and mode == "mask":
        lt = nt.nodes.new("ShaderNodeMath")
        lt.operation, lt.location = "LESS_THAN", (-400, 500)
        lt.inputs[1].default_value = float(cutoff)
        inv = nt.nodes.new("ShaderNodeMath")
        inv.operation, inv.location = "SUBTRACT", (-200, 500)
        inv.inputs[0].default_value = 1.0
        links.new(base.outputs["Alpha"], lt.inputs[0])
        links.new(lt.outputs[0], inv.inputs[1])
        links.new(inv.outputs[0], bsdf.inputs["Alpha"])
    orm = image_node("ORM", 0)
    if orm is not None:
        sep = nt.nodes.new("ShaderNodeSeparateColor")
        sep.mode, sep.location = "RGB", (-400, 0)
        links.new(orm.outputs["Color"], sep.inputs["Color"])
        links.new(sep.outputs["Green"], bsdf.inputs["Roughness"])
        links.new(sep.outputs["Blue"], bsdf.inputs["Metallic"])
        grp = nt.nodes.new("ShaderNodeGroup")
        grp.node_tree, grp.location = _gltf_group(), (100, -350)
        links.new(sep.outputs["Red"], grp.inputs["Occlusion"])
    nimg = image_node("Normal", -300)
    if nimg is not None:
        nm = nt.nodes.new("ShaderNodeNormalMap")
        nm.space, nm.uv_map, nm.location = "TANGENT", "UVMap", (-400, -300)
        links.new(nimg.outputs["Color"], nm.inputs["Color"])
        links.new(nm.outputs["Normal"], bsdf.inputs["Normal"])
    emit = image_node("Emissive", -600)
    if emit is not None:
        links.new(emit.outputs["Color"], bsdf.inputs["Emission Color"])
        bsdf.inputs["Emission Strength"].default_value = float(emission)
    if "vb_height_m" in mat:
        del mat["vb_height_m"]
    if image_node("Height", -900) is not None and height_m:
        mat["vb_height_m"] = float(height_m)
    return mat
