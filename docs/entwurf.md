# AAA-Spiele-Assets per Vibecoding mit VibeBlend 1.3

**Freigegeben · Fassung 4.1 · 5. Dezember 2026**

Fassung 4.1 ergänzt nach der Prüfung von Fassung 4: AO-Übertragung bei High/Low, eine allgemeine Materialprüfung für beliebige Assets, einen dauerhaften Bake-Worker, die Aufteilung von Etappe 1 in 1a und 1b sowie kleinere Regeln (Socket-Namen, Versionsschlüssel, Staging beim Speichern, Änderungen unbekannter Herkunft, Testkisten-Skript, Kalibrier-Korpus).

Ausgangsbasis ist VibeBlend 1.2.0.

Fassung 4 legt fest, welche Teile sich beim Bake gegenseitig abschatten dürfen, wie Bemalung bei UV-Änderungen erhalten bleibt und wann Ergebnisse neu berechnet werden. Sie ergänzt Regeln für den Unreal-Export, lange Bakes und orthografische Kameras. Eine Testkiste begleitet die Umsetzung ab Etappe 1.

Die Blender-Messungen aus Fassung 3 sind in Abschnitt 27 dokumentiert. Die neuen Abnahmetests in Abschnitt 23 sind geplant und noch offen.

## 1. Absicht und Warum

VibeBlend soll es möglich machen, per Vibecoding Spiele-Assets in AAA-Qualität zu bauen, wie sie echte Profis abliefern: höchste Produktionsqualität bei maximaler Automatisierung, Geschwindigkeit und Token-Ersparnis. Erste Asset-Art: **Props und Hard-Surface** (Kisten, Waffen, Möbel, Fahrzeugteile). Ziel-Engines: **Unreal Engine 5.9** und **Godot 4.7** (Godot auch für Android).

Eine KI scheitert an Profi-Qualität weniger am Modellieren als an der Pipeline dahinter und an fehlender Selbstkontrolle: Low-Poly-Topologie, Bakes, UVs mit passender Texeldichte, glaubwürdige Abnutzung, LODs, Kollision, Export nach Engine-Konvention, und das Erkennen der eigenen Fehler. Heute kann VibeBlend davon nur Modellieren, Materialien und eine Box-UV.

Die Architektur muss später ohne Umbau um Organic Modeling, Sculpting, Retopologie, Rigging und Animation wachsen können.

## 2. Ziele

1. **Jeder Profi-Schritt ist ein eigener `vb`-Befehl**: einzeln steuerbar (alle Parameter offen), überprüfbar (eigene Prüfung nach dem Lauf), wiederholbar (gleiche Eingaben, gleiches Ergebnis; ein neuer Lauf ersetzt den alten sauber).
2. **Transaktional mit Rollback**: Jeder Schritt läuft ganz oder gar nicht, auch für Dateien auf der Platte; ein Rollback betrifft nur das, was der Schritt geschrieben hat.
3. **Nicht-destruktiv, manuelle Änderungen geschützt**: Quelle bleibt bearbeitbar; was Mensch oder KI von Hand geändert hat, wird nie still überschrieben.
4. **Vollständiger Bake-Workflow** mit drei Wegen je Teil: Midpoly, Bevel-Shader-Bake, High/Low (Abschnitt 9).
5. **Konfigurierbare Mesh-Zusammenführung** und **adaptive Budgets** als Empfehlung, nie als Sperre.
6. **Iterative visuelle Qualitätskontrolle**, die konvergiert: Befunde als Text mit Ort und Ursache, Korrekturen als nachvollziehbare Parameteränderungen, erneute Prüfung, Abbruch ohne Hin-und-her.
7. **Prüfung in den Ziel-Engines.** Nach jedem Export folgt ein Reimport-Vergleich. Auf Abruf prüfen Unreal 5.9 und Godot 4.7.2 die importierten Daten, das zugewiesene Spielmaterial und die einzelnen Materialkanäle. Jeder Prüfstatus ist separat sichtbar.
8. **`vb.finalize()`** führt die Pipeline inkrementell aus. Lange Bakes laufen als Hintergrundauftrag. Weitere Aufrufe setzen denselben Lauf fort.
9. **Geschwindigkeit**: GPU automatisch, inkrementell, nichts rechnet doppelt.
10. **Token-Budgets** mit Zahlen (Abschnitt 20), im Benchmark gemessen.
11. **Windows ohne Handarbeit**: Blender wird gefunden, das Plugin startet, alle Tests grün.

## 3. Nicht-Ziele (diese Version; Architektur vorbereitet)

- Organic Modeling, Sculpting, Retopologie, Rigging, Skinning, Animation (Abschnitt 22: wie sie andocken).
- Umgebungs-Kits, Trim-Sheets, modulare Raster-Bausteine.
- Automatischer Engine-Import in der Arbeitsschleife: Ein Export importiert nicht von selbst ins Projekt; VibeBlend baut keine Szenen in der Engine. Engine-Prüfung läuft auf ausdrücklichen Abruf (`engine_verify`) und in Tests.
- Generative 3D-KI, Sketchfab, Substance-Anbindung.

## 4. Anti-Ziele

- **Künstliche Qualitätsgrenzen**: keine harten Polygon-/Texturgrenzen, keine Höchstauflösungen, keine Sperren.
- **Einschränkung manueller Arbeit**: Eingriffe an jeder Stelle sind erlaubt; die Pipeline passt sich an.
- **Stilles Überschreiben** oder stiller Export von Falschem.
- **Kontext fluten**: Dumps, Bilder als Standard, lange Berichte, Fehlalarme.
- **Blackbox**: Jede Automatik meldet sich, ist abschaltbar und einzeln aufrufbar.
- Neue pip-Abhängigkeiten oder neue MCP-Tools (es bleibt bei 6; Neues über `python` und `inspect`).
- Bestehende API oder Tests brechen; Blender 4.2 bis 5.3 bleibt Zielspanne.

## 5. Rahmenbedingungen

- Python-Standardbibliothek und Blender. **numpy ist für Bake und Texturierung Pflicht** (offizielle Blender-Builds liefern es mit; Pixeloperationen auf 16 Mio. Pixeln sind in reinem Python nicht machbar). Fehlt numpy (manche Distro-Builds), melden diese Schritte das klar; alles andere läuft weiter.
- Headless und GUI (dort ein Blender-Undo-Schritt je VibeBlend-Schritt).
- Code im Add-on unter `src/vibeblend/blender_addon/`, Helfer über `@_export` in `vb.py`.
- Skill-Texte und Tool-Ausgaben Englisch, Doku für Menschen Deutsch.
- Engine-Läufe mit Fenster und schwere Läufe nur auf Abruf; keine simulierten Eingaben auf dem Desktop.

## 6. Ansätze

| | Ansatz | Abwägung |
|---|---|---|
| **A** | **Baukasten plus Prüfung**: ein `vb`-Befehl je Schritt, Prüfungen mit Korrekturen | KI bleibt bei jedem Schritt steuerbar, kann gezielt korrigieren. Passt in die bestehende Architektur. |
| B | Bibliothek parametrischer Asset-Generatoren | Sehr wenige Tokens, aber nur was in der Bibliothek liegt. Verworfen. |
| C | Ein Befehl für alles (`vb.finalize`) | Wenigste Tokens, als einziger Weg eine Blackbox. |

**Gewählt: A, mit C als Abkürzung obendrauf.** `vb.finalize()` ruft nur Schritte aus A auf.

## 7. Architektur

### Kernbegriffe

| Begriff | Bedeutung |
|---|---|
| **Asset** | Collection oder Wurzelobjekt mit Kindern, plus **Asset-Konfiguration** (Abschnitt 8). |
| **Schritt** | Registrierte Einheit: deklarierte Eingaben, Parameter (mit Schema), **Schreibmenge** (welche Datenblöcke und Facetten er erzeugt oder ändert), `run`, `verify`, Korrektur-Regeln, Version. Zwei Arten: **erzeugend** (regeneriert seine Ausgaben) und **verfasst** (`authored`: Ausgaben stammen von Mensch oder KI, z. B. manuelles High-Poly, manuelle LODs, Kollision; später Sculpt, Retopo, Gewichte, Animation; der Schritt prüft und registriert nur). |
| **Pipeline** | Gerichteter Graph je Asset-Art, **je Teil und Texturset aufgefächert** (Abschnitt 9). Assets können Eingaben anderer Assets nutzen (gemeinsame Materialien, Trim-Sheets, später Skelette). |
| **Prüfung** | Registrierte Prüfung mit Bereich (Geometrie, UV, Shading, Bake, Material, Export, Engine; später Rig, Animation) und Kosten (sofort / braucht Render / braucht Engine). Befund: stabile ID, Schwere, Asset, Ort, Text, Korrektur als Parameteränderung. |
| **Übertragung** | Operation, die verfasste Daten auf neu erzeugte Geometrie überträgt (Data Transfer: UVs, Gewichte, Shape Keys). Wird jetzt für manuelle UV-Korrekturen gebraucht und trägt später Rigging. |
| **Engine-Adapter** | Je Engine: Export-Einstellungen, Benennung, Import-/Post-Import-Skript, Metadaten-Prüfung, Darstellungsprüfung. |

Querschnittsdienste: **Zustand und Ledger** (Abschnitt 13), **Transaktionen** (14), **Herkunft und Schutz** (15), **visuelle Prüfung** (16), **lange Läufe** (18). Modulaufteilung entscheidet der Builder; Kern und Asset-Arten bleiben getrennt.

### Zusammenspiel mit bestehenden Funktionen

- **Szenen-Diff**: Objekte aus erzeugten Collections erscheinen als eine Sammelzeile je Asset (`~Crate.game: 9 objects rebuilt`).
- **Szenen-Doktor und automatische Prüfung**: ignorieren erzeugte Collections (Low/High/Cage/LOD liegen absichtlich übereinander).
- **Undo/Checkpoints**: bleiben wie bisher; nach Undo, Redo, Checkpoint-Restore und Datei-Laden gleicht der Ledger den Zustand ab (Abschnitt 13).
- **Rohes bpy der KI** neben Schritten ist erlaubt; Änderungen an Ausgaben gelten als „von der KI bearbeitet“ (Abschnitt 15).
- **Prüf-Renders** laufen in einer isolierten temporären Szene, nie in der Arbeitsszene.

### Steuerung für die KI

- `vb.asset(target, **config)`, `vb.game_profile(**defaults)`.
- Einzelschritte wie `vb.plan`, `vb.hardsurface`, `vb.unwrap` und `vb.bake` arbeiten transaktional und prüfen ihre Ausgaben vor der Freigabe. `dry_run=True` zeigt die geplanten Schritte und Konflikte ohne Schreibzugriff.
- `vb.finalize(target, budget_s=None, atomic=False)`. Dauert ein Bake länger als das Wartebudget, liefern `vb.bake` und `vb.finalize` eine Auftrags-ID. `vb.status(target)` zeigt den Fortschritt, `vb.cancel(job_id)` bricht ab (Abschnitt 18).
- `inspect pipeline:Crate` und `vb.status(target)` fassen Teilaufgaben je Schritt in einer Zeile zusammen. Details liefert etwa `inspect pipeline:Crate/bake`.
- `vb.qa(target)`, `inspect qa:Crate`, `vb.qa_view(id)`, `vb.qa_waive(id, reason)`.
- `vb.help('unwrap')`, Konfigurations-Schema und „did you mean“ werden aus dem Schritt-Register erzeugt.

## 8. Asset-Modell

- **Adressierung**: `'#Crate'` = Collection, `'Crate'` = Wurzelobjekt (Kinder kommen mit), oder Objektliste.
- **Konfiguration.** Eine JSON-Custom-Property an Collection oder Wurzelobjekt enthält Schema-Version, Profil und ausdrücklich gesetzte Parameter. Vorgaben folgen Profil und Plattform. Ändern sie sich nach einem Update, meldet der Status `defaults changed`. Der Schritt speichert und meldet die Parameter für die Wiederholung des Schritts. Einmalige Freigaben wie `force` und `paint='transfer'` gelten nur für den angeforderten Lauf.
- **Mitgliedschaft**: Ein Objekt gehört zu genau einem Asset. Liegt es in zwei Assets, meldet der Status `conflict` und keiner der beiden Schritte verändert es. Verschachtelte Assets: Ein Unter-Collection-Asset gehört nicht zum Eltern-Asset, außer es ist als Eingabe angegeben.
- **Instanzen** (Collection-Instanzen, Geometry-Nodes-Instanzen) in der Quelle werden für Bake und Export realisiert.
- **Erzeugtes** liegt außerhalb der Quelle in `VB_Generated/<Name>.game` (zählt nicht zum Fingerabdruck der Quelle). Arbeits-Meshes (High, Cage, Bake-Low, LODs, Kollision) sind im View-Layer ausgeblendet; das Export-Mesh ist sichtbar.
- **Szenen**: Assets gehören zu ihrer Szene; jede Szene hat ihr eigenes `VB_Generated`.

## 9. Pipeline für Hard-Surface-Props

### Plan zuerst

Vor jedem Lauf löst `vb.plan(target)` die Teile und ihre Bake-Wege auf. Paare werden über `_low`, `_high` und `_cage` oder per expliziter Zuordnung gebildet. Die Tabelle zeigt auch Floater, starre Baugruppen, Export-Meshes, Textursets, Zielauflösungen und Texeldichte. Die Aufteilung der Bake-Durchgänge folgt Abschnitt 10.

**Starre Baugruppen** fassen Teile zusammen, die sich relativ zueinander nicht bewegen. Bei der Testkiste bleibt der Beschlag am Korpus, während sich der Deckel öffnen lässt. Der Plan speichert die Zuordnung über Teil-UIDs. Ohne Angabe gilt das Prop als starr. Bei expliziten Gruppen muss jedes Teil genau einer Gruppe angehören. Widerspricht eine Zusammenführung der Beweglichkeit, meldet der Plan vor dem Bake `conflict` und nennt die betroffenen Teile.

### Drei Wege je Teil (`workflow=`)

- **`midpoly`**: Bevel-Geometrie plus gewichtete Normalen; keine Normal-Map aus einem High-Poly. Schnell, robust, sehr gut für Props.
- **`bevelbake`**: Low-Poly ohne Bevel-Geometrie; gerundete Kanten werden über Cycles' Bevel-Knoten als Normal-Map auf das Low-Poly gebacken (kein High-Poly, kein Cage, keine Fehlstrahlen). Wenige Dreiecke bei weichen Kanten.
- **`highlow`**: Detail-High-Poly (manuell, empfohlen für Hero-Assets, oder automatisch erzeugt) wird auf das Low-Poly gebacken. Automatische High-Polys sind „best effort“: Subdivision mit Stützkanten für saubere Quad-Topologie, Voxel-Remesh mit Kantenpolitur für Boolean-Formen; beides mit Warnungen bei N-Gons oder Rundungsverlust.

### Gefrierpunkt (Konsistenz von Bake, Tangenten und Export)

Das **Bake-Mesh** je Teil entsteht einmal und wird danach nicht mehr verändert: ausgewertete Quelle plus `hardsurface`-Modifier, dann gespeicherte Triangulierung, dann UVs (`unwrap`). Genau diese Mesh-Daten werden gebacken und exportiert. Nach dem Gefrierpunkt verschweißt niemand Punkte und ändert niemand Normalen; `merge` fügt Meshes ohne Verschweißen zusammen. Die bearbeitbare Quelle wird nie trianguliert. Von Hand markierte Nähte in der Quelle gelten als Vorgabe für `unwrap`.

### Schritte

Die Rückmeldungen zeigen beispielhafte Aufrufe für die Kiste in unterschiedlichen Ausbaustufen. Zahlen sind Beispielwerte.

| Schritt | Art | Was er tut | Beispiel-Rückmeldung |
|---|---|---|---|
| `plan` | erzeugend | siehe oben | `plan Crate: 3 parts (2 midpoly, 1 highlow), 2 groups, 2 meshes, 1 texset` |
| `hardsurface` | erzeugend | Bevel mit größenabhängiger Breite und Winkelgrenze sowie Weighted Normals als Modifier an der Quelle | `hardsurface Crate: 2 parts, bevel 6mm x2, +1.2k tris` |
| `highpoly` | erzeugend / verfasst | automatisches High-Poly oder Übernahme eines manuellen | `highpoly Crate: 1 part subd L2, 2 floaters, 412k tris` |
| `lowpoly` | erzeugend / verfasst | Low aus der aufgeräumten Quelle mit Fasen, Reduktion aus dem High oder Übernahme eines manuellen `_low` | `lowpoly Crate: 1 part from source, 1.9k tris` |
| `freeze` | erzeugend | Ausgewertetes und trianguliertes Bake-Mesh speichern | `freeze Crate: 3 bake meshes, 3.1k tris` |
| `unwrap` | erzeugend | Nähte (harte Kanten, Winkel, Vorgaben), Abwickeln, Packen auf Füllung, Rand in Pixeln passend zu den Mip-Stufen, Skalierung je Texturset; nicht-quadratische Texturen und UDIM (Unreal) möglich; meldet die **erreichte** Dichte | `unwrap Crate: 14 islands, 1180 px/m (target 1024), UV use 81%, 4096x2048, margin 16px` |
| `bake` | erzeugend | Map und Baugruppe bestimmen die Anordnung (Abschnitt 10). | `bake Crate: 6 maps, 2 AO groups, 4096x2048, HIP, miss 0.0%` |
| `texture` | erzeugend | Abschnitt 11 | `texture Crate: 3 slots -> 1 set (BaseColor/Normal/ORM), PBR valid` |
| `merge` | erzeugend | Export-Meshes nach Zusammenführungsregel (Abschnitt 12), ohne Verschweißen | `merge Crate: SM_Crate_Body + SM_Crate_Lid, 3.1k tris, 1 mat` |
| `pivot` | erzeugend | Pivot je Export-Mesh über `base`, `center`, `origin` oder ein Empty festlegen | `pivot SM_Crate_Lid: Hinge` |
| `lod` | erzeugend / verfasst | LODs mit begrenztem Bildfehler und Schutz von Nähten und Silhouette erzeugen oder manuelle LODs übernehmen. Bei Nanite und Godot nur auf Wunsch. | `lod SM_Crate_Body: 2.4k/1.1k/480/210, screen 1.0/.42/.2/.08` |
| `collision` | erzeugend / verfasst | Box, konvexe Hülle oder Zerlegung je Mesh oder Teil erzeugen oder manuelle Kollision übernehmen | `collision SM_Crate_Body: 1 convex (12 verts)` |
| `export` | erzeugend | Engine-Adapter, Dateien transaktional, Reimport-Vergleich (Abschnitt 17) | `export unreal: 2 base FBX, 2 UCX, 2 sockets, reimport pass` |
| `engine_verify` | auf Abruf | Prüft Metadaten, das Spielmaterial im Render und einzelne Kanäle. | `unreal: meta pass, material pass, channels pass` |

Jeder Schritt hat ein eigenes `verify`. Zufall hat gespeicherte Seeds.

## 10. Bake im Detail

Gemessene Grenzen von Blender (5.2.2): Ein zweiter Bake in dasselbe Bild überschreibt mit seinem Rand bereits gebackene Inseln, auch mit `use_clear=False`. Fehlstrahlen lassen sich aus dem Ergebnis nicht ablesen (eine verfehlte Normale ist `(0.5,0.5,1)`, wie eine flache). Es gibt keine Bake-Typen für BaseColor, Metallic, Curvature, Thickness und ID; `DIFFUSE` liefert Base × (1 − Metallic). Ein generiertes, ungespeichertes Bild ist nach einem Schnappschuss-Restore schwarz.

### Anordnung je Map

| Map oder Prüfung | Anordnung | Regel |
|---|---|---|
| High/Low-Normalen und Treffermaske | Isolierte Low/High/Cage-Paare einschließlich ihrer Floater | Für die Projektion Paare gemeinsam verschieben. Abstände so wählen, dass kein Strahl ein fremdes Teil trifft. Die Treffermaske verwendet dieselben Strahlen. |
| Ambient Occlusion (AO) | Einbaulage innerhalb jeder starren Baugruppe | Nur Teile derselben Baugruppe dürfen sich gegenseitig abschatten. Je Teil dient ein einziges Mesh als Abschatter. Andere Baugruppen, doppelte Arbeits-Meshes und Cages sind für AO unsichtbar. Bei `midpoly` und `bevelbake` direkt auf das Bake-Mesh. Bei `highlow` würde eine Projektion in Einbaulage auf fremde High-Polys derselben Baugruppe treffen: Deshalb wird die AO zuerst in Einbaulage auf das High-Poly gebacken (Farbattribut, Bake-Ziel `VERTEX_COLORS`) und danach mit den isolierten Paaren der Normalen-Anordnung als `EMIT` auf das Low-Poly projiziert. |
| Positions- und Höhenmasken | Ursprüngliches Koordinatensystem des Assets | Die Werte vor dem Auseinanderrücken erfassen oder die Verschiebung zurückrechnen. Höhenabhängiger Schmutz bleibt so am richtigen Ort. |
| Übrige Maps | Laut Bake-Weg und benötigten Eingangsdaten | Selbst-Bakes für `midpoly` oder `bevelbake` getrennt von High/Low-Projektionen ausführen. Die Fehlstrahlprüfung gilt nur für projizierte Bereiche. |

Bei der Testkiste muss der Beschlag den Korpus abdunkeln können. Der Deckel erhält eigene AO. Sein Schatten auf dem Korpus entsteht zur Laufzeit. Dieselbe Gruppierung gilt für Schmutzmasken, die aus AO abgeleitet werden.

### Ablauf je Texturset

- **Gemeinsamer Atlas.** Nur kompatible Teile temporär zu einem Bake-Ziel verbinden. Jeder Durchgang schreibt mit Rand 0 in einen eigenen Puffer. Über die UV-Abdeckungsmasken ausschließlich gültige Pixel übernehmen. Mehrfach belegte Pixel nur bei absichtlich geteilten UVs und übereinstimmenden Werten akzeptieren. Andernfalls den Konflikt melden. Erst nach dem Zusammensetzen der Map den Rand einmal in Zielauflösung auffüllen (Dilation).
- **Maps ohne eigenen Bake-Typ.** BaseColor, Metallic, Curvature, Thickness, ID und Position über einen temporären Emission-Shader als `EMIT` backen. Der Materialtausch gilt nur für Arbeitskopien.
- **Fehlstrahlen.** In einem zusätzlichen `EMIT`-Durchgang strahlen die Highs weiß vor schwarzem Hintergrund. Die Differenz aus rasterisierter Low-Abdeckung und Treffermaske zeigt fehlende Treffer je Insel und Teil. Ein BVH-Baum prüft Cage-Durchdringungen.
- **Supersampling.** Bei doppelter Auflösung die Pixel nach Abdeckung gewichtet verkleinern und Normalen anschließend normieren. Mit numpy jeweils eine Map bearbeiten.
- **Tangenten.** MikkTSpace auf dem triangulierten Bake-Mesh verwenden. Normalen und Tangenten unverändert übernehmen. Die Arbeitsmap bleibt in OpenGL-Konvention (+Y). Der Adapter erzeugt die Unreal-Variante (DirectX, −Y) mit genau einer Invertierung des Grünkanals. Godot erhält +Y. Dateien und Prüfergebnisse je Ziel getrennt halten.
- **Dateien und Wiederaufnahme.** Jeder Durchgang ist über Texturset, Map, Bake-Weg und beteiligte Gruppen identifizierbar. Fertige Teilergebnisse werden geprüft und zwischengespeichert. Erst nach Prüfung des gesamten Schritts werden die Maps als Dateien freigegeben. Bilder in `.game` verweisen auf diese Dateien (Abschnitte 14 und 18).

## 11. Texturierung

- **Material-Definitionen** (Preset, Farbe, Parameter, optional eigene Node-DSL-Schichten) liegen in der Asset-Konfiguration je Materialslot der Quelle, z. B. `vb.texture('#Crate', {'Body': 'painted_metal', 'Bracket': 'steel', 'Lid': 'wood'})`. Die Quelle behält einfache Slot-Materialien zur Zuordnung.
- Gebaut werden die prozeduralen Materialien auf dem **Bake-Mesh**, weil sie AO, Curvature und Masken über dessen UVs lesen. Schichten: Grundmaterial, Kantenabnutzung aus Curvature, Schmutz aus AO und Höhe, Kratzer, Rauheits-Variation, Abnutzungslogik (Kanten und Griffstellen, Schmutz unten und in Vertiefungen). Poly-Haven-Texturen als Grundschichten möglich.
- **Ausgabe** ein Texturset: `BaseColor`, `Normal` (Bake plus Material-Details kombiniert), `ORM`, optional `Emissive`, `Height`. Für Godot/glTF wird ORM so angelegt, dass der glTF-Exporter es als Occlusion plus Metallic-Roughness aus **einem** Bild schreibt.

### Malschichten und UV-Änderungen

Jede Malschicht liegt als eigene Datei mit Inhalts-Hash vor. Sie gehört zu einer Map, einem Texturset und einer UV-Version (`uv_layout_hash`). Diese Version beschreibt die Zuordnung der Teile und Dreiecksecken zu UV-Koordinaten, Kacheln und UV-Layer. Die Bildauflösung wird separat gespeichert. Das bisherige Mesh mit seinen UVs und Tangenten bleibt zusammen mit der Ebene verfügbar.

| Zustand beim erneuten Bake oder Unwrap | Verhalten |
|---|---|
| UV-Version und Auflösung unverändert | Malschicht nach dem Bake wieder auflegen. |
| Neues UV-Layout, andere Auflösung oder fehlende Zuordnung im Standardlauf | Den betroffenen Schritt vor der Freigabe mit `conflict` anhalten. Alten Stand und Bemalung erhalten. Betroffene Ebenen und Lösungsweg anzeigen. |
| Übertragung ausdrücklich angefordert, z. B. mit `vb.unwrap(target, paint='transfer')` | Alte Ebene über die zugehörige Mesh-Oberfläche auf das neue Layout abbilden. Bei reiner Auflösungsänderung neu abtasten. Abdeckung, Orientierung und Zuordnung aller bemalten Flächen prüfen. Normalen in die neue Tangentenbasis umrechnen. |

Die Übertragung setzt voraus, dass das alte Layout vorliegt und jede bemalte Fläche eindeutig zugeordnet werden kann. Droht ein Verlust von Bemalung oder wird ein Kanal nicht unterstützt, bleibt der Konflikt bestehen. Erst nach erfolgreicher Prüfung werden Mesh, UV-Version und neue Ebenen gemeinsam freigegeben. Die alten Ebenen bleiben für den Rollback erhalten. Wurde direkt in eine fertige Map gemalt, sichert VibeBlend das Bild und meldet `edited`, bis die Bearbeitung als Ebene übernommen wurde.

## 12. Zusammenführung, Budgets, LODs

### Zusammenführung (konfigurierbar)

Für `merge` stehen `'all'`, `'none'`, `'material'`, `'collection'` und explizite Gruppen wie in Abschnitt 23 zur Wahl. Ein Export-Mesh darf nur Teile einer starren Baugruppe enthalten. Mehrere Export-Meshes dürfen sich ein Texturset teilen (`texset=`). Jedes hat einen eigenen Pivot und optional Sockets als Empties (`SOCKET_…`).

### Adaptive Budgets (Empfehlung, nie Sperre)

Plattform (`pc_high`, `console`, `mobile` oder eigene Werte), Bedeutung (`hero`, `standard`, `background`) und Kamera bestimmen die Empfehlung. Die Kamera liefert zuerst die projizierten Pixel pro Meter. Der Bedeutungsfaktor skaliert daraus die Ziel-Texeldichte.

| Kamera | Eingaben | Projizierte Pixel pro Meter |
|---|---|---|
| Perspektivisch, z. B. `first_person`, `third_person` oder `topdown` | Bildhöhe in Pixeln, typische Nahdistanz in Metern und vertikales Sichtfeld | `Bildhöhe / (2 × Distanz × tan(FOV_v / 2))` |
| Orthografisch, optional `camera='ortho_2_5d'` | Bildhöhe in Pixeln und sichtbare Höhe in der Bildebene in Metern (`view_height_m`) | `Bildhöhe / view_height_m` |

Das orthografische Profil verlangt eine positive Bildhöhe in Pixeln und eine positive sichtbare Höhe in Metern. Die sichtbare Höhe ergibt sich aus dem Kamerabildausschnitt einschließlich Seitenverhältnis und Zoom oder wird ausdrücklich gesetzt. Bei 1080 Pixeln und 6 m sichtbarer Höhe beträgt die Dichte vor dem Bedeutungsfaktor 180 px/m. Bei 3 m sind es 360 px/m. Die Kameradistanz hat hier keinen Einfluss.

- **Texeldichte.** Die perspektivischen Profile zielen auf übliche Werte von etwa 1024 px/m für die Ego-Perspektive und 512 px/m für Third-Person. Für wechselnden Zoom lässt sich der typische engste Bildausschnitt als Bemessungsfall wählen.
- **Texturauflösung.** Aus Oberfläche, Zieldichte und erreichbarer Packdichte ableiten. Auf Füllung packen und die tatsächlich erreichte Dichte melden. Nicht-quadratische Formate sind erlaubt. Bei knappen Budgets Alternativen wie geringere Dichte, weitere Textursets, UDIM in Unreal oder kachelnde Materialien nennen.
- **Geometrie.** Im Bemessungsfall höchstens etwa 0,5 px sichtbaren Silhouettenfehler anstreben, mobil 1 px. Die Prüfung empfiehlt Segmentzahlen je Teil und meldet unnötig kleine Kanten. Die Dreieckssumme bleibt ein Richtwert.
- **LODs.** Jede Stufe hält bei ihrer Umschaltgröße den Pixelfehler ein. Die Größen stehen im Manifest. Bei orthografischer Projektion nach Bildschirmgröße oder Zoom umschalten. Bei festem Zoom genügt eine geeignete Stufe. Unterstützt ein Adapter die Regel nicht, meldet er die Einschränkung.

## 13. Zustand, Inkrementalität, Persistenz

- **Stabile IDs**: Jedes beteiligte Objekt bekommt eine UID (Custom Property). Kopien (Shift+D kopiert Custom Properties) werden erkannt und bekommen eine neue UID; Umbenennen ändert nichts.
- **Fingerabdrücke je Schritt.** Jeder Schritt deklariert die gelesenen Facetten samt Abhängigkeiten. Ein Schritt, der eigene Modifier setzt, liest für seinen Eingabeschlüssel den Stand vor diesen Modifiern. Nachfolgende Schritte berücksichtigen deren Ergebnis. Auswahl und andere flüchtige UI-Daten bleiben außen vor.
- **Eingabeschlüssel.** In den Hash gehen die gelesenen Quelldaten, aufgelösten Parameter, benötigten Vorgängerausgaben, die Schrittversion und die Blender-Haupt- und Nebenversion (z. B. 5.2) ein; ein Patch-Wechsel wird nur gemeldet und macht keine Bakes ungültig. Export und Engine-Prüfung ergänzen Zielprofil und Adapterversion. Der Prüfstatus gilt nur für die geprüften Datei-Hashes, die Engine-Version, den Renderer, die zugewiesenen Materialien samt Instanzparametern sowie die Import- und Prüfeinstellungen.

| Gelesene Facette | Was in den Fingerabdruck eingeht |
|---|---|
| Geometrie und UVs | Positionen, Topologie und Dreiecksecken, Nahtmarkierungen, `sharp_*`, Custom Normals, UV-Layer und `material_index` |
| Anordnung | Hierarchie und Referenzen über UIDs, relevante lokale und ausgewertete Transformationen einschließlich Eltern, Instanzen, Pivot und Baugruppen |
| Modifier und prozedurale Geometrie | Reihenfolge, Aktivierung, Parameter, referenzierte Objekte, Node-Gruppen und für die Auswertung verwendete Attribute |
| Materialien und Bilder | Slot-Zuordnung, Nodes, Verbindungen, Eingabewerte, verschachtelte Gruppen, Farbräume, Datei- und Ebenen-Hashes sowie UV-Version |

Bei ungespeicherten Pixeländerungen (`is_dirty`) zählt der aktuelle Bildinhalt. Kann der Schritt ihn oder eine andere Abhängigkeit nicht zuverlässig erfassen, meldet er die ungesicherte Eingabe und setzt den Schritt auf `stale` oder bei geschützten Änderungen auf `conflict`. Nur betroffene Schritte und ihre abhängigen Ergebnisse werden ungültig.

- **Schrittzustände** sind `done`, `stale` (Eingaben geändert), `edited` (Ausgabe bearbeitet), `conflict` (widersprüchliche Änderungen oder geschützte Daten), `missing` (Ausgabe fehlt), `frozen` (übernommene Ausgabe bei geänderten Eingaben), `locked`, `failed` und `waived` (QA). Der Auftragsstatus aus Abschnitt 18 wird separat geführt.
- **Ledger**: Herkunft und Zustände stehen in der Datei (Custom Properties) **und** in einem Ledger neben der .blend (`<datei>.vibeblend/`, bei ungespeicherter Datei im Temp-Ordner, beim ersten Speichern verschoben), zusammen mit dem inhaltsadressierten Datei-Speicher. Nach Datei-Laden, Undo, Redo und Checkpoint-Restore gleicht VibeBlend Datei, Ledger und Dateien ab und setzt Zustände neu, statt falscher `done`/`edited`-Meldungen.

## 14. Transaktionen und Rollback

- **Schattenbau und Tausch.** Ein Schritt erzeugt temporäre Datenblöcke und schreibt Dateien ins Staging. Änderungen an der Quelle, etwa am Modifier-Stapel, werden vorab gesichert. Vor der Freigabe prüft VibeBlend Ergebnisse, Eingabeschlüssel und den Ausgangszustand der Schreibmenge. Der Blender-Hauptprozess tauscht Namen, Zuordnungen und Dateiverweise und entfernt erst nach erfolgreichem Tausch unbenutzte alte Datenblöcke. Betroffene UV-Layouts und Malschichten bilden eine gemeinsame Transaktion.
- **Rollback** löscht die neuen Datenblöcke und Staging-Dateien und stellt die gesicherten Facetten wieder her. Andere Assets und Handarbeit anderswo bleiben unberührt; Referenzen im Namespace der KI bleiben gültig.
- **`vb.finalize`.** Standardmäßig bleiben bereits freigegebene Schritte erhalten. Mit `atomic=True` bleiben alle Änderungen des Laufs bis zum gemeinsamen Abschluss im Staging, auch über mehrere Aufrufe hinweg. Folgeschritte lesen die geprüften Zwischenstände. Bei Fehler, Konflikt oder Abbruch bleibt der zuvor veröffentlichte Stand erhalten. Das Ende eines Wartebudgets ist kein Abbruch. Zwischenstände liegen in einer versteckten, markierten Staging-Collection; speichert jemand zwischendurch, werden sie beim Laden über den Ledger erkannt und fortgesetzt oder verworfen, nie als veröffentlichter Stand behandelt.
- **Verlauf je Asset**: begrenzte Anzahl Facetten-Sicherungen und Dateiversionen je Schritt; `vb.rollback('#Crate', to='unwrap')` betrifft nur dieses Asset.
- **Kosten**: Ziel unter 50 ms Overhead je Prop-Schritt; in Etappe 1 an einer schweren Szene (Millionen Polygone, 4K/8K-Bilder) gemessen. Ganze-Datei-Schnappschüsse (bestehende Checkpoints) bleiben für Undo und benannte Checkpoints, nicht für Schritt-Transaktionen.

## 15. Herkunft und Schutz manueller Änderungen

- **Herkunft** je Ausgabe: Schritt, Parameter, Eingabeschlüssel, Fingerabdruck. Modifier tragen keine Custom Properties; ihre Herkunft steht am Objekt, geschlüsselt über `Modifier.persistent_uid` (in 5.2 vorhanden; für ältere Versionen Rückfall über Name plus Typ).
- **Wer hat geändert**: Änderungen außerhalb eines VibeBlend-Aufrufs (Depsgraph-Updates ohne laufenden Aufruf) gelten als **menschlich**, Änderungen durch rohen Code der KI als **KI**. Änderungen **unbekannter Herkunft** (z. B. in einer anderen Blender-Instanz oder zwischen zwei Sitzungen, erkannt beim Laden) gelten als menschlich, also geschützt. Der Status zeigt das.
- **Regeln je Art der Änderung**:

| Änderung | Verhalten |
|---|---|
| Parameter eines VibeBlend-Modifiers (z. B. Bevel-Breite) | wird als ausdrücklicher Schritt-Parameter übernommen (ersetzt die Größenregel für dieses Objekt) |
| Geometrie oder UVs einer erzeugten Ausgabe | Ausgabe bleibt, Zustand `edited`; Wege: `force`, `adopt`, Übertragung |
| Gemalte Pixel | Ebenen sind an die UV-Version gebunden. Direkte Änderungen an fertigen Maps bleiben als `edited` geschützt. Bei Layoutwechsel gilt Abschnitt 11. |
| Manuelle Bauteile mit Konventionsnamen (`_high`, `_low`, `_cage`, `_LOD1…`, `UCX_…`, `…-col`, `SOCKET_…`) | ersetzen die Automatik (verfasster Schritt) |

- **`force`** kann KI-Änderungen überschreiben. Für menschliche Änderungen muss das betroffene Objekt ausdrücklich genannt werden, etwa `force=['SM_Crate_LOD1']`. Der Eingriff ist umkehrbar. Die Freigabe zur Geometrieänderung hebt den Schutz bemalter Flächen aus Abschnitt 11 nicht auf.
- **`adopt(x)`** friert eine bearbeitete Ausgabe ein: Sie wird zur verfassten Eingabe (z. B. manuelles `_low`); spätere Änderungen davor melden `frozen` statt sie zu überschreiben. Für UV-Korrekturen gibt es die **Übertragung** auf neu erzeugte Geometrie als Alternative.
- **Nie löschen, was VibeBlend nicht gehört.**

## 16. Iterative visuelle Qualitätskontrolle

- **`vb.qa(target, fix='safe', max_iter=3)`**: führt die Prüfungen aus, die für den Stand gelten, und liefert Befunde mit **stabiler ID**, Ort (Teil, Insel, Kante, Bildregion), Ursache, Korrektur.
- **Korrekturen sind Parameteränderungen.** Jede Korrektur aktualisiert einen Parameter, etwa Cage-Abstand, Rand, Texeldichte oder Pivot. Nur betroffene Schritte und ihre Abhängigen laufen erneut. `fix='safe'` darf geschützte Inhalte weder überschreiben noch eigenständig auf ein geändertes UV-Layout übertragen. Ein ungelöster Konflikt beendet die Korrekturschleife mit Angabe der betroffenen Ebene.
- **Konvergenz**: Korrekturen weiter vorne in der Pipeline zuerst, mit Kostenschätzung (ein Unwrap-Fix macht Bakes neu); Zielgröße ist die gewichtete Summe der Befunde, die je Runde sinken muss; Zustands-Hashes erkennen Schleifen; eine Korrektur wird nie durch ihre Umkehrung beantwortet; Abbruch bei Stillstand.
- **Verzicht**: `vb.qa_waive(id, reason)` markiert absichtliche Abweichungen; sie erscheinen nicht mehr als Problem.
- **Ausgabe als Änderung**: Folgeläufe melden nur `new / fixed / left`. Sauber: eine Zeile.
- **Prüfungen ohne Render**: Topologie, Transformationen und Pivot, UVs (Überlappungen außer gewollter Spiegelung, außerhalb der Kacheln, Rand, Ausnutzung, Dichte und Streuung, harte Kanten ohne Naht), Shading (Normalen-Abweichung auf ebenen Flächen, flach schattierte Rundungen), Silhouettenfehler, Budget, Benennung, fehlende Kollision/LODs, Plausibilität der Größe, **PBR-Validierung** (Albedo-Bereich, Metallic binär, Rauheit nicht einheitlich, Farbräume), **sichtbare Nähte** (Farbsprung über UV-Nähte).
- **Prüfungen mit Render** (isolierte Szene, GPU, kleine Auflösung, gecacht): **Bake-Vergleich** Low+Maps gegen High aus mehreren Blickwinkeln unter gleichem Licht, Abweichungen über ID-Pass auf Teil und Insel zurückgeführt (Welligkeit, Verzerrung, zu kleiner Cage); Fehlstrahlen; Belichtung und Lesbarkeit.
- **Bilder gezielt**: `vb.qa_view(id)` = kleiner Ausschnitt der Problemstelle mit Markierung; **Prüfbogen** (`view` Modus `qa`) = Beauty, Drahtgitter, UV mit Dichte-Farbskala, Normal/Bake-Abweichung in einem Bild, für Meilensteine.
- **Kalibrierung Pflicht**: jede Schwellwert-Prüfung an synthetischen guten und schlechten Fällen **und** an einem Korpus echter Assets zur Messung der Fehlalarmrate: spielfertige CC0-Assets (z. B. Kenney, Quaternius) für die Spiele-Prüfungen, Poly-Haven-Modelle für Material und Darstellung. GPU- und CPU-Renders dürfen sich leicht unterscheiden; Vergleiche arbeiten mit Toleranzen.
- **Gestaltung**: Formsprache, Proportionen, Detailverteilung und Abnutzungslogik deckt eine Checkliste ab, die die KI am Prüfbogen abarbeitet; messbare Hilfsgrößen kommen als Hinweise.

## 17. Engines

### Dateien und Import

| Ziel | Dateien und Zuordnung |
|---|---|
| Unreal | Eine Basis-FBX je separat importiertem Render-Mesh. Die Datei enthält dessen eigene Kollisionskörper und Sockets. Jede zusätzliche LOD-Stufe liegt in einer eigenen FBX. Texturen liegen daneben. |
| Godot | GLB mit Y-up, eingebetteten Texturen, einem Bild für ORM und Kollisions-Suffixen. Ein Post-Import-Skript ordnet manuelle LODs zu und legt Sockets als Marker an. |

[Epics Dokumentation zur FBX-Pipeline](https://dev.epicgames.com/documentation/en-us/unreal-engine/fbx-static-mesh-pipeline-in-unreal-engine) beschreibt die Einschränkungen beim gemeinsamen Import mehrerer Meshes mit eigener Kollision oder eigenen Sockets. VibeBlend verwendet die Aufteilung auch für einfache Unreal-Exporte, damit die Zuordnung bei einer späteren Ergänzung erhalten bleibt.

- **Unreal.** Die Basis-FBX enthält genau ein Render-Mesh mit Glättung, Tangenten und korrekten Einheiten, ohne Leaf-Bones. Kollisionskörper tragen den endgültigen Mesh-Namen, etwa `UCX_SM_Crate_Lid_00` in `SM_Crate_Lid.fbx`. Sockets tragen sprechende, je Mesh eindeutige Namen nach dem Präfix, etwa `SOCKET_Hinge`, weil Unreal den Socket-Namen aus dem Teil hinter `SOCKET_` bildet (Verhalten wird in Etappe 1b gegen Unreal 5.9 geprüft). Geometrie, LODs, Kollision und Sockets beziehen sich auf denselben lokalen Pivot.
- **Manifest.** Je Ziel und Mesh-UID stehen Dateipfade und Hashes, Pivot, Einbautransformation, Baugruppe, Kollision, Sockets, LOD-Dateien mit Umschaltgrößen und Materialzuordnung im Manifest. Die Namen müssen auch nach der Bereinigung für das Zielsystem eindeutig sein.
- **Reimport nach jedem Export.** Maße, Dreiecke, Slots, UV-Kanäle, Kollision, Sockets und LODs je Mesh prüfen. Normalen und Tangenten direkt aus den Dateien lesen (FBX-Parser von Blender bzw. JSON- und Binärdaten der GLB), in dasselbe Koordinatensystem bringen und je Dreiecksecke mit dem Bake-Mesh vergleichen. Dabei das Vorzeichen der Bitangente berücksichtigen, insbesondere bei gespiegelten UVs.
- **Unreal-Import-Skript.** `vibeblend ue-import <export_dir> --project <uproject>` oder ein Aufruf im Editor importiert jede Basis-FBX einzeln. Das Skript ordnet LOD-Slots und Umschaltgrößen zu, richtet Normal-Kompression und lineares ORM ein und übernimmt die Normal-Map ohne weiteren Grünkanal-Flip. Es erzeugt beim ersten Lauf das Master-Material und je Asset die benötigten Material-Instanzen. Bei Nanite aktiviert es Explicit Tangents.

### Abnahme in der Engine

`engine_verify` läuft auf Abruf in einem dauerhaften Testprojekt je Engine. Der Shader-Cache bleibt zwischen Läufen erhalten. Unreal prüft die Metadaten per Editor-Python, Godot per Import und Skript. Bei Godot werden Forward+ und Mobile getrennt ausgewiesen. Ein Desktop-Test im Mobile-Renderer belegt keine Ausführung auf einem Android-Gerät.

| Prüfung | Nachweis |
|---|---|
| `meta` | Ohne Fenster die importierten Meshes und Materialien gegen das Manifest prüfen. Dazu gehören Maße, Achsen, Pivot, Kollision, Sockets und LODs je Mesh sowie Texturzuordnung, sRGB, Kompression, Kanalbelegung und Tangenten-Importmodus. |
| `material` | Das Asset mit genau dem Material und den Instanzparametern rendern, die beim regulären Import zugewiesen wurden. Feste Kamera, festgelegte Lichtvarianten und feste Belichtung ohne Nachbearbeitung verwenden. **Für jedes Asset** über Lichtunterschiede prüfen, die vom Renderer weitgehend unabhängig sind: je zwei Renders mit Streiflicht aus entgegengesetzten Richtungen in Engine und Blender; in Bereichen mit Normal-Map muss das Vorzeichen der Differenz übereinstimmen (erkennt gekippten Grünkanal und abgetrennten Normal-Eingang); dazu Helligkeitsverhältnisse je Materialregion (BaseColor, Farbraum) und das Glanzverhalten unter einer Umgebung (Rauheit, Metallic). Bei der Testkiste zusätzlich gegen unabhängige Referenzmerkmale wie Logo-Position, Schattierung und Richtung einer Vertiefung; sie dient zum Eichen der allgemeinen Prüfung. |
| `channels` | Für die Diagnose ein Ersatzmaterial mit den importierten Texturen und Tangenten einsetzen. BaseColor, Weltnormale, Rauheit, Metallic und AO einzeln mit Blender-Referenzpässen vergleichen. Nur Innenpixel auswerten und die Silhouette separat prüfen. |

Die Referenz verwendet das ursprüngliche Material und die Arbeitsmaps vor der Zielkonvertierung. Sie darf keine Kanalzuordnung oder Flip-Einstellung vom zu prüfenden Adapter übernehmen. Die Toleranzen werden je Renderer und Kompression kalibriert (Abschnitt 16). Ein korrekter Kanalpass kann ein falsch verdrahtetes Spielmaterial nicht freigeben.

Je Prüfung speichert das Manifest `pass`, `fail`, `skipped` mit Grund oder `not_run`. Ein Asset gilt für die gewählte Engine und den Renderer als **vollständig geprüft**, wenn alle drei Prüfungen für denselben aktuellen Stand `pass` melden. Ein fehlender Render lässt die Darstellungsprüfung offen.

Unreal soll ohne sichtbares Fenster rendern. Etappe 1 prüft ein Commandlet mit `-AllowCommandletRendering` oder einen Editor mit Startskript. Für Godot ist ein nicht fokussierbares Fenster außerhalb des sichtbaren Bereichs vorgesehen. Fensterläufe erfolgen nur auf Abruf und nie, während ein Vollbildprogramm läuft. Ist das nicht störungsfrei möglich, erhalten die Renderprüfungen `skipped`. Die Metadatenprüfung läuft unabhängig davon.

## 18. Lange Läufe

Eine Map kann das Bridge-Timeout allein überschreiten. Deshalb läuft ein langer Bake in einem **separaten Blender-Prozess ohne Oberfläche**. Der steuernde Prozess beantwortet Statusanfragen auch während eines blockierenden Bake-Aufrufs. Zusätzliche MCP-Tools sind dafür nicht erforderlich.

Damit kleine Bakes nicht jedes Mal mehrere Sekunden Startzeit kosten (Blender-Start, Daten laden, GPU-Geräte einrichten), ist dieser Prozess ein **dauerhafter Bake-Worker je Sitzung**: Er startet beim ersten Auftrag, nimmt weitere Aufträge nacheinander an und beendet sich nach einer Leerlaufzeit. Stürzt er ab, startet der nächste Auftrag einen neuen. Am Auftragsmodell unten ändert das nichts.

1. **Start.** `vb.bake(target, budget_s=…)` oder `vb.finalize(target, budget_s=…)` legt einen Auftrag mit ID, Asset-UID, Eingabeschlüssel und Staging-Verzeichnis an. Der Hintergrundprozess liest eine isolierte Kopie der benötigten Daten und schreibt ausschließlich ins Staging. Pro Asset ist nur ein schreibender Auftrag aktiv.
2. **Warten und Fortsetzen.** `budget_s` begrenzt die Wartezeit je Aufruf. Das Standardbudget liegt unter dem Bridge-Timeout. Nach Ablauf kommt eine Zeile mit ID, aktuellem Durchgang und Anzahl geprüfter Einheiten zurück. Der Bake läuft weiter. Ein erneuter Aufruf mit gleichem Ziel, Eingabeschlüssel und Transaktionsmodus setzt denselben Lauf fort. Das Wartebudget darf sich ändern. Ein widersprechender Aufruf meldet `conflict`.
3. **Status.** `vb.status(target)` und `inspect pipeline:Crate` lesen den Ledger. Ein Beispiel ist `job 42 running · bake AO/body · 2/6 complete`. Der steuernde Prozess prüft, ob der Hintergrundprozess lebt, und liefert regelmäßig ein Lebenszeichen. Den Zeitpunkt des letzten belegten Fortschritts zeigt er separat. Während eines unteilbaren Durchgangs bleibt der Zähler unverändert.
4. **Freigabe.** Fertige Einheiten einschließlich Hash im Ledger registrieren. Sobald der Auftrag auf `ready` steht, prüft der wartende oder der nächste fortsetzende Aufruf Eingaben, Ausgaben und Schreibmenge erneut (Abschnitt 14). Änderungen während des Laufs führen zu `conflict`. Nur ein erfolgreicher Tausch ergibt `done`. Bei `atomic=True` gilt das für den gesamten Lauf.
5. **Abbruch und Ausfall.** `vb.cancel(job_id)` stoppt den Auftrag und verhindert eine spätere Freigabe. Bei Prozessabsturz oder Überschreiten eines gesonderten Laufzeitlimits lautet der Status `failed`. Unvollständige Dateien verwerfen. Nach einem Ausfall darf ein erneuter Lauf nur vollständig geprüfte Einheiten mit passendem Schlüssel und Datei-Hash wiederverwenden.

Der Ledger unterscheidet `queued`, `running`, `ready`, `done`, `conflict`, `cancelled` und `failed`. Nach Wiederverbindung wird zuerst der laufende Auftrag abgeglichen. Wiederholte Aufrufe zur selben ID dürfen weder einen zweiten Bake noch einen zweiten Tausch auslösen. LODs bleiben je Stufe fortsetzbar. Der Hintergrundprozess kann mit niedriger Priorität laufen.

## 19. Fundament: Windows und Geschwindigkeit

- **GPU automatisch**: bestes Cycles-Backend (OptiX > CUDA > HIP > oneAPI > Metal), GPU-Geräte aktiv für Renders, Bakes und Prüf-Renders, headless und GUI; `VIBEBLEND_GPU=0` schaltet ab; `vb.engine(gpu=…)` richtet das Backend wirklich ein (heute rendert `cycles.device='GPU'` mit `--factory-startup` still auf der CPU).
- **Blender finden unter Windows**: Registry-Zuordnung `.blend`, `Blender*`-Ordner in Laufwerkswurzeln, Steam-Bibliotheken auf allen Laufwerken.
- **Plugin-Start unter Windows** (heute `python3` = Store-Verknüpfung): muss auf Windows, macOS und Linux starten.
- **Portabler Absturz-Test.**
- **Inkrementell**: unveränderte Schritte laufen nicht neu, Prüf-Renders werden gecacht.

## 20. Token-Budgets und Lernbarkeit

Zielwerte, im Benchmark gemessen (Text ≈ Zeichen/4):

| Ausgabe | Ziel |
|---|---|
| Einzelschritt oder Auftragsstatus | 1 Zeile (≤ 40 Tokens) |
| `vb.finalize` ohne Änderung | 1 Zeile |
| `vb.finalize` voller Lauf | ≤ 15 Zeilen (≤ 300 Tokens) |
| `inspect pipeline` | ≤ 1 Zeile je Schritt, aufgefächerte zusammengefasst (≤ 250 Tokens) |
| `vb.qa` sauber / mit Befunden | 1 Zeile / ≤ 12 Zeilen (≤ 350 Tokens), Folgeläufe nur Änderungen |
| Beispiel-Asset Grobform bis geprüfter Export, alle Tool-Ausgaben ohne Bilder | ≤ 3 000 Tokens |
| Bilder je Asset im Normalfall | ≤ 2 Prüfbögen (je ≈ 500 Tokens) plus gezielte Ausschnitte (je ≈ 90 Tokens) |
| Skill-Ergänzung / `game-assets.md` | ≤ 400 / ≤ 3 000 Tokens |

Hilfe, Parameter-Schema und „did you mean“ kommen aus dem Schritt-Register, damit die KI die API aus der laufenden Version lernt statt aus langer Doku.

## 21. Wissen für das Modell

- Referenz `skills/blender/reference/game-assets.md` (Größe begrenzt, siehe oben): Ablauf, drei Wege, Status und Schritte, Budgets, Engine-Konventionen, Gestaltungs-Checkliste, typische Fehler. Tabellen werden aus dem Code erzeugt.
- `SKILL.md`: kurzer Abschnitt mit Ablauf und Befehlen; Beschreibung nennt Spiele-Assets.
- Die Referenz erklärt auch die gewollten Stopps: Nach dem Bemalen hält jede Änderung, die das UV-Layout ändert, die Pipeline mit `conflict` an, bis `paint='transfer'` freigegeben wird. Das ist kein Fehler.
- `agents/blender-builder.md` erläutert Status, Fortsetzen langer Läufe, QA bis zur Freigabe oder einem Konflikt sowie Prüfbögen an Meilensteinen. Der Bericht enthält Exportpfade und offene oder übersprungene Prüfungen je Ziel.

## 22. Erweiterbarkeit

- **Asset-Arten** `organic_prop`, `character` registrieren eigene Graphen und nutzen Unwrap, Bake, Texture, Export, QA, Transaktionen, Ledger und Schutz wieder.
- **Verfasste Schritte** tragen Sculpt (High-Poly-Quelle), manuelle Retopologie, Gewichte und Animation: Sie werden nicht regeneriert, sondern geprüft und registriert.
- **Übertragungen** führen verfasste Daten mit, wenn sich Geometrie ändert (Gewichte, UVs, Shape Keys).
- **Abhängigkeiten zwischen Assets** tragen gemeinsame Skelette, Materialien und Trim-Sheets.
- **Neue Prüfbereiche**: Retopologie (Pole, Kantenfluss an Gelenken, Quad-Anteil), Rig (Hierarchie, Benennung, Rollwinkel), Skinning (normierte Gewichte, Einflüsse je Vertex, Verformung in Extremposen per Render-Vergleich), Animation (Fußgleiten, Root Motion, nahtlose Schleifen).
- **Engine-Adapter** erweitern um Skelett-Benennung, Animationssequenzen, `SK_`/`A_`-Konventionen.
- Schema-Version der Konfiguration für Migrationen.

## 23. Nachweis

- Tests headless für Kern (Schattenbau und Rollback inkl. Dateien, UIDs und Kopien, Fingerabdrücke, Zustände, Ledger-Abgleich nach Undo und Laden, Schutzregeln), jeden Schritt, jede Prüfung (anschlagend und still), QA-Konvergenz (inklusive absichtlich gegenläufiger Befunde), `vb.finalize` mit Wartebudget und Wiederaufnahme.
- **Determinismus-Test**: zweimal laufen lassen, gleiche Eingabeschlüssel und gleiche Geometrie; Bilder im Toleranzvergleich.
- **Leistungs-Test** der Transaktionen an einer schweren Szene (Etappe 1).
- **Engine-Tests auf Abruf** über `VIBEBLEND_UE` und `VIBEBLEND_GODOT`. Die Testkiste und absichtlich fehlerhafte Varianten durchlaufen die Prüfungen aus Abschnitt 17. Der Bericht nennt Engine-Version, Renderer und offene Tests.
- **Beispiel-Assets**: je eines in `midpoly`, `bevelbake` und `highlow`, per Skript von Grobform bis Export für beide Engines.
- **Benchmark**: Token-Budgets aus Abschnitt 20, Laufzeit Grobform bis geprüfter Export, inkrementeller Lauf, GPU gegen CPU.
- **GUI-Verhalten** (ein Undo-Schritt je VibeBlend-Schritt) lässt sich nicht ohne Fenster auf einem echten Desktop testen; es wird als „ungeprüft“ dokumentiert und in `docs/auf-dem-pc.md` zum Ausprobieren genannt.
- **Look-Abnahme durch einen Menschen** nach Etappe 3 (Geometrie und Bakes) und Etappe 4 (Materialien). Zum Abschluss gibt es Beauty-Renders.

### Testkiste ab Etappe 1

`Crate` hat zwei starre Baugruppen. Korpus und metallener Beschlag bilden `SM_Crate_Body`. `SM_Crate_Lid` dreht sich um einen Pivot am Scharnier. Beide Meshes haben je einen unterscheidbaren Kollisionskörper und einen Socket und teilen sich einen Atlas. Auf der Vorderseite sitzen ein gemaltes, außermittiges Pfeillogo und eine asymmetrische Vertiefung in der Normal-Map. Eine UV-Insel ist gespiegelt. Im Test dreht sich der Deckel um 90°. Das Prop benötigt kein Rig.

Die geplante Konfiguration trennt Beweglichkeit und Exportaufteilung. Die Namen im Beispiel werden beim Planen zu UIDs aufgelöst.

```python
vb.asset(
    "#Crate",
    rigid_groups={"body": ["Body", "Bracket"], "lid": ["Lid"]},
    merge={"SM_Crate_Body": ["Body", "Bracket"], "SM_Crate_Lid": ["Lid"]},
)
vb.plan("#Crate")
```

Etappe 1 verwendet ein kleines, vorbereitetes Modell mit Referenztexturen, zwei UV-Layouts und passend bemalten Ebenen. Ein festes Skript im Testordner erzeugt Modell, Texturen, Layouts und Ebenen deterministisch, sodass der Test ohne Handarbeit reproduzierbar ist. So lassen sich Export und Darstellung bereits prüfen, bevor die automatische Erzeugung aller Maps, Pivots oder Kollisionen fertig ist. Die erwarteten Positionen, Richtungen und Zuordnungen sind im Test unabhängig vom Exporter hinterlegt.

| Test | Erwartetes Ergebnis | Etappe |
|---|---|---|
| Kiste geschlossen und geöffnet | Die AO-Map zeigt die Abdunkelung am festen Beschlag. Ohne Beschlag ist die Referenzstelle heller. Das Öffnen des Deckels verändert die Korpus-AO nicht. Im Spielmaterial bleibt kein Abdruck des Deckels zurück. | 1 |
| Zwei Meshes im Engine-Import | Unreal importiert zwei separate Basis-FBX-Dateien. In beiden Engines folgen Pivot, Kollision und Socket jeweils dem richtigen Teil. Die Testszene prüft dies auch bei geöffnetem Deckel. | 1 |
| Spielmaterial unter wechselndem Streiflicht | Logo und Vertiefung sitzen an den Referenzstellen. Je eine Variante mit invertiertem Grünkanal und mit abgetrenntem Normal-Eingang muss bei `material` durchfallen, selbst wenn Metadaten oder Kanalpässe plausibel sind. | 1 |
| Eine bemalte Insel verschieben und drehen | Die alte Ebene führt zu `conflict`. Veröffentlichte Dateien und Ebenen bleiben unverändert. Mit der zum zweiten Layout passenden Referenzebene beide Engines erneut prüfen. Ab Etappe 4 denselben Test mit übertragener Ebene durchführen. Lage und Orientierung des Logos auf der Oberfläche bleiben erhalten. | 1, 4 |
| Eine Map dauert länger als das Bridge-Timeout | Mit künstlich verkürztem Timeout Status während der Map abrufen. Wiederholen startet keinen zweiten Prozess. Abbruch, Prozessausfall und zwischenzeitliche Handarbeit verhindern den Tausch. Unveränderte Eingaben erlauben genau eine Freigabe. | 1, 6 |
| Inkrementeller Lauf | Elterntransformation, Naht, Modifier, Materialverbindung und ungespeicherte Pixel einzeln ändern. Betroffene Schritte verlieren `done`. Unabhängige Ergebnisse und reine Auswahlwechsel lösen keinen neuen Bake aus. | 1–4 |
| Orthografische Kamera | Bei 1080 Pixeln und 6 m sichtbarer Höhe bleiben 180 px/m bei jeder Kameradistanz erhalten. Bei 3 m sind es 360 px/m. Der Bedeutungsfaktor ist im Test 1. | 2 |
| Gemischte Bake-Wege im selben Atlas | Projektion und Selbst-Bake erhalten die benachbarten Inseln. Die AO folgt den Baugruppen. Verschobene Paare verändern die Höhenmaske nicht. | 3 |
| Geschützte Bemalung und Rollback | Eine mehrdeutige Übertragung sowie `fix='safe'` und `force` ohne Übertragungsfreigabe lassen die alte Ebene intakt. Ein Rollback nach erfolgreicher Übertragung stellt UVs und Ebenen gemeinsam wieder her. | 4 |
| Vollständige Engine-Prüfung | Vertauschte ORM-Kanäle, falsche Socket-Zuordnung und ein Fehler nur im Spielmaterial werden erkannt. Ohne aktuellen Render oder nach Änderung von Datei oder Material bleibt die Abnahme offen. | 5 |
| `atomic=True` über mehrere Aufrufe | Nach Budgetende und einem Fehler in einem späteren Schritt bleibt der ursprüngliche Stand einschließlich Dateien erhalten. Im Erfolgsfall wird der Lauf genau einmal freigegeben. | 6 |

## 24. Etappen

Die Testkiste bleibt über alle sechs Etappen gleich. In Etappe 1 werden einzelne Bauteile und Maps vorgegeben. Spätere Etappen ersetzen sie schrittweise durch die regulären VibeBlend-Schritte.

1. **Durchgehender Test mit der Kiste**, in zwei Teilen mit je eigenem Commit und Testlauf:
   - **1a Blender-Seite.** GPU, Windows-Suche, Plugin-Start, Absturz-Test und Pipeline-Kern einschließlich Ledger und Transaktionen aufbauen. `plan` → `hardsurface` (midpoly) → `freeze` → einfaches `unwrap` mit UV-Versionsprüfung → AO je Baugruppe als Hintergrundauftrag im Bake-Worker → `merge` je Baugruppe → FBX/GLB → Reimport. Transaktionskosten und Timeout-Verhalten messen.
   - **1b Engine-Seite.** Mit einfachen Importskripten in beiden Testprojekten Metadaten und tatsächliche Materialien prüfen (allgemeine Lichtunterschieds-Prüfung, an der Testkiste geeicht). Den Test mit dem zweiten vorbereiteten UV-Layout wiederholen. Unreal-Offscreen-Rendering, Socket-Benennung und störungsfreien Godot-Fensterlauf prüfen.
2. **Geometrie.** `pivot`, `highpoly`, `lowpoly`, Paarung, `bevelbake`, vollständiges `unwrap`, Perspektiv- und Orthoprofile umsetzen. Prüfungen ohne Render, Schutzregeln für Geometrie und UVs, `adopt`, `force` und UV-Übertragung ergänzen.
3. **Bakes und QA.** Alle Maps, gemischte Bake-Wege, Supersampling, Fehlstrahlen, Bake-Vergleich mit Rückführung auf Teil und Insel, QA-Korrekturen, Konvergenz, Prüfbogen und Kalibrierung am Korpus umsetzen. **Look-Abnahme 1.**
4. **Texturierung.** Material-Presets, Slot-Zuordnung, Textursets, Malschichten mit geprüfter Übertragung, PBR-Validierung und Nahtprüfung umsetzen. Testkiste mit neu gepackten UVs und übertragenem Logo in beiden Engines prüfen. **Look-Abnahme 2.**
5. **Engine-Adapter.** LODs, Kollision, Export und beide Import-Skripte vervollständigen. Metadaten, Spielmaterial und Kanalpässe je Renderer kalibrieren. Die vorbereiteten Zuordnungen der Testkiste durch die normalen Importwege ersetzen.
6. **Abschluss.** `finalize` mit Wartebudget, Wiederaufnahme und optionalem Rollback des gesamten Laufs integrieren. Skill, Referenz, Agent, Benchmarks, Beispiel-Assets, README und CHANGELOG fertigstellen.

Jede Etappe endet mit einem Commit und bestandenen automatisierten Tests für den implementierten Umfang. Ausstehende Engine- und GUI-Läufe werden einzeln aufgeführt. Die zugehörige Abnahme bleibt bis zum erfolgreichen Test offen.

## 25. Dem Builder überlassen

- Algorithmen (Nähte, Packen, Überlappung, Decimate-Schutz, Cage-Abstand, Dilation, Vergleicher), solange Laufzeit-, Token- und Kalibrierungsziele halten.
- Werte und Liste der Smart-Material-Presets, Plattform- und Kameraprofile (an einer Stelle im Code).
- Versionsabhängige Exporter- und Engine-Parameter innerhalb der Dateiregeln und Abnahmekriterien aus Abschnitt 17.
- Modulaufteilung, Format des Ledgers.

## 26. Entscheidungen beim Entwurf

1. Ein Asset ist eine Collection oder ein Wurzelobjekt mit Kindern; Konfiguration daran; ein Objekt gehört zu genau einem Asset.
2. Erzeugtes liegt in `VB_Generated/<Name>.game`, Arbeits-Meshes ausgeblendet.
3. Scheitert `vb.finalize`, bleiben vorher freigegebene Schritte erhalten. Mit `atomic=True` wird der gesamte Lauf erst nach erfolgreicher Prüfung freigegeben.
4. Die Vorgaben bleiben Unreal ohne Nanite, Plattform `pc_high`, Kamera `first_person`, Bedeutung `standard` und Bake-Weg `midpoly`. Das Profil `ortho_2_5d` ist optional.
5. Unreal erhält eine Basis-FBX je Render-Mesh und separate LOD-Dateien. Godot erhält GLB und ein Post-Import-Skript.
6. Die schnelle Metadatenprüfung und die beiden Renderprüfungen haben getrennte Ergebnisse. Nur drei aktuelle, bestandene Tests gelten als vollständige Prüfung für das jeweilige Ziel.
7. Für die Darstellungsprüfung wird je Engine einmal ein dauerhaftes Testprojekt angelegt (im VibeBlend-Cache). Der erste Unreal-Lauf kompiliert Shader und kann einmalig länger dauern und die CPU stark auslasten; er läuft nur auf Abruf.
8. numpy ist für Bake und Texturierung Pflicht.
9. Ein Prop gilt ohne Gruppenangabe als starr. Bewegliche Baugruppen werden ausdrücklich über `rigid_groups` getrennt.
10. Bei geändertem UV-Layout einer bemalten Oberfläche hält die Pipeline an. Eine Übertragung erfordert eine einmalige ausdrückliche Freigabe.
11. Lange Bakes laufen in einem separaten Blender-Prozess. Das Wartebudget steuert die Rückkehr zum Aufrufer. Für den Abbruch gibt es `vb.cancel(job_id)`.
12. Der separate Bake-Prozess ist ein dauerhafter Worker je Sitzung mit Leerlauf-Ende.
13. Etappe 1 wird in 1a (Blender-Seite) und 1b (Engine-Seite) geteilt.

## 27. Prüfungen aus Fassung 3 und Änderungen in Fassung 4

Fassung 3 beruhte auf zwei unabhängigen Prüfungen der Architektur und der technischen Machbarkeit. Die als gemessen markierten Funde stammen aus Blender 5.2.2. Die rechte Spalte gibt die Regeln des aktuellen Entwurfs wieder.

| Fund | Umgang |
|---|---|
| Mehrere Bakes mit Rand im selben Bild überschreiben bereits gebackene Inseln (gemessen) | Anordnung je Map und Baugruppe, getrennte Puffer und einmalige Dilation nach dem Zusammensetzen (10) |
| Rollback über Ganze-Datei-Schnappschuss macht gebackene Bilder schwarz und setzt andere Assets und Handarbeit zurück (gemessen) | Schattenbau und Tausch, Bilder immer als Dateien, Rollback nur der Schreibmenge (10, 14) |
| Umbenennen, Kopien und unvollständig erfasste Abhängigkeiten verfälschen den Status | UIDs, Fingerabdrücke der tatsächlich gelesenen Daten und Prüfung vor der Freigabe (13, 14) |
| Reihenfolge widerspricht Abhängigkeiten (Texturesets vor Zusammenführung bekannt?) | `plan` zuerst, Graph je Teil und Texturset (9) |
| Triangulieren vor Bevel, UVs auf der Quelle: Tangenten passen nicht | Gefrierpunkt: Bake-Mesh einmal erzeugt, gebacken und exportiert wie es ist (9) |
| Fehlstrahlen aus dem Bake-Ergebnis nicht ablesbar (gemessen) | Treffer- und Abdeckungsmaske (10) |
| Viele Maps haben keinen Bake-Typ; DIFFUSE verfälscht Metall-Farben (gemessen) | Emission-Verdrahtung, Materialien auf dem Bake-Mesh (10, 11) |
| Manuelle Änderungen bleiben beim Neuberechnen nur mit gesicherter Zuordnung erhalten | Geschützte Ausgaben, UV-Version je Malschicht, Konflikt oder geprüfte Übertragung (11, 15) |
| QA-Schleife kann hin und her pendeln | Korrekturen als Parameter, vorne zuerst, Zielgröße, Schleifenerkennung, Verzicht, stabile IDs (16) |
| Bestehende Diffs und Doktor würden mit erzeugten Objekten fluten und Fehlalarm geben | Sammelzeile, Ausschluss, isolierte Prüf-Szene (7) |
| Schon eine einzelne Map kann das Bridge-Timeout überschreiten | Hintergrundprozess, Status während des Bakes, Abbruch und Wiederaufnahme (18) |
| Zustand nach Laden, Undo, ungespeicherter Datei unklar | Ledger neben der Datei, Abgleich nach Laden/Undo/Restore (13) |
| Die schwierigsten Integrationsfehler werden spät sichtbar | Testkiste mit Beschlag, beweglichem Deckel, Logo und asymmetrischer Normal-Map ab Etappe 1 (23, 24) |
| Engine-Prüfung nur für das Beispiel-Asset | `engine_verify` für jedes Asset auf Abruf (17) |
| Metadaten und Ersatzmaterial können Fehler im Spielmaterial übersehen | Getrennte Prüfungen, unabhängige Referenz und offene Abnahme bei ausgelassenen Renderprüfungen (17) |
| Mehrere Unreal-Meshes in einer FBX können Kollisions- und Socket-Zuordnungen verlieren | Eine Basis-FBX je Render-Mesh, Prüfung der Zuordnung je UID (17) |
| Automatisches High-Poly schwieriger als beschrieben | Weg `bevelbake` ohne High-Poly, automatisches High-Poly als „best effort“ (9) |
| Reimport kann Tangenten nicht vergleichen (gemessen) | Dateien direkt lesen (17) |
| Erweiterbarkeit hält nicht für verfasste Daten (Sculpt, Gewichte, Animation) | verfasste Schritte, Übertragungen, Abhängigkeiten zwischen Assets im Kern (7, 22) |
| Mindestdistanz überschätzt die nötige Texeldichte und ist für eine orthografische Kamera ungeeignet | Typische Nahdistanz bei Perspektive, sichtbare Bildhöhe bei Orthografie, erreichte Dichte berichten (12) |
| Supersampling dunkelt Inselränder ab, 8K-Float-Maps belegen 1 GiB | abdeckungsgewichtetes Verkleinern, Dilation danach, eine Map im Speicher, numpy (5, 10) |
| Token-Ziel ohne Zahlen | Budgets in Abschnitt 20, im Benchmark gemessen |
| (4.1) AO in Einbaulage trifft bei High/Low fremde High-Polys | AO aufs High-Poly (Farbattribut), dann isolierte Projektion (10) |
| (4.1) `material`-Prüfung ohne Referenz bei beliebigen Assets | Lichtunterschieds-Prüfung, an der Testkiste geeicht (17) |
| (4.1) Startkosten je Bake-Prozess | dauerhafter Bake-Worker (18) |
| (4.1) Etappe 1 sehr groß | Teilung in 1a und 1b (24) |

## 28. Risiken und offene Punkte

- **Etappe 1 prüft** die Transaktionskosten, den zusätzlichen Speicherbedarf und Startaufwand des Bake-Prozesses, Status und Abbruch während einer Map, Unreal-Offscreen-Rendering, den störungsfreien Godot-Fensterlauf und den Plugin-Start unter Windows. Als Rückfall dient `vibeblend setup`.
- **Versionen**: Lokal steht Blender 5.2.2 bereit; 4.2 und 5.3 lokal testbar (pip-`bpy`) klärt der Builder, sonst „nur 5.2 geprüft“ für die neuen Teile. `Modifier.persistent_uid` ist in 4.2 zu prüfen.
- **AAA-Optik** hängt weiter vom Formgefühl der KI ab; Prüfbogen, Checkliste und Look-Abnahmen durch einen Menschen bleiben Teil des Ablaufs.
- **Fehlalarme** der Vergleicher: Kalibrierung an synthetischen Fällen und echtem Korpus ist Pflicht.
- **Grenzen der Übertragung.** Für geänderte Topologie und überlagerte UV-Inseln kann die Zuordnung mehrdeutig sein. Ein sicherer Stopp ist ein zulässiges Ergebnis. Ein falsch platziertes Logo darf nie als erfolgreicher Transfer gelten.
- **Umfang.** Die erste Etappe nutzt vorbereitete Referenzdaten. Erst die späteren Etappen belegen die automatische Erzeugung und Übertragung. Die optische Abnahme und reale Android-Gerätetests bleiben von einem Desktop-Test getrennt.
