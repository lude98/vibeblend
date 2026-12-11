# vb helper reference

Generated from the code by tools/gen_docs.py (Blender 5.2.5 LTS). Angles are degrees, colors '#hex' (sRGB) or linear tuples; everything uses the data API (no bpy.ops context problems, works headless). `vb.help('name')` shows the same text live.

## Lookup & organisation

### `vb.obj(name)`

Object by name (accepts an object too). Raises with close matches.

### `vb.ls(pattern='*', type=None)`

Objects matching a glob (and optional TYPE) in the current scene.

### `vb.color(c)`

'#ff8800' / (r,g,b) / (r,g,b,a) / 0.5 -> linear RGBA tuple.

### `vb.collection(name, parent=None)`

Get or create a collection (linked under parent or the scene).

### `vb.move(objs, coll)`

Move object(s) to a collection (unlink from others).

### `vb.info(o)`

Detailed text about an object (same as inspect).

## Create

### `vb.mesh(kind, name=None, size=2.0, radius=1.0, depth=2.0, segments=32, rings=16, subdiv=2, fill=True, loc=None, rot=None, scale=None, dims=None, mat=None, parent=None, coll=None, smooth=None, minor=0.25, bevel=None, bevel_segments=4)`

Primitive mesh object via bmesh (no bpy.ops, works headless).
kind: cube plane grid circle uvsphere|sphere icosphere|ico cylinder cone torus monkey.
size=edge length (cube/plane/grid), radius/depth like bpy.ops defaults, rot in degrees,
dims=(x,y,z) final dimensions (None keeps an axis), built into the mesh: scale stays as given, so bevels and
other modifiers work in metres. mat=Material|name, smooth=True|angle_deg.
bevel=radius in m rounds every edge sharper than 30 deg in the mesh (real objects have no knife edges: pressed
steel 5-15 mm, cast or moulded 2-6 mm, machined 0.5-1 mm), bevel_segments=4 (22.5 deg steps: the game pipeline
leaves them as they are; a highlow low: 2-3, a high: 6+; a midpoly part needs none, hardsurface bevels it);
shades smooth unless smooth is given.

### `vb.add(kind, name=None, **kw)`

Universal creator: mesh kinds (see vb.mesh) plus empty, text, camera, light kinds
(point sun spot area), curve. kw: loc rot scale parent coll mat ...

### `vb.text(body, name=None, size=1.0, extrude=0.0, bevel=0.0, align='CENTER', loc=None, rot=None, mat=None, coll=None, parent=None, font=None)`

3D text object. align: LEFT CENTER RIGHT.

### `vb.curve(points, name=None, kind='POLY', closed=False, bevel=0.0, resolution=12, loc=None, rot=None, mat=None, coll=None, fill_caps=True)`

Curve through points [(x,y,z),...]. kind: POLY BEZIER(auto handles) NURBS. bevel=tube radius.

### `vb.light(kind='AREA', energy=None, color=None, loc=(4, -4, 6), target=(0, 0, 0), size=None, name=None, rot=None, coll=None, angle=None, spot=None, shadow=True)`

Light. kind: POINT SUN SPOT AREA. energy in W (sun: strength). target aims it (None = use rot).
size: area size / point radius; spot: cone angle deg; angle: sun angular diameter deg.

### `vb.camera(loc=(7, -7, 5), target=(0, 0, 0), lens=50, name='Camera', active=True, ortho=None, coll=None, dof=None)`

Camera aimed at target (point or object). ortho=scale for orthographic. dof=focus object/distance.
Re-uses a camera object of the same name in the current scene.

### `vb.look_at(o, target, up='Y')`

Rotate object so -Z (cameras/lights) points at target (point or object).

### `vb.studio(target=None, key=1000, fill=400, rim=600, floor=True, cam=True, bg='#1a1a1a')`

Quick 3-point light studio around target (object/point/None=all objects except ground planes):
key/fill/rim area lights, a floor plane (an existing ground under the subject is re-used) and camera.
Returns dict of the objects.
key/fill/rim are watts for a ~4 m subject; they scale with the subject's size so exposure stays the same.

### `vb.frame_camera(cam=None, objs=None, margin=1.15)`

Move camera along its view axis so the objects fill the frame (default: all visible meshes except
ground planes/backdrops). Creates a camera (3/4 view) if the scene has none. Check with vb.frame().

## Hard-surface forms (real edges, swept and pressed detail, mostly for <Part>_high)

### `vb.tube(points, radius=0.01, name=None, kind='POLY', closed=False, segments=16, resolution=6, caps=True, fillet=0.0, loc=None, rot=None, mat=None, coll=None, parent=None)`

Smooth mesh tube along points (a curve with bevel, converted): handles, rails, pipes, cables, weld beads, rolled
rims. kind POLY BEZIER NURBS like vb.curve; segments around (16: faces 22.5 deg apart, so hardsurface keeps
them smooth), resolution per span (BEZIER/NURBS), caps closes open ends, fillet=bend radius in m for POLY
corners (bent rod or tube: 1-3 x radius). Returns the mesh object.

### `vb.loft(path, sizes, name=None, shape=2.0, side=None, segments=32, smooth=True, resolution=6, caps=True, bevel=None, loc=None, rot=None, mat=None, coll=None, parent=None)`

Mesh swept along path with a cross-section that changes: tapered and swelling handles, necks, forged heads,
claws, horns, blades, bottles (a straight path). path: points [(x, y, z), ...] in the object; sizes: one per
point, (width, height) in m or a number (round: that diameter). width lies along side ('X' 'Y' 'Z' or a vector,
kept perpendicular to the path; default X, Y for a path that starts along X), height across path and width.
shape: cross-section |2u/w|^p + |2v/h|^p = 1, one p or one per point (they blend): 2 ellipse, 3-4 rounded
rectangle (forged, moulded), 6+ nearly a box, < 2 pinched. smooth: one smooth curve through points and sizes
(monotone, no overshoot; resolution sections per span, 1 where nothing changes); False: straight between
stations (sharp rings, hardsurface bevels them). caps closes the ends, bevel = their edge radius in m, rolled
like a sanded handle end (None: a tenth of the end's smaller side, 0.5-5 mm; 0: a sharp rim that hardsurface
chamfers, so keep the end span longer than the chamfer). segments around (a multiple of 4). Shades smooth.
Returns the mesh object.

### `vb.stamp(o, face='+Y', pattern='panel', depth=0.004, margin=0.03, width=0.02, count=3, along=None, soft=None, voxel=None)`

Press sheet-metal form into flat sides of a mesh, usually a <Part>_high (the bake carries it to the low):
face '+X' .. '-Z' (bounding box sides, several: '+Y -Y'). pattern: 'panel' (recessed panel, margin in from
the edges), 'x' (recessed panel with an X of ridges width wide left standing, jerry-can style), 'ribs' (count
capsule beads width wide inside the margin, along the longer side or along='X'|'Y'|'Z'). depth in m into the
surface (< 0 raises: embossed panel, proud beads). soft: shoulder width (default 2 x |depth|). A mesh too
coarse for the detail is voxel-remeshed first (voxel default soft/3, 0.8-5 mm). Object scale 1. Returns o.

### `vb.knurl(o, ribs=36, depth=0.0008, axis='Z')`

Knurling: rounded ribs around a round part (cap, knob, grip, bolt head), depth proud of the side; they fade
out where the side turns into the top (bevel). Needs about 4 vertices per rib around:
vb.mesh('cylinder', segments=ribs * 4, bevel=...). Object scale 1. Returns o.

### `vb.rivets(points, radius=0.004, normal='+Z', height=0.5, name='Rivets', segments=12, mat=None, coll=None, parent=None)`

Round rivet or bolt heads (domes height x radius tall) at points, all in one mesh: a high's floaters (name
'<Part>_high_rivets') or real geometry. normal: '+X' .. '-Z', a vector, or one per point. Returns the object.

## Materials & node trees

### `vb.mat(name='Material', color=None, metal=None, rough=None, emit=None, emit_strength=None, alpha=None, transmission=None, ior=None, coat=None, sheen=None, subsurface=None, specular=None, **inputs)`

Create or update a Principled BSDF material. color/emit: '#hex' | (r,g,b). Extra Principled inputs by
name, e.g. **{'Coat Roughness': .1}. emit=colour (emit_strength defaults to 5). alpha<1 enables blending.

### `vb.assign(objs, material, slot=None)`

Assign material (object or name) to object(s): replaces slot `slot`, or the first slot / appends.

### `vb.shader(material, dsl=None, clear=False)`

Edit a material's node tree with the node DSL (see vb.help('dsl')). Creates the material if needed.
Returns the summary. Without dsl returns the current graph as DSL.

### `vb.nodes(target, dsl=None, clear=False)`

DSL read/write for any node tree: Material, World, NodeTree, object (GN modifier / active material) or name.

### `vb.dump(tree, header=True, title=None)`

Node tree -> DSL text (accepts Material/World/Object too).

### `vb.world(color=None, strength=None, hdri=None, sky=None, rotation=0.0)`

World background: color ('#hex'|rgb), hdri=path to .hdr/.exr, or sky='MULTIPLE_SCATTERING'|True.
strength defaults to 1, for sky to 0.25 (Blender's physical sky at 1 overexposes).

## Geometry Nodes

### `vb.gn(o, dsl=None, name=None, clear=False, new=False)`

Geometry Nodes on object `o`: ensures a NODES modifier + group (Group Input/Output with Geometry),
applies DSL. Returns the node group. Set modifier inputs with vb.gn_set(o, Name=value).

### `vb.gn_set(o, modifier=None, **values)`

Set Geometry-Nodes modifier inputs by interface name: vb.gn_set(obj, Count=20, Radius=.5).
(5.2+ API is md.properties.inputs.Socket_N.value; md['Socket_N'] no longer works.)

## Modifiers & shading

### `vb.mod(o, type, name=None, **props)`

Add a modifier with properties in one call: vb.mod(o,'BEVEL',width=.05,segments=3).
Object/collection pointer props accept names. Returns the modifier.

### `vb.shade(objs, angle=None, flat=False)`

Smooth shading (angle=None: fully smooth; angle=deg: smooth by angle; flat=True: flat).

### `vb.smooth(objs, angle=None, flat=False)`

Smooth shading (angle=None: fully smooth; angle=deg: smooth by angle; flat=True: flat).

### `vb.uv(objs, size=1.0, method='box')`

UV-map meshes for image textures. method='box' (default): world-scale box projection, 1 UV unit =
`size` metres, so a tiling texture has the same real size on every object (fast, no edit mode).
method='smart': Smart UV Project, unique islands in 0-1 (baking, non-tiling images).
A mesh shared by several objects is mapped once, with the first object's scale.

### `vb.fix_normals(objs)`

Make face normals consistent and point outward (inside-out or partly flipped meshes, e.g. from
from_pydata with mixed winding). Fixes dark glass, broken booleans and backface culling.

### `vb.apply(objs, what='all')`

Apply 'modifiers', 'transforms' (loc/rot/scale into mesh) or 'all' using the data API.

## Transform & layout

### `vb.bbox(o, world=True)`

(min, max) corner Vectors of the object's bounding box (world space by default, evaluated).

### `vb.ground(objs, z=0.0, on=None, group=False)`

Move object(s) so their lowest point (children included) sits at height z, or on the surface of object
`on` (terrain, table: raycast below the centre). group=True moves all by one offset (multi-part models).

### `vb.set_dims(o, x=None, y=None, z=None, uniform=False)`

Scale object to reach target dimensions (None keeps axis; uniform keeps proportions from the first given).

### `vb.place_on(o, target, offset=0.0)`

Put object on top of target (centered in XY).

### `vb.parent(child, par, keep_transform=True)`

Parent child(ren) to par keeping world transform.

### `vb.dup(o, name=None, linked=False, loc=None, rot=None, scale=None, coll=None)`

Duplicate an object (linked=True shares mesh data). Returns the copy.

### `vb.grid_layout(objs, spacing=2.5, cols=None, z=None)`

Arrange objects on an XY grid centred at origin.

### `vb.scatter(source, target=None, count=50, seed=0, area=10.0, scale=(0.8, 1.2), rot_z=True, linked=True, ground_it=True, name=None, spacing=0.0)`

Scatter linked copies of `source` on target's upward faces (or a square `area` at z=0). Returns copies.

ground_it: lift each copy so its bottom, not its origin, sits on the surface.
spacing: minimum XY distance between copies, e.g. the copy size (fewer copies if the surface is full).

## Measuring and intent

### `vb.measure(a, b=None)`

Exact distances in world space on the evaluated surfaces. vb.measure(a, b): gap with closest points, touching, overlap depth (+ how far to move to clear the boxes) or inside; vb.measure(a): dims, volume, area, box. One line.

### `vb.intend(objs, *kinds)`

Mark what is deliberate so vb.check stops flagging it (custom property vb_ok, children inherit it).
Kinds: 'overlap' hides intersects / bbox-overlaps, overlapping copies and sinks into a floor; 'float' hides floats,
touches nothing and loose pieces; 'inside' hides 'is inside ... (hidden?)'. The full vb.check lists what it skipped
in a note. No kinds clears the mark. One line.

## Delete / select / join

### `vb.delete(objs, data=True)`

Delete object(s) (names, globs, objects) and their unused data.

### `vb.clear(keep=(), purge_data=True)`

Delete all objects (except names in keep) and every action no kept object uses (clips with a fake user too),
and purge orphan data. Fresh scene for a new build.

### `vb.purge()`

Remove orphan data blocks recursively. Returns count.

### `vb.select(objs=None, active=None, only=True)`

Select object(s) (deselect others if only) and set active.

### `vb.join(objs, name=None)`

Join mesh objects into the first one (uses bpy.ops with a safe context override).

## Edit-level access

### `vb.bm(o, normals=True)`

`with vb.bm(obj) as b:` edit mesh data with bmesh in object mode; written back on exit.

### `vb.edit(o)`

`with vb.edit(obj):` enter edit mode for bpy.ops.mesh.* (restores object mode).

### `vb.ctx(**kw)`

`with vb.ctx():` run bpy.ops with a 3D-viewport context (GUI) + optional overrides.

## Animation

### `vb.animate(target, path, keys, interp=None, index=-1, action=None)`

Keyframes in one call: vb.animate(obj,'location',{1:(0,0,0),60:(0,0,3)}, interp='LINEAR').
target: any datablock/struct; path may be nested ('data.energy', 'modifiers["Bevel"].width',
'nodes["Emission"].inputs[1].default_value' on a node tree). Values per frame are assigned then keyed.
rotation_euler values are degrees. action='Crate_Open': create or reuse that action, make it the target's active
action (slot included), keep it with a fake user, then key into it (one call per clip: jointed props use
<Asset>_<Clip> on SKEL_<Asset>).

### `vb.fcurves(target)`

F-Curves of an object/datablock (works with 5.x slotted actions).

### `vb.channelbag(target, ensure=True)`

The 5.x channelbag (fcurves/groups) for target's action slot.

### `vb.frames(start=None, end=None, fps=None, current=None)`

Set scene frame range / fps / current frame.

## Render & IO

### `vb.engine(name='EEVEE', samples=None, res=None, pct=None, denoise=None, gpu=None)`

Set render engine (EEVEE|CYCLES|WORKBENCH; 4.x/5.x ids handled) + samples, res=(w,h), pct.
Cycles uses the best GPU backend automatically; gpu=False forces the CPU.

### `vb.render(path=None, engine=None, samples=None, res=None, pct=None, camera=None, animation=False)`

Render still (or animation) to path (default temp PNG). Returns the file path.
engine/samples/res/pct/camera are one-off overrides, restored afterwards (use vb.engine() to change the scene).

### `vb.import_file(path, **kw)`

Import .obj .fbx .glb/.gltf .stl .ply .usd* .abc .svg .dae(4.x). Returns the new objects.

### `vb.export(path, objs=None, **kw)`

Export scene or given objects by extension (.glb .gltf .fbx .obj .stl .ply .usd*).

### `vb.save(path=None, copy=False)`

Save the .blend (to path, or current file).

## Composition and scene checks

### `vb.frame(camera=None, subject=None)`

Composition check as text (no render): objects in frame / cut off / outside, subject fill, margins, hints;
objects at least half hidden behind others name what hides them.
subject: names/globs to treat as the subject (default: everything except background planes/walls).

### `vb.check(objs=None)`

Scene doctor as text: floating / sunk / intersecting objects, parts that touch nothing, loose pieces inside
one mesh, coplanar faces of two objects (z-fighting), negative or non-uniform scale under BEVEL etc., missing
light / camera / materials, unit mistakes - each with a fix. objs limits the check.

### `vb.pick(x, y)`

What is at a point of the last rendered view? x, y in 0..1 from the top left of that image (use the
@(x%,y%) positions of view(shading='id') / 100). Returns 'Body face 12 mat Red at (0.10, -0.50, 0.30) m'
(face of the evaluated mesh, modifiers applied) or 'nothing at (x, y)'. Single views rendered by the view tool
only: not after quad, sheet or frames, not the GUI offscreen path, not through a scene camera that is no camera.

### `vb.photo_compare(image, target=None, camera=None, bands=5, out=None)`

Compare a render from a camera with a reference photo or concept image (PNG/JPG), as numbers: silhouette
IoU, centre drift, aspect, width per band (top to bottom) and colour statistics, plus an overlay and a side-by-side
image. The camera must match the photo (lens, angle); a cut-out PNG with alpha gives the cleanest mask.
target: names/globs/objects (default: all visible geometry); camera: object or name (default: scene camera);
out: folder for the images (default: temp/vibeblend/photo_compare). At most 5 lines; errors are one line.

## Free CC0 assets (Poly Haven)

### `vb.ph_search(query='', type='hdri', limit=8, category=None)`

Search Poly Haven (CC0): type hdri|texture|model. Returns 'id  Name  [categories]' lines.

### `vb.ph_texture(query, material=None, res='1k', scale=1.0, objs=None, displacement=False, projection='box')`

PBR material from a Poly Haven texture (id or search words): color, roughness, normal, metal
(+ displacement) with correct color spaces. projection='box' (default): real-world tile size, no UVs
needed; 'uv': uses the UV map (scale = repeats). Assigns to objs if given. Returns the material.

### `vb.ph_hdri(query='studio', res='2k', strength=1.0, rotation=0.0)`

Download a Poly Haven HDRI (id or search words) and light the world with it. Returns the asset id.

### `vb.ph_model(query, res='1k', loc=None, coll=None)`

Import a Poly Haven model (id or search words) as glTF into its own collection. Returns the objects.

## Add-on development

### `vb.reload_addon(name)`

Reload an add-on / extension after editing its files: disable, drop its modules, enable again.
name: module name or a unique part of it (also 'bl_ext.user_default.my_ext'). Returns a status line.

## Game assets (flow, stops, conventions: game-assets.md; jointed props: rigs.md)

### `vb.asset(target, **config)`

Declare/configure a game asset ('#Collection' or 'RootObject'). Keys: rigid_groups={group: [parts]},
merge='all'|'none'|'material'|'collection'|{mesh: [parts]}, pivots={mesh: 'origin'|'base'|'center'|EmptyName}, texsets={set: [meshes]}, plus profile keys
(engine, platform, camera, importance, workflow, texel, res, margin_px). kind='jointed' + joints={group:
{parent, pivot, axis, limits}}: rigid groups as bones, one SK_ mesh. A nested asset (a sub-collection or
child root with its own config) is not part of this one, unless inputs=['#Sub'] takes its objects in as parts.
Only given keys become explicit.

### `vb.game_profile(**kw)`

File-wide target profile (defaults for every asset): engine, platform, camera, importance, workflow, texel,
res, margin_px, merge, nanite. No args: show it.

### `vb.finalize(target, budget_s=None, atomic=False, dry_run=False)`

Run the whole pipeline (plan .. export, the steps that apply) in order; done steps cost nothing, so it is
also the way to bring an asset up to date after a change. Ends with a vb.qa report (advice, never blocking).
Bake/texture jobs get what is left of budget_s (default 60 s): past it the job line comes back and calling again
resumes the same run (vb.cancel(job) ends it). Output: 1 line when nothing changed, else <= 15 lines.
atomic=True: all or nothing - a failure, conflict or cancelled job undoes the whole run (state before it is
back, the last export stays published); an open run survives save/load, vb.rollback(target) discards it.
dry_run=True: which steps would run. Engine checks stay separate: vb.engine_verify.

### `vb.finalize_all(targets=None, budget_s=None)`

Run vb.finalize for several assets (default: all registered in the scene) with one shared budget, then check
the set for consistency (texel density, units, pivot convention, export names). One line per asset; a job line
means: call again.

### `vb.status(target)`

Pipeline state of an asset: one line per step (todo/done/stale/edited/conflict/missing/failed).

### `vb.plan(target, **params)`

Resolve parts, rigid groups, export meshes, pivots, collision, sockets, texture sets. Conflicts stop here.

### `vb.pivot(target, force=None, dry_run=False)`

Pivot per export mesh from pivots={mesh: 'origin'|'base'|'center'|EmptyName} (default origin = first
part's origin). base/center use the parts' bounding box in the first part's rigid frame, so the pivot moves
with its rigid group.

### `vb.rig(target, mode='rigid', armature=None, root='root', force=None)`

Jointed props (kind='jointed'): SKEL_<Asset>, an armature with one bone per rigid group (name = group, parent
and pivot from joints=, root group = bone `root`), pose limits on the joint axis. The parts are weighted rigidly
to their bone by skin. A re-run keeps the active action. mode='authored' / armature= come later (13.2).

### `vb.skin(target, mode='rigid', source=None, max_influences=4, smooth=1, force=None)`

Jointed props: weights on SK_<Asset>. mode='rigid': every part of a rigid group gets weight 1.0 on that
group's bone (vertex groups named like the bones, modifier VB_Armature). max_influences and smooth are stored but do
not reach the engines yet (the export uses 4 influences; this changes in 13.2). mode='authored'|'transfer' and
source= come later (13.2).

### `vb.animation(target, actions=None, loop=None, root_motion=False, fps=None, force=None)`

Jointed props: the actions <Asset>_<Clip> on SKEL_<Asset> (or the names in actions=) become clips. They may key
pose bones of the rig only. loop: None = the action's Cyclic flag, True/False for all, {clip: bool}; fps: None =
the scene's. Each clip is sampled at start, middle and end for the engine comparison; frame, active action and
pose stay as they were. root_motion=True comes later (13.4).

### `vb.hardsurface(target, force=None, **params)`

Midpoly parts: smooth by angle + bevel (width: 4 px at the design camera or 1.5% of the part, at most 30% of
its thinnest side, 1..25 mm; segments from the silhouette error, angle=30) + weighted normals by face strength
(flat faces keep exactly flat normals, only the chamfer shades round), as modifiers on the source. Hand-edited
modifier values are kept and adopted.

### `vb.highpoly(target, force=None, **params)`

highlow parts: register an authored <Part>_high (+ floaters <Part>_high_<x>, or pairs=) or build one:
method='subd' (support bevel + subdivision level=2), 'remesh' (voxel remesh + polish, rounds edges) or 'source'
(the source is the high, e.g. a sculpt or scan; lowpoly reduces it) or 'intake' (the cleaned AI import <Part>_clean,
vb.clean), also {part: method}.

### `vb.lowpoly(target, force=None, **params)`

highlow parts: the low per part, compared with the profile's triangle recommendation. Default: the source
with its hardsurface modifiers, or an authored <Part>_low. reduce=True (or {part: True|tris}, always for
highpoly method='source'): <Part>_reduced, the high decimated to the coarsest mesh within max_px pixels at the
design camera (default: the platform's silhouette error) or to the given triangles; freeze bakes onto it.

### `vb.freeze(target, force=None, uv=None, dry_run=False)`

Bake mesh per part: evaluated source, triangulated once, world placement. Baked and exported as-is.
uv='transfer' carries the old bake meshes' UVs (hand-moved islands too) over the surface onto the new ones; faces
without a unique match stop it safely (force=['Body_bake'] re-unwraps that mesh instead).

### `vb.unwrap(target, layout=None, force=None, paint=None, **params)`

Seams (sharp edges, angle, box charts) + angle-based unwrap + joint packing per texture set; reports achieved
px/m against the target (texel='auto': design camera px/m x importance). res='auto' picks the smallest
power-of-two texture (square or 2:1, capped at the platform maximum: then a warning lists the alternatives);
res=[w, h] packs with isotropic texels; udim=True (Unreal only) spreads whole parts over tiles at one density
(bake, texture, merge and export then work per tile: tiled images, T_<..>_<Map>.1001.png).
layout=<function(objs)> applies and registers a named reference layout ('auto' goes back). A new layout under
paint layers is a conflict unless paint='transfer'.

### `vb.bake(target, maps=None, budget_s=None, force=None, **params)`

Bake maps in the background worker, one unit per map and part (AO per rigid group): maps=None is
('ao', 'position'); also 'normal', 'curvature', 'thickness', 'id', 'basecolor', 'metallic', 'roughness', 'height'
(highlow relief: the high's distance from the low, for vb.texture(height=True)).
delight=None|'auto'|0..1 (AI colour: divide out baked-in light; docs/intake.md).
samples=64 (AO), supersample=None (2x up to 2048), margin_px=res/128, ao_distance=10% of the largest part.
Waits up to budget_s (default 25 s), else returns the job line; calling again resumes the same job.
vb.cancel(job_id) stops it. Details: docs/bake.md.

### `vb.texture(target, materials=None, budget_s=None, force=None, **params)`

Game textures from material presets (wood, painted_metal, steel, iron, rope, plastic, rubber, glass, stone, concrete, plaster, fabric, leather, ceramic) with procedural
layers on the bakes (wear on convex edges, dirt in AO, scratches, grain, detail normals): materials={material or
part name: preset or {'preset': .., 'color': (r, g, b) linear, 'wear': 0.5, ..}}; a part name wins. 'emission'
(r, g, b) and 'emission_strength' make a slot glow (Emissive map); 'texture': a Poly Haven id as the base layer
(photo colour, roughness, displacement at real size; the layers above stay); height=True adds a Height map (the
'height' bake plus the presets' detail height). See-through: 'alpha' (0-1), 'alpha_mode' ('opaque', 'mask' with
'alpha_cutoff', 'blend'; one mode per texture set, else the step stops: give the part its own set). Own layers
on top: 'layers': [{'mask': 'smoothstep(0.7, 0.9, up)
* noise(5)', 'color': (0.1, 0.3, 0.05), 'roughness': 0.9}] (mask expression over ao, cavity, convex, height, up,
x, y, z, wear, grip ...). Hands wear the surface around *Handle*/*Grip* empties ('grip', 'grips'). Background job
like bake (budget_s); merge then uses the result before the baked maps. Details: docs/texturierung.md.

### `vb.paint(target, path=None, map='BaseColor', texset='main', tile=1001, adopt=False)`

Register an image (PNG with alpha, painted on the current UV layout) as a paint layer: merge lays it over
map ('BaseColor', 'Normal', 'ORM') of texset; with UDIM on tile (1001, 1002, ...: the image covers that tile's
0-1 square). A later new layout is a conflict unless vb.unwrap(..., paint='transfer') moves the layers (UDIM:
onto the tiles their triangles moved to, one layer per tile; docs/texturierung.md).
adopt=True: painting straight into the merged maps (T_<Asset>_<Map>, backed up while merge reports it edited)
becomes layers of the changed texels (UDIM: one per painted tile), then merge runs again.

### `vb.merge(target, force=None, **params)`

Export meshes from the plan: parts joined without welding (normals, UVs, triangulation exact) in pivot
space, one game material per texture set (BaseColor, Normal, ORM with the baked AO).

### `vb.lod(target, lods=None, force=None, **params)`

LOD levels per export mesh with a bounded image error: lods='auto' (up to 3), a number, or 'none';
lod_ratio=0.5 per level, lod_min_tris=64. Seams, hard edges and borders keep their corners, normals come from
LOD0; each level gets the screen size at which its measured error shows with the platform's silhouette pixels
(pc 0.5 px, mobile 1 px). Authored <mesh>_LOD1, _LOD2 ... replace the automatic levels. Details:
docs/lod-kollision.md.

### `vb.collision(target, collision=None, force=None, **params)`

Collision bodies per export mesh: 'auto' (default: one convex hull, per part when the parts fill under 60 %
of it, convex pieces when the bodies are still mostly air), 'box', 'convex', 'parts', 'decompose' (convex pieces
of a concave mesh, up to 8), 'none', or {mesh: mode}; coll_max_verts=32. Authored UCX_<mesh>... (or <part>-col) always win.
Hidden working objects <mesh>_col_NN; export_game names them UCX_<mesh>_NN. Details: docs/lod-kollision.md.

### `vb.export_game(target, engine=None, out=None, force=None, dry_run=False, compress=None)`

Export for an engine (default from the profile): unreal = one FBX per export mesh with its UCX_/SOCKET_ and
textures (+ T_*_Normal_DX.png), godot = one GLB (y-up, embedded textures, -convcolonly collision). Reimport and
file checks (dims, tris, slots, UVs, collision, sockets, normals, tangents) must pass before anything is
published to out (default <blend dir>/export/<engine>/<Asset>/) with manifest.json. Texture compression per
map from the asset config (vb.asset(..., compress={'ORM': 'high'})) or this call's compress= (maps BaseColor, Normal, ORM, Emissive,
Height; quality normal|high). compress re-runs only the export; platform and other profile keys re-run the
whole pipeline (vb.finalize).

### `vb.engine_verify(target, engine=None, renderers=None, budget_s=None, force=None, **params)`

Check the published export in a persistent test project of the engine (default from the profile): meta
(bounds, triangles, UVs, slots, sockets, collision, pose) and material (render vs Blender references under
grazing lights, a highlight from the camera for roughness/metallic; Godot: forward_plus and mobile) and channels (substitute unlit material: basecolor, world
normal, roughness, metallic, ao and silhouette vs Blender; the why names swapped ORM channels, sRGB, a flipped
green channel). Fully verified = all three pass. Background job: waits up to budget_s (default 25 s), calling
again resumes. No renders while a fullscreen app runs (material and channels skipped). Engines: VIBEBLEND_UE,
VIBEBLEND_GODOT, else searched.

### `vb.qa(target, fix=None, max_iter=3, budget_s=None)`

Checks for the current state (topology, pivot, shading, silhouette, budget, naming, collision, size; UVs
after unwrap; bakes after bake): one line when clean, else <= 12 lines with stable ids; later runs report
new/fixed/left. Checks of steps that did not run yet wait. fix='safe' applies the findings' corrections as
parameter changes (earliest step first, at most max_iter rounds, never over protected outputs) and reruns the
affected steps; a bake job past budget_s pauses it until the next call.

### `vb.qa_waive(finding_id, reason)`

Mark a finding as intended (it is no longer reported).

### `vb.qa_view(finding_id, target=None)`

Marked 256 px crop of the spot a finding of the last vb.qa names: caption + file path (one line when the id
is unknown or fixed). The image itself: the view tool with mode='qa', target='<finding id>'.

### `vb.ref_compare(target, ref, res='4k')`

Measure the asset against a reference prop (Poly Haven id or .glb/.gltf/.fbx/.obj): one line of ratios ours /
reference for silhouette, size, triangles, texel density and normal detail (docs/referenz.md).

### `vb.adopt(name)`

Accept a hand-edited VibeBlend output (e.g. 'Body_bake' after moving islands): the steps that made it keep it
(freeze/highpoly only re-place it, unwrap packs the rest around its pinned islands) and report locked, or frozen
once their inputs change. force=['Body_bake'] on a step regenerates it.

### `vb.rollback(target, to=None, steps=1)`

Undo the last step run(s) of one asset, or every run after the last run of step `to`. Every step counts:
objects, modifiers, UVs, paint layers and params come back, a bake or texture run's maps too (a job of it
still running is cancelled), and an export run writes back the files and manifest entry it replaced.

### `vb.cancel(job_id)`

Stop a background job (bake); its results are never released.

## AI meshes (game/intake)

### `vb.intake(path, name=None, dims=None, height_m=None, up=None, front=None, kind=None, tool=None, license=None)`

Import an AI-generated GLB/OBJ/FBX as asset '#Name' (name or file stem): one mesh in metres, upright, pivot at
the base centre, transforms applied (front -Y only with front=; 'auto' never turns it). Size: height_m, dims
(number = longest side, or x, y, z of the normalised frame, after up/front), else the file, else a size table by
name (unit-cube exports). up/front name axes as imported ('auto' keeps the file's up); kind
'hardsurface'|'organic'; tool and license are recorded. Reads files only, never starts a generator. Vertex
colours are kept; dropped layers are listed in the line. The same file again re-normalizes in place; what the
call omits (size, up, front, kind) stays as the record has it, dims='file' takes the file's own size back.

### `vb.clean(target, force=None, **params)`

Intake assets only: the cleaned high <Part>_clean per part, the import untouched. Welds the triangle soup,
turns faces outward, counts non-manifold edges and points (open borders are holes_left). Params: fragments,
internal, holes_mm, remesh, max_tris. One line; the numbers are in the step's record.
