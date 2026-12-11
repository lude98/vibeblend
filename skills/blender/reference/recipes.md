# Recipes (verified on Blender 4.2–5.3)

Every `python` block here runs in tests/test_docs.py against each supported Blender version.
Paste a block into the `python` tool (or `vb py`) and adapt it.

## Scene setup: product shot

```python
vb.clear()
o = vb.mesh('monkey', 'Hero', mat=vb.mat('Gold', '#d4a017', metal=1, rough=.25), smooth=True)
vb.mod(o, 'SUBSURF', levels=2, render_levels=2)
vb.ground(o)
vb.studio(o, bg='#202020')          # key/fill/rim area lights, floor, camera
vb.frame_camera(margin=1.3)
vb.engine('EEVEE', samples=32, res=(1280, 720))
```

## Procedural materials

Stone with bump (node DSL; `bsdf` refers to the default Principled BSDF):
```python
vb.shader('Stone', """
tc = TexCoord
noise = TexNoise; Scale=12; Detail=10
vor = TexVoronoi; Scale=5
ramp = ValToRGB; ramp=[(0.2,'#3d3a36'),(0.8,'#9a948c')]
bump = Bump; Strength=0.35
tc.Object > noise.Vector
tc.Object > vor.Vector
vor.Distance > ramp.Fac
ramp.Color > bsdf.Base Color
noise.Fac > bump.Height
bump.Normal > bsdf.Normal
bsdf; Roughness=0.85
""")
vb.assign(vb.mesh('cube', 'Block'), 'Stone')
```

Glass, emission, coat, and alpha (plain `vb.mat` parameters):
```python
glass = vb.mat('Glass', '#ffffff', rough=0, transmission=1, ior=1.45)
neon  = vb.mat('Neon', '#000000', emit='#00e5ff', emit_strength=20)
paint = vb.mat('CarPaint', '#8b0000', metal=.6, rough=.35, coat=1, **{'Coat Roughness': .05})
ghost = vb.mat('Ghost', '#88ccff', alpha=.3)
for i, m in enumerate((glass, neon, paint, ghost)):
    vb.mesh('uvsphere', f'Ball{i}', radius=.5, loc=(i * 1.2, 0, .5), mat=m, smooth=True)
```

Image textures (`image=` loads a file or reuses an image by name):
```python
img = bpy.data.images.new('albedo', 64, 64)            # stand-in for a real texture file
vb.shader('Tex', """
tex = TexImage; image=albedo
map = Mapping; Scale=(2,2,2)
tc = TexCoord
tc.UV > map.Vector
map.Vector > tex.Vector
tex.Color > bsdf.Base Color
""")
```

Read a material as DSL, change one line, and send it back (the `inspect` tool shows the same text for `mat:Demo`):
```python
m = vb.mat('Demo', '#888888')
vb.shader(m, "noise = TexNoise; Scale=12\nnoise.Fac > bsdf.Roughness")
print(vb.dump(m))
vb.shader(m, "noise; Scale=20")
```

## World lighting

```python
vb.world(sky=True)                                   # physical sky (5.x: MULTIPLE_SCATTERING)
vb.world(color='#1b2330', strength=.6)               # flat colour
# vb.world(hdri='/path/studio.exr', strength=1.2, rotation=90)
```

## Free CC0 assets from Poly Haven (needs internet; cached in ~/.cache/vibeblend)

Search first, then use an id (or search words: the best match is taken). Textures come as full PBR
materials (colour sRGB; roughness, normal, metal Non-Color) at their real-world tile size, box-projected
so no UV unwrap is needed (`projection='uv'` to use the UV map; `scale=2` = twice as dense).
```python
# no-test (network)
print(vb.ph_search('rock', 'texture', 5))            # id  Name  [categories]  2x2m
vb.clear()
floor = vb.mesh('plane', 'Floor', size=10)
box = vb.mesh('cube', 'Crate', loc=(0, 0, 1)); vb.mod(box, 'BEVEL', width=.03, segments=3)
vb.ph_texture('wood_floor', objs=floor)
vb.ph_texture('rusty metal', objs=box, res='2k')
vb.ph_hdri('studio small 09', strength=1.2, rotation=45)
chair = vb.ph_model('modern arm chair 01', loc=(2.5, 0, 0))
vb.camera((7, -7, 4), box); vb.frame_camera(margin=1.2)
```

## Check the shot without spending image tokens

```python
vb.clear()
h = vb.mesh('monkey', 'Hero'); vb.ground(h)
vb.mesh('cylinder', 'Pole', radius=.1, depth=4, loc=(-1.6, 1, 2))
vb.studio(h)
print(vb.frame())              # in frame / cut off (which edge) / outside / hidden behind X, fill %, margins, hints
vb.frame_camera(margin=1.2)    # frames the subject (ground planes and backdrops are ignored)
print(vb.frame(subject='Hero'))
```
The `view` tool gives the same report with `mode='text'`; camera views, renders and material views
append it (plus an exposure line) automatically.

Spatial mistakes are hard to spot in coordinates. Every `python` call already appends a `check:` line when new or
moved objects float, sink or intersect; `vb.check()` (or `inspect check`) lists all problems in the scene with fixes:
```python
vb.clear()
floor = vb.mesh('plane', 'Floor', size=10)
vb.mesh('cube', 'Crate', loc=(0, 0, 1))
vb.mesh('uvsphere', 'Ball', radius=.5, loc=(3, 0, 1.2))        # floats 0.7 m
vb.mesh('uvsphere', 'Clash', radius=.6, loc=(.9, 0, 1))        # intersects the crate
print(vb.check())
vb.ground('Ball'); vb.obj('Clash').location.x = 2
print(vb.check('Ball,Clash'))
```
Materials are checked too, without rendering: missing image files (render magenta), nothing connected to the
Material Output (black), image textures on meshes without UVs (one flat colour) and data maps (roughness,
normal) left in sRGB, also inside node groups (`group Bark > image ...`), plus setups that render a constant
(texture Scale 0, Mapping without input, divide by 0) or nothing (Alpha 0). `vb.uv(objs, size=1)` adds
world-scale box UVs (1 UV unit = `size` metres, so a tiling texture has the same real size on every object);
`method='smart'` unwraps into unique islands for baking.
Meshes built from data are also checked for wrong normals (inside out, mixed winding: dark glass, broken
booleans) -> `vb.fix_normals(objs)`, and BOOLEAN cutters for holes (a plane needs SOLIDIFY first).
```python
img = bpy.data.images.new('Checker', 256, 256); img.generated_type = 'COLOR_GRID'
m = vb.mat('Tiles'); nt = m.node_tree
tex = nt.nodes.new('ShaderNodeTexImage'); tex.image = img
nt.links.new(tex.outputs['Color'], nt.nodes['Principled BSDF'].inputs['Base Color'])
me = bpy.data.meshes.new('Slab')                    # meshes built from data have no UVs
me.from_pydata([(0, 0, 0), (4, 0, 0), (4, 2, 0), (0, 2, 0)], [], [(0, 1, 2, 3)])
slab = bpy.data.objects.new('Slab', me); bpy.context.scene.collection.objects.link(slab)
vb.assign(slab, m)
print(vb.check('Slab'))     # Slab has no UV map but material Tiles maps image 'Checker' by UV ... -> vb.uv(['Slab'])
vb.uv(slab, size=1)
```

## Geometry Nodes

Scatter instances on a surface with an exposed density input:
```python
ground = vb.mesh('grid', 'Ground', size=10, subdiv=10)
rock = vb.mesh('icosphere', 'Rock', radius=.25, subdiv=1, loc=(0, 0, -5))
vb.gn(ground, """
in Density: Float = 2.0 [0..50]
in Seed: Int = 0
dist = DistributePointsOnFaces; Density=in.Density; Seed=in.Seed
info = ObjectInfo; Object='Rock'
rot = RandomValue; data_type=FLOAT_VECTOR; Max=(0,0,6.283)
scale = RandomValue; data_type=FLOAT; Min=0.5; Max=1.5
inst = InstanceOnPoints
join = JoinGeometry
in.Geometry > dist.Mesh
dist.Points > inst.Points
info.Geometry > inst.Instance
rot.Value > inst.Rotation
scale.Value > inst.Scale
in.Geometry > join.Geometry
inst.Instances > join.Geometry
join > out.Geometry
""")
vb.gn_set(ground, Density=5, Seed=3)
```

Procedural object from nothing (a parametric ring of cubes):
```python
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

## Modeling with bmesh (no edit-mode context needed)

```python
import bmesh
o = vb.mesh('cube', 'Stairs', size=1)
with vb.bm(o) as b:
    bmesh.ops.delete(b, geom=b.verts[:], context='VERTS')
    for i in range(8):
        bmesh.ops.create_cube(b, size=1, matrix=Matrix.Translation((0, i * .3, i * .2)) @ Matrix.Diagonal((2, .3, .2 * (i + 1), 1)))
vb.ground(o)
```

Edit-mode operators when there's no data-API equivalent:
```python
o = vb.mesh('cube', 'Beveled')
with vb.edit(o):
    bpy.ops.mesh.select_all(action='SELECT')
    bpy.ops.mesh.bevel(offset=.1, segments=3)
```

## Layout, duplicates, collections

```python
src = vb.mesh('cylinder', 'Pillar', radius=.2, depth=3)
vb.ground(src)
copies = [vb.dup(src, linked=True, loc=(x * 2, 0, 1.5)) for x in range(1, 6)]
vb.move([src] + copies, vb.collection('Colonnade'))
tree = vb.mesh('cone', 'Tree', radius=.4, depth=1.5)
trees = vb.scatter(tree, count=30, area=20, seed=1, spacing=1)
vb.delete(tree)                 # copies share its mesh; the template would stand inside a pillar
```

## Animation

Turntable with linear interpolation, plus a camera dolly:
```python
o = vb.mesh('monkey', 'Spin')
vb.frames(1, 120, fps=30)
vb.animate(o, 'rotation_euler', {1: (0, 0, 0), 120: (0, 0, 360)}, interp='LINEAR')
cam = vb.camera((0, -8, 2), target=o)
vb.animate(cam, 'location', {1: (0, -8, 2), 120: (0, -5, 1.5)})
[fc.data_path for fc in vb.fcurves(o)]
```

Animate nested properties (light energy, modifier values):
```python
o = vb.mesh('cube', 'Pulse')
bev = vb.mod(o, 'BEVEL', width=.01)
lamp = vb.light('POINT', 100, loc=(2, -2, 2))
vb.animate(lamp, 'data.energy', {1: 100, 30: 2000, 60: 100})
vb.animate(o, 'modifiers["Bevel"].width', {1: .01, 60: .3})
```

## Rendering

Still image with temporary overrides (the scene settings are restored afterwards):
```python
vb.mesh('monkey')
vb.studio()
path = vb.render(engine='CYCLES', samples=8, res=(320, 180))   # no path: a temp PNG, path returned
```

Video file (5.0+ requires `media_type = 'VIDEO'` before `FFMPEG`):
```python
o = vb.mesh('cube', 'Box')
vb.studio(o)
vb.animate(o, 'rotation_euler', {1: (0, 0, 0), 12: (0, 0, 90)})
sc = C.scene
vb.frames(1, 12, fps=24)
vb.engine('WORKBENCH', res=(160, 90))
im = sc.render.image_settings
if hasattr(im, 'media_type'):
    im.media_type = 'VIDEO'
im.file_format = 'FFMPEG'
sc.render.ffmpeg.format = 'MPEG4'
sc.render.ffmpeg.codec = 'H264'
sc.render.filepath = bpy.app.tempdir + 'vb_turntable_'   # or '//name_' next to the .blend
bpy.ops.render.render(animation=True)
```

Depth of field and a second camera:
```python
o = vb.mesh('monkey', 'Subject')
vb.camera((0, -6, 1), target=o, lens=85, dof=o, name='Closeup')
C.scene.camera.data.dof.aperture_fstop = 1.8
vb.camera((8, -8, 6), target=o, name='Wide', active=False)
```

## Compositor (5.x node-group API)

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

## Video sequencer (5.x)

```python
# requires 5.0
sc = C.scene
se = sc.sequence_editor or sc.sequence_editor_create()
a = se.strips.new_effect('Red', 'COLOR', channel=1, frame_start=1, length=48)
a.color = (0.8, 0.1, 0.1)
b = se.strips.new_effect('Blue', 'COLOR', channel=2, frame_start=40, length=48)
b.color = (0.1, 0.2, 0.8)
t = se.strips.new_effect('Title', 'TEXT', channel=3, frame_start=1, length=88)
t.text = 'VibeBlend'
[s.name for s in se.strips_all]
```

## Import / export

```python
o = vb.mesh('monkey', 'Export')
out = bpy.app.tempdir + 'vb_monkey.glb'   # Blender's temp folder, on every OS
vb.export(out, objs=[o])
vb.delete(o)
new = vb.import_file(out)
[x.name for x in new]
```

## Text and curves

```python
vb.text('HELLO', size=1, extrude=.1, bevel=.02, mat=vb.mat('Chrome', '#dddddd', metal=1, rough=.1))
pts = [(math.cos(t / 8) * 2, math.sin(t / 8) * 2, t * .05) for t in range(64)]
vb.curve(pts, 'Spiral', kind='BEZIER', bevel=.05)
```

## Writing / debugging add-on code

Classes registered from the `python` tool stay live in the session. Re-running the block re-registers them, which makes iterating fast:
```python
class OBJECT_OT_vb_hello(bpy.types.Operator):
    bl_idname = 'object.vb_hello'
    bl_label = 'VB Hello'
    def execute(self, context):
        self.report({'INFO'}, 'hello')
        return {'FINISHED'}

if hasattr(bpy.types, 'OBJECT_OT_vb_hello'):
    bpy.utils.unregister_class(bpy.types.OBJECT_OT_vb_hello)
bpy.utils.register_class(OBJECT_OT_vb_hello)
bpy.ops.object.vb_hello()
```
For an installed add-on or extension on disk, edit its files and reload it in place:
```python
# no-test (needs an installed add-on)
vb.reload_addon('my_addon')     # disable, drop modules + stale bytecode, enable; errors show the traceback
```

## Big scenes: stay token-lean

- `scene` with a filter: `scene "MESH,#Props"` or `scene "Tree*"`, and `detail=0` for names only.
- Many objects: use GN instances or `vb.scatter(linked=True)` (shared mesh data) instead of unique meshes.
- Turn the diff off for bulk generation (`diff=false`) and query the parts you need afterwards.
- Undo in headless mode uses a quick snapshot before each `python` call; if that takes over 0.35 s
  (huge scene) it switches itself off and says so. Then use `checkpoint save/restore` deliberately.
