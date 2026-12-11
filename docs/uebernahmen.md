# Übernahmen aus anderen Blender-KI-Projekten

Stand 2026-12-09. Drei Recherchen (MCP-Bridges, Agent-Skills, KI-Pipelines für Spiel-Assets) haben rund 40
Repositories und Paper gelesen. Fremder Code wurde nur gelesen, nie ausgeführt. Übernommen werden Ideen. Code nur aus
GPL-3-verträglichen Lizenzen (MIT, Apache-2.0, BSD, GPL-3), mit Herkunftsnotiz.

## Was VibeBlend schon besser macht (nicht verschlechtern)

- automatische Prüfung nach jedem `python`-Aufruf
- Absturz-Wiederherstellung mit Szene
- Ausschnittsbericht als Text
- Node-DSL lesen und schreiben
- Versions-Autofix
- etwa 1,1k feste Tokens: mcp-for-blender hat 7,5k, Blender Lab MCP 4,7k
- render-basierter Bake-Vergleich
- am Korpus geeichte Schwellen
- Texturen mit Abrieb in Metern
- Export nach Unreal und Godot mit Reimport-Prüfung

## Runde 1: übernommen

| # | Idee | Quelle (Lizenz) | Umsetzung |
|---|---|---|---|
| 1 | Review-Blatt: dieselben Ansichten in Farbe und in Clay, mit Rückansicht | elithril/blender-kiln `tools/review_sheet.py` (MIT) | `view='sheet'`: 4 × 2 Kacheln, oben Material, unten Clay; Spalten 3/4 vorn, 3/4 hinten, vorn, oben |
| 2 | Bildbereiche Objekten zuordnen | EL4CTEO/rust-blender-mcp `look.rs`, `measure.rs` (Apache-2.0) | `shading='id'` färbt jedes Objekt eigen und liefert eine Legende mit Farbe und Bildposition; `vb.pick(x, y)` nennt das Objekt unter einem Bildpunkt der letzten Ansicht |
| 3 | Kontaktbogen einer Animation | ahujasid/mcp-for-blender `look(mode="frames")` (GPL-3) | `view='frames'` bzw. `'frames:N'`: N Bilder aus dem Szenenbereich in einem Raster; mit `mode='text'` ein Bewegungsbericht ohne Bild |
| 4 | Kontakt über den Flächenabstand statt über Bounding-Boxen, lose Teilstücke, koplanare Flächen | MartinRapcan/blender-claude-skill `assembly.py`, EL4CTEO/blender-skills `qa_check` (MIT) | Szenen-Doktor: ein Teil in einer Mulde oder einem Loch, das nichts berührt; lose Inseln in einem verbundenen Mesh; gleich gerichtete koplanare Flächen zweier Objekte (Z-Fighting) |
| 5 | Abgleich mit einem Foto oder Konzeptbild | blender-kiln `fidelity_check.py`, majidmanzarpour/blender-game-skills `compose_review.py` (MIT) | `vb.photo_compare(image, …)`: IoU, Versatz, Breite je Höhenband, Farbwerte je Band (Helligkeit nur als Alarm), Überlagerungsbild |
| 6 | MCP-Ressourcen zum @-Erwähnen | mcp-for-blender `server.py` (GPL-3) | `blender://scene`, `blender://object/{name}`, `blender://material/{name}`, `blender://collection/{name}`; dazu ein Budget-Test für die festen Tokens |
| 7 | Frischer Reviewer je Runde mit Stopp-Regel, Iterationsdisziplin, Bestandsliste vor dem Bau, Detailbudget in Pixeln | blender-kiln `review-rounds.md`, luccacerfz/character-factory-skills `character-review`, oh-ashen-one `concept-target-visual-gate` (MIT) | `agents/blender-reviewer.md`, Review-Runden in `agents/blender-builder.md`, Regeln im SKILL |

### Regeln für den Fotoabgleich (aus kiln, gemessen)

- Abweichungen durch die Perspektive des Fotos sind erwartet und werden nie korrigiert.
- Je Runde höchstens die halbe Lücke korrigieren, höchstens 2 Runden Formanpassung ans Foto.
- Helligkeit hängt vom Licht des Fotos ab und ist nur ein Alarm, nie ein Ziel.
- Nie über den Wert hinaus anpassen, den das echte Objekt selbst erreichen würde: Überanpassung ans Foto
  verschlechterte bei kiln den Abgleich mit dem echten Objekt von 0,900 auf 0,849.
- Masken nie je Bild auf die eigene Bounding-Box normieren: Das verdeckte bei LPM 2 % Registrierungsfehler.

### Regeln für Review-Runden (aus kiln und character-factory)

- Der Reviewer sieht nur den Brief, die Referenz und die Bilder, nie Code oder Protokoll. Der Erbauer schrieb bei kiln
  „nichts gefunden“ über Fehler, die ein frischer Reviewer fand.
- Befund je Fehler: Kachel, Ort, blockierend oder Detail.
- Schluss nach zwei Runden in Folge ohne blockierenden Befund. Ein Prop bekommt höchstens 8 Runden.
- Ein Fehler, der nach zwei Korrekturen wiederkommt, heißt: Methode falsch, das Teil anders bauen.
- Ein vorgeschlagener Fix ist eine Hypothese: Wird ein gemessener Wert schlechter, wird er zurückgenommen.

## Nicht übernommen, mit Grund

- **Token je Start** (blenderwright): Prozesse desselben Nutzers dürfen ohnehin alles. Ein Pflicht-Token bräche
  außerdem die HTTP-MCP-Einrichtung ohne Header. Der optionale Token bleibt.
- **Viele Einzelwerkzeuge** (MifBlender mit 741, carlosh7 mit 223 Werkzeugen): Das kostet feste Tokens ohne neue
  Fähigkeit.
- **Feste Kontextkürzung auf 340 Tokens** (frugal-blender-mcp): Die Server-Anweisungen sind für Clients ohne Skill
  das einzige Wissen. Stattdessen sichert ein Budget-Test den heutigen Stand.
- **glTF-BaseColor-Kodierung** (Hinweis aus kiln): VibeBlend schreibt Texturen als PNG-Dateien, der Exporter
  übernimmt sie. Die Kanalpässe von `engine_verify` prüfen eine lineare BaseColor schon.

## Runde 2 (später, braucht GPU-, Fenster- oder Mehrversionsläufe)

- **Natives Headless-Undo** (rust-blender-mcp `ctx.rs`): `bpy.ops.ed.undo_push` funktioniert in Blender 5.2.2 im
  Hintergrundmodus (selbst geprüft). Bei 3000 Objekten kostet ein Schritt 132 ms, der Datei-Schnappschuss 926 ms.
  Muss auf 4.2 bis 5.3 laufen, der Datei-Schnappschuss bleibt als Absturzsicherung.
- **`vb.expect`**: erklärte Erwartungen wie Kontakt, Maß oder Symmetrie, nach jedem Aufruf neu geprüft
  (blender-ai-mcp, Sculta).
- **Benutzeränderungen zwischen zwei Aufrufen** im GUI (mcp-for-blender `UserEditRecorder`). Braucht Fenstertests.
- **Material-Presets an Scans anpassen**: Zufallssuche über die Preset-Parameter mit den `look.*`-Statistiken als
  Verlust (nach VLMaterial `param_search.py`). Adressiert „Referenz verwitterter, grauer“ aus Look-Abnahme 2–4.
- **Render-Aufträge im Hintergrund** (rust `jobs.rs`).
- **Agenten-Benchmark** nach kiln: Poly-Haven-Vorschaubild als Eingabe, das echte Asset als verdeckte Wahrheit,
  gemessen mit `ref_compare`. Kostet API-Läufe; der Hammer taugt nicht dafür, weil er in `real-props.md` steht.
