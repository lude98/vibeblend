# Beispiel-Assets

`python scripts/beispiel_assets.py` baut die Beispiele aus `examples/game_assets/` (je ein Bake-Weg; der Hammer ohne Vorlagemodell aus `vb.loft`) von der Grobform bis zum geprüften Export für Unreal und Godot, über `vb.finalize` (Texturen 1024 px). Tokens = Zeichen / 4 aller Tool-Ausgaben, ohne Bilder; Ziel ≤ 3000 je Asset (Spezifikation §20).

| Asset | Weg | Aufrufe | Tokens | s | Teil 1 cm verschoben: s / Tokens | ohne Änderung |
|---|---|---:|---:|---:|---|---|
| AmmoBox | midpoly | 5 | 324 | 249 | 69 / 156 | `finalize AmmoBox: unchanged (13 steps); qa clean (37 checks)` |
| Toolbox | bevelbake | 11 | 473 | 1179 | 806 / 265 | `finalize Toolbox: unchanged (13 steps); qa clean (37 checks)` |
| GasCanister | highlow | 4 | 292 | 196 | 112 / 221 | `finalize GasCanister: unchanged (13 steps); qa new 0, fixed 0, left 2` |
| Hammer | midpoly, vb.loft | 3 | 225 | 110 | 49 / 126 | `finalize Hammer: unchanged (11 steps); qa clean (37 checks)` |

Die Zeile Toolbox stammt vom 9. Dezember 2026 von einem Windows-Rechner (Blender 5.2.2, begrenzte CPU, CPU-Bake, Rechner nebenher ausgelastet), nach `wear=0.7` am Stahl; ihre Zeiten sind nicht mit den übrigen Zeilen vergleichbar. Das Bild zeigt noch den Stand davor.

## AmmoBox (midpoly)

![AmmoBox: vorn 3/4 und hinten 3/4, exportiertes GLB in Cycles](bilder/beauty_AmmoBox.jpg)

```
>>> vb.finalize('#AmmoBox')   # 61.3s
finalize AmmoBox: waits for bake: job 1 running · bake/curvature/Lid · 11/36 complete · last progress 1s ago; call again to resume
  plan: 8 parts (2 highlow, 6 midpoly), 2 groups, 2 meshes, 1 texset, target 10…
  pivot: SM_AmmoBox_Body origin, SM_AmmoBox_Lid Hinge
  hardsurface: 8 parts, bevel 1.8-3.6mm x2, 2 highlow smooth, +544 tris
  highpoly: 2 authored, 130.4k tris
  lowpoly: 2 parts from source, 216 tris
  freeze: 8 bake meshes, 2.6k tris
  unwrap: 41 islands, 1326 px/m (target 1024), UV use 64%, 1024x1024, margin 8px
>>> vb.finalize('#AmmoBox')   # 60.8s
finalize AmmoBox: waits for bake: job 1 running · bake/thickness/Lid · 19/36 complete · last progress 6s ago; call again to resume
>>> vb.finalize('#AmmoBox')   # 68.8s
finalize AmmoBox: paused before export (budget 60 s used); call again to resume
  bake: 6 maps, 2 AO groups, 1024x1024 (ss 2), CPU, 161.4s, miss 0.0%
  texture: 1 set at 1024x1024, 3 materials, 6.0s, PBR valid
  merge: SM_AmmoBox_Body + SM_AmmoBox_Lid, 2.6k tris, 1 mat
  lod: SM_AmmoBox_Body 536/402, screen 1.0/.28; SM_AmmoBox_Lid 2.0k/1.0k/768, s…
  collision: SM_AmmoBox_Body 1 box; SM_AmmoBox_Lid 1 box
>>> vb.finalize('#AmmoBox')   # 46.6s
finalize AmmoBox: done in 17.2s (1 ran, 12 unchanged)
  export: unreal 2 base FBX, 3 LOD FBX, 2 UCX, 0 sockets, reimport pass
  qa: clean (37 checks)
>>> vb.export_game(godot)   # 8.3s
export AmmoBox: godot 1 GLB, 2 meshes, 3 LODs, 2 collision, 0 sockets, reimport pass
```

## Toolbox (bevelbake)

![Toolbox: vorn 3/4 und hinten 3/4, exportiertes GLB in Cycles](bilder/beauty_Toolbox.jpg)

```
>>> vb.finalize('#Toolbox')   # 78.8s
finalize Toolbox: waits for bake: job 1 running · bake/ao/all · 7/44 complete · last progress 6s ago; call again to resume
  plan: 9 parts (5 bevelbake, 2 highlow, 2 midpoly), 1 groups, 1 meshes, 1 texs…
  pivot: SM_Toolbox origin
  hardsurface: 9 parts, bevel 1.8mm x2, 5 bevelbake r 2.4-3.91mm, 2 highlow smo…
  highpoly: 2 authored, 641.0k tris
  lowpoly: 2 parts from source, 216 tris
  freeze: 9 bake meshes, 2.3k tris
  unwrap: 56 islands, 1109 px/m (target 1024), UV use 89%, 1024x1024, margin 8px
>>> vb.finalize('#Toolbox')   # 76.0s
finalize Toolbox: waits for bake: job 1 running · bake/curvature/Box · 8/44 complete · last progress 1s ago; call again to resume
>>> vb.finalize('#Toolbox')   # 78.6s
finalize Toolbox: waits for bake: job 1 running · bake/thickness/Box · 17/44 complete · last progress 4s ago; call again to resume
>>> vb.finalize('#Toolbox')   # 82.7s
finalize Toolbox: waits for bake: job 1 running · bake/thickness/Box · 17/44 complete · last progress 87s ago; call again to resume
>>> vb.finalize('#Toolbox')   # 78.4s
finalize Toolbox: waits for bake: job 1 running · bake/position/Box · 26/44 complete · last progress 2s ago; call again to resume
>>> vb.finalize('#Toolbox')   # 97.1s
finalize Toolbox: paused before merge (budget 60 s used); call again to resume
  bake: 6 maps, 1 AO group, 1024x1024 (ss 2), CPU, 416.0s, miss 0.0%
  texture: 1 set at 1024x1024, 3 materials, 9.9s, PBR valid
>>> vb.finalize('#Toolbox')   # 93.4s
finalize Toolbox: paused before lod (budget 60 s used); call again to resume
  merge: SM_Toolbox, 2.3k tris, 1 mat
>>> vb.finalize('#Toolbox')   # 84.1s
finalize Toolbox: paused before collision (budget 60 s used); call again to resume
  lod: SM_Toolbox 2.3k/1.2k, screen 1.0/.27 | warn: SM_Toolbox_LOD1: texture sw…
>>> vb.finalize('#Toolbox')   # 143.7s
finalize Toolbox: paused before export (budget 60 s used); call again to resume
  collision: SM_Toolbox 1 convex (30 verts, 18mm)
>>> vb.finalize('#Toolbox')   # 281.7s
finalize Toolbox: done in 192.2s (1 ran, 12 unchanged)
  export: unreal 1 base FBX, 1 LOD FBX, 1 UCX, 0 sockets, reimport pass
  qa: clean (36 checks); 1 wait for bake_compare
>>> vb.export_game(godot)   # 75.2s
export Toolbox: godot 1 GLB, 1 meshes, 1 LODs, 1 collision, 0 sockets, reimport pass
```

## GasCanister (highlow)

![GasCanister: vorn 3/4 und hinten 3/4, exportiertes GLB in Cycles](bilder/beauty_GasCanister.jpg)

```
>>> vb.finalize('#GasCanister')   # 61.1s
finalize GasCanister: waits for bake: job 17 running · bake/thickness/Body · 7/19 complete · last progress 1s ago; call again to resume
  plan: 4 parts (2 highlow, 2 midpoly), 1 groups, 1 meshes, 1 texset, 1 floater…
  pivot: SM_GasCanister origin
  hardsurface: 4 parts, bevel 3.91mm x2, 2 highlow smooth, +896 tris
  highpoly: 2 authored, 1 floater, 108.8k tris
  lowpoly: 2 parts from source, 568 tris
  freeze: 4 bake meshes, 1.9k tris
  unwrap: 40 islands, 941 px/m (target 1024), UV use 52%, 1024x1024, margin 8px
>>> vb.finalize('#GasCanister')   # 60.6s
finalize GasCanister: waits for bake: job 17 running · bake/thickness/Handle · 9/19 complete · last progress 1s ago; call again to resume
>>> vb.finalize('#GasCanister')   # 67.3s
finalize GasCanister: done in 31.0s (6 ran, 7 unchanged)
  bake: 6 maps, 1 AO group, 1024x1024 (ss 2), CPU, 134.2s, miss 0.0%
  texture: 1 set at 1024x1024, 2 materials, 4.3s, PBR valid
  merge: SM_GasCanister, 1.9k tris, 1 mat
  lod: SM_GasCanister 1.9k/944, screen 1.0/.03
  collision: SM_GasCanister 1 convex (30 verts, 16mm)
  export: unreal 1 base FBX, 1 LOD FBX, 1 UCX, 0 sockets, reimport pass
  qa: clean (37 checks)
>>> vb.export_game(godot)   # 5.0s
export GasCanister: godot 1 GLB, 1 meshes, 1 LODs, 1 collision, 0 sockets, reimport pass
```

## Hammer (midpoly, vb.loft)

![Hammer: vorn 3/4 und hinten 3/4, exportiertes GLB in Cycles](bilder/beauty_Hammer.jpg)

```
>>> vb.finalize('#Hammer')   # 60.2s
finalize Hammer: waits for bake: job 26 running · bake/thickness/Head · 4/9 complete · last progress 5s ago; call again to resume
  plan: 2 parts (2 midpoly), 1 groups, 1 meshes, 1 texset, target 1024 px/m, re…
  pivot: SM_Hammer origin
  hardsurface: 2 parts, bevel 3.91mm x2, +256 tris
  freeze: 2 bake meshes, 10.8k tris
  unwrap: 34 islands, 3124 px/m (target 1024), UV use 45%, 1024x1024, margin 8px
>>> vb.finalize('#Hammer')   # 44.3s
finalize Hammer: done in 34.4s (6 ran, 5 unchanged)
  bake: 5 maps, 1 AO group, 1024x1024 (ss 2), CPU, 73.3s
  texture: 1 set at 1024x1024, 3 materials, 9.0s, PBR valid
  merge: SM_Hammer, 10.8k tris, 1 mat
  lod: SM_Hammer 10.8k/5.4k/2.7k/2.1k, screen 1.0/1.0/.24/.02
  collision: SM_Hammer 1 convex (32 verts, 7mm)
  export: unreal 1 base FBX, 3 LOD FBX, 1 UCX, 0 sockets, reimport pass
  qa: clean (37 checks)
>>> vb.export_game(godot)   # 4.5s
export Hammer: godot 1 GLB, 1 meshes, 3 LODs, 1 collision, 0 sockets, reimport pass
```
