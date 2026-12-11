# Bakes (Etappe 3a)

Wie VibeBlend die Maps eines Props backt: welche Maps es gibt, wie jeder Weg (`midpoly`, `bevelbake`, `highlow`) sie
erzeugt, wie nur Geändertes neu gebacken wird, und wie `merge` daraus das Spielmaterial baut. Entwurf:
`docs/entwurf.md`; Geometrie davor: `docs/geometrie.md`.

```python
vb.bake('#Crate')                                    # no-test  Standard-Maps
vb.bake('#Crate', maps=['ao', 'basecolor'])          # no-test  nur diese (bleiben für Folgeaufrufe)
vb.bake('#Crate', supersample=4, cage={'Bracket': 0.012}, budget_s=60)  # no-test
```

Die Antwort ist eine Zeile:

`bake Crate: 6 maps, 2 AO groups, 2048x2048 (ss 2), HIP, 41.2s, miss 0.0% | composed`

Läuft der Bake länger als `budget_s`, sagt die Zeile `b/N units baked`; derselbe Aufruf holt später ab. Der Bake
läuft in einem eigenen Blender im Hintergrund; das offene Blender bleibt bedienbar.

## Maps

| Map | Bild | Kanäle | Bit | Leerwert | Farbraum |
|---|---|---|---|---|---|
| `normal` | `T_Crate_Normal_Baked` | 3 | 16 | (0,5; 0,5; 1) | Non-Color |
| `ao` | `T_Crate_AO` | 1 | 8 | 1 | Non-Color |
| `curvature` | `T_Crate_Curvature` | 1 | 8 | 0,5 | Non-Color |
| `thickness` | `T_Crate_Thickness` | 1 | 8 | 1 | Non-Color |
| `position` | `T_Crate_Position` | 3 | 16 | 0 | Non-Color |
| `id` | `T_Crate_ID` | 3 | 8 | 0 | sRGB |
| `basecolor` | `T_Crate_BaseColor_Baked` | 3 | 8 | 0,8 | sRGB |
| `metallic` | `T_Crate_Metallic` | 1 | 8 | 0 | Non-Color |
| `roughness` | `T_Crate_Roughness` | 1 | 8 | 0,5 | Non-Color |
| `height` | `T_Crate_Height_Baked` | 1 | 16 | 0,5 | Non-Color |

Standard sind die ersten sechs; `basecolor`, `metallic` und `roughness` lesen den Eingang des Principled BSDF jedes
Materialslots (verlinkte Textur oder Wert). Normal und BaseColor tragen `_Baked`, weil `T_Crate_Normal`,
`T_Crate_BaseColor` und `T_Crate_ORM` dem Spielmaterial von `merge` gehören. Ein Tippfehler in `maps=` antwortet mit
Vorschlag (`unknown map 'normals' (did you mean: normal)`).

- **Curvature**: Bevel-Kantenmaske, Vorzeichen aus der Eigenverdeckung des Teils im doppelten Radius (konvex hell,
  konkav dunkel; die Vertex-Pointiness irrte, wo eine konkave Kante an konvexen Ecken endet), Radius
  `curvature_px` (2 px) in Weltmaß. Die Verdeckung wird über der echten Fläche gemessen, nicht über der geglätteten
  Normale: So bleiben konvexe Midpoly-Fasen hell, und schon schwache Verdeckung (eine Hohlkehle breiter als der
  Radius) zählt als konkav. Eine konvexe Kante in einer Fuge, die schmaler als 2 px ist, wird dunkel. Die
  Verdeckung wird nur gerechnet, wo die Kantenmaske über 1/255 liegt; auf den Flächen steht 0,5 (höchstens eine
  halbe 8-Bit-Stufe daneben), so kostet das Vorzeichen nur entlang der Kanten Strahlen.
  Die Kantenmaske vergleicht die gemittelte Bevel-Normale mit der Normale der Fläche. Auf den Flächen einer
  Midpoly-Fase (Face Strength unter „stark“) nimmt sie stattdessen die Normale der nächsten Originalfläche: Die
  gemittelte Normale gleicht in der Mitte einer Fase mit ungerader Segmentzahl der eigenen Facette, die Kantenmitte
  las sich so eben (9-mm-Fase mit 3 Segmenten bei 1024 px: 0,51 in der Mitte, 0,54 an den Knicken). Gegen die
  Originalfläche liest sich die Fase wie die scharfe Kante, die sie rundet, am stärksten in ihrer Mitte (0,96).
- **Thickness**: AO nach innen, `thickness_distance` (Standard 10 % des größten Teils).
- **AO**: `ao_distance` (ebenso), `samples` (64). Mehr bringt mit Cycles' adaptivem Sampling wenig: Über 64 hielt
  es jedes AO-Pixel bei der ersten Konvergenzprüfung an (80 Samples, ob 128 oder 512 verlangt). Die Bake-Meshes
  tragen dabei ein Emissions- statt des Principled-Materials (der AO-Pass liest nur die Normale; gleiches Bild,
  40 % weniger Rechenzeit).
- Feste Samples: Normal 16, Curvature 8, Thickness 32 (von der eigenen Fläche bei `ss 2` einfach mit 64, siehe
  unten). Gegen eine Referenz mit vierfachen Samples rauscht Curvature mit 8 Samples um 0,2/255 (RMS), unter dem
  Rundungsfehler der 8 Bit.
- **Position**: Box aller Bake-Meshes auf 0..1. **ID**: eine Farbe je Material (sonst je Teil).
- **Height**: nur Highlow-Teile, die übrigen bleiben flach (0,5). Je Pixel der Abstand vom Low zum Punkt des Highs,
  den sein Bake-Strahl trifft, entlang der Schattierungsnormale des Lows (positiv: das High liegt darüber).
  Gespeichert als 0,5 + Meter / 0,5 (±25 cm in 16 Bit, Stufen von 8 µm), Pixel ohne Treffer 0,5. Der Worker backt
  dafür die Trefferpunkte des Highs als Position, die Startpunkte und die Normale des Lows. `vb.texture(height=True)`
  macht daraus `T_Crate_Height` (`docs/texturierung.md`).

## Wege

| Weg | normal | übrige Maps |
|---|---|---|
| `midpoly` | keine Einheit: flach (Leerwert) im selben Atlas | vom Bake-Mesh |
| `bevelbake` | vom Bake-Mesh mit Bevel-Shader, Radius aus `hardsurface` | vom Bake-Mesh |
| `highlow` | Projektion vom High (+ Floater) | Projektion vom High; `position` vom Low |

Bei `highlow` werfen Strahlen vom Käfig nach innen auf das High, entlang der geteilten Normalen des Lows. An einer
harten Kante laufen die Strahlen beider Flächen auseinander und treffen die gerundete Kante des Highs nicht. Wo das
passiert, backen die Flächen um die Fehlstellen (samt Nachbarn, damit die gemittelten Normalen stimmen) ein zweites
Mal mit gemittelten Normalen (Blenders Käfig ohne Objekt), und diese Pixel werden gefüllt. Alles, was die geraden
Strahlen treffen, behält deren Projektion ohne Verzerrung. Das gilt für alle Maps des Paares und für die AO-Projektion
unten. Ein Käfig-Objekt (`<Teil>_cage`) lenkt die Strahlen selbst; dann gibt es keine Füllung. AO entsteht dort zweistufig:
Eigen-AO des Lows plus die AO des Highs in seiner Baugruppe (Vertex-AO, projiziert); grobe Highs liefern deshalb AO
in Vertex-Auflösung.

### Reduktion aus dem High

Liegt nur das High vor (eine Skulptur, ein Scan, ein dichtes Modell aus einer Bibliothek), macht `vb.lowpoly` den Low:
- `vb.highpoly('#Rock', method='source')` registriert die Quelle selbst als High (`Rock_high`, angewendet, ohne
  VibeBlend-Modifier). Ist die Quelle ganz flach schattiert (ein Import ohne Normalen), wird das High glatt nach
  Winkel (30°), sonst bäckt es seine Facetten ein. Bei einem verfassten `<Teil>_high` reicht `vb.lowpoly('#Rock', reduce=True)`.
- `vb.lowpoly` reduziert das High per Kollaps (wie der LOD-Schritt, offene Ränder bleiben) zu `Rock_reduced`: glatt,
  harte Kanten ab 30°. Ohne Dreieckszahl wird das Verhältnis halbiert, solange der Abstand zum High in beide
  Richtungen (Vertices und Dreiecksmitten, bis 40 000 Punkte des Highs) höchstens `max_px` Pixel an der Designkamera
  bleibt (Standard: der Silhouettenfehler der Plattform, den auch `sil.facets` prüft), danach vier Halbierungsschritte dazwischen. `reduce={'Rock': 2000}` nimmt stattdessen eine feste Zahl und
  warnt, wenn der Fehler über das Vierfache des Silhouettenbudgets steigt.
- `freeze` backt auf diesen Low statt auf die Quelle; er hängt dann von `lowpoly` ab. Ein von Hand geänderter
  `Rock_reduced` ist geschützt und lässt sich mit `adopt` übernehmen.

Die Zeile nennt Teil, Dreiecke vorher und nachher und den Fehler in Pixeln:
`lowpoly Crate: 1 reduced from high (Rock 20.5k->2.9k 0.44px), 2.9k tris`. Zeigt `sil.facets` am reduzierten Low
Facetten, schlägt der Befund ein kleineres `max_px` vor (`fix='safe'` setzt es).

## Einheiten und Neuberechnung

Eine Einheit ist eine Map eines Teils (`bake/normal/<Teil>`) bzw. bei AO eine Baugruppe aus `rigid_groups`
(`bake/ao/body`). Ihr Schlüssel enthält nur, wovon sie abhängt: Geometrie, UVs und Lage des Bake-Meshes, beim Paar
High, Floater und Käfig, bei AO die übrigen Teile der Gruppe. Ein geöffneter Deckel backt deshalb nur die Lid-Gruppe
neu; ein verschobenes High macht nur seine Einheiten stale. `vb.status('#Crate')` fasst zusammen:
`bake 9/14 done, todo: ao 1, normal 2, …`. Das Zusammensetzen (`bake/<map>`) legt die Einheiten in ein Bild, füllt
nicht belegte Pixel mit dem Leerwert und polstert jede Insel um `margin_px` (Standard `res/128`, mindestens 2).

## Käfig

- **Automatisch**: 1,25 × größter Abstand eines High-Vertex zur Low-Fläche + 0,5 mm (auf 0,1 mm gerundet).
- **Zahl**: `cage=0.01` für alle Paare oder `cage={'Bracket': 0.01}` je Teil.
- **Objekt**: ein verfasstes `Bracket_cage` mit gleicher Topologie wie das Low (wird bei abweichender Flächenzahl
  trianguliert; passt es dann nicht, meldet `bake` das vor dem Start).

## Supersampling

Ohne Angabe backt VibeBlend bis 2048 px mit doppelter Auflösung (`ss 2`) und rechnet herunter (Normalen werden
renormiert), darüber einfach. `supersample=4` gilt bis zur Grenze von 8192 px je Seite.

Thickness von der eigenen Fläche (`midpoly`, `bevelbake`) backt stattdessen einfach mit 16 × ss² Samples (bei
`ss 2`: 64 statt 4 × 32): Innerhalb eines Pixels verteilt Cycles die Strahlen geschichtet, über vier Teilpixel nicht.
Gegen eine Referenz mit vierfachen Samples kam das mit halb so vielen Strahlen gleich nah heran (AmmoBox-Deckel:
RMS 1,0 statt 1,1 /255; im Inneren der Inseln weniger Rauschen, an schmalen Fasenstreifen bis 2/255 Unterschied,
weil ein Pixelfilter statt vier mittelt). Highlow-Paare behalten die Teilpixel.

Pixel, deren Mitte genau auf einer UV-Kante liegt, lässt Blenders Rasterung beim Bake gelegentlich aus (etwa 5 je
Teil), `raster.coverage` zählt sie mit. Beim Bake von der eigenen Fläche gelten sie als nicht belegt und werden wie
der Rand aufgefüllt; vorher blieben sie schwarz und dunkelten bei `ss 2` ihr Texel ab.

## Fehlstrahlen

Strahlen eines Paares, die auch gemittelt kein High treffen (Loch im High, zu kleiner oder zu großer Käfig), stehen
als `miss x.x%` in der Zeile; `bake.miss` nennt die betroffene Insel. Eine still flache Normale gibt es nicht.

Anders ist es bei Strahlen, die die Rückseite des Highs treffen. Sie starten in einer engen Innenecke schon im
Inneren des Highs (etwa zwischen den Windungen eines Seilknotens) und ergäben eine Normale, die in die Fläche zeigt.
Diese Pixel bekommen in der Normal-Map die Normale des Lows (flach im Tangentenraum). Sonst meldet sie `tex.normal`,
und ein Shader würde sie von hinten beleuchten.

In den Farb-Maps (Grundfarbe, Metallic, Roughness) nehmen solche Pixel und die, deren Strahlen auch gemittelt kein
High fanden, die Farbe ihrer Umgebung an (bis 64 Pixel weit nach innen gewachsen). Das betrifft vor allem den
KI-Eingang: `clean` schließt ein Loch im Import, die Strahlen vom geschlossenen Low gehen durch das Loch und treffen
die Innenwand von hinten. Ohne die Füllung wurde das Loch ein schwarzer Fleck.

## Textursets und UDIM

Jedes Texturset (`texsets=`) bekommt eigene Bilder (`T_Crate_<Set>_AO`). Mit `unwrap(udim=True)` entsteht je Kachel
ein Bild (`T_Crate_AO.1001`, `.1002`, …); jede Einheit backt nur ihre Kacheln. `texture`, `merge` und der
Unreal-Export arbeiten je Kachel weiter. Das Spielmaterial nimmt je Map ein gekacheltes Bild (Tiled Image,
`T_Crate_BaseColor` mit den Kacheln 1001, 1002, …), siehe [texturierung.md](texturierung.md#udim).

## Spielmaterial

`merge` baut je Texturset `M_Crate_<set>` aus diesen Quellen:

- **Normal, BaseColor**: verfasst (`texset.set_authored`) vor gebacken, sonst ohne Bild.
- **Emissive, Height**: verfasst oder aus `vb.texture`, sonst keine (`docs/texturierung.md`).
- **ORM**: R aus der gebackenen AO (sonst 1), G/B aus dem verfassten ORM, sonst aus gebackener Roughness/Metallic,
  sonst 0,5/0.
- Ein verfasstes ORM ohne gebackene AO wird unverändert genutzt.

Ein Neu-Bake macht `merge` stale, nie „edited“. `export_game` übernimmt die Bilder; Unreal bekommt eine DirectX-Kopie der
Normal-Map.

## Prüfungen

`vb.qa` kennt drei Bake-Prüfungen (zusammen 21):

| Id | Befund |
|---|---|
| `bake.miss:<Teil>#<Insel>` | mehr als 0,5 % Fehlstrahlen auf der Insel (über 2 %: error); Fix: größerer Käfig oder näheres High |
| `bake.overlap:<map>` | Teile mit verschiedenen Werten auf denselben Pixeln; gespiegelt gestapelte Inseln zählen bei `position` nicht |
| `bake.cage:<Teil>` | expliziter Käfig (Zahl oder Objekt) lässt High-Vertices draußen; bei einer Zahl zählt nur, was weiter außerhalb des Lows liegt (innen liegende Teile des Highs erreichen die Strahlen ohnehin, was sie verfehlen, meldet `bake.miss`) |

Den Bake-Vergleich per Render (`bake.compare`), die Korrekturen mit `fix='safe'`, `qa_view` und den Prüfbogen
beschreibt `docs/qa.md` (Etappe 3b).

## Offene Punkte

- **Etappe 3b**: erledigt, siehe `docs/qa.md`.
- Spielmaterial und Export für UDIM: erledigt (gekachelte Bilder, Unreal-Export `.1001`).
- Reduktion aus dem High: erledigt (siehe oben).
