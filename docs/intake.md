# KI-Meshes (GLB, OBJ, FBX)

`vb.intake` holt eine Datei aus einem Generator (TRELLIS, Meshy, Tripo …) als Spiel-Asset in die Pipeline. Es liest nur
die Datei. VibeBlend startet, lädt und ruft keinen Generator auf. Die Referenz für den Agenten steht in
`skills/blender/reference/intake.md`.

## Ablauf

```python
vb.intake('gen/helmet.glb', dims=(0.24, 0.3, 0.28), tool='trellis2', license='MIT')
vb.finalize('#helmet')
```

| Schritt | Was passiert |
|---|---|
| `vb.intake` | liest die Datei, setzt Maßstab, Lage und Pivot, legt das Asset `#helmet` an und gibt eine Zeile zurück |
| `clean` | säubert eine Kopie, der Import bleibt unverändert |
| `highpoly` | Methode `intake`: das gesäuberte Mesh ist die Quelle für Normal und AO |
| `lowpoly` | reduziert das gesäuberte Mesh auf das gröbste Netz innerhalb von `max_px` Pixeln Abweichung (wie bei `source`). Über dem Dreiecksbudget warnt `low_budget`: `vb.lowpoly('#helmet', reduce=<Dreiecke>)` oder größeres `max_px=` |
| `freeze`, `unwrap` | wie bei jedem Asset |
| `bake` | Normal und AO vom gesäuberten Mesh, Farbe, Rauheit und Metall vom Import |
| danach | `texture`, `merge`, `lod`, `collision`, `export_game` wie sonst |

`vb.intake` stellt für das Asset ein: Workflow `highlow`, `highpoly` mit Methode `intake`, Bake-Maps `basecolor`,
`roughness`, `metallic`, `normal`, `ao` und `delight='auto'`. Eine eigene Map-Liste und ein eigenes `delight` bleiben bei einem erneuten `vb.intake` stehen.
Dieselbe Datei noch einmal normiert an Ort und Stelle neu. Größe (`dims`, `height_m`), `up`, `front` und `kind`, die der
Aufruf weglässt, behalten die Werte des Eintrags: `vb.intake(datei, tool=..., license=...)` ergänzt nur die Herkunft.
Ein übergebener Wert ersetzt den alten, `dims='file'` holt die Dateigröße zurück. Eine andere Datei unter demselben
Namen lehnt `vb.intake` ab (`name=` angeben). `hardsurface` läuft auch bei KI-Assets (glatte Schattierung auf dem
Import); seine Winkeländerungen machen `clean`, `highpoly`, `lowpoly` und `freeze` veraltet, das ist unschädlich.

## Farbe der KI-Datei behalten

`texture` mit `materials={'Helmet': {'preset': 'plastic', 'texture': 'projected'}}` nimmt die zurückprojizierte, vom Licht
befreite Farbe als Basisschicht: ohne Kachelung und ohne prozedurale Variation. Rauheit und Metall kommen aus der Datei,
wenn sie diese Karten trug. Sonst füllt das Preset sie, denn Presets ergänzen nur fehlende Karten. Abnutzung, Schmutz und
Kratzer liegen wie sonst obenauf; die Transparenz kommt vom Preset. Ohne fertigen Farb-Bake lehnt `texture` `'projected'` ab. Der Schlüssel ist der Teilname; `'*'` gibt es nicht.

## Maßstab und Lage

Alle Transformationen stecken danach im Mesh, das Objekt liegt auf Identität.

| Thema | Regel |
|---|---|
| Größe | `height_m=` (Höhe in Z nach der Drehung) oder `dims=`: eine Zahl ist die längste Seite, drei Zahlen sind x, y, z nach `up`/`front`. Ohne Angabe gilt die Größe aus der Datei. |
| Einheitswürfel | Längste Seite 1 m oder 2 m, zentriert im Ursprung: gilt als Einheitswürfel (TRELLIS). Ohne `dims=` oder `height_m=` meldet `intake.scale` das. |
| Größentabelle | Nur bei einem Einheitswürfel oder einer unmöglichen Größe (unter 2 cm, über 5 m): passt der Name zu einer Zeile der Größentabelle (`chair`, `bottle` …, Maße aus `real-props.md`), skaliert `vb.intake` darauf und meldet es als Warnung zum Bestätigen. Weicht eine plausible Dateigröße weit von der Zeile ab, meldet `intake.scale` es auch. |
| Oben | `up='auto'` behält +Z der Datei. Nur liegende Objekte stellen sich um 90° auf. Nie dreht `auto` um 180°: ein Objekt auf dem Kopf braucht `up='-Z'` (oder die Achse, die oben sein soll). |
| Vorne | `front='auto'` dreht nie von selbst; Vorne ist -Y nur mit `front=`. Zeigt eine Spiegelebene eine andere Vorderseite, steht ein Hinweis (`intake.orient`, Info). |
| Pivot | Mitte der Unterseite. Ausreißer außerhalb der 0,1-%-Quantile zählen nicht. |
| `kind` | `'hardsurface'` (Standard) oder `'organic'`. Organisch bleibt rundum glatt, hart gebaut bekommt zusätzlich harte Kanten nach Winkel. |
| Mehrere Objekte | werden zu einem Teil zusammengeführt (Elterntransformation und Spiegelung eingerechnet). |
| Material | glTF ohne Metall-Rauheit-Daten kommt mit Metall 1 und Rauheit 1 herein. `vb.intake` setzt das auf 0 und 0,5 zurück und sagt es. Vertexfarben bleiben. Nicht übernommene Ebenen (zweite UV, Shape Keys …) stehen in der Zeile. |

## Säubern

`vb.clean` läuft in `vb.finalize` von selbst. Die Stufen in dieser Reihenfolge:

| Stufe | Parameter | Was sie tut |
|---|---|---|
| Verschweißen | – | gleiche Punkte (1e-5 der Diagonale) werden eins, Dreieckssuppe wird zum Netz, Quetschpunkte werden getrennt |
| Fragmente | `fragments=0.001` | Stücke unter diesem Anteil der Fläche, weiter als 0,2 % der Diagonale vom Rest entfernt, werden gelöscht. Ein Stück, das einen Körper berührt (Unterlegscheibe auf der Schraube), bleibt. `0` lässt alles stehen. |
| Deckel | `max_tris=400000` | oberhalb wird das Arbeits-Mesh vor den Strahlstufen reduziert; der Fehler steht im Bericht |
| Löcher | `holes_mm=None` | schließt Randschleifen, deren eigene Box-Diagonale höchstens 8 % der Objektdiagonale misst. Eine Zahl ist diese Grenze in mm, `0` schließt nichts. |
| Verdeckte Flächen | `internal=True` | löscht Flächen, die kein Strahl von außen erreicht (Strahlen gegen einen BVH). `False` lässt sie stehen und meldet sie. |
| Normalen | – | alle Flächen zeigen nach außen |
| Mannigfaltig | `remesh='auto'` | Voxel-Remesh nur, wenn Kanten mit mehr als zwei Flächen übrig sind. `True` erzwingt, `False` nie. |

Offene Ränder sind in Spielen erlaubt (einseitiger Schirm, Glas). Bleiben welche, meldet `intake.holes` nur eine Info.

## Rückprojektion und Entbeleuchtung

Die Textur eines Generators hat Licht und Schatten schon eingebacken: dunkel in Mulden, hell auf Kanten. Im Spiel
kommt das Licht noch einmal dazu.

| Thema | Verhalten |
|---|---|
| Farbe | Basisfarbe, Rauheit und Metall werden vom unveränderten Import auf das Low-Mesh gebacken. Normal und AO kommen vom gesäuberten Mesh. |
| Käfig | automatisch, bei 99,5 % der Abstände (`CAGE_Q`), damit einzelne Spitzen ihn nicht aufblasen. Gemessen am gesäuberten Mesh. |
| `delight='auto'` | Standard bei KI-Assets. Entfernt das Licht nur, wenn die Messung es zeigt: Korrelation `r` ≥ 0,5 und Steigung `k` ≥ 0,1 zwischen Helligkeit und AO. |
| `delight=0.5` | Zahl von 0 bis 1: feste Stärke. Auch sie entfernt nichts, wenn die Steigung `k` unter 0,1 liegt. |
| `delight=None` | lässt das Licht in der Farbe. `intake.light` warnt trotzdem, wenn die Farbe der AO folgt (Abschalten über `expect` im Korpus oder `vb.qa_waive`). |
| Rechnung | Helligkeit ≈ Albedo × AO^k. Die Farbe wird durch AO^k geteilt: `k` höchstens 1,5, Verstärkung höchstens 4, Texel mit AO unter 0,05 bleiben. |
| Material mit eigener Farbe | Die Messung gilt je Farbton. Ein dunkles Holz in einer Mulde zählt nicht als Licht. |
| Vorher-Bild | Wurde Licht entfernt, bleibt die Farbe davor im Bake-Eintrag unter `lit:<Bild>`. Sie zählt weder in `qa_view` noch im Bake-Vergleich. |

## Prüfungen

`vb.qa` zeigt sie nur für KI-Assets. Andere Assets führen sie weder aus noch warten sie darauf.

| Prüfung | Stufe | Meldet | Behebung |
|---|---|---|---|
| `intake.scale` | Warnung | Größe nur aus Datei oder Tabelle, Einheitswürfel, Maße passen nicht zu den Verhältnissen | `vb.intake(..., dims=(x, y, z))` |
| `intake.orient` | Info | eine andere Oben-Achse steht fast gleich gut, oder eine Spiegelebene nennt eine Vorderseite | `up=`, `front=` |
| `intake.source` | Info | Werkzeug oder Lizenz fehlt, oder eine Lizenzangabe (nicht MIT) | `tool=`, `license=` |
| `intake.fragments` | Warnung | Stücke blieben stehen, oder mehr als 0,5 % der Fläche wurden als Fragment gelöscht | `clean fragments=` |
| `intake.internal` | Warnung | verdeckte Flächen blieben, oder mehr als 40 % der Fläche gelten als verdeckt (dünne Schalen?) | `clean internal=` |
| `intake.holes` | Info | offene Ränder blieben (Anzahl, längster Rand in mm) | `clean holes_mm=` |
| `intake.manifold` | Fehler | nach dem Säubern bleiben nicht-mannigfaltige Kanten | `clean remesh=True` |
| `intake.light` | Info oder Warnung | Licht wurde entfernt (Info), oder die Farbe folgt der AO und nichts wurde entfernt (Warnung) | `bake delight='auto'` |
| `intake.texel` | Info | die Quelltextur gibt unter der Hälfte der Ziel-Texeldichte | `vb.texture(..., materials=...)` |

Die Schwellen sind Startwerte (`orient.py`, `clean.py`, `intakechecks.py`, `delight.py`). Der CC0-Korpus
(`tests/corpus/manifest.json`) misst die Fehlalarme. `KEEP_MARGIN`, `FRAG_GAP`, `HOLE_AUTO` und `LIGHT_R` kalibriert der
Lauf mit eigenen Dateien (`docs/auf-dem-pc.md`).

## Herkunft und Lizenzen

`tool=` und `license=` stehen im Eintrag des Assets (`vb_intake`). Im Export steht bei KI-Assets `provenance` in `manifest.json`: Dateiname, SHA-256, Werkzeug, Lizenz (der Schlüssel `source` bleibt der Pfad der .blend). Die
Tabelle ist keine Rechtsberatung. Vor jeder Veröffentlichung gelten die Bedingungen des Anbieters zum Zeitpunkt der
Erzeugung.

| Werkzeug | Ausgaben | Hinweis |
|---|---|---|
| TRELLIS | MIT | Modelle und Code |
| TRELLIS.2 | MIT | nvdiffrast-Teile (nvdiffrec) haben eine eigene Lizenz |
| Meshy | Free: CC BY 4.0, bezahlt: Nutzer | Namensnennung |
| Tripo, Rodin | Free-Stufe unklar | vor Veröffentlichung prüfen |
| Hunyuan3D 2.x | gilt nicht in EU, UK, Südkorea | nicht nutzen |
| Pixal3D | nicht geprüft | – |

Quellen: die Lizenzseiten der Anbieter (Stand Dezember 2026). Vor einer Veröffentlichung selbst prüfen.

## Grenzen

- Keine Generator-Anbindung: Dateien kommen von Hand in einen Ordner.
- `clean` behält keine Materialplätze (der Voxel-Remesh verliert die Indizes). Presets gelten je Teil. Eine Datei mit
  mehreren Materialien muss von Hand in Teile getrennt werden.
- Die nie gesehene Rückseite wird nicht gespiegelt oder erfunden. Was der Generator dort malt, bleibt.
- Scharfe Kanten und saubere Quads (Retopologie) kommen erst in 16.4. Das Low-Mesh ist eine Reduktion, keine
  gezeichnete Topologie.
- Die Entbeleuchtung ist eine Messung, kein Wissen über die Quelle. Echte dunkle Farbe in Mulden kann sie nur durch
  die Farbton-Trennung schonen.
