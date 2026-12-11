"""Detect (and where safe, auto-fix) outdated Blender API usage before running code.

LLMs are mostly trained on Blender 2.8-4.x code. These rules were derived from
diffing the real RNA of Blender 4.2 / 4.5 / 5.0 / 5.2 / 5.3 (see tools/rna_diff.py)
plus the well known 4.0/4.1 breaking changes.

Each rule: (regex, replacement-or-None, hint, min_version, max_version)
 - replacement != None  -> auto-fixed silently, reported in one short line
 - replacement == None  -> only reported as a hint when the code fails
"""
import re

import bpy

V = bpy.app.version

_PRINCIPLED_RENAMES = {
    "Subsurface": "Subsurface Weight",
    "Specular": "Specular IOR Level",
    "Transmission": "Transmission Weight",
    "Clearcoat": "Coat Weight",
    "Clearcoat Roughness": "Coat Roughness",
    "Clearcoat Normal": "Coat Normal",
    "Sheen": "Sheen Weight",
    "Emission": "Emission Color",
}

RULES = []


def rule(pattern, repl, hint, vmin=(0, 0, 0), vmax=(99, 0, 0), flags=0):
    RULES.append((re.compile(pattern, flags), repl, hint, vmin, vmax))


# --- render engine id (4.2-4.5 EEVEE_NEXT, 5.0+ EEVEE)
rule(r"(['\"])BLENDER_EEVEE_NEXT\1", r"\1BLENDER_EEVEE\1", "engine id is 'BLENDER_EEVEE' in 5.x", (5, 0, 0))
rule(r"(['\"])BLENDER_EEVEE\1(?!_)", r"\1BLENDER_EEVEE_NEXT\1", "engine id is 'BLENDER_EEVEE_NEXT' in 4.2-4.5", (4, 2, 0), (5, 0, 0))
# --- Principled BSDF socket renames (4.0)
for old, new in _PRINCIPLED_RENAMES.items():
    rule(  # only auto-fixed when the code is about a Principled BSDF (see lint())
r"(inputs\s*\[\s*)(['\"])" + re.escape(old) + r"\2(\s*\])", r"\1\2" + new + r"\2\3",
         f"Principled input '{old}' is '{new}' since 4.0", (4, 0, 0))
# --- importers/exporters moved to C++ (wm.*)
rule(r"bpy\.ops\.import_scene\.obj\(", "bpy.ops.wm.obj_import(", "OBJ import is bpy.ops.wm.obj_import (4.0+)", (4, 0, 0))
rule(r"bpy\.ops\.export_scene\.obj\(", "bpy.ops.wm.obj_export(", "OBJ export is bpy.ops.wm.obj_export (4.0+)", (4, 0, 0))
rule(r"bpy\.ops\.import_mesh\.stl\(", "bpy.ops.wm.stl_import(", "STL import is bpy.ops.wm.stl_import (4.2+)", (4, 2, 0))
rule(r"bpy\.ops\.export_mesh\.stl\(", "bpy.ops.wm.stl_export(", "STL export is bpy.ops.wm.stl_export (4.2+)", (4, 2, 0))
rule(r"bpy\.ops\.import_mesh\.ply\(", "bpy.ops.wm.ply_import(", "PLY import is bpy.ops.wm.ply_import (4.0+)", (4, 0, 0))
rule(r"bpy\.ops\.export_mesh\.ply\(", "bpy.ops.wm.ply_export(", "PLY export is bpy.ops.wm.ply_export (4.0+)", (4, 0, 0))
rule(r"bpy\.ops\.wm\.collada_(import|export)", None, "Collada (.dae) was removed in 5.0; use glTF/FBX/USD", (5, 0, 0))
# --- 2.7x leftovers
rule(r"\b(ob|obj|object|active_object|o)\.select\s*=\s*(True|False)\b", r"\1.select_set(\2)", "Object.select -> select_set() (2.8+)")
rule(r"scene\.objects\.link\(", "scene.collection.objects.link(", "link objects via scene.collection.objects (2.8+)")
rule(r"\b(bpy\.context|C)\.scene\.update\(\)", r"\1.view_layer.update()", "scene.update() -> view_layer.update() (2.8+)")
rule(r"\bscene\.update\(\)", None, "scene.update() removed: use bpy.context.view_layer.update()")
rule(r"\b(bpy\.context|C)\.scene\.objects\.active\s*=", r"\1.view_layer.objects.active =", "active object is view_layer.objects.active (2.8+)")
rule(r"\.calc_normals_split\(\)", None, "calc_normals_split() removed (4.1): corner normals are automatic (mesh.corner_normals)")
rule(r"\bbpy\.context\.scene\.cursor_location\b", "bpy.context.scene.cursor.location", "cursor_location -> cursor.location (2.8+)")
rule(r"\bimport\s+bgl\b", None, "bgl was removed (4.0+); use the gpu module")
rule(r"\.calc_normals\(\)", "", "Mesh.calc_normals() removed (4.0): normals are automatic")
rule(r"\.use_auto_smooth\b", None, "Mesh.use_auto_smooth removed (4.1): use mesh.set_sharp_from_angle(angle=rad) or vb.smooth(obj, 30)")
rule(r"\.auto_smooth_angle\b", None, "auto_smooth_angle removed (4.1): use vb.smooth(obj, deg) / modifier 'Smooth by Angle'")
rule(r"\.vertex_colors\b", None, "Mesh.vertex_colors removed: use mesh.color_attributes", (4, 0, 0))
rule(r"\.face_maps\b", None, "face maps removed (4.0): use attributes")
rule(r"\b(tree|group|node_group|ng|nt)\.(inputs|outputs)\.new\(", None,
     "node group sockets: tree.interface.new_socket(name, in_out='INPUT'|'OUTPUT', socket_type='NodeSocketFloat') (4.0+)")
rule(r"bpy\.ops\.[a-z_]+\.[a-z_]+\(\s*(override|ctx|context)\b", None,
     "context override dicts were removed (4.0): use `with bpy.context.temp_override(**kw): bpy.ops...`")
rule(r"\.layers\[\d+\]\s*=", None, "armature/bone layers removed (4.0): use bone collections")
# --- EEVEE legacy settings (removed with EEVEE Next 4.2)
rule(r"\.eevee\.use_(bloom|ssr|gtao|ssr_refraction|soft_shadows)\b", None,
     "EEVEE legacy setting removed (4.2+): bloom -> compositor Glare node; ssr/gtao -> scene.eevee.use_raytracing / fast_gi", (4, 2, 0))
rule(r"\.shadow_method\b", None, "Material.shadow_method removed (5.0); use object.visible_shadow / material settings", (5, 0, 0))
rule(r"\.blend_method\s*=", None, "Material.blend_method is legacy: use surface_render_method='DITHERED'|'BLENDED' (4.2+)", (4, 2, 0))
rule(r"\.use_contact_shadow\b|contact_shadow_", None, "light contact shadows removed (5.0)", (5, 0, 0))
# --- 5.0 removals
rule(r"\.action\.fcurves\b|\baction\.fcurves\b|\.fcurves\.new\(|\.fcurves\.find\(", None,
     "Action.fcurves removed in 5.0 (slotted actions): use vb.fcurves(obj) or "
     "bpy_extras.anim_utils.action_ensure_channelbag_for_slot(action, slot).fcurves", (5, 0, 0))
rule(r"\.action\.groups\b", None, "Action.groups removed in 5.0: use the channelbag (vb.channelbag(obj)).groups", (5, 0, 0))
rule(r"\.sequence_editor\.sequences(_all)?\b", None, "sequence_editor.sequences -> .strips / .strips_all (5.0)", (5, 0, 0))
rule(r"\.sequences(_all)?\.new_", None, "VSE: sequence_editor.strips.new_movie/new_image/... (5.0)", (5, 0, 0))
rule(r"\bscene\.node_tree\b|context\.scene\.node_tree\b", None,
     "Scene.node_tree removed (5.0): compositor uses scene.compositing_node_group = bpy.data.node_groups.new(..., 'CompositorNodeTree')"
     + (" (5.3: or scene.compositor_effects)" if V >= (5, 3, 0) else ""), (5, 0, 0))
rule(r"CompositorNodeComposite\b", None, "CompositorNodeComposite removed (5.0): use a Group Output node in the compositing node group", (5, 0, 0))
rule(r"CompositorNode(Math|MixRGB|ValToRGB|MapRange|MapValue|Value|SepRGBA|CombRGBA|SepHSVA|CombHSVA)\b", None,
     "compositor uses ShaderNodeMath / ShaderNodeMix / ShaderNodeValToRGB / ShaderNodeMapRange / ShaderNodeValue / CompositorNodeSeparateColor in 5.0", (5, 0, 0))
rule(r"ShaderNode(Separate|Combine)(RGB|HSV)\b", None, "use ShaderNodeSeparateColor / ShaderNodeCombineColor (mode='RGB'|'HSV')", (4, 0, 0))
rule(r"(['\"])NISHITA\1", r"\1MULTIPLE_SCATTERING\1", "Sky texture 'NISHITA' -> 'MULTIPLE_SCATTERING' (5.0)", (5, 0, 0))
rule(r"solver\s*=\s*(['\"])FAST\1", r"solver=\1FLOAT\1", "Boolean solver 'FAST' -> 'FLOAT' (5.0)", (5, 0, 0))
rule(r"\.solver\s*=\s*(['\"])FAST\1", r".solver = \1FLOAT\1", "Boolean solver 'FAST' -> 'FLOAT' (5.0)", (5, 0, 0))
rule(r"\.render\.bake_(type|margin|samples|bias)\b", None, "bake settings moved to scene.render.bake.* / scene.cycles.bake_type (5.0)", (5, 0, 0))
rule(r"\bimage\.bindcode\b|\.bindcode\b", None, "Image.bindcode removed (5.0): use gpu.texture.from_image(image)", (5, 0, 0))
rule(r"(['\"])GPENCIL\1", None, "legacy Grease Pencil type 'GPENCIL' removed: object type is 'GREASEPENCIL' (4.3+)", (4, 3, 0))
rule(r"file_format\s*=\s*(['\"])FFMPEG\1", None,
     "video output in 5.0: image_settings.media_type='VIDEO' then file_format='FFMPEG'", (5, 0, 0))
rule(r"""(modifiers\[[^\]]+\]|\bmd|\bmod|\bmodifier|\bgn)\[\s*['"](Socket_\d+|Input_\d+)['"]\s*\]""", None,
     "Geometry Nodes modifier inputs (5.2+): md.properties.inputs.Socket_N.value = v (md['Socket_N'] fails) - or vb.gn_set(obj, Name=v)", (5, 2, 0))
rule(r"\.use_nodes\s*=\s*True", None, "Material/World.use_nodes is deprecated in 5.x (always node based) - line can be dropped", (5, 0, 0))


def lint(code):
    """Return (fixed_code, fixes, hints). fixes/hints are short strings."""
    fixes, hints = [], []
    principled = "principled" in code.lower() or "bsdf" in code.lower()
    for rx, repl, hint, vmin, vmax in RULES:
        if not (vmin <= V < vmax):
            continue
        if not rx.search(code):
            continue
        if repl is not None and hint.startswith("Principled input") and not principled:
            hints.append(hint)
            continue
        if repl is None:
            hints.append(hint)
        else:
            code, n = rx.subn(repl, code)
            if n:
                fixes.append(hint)
    return code, fixes, hints
