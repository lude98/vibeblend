---
name: blender
description: Build, edit, inspect and render 3D scenes in Blender (4.2-5.3) through the VibeBlend bridge - modeling, materials/shader nodes, geometry nodes, lighting, animation, compositing, rendering, import/export, game-ready props for Unreal/Godot (bake, LOD, collision, export), Blender Python (bpy) scripting and add-on debugging. Use whenever the user mentions Blender, bpy, .blend files, 3D models/scenes/renders, or asks to create or change something 3D.
---

# Blender via VibeBlend

You drive a live Blender (GUI with the VibeBlend add-on, or an auto-started headless one) and see results as compact text diffs and small images.

## Connection: use whichever exists

- **MCP tools** `python`, `scene`, `inspect`, `api`, `view`, `checkpoint` (server `blender`). Use them if they are available.
- **Otherwise use the CLI** (same engine, auto-starts headless Blender):
  ```bash
  "${CLAUDE_SKILL_DIR}/scripts/vb" py <<'EOF'
  vb.mesh('monkey', mat=vb.mat('Gold', '#d4a017', metal=1, rough=.25))
  EOF
  "${CLAUDE_SKILL_DIR}/scripts/vb" scene
  "${CLAUDE_SKILL_DIR}/scripts/vb" view -v persp   # prints file:PATH, then Read that image
  ```
  Other subcommands: `view --text` (composition as text), `view -t NAME`, `inspect TARGET`, `api QUERY`, `ckpt save|restore|list NAME`, `undo [N]`, `redo`, `status`, `doctor`.
  If `vb` is not found, try `vibeblend`, `python -m vibeblend` or `python3 -m vibeblend` instead.

## Loop (token-lean)

1. Run `scene` once to get an overview. Do not re-query it after edits: every `python` call returns a **scene diff** (`+added`, `-removed`, `~changed`).
2. Make the change with `python`. The namespace persists between calls, and the value of the last expression is returned.
3. Check composition as **text first**: `view` with `mode='text'` (or `vb.frame()`) says which objects are in frame, cut off (which edge), outside or mostly hidden behind another object, how much of the frame the subject fills, margins and fixes. Run an image `view` only when the look matters. `quad` gives 4 views in one image, `target='Name'`/`'selected'` frames specific objects, and `size` 256-512 costs ~200 image tokens. Renders and material views also report exposure (dark/clipped). After every `python` call, new or moved objects and new or edited materials are checked automatically: a `check:` line appears only if something floats, sinks or intersects (ignore it if supports come next) or a material renders magenta (missing image), black (nothing at the output), flat (no UVs: `vb.uv(objs)`), constant (texture Scale 0, Mapping without input, divide by 0) or invisible (Alpha 0), an image has the wrong colour space (also inside node groups), or a mesh is inside out / has flipped faces (`vb.fix_normals(objs)`, typical for `from_pydata`). Before showing a result, run `inspect check` (or `vb.check()`) for the whole scene: it also finds exact duplicates, distorted scale, missing light or camera, and estimates the light at the subject without rendering (too dark / overexposed, spots that miss, lights facing away or stuck inside objects), and flags keyframes outside the scene frame range. Intended overlaps, flying or hidden parts: `vb.intend(objs, 'overlap'|'float'|'inside')`; the check then skips them, the full check lists them in a note.
4. Unsure about an API? Run `api 'Type.prop'`, `api '?word'`, `api 'node Principled'` or `api 'modifier BEVEL'`. It answers from the running Blender version, so you don't have to guess or search the web.
5. Undo works in GUI and headless (`checkpoint` action `undo`/`redo`, `steps`). For risky multi-step changes, `checkpoint save NAME` and `restore`. If headless Blender crashes or hangs (endless loop), it is restarted with the scene from before that call: change the code before retrying.

Errors come back as one line with the failing source line and **hints from the live API** ("Object has: location, ...", valid enum items, operator params). Fix from the hint and don't print large structures to debug. Outdated API calls are auto-fixed and reported (`autofix: ...`). An error also lists the **partial changes** made before it: delete or reuse those objects instead of blindly re-running (a new object that exactly overlaps an existing one is flagged `!overlaps`).

## `vb` helpers (prefer them over bpy.ops)

Angles are in degrees and colors are `'#hex'`. They work headless with no context errors. Full signatures: [reference/vb-helpers.md](reference/vb-helpers.md), or `vb.help('name')`.

```python
o = vb.mesh('cube', 'Crate', size=1.5, loc=(0,0,.75), mat=vb.mat('Wood', '#8b5a2b', rough=.7))
vb.mod(o, 'BEVEL', width=.03, segments=3); vb.shade(o, 30)        # auto-smooth by angle
vb.light('AREA', 800, loc=(3,-3,4), target=o); vb.camera((6,-6,4), target=o)
vb.studio(o)                       # or: 3-point lights + floor + camera in one call
vb.animate(o, 'rotation_euler', {1: (0,0,0), 120: (0,0,360)}, interp='LINEAR')
path = vb.render(res=(960,540), samples=32)   # temp PNG unless a path is given; overrides are temporary
```
Also: `obj ls dup scatter grid_layout parent join delete clear ground place_on set_dims bbox text curve world(hdri=/sky=) assign apply select collection move export import_file save frames fcurves bm edit ctx frame frame_camera reload_addon`.

**Free CC0 assets (Poly Haven, needs internet, cached):** prefer them over hand-made textures and flat lighting.
```python
vb.ph_search('wood floor', 'texture')        # id  Name  [categories]  1.7x1.7m  (also 'hdri', 'model')  # no-test
floor = vb.mesh('plane', 'Floor', size=8)
vb.ph_texture('wood_floor', objs=floor)      # PBR material, real-world size, box-projected (no UVs needed)
vb.ph_hdri('studio small 09', strength=1)    # world lighting from an HDRI
vb.ph_model('modern arm chair 01', loc=(2,0,0))   # glTF into its own collection
```
Add-on development: after editing an add-on's files, `vb.reload_addon('name')` disables, re-imports and enables it.

## Game assets (props for Unreal / Godot)

Parts in a collection, real size (no reference model needed: reference/real-props.md), materials named by role, no knife edges: `vb.mesh(..., bevel=)`, `vb.tube(fillet=)`, `vb.loft` (tapering forms); pressed detail on a `<Part>_high`: `vb.stamp`, `vb.knurl`, `vb.rivets`. `vb.asset('#Crate', camera='first_person'|'third_person'|'topdown'|'ortho_2_5d', platform='pc_high'|'console'|'mobile', importance=, rigid_groups=, merge=, pivots={'SM_Crate_Lid': 'Hinge'}, part_workflows={'Lid': 'bevelbake', 'Bracket': 'highlow'}, materials={'Wood': 'wood', 'Lid': {'preset': 'steel', 'wear': .6}}, lods='auto', collision='auto')` (`vb.game_profile()`: budgets), then **`vb.finalize('#Crate')`**: plan..export, only what changed (1 line if nothing); a job line: call again to resume; `atomic=True` all or nothing. Single steps: `vb.plan`, `vb.pivot`, `vb.hardsurface`, `vb.highpoly`, `vb.lowpoly`, `vb.freeze`, `vb.unwrap`, `vb.bake(maps=[...], supersample=2, cage={'Bracket': 0.01})` (docs/bake.md), `vb.texture` (presets: reference/game-assets.md, docs/texturierung.md), `vb.merge`, `vb.lod`, `vb.collision` (docs/lod-kollision.md), `vb.export_game('#Crate', engine='godot', out=dir)`; `vb.status`. `vb.qa('#Crate', fix='safe')` tunes until clean (docs/qa.md); `vb.qa_view(id)` or view `mode='qa'`; `vb.qa_waive(id, why)`. Hand edits stay: `vb.adopt('Body_bake')`, `force=['Body_bake']`, `vb.freeze('#Crate', uv='transfer')` (docs/geometrie.md). `vb.engine_verify('#Crate')`. Flow, stops, conventions: reference/game-assets.md; jointed props: reference/rigs.md.

## Before the first primitive (assets that must look like something)

- Inventory: parts, how each joins (inserted / hooked / welded / resting), every measure tagged `table|derived|assumed`.
- Intent: 3-5 colours with roles, at least 3 materials or finishes. Sides no reference shows are inventions: keep them plain and say so.

## Detail budget

Skip detail below ~2 px at the final camera (`px = size / visible width * image width`). A bevel is narrower than the seam beside it. Cable sag is 5-25 % of the span.

## Photo or concept reference

`vb.photo_compare(image)`. Perspective differences are expected, never fix them. Correct at most half the gap per round, at most 2 rounds of shape fitting. Brightness is an alarm, never a goal. Never fit beyond what the real object itself would score.

## AI-generated meshes (GLB/OBJ/FBX)

`vb.intake('gen/helmet.glb', dims=(0.24, 0.3, 0.28), tool='trellis2', license='MIT')`: one part at real size, up +Z, pivot at the base; then `vb.finalize('#helmet')` cleans, bakes from it and removes baked-in light. Reads files only. reference/intake.md.

## Seeing and reviewing

- `view='sheet'`: colour + clay, 4 angles. `shading='id'` colours each part with a legend, then `vb.pick(x, y)` names what is at a point (both single views only, not quad/sheet/frames). `view='frames'` (`mode='text'` for motion).
- Review rounds: the `blender-reviewer` agent (fresh each round; brief, reference and sheet paths only). Stop rules in `agents/blender-builder.md`.
- `check` notes: contact lines compare surfaces. Without a floor a stool under a table reads "touches nothing". Loose pieces are counted in meshes up to 20k polygons; the per-exec quick check stops at 20k polygons per exec.
- MCP clients can `@`-mention `blender://scene`, `blender://object/<name>`, `blender://material/<name>`, `blender://collection/<name>`.

## Node graphs as DSL (materials, geometry nodes, compositor, world)

Reading a material, node group or world via `inspect mat:Name` or `inspect ng:Name` returns editable DSL. Send only the lines you change. Re-sending the same text doesn't duplicate anything.

```python
vb.shader('Rust', """
noise = TexNoise; Scale=6; Detail=8
ramp = ValToRGB; ramp=[(0.35,'#3b1d0e'),(0.7,'#b5651d')]
noise.Fac > ramp.Fac
ramp.Color > bsdf.Base Color      # 'bsdf' = the existing Principled BSDF
noise.Fac > bsdf.Roughness
""")
o = vb.mesh('plane', 'Ring')
vb.gn(o, """
in Count: Int = 12 [1..100]
pts = MeshCircle; Vertices=in.Count; Radius=3
inst = InstanceOnPoints
cube = MeshCube; Size=(.4,.4,.4)
pts.Mesh > inst.Points
cube.Mesh > inst.Instance
inst > out.Geometry
""")
vb.gn_set(o, Count=24)
```
Syntax: `name = Type; k=v` creates or updates a node. `a.Out > b.In` links (bare `a > b` auto-picks sockets), and so does `Input=node.Socket` inside `k=v`. `-name` removes. `in`/`out` declare the interface. Node types accept short names (`TexNoise`, `Principled`, `SetPosition`), and `api 'node X'` lists sockets. Details: [reference/node-dsl.md](reference/node-dsl.md).

## Blender 5.x pitfalls (your training data is mostly 3.x/4.x)

- Engine `'BLENDER_EEVEE'` (4.2-4.5: `'BLENDER_EEVEE_NEXT'`). `vb.engine('EEVEE')` handles both.
- `Action.fcurves` is gone (layered actions). Use `vb.fcurves(o)` / `vb.channelbag(o)`.
- `scene.node_tree` is gone. The compositor is a node group: `scene.compositing_node_group = ng`, with output through `out Image: Color`.
- Many node properties are now **menu input sockets**, e.g. Glare `Type='Fog Glow'`. Set them like inputs, by their UI name.
- GN modifier inputs (5.2+): use `vb.gn_set(o, Name=value)`. `md['Socket_2'] = x` fails.
- VSE: `sequences` became `strips`. `new_effect(..., length=)` replaces `frame_end`.
- Video output: `image_settings.media_type = 'VIDEO'` before `file_format = 'FFMPEG'`.
- Removed: `Bone.select` (use pose/edit bones), `render.bake_*` (use `render.bake.*`), `Image.bindcode`, `use_gtao`, Collada import/export, legacy GPencil (`'GREASEPENCIL'`).
- Version-independent 4.x renames: Principled `Specular IOR Level`, `Coat Weight`, `Transmission Weight`, `Emission Color`. `use_auto_smooth` became `vb.shade(o, angle)`. Use `color_attributes` and `tree.interface.new_socket`.

Full verified list with versions: [reference/api-changes-5x.md](reference/api-changes-5x.md). Worked recipes (PBR, glass, HDRI, GN scatter, turntable, compositor, VSE, video, import/export): [reference/recipes.md](reference/recipes.md).

## Rules of thumb

- Batch related edits into one `python` call. Don't print whole objects; the diff already shows changes.
- Use the data API (`bpy.data`, `vb`). Use `bpy.ops` only with `with vb.ctx():` or for edit-mode ops inside `with vb.edit(o):`. Use `vb.bm(o)` for bmesh.
- Check visually after appearance changes, not after every step. Prefer `view` (solid or material shading, fast) over full renders. Render only for final output.
- Sizes are in meters. Put objects on the ground with `vb.ground(o)`, on terrain or a table with `vb.ground(o, on='Terrain')`, multi-part models with `vb.ground([parts], group=True)`. `vb.scatter(src, 'Terrain', spacing=1)` keeps copies apart. Frame the result with `vb.frame_camera()`. Exact numbers instead of eyeballing: `vb.measure(a, b)` gives the gap, touching or overlap depth between surfaces; `vb.measure(a)` dims, volume and area.
- When the user wants to keep the result, `vb.save(path)` writes the .blend.
