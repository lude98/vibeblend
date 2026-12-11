# Qualitätskontrolle (Etappe 3b)

Wie `vb.qa` ein Prop prüft, Befunde selbst korrigiert, Bakes per Render vergleicht und Problemstellen zeigt.
Entwurf: `docs/entwurf.md` (§16, §20). Bakes davor: `docs/bake.md`,
Geometrie: `docs/geometrie.md`, Eichung der Schwellen: `docs/kalibrierung.md`.

```python
vb.qa('#Crate')                                  # no-test  prüfen: eine Zeile, wenn sauber
vb.qa('#Crate', fix='safe')                      # no-test  Korrekturen anwenden, höchstens 3 Runden
vb.qa('#Crate', fix='safe', max_iter=1, budget_s=60)  # no-test
vb.qa_view('bake.compare:Bracket#3')             # no-test  markierter Ausschnitt: Unterschrift + Pfad
```

Das Bild selbst liefert das `view`-Werkzeug: `mode='qa'`, `target='<Befund-Id>'` für einen Ausschnitt (256 px,
etwa 90 Tokens) oder `target='#Crate'` für den Prüfbogen (600 px, etwa 480 Tokens). In der Kommandozeile:
`vibeblend view --qa '#Crate'`.

## Die Antwort von `vb.qa`

- sauber: `qa Crate: clean (32 checks)` (mit `materials` 42)
- mit Befunden: Kopfzeile plus höchstens 11 Zeilen `<id>: <Text> -> <Korrektur>`
- Trägt ein Befund eine Aktion und laufen dadurch fertige Schritte neu, die zusammen mindestens 10 s brauchten,
  nennt die Zeile die Kosten aus den gemessenen Laufzeiten im Ledger (Spezifikation §16, „Konvergenz … mit
  Kostenschätzung“): `xform.pivot:SM_Crate: … -> pivots={…} (redoes pivot, hardsurface, freeze, unwrap, bake: ~3 min)`.
  Hebt die Korrektur die Texturauflösung (`uv.density` → `unwrap res=`), zählen Bake, Texture und Merge mit dem
  Pixelfaktor: `(redoes unwrap, bake, texture at 16x the pixels: ~40 min)`.
- Folgeläufe nennen nur Änderungen: `qa Crate: new 1, fixed 2, left 0`
- Prüfungen, deren Schritt noch nicht lief, warten: `; 4 wait for bake`

Eine Befund-Id ist stabil (`<Prüfung>:<Ort>`, zum Beispiel `uv.margin:Body_bake#2/Lid_bake#0`) und dient für
`vb.qa_waive(id, Grund)` und `vb.qa_view(id)`.

## Korrekturen: `fix='safe'`

Korrekturen sind Parameteränderungen. Ein Befund kann eine Aktion tragen (Schritt, Parameter, Wert):

| Befund | Aktion |
|---|---|
| `bake.miss` | `bake cage={'<Teil>': 1,5 × verwendeter Käfig}` (mindestens der automatische). Fehlstrahlen an harten Kanten füllt der Bake schon selbst mit gemittelten Strahlen; was bleibt, sind Löcher im High oder ein zu kleiner bzw. zu großer Käfig |
| `bake.cage` (Zahl) | `bake cage={'<Teil>': automatischer Käfig}` |
| `bake.compare` mit Fehlstrahlen | wie `bake.miss` |
| `uv.margin` | `unwrap margin_px=max(m + 2, 1,5 × m)` |
| `uv.density` (gesamt) | `unwrap res=` kleinste Zweierpotenz (quadratisch oder 2:1), die 90 % des Ziels erreicht, bei geändertem Seitenverhältnis mit 10 % Reserve; reicht keine bis zum Plattform-Maximum, keine Aktion |
| `xform.pivot` | Asset `pivots={'<Mesh>': 'base'}` |
| `sil.facets` | `hardsurface segments=` aktuelle Segmente × Faktor aus dem Text |
| `shade.faceted` | `hardsurface angle=30`, nur wenn der Winkel davon abweicht |

`bake.high_flat` (ein High zeichnet Rundungen flach schattiert, die Facetten landen in der Normal-Map) trägt keine
Aktion: VibeBlend ändert kein vorgegebenes High; die Korrektur heißt Shade Smooth (nach Winkel).

Ablauf einer Runde:
1. Von allen Aktionen zählen nur die des frühesten Schritts (die Asset-Konfiguration zählt als `pivot`).
2. Mehrere Aktionen auf denselben Parameter werden gemischt: dicts schlüsselweise, Zahlen mit dem größeren Wert.
3. Die Werte werden als explizite Parameter gesetzt. Alle Schritte, die vor der Schleife fertig waren und es nicht
   mehr sind, laufen neu, in Pipeline-Reihenfolge. `export` und `engine_verify` bleiben stale: Sie schreiben
   außerhalb der .blend.
4. Die gewichtete Befundsumme (error 10, warn 3, info 1) muss sinken. Sonst wird die Runde verworfen wie ein
   atomarer `vb.finalize`-Lauf, und die Schleife endet:
   - Ihre Schritt-Läufe werden aus der Historie zurückgenommen.
   - Ledger-Einträge und erzeugte Bilder kommen aus einem Schnappschuss vom Rundenbeginn zurück.
   - Die Parameter gehen auf ihre alten Werte zurück.

   Es läuft nichts neu, kein Bake. Am Nachbau kostete das Zurückbacken einer 4096-Runde vorher 30 Minuten und
   ergab bitgleich dieselben Bilder.

Weitere Regeln:
- Ein Wert, den ein Parameter in dieser Schleife schon hatte, wird nie wieder gesetzt. Das verhindert Umkehrungen
  und Kreisläufe.
- `fix='safe'` erzwingt nichts. Ist der Zielschritt oder ein späterer Schritt geschützt (edited, adopted = locked
  oder frozen, conflict, missing, failed), endet die Schleife und nennt ihn.
- Ein Bake- oder Vergleichsauftrag, der `budget_s` überschreitet, pausiert die Schleife. Der nächste Aufruf setzt sie
  fort und wendet nichts doppelt an. Ohne `budget_s` wartet der Vergleich bis zu 120 s je Runde.
- Wurde ein Parameter der pausierten Runde inzwischen geändert, bricht die Schleife ab und lässt den neuen Wert
  stehen.
- Stoppt ein Folgelauf mitten in einer Runde, wird die Runde ebenso verworfen.
- Solange die Schleife auf einen Auftrag wartet, gibt `vb.qa` nur die Kopfzeile mit der Wartemeldung zurück. Die
  Prüfungen eines halb gelaufenen Stands laufen nicht und werden nicht gespeichert. `new`/`fixed`/`left` am Ende
  zählen gegen den Stand vor dem Fix.
- Ein Käfig als Zahl gilt für alle `highlow`-Teile. Eine Aktion für ein Teil ändert nur dieses Teil.

Beispielzeilen (an die Kopfzeile angehängt):
- `qa Crate: clean (32 checks); fixed in 1 round: bake cage={'Bracket': 0.0123}`
- `...; fixed in 2 rounds: asset pivots={'SM_Crate_Body': 'base', 'SM_Crate_Lid': 'Hinge'}, bake cage={...} (reruns: pivot, freeze, unwrap, bake)`
- `...; fix stalled in round 1 (score 9 -> 9), restored bake cage` (ein Loch im High hilft kein Käfig)
- `...; fix stalled in round 1 (score 159 -> 170), restored unwrap res; it raised 4 bake.compare, 2 tex.seam` (was die Runde neu ausgelöst hat, nach Anzahl: der Grund, warum der Wert nicht half)
- `...; fix stopped at hardsurface: freeze edited (fix='safe' never forces)`
- `...; fix waits for bake (job 12); call again` (ebenso `bake_compare`)
- `...; fix stopped at unwrap: rolled back: …, restored unwrap margin_px`
- `...; fix abandoned: bake cage changed since round 1`
- `...; max_iter reached, 1 fixable left`

## Transformationen

- `xform.pivot`: Pivot weiter als die halbe Diagonale außerhalb des Meshes (Aktion `pivots={'<Mesh>': 'base'}`).
- `xform.scale` (Fehler): Ein Teil ist auf einer Achse auf (fast) null skaliert. Es wäre im Bake und im Export
  flach, seine Normalen unbestimmt. Fix: Skalierung 1.
- `xform.socket`: Ein Socket ist skaliert oder gespiegelt. Die Engine überträgt das auf alles, was daran hängt. Fix:
  Lage und Drehung behalten, Skalierung 1.

## Asset-Lint

Vier Prüfungen ohne Engine, die Namen, Maßstab, Texturgröße und Pivot kontrollieren:

| Id | Schritt | Schwere | meldet | Fix-Text |
|---|---|---|---|---|
| `name.engine:<Name>` | plan | warn | Asset-, Texturset- und Socket-Namen mit anderen Zeichen als Buchstaben, Ziffern, `_` und `-`. Sie werden Dateinamen (`T_<Asset>_<Set>_BaseColor`) und Namen in der Engine. | Namen ändern |
| `name.engine:<Mesh>` | plan | info | selbst benanntes Export-Mesh (`merge={...}`) ohne `SM_` | `merge={'SM_<Mesh>': ...}` |
| `units.scene:<Szene>` | plan | warn | Einheitenmaßstab `scale_length` ≠ 1 | Maßstab 1, Teile um den alten Wert skalieren und anwenden |
| `budget.res:<Set>` | unwrap | warn | Texturgröße über dem Plattform-Maximum, oder keine Zweierpotenz | `vb.unwrap('#A', res=...)` |
| `xform.pivot_tilt:<Mesh>` | pivot | warn | Pivot mehr als 1° aus „Z oben“ gekippt, weil das erste Teil gedreht ist (Modus `origin`, `base`, `center`) | `vb.apply('<Teil>', 'transforms')` oder ein aufrechtes Empty als Pivot |

Gründe:
- **Einheiten:** VibeBlend liest Blender-Einheiten als Meter: Größenprüfung, Texeldichte, Kameras des Profils. Der
  FBX-Export für Unreal rechnet den Maßstab ein (`apply_unit_scale=True`). Bei `scale_length` 0,01 stimmen also die
  Schwellen der QA nicht, und die Dateien haben eine andere Größe als gemessen.
- **Zweierpotenz:** `res` lässt jede Zahl zu (`res=3000`). Mip-Ketten und Blockkompression wollen Zweierpotenzen.
  Unreal baut für andere Größen keine Mips und streamt sie nicht.
- **Kippung:** Der Pivot übernimmt Lage und Drehung des ersten Teils. Ist es um X oder Y gedreht (typisch nach einem
  Import aus einem Y-oben-Programm), liegt das Mesh in Unreal auf der Seite. Eine Drehung um Z ist erlaubt. Ein Empty
  als Pivot ist Absicht und wird nicht geprüft.

## Bake-Vergleich per Render

Ist der Bake fertig, stößt `vb.qa` den Schritt `bake_compare` an (Hintergrundauftrag `bakecmp`, gecacht über die
Digests der Normal-Maps). Er rendert je Ansicht drei Emissionsbilder in EXR:
- die Lows mit ihrer gebackenen Normal-Map als Weltnormale
- die Referenz: das High für `highlow`, den Bevel-Shader (Radius aus `hardsurface`) für `bevelbake`
- die IDs: Teil + 1, Insel + 1 und 1 + Zuwendung zur Kamera

Ansichten sind die sechs Achsansichten und zwei isometrische. Die Auflösung beträgt etwa ein Pixel je Texel der
erreichten Dichte, mindestens 128 und höchstens 768 px.

Ein Pixel einer Insel zählt in jeder Ansicht, die seine Fläche zu mindestens 0,75 frontal sieht (etwa 41°). So wird
eine gekrümmte Insel, etwa ein zu einem Streifen abgewickeltes Rohr, stückweise dort bewertet, wo das Stück zur Kamera
zeigt. Sieht keine Ansicht die Insel so frontal, zählt sie in ihrer frontalsten Ansicht mit Pixeln ab 0,55.
Streifende Blicke zeigen Parallaxe zwischen Map und Geometrie, die kein Bake vermeidet. Pixel an ID-Grenzen fallen weg
(1 px Erosion).

Ein Pixel des Lows zeigt die Normale des Punkts, den sein Bake-Strahl im High traf. Bei einem Highlow-Teil ohne
Käfig-Objekt schießt der Vergleich diesen Strahl je Pixel noch einmal (vom Low-Punkt entlang seiner Normale, Extrusion
wie beim Bake) und misst, wie weit die Kamera den Treffer neben dem Pixel sieht. Pixel mit mehr als 1 px Versatz
zählen nicht: Dort vergliche der Render zwei verschiedene Stellen des Highs, etwa eine Rinne zwischen Seillitzen
schräg gesehen. Keine Normal-Map kann das treffen.

Die Prüfung `bake.compare:<Teil>#<Insel>` meldet eine Insel, wenn mindestens 12 Pixel und 3 % ihrer Pixel mehr als
15° abweichen; ab 15 % ist es ein error. Hat die Insel Fehlstrahlen, schlägt sie den Käfig vor. Ohne gemessenen
Versatz (Teil mit Käfig-Objekt) gilt eine Insel als Parallaxe, wenn sie dort besteht, wo eine Ansicht sie fast frontal
sieht (Facing ab 0,9, mindestens 50 Pixel, unter 3 % abweichend). Der Hinweis nennt dann ein näheres Low oder
`vb.qa_waive`. Sonst nennt er die Glättung des Lows oder UV-Verzerrung; eine falsche Map (etwa ein gespiegelter
Grünkanal) weicht auch frontal ab.

Eichung an der gemischten Testkiste (512², Render 256 px):

| Fall | größter Anteil | p95 |
|---|---|---|
| sauber | 0,2 % | 1,2° |
| Käfig 0,1 mm am Beschlag | 5,1 % | 15,7° |
| Grünkanal gespiegelt | 6,5 % | 26,9° |

Nicht verglichen werden `midpoly`-Teile (keine Normal-Map) und Inseln außerhalb der Kacheln des Layouts. Mit UDIM
bekommt der Worker die Normal-Map als gekacheltes Bild und vergleicht alle Kacheln. Ohne
normal-gemappte Teile ist der Schritt sofort fertig, ohne Auftrag. Scheitert der Render, meldet
`bake.compare:render` den Fehler. Dieselbe Eingabe wird einmal wiederholt, danach erst nach einem neuen Bake.

## `qa_view`: gezielte Ausschnitte

| Präfix | Bild |
|---|---|
| `bake.compare:` | Ansicht mit den meisten gezählten Pixeln, Low grau schattiert, gezählte Pixel über 15° rot, Inselrand gelb |
| `bake.miss:` | UV-Raum: gebackene Normal-Map, Fehlstrahlen rot, Inselrand gelb |
| `uv.overlap:`, `uv.margin:` | UV-Raum: die beiden Inseln rot und blau, Überlappung magenta |
| `bake.overlap:` | die Map, Konfliktpixel rot |
| `tex.seam:` | UV-Raum: texturierte Grundfarbe, Nähte gelb, Nähte mit abreißendem Muster rot |
| `tex.normal:`, `pbr.albedo:`, `pbr.metal:` | UV-Raum: die texturierte Map, betroffene Texel des Sets bzw. Materials rot |
| alle übrigen | Perspektive der genannten Objekte |

Der Ausschnitt umfasst die markierten Pixel plus 25 % (mindestens 32 px), quadratisch, auf 256 px skaliert.
Verteilen sich die Markierungen über mehr als ein Viertel eines Bildes ab 512 px (Nahtbrüche über einen Atlas), zeigt
er das Achtel mit den meisten Markierungen (mindestens 64 px); die Unterschrift endet dann auf
`(the densest spot)`. Eine unbekannte, schon behobene oder mehrdeutige Id antwortet mit einer Zeile ohne Bild.

## Prüfbogen

`view mode='qa' target='#Crate'` liefert vier Kacheln zu je 300 px:
1. Beauty (Material-Shading, Merge-Meshes, sonst Bake-Meshes)
2. Drahtgitter (Kanten der zur Kamera zeigenden Flächen)
3. UV-Dichte: Inseln nach erreicht/Ziel eingefärbt; unter 0,85 blau, bis 1,33 grün, darüber rot, ohne Ziel grau
4. Bake-Abweichung: Wärmebild 0–30° der Ansicht mit den meisten abweichenden Pixeln; sonst die Normal-Map, sonst grau
   mit „no bake“

Die Unterschrift nennt den Median der Dichte gegen das Ziel und die schlimmste Insel.

Beauty und Drahtgitter zeigen nur diese Meshes (und die Lichter der Szene). Quellteile, LODs und andere Objekte am
selben Ort sind für die beiden Renders ausgeblendet; danach ist `hide_render` jedes Objekts wie vorher.

Die vorletzte Zeile prüft Belichtung und Lesbarkeit (Spezifikation §16) an den Asset-Pixeln der Beauty-Kachel
(alles, was sich vom Hintergrund in den Ecken unterscheidet): `look: values 0.18-0.71 (median 0.42) under the sheet
light, ok`. Hinweise kommen bei Median unter 0,08 (`reads dark`) oder über 0,85 (`reads bright`), bei einer Spanne
p5–p95 unter 0,10 (`flat values`: Teile und Materialien schwer zu unterscheiden) und ab 5 % geclippten Pixeln.

Die letzte Zeile (`design: …`) liefert messbare Hilfsgrößen für die Gestaltungs-Checkliste
(`skills/blender/reference/game-assets.md`), die die KI am Prüfbogen abarbeitet. Es sind Hinweise, keine Befunde:
- Größe des Assets in m und der Maßstab der Designkamera (1 px = N mm), zum Abgleich mit echten Maßen.
- Detailverteilung: Teile, deren Dreiecke je m² mindestens das 3-Fache über oder unter dem Median liegen. Sie sind
  entweder der Blickfang oder verschwenden Dreiecke.
- Anteil der formgebenden Kantenlänge (Flächenwinkel über 20°), der ohne Fase scharf bleibt (über 75°). Kanten unter
  2 px an der Designkamera zählen nicht.

Gemessen wird an den Bake-Meshes, vor `freeze` an den Teilen, und zwar in Weltkoordinaten.

## Kalibrierung

Die Schwellen der Topologie-, Schattierungs- und UV-Prüfungen (`topo.*`, `shade.*`, `uv.*`) sind an zwölf CC0-Props
von Poly Haven geeicht: höchstens 10 % Fehlalarme je Prüfung (`tests/test_calibration.py`, Ergebnisse und Begründungen
in `docs/kalibrierung.md`). Bake- und Render-Prüfungen sind an synthetischen Fällen geeicht (oben).

Nicht am Korpus geeicht sind:
- `sil.*`: hängt an Designkamera und Plattform, die Korpus-Props haben keine;
- `size.plausible`, `xform.*` und `budget.tris`: Faustregeln;
- die Texturprüfungen `pbr.*` und `tex.*`: PBR-Wertebereiche und die Fälle der Tests. Der Korpus hat keine
  spielfertigen Texturen.

## Look-Abnahme 1

```
python scripts/look_etappe3.py            # volle Qualität: Start 2048, Cycles 64 Samples (GPU)
python scripts/look_etappe3.py --quick    # 128 px, 4 Samples, temporärer Ordner (Test)
```

Das Skript startet einen eigenen Headless-Blender. Dort baut es die Testkiste mit allen drei Wegen: Korpus `midpoly`,
Deckel `bevelbake` mit 10 mm Radius, Beschlag `highlow` mit V-Nut-High und Bolzen. Danach laufen `bake` (Standard-Maps
plus basecolor, metallic, roughness), `merge` und `vb.qa(fix='safe')`; fehlt Texeldichte, hebt die
Korrektur die Auflösung (index.md nennt die erreichte). Gerendert wird mit der Welt
`studio_small_09`, offline neutral grau. Die Bilder landen in `%LOCALAPPDATA%\vibeblend\look\etappe-3`:

- 3/4 vorn, 3/4 hinten mit 60° geöffnetem Deckel
- Nahaufnahmen von Deckelkante, Beschlag und Korpusecke
- Ausschnitte von AO und Curvature, die UV-Dichte und der Prüfbogen

`index.md` dort stellt zu jedem Bild eine Frage. Look-Punkte:

- Kanten bei midpoly smooth-all
- gestauchte Bevel-Streifen und die Rundung der Deckelkante
- Nut und Bolzen
- AO unter dem Beschlag, Vertex-AO auf dem Beschlag
- Curvature-Vorzeichen an konkaven Kanten
- Kantenschärfe bei 2048

Die Kiste trägt kein Logo. Das Logo gehört zu den festen Testtexturen der Engine-Tests, deren UV-Layout die
Pipeline nicht erzeugt.

## Referenzabgleich

`vb.ref_compare` misst ein Asset gegen ein AAA-Referenz-Prop: Silhouette, Maße, Dreiecke, Texeldichte und
Normal-Detail als Verhältnis zur Referenz. `scripts/ref_abgleich.py` stellt den Nachbau von `wooden_crate_01`
der Referenz in Bildpaaren gegenüber. Grenzen und Ergebnisse stehen in `docs/referenz.md`.

## Texturprüfungen (Etappe 4)

Sechs Prüfungen lesen die Maps des Schritts `texture` (`tex.compress` die Maps nach `merge`) (`docs/texturierung.md`). Sie laufen nur bei Assets mit
`materials`; ohne Materialien warten sie nicht und zählen nicht mit. `pbr.colorspace` liest die Quellmaterialien
und läuft nach `plan`.

| Prüfung | Meldet | Stufe |
|---|---|---|
| `pbr.albedo:<Material>` | mehr als 5 % der Texel außerhalb des PBR-Bereichs: Nichtmetall unter sRGB 30 oder über 240, Metall unter sRGB 180 | warn |
| `pbr.metal:<Material>` | mehr als 10 % der Texel mit Metallic zwischen 0,15 und 0,85 | warn |
| `pbr.rough:<Material>` | eine Rauheit überall (Streuung unter 0,01): wirkt wie flaches CG; Abhilfe `rough_var` oder Abnutzung, Schmutz, Kratzer im Preset | warn |
| `pbr.colorspace:<Bild>` | ein Bild eines Quellmaterials speist einen Daten-Eingang (Rauheit, Metallic, Normal, auch über Normal Map oder Separate Color) in einem Farbraum, oder einen Farb-Eingang (Grundfarbe, Emission) als Daten; Bake und Texturierung lesen dann falsche Werte | warn |
| `tex.normal:<Set>` | mehr als 0,5 % der Normal-Map zeigt in die Fläche (z < 0) oder liegt in ihr (x² + y² > 1: eine Engine, die z aus Rot und Grün rekonstruiert, BC5, kann das nicht), oder die mittlere Länge (Median) liegt außerhalb 0,9–1,1 (sRGB-kodiert oder ein Farbbild). Einzelne zu kurze Vektoren zählen nicht (JPEG, Filterung; Shader normalisieren) | error |
| `tex.seam:<Teil>` | Muster reißen an den UV-Nähten ab (über die Naht deutlich schwächer korreliert als innerhalb einer Seite im selben Abstand), oder Normalen springen über glatt schattierte Nähte | warn |
| `tex.compress:<Set>` | Schätzung des Blockkompressionsfehlers auf bis zu 4096 zufälligen 4×4-Blöcken (braucht `merge`). ORM nur bei `compress` `normal` (BC1): 95. Perzentil des Fehlers in G oder B über 12 von 255 Stufen, Abhilfe `compress={'ORM': 'high'}` (BC7). Normal unter BC5: 95. Perzentil des Winkelfehlers über 4°, keine Aktion. Gemessen: Testkasten 0,05 Stufen / 0°, Munitionskiste 2,83 Stufen / 0,41° (siehe `docs/kalibrierung.md`) | warn |

`<Material>` ist der Schlüssel aus `materials` (Slot-Material oder Teilname). Die Zuordnung Texel → Material kommt
aus dem Rastern der Bake-Meshes mit derselben Slot-Zuordnung wie im Schritt.

**Durchsichtige Texel.** `pbr.*` und `look.*` zählen nur Texel mit Alpha ≥ 0,5 (die Map `Opacity`, sonst der
Alpha-Kanal von BaseColor). Eine Glasscheibe mit hellem Grau (sRGB 254) und Alpha 0,25 gilt deshalb nicht als zu
heller Albedo-Wert. Ein Set, das ganz durchsichtig ist, bleibt ohne Texel und damit ohne Befund (`docs/texturierung.md`,
„Transparenz“).

**Nahtprüfung.** Entlang jeder UV-Naht wird die Grundfarbe an acht Stellen je anderthalb Texel innerhalb beider
Seiten gelesen (sRGB-Helligkeit). Je Naht und Seite wird der Mittelwert abgezogen: Schichten, die eine Seite als
Ganzes verschieben (Schmutz auf Oberseiten, AO in einer Kehle), zählen so nicht. Die übrigen Verläufe beider Seiten
werden über alle Nähte des Teils korreliert, gewichtet mit der Nahtlänge. Unter 0,3 bei mehr als 2,5 sRGB-Stufen
Variation entlang der Nähte (darunter ist ein Bruch nicht zu sehen) meldet die Prüfung. Am Testkisten-Set liegen 3D-Muster bei
0,68 bis 0,90, Muster im UV-Raum (Testfehler `faults=['uv_noise']`) bei 0,02 bis 0,12. Nähte, an denen Holz
absichtlich die Faserrichtung wechselt (Stirnseite gegen Längsseite eines Kastens, wie `vb.texture` die Faser legt),
zählen nicht mit: Dort stoßen auch an echten Kisten andere Bretter aneinander. Auf glatt schattierten Nähten
(Ecken-Normalen weniger als 5° auseinander) werden außerdem die Weltnormalen beider Seiten verglichen, im
Tangentenraum, in dem Blender gebacken hat (MikkTSpace). Gezählt wird der Anteil der Nahtlänge mit über 20° Abstand,
abzüglich des Anteils, der innerhalb einer Seite über dieselbe Strecke ebenso weit dreht: Litzen und Maserung drehen
die Normale schon über drei Texel um 20–40°, über die Naht so oft wie daneben. Ab 25 % Überschuss meldet die
Prüfung. `qa_view` markiert die einzelnen Stellen, an denen der Sprung 10° über der Drehung innerhalb der Seite
liegt.

## Realismus (`look.*`)

Fünf Prüfungen messen je Material des fertigen Assets, woran eine Fläche als echt statt als Spielzeug gelesen wird.
Sie laufen mit den Texturprüfungen (nur mit `materials`) und lesen dieselben Maps, dazu die gebackene AO und die
Bake-Meshes: Für jedes Texel kennen sie seine Weltgröße und den Abstand zur nächsten konvexen Kante. Pixelangaben
gelten für die Entwurfskamera (`first_person`: 1 px ≈ 1 mm). Materialien unter 2000 Texeln oder mit Texeln über
6 mm werden nicht beurteilt. Alle Schwellen sind am CC0-Korpus geeicht (`docs/kalibrierung.md`, „Realismus“).

| Prüfung | Meldet | Abhilfe im Befund |
|---|---|---|
| `look.gloss:<Material>` | Glanz wie Lack: die Rauheit streut innerhalb von 5 mm um weniger als 2,2 % ihres Medians (Korpus 2,8–17 %); nur bei Median-Rauheit 0,15–0,55, darunter poliert, darüber matt | `rough_var=` |
| `look.color:<Material>` | flache Farbe: die Helligkeit streut auf 25 und 100 mm um weniger als 4,5 % (Korpus 5,1–90 %) und der Farbton kaum (unter 0,02 Farbanteil); polierte, leuchtende und blanke Metalle nicht (der Korpus hat kein blankes Metall, und sRGB 180–255 aus `pbr.albedo` lässt keinen Raum) | `color_var=` |
| `look.edges:<Material>` | keine sichtbare Kantenabnutzung: 0,5–2 px neben konvexen Kanten weichen Grundfarbe und Rauheit nicht stärker von der Fläche ab als die Fläche selbst streut (unter 5 sRGB-Stufen und 0,04 Rauheit; abgenutzte Korpus-Materialien 9,8–45 Stufen); nur wenn das Preset `wear` oder `edge_dirt` will | `wear=` (der Abrieb folgt seit Texgen 5 den Kanten des Meshes, so weit `wear_width` in Metern reicht); `wear_width=` nur, wenn es schmaler ist als das gemessene Band (3 Texel) |
| `look.cavity:<Material>` | saubere Vertiefungen: Texel mit gebackener AO unter 0,7 sind weniger als 5 % dunkler oder heller (Staub hellt dunkle Materialien auf) und weniger als 0,03 rauer als offene in der Nähe (verschmutzte Korpus-Materialien 8 bis 108 %); nur wenn das Preset `dirt` oder `rust` will | `dirt=` |
| `look.sharp:<Material>` | messerscharfe Kanten: 70 % oder mehr der Formkanten (wie die `design:`-Zeile: konvex über 20°, mindestens 2 px lang; Kanten, die in einem anderen Teil stecken, zählen nicht) haben keine Rundung von 1 px: eine Fase unter 1 px, oder eine scharfe Kante (über 75°), deren Normal-Map 1–2 px daneben weniger als 6° kippt (Korpus 0–49 %) | `hardsurface width=` (midpoly), `radius=` (bevelbake), highlow: `bevelbake` mit `radius=` |

Alle fünf sind `warn`: Ein Befund hält `clean` auf, bis er behoben oder mit `vb.qa_waive(id, Grund)` als Absicht
markiert ist (eine neue Lackfläche, ein sauberes Neuteil). `finalize` blockiert nicht, `fix='safe'` ändert hier
nichts (keine Aktion: Presets und Bevel sind Gestaltung). Gemessen wird robust: die mittlere lokale Streuung ist der
Median über die Fläche, einzelne Kratzer oder ein Logo heben sie kaum.

`qa_view` zeigt die beurteilte Map mit dem Vergleichsbereich in Rot: das Band 0,5–2 px neben den Kanten,
die Vertiefungen, 2 px entlang der scharfen Kanten (auf der Normal-Map) oder den Umriss des Materials.

## Lightmap-UV (`uv2.lightmap`)

| Prüfung | Meldet | Stufe |
|---|---|---|
| `uv2.lightmap:<Mesh>` | Lightmap-Pixel, die zwei Inseln belegen (gerundet von 4 × 4 Teilproben) | error |
| `uv2.lightmap:<Mesh>` | Inselpaare näher als 2 Lightmap-Pixel (statisches Licht blutet über den Rand) | warn |
| `uv2.lightmap:<Mesh>` | Texeldichte einer Insel außerhalb 0,6–1,67 × Median | warn |

Ein Befund je Mesh, der schwerste. Nur für Assets mit `lightmap=`. Korrektur: `vb.merge('#<Asset>', force=True)`.

## LODs und Kollision (Etappe 5)

| Prüfung | Meldet | Stufe |
|---|---|---|
| `coll.missing:<Mesh>` | Export-Mesh ohne Kollision (weder `UCX_…` noch `vb.collision`) | warn |
| `lod.missing:<Mesh>` | Unreal ohne Nanite: Export-Mesh über 2000 Dreiecken ohne LODs (`vb.lod`) | warn |

Details: `docs/lod-kollision.md`.

## glTF Validator (wenn installiert)

Prüfung `gltf.valid:<Datei>` (Stufe `error`, `warn` oder `info`, wartet auf `plan`).

- Quelle: https://github.com/KhronosGroup/glTF-Validator (Apache-2.0). Fertige Programme liegen unter Releases
  (zuletzt 2.0.0-dev.3.10). VibeBlend lädt nichts herunter und liefert nichts mit.
- Gefunden über `VIBEBLEND_GLTF_VALIDATOR` (Pfad zur Programmdatei), sonst `gltf_validator` im `PATH`.
- Aufruf: `gltf_validator <Datei>.glb -o`. Ein Rückgabewert ungleich 0 heißt nur „mindestens ein Fehler“. VibeBlend
  liest immer das JSON.
- Geprüft wird jedes GLB, das der Godot-Export (`export/godot`) veröffentlicht hat. Unreal-FBX nicht: Der Validator
  kennt nur glTF.
- Fehler ergeben `error`, nur Warnungen `warn`. Infos und Hinweise zählen nicht. Der Text nennt die Anzahl und den
  ersten Code mit Ort. Der volle Bericht liegt unter `<Temp>/vibeblend/gltf_validator/<Datei>.report.json`.
- Ohne Validator gibt es keine Zeile und kein Warten. Eine falsch gesetzte Variable, ein Absturz, eine Antwort ohne
  JSON oder mehr als 60 s ergeben eine `info`-Zeile mit Grund. `vb.qa_waive` nimmt sie ab.
- Er läuft ohne Fenster mit niedriger Priorität. Das Ergebnis wird je Datei-Hash und Validator gemerkt: Ein zweites
  `vb.qa` startet ihn nicht neu.

## Mehrere Assets

`vb.finalize_all(targets=None, budget_s=None)` führt `vb.finalize` für mehrere Assets aus. Ohne `targets`: alle
registrierten Assets der Szene, die nicht in einem anderen stecken, nach Namen sortiert.

| Punkt | Verhalten |
|---|---|
| Budget | ein gemeinsames Budget (Standard 60 s); jedes Asset bekommt, was übrig ist |
| Wartender Job | das Asset gibt seine Job-Zeile, die übrigen laufen weiter; ein zweiter Aufruf setzt fort |
| Konflikt oder Fehler | wird die Zeile des Assets, die übrigen laufen weiter |
| Ausgabe | Kopfzeile (`k changed, u up to date, j waiting, s stopped`), eine Zeile je Asset, dann die Set-Befunde; höchstens 15 Zeilen und 1200 Zeichen, der Rest wird `+N more` |

Die Set-Prüfungen laufen am Ende, auch wenn sich nichts geändert hat. Es sind Hinweise, keine Sperren.

| Prüfung | Meldet | Stufe | Aktion |
|---|---|---|---|
| `set.texel:<Asset>` | Texeldichte außerhalb 0,6 bis 1,67 × Median aller Assets | warn | `texel` = Median aller |
| `set.scale:<Asset>` | größte Kante 20× oder 1/20 des Medians und innerhalb 10 % eines Einheitenfaktors (100, 2,54, 3,281, 39,37 oder Kehrwert) | warn | keine |
| `set.pivot:<Asset>` | Pivot-Modus eines Export-Meshes weicht vom häufigsten Modus im Set ab | warn | `pivots` = {Mesh: häufigster Modus} |
| `set.naming:<Name>` | zwei Assets mit demselben Export-Meshnamen im selben Export-Ordner (Materialnamen prüft die Prüfung nicht) | error | keine |
| `set.naming:prefix` | Präfix `SM_` nur bei einem Teil der Assets | warn | keine |
