# Blender API changes that break older code (4.x → 5.3)

Verified by diffing the RNA of Blender 4.2.23, 4.5.17, 5.0.1, 5.2.5 and 5.3.0 (tools/rna_dump.py + tools/rna_diff.py).
The `api` tool always answers from the Blender that is actually running. Use it when in doubt.
`lint` = VibeBlend rewrites the old form automatically (`autofix:` line) or warns (`hint:`).

## Render engines & settings

| Old | New | Since |
|---|---|---|
| `render.engine = 'BLENDER_EEVEE_NEXT'` | `'BLENDER_EEVEE'` (4.2–4.5 used `_NEXT`) | 5.0 (lint) |
| `scene.eevee.use_gtao`, `gtao_distance`, `gtao_quality` | removed; AO comes from ray tracing / `use_fast_gi`, `fast_gi_*` | 5.0 |
| `scene.eevee.bloom_*`, `ssr_*`, `gi_*` (legacy EEVEE) | removed; use the compositor Glare node for bloom | 4.2+ (lint hint) |
| `material.shadow_method` | removed (EEVEE Next shadows) | 4.5 (lint hint) |
| `render.bake_type`, `bake_margin`, `use_bake_*` … | `scene.render.bake.*` (BakeSettings) and `scene.cycles.bake_type` | 5.0 (lint hint) |
| `view_settings.use_hdr_view` | removed | 5.0 |
| `image_settings.file_format = 'FFMPEG'` directly | set `image_settings.media_type = 'VIDEO'` first (`IMAGE`, `MULTI_LAYER_IMAGE`, `VIDEO`) | 5.0 (lint hint) |
| `Image.bindcode` | removed (use `gpu.texture.from_image(img)`) | 5.0 (lint hint) |

## Animation (layered actions)

| Old | New | Since |
|---|---|---|
| `action.fcurves`, `action.groups` | `action.layers[0].strips[0].channelbag(slot).fcurves` → `vb.fcurves(o)` / `vb.channelbag(o)` | 5.0 (lint hint) |
| `action.id_root` | slots carry the ID type: `action.slots[i].target_id_type` | 5.0 |
| `action.fcurve_ensure_for_datablock(id, path, index)` | gains `group_name=` | 5.0 |
| `channelbag.fcurves.new(path, index)` | gains `group_name=` | 5.0 |

`obj.keyframe_insert('location', frame=10)` still works and is the simplest way to key. `vb.animate(o, 'location', {1: (0,0,0), 60: (0,0,2)}, interp='LINEAR')` is easier still.

## Compositor

| Old | New | Since |
|---|---|---|
| `scene.use_nodes = True; tree = scene.node_tree` | `ng = bpy.data.node_groups.new('Comp', 'CompositorNodeTree'); scene.compositing_node_group = ng` | 5.0 (lint hint) |
| `CompositorNodeComposite` | Group Output node with an `Image` (Color) interface socket: DSL `out Image: Color` | 5.0 (lint hint) |
| node properties such as Glare `glare_type`, `quality`, `size`, Blur `size_x`, `filter_type`, Crop `min_x` … | **input sockets** (many are *menu sockets*): `glare; Type='Fog Glow'; Strength=1.5` | 5.0 |
| `CompositorNodeMath`, `MixRGB`, `MapRange`, `ValToRGB`, `CombineXYZ`, `SepRGBA` … | the shared Shader/Function nodes (`ShaderNodeMath`, `ShaderNodeMix`, `ShaderNodeValToRGB` …) | 5.0 (lint hint) |
| `CompositorNodeOutputFile.base_path`, `file_slots`, `layer_slots` | reworked (`directory`, `file_name`, items) – check with `api 'CompositorNodeOutputFile'` | 5.0 |
| — | `scene.compositor_effects` (new collection) | 5.3 |

Working 5.x example (verified on 5.3):
```python
# requires 5.0
ng = bpy.data.node_groups.new('Comp', 'CompositorNodeTree')
C.scene.compositing_node_group = ng
vb.nodes(ng, """
out Image: Color
rl = RLayers
glare = Glare; Type=Fog Glow; Strength=1.5; Threshold=0.8
rl.Image > glare.Image
glare.Image > out.Image
""")
```

## Video sequencer (VSE)

| Old | New | Since |
|---|---|---|
| `scene.sequence_editor.sequences` / `sequences_all` | `.strips` / `.strips_all` (`strips` exists since 4.5) | 5.0 (lint) |
| `meta_strip.sequences` | `meta_strip.strips` | 5.0 |
| `strips.new_effect(name, type, channel, frame_start, frame_end=…)` | `…, length=…` | 5.0 |
| effect type `'TRANSFORM'` | removed (use strip transform properties) | 5.0 |
| `new_movie(...)` | gains `stream=` | 5.0 |
| `sequencer.*_strip_add(frame_end=…, overlap_shuffle_override=…)` | params removed | 5.0 |

## Geometry Nodes

| Old | New | Since |
|---|---|---|
| `modifier['Socket_2'] = 5` | `modifier.properties.inputs.Socket_2.value = 5` → **`vb.gn_set(o, Count=5)`** (by name) | 5.2 (lint hint) |
| node props `GeometryNodeTransform.mode`, `SubdivisionSurface.boundary_smooth/uv_smooth`, `Triangulate.quad_method/ngon_method`, `MergeByDistance.mode`, `ResampleCurve.mode`, `FillCurve.mode`, `FilletCurve.mode`, `Raycast.mapping`, `UVUnwrap.method`, `ScaleElements.scale_mode`, `SetCurveNormal.mode`, `StringToCurves.align_x/align_y/overflow/pivot_mode/font`, `MeshToVolume/PointsToVolume/VolumeToMesh.resolution_mode`, `SampleGrid.interpolation_mode`, `RemoveAttribute.pattern_mode`, `MatchString.operation`, `Viewer.data_type` | **menu input sockets** with UI names, e.g. `sub; UV Smooth='Keep Boundaries'` | 5.0 |
| sockets: Set Shade Smooth `Geometry` | `Mesh` | 5.0 |
| sockets: Set Spline Cyclic / Set Spline Resolution `Geometry` | `Curve` | 5.0 |
| sockets: Import PLY output `Mesh` | `Geometry` | 5.0 |
| `NodesModifier.panels` | removed | 5.0 |
| `GeometryNodeClosure*`, `GeometryNodeCombineBundle` … (4.5 experimental) | renamed to generic `NodeClosureInput`, `NodeCombineBundle` … | 5.0 |

Socket display names changed from `Fac` to `Factor` on many shader nodes in 5.0 (Noise/Wave/Checker/… output, Mix Shader, Color Ramp, Invert, Hue/Sat input). Bright/Contrast `Bright` became `Brightness`. The VibeBlend DSL accepts both the identifier (`Fac`) and the name (`Factor`).

## Objects, armatures, meshes

| Old | New | Since |
|---|---|---|
| `bone.select`, `select_head`, `select_tail` (Bone) | use `EditBone.select` (edit mode) or `PoseBone.select` | 5.0 |
| `constraints.new(type)` | gains optional `name=` | 5.0 |
| Object type `'GPENCIL'` (legacy GP) · `bpy.data.grease_pencils_v3` (4.5 only) | `'GREASEPENCIL'` · `bpy.data.grease_pencils` | 4.3 / 5.0 (lint hint) |
| `MeshUVLoop.select`, `uv_layer.vertex_selection` | removed (UV selection is stored as mesh attributes) | 5.0 |
| `MeshEdge/MeshPolygon.use_freestyle_mark` | removed (attributes) | 5.0 |
| Boolean `solver='FAST'` | `'FLOAT'` (`EXACT`, `MANIFOLD`) | 5.0 (lint) |
| Sky texture `sky_type='NISHITA'` | `'SINGLE_SCATTERING'` / `'MULTIPLE_SCATTERING'` (`PREETHAM`, `HOSEK_WILKIE`) | 5.0 (lint) |
| `wm.collada_import` / `wm.collada_export` (.dae) | removed: use glTF/FBX/USD | 5.0 (lint hint) |

## Still present but deprecated

- `Material.use_nodes` / `World.use_nodes` exist in 5.3 but are deprecated: node trees are always used (lint hint).
- `Mesh.vertex_colors` still exists. Prefer `mesh.color_attributes`.
- `Material.blend_method` still exists. EEVEE Next uses `surface_render_method` (`'DITHERED'`/`'BLENDED'`).

## 3.x habits that broke in 4.x (models still write these)

| Old (3.x) | Correct (4.x/5.x) | lint |
|---|---|---|
| `mesh.use_auto_smooth = True` | `vb.shade(o, 30)` (adds the *Smooth by Angle* modifier) or `mesh.shade_smooth()` | hint |
| Principled `Subsurface`, `Specular`, `Transmission`, `Clearcoat`, `Sheen`, `Emission` | `Subsurface Weight`, `Specular IOR Level`, `Transmission Weight`, `Coat Weight`, `Sheen Weight`, `Emission Color` | fix |
| `ob.select = True` | `ob.select_set(True)` | fix |
| `scene.objects.link(ob)` | `collection.objects.link(ob)` | fix |
| `scene.update()` | `view_layer.update()` | fix |
| `scene.objects.active = ob` | `view_layer.objects.active = ob` | fix |
| `bpy.ops.export_scene.obj` / `import_scene.obj`, `export_mesh.stl`, `export_mesh.ply` | `bpy.ops.wm.obj_export`, `wm.stl_export`, `wm.ply_export` (and `_import`) | fix |
| `bpy.ops.xyz(ctx_dict, ...)` (override dict) | `with bpy.context.temp_override(**kw): bpy.ops.xyz()`, or `with vb.ctx():` | hint |
| `import bgl` | `gpu` module | hint |
| `tree.inputs.new(...)` / `tree.outputs.new(...)` | `tree.interface.new_socket(name, in_out='INPUT', socket_type='NodeSocketFloat')` (DSL: `in X: Float`) | hint |
| `bone.layers[...]`, `armature.layers` | bone collections: `armature.collections.new('Name').assign(bone)` | hint |
| `mesh.vertex_colors` | `mesh.color_attributes.new(name, 'BYTE_COLOR', 'CORNER')` | hint |
| `mesh.face_maps` | removed (use attributes) | hint |
| `mesh.calc_normals()` | not needed (normals are always available) | fix |
| `ShaderNodeSeparateRGB` / `CombineRGB` | `ShaderNodeSeparateColor` / `CombineColor` | hint |
| `scene.cursor_location` | `scene.cursor.location` | fix |
