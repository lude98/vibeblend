# LODs und Kollision (Etappe 5)

Zwei Schritte liegen zwischen `merge` und `export_game`. Sie laufen, wenn das Asset sie verlangt
(`vb.lod`, `vb.collision` oder die gleichnamigen Asset-Parameter), oder wenn die Quelle verfasste Stücke enthält.
Ohne beides bleibt der Ablauf `merge → export_game` wie bisher. `vb.qa` empfiehlt sie dann:
- `coll.missing`: Ein Export-Mesh hat keine Kollision.
- `lod.missing`: Unreal ohne Nanite, und ein Export-Mesh hat über 2000 Dreiecke.

```python
# no-test
vb.lod('#Crate')                           # bis zu 3 Stufen ('auto'), lods=2, lods='none'
vb.collision('#Crate')                     # 'auto', 'box', 'convex', 'parts', {'SM_Crate_Lid': 'box'}
vb.export_game('#Crate', engine='unreal')  # SM_X.fbx + SM_X_LOD1.fbx …, UCX_SM_X_NN
```

## LODs

`lod Props: SM_Props 4.7k/2.4k/1.2k/886, screen 1.0/.42/.11/.07`

Jede Stufe hat etwa halb so viele Dreiecke wie die vorige (`lod_ratio=0.5`). Bestimmte Ecken bleiben unverändert:
- an UV-Nähten (Ecken mit verschiedenen UVs)
- an harten Kanten (Ecken-Normalen weichen um mehr als 1° voneinander ab)
- an offenen Rändern

Der Grund: Ränder, Silhouetten-Knicke und UV-Inseln sollen ihre Form behalten. Die Ecken-Normalen jeder Stufe kommen
vom LOD0, also von der Fläche, gegen die die Normal-Map gebacken ist. Jede Ecke liest die Normale auf dem nächsten
LOD0-Dreieck. Sie sucht dabei von einem Punkt knapp innerhalb ihres eigenen Dreiecks aus, so liest eine Ecke an einer
harten Kante ihre eigene Seite.

**Fehler und Umschaltgröße.**
- Der Fehler `e` jeder Stufe ist der größte Abstand zum LOD0, in beide Richtungen gemessen, an Ecken und
  Dreiecksmitten.
- Daraus folgt die Umschaltgröße, also die Unreal-„Screen Size“: der Anteil des Kugeldurchmessers an der Bildhöhe.
  Bei ihr erscheint der Fehler mit genau der Silhouetten-Grenze der Plattform (`pc_high` und `console` 0,5 px,
  `mobile` 1 px):

  `s = 2 r · sil_px / (e · image_px)`

  `r` ist der Radius der Begrenzungskugel um die Mitte der Bounds. Das Sichtfeld kürzt sich heraus, die Formel gilt
  perspektivisch wie orthografisch.
- Für Godot gilt der Abstand in Metern beim Bemessungsfall der Kamera: `d = e · image_px / (2 tan(fov/2) · sil_px)`.
- Die Werte sind auf höchstens 1,0 begrenzt und fallen streng.

**Abbruch.**
- Unter `lod_min_tris=64`, oder wenn eine Stufe weniger als 20 % spart, ist Schluss.
- Fällt die Umschaltgröße unter 0,02, wird die Stufe zweimal mit der halben Reduktion wiederholt, dann verworfen. Das
  passiert dort, wo der Collapse wenig Freiheit hat und eine Ecke neben die Fläche setzt.
- Die Testkiste (216 und 108 Dreiecke, fast alles harte Kanten) bekommt deshalb keine Stufe:
  `SM_Crate_Body no level saves 20%`.

**Textur.** Für jede Dreiecksmitte einer Stufe wird der LOD0-Punkt mit derselben UV gesucht. Bei gestapelten Inseln
gilt der nächste Kandidat. Fällt die Mitte in eine Lücke zwischen den UV-Inseln von LOD0, gilt der nächste Punkt der
nächsten Insel. Liegt er weiter als `2 e` (mindestens zwei Texel) entfernt, auf mehr als 1 % der Dreiecke, meldet der
Schritt `lod_uv`: Die Textur schwimmt.

**Je Stufe fortsetzbar** (Spezifikation §13). Jede Reduktion legt der Schritt samt Messung sofort im Store ab. Der
Schlüssel ergibt sich aus den Dreiecken des Export-Meshes, den gesperrten Ecken, dem Anteil und der Blender-Version.
Ledger `lod_cache` hält die letzten 24 je Asset, ältere verlassen den Store.
- Bricht ein Lauf ab, setzt der nächste bei der Stufe fort, an der er stand.
- `lods=3` nach `lods=2`, andere Umschaltgrößen (Profil, Kamera) und ein Rollback mit erneutem Lauf übernehmen die
  fertigen Stufen. Der Ledger-Eintrag `reused` zählt sie.

**Verfasste Stufen.**
- Objekte `<Export-Mesh>_LOD1`, `_LOD2` … in der Quelle ersetzen die Automatik für dieses Mesh. Sie sind keine Teile.
- Fehler und Umschaltgröße werden gemessen.
- Lücken in der Nummerierung oder Stufen ohne passendes Export-Mesh stoppen `plan`.
- Eine abweichende Slot-Zahl meldet `lod_slots`. Eine eigene UV-Abwicklung, die nicht zum Texturset passt, meldet
  `lod_uv`.

## Kollision

`collision Crate: SM_Crate_Body 1 convex (32 verts, 4mm); SM_Crate_Lid 1 box`

| Modus | Körper |
|---|---|
| `box` | kleinster Quader, gesucht unter den Pivot-Achsen und den Rahmen der Hüllenflächen; die Pivot-Achsen gewinnen, solange der gedrehte Quader nicht mehr als 2 % kleiner ist |
| `convex` | konvexe Hülle des Meshes. Hat sie mehr als `coll_max_verts=32` Ecken: Hülle der Stützpunkte in k Richtungen (sechs Achsen, acht Diagonalen, Fibonacci-Kugel), k wächst, solange die Ecken passen. Die Zeile nennt den größten Abstand einer Mesh-Ecke außerhalb |
| `parts` | eine konvexe Hülle je Teil |
| `decompose` | konvexe Stücke eines konkaven Meshes (ein Tisch aus einem Mesh), höchstens 8, siehe unten |
| `auto` | `convex`, außer die Hüllen der Teile füllen weniger als 60 % der Gesamthülle (L-Form, Rahmen): dann `parts`. Füllt das Mesh auch dann weniger als 60 % seiner Körper: `decompose`, wenn das mehr Körper ergibt |

**Zerlegung** (`decompose`), Zeile `SM_Table 5 convex (decomposed, 100% solid)`:

1. Die Teile werden je für sich voxelisiert (32 Zellen auf der langen Seite, Strahl-Parität je Spalte), damit sich
   überlappende Teile massiv bleiben.
2. Das Stück mit der meisten Luft in seiner Hülle wird an der Achsenebene geteilt, die die beiden Hüllen am
   kleinsten macht. Kandidaten sind die Eckkoordinaten (Unterseite einer Platte) und ein gleichmäßiges Raster. Die
   Kosten sind die exakten Hüllvolumen des an der Ebene beschnittenen Meshes.
3. Das wiederholt sich, bis jedes Stück zu 85 % massiv ist oder es 8 Stücke gibt.
4. Danach verschmelzen Stücke wieder, deren gemeinsame Hülle weniger als 5 % Luft hinzufügt. Gierige Schnitte
   lassen sonst eine Tischplatte in drei Streifen.
5. Jedes Stück ist die Hülle des auf seinen Kasten beschnittenen Meshes, also steht keine Fläche über. Eine Fläche
   genau auf der Schnittebene gehört zu der Seite, auf der ihr Volumen liegt (nach ihrer Normale).
6. Offene Meshes haben kein Inneres: `decompose` fällt dort auf `parts` zurück.

Tisch aus einem Mesh: 5 Stücke (Platte und 4 Beine) statt einer Hülle mit über 90 % Luft; L-Winkel: 2 Stücke.

- Verfasste Körper `UCX_/UBX_/USP_/UCP_<Mesh>…` gelten immer. Das gilt auch für Godot-Namen: `<Teil>-col`,
  `-colonly` und `-convcolonly`, benannt nach einem Teil (dann gilt der Körper für dessen Export-Mesh) oder nach
  einem Export-Mesh. Solche Objekte sind keine Bauteile und werden nicht ins Render-Mesh gemischt.
- Erzeugte Körper sind ausgeblendete Arbeits-Objekte `<Mesh>_col_NN` am Pivot.
- `export_game` benennt sie `UCX_<Mesh>_NN`, für Godot mit `-convcolonly`.

## Gelenk-Props

Für `kind='jointed'` gibt es in 13.1 keine LODs und keine Kollision (`lod` und `collision` überspringen sie, der Plan
warnt bei verfassten Stücken). Unreal baut beim Import ein Physics Asset aus dem Skelett.

## Export

**Unreal**
- Je Stufe eine Datei `<Mesh>_LOD<n>.fbx` mit genau einem Render-Mesh am selben Pivot, ohne Kollision und Sockets.
- `vibeblend ue-import` und `engine_verify` importieren sie in die LOD-Slots (`StaticMeshEditorSubsystem.import_lod`).
  Sie schalten die automatischen Screen Sizes ab und setzen die des Manifests.
- Die Aufnahmen von `engine_verify` erzwingen LOD0 (`ForcedLodModel`) wie in Blenders Referenzen; sonst wählte
  Unreal die Stufe nach der Screen Size, die es für die orthografische Aufnahme berechnet.

**Godot**
- Die Stufen liegen als Geschwister `<Mesh>_LOD<n>` im GLB.
- Ihre Sichtbereiche (`vb_lod_begin`, `vb_lod_end` in Metern) reisen als Node-Extras mit.
- Das Post-Import-Skript setzt `visibility_range_begin/end`. Fehlen die Extras, nimmt es die Werte aus dem Auftrag.
- Godot schaltet nach Abstand. Bei orthografischer Kamera bleiben die Stufen deshalb weg (`lod_ortho`).
- Die Aufnahmen von `engine_verify` zeigen LOD0 wie Blenders Referenzen: `vb_render.gd` setzt alle Sichtbereiche auf 0
  und blendet die Stufen aus `expect.lods` aus. Die Kamera steht weiter weg als die Umschaltabstände (Props: 5,7 m,
  LOD0 bis 2,4 m), Godot zeigte sonst `SM_Props_LOD1`.

**Reihenfolge** (alle Meshes und LOD-Stufen, beide Engines):
- Der Export schreibt umsortierte Kopien, nie die Szene-Meshes. Die Kopie trägt während des Exports den Namen des Original-Meshdatenblocks (die Dateien nennen Meshes danach; das Original heißt so lange `~vbaside~…`). Danach sind Kopien weg und Namen zurück, auch bei Fehlern.
- Die Dreiecke liegen in Vertex-Cache-Reihenfolge (Tipsify) und in Cluster-Reihenfolge gegen Overdraw, die Vertices nach erster Benutzung (`game/meshopt.py`).
- Polygone bleiben Polygone mit eigener Eckenfolge (Windung und Normalen bleiben). Sie stehen in der Reihenfolge ihres ersten Dreiecks.
- Übernommen werden alle Attribute: UV-Karten (auch die Lightmap-UV), Materialindex, Glättung, scharfe Kanten, Farbattribute, Custom Normals.
- Custom Normals gehen bitgenau als freie Normalen mit, damit MikkTSpace dieselben Tangenten rechnet. Neu kodiert (`normals_split_custom_set`, nur noch Rückfall ohne freie Normalen) wichen sie um Tausendstel Grad ab; an einem Fächer einer LOD-Stufe, dessen Dreieckstangenten sich fast aufheben, wurde daraus 1° Tangente und der Export brach ab.
- Eine Prüfung vergleicht Position, UV, Normale und Tangente je Ecke mit dem Original und bricht bei Abweichung ab.
- Ohne Gewinn (ACMR nachher größer), mit Shape Keys oder bei einem nicht übertragbaren Attribut geht das Original raus.
- Manifest: `meshes[*].checks["acmr"] = [vorher, nachher]` (Cache-Fehlgriffe je Dreieck, FIFO 16, drei Stellen) über die
  Blender-Vertices. Godot (GLB) trägt als dritten Wert `datei`: die ACMR der Index-Puffer des GLB über die Datei-Vertices
  (je Primitive, nach Dreiecken gewichtet). Sie liegt höher, weil der Export Vertices an UV-Nähten und harten Kanten teilt.

**Reimport-Prüfung** je Stufe:
- Datei bzw. Knoten vorhanden
- genau ein Mesh (Unreal)
- Dreiecke, Slots und UV-Kanäle
- Lage
- Normalen und Tangenten je Ecke

**Manifest** je Mesh: `"lods": [{"name", "file", "tris", "error_m", "screen", "distance_m", "source"}]`.
`expect.lods` trägt dazu die Bounds für `engine_verify`. `meta` prüft:
- Unreal: LOD-Zahl, Dreiecke je LOD und Screen Sizes
- Godot: Knoten, Dreiecke und Sichtbereiche

## Offen

- **Engine-Läufe mit installierter Engine** (`docs/auf-dem-pc.md`):
  - Unreal 5.9: `import_lod` mit Interchange und das Setzen der Screen Sizes
  - Godot 4: Import der Node-Extras als Metadaten und die Sichtbereiche, Forward+ und Mobile
  - Die Tests dafür (Ball und Scheibe, zwei Stufen, ein Körper je Teil) überspringen ohne Engine:

    ```
    VIBEBLEND_UE=… VIBEBLEND_GODOT=… python -m unittest tests.test_engines_live.LodUnreal tests.test_engines_live.LodGodot
    ```
- **Kanalpässe** (`channels`): eingebaut (siehe [engines.md](engines.md)), Kalibrierung je Renderer auf dem PC.
