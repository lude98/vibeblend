# Referenzabgleich (Etappen 3c und 4)

Wie nah kommt die Pipeline an ein echtes AAA-Prop heran? Etappe 3c baut eines nach und misst den Abstand.
Referenz ist **Poly Haven `wooden_crate_01`** (CC0, 4k, Texturen diff/arm/nor_gl). Etappe 3c vergleicht die
Struktur, also Form, Kanten und Normal-Map-Detail. Etappe 4 vergleicht das Material am selben Objekt.

## Messung: `vb.ref_compare`

```python
vb.ref_compare('#RefCrate', 'wooden_crate_01')     # Poly-Haven-Id (Cache, sonst Download) oder Datei
vb.ref_compare('#Crate', 'C:/refs/crate.glb')       # .glb/.gltf/.fbx/.obj
# ref wooden_crate_01 vs merge: silhouette f 0.98 s 0.98 t 0.98 | size 0.98 0.99 1.00 | tris 1.38x | texel 0.54x | normal 1.57x/1.50x | albedo 0.90x/0.91x | rough 0.99x
```

Gemessen wird am weitesten Stand des Assets: `merge` (SM-Meshes), sonst `bake` (Bake-Meshes), sonst `parts`. Die
Referenz wird nur für die Messung importiert und danach mit allen Datenblöcken entfernt. Es wird nicht gerendert.
Alle Werte sind Verhältnisse **unser / Referenz**:

| Größe | Messung |
|---|---|
| `silhouette f s t` | IoU der Orthoumrisse vorn (x-z), seitlich (y-z), oben (x-y), 384 px; die Referenz wird auf unser Asset geschoben (Mitte in x und y, Unterkante in z), gedreht wird nicht: beide müssen nach −Y schauen |
| `size` | Bounding Box je Achse |
| `tris` | Dreiecke |
| `texel` | px/m aus UV-Fläche, Oberfläche und Bildgröße (das größte Bild des Materials, sonst die Unwrap-Auflösung) |
| `normal Struktur/fein` | Tangent-Normal-Maps bei 1024 px: Struktur = RMS-Winkel nach 9-px-Weichzeichnung (Fugen, Nägel, Rundungen), fein = der Rest (Maserung, Kratzer) |
| `albedo Mittel/Streuung` | Helligkeit der Grundfarbe (Mittel der gespeicherten sRGB-Kanäle) bei 512 px über die UV-bedeckten Texel, je Objekt, nach Oberfläche gewichtet; Quelle ist das Bild am Base-Color-Eingang, sonst dessen Konstante |
| `rough` | mittlere Rauheit, ebenso; gepackte Maps (ORM, arm) über Separate Color mit dem richtigen Kanal |

Fehlt die Referenz, steht der Grund in einer Zeile: `ref missing: file missing` oder `ref <id>: not available (…)`.

## Abnahmegrenzen

| Größe | Grenze |
|---|---|
| Silhouette | ≥ 0,90 je Ansicht |
| Maße | 0,97–1,03 je Achse |
| Dreiecke | 0,5–1,5× |
| Texeldichte | ≥ 0,9× |
| Normal-Struktur | ≥ 0,3× (fein nur informativ) |
| Albedo | Mittel 0,85–1,15×, Streuung ≥ 0,5× |
| Rauheit | 0,9–1,1× |
| `vb.qa` | clean |

## Nachbau und Skript

Der Nachbau steht in `tests/fixtures/ref_crate.py` (`build_ref_crate()`), die Maße stammen aus der Referenz:

| Teil | Weg | Inhalt |
|---|---|---|
| Body | highlow | Low: Kasten 702 × 390 × 307 mm, Ecken r 4, Stirnseiten 3 mm zurückgesetzt, vier Zapfen und zwei schräge Griffmulden; High: je zwei Längsbretter (26 mm) vorn und hinten, je drei Stirnbretter (25 mm), drei Bodenbretter, Kanten r 4, Fugen 1 mm; Floater: 19 Nagelköpfe |
| Lid_Front, Lid_Back | midpoly | zwei Bretter 708 × 195 × 30, äußere Oberkanten r 8, Ausklinkungen 48 × 79 × 16 für die Zapfen |
| Cleat_L/R | midpoly | Trapezleisten 40 dick, 242/146 breit, 37 hoch, flache Stirnkanten r 6 |
| Rope_L/R | highlow | U-Schlaufe aus Bögen und Geraden über der Leiste, Enden durch zwei Bohrungen und darunter verknotet; Low: 15-seitige Rohre r 10, durch den Knoten als ein mit sich selbst vereinigtes Rohr; High: drei verdrillte Litzen, der Knoten ein offener Kleeblattknoten |
| Latch, Staple | midpoly | Überfall: Drahttropfen r 2,5 unter einer Krampe auf dem Deckel, über die Deckelvorderkante bis über einen Ring am Korpus |

Die Materialien tragen je Holz, Seil und Eisen die Mittelwerte der Referenz-Texturen (Grundfarbe linear, Rauheit,
Metall). Ausnahme: Holz bekommt Metall 0, die Textur sagt 0,28.

Merges `SM_RefCrate_Body` (Korpus, Leisten, Seile, Ring) und `SM_RefCrate_Lid` (Deckel, Überfall), Deckel-Pivot am
Scharnier, `texel=2400`.

`python scripts/ref_abgleich.py [--quick] [--out DIR]` baut den Nachbau in einem eigenen Headless-Blender. Danach
laufen Bake (normal, ao, curvature, basecolor, roughness, metallic), `vb.texture` (Presets `wood`, `rope`, `iron` in
den Referenz-Mittelwerten für Farbe und Rauheit), Merge, `vb.qa(fix='safe')` und `vb.ref_compare`. Zum Schluss rendert das Skript vier Ansichten (vorn 3/4, Korpusecke, Seilgriff, Überfall) in drei
Modi (Clay, Clay + Normal-Map, Material), links der Nachbau, rechts die Referenz. Ausgabe: 12 Bilder und `index.md`
mit einer Frage je Bild in `%LOCALAPPDATA%\vibeblend\look\referenz`. Mit `--quick`: 128 px, 4 Samples,
256-px-Texturen mit passendem Texelziel (128 px/m, sonst backt `qa` auf 4096 px neu), Bake nur normal, ao,
curvature.

## Ergebnisse

| Runde | Zeile | qa |
|---|---|---|
| 1 | `silhouette f 0.91 s 0.92 t 0.99 \| size 0.98 0.98 0.99 \| tris 0.99x \| texel 0.52x \| normal 1.71x/1.19x` | Korrektur auf 4096 verworfen (Scheinfehler am Seil) |
| 2 | `silhouette f 0.91 s 0.92 t 0.99 \| size 0.98 0.98 0.99 \| tris 1.39x \| texel 1.03x \| normal 1.90x/1.19x` | clean, in 1 Runde auf 4096² |
| 2, ausgerichtet | `silhouette f 0.95 s 0.95 t 0.98` (Rest unverändert) | Silhouette nach dem Review mit Ausrichtung gemessen: der Nachbau stand einige Millimeter versetzt |

Zwischen den Runden kamen Fixes an der Pipeline:
- **Bake-Vergleich**: In beide Richtungen zählt die beste Übereinstimmung im Umkreis. Der Umkreis ist 1 px plus
  die Parallaxe des Reliefs (High-Abstand × tan Blickwinkel), höchstens 3 px. Vorher meldeten Seillitzen und Fugen
  Fehler, weil ein Grat ein bis drei Pixel versetzt lag.
- **Curvature**: Das Vorzeichen kommt aus der Eigenverdeckung statt aus der Vertex-Pointiness (Look-Abnahme 1,
  Bild 08).
- **`uv.density`**: Die Korrektur nimmt die kleinste Zweierpotenz, quadratisch oder 2:1, die 90 % des Ziels
  erreicht (Bild 09: 4096×2048 statt 4096²).
- **`bake.high_flat`**: meldet flach schattierte Rundungen im High. Der facettierte Bolzen in Bild 04 war ein
  flacher Floater.

Am Nachbau kamen dazu: gerundete Eckpfosten, gerundete Deckelkanten, ein doppelter Überfall mit Öse.

Zwei Kandidaten aus Look-Abnahme 1 waren keine Fehler. Der braune Fleck an der Nut-Oberkante (Bild 04) ist eine
Spiegelung des Holzdeckels im Metall, die Basecolor dort ist einheitlich. Der weiße Bolzen ist gebacken, er ist
nicht Geometrie im Merge.

## Was Etappe 4 übernimmt

Die Bildpaare der Runde 2 zeigen die Struktur auf Referenzniveau: Fugen, Nägel, Litzen, Rundungen. Die
verbleibenden Unterschiede sind Material:
- Holzfarbe, Farbvariation und Maserung, Roughness/Metallic (die Referenz trägt sie in diff und arm)
- Fein-Detail der Normal-Map: Maserung, Kerben, abgestoßene Kanten
- Abnutzung an Kanten und Ecken

Den Knoten im Seilgriff hat der Nachbau später bekommen (offener Kleeblattknoten im High, zuerst ein angeschmiegter
Ikosaeder im Low, seit Etappe 6 ein Rohr durch den Knoten). Look-Abnahme 2 vergleicht dieselben Bildpaare mit Material.

## Look-Abnahme 2 (Etappe 4)

`python scripts/ref_abgleich.py`, Texturen 2048 px, mit `vb.texture`, LODs und Kollision. Die Spalte qa zählt die
offenen Befunde nach `vb.qa(fix='safe')`.

| Lauf | Zeile | qa | Bauzeit |
|---|---|---|---|
| 1 (look2) | `albedo 0.42x Streuung` (alte Malschichten) | 23 | – |
| 2 (look3) | `silhouette f 0.98 s 0.98 t 0.98 \| tris 2.07x \| texel 0.54x \| normal 1.57x/1.50x \| albedo 0.90x/0.92x \| rough 0.99x` | 23 | 7038 s |
| 3 (look4) | `silhouette f 0.98 s 0.98 t 0.98 \| size 0.98 0.99 1.00 \| tris 1.38x \| texel 0.54x \| normal 1.57x/1.50x \| albedo 0.90x/0.91x \| rough 0.99x` | 28 (mit dem Stand von heute 25) | 4850 s |
| 4 (look5, Etappe 6) | `silhouette f 0.98 s 0.98 t 0.98 \| size 0.98 0.99 1.00 \| tris 1.45x \| texel 0.54x \| normal 1.42x/1.39x \| albedo 0.90x/0.92x \| rough 0.99x` | 6 | 3605 s |
| 5 (look5_4k, 4096 px) | `silhouette f 0.98 s 0.98 t 0.98 \| size 0.98 0.99 1.00 \| tris 1.45x \| texel 1.07x \| normal 1.42x/1.42x \| albedo 0.90x/0.92x \| rough 0.99x` | 1 (Ruling) | 2142 s |

Zwischen den Läufen kamen diese Fixes:
- Holz: Faserbänder, Einzelkratzer, Ton je Brett, Kantenschmutz (Lauf 1 → 2).
- Stirnseiten eines Kasten-Teils zeigen Brettmaserung statt Wolken.
- Kratzer höchstens `scratch_len` lang (Holz 8 cm).
- Eisen metallisch wie die Referenz.
- `ref_compare` misst nur LOD0 (tris 2,07× → 1,38×).
- Eine gescheiterte qa-Runde wird verworfen statt neu gebacken (7038 s → 4850 s).

Bildvergleich look3 → look4 (je links Nachbau, rechts Referenz):
- **Ecke nah, Seil:** Die Stirnseiten zeigen Bretter statt Farbwolken. Die Haarkratzer quer über die Fläche sind
  weg.
- **Überfall:** Das Eisen glänzt metallisch. Die 35-cm-Kratzer sind weg.
- **Offen:** Die Referenz ist verwitterter. Sie ist grauer, hat Schmutz in der Maserung, dunklere Kanten und
  Ecken und sichtbare Nagelköpfe auf den Stirnseiten. Der Nachbau wirkt neuer, satter und glatter. Die Messwerte
  liegen trotzdem in den Grenzen: albedo 0,90×, Streuung 0,91×, rough 0,99×.

Gegen die Abnahmegrenzen:
- Erfüllt: Silhouette, Maße, Dreiecke, Normal-Struktur, Albedo und Rauheit.
- Nicht erfüllt: Texeldichte und qa.

Texeldichte: 2048 px ergeben 1233 px/m, das Ziel `texel=2400` braucht 4096 px. Die qa-Korrektur auf 4096 löste
6 `bake.miss` und 2 `bake.compare` aus und wurde verworfen.

Die offenen qa-Befunde von look4, nachgeprüft mit dem Stand von heute am gespeicherten `.blend`:

| Befunde | Ursache | Stand |
|---|---|---|
| 14 `bake.compare:Rope_*` (11 error) | alle am Knoten: Je Seil weichen ~800 von 26 000 Pixeln ab (3 %). Meist sind es Splitterinseln mit 38–600 px. Zwei Inseln mit je ~2 600 px liegen bei 15 %: Kreuzungen der Litzen, die der Ikosaeder-Low überbrückt | Low jetzt ein Rohr durch den Knoten, mit sich selbst vereinigt (+297 Dreiecke je Seil). Kiste bei 2048 px nur mit Normal-Map, gleicher Code: 7 statt 14 (3 statt 9 error), Abweichung je Seil 1,0–1,2 % statt 3,0–3,1 %. Dazu bekommen Rückseitentreffer des Bakes (Strahlen, die zwischen den Windungen im High starten) die Normale des Lows: Seil allein 3 statt 4 error, 2,2 % statt 2,4 %. Übrig blieben drei kleine Inseln an Kreuzungen der Windungen (300–700 px im Vergleichsbild, je ~100 abweichend), die auch frontal abwichen; Käfig (4–14,5 mm), UV-Verzerrung, Glättung, Tangenten und ein Überstand des Highs (dort ≤ 0,8 mm) schieden aus. Ursache: Parallaxe in bis 4 mm tiefen Rinnen, die auch bei Facing 0,9 noch 3–13 px ausmacht. Behoben mit Vergleich v7 (Versatz je Pixel aus dem Bake-Strahl, über 1 px zählt nicht): Seil allein 0 `bake.compare` |
| 5 `bake.miss:Body` (1 error) | 4–31 px je Insel, Strahlen in die 1-mm-Fugen der Bretter | mit der gemittelten Füllung behoben (`bake` v4): im Normal-Lauf bei 2048 px 0 |
| `pbr.albedo:RefIron` | das Referenz-Eisen selbst: sRGB 77 bei metallic 0,75 | Ruling: referenztreu |
| `tex.seam:Latch`, `tex.seam:Staple` | alte Nahtprüfung | mit der relativen Prüfung behoben |
| `tex.seam:Rope_L` | Muster mit 1,8 sRGB-Stufen entlang der Nähte, unsichtbar | behoben mit der Signalschwelle 2,5 Stufen |
| `tex.seam:Body` | 0,23 über die Naht gegen 0,92 innerhalb einer Seite, 7,3 Stufen. Gebrochen waren nur 90°-Kanten zwischen Längs- und Stirnseiten, wo die Faser absichtlich dreht | behoben: diese Nähte zählen nicht (danach 0,80 gegen 0,76) |
| `tex.seam:Rope_L`, `tex.seam:Rope_R` (Normalensprünge) | 46 % der glatten Nähte springen > 20°; die Litzen drehen die Normale auch innerhalb einer Seite | mit dem Vergleich innerhalb einer Seite 33–35 %. Ursache: Die Prüfung verglich Punkt für Punkt. Am Seil springt die Normale über die Naht genauso oft wie innerhalb einer Seite (> 20°: 34,6 % gegen 34,7 %). Behoben: Vergleich der Verteilungen, Seil 0 % |
| `shade.flat`, `topo.degenerate` an `Staple_bake` | im Lauf mit dem Code vor dem Skalierungs-Fix (freeze v2) gesehen | blieb auch mit freeze v2. Ursache im Nachbau: Ring mit Knicken bis 49° (Fase auf 2-mm-Draht) und eine ebene Facettenreihe. Behoben: Segmente nach gleichem Drehwinkel, Seiten eine Viertel-Teilung gedreht; Geometrie-qa ohne Befund an der Krampe |
| `uv.density` | 2048 statt 4096 px | siehe oben |

## Look-Abnahme 3 (Etappe 6)

Lauf 4 (look5) mit dem Stand 607ded2: Seilknoten als Rohr, Krampe neu aufgeteilt, `bake` v5 (Rückseitentreffer),
Vergleich v6 (Parallaxe), Nahtprüfung über Verteilungen. qa: 6 statt 25 offene Befunde, Bauzeit 3605 statt 4850 s.
Die qa-Korrektur hob die UV-Auflösung. Das löste `uv.density`, brachte aber einen `bake.compare` mehr, also wurde sie
verworfen.

| Befund | Stand |
|---|---|
| `bake.compare:Rope_L#38` (error, 18 %, p95 40°) | weicht auch frontal ab, wie die drei Inseln der Seilprobe oben: Parallaxe in tiefen Rinnen; mit Vergleich v7 an der Seilprobe kein Befund mehr |
| `bake.compare:Rope_R#34` (warn, 6 %) | ebenso |
| `bake.compare:Rope_L#46`, `bake.compare:Rope_R#32` (warn, 4–6 %) | Parallaxe (Hinweis `parallax only`); mit v7 ebenso |
| `pbr.albedo:RefIron` | Ruling: referenztreu |
| `uv.density:main` | 2048 statt 4096 px |

Gegen die Abnahmegrenzen:
- Erfüllt: Silhouette, Maße, Dreiecke (1,45×), Normal-Struktur, Albedo und Rauheit.
- Nicht erfüllt: Texeldichte (2048 px) und qa clean (1 error am Seil).

Im Bild (`03_seil_normal`) liest sich der Knoten als gekreuzte, gedrehte Stränge statt als weiche Masse. Holz und
Eisen sind unverändert. Der LOD-Schritt meldete am Deckel „texture swims up to 187 mm“. Das war ein Messfehler (UV in
Lücken zwischen den Inseln, 6126d60); am gespeicherten `.blend` nachgemessen sind es 11 mm an den Brettecken.

## Look-Abnahme 4 (4096 px)

Lauf 5 (look5_4k) mit dem Stand 60a5f8e: wie Lauf 4, dazu Vergleich v7 (Parallaxe je Pixel aus dem Bake-Strahl).
Texturen 4096 px ab Start (`--res 4096`), Unwrap 2454 px/m (Ziel 2400). Bake 6 Maps ohne Supersampling in 1279 s,
Bauzeit 2142 s auf 4 CPUs. Der Lauf ist schneller als look5 bei 2048 px (3605 s): Dort hob die qa-Korrektur die
Auflösung an, backte neu und verwarf die Runde.

`vb.qa` lässt einen Befund offen: `pbr.albedo:RefIron` (warn), das Ruling „referenztreu“ aus Look-Abnahme 2. Mit
`vb.qa_waive` ist der Nachbau clean. Die `bake.compare` am Seilknoten sind weg, ebenso `uv.density`. Der LOD-Schritt
warnt weiter vor Texturschwimmen an den Brettecken (Korpus LOD1 3 mm auf 2 %, Deckel LOD1 11 mm auf 4 % der
Dreiecke); das ist eine Schritt-Warnung, kein qa-Befund.

Gegen die Abnahmegrenzen:
- Erfüllt: Silhouette (0,98), Maße, Dreiecke (1,45×), Texeldichte (1,07×), Normal-Struktur (1,42×), Albedo
  (0,90×, Streuung 0,92×), Rauheit (0,99×).
- `vb.qa` clean bis auf das Ruling am Eisen.

Damit ist die Abnahme erfüllt.

![Vorn 3/4 mit Material: links Nachbau, rechts Referenz](bilder/look_4k_vorne_material.jpg)

![Seilgriff, Clay mit Normal-Map: links Nachbau, rechts Referenz](bilder/look_4k_seil_normal.jpg)

Im Bild bleibt, was Look-Abnahme 2 und 3 schon sahen: Die Referenz ist verwitterter, grauer und hat dunklere Kanten.
Der Knoten liest sich im Nachbau als gekreuzte, gedrehte Stränge, in der Referenz als weichere Masse. Beides liegt in
den Messgrenzen und ist eine Stilfrage des Nachbaus, keine der Pipeline.
