# Kalibrierung der Prüfungen am CC0-Korpus

Stand 2026-12-06, Blender 5.2.2 LTS, Etappe 3b. Ziel (Entwurf, Abschnitt 16): höchstens 10 % Fehlalarme je Prüfung auf
Profi-Assets; für die Realismus-Prüfungen `look.*` höchstens 5 % (eigener Test: `LookCalibration`).

```
python -m unittest tests.test_calibration -v     # VIBEBLEND_CORPUS=1 lädt den Korpus beim ersten Lauf (~40 MB)
```

## Korpus

Zwölf Hard-Surface-Props von [Poly Haven](https://polyhaven.com), alle **CC0**, Texturen in der 1k-Fassung, Liste in
`tests/corpus/manifest.json`:

| Asset | Art | Dreiecke ca. |
|---|---|---|
| Television_01 | Elektronik | 1 900 |
| Barrel_01 | Fass | 2 700 |
| wooden_table_02 | Möbel | 200 |
| Lantern_01 | Lampe | 34 000 |
| cardboard_box_01 | Kiste | 17 000 |
| WetFloorSign_01 | Schild | 230 |
| steel_frame_shelves_01 | Regal | 4 300 |
| boombox | Elektronik | 10 200 |
| cassette_player | Elektronik | 4 800 |
| utility_box_02 | Verteilerkasten | 6 300 |
| plastic_monobloc_chair_01 | Möbel | 3 400 |
| modern_ceiling_lamp_01 | Lampe | 5 600 |

## So läuft die Kalibrierung

`game/calibrate.py` importiert jedes Asset und baut daraus Bake-Meshes, wie die Prüfungen sie sonst von `freeze` bekommen:

- **glTF trennt Vertices an jeder harten Kante.** Der Importer fügt nur gleiche Normalen zusammen. Die Kalibrierung
  verschweißt Vertices mit gleicher Position und gleichem UV wieder und behält die Schattierung als Custom Normals. Sonst
  wäre jede harte Kante eine Inselgrenze mit 0 px Abstand.
- **Ein Bake-Mesh pro Texturset.** Materialien mit denselben Bildern bilden ein Set (die Lautsprecher der Boombox
  haben eigene Texturen).
- **Workflow nach Material.** Ein Set mit Normal Map gilt als `highlow`, eines ohne als `midpoly`.
- **Profil** `first_person / pc_high / standard`, Texturgröße aus der größten Bildtextur des Sets, `texel=None`. Die
  absolute Dichte eines fremden Assets sagt nichts über unsere Schwellen.
- **Bake- und Render-Prüfungen** (`bake.*`) eicht man nur synthetisch (Etappe 3a, Task 3): Korpus-Assets haben keine
  Highs und keine Bake-Eingänge.

Eine Auslösung zählt als Fehlalarm, wenn sie nicht unter `known` im Manifest steht. Dort steht jede echte Auslösung mit
Grund. Eingestuft wurde nach Messwerten (Abstand in px, Knickwinkel, IoU, Flächenform), nicht per `qa_view`, denn das
braucht ein Pipeline-Asset mit `vb.qa`-Lauf.

## Ergebnis je Prüfung

„vorher“: die alten Schwellen auf dem richtig aufbereiteten Korpus. „nachher“: die geeichten Schwellen.

| Prüfung | ausgelöst | echt | falsch | Rate vorher → nachher | Schwelle vorher → nachher |
|---|---|---|---|---|---|
| topo.nonmanifold | 0 | 0 | 0 | 0 % → 0 % | unverändert |
| topo.degenerate | 1 | 1 | 0 | 8 % → 0 % | Fläche < 1e-8 m² → Fläche ≤ 1e-6 · längste Kante² |
| topo.loose | 0 | 0 | 0 | 0 % → 0 % | unverändert |
| shade.flat | 0 | 0 | 0 | 0 % → 0 % | unverändert (läuft nur auf midpoly) |
| shade.faceted | 0 | 0 | 0 | 25 % → 0 % | alle Workflows → nicht auf highlow |
| uv.overlap | 2 | 2 | 0 | 0 % → 0 % | unverändert |
| uv.outside | 1 | 1 | 0 | 8 % → 0 % | Kachel-Toleranz 1e-9 → 1e-6, Kachel nach Inselmitte |
| uv.margin | 7 | 6 | 1 | 42 % → 8 % | Abstand < 0,9 · margin → < min(0,9 · margin, 2,5 px · max(1, Auflösung / 1024)); kollabierte Inseln zählen nicht |
| uv.use | 0 | 0 | 0 | 0 % → 0 % | unverändert |
| uv.density | 0 | 0 | 0 | 58 % → 0 % | Streuung 0,75–1,33 → 0,6–1,67, und nur ab 2 % Flächenanteil; kollabierte Inseln zählen nicht |
| uv.hard_seam | 8 | 7 | 1 | 8 % → 8 % | unverändert |

Zwölf Assets gezählt, keins übersprungen.

### PBR-Prüfungen (2026-12-08)

Die Kalibrierung liest dazu die Maps der Autoren (`calibrate.texture_data`): je Material die Bilder, die der
Principled BSDF liest. Grundfarbe aus dem Diffuse-Bild, Rauheit und Metallic aus Grün und Blau der ARM-Textur
(über Separate Color), Normal aus der Normal-Map, sonst die Konstanten. Die Texel kommen aus dem Rastern der
Dreiecke des Materials. Nicht geprüft werden:

- **Durchsichtige Materialien** (glTF `BLEND`: Glas der Laterne, Klappe des Kassettenrekorders). Die PBR-Bereiche
  gelten für opake Flächen, und `vb.texture` macht keine anderen.
- **Ausstanzungen ohne Alpha.** Das Lautsprechergitter der Boombox ist `MASK`, aber die 1k-JPEGs haben keinen
  Alphakanal. Welche Texel sichtbar sind, ist nicht mehr bekannt. Hat das Bild Alpha, zählen nur die Texel, die
  stehen bleiben.

| Prüfung | ausgelöst | echt | falsch | Rate vorher → nachher | Schwelle vorher → nachher |
|---|---|---|---|---|---|
| pbr.albedo | 7 | 7 | 0 | 0 % → 0 % | unverändert |
| pbr.metal | 3 | 3 | 0 | 0 % → 0 % | unverändert |
| pbr.rough | 1 | 0 | 1 | 8 % → 8 % | unverändert |
| tex.normal | 0 | 0 | 0 | 92 % → 0 % | z < 0 oder Länge außerhalb 0,9–1,1 je Texel → z < 0 oder x² + y² > 1 je Texel; Länge nur als Median der Map |

- **tex.normal.** Vorher meldeten 11 von 12 Assets Fehler: 1,6 bis 10,7 % der Texel hatten nicht Länge 1 (±0,1).
  In die Fläche zeigte fast nichts (höchstens 0,05 %), und die mittlere Länge lag bei 0,99 bis 1,00. Die
  Abweichungen liegen auch im Inselinneren. Es ist die JPEG-Kompression: Die Chroma-Unterabtastung mittelt Rot und
  Grün über 2×2 Texel, gemittelte Vektoren werden kürzer. Für eine Engine zählt die Länge nicht. Shader
  normalisieren, und Unreal, Unity und Godot speichern Normal-Maps als BC5 und rekonstruieren z aus Rot und Grün.
  Gemeldet wird jetzt, was dabei kaputtgeht: Texel, die in die Fläche zeigen (z < 0), und Rot/Grün außerhalb des
  Einheitskreises (x² + y² > 1, am Korpus höchstens 0,08 %). Eine falsch kodierte Map (sRGB statt linear, mittlere
  Länge 1,2) meldet die Prüfung weiter, jetzt über den Median. `vb.texture` kann Poly-Haven-JPEGs als Grundschicht
  nehmen, deshalb betrifft die alte Regel auch unsere eigenen Maps.
- **pbr.albedo** ist echt. Gemeldet wird fast nur dunkles Metall: Messing mit Patina (Median sRGB 69), ein
  Stahlrahmen (56), Gehäuse um sRGB 105 bis 145. Dazu kommen schwarze Schablonenfarbe unter sRGB 10 am Fass und
  schwarzer Kunststoff zwischen sRGB 20 und 30 an der Kassette. Reale Metalle reflektieren mindestens etwa 50 %
  (Eisen, Titan, Chrom: sRGB um 195). Patina und Lack sind Nichtmetalle. Profis weichen hier oft absichtlich ab
  (7 von 12). Die Prüfung misst richtig und bleibt eine Warnung. Ein Übergangsband an Metallkanten (Mittelung beim
  Verkleinern auf 1k) ist nicht der Grund: Nur Texel, deren 3×3-Nachbarschaft ganz Metall ist, ergeben fast dieselben
  Anteile.
- **pbr.metal** ist echt. Laterne, Kassettenrekorder und Verteilerkasten mischen Patina und Abnutzung über Metallic
  ein, auf 52, 24 und 17 % der Texel. 37, 21 und 13 % liegen abseits jeder Metallkante, es sind also keine
  Übergangsbänder.
- **pbr.rough, Deckenlampe**: Fehlalarm. Die polierte Glaskugel (opak exportiert, 8000 Texel) hat überall Rauheit
  0,09. Poliertes Glas ist so gleichmäßig, die Regel „reale Flächen streuen“ gilt dort nicht. Unsere Presets haben
  kein Glas.

**Nachlauf 2026-12-08** (Blender 5.2.5, Stand nach Etappe 6, Bake-Vergleich v7): `tests.test_calibration` mit
`VIBEBLEND_CORPUS=1` 8 OK. Zwölf Assets, keins übersprungen, dieselben Auslösungen wie oben; höchste Rate 8,3 %
(`uv.margin` und `uv.hard_seam`, je ein Fehlalarm).

### Realismus-Prüfungen `look.*` (2026-12-09)

Anlass: Spielzeughafte Assets kamen `clean` durch, darunter die drei Beispiele. Ihre Fehler: gleichmäßig seidiger
Glanz, messerscharfe Kanten, keine sichtbare Kantenabnutzung, flache Farbe. Die fünf Prüfungen (`docs/qa.md`,
„Realismus“) messen je Material, woran eine Fläche als echt gelesen wird. Geeicht sind sie an den Maps der Autoren,
aufbereitet wie für die PBR-Prüfungen; die AO kommt aus dem Rotkanal der ARM-Textur (glTF `occlusionTexture`).
Drei weitere Poly-Haven-Assets (`modern_arm_chair_01`, `wooden_crate_01`, `wooden_stool_02`, mit * markiert) zeigen
die Ränder der Verteilungen; sie stehen nicht im Manifest und zählen nicht zur Fehlalarmrate.

Gemessen wird je Material auf höchstens 1024 Texel je Seite gemittelt. Jedes Texel kennt seine Weltgröße und den
Abstand zur nächsten konvexen Kante (im Dreieck exakt, darüber hinaus über das UV-Layout weitergereicht). Pixel
sind Pixel der Entwurfskamera, hier `first_person`: 1 px ≈ 1 mm.

- **Glanz-Streuung:** Median über die Fläche der lokalen Standardabweichung von Rauheit / Median-Rauheit im
  5-mm-Fenster (vorgeglättet 0,5 mm). Bei 25 mm trennt das Maß nicht: Der Lack der Toolbox streut dort 4,4 %, das
  Glas der Deckenlampe 4,7 %. Erst die kleine Skala zeigt, dass dem Beispiel Schlieren, Polierspuren und Griffstellen
  fehlen.
- **Farb-Streuung:** dasselbe für die Helligkeit bei 25 und 100 mm (vorgeglättet 2 und 8 mm); es zählt die größere.
  Dazu die Streuung des Rot- und Grünanteils (Farbton) bei 25 mm.
- **Kante:** mittlere Abweichung von Grundfarbe (sRGB-Stufen) und Rauheit 0,5–2 px neben konvexen Kanten (über 25°)
  von der geglätteten ebenen Fläche (über 12 mm von Kanten, Gauß 15 mm), abzüglich derselben Abweichung auf der
  Fläche selbst.
- **Vertiefung:** mittlere Abweichung der Texel mit AO unter 0,7 von offenen Texeln (AO über 0,95) in der Nähe,
  die Helligkeit relativ zur offenen Fläche.
- **Rundung:** Fasen aus der Geometrie (Breite ≈ Streifenbreite · (90° / Knick − 1)). Eine scharfe Kante (über
  75°) gilt als gerundet, wenn die Normal-Map 1–2 px daneben im Mittel mindestens 6° stärker kippt als auf der
  Fläche. Gezählt wird der Anteil der Formkanten-Länge (wie in der `design:`-Zeile) ohne Rundung von 1 px.

| Material | Rauheit (Median) | Glanz-Streuung 5 mm % | Farb-Streuung % | Kante ΔL sRGB / ΔR | Vertiefung ΔL % / ΔR | Normal-Kippung ° | ohne Rundung % |
|---|---:|---:|---:|---:|---:|---:|---:|
| Television_01 | 0,42 | 8,6 | 47,8 | 30,8 / 0,09 | −8 / +0,18 | 14 | 0 |
| Barrel_01 | 0,29 | 13,9 | 13,3 | 20,0 / 0,14 | −108 / +0,51 | – | 1 |
| wooden_table_02 | 0,38 | 6,0 | 8,6 | 2,2 / 0,02 | −12 / +0,10 | – | 0 |
| Lantern_01 / brass | 0,42 | 17,0 | 14,1 | 9,8 / 0,04 | −2 / +0,04 | 2 | 49 |
| cardboard_box_01 | 0,60 | 1,3 | 5,1 | 10,6 / 0,03 | −22 / +0,17 | 31 | 0 |
| WetFloorSign_01 | 0,21 | 9,6 | 6,2 | −10,2 / 0,01 | +0 / −0,02 | 13 | 0 |
| steel_frame_shelves_01 | nicht beurteilt (Texel 36 mm) | | | | | | |
| boombox | 0,45 | 3,4 | 19,1 | 17,5 / 0,03 | −23 / +0,11 | 16 | 2 |
| cassette_player / body | 0,27 | 17,0 | 86,6 | 23,0 / 0,06 | +13 / −0,00 | 25 | 2 |
| cassette_player / tape | 0,34 | 11,0 | 90,2 | 45,0 / 0,04 | −43 / −0,00 | 14 | 0 |
| utility_box_02 | 0,44 | 5,1 | 9,6 | 12,8 / 0,07 | −38 / +0,19 | 6 | 25 |
| plastic_monobloc_chair_01 | 0,50 | 4,3 | 15,6 | 19,5 / 0,12 | – / – | 13 | 0 |
| modern_ceiling_lamp_01 / globe | 0,09 | 0,0 | 2,4 | – / – | – / – | – | 0 |
| modern_ceiling_lamp_01 / Gehäuse | 0,38 | 4,6 | 19,4 | 26,0 / 0,10 | – / – | 13 | 18 |
| modern_ceiling_lamp_01 / glass | 0,25 | 2,8 | 9,0 | 19,0 / 0,05 | – / – | – | 0 |
| modern_arm_chair_01 / legs * | 0,65 | 2,3 | 11,3 | 2,5 / 0,01 | +1 / +0,01 | 6 | 3 |
| modern_arm_chair_01 / pillow * | 0,42 | 2,4 | 18,3 | 0,2 / 0,00 | – / – | 25 | 0 |
| wooden_crate_01 * | 0,65 | 7,2 | 9,9 | 8,4 / 0,15 | +0 / +0,01 | 11 | 2 |
| wooden_stool_02 * | 0,38 | 7,0 | 26,0 | 10,5 / 0,04 | −39 / −0,09 | 16 | 1 |

Mit * markiert: nicht im Manifest. Kante: Überschuss der Abweichung 0,5–2 px neben Kanten; Vertiefung: AO unter
0,7 gegen offen; „–“: nicht messbar (keine AO, keine Kante über 75° oder zu wenig Fläche).

Das Regal (Texel 36 mm, eine kachelnde Textur) wird nicht beurteilt. Die Glaskugel der Deckenlampe (Rauheit 0,09)
liegt unter dem Glanzband.

| Prüfung | Schwelle | Korpus | Beispiele (Toolbox / Munitionskiste / Benzinkanister) | ausgelöst / falsch (12 Assets) |
|---|---|---|---|---|
| look.gloss | Streuung 5 mm < 2,2 %, nur bei Rauheit 0,15–0,55 | 2,8 % (Lampenglas) bis 17 %; * Sesselkissen 2,4 % | Lack 1,9 / 1,8 / 1,7 % | 0 / 0 |
| look.color | Helligkeit < 4,5 % und Farbton < 20/1000 | 5,1 % (Pappe), 6,2 % (Schild) bis 90 % | Lack 1,8 / 2,8 / 2,0 %, Stahl 0,3 %, Kanister-Gummi 3,9 % | 0 / 0 |
| look.edges | Kante < 5 sRGB-Stufen und < 0,04 Rauheit, nur wenn das Preset `wear`/`edge_dirt` will | abgenutzt 9,8 (Laterne) bis 45, * Kiste 8,4; ohne: Tisch 2,2, Schild −10 | Toolbox, Munitionskiste, Kanister-Deckel und -Gummi 0–1; Kanister-Lack 6,6 (besteht) | 0 / 0 (kein Preset) |
| look.cavity | Vertiefung weniger als 5 % dunkler oder heller und < +0,03 Rauheit, nur wenn das Preset `dirt`/`rust` will | verschmutzt −8 % (Fernseher) bis −108 % (Fass), Kassettengehäuse +13 %, Laterne nur über Rauheit (+0,04); sauber: Schild | bestehen: Lack −11 / −10 / −8 %, Kanister-Gummi +9 % | 0 / 0 (kein Preset) |
| look.sharp | ≥ 70 % der Formkanten ohne 1 px Rundung | 0–49 % (Laterne) | Toolbox 100 % (bevelbake, 2,4 mm); Munitionskiste, Kanister 0 % | 0 / 0 |

- **look.gloss.** Unter 0,15 ist eine Fläche poliert (Glas, Chrom), eine einzige Rauheit liest sich dort als
  Spiegel. Über 0,55 ist das Glanzlicht so breit, dass Streuung kaum zu sehen ist; die Pappe (0,60, 1,3 %) wäre mit
  der ersten Obergrenze 0,6 ein Fehlalarm gewesen (8 %). Der Abstand zum Korpus ist klein (Beispiel 1,9 %, Schwelle
  2,2 %, Korpus ab 2,8 %); `rough_var` verdoppelt die Streuung etwa.
- **look.color.** Der Farbton allein entlastet nicht: Die Boombox ist grau (Farbton 0), der Toolbox-Lack streut im
  Farbton wie der Korpus (8,6/1000, durch Abnutzung und Schmutz). Erst ab 20/1000 (Fass, Kassette, Hocker*) zählt
  der Farbton als Leben. Blankes Metall beurteilt die Prüfung nicht: Der Korpus enthält keines, und mehr
  `color_var` als 0,1 drückt Stahl unter sRGB 180 (`pbr.albedo`); sein Leben liegt im Glanz (`look.gloss`).
- **look.edges.** Fremde Materialien haben kein Preset, die Prüfung beurteilt sie nicht. Mit allen Materialien
  beurteilt träfe sie genau Tisch und Schild (dazu den Sessel*), keines der abgenutzten: Die Schwelle trennt.
  Bei der Toolbox liegt das Abnutzungsband unter 0,5 mm (90 Stufen direkt an der Kante, ab 0,5 mm nichts): Es
  folgt der Curvature-Map, deren Bevel-Radius `curvature_px` (2 Texel) ist, und erst der stärkste Teil der
  Krümmung überschreitet die Schwelle der Abnutzungsmaske. Probe an einem 20-cm-Würfel mit abgenutztem Lack:
  bevelbake mit `curvature_px=6` ergibt +53 Stufen. Eine midpoly-Fase (2,4 mm, zwei Segmente) teilt den Knick in
  30°-Stufen, an denen die Maske kaum anspricht: +1 Stufe bei 6 px, +4 bei 16 px, +20 bei 32 px (Texel 0,62 mm).
  `edge_dirt=0,6` allein brachte dort nichts (+1). Seit Texgen 5 folgt der Abrieb den Kanten des Meshes selbst,
  so weit `wear_width` (Meter, Lack 7 mm) reicht, nicht mehr der Curvature-Breite; der Befund nennt deshalb `wear=`
  und `wear_width=` nur, wenn es schmaler ist als das gemessene Band.
- **look.cavity.** Ebenso nur mit Preset; mit allen Materialien beurteilt träfe sie nur das Schild (dazu Kiste*
  und Sessel*), keines der verschmutzten. Hellere Vertiefungen zählen als Schmutz: Staub hellt dunkle Flächen auf
  (Kassettengehäuse +13 %, Gummi des Benzinkanisters +9 %).
- **look.sharp.** Die Laterne ist der Grenzfall: Blechkanten mit Fasen unter 1 px (38 % der Formkanten) und
  scharfe Kanten (12 %), die ihre Normal-Map nur 2° kippt. Die Toolbox (bevelbake, Radius 2,4 mm) kippt 1–2 px
  neben der Kante 2,8°, der Korpus 6–31°: Der Bevel-Shader rundet sichtbar nur bis etwa 1 mm von der Kante.

## Texturkompression

`tex.compress` schätzt den Fehler der Blockkompression (BC1 für ORM, BC5 für Normal) auf bis zu 4096 zufälligen
4×4-Blöcken (`game/texcomp.py`, numpy). Gemessen mit Blender 5.2.2, Texturen in 1024 px (Testkasten auch 512 px), gepinnt
und ohne Fenster.

| Asset | ORM G / B (Stufen von 255, 95. Perzentil) | Normal (Grad, 95. Perzentil) |
|---|---|---|
| Testkasten (`crate_textures`) | 0,05 / 0,00 | 0,00 |
| AmmoBox (`examples/game_assets/ammo_box.py`, midpoly) | 2,83 / 0,00 | 0,41 |
| GasCanister, Toolbox, Hammer | nicht gemessen (je ~9 min) | nicht gemessen (je ~9 min) |

Alle gemessenen Werte liegen weit unter den Startwerten `ORM_LEVELS = 12` und `NORMAL_DEG = 4,0`. Die Schwellen bleiben
unverändert; es gibt keinen sauberen Fall, der sie überschreitet. Rauschen in ORM (Test: gleichverteilter Zufall) löst
die Meldung aus. Nachmessen der drei übrigen Beispiele: `finalize` je Asset (`scripts/beispiel_assets.py --only <name>`),
dann `texcomp.orm_error` und `texcomp.normal_error` auf `T_<Asset>_ORM` und `T_<Asset>_Normal`.

## Was sich geändert hat und warum

- **topo.degenerate.** Das alte Maß war absolut: Fläche unter 1e-8 m². Damit galten beim Kassettenrekorder 24 saubere
  Dreiecke mit 0,2 mm Kantenlänge als „ohne Fläche“. Jetzt zählt die Form: Fläche im Verhältnis zur längsten Kante
  zum Quadrat. Die zwei Nadeldreiecke des Stuhls (drei Ecken auf einer Linie) bleiben ein Treffer.
- **shade.faceted.** Bei `highlow` trägt die vom High gebackene Normal Map die Rundung. Facetten im Low sind dort kein
  Fehler. Harte Kanten, die der Bake nicht tragen kann, meldet `uv.hard_seam`. Fass, Boombox und Stuhl lösten aus.
- **uv.outside.** Echter Prüfungsfehler. Inseln, die genau auf u = 0 lagen (Boombox), galten als „kreuzt eine
  UDIM-Grenze“, weil die Grenzprüfung eine engere Toleranz hatte als die Außen-Prüfung. Die Kachel wird jetzt aus der
  Inselmitte bestimmt.
- **uv.margin.** `margin_px` (Auflösung / 128) bleibt das Packziel von `unwrap`. Gemeldet wird erst, wenn Inseln so
  eng liegen, dass sie spätestens in Mip 1 ineinander bluten: 2,5 px bis 1024, darüber mit der Auflösung skaliert (5 px bei
  2048, 10 px bei 4096), damit dieselbe Mip-Stufe zählt. Geeicht ist nur 1024. Kollabierte Inseln (UV-Fläche
  unter 0,5 px) belegen keine Texel; sie wählen absichtlich eine einzige Farbe.
- **uv.density.** Profis geben Rückseiten und Details bewusst andere Dichten. Gemeldet wird erst ab dem 1,67-Fachen
  oder dem 0,6-Fachen des Medians, und nur wenn diese Inseln zusammen mindestens 2 % der Fläche des Sets tragen.

## Echte Treffer und verbleibende Fehlalarme

Echt (stehen unter `known`):

- **uv.margin.** Laterne, Schild, Boombox, Kassettenrekorder, Stuhl, Deckenlampe: Inselabstände unter 2 px auf der
  1k-Textur. Sie bluten in Mip 1. Die Assets sind für 4k gebaut, ihre 1k-Fassung blutet trotzdem.
- **uv.hard_seam.** Sieben Assets haben harte Kanten von 30° bis 180° ohne UV-Naht. Eine Texelzeile muss dort zwei
  Normalenkorrekturen tragen, im Bake entsteht eine Linie. Profis lassen das oft stehen; der Fehler ist trotzdem real.
- **uv.overlap.** Boombox und Kassettenrekorder stapeln Wiederholteile exakt mit gleicher Windung. Still bleiben nach
  dem Entwurf nur gespiegelte Stapel.
- **uv.outside.** Die Laterne hat zwei Schalen nach v 1,6 bis 2,0 verschoben. Der Ein-Kachel-Bake gibt ihnen keine
  Texel.
- **topo.degenerate.** Zwei Nadeldreiecke im Stuhl.

Fehlalarme:

- **uv.margin, Fernseher.** Kleinster Abstand 2,1 px: knapp über der Blutungsgrenze, gemeldet wegen 2,5 px.
- **uv.hard_seam, Laterne.** Zwei harte Kanten unter 15°. Der Normalensprung ist zu klein, um zu sehen zu sein.
