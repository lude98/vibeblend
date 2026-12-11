# Node DSL

Used by `vb.shader`, `vb.nodes`, `vb.gn`, and returned by `inspect mat:Name` / `vb.dump`. Round-trippable: dump -> edit text -> apply. Applying is idempotent.

```
Node graphs as compact, round-trippable text.

The same format is produced by dump() (inspect) and consumed by apply(), so the
model can read a material / geometry-nodes tree, edit a few lines and send them
back. ~5-10x fewer tokens than equivalent bpy code.

Syntax (one statement per line, '#' starts a comment):
  noise = TexNoise; Scale=8; Detail=4          create-or-update node 'noise' (type alias or bl_idname)
  noise; Roughness=0.7                         set values on an existing node
  noise.Fac > bsdf.Roughness                   link (socket by name, identifier, or #index)
  noise > ramp                                 link first output -> first matching input
  -noise                                       remove node        -a.X > b.Y   remove link
  in Count: Int = 10 [1..100]                  group interface input  (node groups / geometry nodes)
  out Geometry: Geometry                       group interface output
Values: 0.5  (1,2,3)  #ff8800 (sRGB hex -> linear)  MULTIPLY (enum)  'text'  True
Keys: node properties (operation=MULTIPLY, data_type=FLOAT) or input sockets ("Base Color"=#fff).
  Key=node.Socket links instead of setting:  pts = MeshCircle; Vertices=in.Count
Pseudo keys: ramp=[(0,'#000'),(1,'#fff')] ramp_interp=EASE  image=/path/or/name.png
Node refs 'in' / 'out' mean Group Input / Group Output (or the material/world output).
Statements are idempotent: re-sending the same text does not duplicate nodes or links.
```
