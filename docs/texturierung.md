# Texturierung (Etappe 4)

Wie VibeBlend aus den Bakes ein spielfertiges PBR-Texturset macht: Materialien je Slot aus Presets, prozedurale
Schichten im UV-Raum, Malschichten von Hand, die Texturprüfungen, und wie `merge` das Ergebnis nimmt. Entwurf: `docs/entwurf.md`
§11; Bakes davor: `docs/bake.md`.

```python
vb.texture('#Crate', materials={'Wood': 'wood', 'Steel': 'steel'})              # no-test  je Slot-Material
vb.texture('#Crate', materials={'Lid': {'preset': 'painted_metal', 'color': (0.1, 0.2, 0.05), 'wear': 0.6}})  # no-test
vb.texture('#Crate')                                                             # no-test  gespeicherte Materialien
vb.texture('#Lamp', materials={'Glass': {'preset': 'plastic', 'emission': (1.0, 0.8, 0.5), 'emission_strength': 5.0}},
           height=True)                                                          # no-test  Leuchten und Höhe
vb.texture('#Crate', materials={'Wood': {'preset': 'wood', 'texture': 'wood_planks_dirt'}})  # no-test  Poly Haven
```

Die Antwort ist eine Zeile:

`texture Crate: 1 set at 2048x2048, 3 materials, 24.1s, PBR valid`

`PBR valid` heißt: Die freigegebenen Maps bestehen die Prüfungen `pbr.albedo`, `pbr.metal`, `pbr.rough` und
`tex.normal`, die auch `vb.qa` ausführt. Sonst steht dort der erste Befund, z. B. `PBR warn: pbr.albedo:Lid 100% of
its texels outside the PBR range … (+1, vb.qa)`. `vb.qa` listet alle mit Korrektur.

Mit Leuchten und Höhe: `texture Lamp: 1 set at 1024x1024, 2 materials, emissive, height +-2.4 mm, 9.8s, PBR valid`.

Hinweise hängen mit `;` an: `missing bakes: curvature` (`vb.bake(maps=['curvature'])` holt sie nach) (ohne Curvature
fehlt der Abrieb an den Kanten der High-Poly-Details, ohne AO der Schmutz in Vertiefungen) und `unmapped: Steel (own values kept)` (Slots ohne Eintrag behalten die
gebackenen Werte, ohne Bake die Werte ihres Materials). Wie der Bake läuft der Schritt im Hintergrund-Worker:
dauert er länger als `budget_s` (Standard 25 s), kommt die Auftragszeile, derselbe Aufruf holt später ab.

## Materialien

`materials` ordnet Presets zu. Schlüssel sind die Namen der Slot-Materialien der Quelle (`Wood`) oder Teilnamen
(`Lid`); ein Teilname gilt für alle Slots des Teils und schlägt den Materialnamen. Werte sind ein Preset-Name oder
ein Dict mit `preset` und Überschreibungen. Unbekannte Presets, Namen oder Schlüssel bekommen einen Vorschlag, und
es läuft nichts. `materials` bleibt am Asset gespeichert wie andere Parameter.

| Preset | Wirkung |
|---|---|
| `wood` | Braun mit Maserung entlang der längsten Achse jedes zusammenhängenden Stücks, Ton je Brett, Schmutz an den Kanten, hell abgegriffene Kanten, einzelne Kratzer |
| `painted_metal` | Lack mit Flecken und Glanzunterschieden, an Kanten und Ecken bis aufs Metall abgeplatzt, Kratzer meist nur im Glanz |
| `steel` | Blankes Metall, gebürstet entlang der längsten Achse, polierte Kanten, Kratzer |
| `iron` | Dunkle Oxidschicht, Rost in Vertiefungen, blank an Kanten |
| `rope` | Faserbraun, rau, Schmutz in Vertiefungen |
| `plastic`, `rubber` | Halbmatt bzw. matt, leicht ausgebleicht, abgegriffene Kanten |
| `stone` | Dunkler Naturstein mit groben Flecken, hellerer Kantenabrieb, Schmutz in Vertiefungen |
| `concrete` | Grauer Beton mit Poren (`pores`), Schmutz und Flecken |
| `plaster` | Heller Putz mit feiner Körnung, an den Kanten abgeplatzt |
| `fabric` | Blauer Stoff mit Gewebe (`weave`), Staub, ausgebleicht, keine Kratzer |
| `leather` | Braunes Leder mit Poren (`pores`), abgegriffene Stellen glatter und heller |
| `ceramic` | Glasierte Keramik, sehr glatt; Abplatzer zeigen den rauen Scherben (0,8). Schmutz (ab `dirt` 0,15) macht die Glasur matt: Der Median der Rauheit liegt dann über 0,15, und `look.color` verlangt mehr Farbvariation. Bei stark verschmutzter Keramik `color_var` oder `dirt_color` anheben |
| `glass` | Durchsichtig (`alpha` 0,25, `alpha_mode` `blend`), sehr glatt; Staub und Schmutz machen es undurchsichtiger. `alpha_mode`: `opaque`, `mask` (mit `alpha_cutoff`) oder `blend`, einheitlich je Texturset; Ebenen kennen `alpha` |

Überschreibbare Schlüssel (Farben linear 0..1, Längen in Metern): `color`, `color_var`, `roughness`, `rough_var`,
`metallic`, `grain`, `grain_spacing`, `grain_axis` (`auto`, `x`, `y`, `z`), `wear`, `wear_color`, `wear_roughness`,
`wear_metallic`, `chip`, `dirt`, `dirt_color`, `dirt_roughness`, `rust`, `rust_color`, `scratches`, `scratch_color`,
`scratch_roughness`, `scratch_metallic`, `scratch_len` (längster Kratzer, Holz 8 cm, sonst 12 cm), `depth`, `dents`,
`scale`, `seed`, `piece_var` (Ton je Stück, ±), `edge_dirt` (Schmutz an konvexen Kanten), `wear_width` (Breite des
Kantenabriebs, Standard 5 mm, Holz 7 mm, Kunststoff und Gummi 4 mm), `dirt_width` (wie weit Schmutz aus Innenkanten
reicht, Standard 12 mm), `dust` (Staub auf Oberseiten, Anteil von `dirt`, Standard 0,5), `dust_color`, `smudges`
(Griffspuren und Wasserflecken, Anteil von `dirt`, Standard 0,5), `fade` (Ausbleichen nach oben), `brushed`
(Bürststrich entlang der längsten Achse, Stahl 0,5), `emission` (Farbe, in der
das Material leuchtet, linear; Standard schwarz) und `emission_strength` (Faktor, Standard 1), `texture`
(Poly-Haven-Textur als Grundschicht, Id oder Suchwörter), `texture_scale` (Faktor auf die echte Kachelgröße) und
`texture_depth` (Höhe von Schwarz bis Weiß der Displacement-Map in Metern, Standard 2 mm),
`weave` (Gewebe, Stärke 0..1, Standard 0), `weave_spacing` (Fadenabstand in Metern, Standard 2 mm; feiner als
4 Texel pro Abstand verblasst), `pores` (Poren, Stärke 0..1, Standard 0) und `pore_size` (Durchmesser einer Pore in
Metern, Standard 1,5 mm; die Poren liegen in Zellen von 3 Durchmessern, etwa 30 % der Zellen haben eine).

Ein Preset-Name allein bringt die Farbe des Presets mit. Weicht die eigene Grundfarbe eines so zugeordneten
Slot-Materials deutlich ab (etwa `vb.mat('Cap', color=...)`), nennt die Zeile von `vb.texture` das:
`Cap: plastic colour, own (0.03, 0.03, 0.03) needs 'color'` (`{'preset': 'plastic', 'color': ...}` behält die eigene Farbe).

Wer nur `color` überschreibt, bekommt `wear_color` und `scratch_color` im selben Verhältnis je Kanal mit: Abgenutztes
oder zerkratztes Holz bleibt dasselbe Holz. Das gilt nicht, wenn die Schicht ein anderes Material freilegt
(`wear_metallic` ≠ `metallic`, etwa Stahl unter Lack).

## Schichten

Der Auftrag rastert je Texturset die Bake-Meshes in den UV-Raum: je Texel Weltposition, Normale, Preset (aus dem
Slot) und Stück (zusammenhängende Flächen; daraus Achsen und Jahresring-Mitte fürs Holz). Alle Muster sind
3D-Rauschen über die Position, deshalb laufen sie über UV-Nähte durch; Oktaven feiner als ein Viertel der
Texeldichte entfallen (kein Aliasing).

- Grundfarbe mit Variation. Beim Holz:
  - Die Streuung läuft in Bändern entlang der Fasern (20-mal länger als quer), multiplikativ, hellere Stellen
    blasser. `color_var` ist die relative Streuung der linearen Farbe.
  - Jahresringe, Faserstreifen und feine dunkle Faserlinien. Die Maserung schwankt um ihr Mittel, `color` bleibt so
    der Durchschnitt.
  - Jedes Stück bekommt seinen eigenen Ton (`piece_var`).

  Sonst in drei Maßstäben, multiplikativ: große Flecken (um 50 cm), Wolken (um 10 cm) und feine Körnung (um 1,5 cm),
  die Sättigung schwankt mit. `color_var` ist die relative Streuung der linearen Farbe (Standardabweichung des
  Logarithmus).
- Ausbleichen (`fade`): Nach oben zeigende Flächen werden fleckig heller und blasser, senkrechte weniger.
- Rauheit in drei Maßstäben um den Grundwert: große Flecken (um 55 cm), Wischer (um 12 cm) und Körnung (um 8 mm).
  `rough_var` ist ihre Standardabweichung. `brushed` legt feine Streifen entlang der längsten Achse des Stücks
  darüber (Rauheit, ein wenig Farbe und Höhe). Sie laufen über die Kanten hinweg weiter, auch über UV-Nähte; auf
  den Stirnflächen quer zur Achse werden sie zu feiner Körnung.
- Kanten in Metern: Der Worker sucht die Kanten im Mesh selbst. Ecken an derselben Position gelten als verbunden,
  je Kante zählt der Winkel zwischen den Flächen. Harte Kanten (getrennte Normalen) wirken ab 8° und voll ab 35°,
  weiche (gemeinsame Normalen, etwa ein Low-Poly unter seiner Normal-Map) ab 35°, auf schmalen Fasen unter 2 cm schon
  ab 4°. Die Facetten eines glatt schattierten Zylinders sind keine Kanten. Ecken sind Punkte, an denen mehrere
  konvexe Kanten zusammenlaufen. Je Texel misst der Worker den Abstand zur nächsten konvexen Kante, Innenkante und
  Ecke desselben Stücks (bis 4 cm). Die Curvature zählt weiter: Kanten der High-Poly-Details haben den Abstand 0.
- Gewebe (`weave`, `weave_spacing`): Kette und Schuss im Wechsel, Höhe und Farbe in den Lücken; Stoff.
- Poren (`pores`, `pore_size`): kleine Vertiefungen, dunkler und rauer; Beton, Leder.
- Schmutz an konvexen Kanten (`edge_dirt`).
- Kantenabrieb (`wear`, `wear_width`): Wie weit er von der Kante reicht, schwankt entlang der Kante. Manche Strecken
  bleiben fast heil, andere sind stärker abgerieben, und auch dort wechseln Abplatzer von ein, zwei Zentimetern mit
  heilem Lack (eine Fase liegt ganz innerhalb eines Millimeters von ihren Kanten und wäre sonst auf ganzer Länge
  blank). An Ecken reicht er doppelt so weit. Der Rand franst im Maßstab
  der Breite aus. Lack über Metall platzt mit harter Grenze ab, darum ist der Lack leicht angescheuert. Holz,
  Kunststoff und Gummi werden zur Kante hin weich heller und glatter. Die Breite ist unabhängig von Bake-Radius und
  Texeldichte. Als Kante zählt auch eine weich schattierte Rundung aus Fasensegmenten bis etwa 2 cm Radius
  (gepresstes Blech, 5–15 mm), ab 3 cm (Zylinderfacetten) nicht mehr (Texgen 6).
- Schmutz in Vertiefungen (AO), entlang von Innenkanten bis `dirt_width`, zum Boden hin, fleckig. Auf blankem
  Metall ist er ein Film: stumpfer und etwas dunkler, das Metall bleibt Metall (eine Kruste, die es zum Nichtmetall
  macht, zerfiele in dunkle Flecken mit hartem Rand, auch auf verdeckten Flächen). Staub (`dust`)
  liegt auf nach oben zeigenden Flächen, mehr an geschützten Stellen, nicht an Griffen und zu konvexen Kanten hin
  dünner: grau und matt. Auf Gummi liegt halb so viel (auf Schwarz fällt er stark auf). Griffspuren und Wasserflecken (`smudges`) nahe Kanten und Griffen ändern vor allem den Glanz (Fett macht
  Glänzendes stumpfer und Mattes glänzender), dazu dünne Ränder getrockneter Tropfen. Rost in Vertiefungen.
- Griffstellen (`grip`, Standard 0,5; `grip_radius`, Standard 8 cm): Hände polieren die Fläche um die Griffpunkte.
  Sie wird glatter, Schmutz bleibt dort nicht. Lack reibt in zerrissenen Flecken bis aufs Material darunter durch;
  ohne Lack gibt es keinen harten Rand: Metall wird heller poliert, Holz und Kunststoff vom Handfett etwas dunkler.
  Griffpunkte sind die
  Leerobjekte unter den Teilen, deren Name `Handle` oder `Grip` enthält (`SOCKET_Handle`). `grips=['Hinge',
  (0, 0, 1)]` im Preset ersetzt sie durch benannte Objekte oder Weltpunkte, `grip=0` schaltet die Schicht ab.
- Kratzer: gerade Linien bis `scratch_len` (Holz 8 cm, sonst 12 cm), um 0,35 mm breit, mit verjüngten Enden. Sie
  liegen in Gruppen: Flecken um 12 cm mit vielen Kratzern, dazwischen wenige, dichter an Kanten, auf Oberseiten und
  um Griffe. In jedem Fleck herrscht eine von zwei Richtungen vor, eine dritte kommt selten dazu. Die meisten ändern
  vor allem den Glanz und hellen Lack nur wenig auf. Wenige tiefe legen das Metall frei, kurze Schürfer sitzen, wo
  Dinge reiben. Jede Richtung teilt die Fläche quer in Streifen und längs in Zellen. Jede Zelle trägt mit kleiner
  Wahrscheinlichkeit eine Linie mit zufälliger Lage, Länge und Stärke.
- Detail-Höhe (Maserrillen, Dellen, Kratzer) wird zur Tangent-Normale und per RNM mit der gebackenen Normal-Map
  verbunden.

- Eigene Schichten (`layers`), in Reihenfolge obenauf, siehe unten.

- Leuchten (`emission` × `emission_strength`): Schmutz, Rost, Abnutzung und Kratzer decken die leuchtende Fläche
  ab, im selben Maß, in dem sie Farbe und Rauheit ändern.

Metallic bleibt binär: Schichten wechseln zwischen Lack und Metall, statt Zwischenwerte zu mischen.

## Kalibrierung an Fotoscans

Die Presets sind an Poly-Haven-Texturen (2k, CC0) gemessen. Je Textur: mittlere Rauheit mit 5. und 95. Perzentil
und die relative Farbstreuung (Standardabweichung des Logarithmus der linearen Helligkeit). Die Werte der Presets
stammen von einer senkrechten, flachen Platte ohne Kanten und Bakes bei 2048 px/m (Schichten wie Abrieb und
Schmutz fehlen dort also).

| Klasse | Referenz: Rauheit (p5–p95), Farbstreuung | Preset vorher | Preset jetzt |
|---|---|---|---|
| Lack auf Metall | `painted_metal_shutter` 0,63 (0,58–0,72), 0,22; `box_profile_metal_sheet` 0,45 (0,38–0,53), 0,12; `green_metal_rust` 0,50 (0,49–0,53), 0,14; `container_side` 0,67 (0,66–0,68), 0,04; `blue_metal_plate` 0,28 (0,22–0,37), 0,26 | 0,45 (0,42–0,47), Streuung je Maßstab fein/mittel/grob 0,06/0,01/0,005 | 0,54 (0,49–0,59), 0,02/0,04/0,02 |
| Blankes Metall | `metal_plate_02` 0,66 (0,37–0,87); `corrugated_iron` 0,70 (0,66–0,75); `metal_plate` 0,59 (0,45–0,75) | `steel` 0,38 (0,33–0,43) | 0,42 (0,33–0,52), gebürstet |
| Rost, Eisen | `rusty_metal_04` 0,70 (0,50–0,82); `rust_coarse_01` 0,78 (0,66–0,89); `rusty_metal_02` 0,42 (0,40–0,50) | `iron` 0,55 (0,51–0,59) | 0,63 (0,55–0,70) |
| Holz | `wood_planks` 0,86 (0,84–0,88), 0,22; `weathered_brown_planks` 0,65 (0,53–0,78), 0,42; `dark_wooden_planks` 0,66 (0,55–0,78), 0,28; `wood_table_worn` 0,72 (0,65–0,80); `worn_planks` 0,67 (0,49–0,83) | 0,75 (0,71–0,81), 0,29 | 0,76 (0,68–0,85), 0,29 |
| Kunststoff | `weathered_pvc_tank` 0,90 (0,89–0,92), 0,08 | 0,42 (0,39–0,45), 0,01 | 0,52 (0,48–0,55), 0,03 |
| Gummi | `rubber_tiles` 0,75 (0,69–0,81), 0,17; `rubberized_track` 0,92 (0,92–0,93) | 0,85 (0,83–0,87), 0,03 | 0,84 (0,79–0,89), 0,06 |
| Stein | `dark_rock` 0,80 (0,73–0,91), 0,19; `marble_cliff_01` 0,77 (0,61–0,93), 0,36; `gray_rocks` 0,81 (0,76–0,85), 0,23; `japanese_stone_wall` 0,79 (0,73–0,86), 0,25 | neu | `stone` 0,80 (0,73–0,86), 0,29 |
| Beton | `concrete_wall_003` 0,62 (0,52–0,75), 0,20; `concrete_floor_02` 0,52 (0,47–0,58), 0,28; `brushed_concrete` 0,78 (0,70–0,85), 0,13; `concrete_slab_wall` 0,87 (0,84–0,89), 0,10 | neu | `concrete` 0,86 (0,82–0,90), 0,16 |
| Putz | `grey_plaster` 0,77 (0,51–0,98), 0,21; `white_stucco` 0,88 (0,87–0,89), 0,02; `plastered_wall` 0,91 (0,90–0,93), 0,04; `beige_wall_001` 0,62 (0,59–0,66), 0,01 | neu | `plaster` 0,86 (0,82–0,89), 0,08 |
| Stoff | `denim_fabric` 0,81 (0,67–0,92), 0,40; `rough_linen` 0,72 (0,51–0,95), 0,09; `hessian_230` 0,58 (0,45–0,75), 0,24; `cotton_jersey` 0,80 (0,67–0,94), 0,05 | neu | `fabric` 0,80 (0,74–0,86), 0,17 |
| Leder (2 Referenzen) | `brown_leather` 0,66 (0,36–0,96), 0,18; `leather_white` 0,62 (0,55–0,69), 0,07 | neu | `leather` 0,64 (0,56–0,71), 0,17 |
| Keramik | `interior_tiles` 0,70 (0,65–0,77), 0,21; `floor_tiles_08` 0,51 (0,49–0,62), 0,16; `ceramic_roof_01` 0,79 (0,69–0,93), 0,39; `roof_tiles_14` 0,90 (0,65–1,00), 0,42 | neu, keine glasierte Referenz | `ceramic` 0,12 (0,09–0,15), 0,05 |

Die sechs neuen Zeilen stammen aus einer einmaligen Messung (nicht im Repo; je Klasse 2–4 Scans mit Rauheits-Map).
Die Zielbänder der Tests (`BANDS` in `tests/test_texgen.py`) folgen den Scans: `fabric` Mittel 0,78 (p5–p95
0,65–0,91; Scans 0,58–0,81), `leather` Mittel 0,64 (zwei Referenzen, 0,62 und 0,66), `stone` Mittel 0,79 (Scans 0,77–0,81).
`concrete` (0,86) und `plaster` (0,86) liegen im Bereich der Scans (0,52–0,87 bzw. 0,62–0,91), ihre Bänder blieben. `ceramic` behält das Band der Spezifikation (glasiert):
Poly Haven hat nur matte Fliesen und Dachziegel, keine glasierte Referenz.

Was daraus folgt:

- Keine Referenz ist so gleichmäßig wie die alten Presets. Die Rauheit streut in allen Klassen außer sauberem Lack
  (`container_side`) um ±0,05 bis ±0,15, und zwar in allen Maßstäben: feine Körnung, Wischer um 10 cm und große
  Flecken. Die neuen Presets liegen mit `rough_var` 0,03 bis 0,06 dazwischen.
- Lack liegt im Mittel bei 0,5 bis 0,65, nicht bei 0,45 (Satin). `painted_metal` hat jetzt 0,52.
- Die Farbe der Lacke streut bei den Referenzen 0,04 bis 0,26, meist mehr im Großen als im Feinen. Die alte
  Variation war fast nur feines Rauschen (0,06 fein, 0,005 grob). Nach der Realismus-Prüfung (`look.color`,
  Korpus ab 5,1 % Helligkeitsstreuung auf 25–100 mm) liegt `painted_metal` bei `color_var` 0,18 (5,0–5,7 % auf
  einer flachen Platte, mitten im Bereich der Referenzen), `rubber` bei 0,2 (Abnutzung 0,3: abgegriffene Kanten
  werden heller); `steel` bleibt bei 0,1 (Abnutzung 0,5): mehr Farbstreuung drückt Stahl unter sRGB 180, deshalb
  übergeht `look.color` blankes Metall.
- Die gemessenen Metall- und Plastik-Referenzen sind verwittert und matter als typische Prop-Oberflächen; `steel` und
  `plastic` bleiben deshalb glatter (0,40 und 0,50), Rost und Staub machen sie stellenweise matt.

## Eigene Schichten

Ein Preset nimmt eigene Schichten mit `layers`. Jede Schicht hat eine Maske als Ausdruck und ändert Farbe,
Rauheit, Metallic oder Höhe:

```python
vb.texture('#Crate', materials={'Wood': {'preset': 'wood', 'layers': [                          # no-test
    {'mask': 'smoothstep(0.7, 0.9, up) * smoothstep(0.5, 0.6, noise(8))',                    # Moos oben
     'color': (0.1, 0.3, 0.05), 'roughness': 0.95},
    {'mask': 'step(0.30, z) * step(z, 0.35)', 'color': (0.8, 0.6, 0.0)},                     # Warnstreifen
    {'mask': 'convex * noise(30) > 0.4', 'metallic': 1, 'color': (0.6, 0.6, 0.6)}]}})      # Metallkern
```

Eingaben je Texel: `ao`, `cavity` (aus AO), `curvature`, `convex`, `x`, `y`, `z` (Welt, m), `height` (über dem
Boden), `up` (Normale nach oben), `nx`, `ny`, `nz`, `wear` (Kantenabnutzung), `grip` (Griffstellen) und `edge`
(Abstand zur nächsten konvexen Kante in m, 1 ab 4 cm).
Erlaubt sind Zahlen, `+ - * / **`, Vergleiche (ergeben 0 oder 1) und die Funktionen `noise(Frequenz je m[, seed])`
(0..1, 3D über die Position wie die Preset-Muster), `smoothstep`, `step`, `clip`, `mix`, `min`, `max`, `abs`, `sin`
und `cos`. `opacity` (0..1) schwächt die Schicht ab.

Eine Farbe ohne `metallic` liegt als Schicht obenauf: über Metall kippt Metallic dort auf 0. Mit `metallic` (0 oder 1)
kommt ein anderes Material zum Vorschein, Farbe und Metallic kippen gemeinsam wie bei einer abgeplatzten Stelle.
`height` (m, höchstens ±1 cm) ändert das Detail-Relief und damit die Normal-Map. Die Schichten decken Leuchten ab.
`vb.texture` prüft die Ausdrücke vor dem Auftrag. Unbekannte Namen kommen mit Vorschlag zurück:
`mask 'upp > 0.5': unknown name 'upp'; did you mean 'up'?`.

Abweichung von der Spezifikation (§11 nennt „eigene Node-DSL-Schichten“): Die Masken sind Ausdrücke, die der
Worker in numpy auswertet, keine Shader-Node-Graphen. Ein Graph bräuchte je Schicht einen eigenen Cycles-Bake. Die
Ausdrücke laufen dagegen im selben Durchgang wie die Presets und kosten wenige Tokens.

## Poly-Haven-Texturen als Grundschicht

`'texture': 'wood_planks_dirt'` (Id oder Suchwörter) ersetzt die prozedurale Grundschicht eines Presets durch eine
fotografierte Poly-Haven-Textur (CC0, Entwurf §11). Grundfarbe, Farbvariation und Maserung, Rauheit und Metallic
kommen dann aus der Textur, ihr Displacement geht mit `texture_depth` in die Detail-Höhe. Die Schichten darüber
bleiben: Kantenabnutzung, Schmutz, Rost, Kratzer, Ton je Stück, Leuchten.

- **Projektion:** triplanar über die Weltposition in echter Kachelgröße (Poly-Haven-Angabe in mm, mal
  `texture_scale`). Die drei Achsprojektionen werden nach der Normale (hoch 4) gemischt. Wie die prozeduralen Muster
  läuft die Textur so über UV-Nähte durch.
- **Auflösung:** Vor dem Auftrag lädt der Schritt die kleinste Auflösung (1k, 2k, 4k), deren Pixel je Meter die
  Texeldichte erreichen. Der Cache liegt in `~/.cache/vibeblend/polyhaven`. Der Worker verkleinert die Textur auf
  höchstens 2 Pixel je Texel (Box-Filter), damit nichts flimmert.
- **Fehler:** Ist eine Textur nicht zu finden oder nicht zu laden (offline), antwortet der Schritt
  `texture 'x': <Grund>`. Dann läuft nichts, und nichts wird gespeichert.

## Emissive und Height

Beide Maps sind optional (Entwurf §11).

- **Emissive** entsteht, sobald im Set etwas leuchtet: ein Preset mit `emission` oder ein Slot ohne Preset, dessen
  Material leuchtet (Principled „Emission Color“ × „Emission Strength“). Das Bild ist sRGB mit 8 Bit und hält die Farbe
  geteilt durch die höchste Stärke im Set. Diese Stärke steht als `emission` in den Daten des Schritts. `merge`
  verdrahtet das Bild mit „Emission Color“ und setzt „Emission Strength“ auf diesen Wert. Der glTF-Exporter schreibt
  daraus `emissiveTexture` und `KHR_materials_emissive_strength`.
- **Height** entsteht mit `height=True`: die gebackene Map `height` (Abstand des Highs vom Low entlang der Normale,
  `docs/bake.md`) plus die Detail-Höhe der Presets (Maserung, Dellen, Kratzer, Rost). 16 Bit, 0,5 ist die Oberfläche
  des Lows, 0 und 1 stehen für −/+`height_m`; `height_m` ist der größte Betrag im Set und steht ebenfalls in den Daten.
  Ohne `height`-Bake fehlt bei Highlow-Teilen das Relief des Highs. Die Zeile meldet das wie AO und Curvature:
  `missing bakes: height`. Im Spielmaterial liegt die Map als Bildknoten ohne
  Verbindung, denn die Normal-Map trägt das Relief schon. Das Material hat `vb_height_m`, die Engines lesen sie für
  Parallax oder Displacement.

Beide lassen sich auch von Hand vorgeben: `G.texset.set_authored(asset, 'main', 'Emissive', path, uv_hash)`,
ebenso `'Height'`. Handgemachte Maps haben Stärke 1 und kein `height_m`. Malschichten gibt es für die beiden nicht.

## Transparenz

Fenster, Flaschen, Lampen, Gitter und Blätter brauchen Alpha. Die Schlüssel stehen im Material oder in einer Ebene:

| Schlüssel | Wirkung |
|---|---|
| `alpha` | Deckkraft 0..1 (Standard 1) |
| `alpha_mode` | `opaque` (Standard), `mask` (hart ausgeschnitten) oder `blend` (durchscheinend) |
| `alpha_cutoff` | Schwelle bei `mask` (Standard 0,5) |
| Ebene: `alpha` | der Alpha-Wert unter der Maske der Ebene (Löcher stanzen); `opacity` bleibt die Deckkraft der Ebene |

Das Preset `glass` ist `blend` mit `alpha` 0,25. Staub und Schmutz heben Alpha an. Ist ein Material des Sets nicht
`opaque`, schreibt `texture` die Map `Opacity`; `merge` packt sie in den Alpha-Kanal von BaseColor (es gibt keine
eigene Datei). Ein opakes Set verwirft jedes Alpha. Das Spielmaterial in Blender führt BaseColor-Alpha an „Alpha“;
`mask` nimmt die Knotenfolge, die der glTF-Exporter als `alphaMode` MASK liest, `blend` die Render-Methode Blended.
Die Daten des Schritts und von `merge` halten je Set `alpha = [Modus, Cutoff]`. Beide Werte gehören zum Digest:
ändert sich nur der Modus oder der Cutoff, baut `merge` das Material neu.

**Ein Modus je Set.** Mischt ein Set `opaque` mit `mask`/`blend` oder `mask` mit `blend`, bricht `texture` mit
`mixed alpha modes` ab. Abhilfe: das durchsichtige Teil in ein eigenes Set (`texsets={'main': [...], 'lid': [...]}`,
siehe `docs/geometrie.md`) oder ein eigenes Export-Mesh legen.

**Export.** Der Export schreibt `expect.alpha` ins Manifest ({Slot: [Modus, Cutoff]}, nur für nicht-deckende Slots)
und liest in der GLB `alphaMode` (und bei `mask` `alphaCutoff`) je Material nach. Stimmt das nicht, bleibt der Export
aus (`M_x: glTF alphaMode OPAQUE, expected BLEND`). Engines: `docs/engines.md`. Prüfungen: `pbr.*` und `look.*` zählen
nur Texel mit Alpha ≥ 0,5 (`docs/qa.md`).

## Zusammenspiel mit merge

Der Schritt ändert die Szene nicht. Er legt je Set BaseColor (sRGB), Normal (16 Bit), Roughness und Metallic im
Store ab, dazu Emissive und Height, wo es sie gibt. `merge` nimmt je Map die erste vorhandene Quelle: von Hand (authored), texturiert, gebacken. Das ORM
bekommt R aus der gebackenen AO, G/B aus dem authored ORM, sonst aus `texture`, sonst aus dem Bake, sonst
Konstanten. Ändern sich Materialien, Bakes, UVs oder die Lage der Teile, wird `texture` stale und danach `merge`.
Ohne `materials` ist der Schritt sofort fertig (`no materials`), und `merge` nimmt die Bakes wie bisher.

## UDIM

Mit `vb.unwrap(..., udim=True)` (nur Unreal) liegen ganze Teile auf mehreren Kacheln gleicher Dichte. Die Kette läuft
je Kachel:

- `bake` schreibt `T_Crate_AO.1001`, `.1002`, … (je Kachel ein Bild).
- `texture` rechnet jede Kachel für sich, mit denselben Maserungsachsen je Teil. Der Store bekommt
  `<set>.<Map>.<1001+k>`. Die Skalen für Emission und Höhe gelten für das ganze Set. Die Zeile nennt die Kacheln:
  `1 set at 256x256 x3 UDIM tiles, 3 materials`.
- `merge` baut je Map ein **gekacheltes Bild** (Blender Tiled Image `T_Crate_BaseColor`, Kacheln 1001 bis 100n).
  Das Material bleibt dasselbe wie ohne UDIM. Die Kacheldateien liegen unter `<Ledger>/store/udim/<Digest>/` und
  ziehen beim Speichern mit um. Der Fingerabdruck liest den Inhalt der Kacheln, `vb.finalize(atomic=True)` stellt sie
  beim Zurücknehmen wieder her.
- Der Unreal-Export schreibt `T_Crate_<Map>.1001.png`, `.1002.png`, … und `T_Crate_Normal_DX.<Kachel>.png`, das
  Manifest nennt die Kacheln je Set (`"udim": {"main": 3}`). Unreal liest das als eine virtuelle Textur je Map, siehe
  [engines.md](engines.md#udim-in-unreal).
- `vb.qa` prüft alle Kacheln (`pbr.albedo`, `pbr.metal`, `tex.normal`, `tex.seam`, `bake.compare`). `vb.qa_view`
  legt sie nebeneinander.

Malschichten liegen auf einer Kachel: `vb.paint('#Crate', p, tile=1002)` (Standard 1001). Das Bild deckt das
0-1-Quadrat dieser Kachel, `merge` legt es nur dort auf. `paint='transfer'` folgt den bemalten Dreiecken auf ihre
Kacheln im neuen Layout. Landen sie auf mehreren, wird die Schicht geteilt: `red` bleibt auf der ersten, dazu kommt
`red_1002` usw. (Zeile: `paint moved: red@1001, red_1002@1002`).

Nicht mit UDIM: von Hand gesetzte Maps (eine Datei je Map; `merge` lässt sie mit dem Befund `authored_udim` weg).

## Malschichten

Von Hand gemalte Bilder (PNG mit Alpha, auf dem aktuellen UV-Layout gemalt) legt `vb.paint` als Schicht auf eine
Map eines Texturesets:

```python
vb.paint('#Crate', '/pfad/logo.png')                                # no-test  auf BaseColor von main
vb.paint('#Crate', '/pfad/kratzer_n.png', map='Normal')             # no-test  Normal: per RNM nach Alpha
vb.unwrap('#Crate', paint='transfer')                               # no-test  neues Layout, Schichten wandern mit
```

Antwort: `paint Crate: layer logo on BaseColor (main), bound to the current UV layout; 1 layer, merge lays them on
top`. Jede Schicht hängt am UV-Layout, auf dem sie gemalt wurde, und an einem Abbild davon (UVs je Dreieck und
Form-Digest je Bake-Mesh). `merge` legt die Schichten in Reihenfolge über die Maps: BaseColor und ORM per Alpha,
Normal per RNM nach Alpha. Schichten eines anderen Layouts überspringt es mit Warnung.

Ein neues UV-Layout unter Malschichten ist ein Konflikt. `vb.unwrap(..., paint='transfer')` überträgt die
Schichten durch die Oberfläche: Jeder neue Texel findet sein Dreieck und dessen baryzentrische Gewichte, dieselbe
Stelle im alten Layout und die alte Farbe dort. Normal-Schichten drehen ihr xy mit der Drehung des Dreiecks im
UV-Raum (gespiegelte Inseln spiegeln). Vor der Freigabe wird geprüft:

- gleiche Form: Hat `freeze` die Bake-Meshes seit dem Malen verändert, bleibt die Schicht auf dem alten Layout
  (`shape of Lid changed since it was painted (freeze ran)`);
- jeder bemalte Texel findet Platz im neuen Layout;
- keine gestapelten Inseln im neuen Layout, die unterschiedlich bemalte Flächen auf dieselben Texel legen.

Scheitert eine Prüfung, rollt `unwrap` zurück und nennt Schicht und Grund. Die übertragenen Schichten werden mit
den UVs freigegeben; `vb.rollback('#Crate')` stellt UVs, Schichten und Parameter gemeinsam wieder her.

Auch eine andere Auflösung bei gleichem Layout ist ein Konflikt: `conflict: texset main: resolution 1024 under paint
layers logo (BaseColor, 512); keep the resolution, or paint='transfer' resamples the layers`. Mit `paint='transfer'`
tastet `unwrap` die Schichten auf die neue Größe ab (`paint moved: logo resampled to 1024x1024`). Vorher tastete
`merge` sie still neu ab.

### Direkt in eine fertige Map gemalt

`merge` schreibt `T_<Asset>_<Map>` in den Store. Wer in Blender direkt in diese Bilder malt (Texture Paint), ändert
eine Ausgabe von `merge`. Der Status meldet dann `merge edited (SM_Crate_Body by hand: painted T_Crate_BaseColor)`.
`merge` stoppt geschützt und sichert die Pixel vorher im Store (Ledger `paint_edits`):

```
merge Crate: edited by hand: SM_Crate_Body, SM_Crate_Lid (protected); the painting in T_Crate_BaseColor is
backed up, vb.paint('Crate', adopt=True) keeps it as layer, force=['SM_Crate_Body', 'SM_Crate_Lid'] replaces them
```

`vb.paint('#Crate', adopt=True)` macht aus jeder bemalten Map eine Malschicht `T_Crate_BaseColor_edit1`. Die
Schicht hat Alpha 1 auf den geänderten Texeln und 0 sonst. BaseColor und ORM tragen die gemalte Farbe. Normal trägt
das Detail, dessen RNM-Mischung mit der Basis die gemalte Normale ergibt (die inverse Drehung). Die Schicht hängt am
UV-Layout, auf dem gemalt wurde. Die Bilder kehren zu ihren Originalen zurück, und `merge` läuft gleich neu. Das
Ergebnis ist wieder die bemalte Map, jetzt als Schicht, die Bakes, Texturen und `paint='transfer'` überlebt.

Auch `force=[...]` verliert nichts: `merge` sichert vorher und meldet `paint_backup`. `adopt=True` holt die
Sicherung später als Schicht.

Die Dateien im Store sind schreibgeschützt. „Image > Save“ schlägt deshalb fehl, statt ein Original unter seinem
Inhalts-Hash zu verändern. Gelingt das Speichern trotzdem (als Administrator), nimmt VibeBlend das Original aus dem
Store, und die Schicht deckt die ganze Map.

Mit UDIM gilt dasselbe je Kachel. Ein Kachelbild zeigt auf Kopien unter `<Ledger>/store/udim/<Digest>/`, die
„Image > Save“ überschreiben darf. VibeBlend vergleicht jede Kachel mit ihrem Original im Store. Ungespeicherte
Striche liest es, indem es das Bild in einen temporären Ordner speichert, denn Python sieht nur die Pixel der ersten
Kachel. Das Bild bleibt dabei als ungespeichert markiert. Jede Kachel mit geänderten Texeln wird eine eigene Schicht
auf ihrer Kachel (`T_Crate_BaseColor_edit2` auf 1002). Danach kopiert VibeBlend die Originale in den Kachelordner
zurück.

## Prüfungen

`vb.qa` prüft die Maps des Schritts mit `pbr.albedo`, `pbr.metal`, `pbr.rough`, `tex.normal` und `tex.seam`,
dazu die Farbräume der Bilder in den Quellmaterialien (`pbr.colorspace`) (`docs/qa.md`, Abschnitt Texturprüfungen). `vb.qa_view` markiert die betroffenen Texel im UV-Raum.

## Offen

- Kanten aus dem Mesh: Die Schwellen (Winkel, Fasenbreite, Ecken ab drei Kanten) sind an Kisten, Fasen und
  Zylindern geprüft, nicht an organischen Formen. Weiche Low-Poly-Kanten unter 35° ohne schmale Fase zählen nicht als
  Kante; dort trägt nur die Curvature.
- Fasen aus mehreren Segmenten liegen ganz innerhalb eines Millimeters ihrer Kanten und reiben darum dichter ab als
  harte Kanten: Bei der AmmoBox (Midpoly) ist knapp die Hälfte der Fasenfläche blank, an der harten Kante einer
  Testkiste ein Fünftel des ersten Millimeters. Beides liest sich als benutzt; ob Fasen schwächer zählen sollten, ist
  offen.
- Die Kalibrierung stützt sich je Klasse auf wenige Scans (Kunststoff einer, Gummi zwei), und die Scans sind meist
  verwitterte Flächen. Die Werte der Presets liegen deshalb im Bereich der Scans, nicht auf einem Mittelwert.
- Engine-Läufe mit Texturen: die Testkiste mit `vb.texture` und übertragenem Logo in Unreal und Godot
  (`vb.engine_verify`). Sie stehen noch aus (`docs/auf-dem-pc.md`); in der Linux-Umgebung dieser Etappe gab es
  keine Engine.
- UDIM in Unreal: Import als virtuelle Textur und die Mastermaterialien mit virtuellen Samplern sind gebaut und mit
  einem Stand-in-Modul getestet, aber noch nie in Unreal gelaufen.
