# Geometrie (Etappe 2)

Wie VibeBlend aus einem Prop ein spielfertiges Mesh macht: Profil, Wege je Teil, Paarung von High und Low, die
Schritte bis `unwrap`, die Prüfungen ohne Render und der Schutz von Handarbeit. Entwurf:
`docs/entwurf.md`.

## Profil

Das Profil beschreibt den Entwurfsfall: aus welcher Nähe man das Asset sieht und auf welcher Plattform.

```python
vb.asset('#Crate', camera='first_person', platform='pc_high', importance='standard')  # no-test
vb.game_profile()   # die aufgelöste Fassung
```

| Kamera | Annahme | px/m |
|---|---|---|
| `first_person` | 1080 px, 58,7° vertikal, 0,938 m | 1024 |
| `third_person` | 1080 px, 50°, 2,26 m | 512 |
| `topdown` | 1080 px, 45°, 6 m | 217 |
| `ortho_2_5d` | 1080 px, 6 m Bildhöhe | 180 |

Eigene Werte: `image_px`, `fov_v_deg`, `distance_m`, `view_height_m`, oder `camera_object='Cam'` (orthografisch: Bildhöhe aus `ortho_scale` und Seitenverhältnis).

| Plattform | max. Textur | Silhouettenfehler | Dreiecke hero / standard / background |
|---|---|---|---|
| `pc_high` | 4096 | 0,5 px | 60 000 / 20 000 / 4 000 |
| `console` | 4096 | 0,5 px | 40 000 / 12 000 / 3 000 |
| `mobile` | 2048 | 1,0 px | 8 000 / 3 000 / 800 |

`importance` (hero 2,0, standard 1,0, background 0,5) multipliziert die Texeldichte.

Daraus folgen:
- **Zieldichte** = px/m × Wichtigkeit, sofern `texel` nicht als Zahl gesetzt ist.
- **Bevel-Segmente**: so viele, dass die Sehnenhöhe unter dem Silhouettenfehler bleibt.
- **Texturgröße**: die kleinste Zweierpotenz (quadratisch oder 2:1), gedeckelt auf das Plattform-Maximum.
- **Dreiecks-Empfehlung**: wird nie erzwungen.

Unbekannte Namen werden mit Vorschlag gemeldet (`unknown camera 'firstperson' (did you mean: first_person)`), ebenso Werte ≤ 0.

## Wege je Teil

`workflow=` für alle Teile, `part_workflows={'Lid': 'bevelbake'}` je Teil:

- **`midpoly`** (Standard): Der Bevel ist echte Geometrie. Seine Breite ist die größere von 4 px an der Entwurfskamera
  und 1,5 % der mittleren Kante des Teils, höchstens 30 % der dünnsten Kante, 1 bis 25 mm (Kiste 1,0 × 0,6 × 0,5 m:
  9 mm; Leiste 0,9 × 0,04 × 0,08 m an der First-Person-Kamera: 3,9 mm). Höchstens 30 % auch der kürzesten scharfen
  Kante zwischen zwei Ecken: Ist eine 6 mm dünne Platte mit einem dickeren Hebel zu einem Teil verbunden, misst die
  Bounding Box 12 mm, die Fasen beider Plattenseiten träfen sich aber schon ab 3 mm und hinterließen Dreiecke ohne
  Fläche (`topo.degenerate`). Zylinderränder haben keine Ecken und zählen nicht. Die Segmente kommen aus dem Profil.
  Dazu kommen Weighted Normals mit Face Strength: Der Bevel markiert die Originalflächen als stark, seine Streifen als
  mittel und die Eckflicken als schwach, und jeder Vertex nimmt seine Normale nur von seinen stärksten Flächen. Es gibt
  keine harten Kanten: Ebene Flächen bleiben exakt eben, wie breit die Fase auch ist, nur die Fase schattiert rund.
  Nach Fläche allein kippte die 3,9-mm-Fase die Seiten der Leiste um bis zu 1,9°.
- **`bevelbake`**: Glättung nach Winkel. Die Rundung kommt in Etappe 3 aus einer gebackenen Normal-Map (`hardsurface` merkt sich den Radius).
- **`highlow`**: Glättung nach Winkel am Low. Das High ist die Bake-Quelle.

## Paarung (highlow)

- Namen: `Bracket_high` ist das High von `Bracket`. Weitere `Bracket_high_<x>` sind Floater, `Bracket_cage` ist der Käfig. `Bracket_low` als Teilname ist das verfasste Low.
- Explizit: `vb.asset('#Crate', pairs={'Bracket': {'high': 'Detail', 'floaters': ['Bolt'], 'cage': 'C'}})`.
- `plan` meldet verwaiste Highs mit Vorschlag sowie Highs an midpoly-Teilen (ignoriert).

## Verschachtelte Assets

Eine Unter-Collection (oder ein Kind-Wurzelobjekt) mit eigener Konfiguration ist ein eigenes Asset und gehört nicht
zum Eltern-Asset. Soll es doch dazugehören, etwa ein Schrauben-Set im Regal, nimmt das Eltern-Asset es als Eingabe:

```python
vb.asset('#Shelf', inputs=['#Bolts'])  # no-test
```

Die Objekte von `Bolts` sind dann Teile von `Shelf`. Beide Assets teilen sie, ohne dass ein Konflikt gemeldet wird.
Ein Name, der kein verschachteltes Asset ist, wird mit Vorschlag abgelehnt:
`inputs: 'Bolt' is no asset nested in Shelf (did you mean: Bolts)`.

## Export-Meshes (`merge`)

Welche Teile zu einem Export-Mesh werden:

| `merge=` | Export-Meshes |
|---|---|
| `'all'` (Standard) | eines: `SM_<Asset>` |
| `'none'` | eines je Teil: `SM_<Teil>` |
| `'material'` | eines je Material: `SM_<Asset>_<Material>`. Es zählt das Slot-Material mit den meisten Flächen des Teils, Teile ohne Material kommen in `SM_<Asset>`. |
| `'collection'` | eines je Unter-Collection des Assets: `SM_<Asset>_<Collection>` (ein vorangestelltes `<Asset>_` fällt weg); Teile direkt in der Asset-Collection kommen in `SM_<Asset>` |
| `{'SM_Crate_Lid': ['Lid'], ...}` | wie angegeben; übrige Teile in `SM_<Asset>` |

- Ein Export-Mesh enthält nur Teile einer starren Baugruppe. Bei `'material'` und `'collection'` teilt VibeBlend einen
  Schlüssel, der über mehrere Gruppen reicht, selbst auf: `SM_Crate_Wood_body`, `SM_Crate_Wood_lid`. Bei `'all'` und
  expliziten Gruppen meldet `plan` den Konflikt.
- Namen werden auf Buchstaben, Ziffern und `_` reduziert (`Steel.001` → `SM_Crate_Steel_001`). `vb.asset` nennt
  bei `'material'` und `'collection'` die entstehenden Namen, denn `pivots`, `texsets`, `UCX_<Mesh>` und
  `<Mesh>_LOD1` beziehen sich auf sie: `asset Crate: 3 parts, 2 groups, merge 3 meshes (SM_Crate_Steel,
  SM_Crate_Wood_body, SM_Crate_Wood_lid)`.
- Ein anderes Slot-Material oder eine verschobene Unter-Collection macht `plan` und die folgenden Schritte `stale`.
- `lightmap=` (Asset-Schlüssel oder Parameter von `merge`): `False` (Standard), `True` oder eine Zweierpotenz 16–1024.
  Jedes Export-Mesh bekommt dann eine zweite UV-Ebene `UVLightmap` ohne Überlappung (Inseln aus `UVMap`, nach 3D-Fläche
  angeglichen, 2 Lightmap-Pixel Rand; gespiegelte und gestapelte Inseln getrennt). LODs tragen sie mit. Bei `True`
  gilt die größte Kante des Meshes:

  | größte Kante | Auflösung |
  |---|---|
  | bis 1 m | 64 px |
  | bis 4 m | 128 px |
  | darüber | 256 px |

  Der Export schreibt `uvs` = 2 und `lightmap` ins Manifest, die Engines setzen UV2 und Auflösung
  (`docs/engines.md`, Abschnitt „Lightmap“). Prüfung: `uv2.lightmap` (`docs/qa.md`).
- `pivots` und `texsets` mit einem Mesh, das es nicht gibt, meldet `plan` als Fehler mit Vorschlag:
  `pivots: no export mesh 'SM_Crate_Lid' (did you mean: SM_Crate_Wood_lid, SM_Crate_Steel, SM_Crate_Wood_body)`.

## Schritte

| Schritt | Zeile (Beispiel) |
|---|---|
| `plan` | `plan Crate: 3 parts (1 bevelbake, 1 highlow, 1 midpoly), 2 groups, 2 meshes, 1 texset, target 1024 px/m, res auto` (Zieldichte und Auflösung; erreicht meldet `unwrap`) |
| `pivot` | `pivot Crate: SM_Crate_Body origin, SM_Crate_Lid Hinge` (`pivots={mesh: 'origin'\|'base'\|'center'\|Empty}`) |
| `hardsurface` | `hardsurface Crate: 3 parts, bevel 6mm x2, 1 bevelbake r 2mm, 1 highlow smooth, +96 tris` |
| `highpoly` | `highpoly Crate: 1 part subd L2, 1.7k tris` (`method='remesh'` warnt mit gemessener Rundung) |
| `lowpoly` | `lowpoly Crate: 1 part from source, 12 tris` (Warnung über dem Budget); reduziert: `lowpoly Rock: 1 reduced from high (Rock 20.5k->2.9k 0.44px), 2.9k tris` |
| `freeze` | `freeze Crate: 3 bake meshes, 132 tris` |
| `unwrap` | `unwrap Crate: 18 islands, 971 px/m (target 1024), UV use 49%, 4096x2048, margin 32px` (`res='auto'`) |

Zu `highpoly`:
- Verfasste Highs werden nur registriert und geprüft. Eine Warnung kommt, wenn ein High weiter als 5 % der Diagonale vom Teil liegt.
- Automatische Highs sind die Quelle ohne VibeBlend-Modifier: Stützkanten-Bevel plus Subdivision. Sie liegen versteckt in `VB_Generated`. N-Gons warnen.
- Rundungsverlust wird gemessen (Spezifikation §9): der größte Abstand eines Quell-Vertex zum High, in mm und in px
  an der Designkamera (im Ledger als `deviation`). `remesh` meldet ihn immer:
  `Lid: remesh rounds edges by up to 3.1mm (voxel 1mm, 2.4px at the design camera)`. `subd` warnt erst ab der
  doppelten Stützfasen-Breite. Dann haben Kanten flacher als `angle` keine Stützkanten bekommen und zerlaufen:
  `Lid: the subd high is up to 21mm off the source (support bevel 2mm, …): edges flatter than angle=179 get no
  support and melt`.
- `method='source'`: Die Quelle selbst ist das High (eine Skulptur oder ein Scan). `vb.lowpoly` reduziert sie dann.
  `method` geht auch je Teil: `method={'Rock': 'source'}`, die übrigen Teile bekommen `subd`.

Zu `lowpoly`:
- Standard: Low ist die Quelle mit ihren Hardsurface-Modifiern, oder ein verfasstes `<Teil>_low`.
- Reduktion aus dem High (`reduce=True`, je Teil `reduce={'Rock': True}` oder eine Dreieckszahl, bei
  `method='source'` immer): `<Teil>_reduced` ist das High, per Kollaps reduziert (offene Ränder bleiben), glatt mit
  harten Kanten ab 30°. Ohne Zahl ist es die gröbste Stufe, deren Abstand zum High in beide Richtungen höchstens
  `max_px` Pixel an der Designkamera beträgt (Standard: der Silhouettenfehler der Plattform, 0,5 px auf `pc_high`). `freeze` nimmt dann diesen Low statt der Quelle. Einzelheiten:
  `docs/bake.md`.

Zu `plan`:
- Namen werden so verglichen, wie die Engine sie bereinigt (Groß- und Kleinschreibung zählen nicht, andere Zeichen als
  Buchstaben, Ziffern, `_` und `-` werden `_`). Zwei Export-Meshes, Texture-Sets oder Sockets eines Meshes mit
  demselben bereinigten Namen sind ein Fehler. Einzelheiten: `docs/engines.md`.

Zu `freeze`:
- Instanzen gehören zur Form, die das Viewport zeigt (Spezifikation §8). Ein ausgewertetes Mesh enthält sie nicht.
  - Geometry-Nodes-Instanzen (etwa Schrauben per „Instance on Points“): `freeze` und `highpoly` hängen an ihre
    temporäre Kopie einen Modifier `VB_Realize` (Realize Instances). Der Bake-Worker macht das Gleiche an seiner
    Kopie verfasster Highs.
  - Collection-Instanzen: Ein Empty, das eine Collection instanziert, gehört zum nächsten Teil darüber in der
    Eltern-Kette. Die temporäre Kopie bekommt die Collection an genau der Stelle, die das Viewport zeigt (volle
    Matrix, also auch mit Scherung bei ungleich skaliertem Teil und gedrehtem Empty).
  - Ein instanzierendes Empty ohne Teil darüber meldet `plan` als Warnung
    `Loose instances collection 'BoltLib' below no part: not baked or exported`. Der Fix hängt es an das nächste
    Teil und behält seine Weltlage.
  - Die Quelle in der Datei bleibt unverändert. Die Dreieckszahlen von `hardsurface` und `lowpoly` zählen die
    Instanzen mit.
- Objekte, die ein Modifier oder Node liest (Boolean-Schneider, „Object Info“, „Collection Info“), gehen mit Form,
  eigenem Modifier-Stapel und Lage relativ zum Teil in den Eingabe-Hash ein. Eine geänderte Schraube oder ein
  verschobener Schneider macht den Schritt veraltet.

Zu `unwrap`:
- Nähte: vorhandene Nähte, harte Kanten und Kanten über `angle` (60°), dazu Box-Charts je Hauptachse der Normale.
  Rohre (eine glatte Region mit genau zwei Randschleifen, deren Fläche mindestens das Quadrat des Umfangs ist: Seile,
  Drähte, Rohre, Griffe) bekommen stattdessen je Stück eine Längsnaht auf der Unterseite und werden erst nach 180°
  Biegung geteilt. Ein Seil wird so ein langer Streifen statt vier schmaler Streifen je Box-Chart.
- Midpoly-Teile werden winkelbasiert (ABF) abgewickelt, in jeder Blender-Version. Ein Box-Chart enthält die
  Eckflicken seiner Fasen. Dort ist die Fläche doppelt gekrümmt und kann nicht verzerrungsfrei flach liegen. Der
  winkelbasierte Abwickler lässt den Fehler an den Ecken. Blenders Minimum Stretch (ab 4.3, bis Version 3 von `unwrap`
  für alle Teile) verteilte ihn über die langen, schmalen Dreiecke der Fasenstreifen und ebenen Flächen, die dort
  enden: An der Kiste mit 9-mm-Fasen waren die Streifen im Median 4:1 verzerrt und die 42 mm hohen Seiten des Deckels
  3:2. Winkelbasiert sind es 1,04:1 und höchstens 1,05:1. `bevelbake`- und `highlow`-Teile haben keine Fasen im
  Bake-Mesh und behalten Minimum Stretch (Blender 4.2: winkelbasiert). Winkelbasiert verloren an den Seilen der
  Referenz harte Kanten ihre UV-Naht (`uv.hard_seam`), und eine Insel wich auf 15 % ihrer Fläche vom High ab
  (`bake.compare`, ein Fehler).
- Charts, die schmaler als zwei Ränder sind (Stufen, Zapfen, Wände von Vertiefungen), hängen über eine gerade
  Knickkante an ihrem Nachbarn und falten verzerrungsfrei mit ab. Shading-harte Kanten bleiben Nähte. Jede Insel
  kostet ringsum einen Rand: Am Nachbau der Referenz sinkt die Zahl der Inseln so von 338 auf 151.
- Packen: zuerst Blenders AABB-Packer, danach ein eigener Rechteck-Packer (`game/uvpack.py`). Er dreht jede Insel in
  ihr flächenkleinstes Rechteck, setzt die Inseln per MaxRects und sucht den größten gemeinsamen Maßstab. Behalten
  wird das Layout mit mehr UV-Fläche. Am Nachbau: 74 % UV-Nutzung statt 55 %, bei Props aus wenigen großen
  Brettern und vielen Kleinteilen lässt Blenders Packer ein Viertel der Textur leer. Das gilt für quadratische
  Maps; bei anderem Seitenverhältnis bleibt es beim AABB-Packer ohne Drehung.
- `res='auto'` wählt die Größe nach Fläche und Zieldichte. Bis 90 % des Ziels gilt die Dichte als erreicht, darunter wird einmal größer gepackt. Am Plattform-Maximum kommt eine Warnung mit den Auswegen: `lower texel, more texsets, udim=True (unreal) or tiling materials`.
- `res=[w, h]` packt mit isotropen Texeln: V wird gestreckt, ohne Rotation.
- `udim=True` (nur Unreal) verteilt ganze Teile auf Kacheln gleicher Dichte. `bake` backt je Kachel und liest die Auflösung aus `unwrap`; Maps, Wege, Käfig und Spielmaterial: `docs/bake.md`.

## Status und Abfragen

- `vb.status('#Crate')` (gleich `inspect pipeline:Crate`) gibt eine Zeile je Schritt aus. Ist ein Schritt nicht
  `done`, steht der Grund dabei:
  - `unwrap stale (params changed: res)` für einen vom Nutzer gesetzten Parameter.
  - `profile changed: …` für das Dateiprofil (`vb.game_profile`).
  - `defaults changed: margin_px` für eine Vorgabe, die sich mit einem Update geändert hat.
  - `step updated v1->v2` für eine neue Schrittversion.
  - `freeze changed` für einen vorgelagerten Schritt mit neuen Ergebnissen.
  - sonst `inputs changed (geometry, …)`.
  - `untracked input: image 'Gone': …/gone.png not found`, solange der Schritt eine Eingabe nicht lesen kann (eine
    fehlende Bilddatei). Der Schritt bleibt `stale`, auch nach einem Lauf (`unchanged | untracked input: …`), und
    die folgenden Schritte warten auf ihn (Spezifikation §13). Ist die Datei wieder da, läuft er neu.
  - `freeze edited (Body_bake by hand)` oder `(… by AI code)` nennt das geänderte Ergebnis und wer es geändert hat.
    Hat VibeBlend die Änderung in dieser Sitzung nicht gesehen (vor dem Laden, in einer anderen Blender-Instanz),
    gilt sie als menschlich: `(Body_bake by hand (origin unknown))`.
    Fehlt der Ledger-Ordner (`<datei>.vibeblend/`), schützen die Herkunftsstempel in der Datei weiter:
    `freeze edited (Body_bake by hand, no ledger record)`.

  Läufe aus älteren Versionen nennen nur Parameter, Profil und Vorgaben. Die übrigen Gründe kommen ab dem nächsten
  Lauf des Schritts.
- `inspect pipeline:Crate/bake` (auch ein einzelner Schlüssel wie `pipeline:Crate/bake/ao/body`) zeigt je Schlüssel:
  - den Zustand mit Grund, die Laufzeit und die Zusammenfassung,
  - die Parameter des letzten Laufs (die nimmt eine Wiederholung),
  - die Ausgaben.
- `inspect qa:Crate` listet alle offenen Befunde des letzten `vb.qa`, die schwersten zuerst, jeweils mit Korrektur.
  Folgeläufe von `vb.qa` zeigen dagegen nur die neuen Befunde. Dazu kommen die akzeptierten Befunde mit ihrem Grund.
  Sind seitdem Schritte gelaufen, sagt die Kopfzeile das.
- Unbekannte Parameter und Konfigurationsschlüssel werden abgelehnt statt still gespeichert:
  - bei Schritten: `unwrap Crate: unknown param 'texle' (did you mean: texel); params: …`;
  - bei `vb.asset` und `vb.game_profile`: `unknown key 'texle' (did you mean: texel, texsets) not set`.

  Bekannt sind die Profilschlüssel, die Strukturschlüssel (`rigid_groups`, `merge`, `pivots` …) und die Parameter
  aller Schritte. `vb.help('unwrap')` listet die Parameter mit ihren Vorgaben aus dem Schrittregister.
- Ein akzeptierter Befund (`vb.qa_waive`) zählt im nächsten `vb.qa` nicht mehr als `fixed`.

## Prüfungen ohne Render

`vb.qa('#Crate')` antwortet bei sauberem Stand mit einer Zeile (`qa Crate: clean (32 checks)`, nach dem Bake). Sonst kommen höchstens 12 Zeilen `<id>: <text> -> <fix>`. Folgeläufe melden `new / fixed / left`. Prüfungen, deren Schritt noch nicht lief, warten (`; 8 wait for unwrap`). `vb.qa_waive('topo.loose:Body_bake', 'Absicht')` nimmt einen Befund heraus.

| ID | Prüft |
|---|---|
| `topo.nonmanifold`, `topo.degenerate`, `topo.loose` | Topologie der Bake-Meshes |
| `xform.pivot` | Pivot weiter als die halbe Diagonale außerhalb der Mesh-Box |
| `shade.flat` | midpoly: Schattierungsverläufe auf ebenen Flächen (> 20 %) |
| `shade.faceted` | ≥ 4 geteilte Kanten mit Knick unter dem Glättungswinkel (facettierte Rundung) |
| `sil.facets`, `sil.tiny` | sichtbare Facetten an runden Kanten (`about Nx segments`); Bevel unter 1 px |
| `budget.tris` | über der Dreiecks-Empfehlung |
| `name.parts`, `coll.missing`, `size.plausible` | `.001`/Leerzeichen; Export-Mesh ohne `UCX_`; < 2 cm oder > 50 m |
| `uv.overlap` | Überlappung auf 1024 px je Kachel; exakt gestapelte Spiegelkopien bleiben still |
| `uv.outside`, `uv.margin`, `uv.use` | außerhalb 0–1 bzw. über Kachelgrenzen; Abstand < 0,9 × Rand; Füllung < 45 % |
| `uv.density` | erreicht < 85 % des Ziels; Inseln außerhalb 0,75–1,33 × Median |
| `uv.hard_seam` | bevelbake/highlow: harte Kante ohne UV-Naht |

## Schutz von Handarbeit

- Ein von Hand geändertes Ergebnis meldet `edited` und wird nicht überschrieben. `force=['Body_bake']` ersetzt es, `force=True` ersetzt nur Änderungen durch KI-Code. Andere Schritte tauschen ein Objekt nicht aus, wenn dessen Stempel von Hand geänderte Facetten zeigen. Ein Beispiel: neue Bake-Meshes aus `freeze` würden von Hand verschobene Inseln verwerfen. Die Meldung nennt dann die Wege: `conflict: Body_bake has hand-edited uv (unwrap); uv='transfer' carries them over, adopt('Body_bake') keeps the mesh, force=['Body_bake'] replaces it`.
- `vb.adopt('Body_bake')` erklärt das Objekt für alle erzeugenden Schritte als verfasst. Sie behalten es: `freeze` und `highpoly` platzieren es nur neu, `unwrap` pinnt seine Inseln und packt den Rest darum. Der Status ist `locked`, solange die Eingaben gleich bleiben, danach `frozen` mit dem Hinweis `force=['Body_bake'] regenerates`.
  - `adopt` gilt nur für Ergebnisse von `highpoly`, `lowpoly`, `freeze` und `unwrap`. Die Export-Meshes aus `merge` entstehen immer neu aus ihren Eingaben, `adopt` lehnt sie mit dieser Begründung ab.
  - Ein Objekt, das ein Schritt adoptiert hat, tauscht kein anderer Schritt still aus: `conflict: Body_bake is adopted by unwrap (authored by hand); uv='transfer' carries its UVs over, force=['Body_bake'] replaces it`. Ersetzt ein Schritt es mit `force`, endet die Adoption auch in den anderen Schritten. `unwrap` wickelt das neue Mesh dann wieder ab.
  - Liegen adoptierte UVs außerhalb der Kachel, veröffentlicht `unwrap` das Layout nicht: `Body_bake has UVs outside the 0-1 tile; move them back or force=['Body_bake'] re-unwraps it`.
- `vb.freeze('#Crate', uv='transfer')` überträgt die UVs der alten Bake-Meshes über die Oberfläche auf die neuen.
  - Flächen ohne eindeutige Entsprechung stoppen sicher: `conflict: uv transfer Body_bake: 14 faces without a unique match (moved > 6.3 mm)`. Ursachen sind ein Abstand über der Toleranz, gedrehte Normalen oder Flächen über Nähte.
  - Bei Meshes ohne Hand-UVs erzeugt `unwrap` stattdessen neue UVs.
  - `unwrap` behandelt übertragene Meshes wie adoptierte.
  - Jede Fläche nimmt die Insel, auf der ihre Ecken landen (bei mehreren die unter ihrer Mitte). Die UV einer Ecke
    kommt einmal je Vertex und Insel aus dem nächsten Dreieck dieser Insel. Alle Flächen um einen Vertex, die dieselbe
    Insel nehmen, bekommen also dieselbe UV, und die Inseln bleiben ganz. Vorher zerfiel ein Layout beim Wechsel auf
    schmalere Fasen in einzelne, sich überlappende Dreiecke (`uv.overlap`).
- `vb.rollback('#Crate', to='unwrap')` stellt Meshes und UVs gemeinsam wieder her.
- Ein von Hand geändertes Ergebnis eines dieser drei Schritte nennt auch `adopt` als Weg: `edited by hand: Body_bake (protected); adopt('Body_bake') keeps it, force=['Body_bake'] replaces it`.

## Später umgesetzt

Was hier zuerst offen war, ist inzwischen da:
- Bevel-Bake, Bake vom High, Reduktion aus dem High (`vb.lowpoly`): `docs/bake.md`.
- Kalibrierung am Korpus: `docs/kalibrierung.md`. Korrekturen als Parameter (`vb.qa(fix='safe')`): `docs/qa.md`.
- PBR- und Nahtprüfung: `docs/texturierung.md`. LOD-Prüfung: `docs/lod-kollision.md`.
- `merge='material'` und `'collection'`: oben unter „Export-Meshes“.
