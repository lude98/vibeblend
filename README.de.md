# VibeBlend: Blender 4.2–5.3 für KI-Vibecoding

**English:** [README.md](README.md)

> **Stand:** 2.0.0 ist noch nicht veröffentlicht; `master` ist der Entwicklungsstand. Was noch offen ist, steht in
> [ROADMAP.md](ROADMAP.md).

**Schneller, besser, tokensparender.** VibeBlend verbindet Claude Code (und alle anderen MCP-Clients wie Claude Desktop, Cursor oder VS Code) mit einem laufenden Blender, mit GUI oder headless im Hintergrund. Es ist für kurze Feedback-Schleifen und minimalen Kontextverbrauch gebaut: Statt riesiger JSON-Dumps und Full-HD-Screenshots bekommt das Modell kompakte Text-Diffs, Node-Graphen als editierbare Kurzsprache und kleine Vorschaubilder.

Keine Abhängigkeiten: nur Python-Standardbibliothek und Blender. Neu in 2.0: [Spiel-Assets](#spiel-assets-vom-modell-zum-engine-export) vom Modell bis zum geprüften Export für Unreal und Godot (`vb.finalize`). In 1.2: Szenen-Doktor mit automatischer Prüfung nach jedem Aufruf (Raum, Licht, Materialien), Absturz- und Hänger-Wiederherstellung. In 1.1: Ausschnitt als Text, Headless-Undo, Poly-Haven-Assets, Add-on-Reload (siehe [CHANGELOG.md](CHANGELOG.md)).

```
Claude Code ──(MCP stdio)──► vibeblend mcp ──┐
Claude Code ──(MCP HTTP)─────────────────────┼──► Blender-Add-on (127.0.0.1:9877)  ← GUI
Shell/Agent ──(CLI: vibeblend py …)──────────┘    oder Headless-Blender (:9878), startet automatisch
```

## Warum?

KI-Modelle scheitern bei Blender meist an denselben Stellen:

| Problem | Lösung in VibeBlend |
|---|---|
| Modelle schreiben Blender-3.x/4.x-Code, der in 5.x kaputt ist | **Versions-Autofix + Hinweise**: veraltete Aufrufe werden automatisch umgeschrieben (`autofix: …`). Die API-Abfrage `api` antwortet live aus der laufenden Version. Dazu kommt eine verifizierte Liste der Änderungen 4.2 → 5.3 (aus RNA-Diffs von fünf Blender-Versionen erzeugt). |
| Szenen-Dumps fressen den Kontext | **Kompakte Szenenübersicht** (~89 % kleiner als ein JSON-Dump derselben Felder). Nach jeder Änderung kommt automatisch ein **Diff** zurück, statt die Szene neu abzufragen. |
| Node-Setups in bpy sind lang und fehleranfällig | **Node-DSL**: Materialien, Geometry Nodes, Compositor und World als knappe, idempotente Textzeilen. Lesen und Schreiben im selben Format. |
| Fehlermeldungen ohne Lösung → Extra-Runden | **Fehler mit Live-Hinweisen**: `Object has: location, …`, gültige Enum-Werte, Operator-Parameter, „did you mean“. |
| Screenshots sind teuer | **Kleine Ansichten** (512 px ≈ 200 Tokens), exakt auf die Objekte gerahmt (Bodenplatten zählen nicht), dazu `quad` mit 4 Ansichten in einem Bild. Ohne GPU gibt es einen automatischen Clay-Render-Fallback. |
| bpy.ops scheitert am Kontext, besonders headless | **`vb`-Helfer** auf Basis der Daten-API: Grad statt Radiant, `'#hex'`-Farben, funktioniert headless. |
| Experimente machen die Szene kaputt | **Undo/Redo auch headless** (automatischer Schnappschuss vor jedem Aufruf, ~3–7 ms bei 45 Objekten) und benannte **Checkpoints**. |
| KI-Code mit Endlosschleife oder Segfault legt Blender lahm, die Szene ist weg | **Absturz- und Hänger-Wiederherstellung**: Die MCP-Bridge startet headless Blender neu, stellt die Szene vom Stand vor dem fehlerhaften Aufruf wieder her und meldet der KI, was passiert ist (statt 15 Minuten Wartezeit oder einer stillschweigend leeren Szene). |
| Bildausschnitt prüfen kostet ein Bild, und das Modell schätzt trotzdem | **Ausschnitt als Text**: welche Objekte im Bild, abgeschnitten (welche Kante), außerhalb oder hinter anderen verdeckt sind (Anteil und Verdecker), Füllgrad, Ränder, Belichtung, konkrete Korrektur. `vb.frame_camera()` ignoriert Bodenplatten. |
| Modelle verrechnen sich räumlich: Objekte schweben, versinken im Boden oder durchdringen sich | **Szenen-Doktor** `inspect check` / `vb.check()`: schwebende, eingesunkene und sich (dreiecksgenau) durchdringende Objekte, auch auf Gelände (Raycast), mehrteilige Modelle als Ganzes, Teile, die nichts berühren (Flächenabstand), lose Teilstücke in einem Mesh, koplanare Flächen zweier Objekte (Z-Fighting), verzerrende Skalierung, fehlendes Licht oder Kamera, Kamera unter dem Boden, exakte Duplikate, Einheitenfehler, jeweils mit Korrektur. Dazu eine **Licht-Abschätzung ohne Render**, kalibriert an Cycles-Renders: zu dunkel oder überbelichtet (mit Faktor), Spots, die am Motiv vorbeizielen, Lampen in Objekten. **Materialien**, die magenta (fehlendes Bild), schwarz (nichts am Output), einfarbig (keine UVs, Abhilfe `vb.uv()`) oder konstant rendern (Textur mit Scale 0, Mapping ohne Eingang, Division durch 0) oder unsichtbar sind (Alpha 0), und Bilder im falschen Farbraum, auch in verschachtelten Node-Gruppen (mit Gruppenpfad). **Normalen**: innen-außen stehende oder gemischt orientierte Meshes (`vb.fix_normals()`), offene Boolean-Cutter. Keyframes außerhalb des Szenenbereichs. Die volle Prüfung schafft 1500 Objekte in unter 1 s. Neue oder verschobene Objekte und neue oder geänderte Materialien werden **nach jedem `python`-Aufruf automatisch** geprüft; eine `check:`-Zeile erscheint nur bei Problemen. |
| Fehler mitten im Skript → beim Wiederholen entstehen Duplikate | Fehler melden die **schon erfolgten Teiländerungen**; neue Objekte, die exakt auf einem bestehenden liegen, werden mit `!overlaps` markiert. |
| Das Modell beurteilt eigene Bilder zu gut | **Reviewer-Agent** `blender-reviewer`: ein frischer Agent je Runde sieht nur Brief, Referenz und das **Review-Blatt** (`view='sheet'`, Farbe und Clay), nie Code oder Protokoll. Er meldet Fehler je Kachel (blockierend oder Detail) und schließt mit `VERDICT:`. Der `blender-builder` stoppt nach zwei sauberen Runden. Mit `vb.photo_compare` geht dasselbe gegen ein Foto. |
| Selbstgebaute Texturen und flaches Licht sehen nach KI aus | **Poly Haven** (CC0) eingebaut: `vb.ph_texture('wood floor', objs=o)` erzeugt ein PBR-Material in echter Kachelgröße ohne UV-Abwicklung, dazu `ph_hdri`, `ph_model`, `ph_search`. |

## Messwerte

Gemessen mit `tools/benchmark.py` gegen Blender 5.3 (headless). Text-Tokens ≈ Zeichen/4, Bild-Tokens ≈ Breite·Höhe/750 (Anthropics Faustformel). „Naiv“ ist das, was eine einfache exec/JSON-Bridge für dieselbe Information liefert. Details: [docs/benchmark.md](docs/benchmark.md).

| Aufgabe | VibeBlend | Naiv | Ersparnis |
|---|---:|---:|---:|
| Szenenübersicht, 45 Objekte | 742 | 6523 | 89 % |
| Eine Änderung verifizieren (Diff statt neu abfragen) | 29 | 764 | 96 % |
| Shader-Graph schreiben (Noise → Ramp → BSDF) | 42 | 191 | 78 % |
| Sichtprüfung 512×288 statt Full-HD-Screenshot | 197 | 1533 | 87 % |
| 4 Ansichten in einem Bild statt 4 Screenshots | 262 | 6132 | 96 % |
| Fehlermeldung (mit Lösungshinweis statt nacktem Traceback) | 40 | 49 | 18 % + meist eine Runde weniger |
| Bildausschnitt prüfen (Textbericht statt Kamerabild 512 px) | 122 | 197 | 38 %, dazu präziser (Kante, Prozent) |
| MCP-Tool-Schemas (6 Tools; Claude Code lädt sie bei Bedarf) | 665 | | |

Latenz (Median, headless, 4 CPU-Kerne ohne GPU): `exec` 1–2 ms, `exec` mit Undo-Schnappschuss, Szenen-Diff und automatischer Prüfung bei 45 Objekten 5–9 ms (je nach Lauf, die VM streut), Szenenübersicht 0,7 ms, Ansicht 512 px ~0,45 s (Cycles-Clay mit schnellem Entrauschen; mit GPU übernimmt Workbench).
Im GUI-Modus (Blender 4.0, Xvfb, Software-OpenGL) liegt ein `exec` bei ~6 ms. Direkt nach Änderungen am Viewport warten Aufrufe auf Blenders eigene Neuzeichnung; mit echter GPU fällt das kaum ins Gewicht.

## Installation

### 1. Python-Paket (CLI + MCP-Server)

```bash
pip install git+https://github.com/lude98/vibeblend
```
Oder isoliert mit [uv](https://docs.astral.sh/uv/):
```bash
uv tool install git+https://github.com/lude98/vibeblend
```
Das installiert die Befehle `vibeblend` und `vibeblend-mcp`. Prüfen:
```bash
vibeblend doctor
```

### 2. Blender-Add-on (für die Arbeit mit der GUI)

Automatisch, ab Blender 4.2:
```bash
vibeblend install-addon
```
Oder manuell: `vibeblend addon-zip ~/vibeblend-addon.zip` und dann in Blender *Bearbeiten → Einstellungen → Get Extensions → ⌄ → Install from Disk…*.

**Update von 1.x:** `vibeblend install-addon` erneut ausführen und Blender neu starten. Ein altes Add-on im Fenster
bleibt sonst stehen; die Bridge meldet dann beim ersten Aufruf `add-on 1.2.0 in this Blender, bridge 2.0.0 …`.
Das Claude-Code-Plugin aktualisieren mit `claude plugin marketplace update vibeblend` und
`claude plugin update vibeblend@vibeblend`.

Nach dem Aktivieren startet der Server automatisch auf `127.0.0.1:9877`. Status, Start/Stopp und Statistik findest du in der 3D-Ansicht in der Seitenleiste (N) unter **VibeBlend**. In den Add-on-Einstellungen lassen sich Port, Autostart, Token und Undo festlegen.

**Ohne GUI** musst du nichts installieren: Findet VibeBlend kein laufendes Blender, startet es automatisch ein Headless-Blender auf Port 9878 (Suchreihenfolge: `VIBEBLEND_BLENDER`, Standardpfade unter macOS, Windows und Linux, unter Windows auch die `.blend`-Zuordnung, `Blender*`-Ordner in Laufwerkswurzeln und alle Steam-Bibliotheken aus `libraryfolders.vdf`, dann `PATH`). Alternativ geht auch ein Python mit dem pip-Paket `bpy` (`VIBEBLEND_PYTHON`).

### 3. Mit dem KI-Client verbinden

**Claude Code als Plugin (empfohlen).** Das bringt MCP-Server, Skill mit 5.x-Wissen und einen Builder-Subagenten mit:
```bash
claude plugin marketplace add lude98/vibeblend
```
```bash
claude plugin install vibeblend@vibeblend
```
Das Plugin startet den Server über das mitgelieferte Skript `skills/blender/scripts/vb` (unter Windows `vb.cmd`), das selbst einen passenden Python-Interpreter sucht. Klappt das nicht, trägt `vibeblend setup` den Server mit dem aktuell laufenden Python bei Claude Code ein (`--print` zeigt nur den Befehl).

**Claude Code manuell.** Variante 1 über stdio (startet bei Bedarf Headless-Blender):
```bash
claude mcp add --transport stdio blender -- vibeblend-mcp
```
Variante 2 direkt per HTTP ins laufende Blender-Add-on, ganz ohne Zusatzprozess:
```bash
claude mcp add --transport http blender http://127.0.0.1:9877/mcp
```

**Andere Clients:** `vibeblend config desktop|cursor|vscode|codex|gemini|opencode|cline` gibt die passende Konfiguration für deine Installation auf stdout aus (Codex: TOML, sonst JSON). Bei Codex, Gemini CLI, OpenCode und Cline steht die Zieldatei auf stderr. `--http` für die direkte Verbindung geht bei allen außer Claude Desktop.

**Ganz ohne MCP:** Agenten mit Shell nutzen einfach die CLI. Das ist die sparsamste Variante, weil keine Tool-Schemas geladen werden:
```bash
vibeblend py <<'EOF'
vb.mesh('monkey', mat=vb.mat('Gold', '#d4a017', metal=1, rough=.25))
vb.studio()
EOF
```
```bash
vibeblend view -v quad -o ansicht.jpg
```

## Die 6 Werkzeuge

| Tool | Zweck |
|---|---|
| `python` | Python im persistenten Namespace (`bpy`, `D`, `C`, `bmesh`, `Vector`, `math`, `vb` …). Liefert Ausgabe, Wert des letzten Ausdrucks und einen Szenen-Diff. Fehler kommen mit Live-Hinweisen, veraltete API wird automatisch korrigiert. |
| `scene` | Kompakte Übersicht nach Collections, filterbar (`MESH`, `Baum*`, `#Requisiten`), mit Detailstufe 0–2. |
| `inspect` | Details zu Objekt, Material, Node-Gruppe (`mat:Name`, `ng:Name`, als DSL), `render`/`eevee`/`cycles`/`compositor` oder beliebigen Python-Ausdrücken. `check` startet den Szenen-Doktor (`check:Name` für einzelne Objekte). |
| `api` | Live-API der laufenden Version: `Object.location`, `Light ?shadow`, `bpy.ops.mesh.bevel`, `node Principled` (Sockets + Defaults), `modifier BEVEL`, `?suchwort`. |
| `view` | Kleines JPEG: `auto`, `camera`, `persp`, `front`, `right`, `top`, `quad`, `ui`, `sheet` (Review-Blatt: Material oben, Clay unten, vier Winkel), `frames` bzw. `frames:N` (Kontaktbogen einer Animation). Shading `solid`, `material`, `id` (Farbe je Teil mit Legende, dazu `vb.pick(x, y)`) oder `render`. `target` rahmt bestimmte Objekte (`Name`, `A,B`, `Baum*`, `selected`). `mode='text'` liefert nur den Ausschnittsbericht, ganz ohne Bild. |
| `checkpoint` | `save`, `restore`, `list`, `delete`, dazu `undo`/`redo` (mit `steps`) im GUI und headless. |

### Node-DSL (Beispiel)

```python
vb.shader('Rost', """
noise = TexNoise; Scale=6; Detail=8
ramp = ValToRGB; ramp=[(0.35,'#3b1d0e'),(0.7,'#b5651d')]
noise.Fac > ramp.Fac
ramp.Color > bsdf.Base Color
noise.Fac > bsdf.Roughness
""")
```
`name = Typ; k=v` legt einen Node an oder ändert ihn, `a.Out > b.In` verbindet, `Eingang=node.Socket` verbindet ebenfalls, `-name` löscht, `in`/`out` definieren das Interface von Node-Gruppen und Geometry Nodes. Wird derselbe Text erneut gesendet, entstehen keine Duplikate. `inspect mat:Rost` liefert genau dieses Format zurück.

## Spiel-Assets: vom Modell zum Engine-Export

Für Props gibt es eine Pipeline aus Schritten. Jeder Schritt antwortet in einer Zeile, überspringt unveränderte Arbeit
und schützt Handarbeit. `vb.finalize` führt alle aus, die für das Asset gelten:

```python
vb.asset('#Crate', camera='first_person', platform='pc_high',     # no-test  Budget aus Kamera und Plattform
         materials={'Wood': 'wood', 'Iron': 'iron'}, lods='auto', collision='auto')
vb.finalize('#Crate')        # plan … bake, texture, merge, lod, collision, export: nur was sich geändert hat
vb.finalize('#Crate')        # nach jeder Änderung erneut; ohne Änderung eine Zeile
vb.export_game('#Crate', engine='godot')                         # zweite Engine
```

- **Lange Bakes** laufen im Hintergrund. Nach `budget_s` kommt die Auftragszeile zurück, und derselbe Aufruf setzt
  den Lauf fort.
- **`atomic=True`** gibt den ganzen Lauf erst frei, wenn alles bestanden hat. Ein Fehler stellt den Stand davor wieder
  her. Abweichend von der Spezifikation (§14: Zwischenstände in einer Staging-Collection) gibt jeder Schritt wie sonst
  frei; seine Läufe sind im Verlauf als Teil des offenen Laufs markiert, und ein Fehler, ein abgebrochener Auftrag
  oder `vb.rollback` nimmt sie gemeinsam zurück. Dateien verlassen die .blend erst mit `export`, dem letzten Schritt.
- **Einzelschritte** (`vb.unwrap`, `vb.bake`, `vb.texture`, …) dienen gezielten Eingriffen.
- **`vb.qa`** prüft Geometrie, UVs, Bakes und Texturen und korrigiert per Parameter.
- **`vb.paint`** legt Malschichten auf.
- **`vb.ref_compare`** misst gegen ein Referenz-Prop.

Vier Beispiel-Assets stehen in `examples/game_assets/`: je eines pro Bake-Weg und ein Klauenhammer, der ohne
Vorlagemodell nur aus realen Maßen mit `vb.loft` gebaut ist (Maßtabelle für die KI:
`skills/blender/reference/real-props.md`). Ergebnisse mit Token-Zahlen und Beauty-Renders der exportierten
Dateien: [Beispiel-Assets](docs/beispiel-assets.md). `scripts/beauty.py` rendert
beliebige exportierte GLBs so (Cycles, Studio-HDRI, zwei Ansichten).

Doku:
- [Geometrie](docs/geometrie.md)
- [Bake](docs/bake.md)
- [Texturierung](docs/texturierung.md)
- [LODs und Kollision](docs/lod-kollision.md)
- [QA](docs/qa.md)
- [Referenzabgleich](docs/referenz.md)
- [Engines](docs/engines.md)
- [Rechte und Protokoll](docs/rechte.md)
- für das Modell: [game-assets.md](skills/blender/reference/game-assets.md)

## Claude-Code-Plugin: Inhalt

- `skills/blender/SKILL.md`: Arbeitsweise, `vb`-Spickzettel, Node-DSL und die wichtigsten Fallstricke von 5.x. Die Referenzen werden nur bei Bedarf geladen:
  - `reference/api-changes-5x.md`: verifizierte API-Änderungen 4.2 → 5.3 mit Versionsangabe
  - `reference/recipes.md`: getestete Rezepte für PBR, Glas, HDRI, GN-Scatter, Turntable, Video-Export, Compositor 5.x, VSE 5.x, Import/Export und Add-on-Entwicklung
  - `reference/vb-helpers.md`, `reference/node-dsl.md`: aus dem Code generiert
- `agents/blender-builder.md`: Subagent für mehrstufige Szenenarbeit mit Sichtprüfung. Screenshots und Iterationen bleiben dadurch aus dem Hauptkontext.
- `agents/blender-reviewer.md`: frischer Reviewer, der nur Brief, Referenz und Review-Blatt sieht (Review-Runden des Builders).
- MCP-Server `blender`, ohne Abhängigkeiten.

## Umgebungsvariablen

| Variable | Bedeutung |
|---|---|
| `VIBEBLEND_BLENDER` | Pfad zur Blender-Programmdatei für den Headless-Start |
| `VIBEBLEND_PYTHON` | Python mit installiertem `bpy` (Alternative zu Blender) |
| `VIBEBLEND_PORT` | Fester Port (sonst erst 9877 = GUI, dann 9878 = headless) |
| `VIBEBLEND_AUTOLAUNCH=0` | Nie automatisch Headless-Blender starten |
| `VIBEBLEND_FILE` | .blend-Datei, die der Headless-Start öffnet |
| `VIBEBLEND_TOKEN` | Gemeinsames Token (muss zu den Add-on-Einstellungen passen) |
| `VIBEBLEND_NO_GPU=1` | Ansichten ohne OpenGL rendern (Cycles-Clay-Fallback, wird sonst automatisch erkannt) |
| `VIBEBLEND_CACHE` | Cache-Ordner für Poly-Haven-Downloads (Standard `~/.cache/vibeblend`) |
| `VIBEBLEND_OFFLINE=1` | Poly-Haven-Downloads sperren |
| `VIBEBLEND_GLTF_VALIDATOR` | Pfad zum Khronos glTF Validator (`gltf_validator`); sonst sucht VibeBlend ihn im `PATH`. Wird nie heruntergeladen. |
| `VIBEBLEND_TIMEOUT` | Sekunden pro Aufruf (Standard 600). Danach wird ein hängendes headless Blender neu gestartet und die Szene wiederhergestellt |
| `VIBEBLEND_AUTOCHECK=0` | Automatische Prüfung neuer/verschobener Objekte nach jedem `python`-Aufruf abschalten |
| `VIBEBLEND_TIER`, `VIBEBLEND_ALLOW` | Rechtestufe (`read`, `scene`, `files`) und erlaubte Ordner, siehe [docs/rechte.md](docs/rechte.md) |
| `VIBEBLEND_LOG=0`, `VIBEBLEND_LOG_DIR` | Ausführungsprotokoll abschalten bzw. Ordner dafür |
| `VIBEBLEND_GPU=0` | Cycles bleibt auf der CPU |
| `VIBEBLEND_UE`, `VIBEBLEND_GODOT`, `VIBEBLEND_ENGINE_HOME` | Unreal-Ordner, Godot-Programmdatei, Ordner der Engine-Testprojekte |

## Vergleich mit blender-mcp

[blender-mcp](https://github.com/ahujasid/blender-mcp) ist die bekannteste Blender-MCP-Bridge (das PyPI-Paket `blender-mcp` 2.0.0 installiert inzwischen `mcp-for-blender` 2.5.0). Ich habe es statisch analysiert (Quelltext geparst mit `tools/count_mcp_tools.py`, nicht ausgeführt):

| | VibeBlend | mcp-for-blender 2.5.0 |
|---|---|---|
| Tools | 6 | 17 |
| Tool-Beschreibungen | ~2 650 Zeichen (≈ 665 Tokens) | ~16 000 Zeichen Docstrings (≈ 4 000–5 700 Tokens) |
| Server-Anweisungen | ~1 900 Zeichen | ~1 700 Zeichen |
| Szenenabfrage | alle Objekte kompakt (Typ, Lage, Maße, Material, Modifier), filterbar | JSON, nur die ersten 10 Objekte mit Name, Typ, Position |
| Code-Ausführung | Ausgabe, Rückgabewert, Szenen-Diff, Live-API-Hinweise, Autofix, kompakter Traceback | Textausgabe; Fehler mit vollem Traceback |
| Ohne GUI | Headless-Blender startet automatisch | braucht laufendes Blender mit Add-on |
| Undo als Werkzeug | GUI und headless | keins |
| Telemetrie | keine | vorhanden (per Umgebungsvariable abschaltbar) |
| Stärken des anderen | | KI-3D-Generierung (z. B. Hyper3D/Hunyuan), Sketchfab-Suche, Viewport-Werkzeuge |

Wer generative 3D-Modelle oder Sketchfab braucht, kann beides parallel betreiben (andere Ports).

**Aus der Recherche übernommen (2026-12):** Beim Durchsehen von rund 40 Blender-KI-Projekten habe ich sieben Ideen übernommen (nur gelesen, nie ausgeführt): Review-Blatt und Reviewer-Agent, Teilefarben mit `vb.pick`, Kontaktbogen von Animationen, Kontaktprüfung über den Flächenabstand, Fotoabgleich, MCP-Ressourcen zum @-Erwähnen und die Review-Regeln im Skill. Quellen, Lizenzen und was bewusst nicht übernommen wurde: [docs/uebernahmen.md](docs/uebernahmen.md).

## Sicherheit

VibeBlend führt beliebigen Python-Code in Blender aus. Genau das ist der Zweck. Der Server lauscht deshalb nur auf `127.0.0.1`. Der HTTP-Endpunkt lehnt fremde Browser-Origins ab (Schutz vor DNS-Rebinding und Webseiten-Zugriffen), und optional lässt sich ein Token setzen. Öffne den Port nicht ins Netzwerk.

## Kompatibilität und Tests

- **Headless getestet** (pip-`bpy`, Linux): Blender **4.2.23, 4.5.17, 5.0.1, 5.1.2, 5.2.5, 5.3.0**. Alle 66 automatisierten Tests laufen auf allen sechs Versionen durch:
  - 34 E2E-Tests: exec, Diff, Hinweise, Lint, alle Helfer, DSL-Roundtrip, Geometry Nodes, Animation, Rendering, Ansichten, Checkpoints, MCP über HTTP
  - 30 Regressions- und Funktionstests, u. a. Licht-Abschätzung, Materialprüfung und `vb.uv`, Normalen und Boolean-Cutter, Animationsbereich, `vb.studio` mit vorhandenem Boden, Kamera-Automatik, Absturz-/Hänger-Wiederherstellung (und dass eine fremde, beschäftigte Instanz nie ersetzt wird), Szenen-Doktor (Räume, Schalen, Baugruppen, Gelände, automatische Prüfung), Headless-Undo/Redo (inkl. unbenutzter Daten und Fake-User), Add-on-Reload, Ausschnittsbericht, `target`-Ansichten, Teiländerungen bei Fehlern, Duplikat-Warnung, Traceback-Kürzung in linearer Zeit, Konfig-Snippets
  - 1 Poly-Haven-Test (Suche, HDRI, PBR-Textur mit Farbräumen, glTF-Modell; wird ohne Internet übersprungen)
  - ein Doku-Test, der alle 29 Python-Blöcke aus Skill und Rezepten ausführt (3 brauchen Internet bzw. ein installiertes Add-on und werden übersprungen, 3 laufen nur ab 5.0)
- **Spiele-Pipeline, volle Suite** (pip-`bpy`, Linux, ohne GPU): Blender **5.2.5** 523 OK und **5.3.0** 525 OK, jeweils 8 übersprungen (Engine-Live-Tests ohne Unreal/Godot, Kalibrier-Korpus), 91 bzw. 107 min. **Endstand** (ef81cd5, `tools/run_tests.py -j 3`): **5.2.5 und 4.2.23 je 658 Tests grün** in rund 20 min, dazu **5.3.0 mit 658 grün** auf dem Merge-Stand 3574031 (`-j 2`, 23 min), übersprungen nur die Engine-Live-Tests (ohne Unreal/Godot) und auf 4.2 ein 5.0+-Test.
- **GUI getestet:** Blender 4.0.2 (Ubuntu-Paket) unter Linux/Xvfb: Kontext-Overrides, Offscreen-Viewport, Undo pro Ausführung, Checkpoints (inkl. unbenutzter Daten), parallele Clients über JSON und HTTP, 20 von 21 Doku-Blöcken (der glTF-Export scheitert, weil dem Ubuntu-Paket numpy fehlt). Fehlt in Distro-Builds etwas (z. B. OpenImageDenoise, numpy), fängt VibeBlend das ab oder gibt einen gezielten Hinweis.
- **Extension-Installation getestet:** Blender 5.3 installiert und aktiviert das Add-on-ZIP.
- **Windows 11:** die volle Suite lief zuletzt mit Blender 5.2.2 ohne GPU: 1183 Tests; zwei Fehler, beide behoben und
  die betroffenen Klassen erneut grün.
- **macOS:** vorbereitet und in Tests simuliert (`tests/test_platform.py`), aber noch auf keinem echten Rechner gelaufen.
- Läufe, die echte Hardware brauchen (Engines, GPU, Fenster): [Läufe für den eigenen Rechner](docs/auf-dem-pc.md).

```bash
VIBEBLEND_PYTHON=/pfad/zu/python-mit-bpy python -m unittest tests.test_e2e tests.test_docs tests.test_regressions
```

Die Godot-Skripte prüft `tests/test_godot_scripts.py` ohne Godot (Syntax, gdlint, Vertrag mit dem Host). Er braucht
gdtoolkit: `pip install gdtoolkit`, oder `VIBEBLEND_GDTOOLKIT=/pfad/zu/python-mit-gdtoolkit`; sonst wird er
übersprungen.

## Bekannte Grenzen

- `view ui` (Screenshot der Oberfläche) ist unter Xvfb schwarz. Die 3D-Ansichten sind davon nicht betroffen.
- Der GUI-Modus arbeitet Befehle im Hauptthread ab (bpy ist nicht threadsicher). Lange Skripte blockieren währenddessen die Oberfläche.
- Die Absturz-Wiederherstellung gilt für das headless Blender, das die MCP-Bridge selbst gestartet hat (nicht für die CLI und nicht für die GUI). Sie braucht den Undo-Schnappschuss: Ist das automatische Headless-Undo bei sehr großen Szenen abgeschaltet, startet Blender mit leerer Szene neu (benannte Checkpoints bleiben). Ein Render, der länger als `VIBEBLEND_TIMEOUT` dauert, gilt als Hänger; für lange Renders den Wert erhöhen.
- Checkpoint-Wiederherstellung und Headless-Undo tauschen Szenen und Daten aus, ohne die Datei neu zu laden. Laufende Modal-Operatoren sollte man vorher beenden. Dauert ein Schnappschuss länger als 0,35 s (sehr große Szene), schaltet sich das automatische Headless-Undo ab und meldet das einmal.
- Der Ausschnittsbericht arbeitet mit Vertices bzw. Bounding-Boxen. Verdeckung schätzt er mit höchstens 8 × 8 Strahlen je Objekt (typisch auf ±10 % genau) und meldet sie erst ab der Hälfte. Durchsichtig sind für ihn nur Glas-, Transmissions-, Alpha- und reine Volumen-Materialien sowie für die Kamera ausgeblendete Objekte; Teile eines Modells (gemeinsamer Parent oder gleicher Namensanfang wie `Robot_Arm`/`Robot_Head`) verdecken einander nicht. Die Prüfung hat ein Zeitbudget von 30 ms: In sehr vollen Szenen (Hunderte Objekte, Zehntausende Instanzen) prüft sie nur die größten Objekte oder gar keine.
- Der Szenen-Doktor prüft Schweben/Einsinken gegenüber erkannten Böden (Ebenen, Platten, Gelände) per Raycast unter der Objektmitte; Kontakte zwischen Objekten sind Bounding-Box-genau. Durchdringungen werden für Meshes bis 40 000 Polygone dreiecksgenau geprüft, darüber nur per Bounding-Box.
- Die Materialprüfung verfolgt Bildtexturen bis zum direkt angeschlossenen Eingang (Farbraum) bzw. über Mapping-Knoten bis zur Koordinatenquelle (UVs), dabei durch Reroutes und verschachtelte Node-Gruppen, aber nicht durch andere Knoten: Ein sRGB-Bild, das über einen Mix-Knoten in die Roughness läuft, bleibt unerkannt. Prozedurale Fehler meldet sie nur, wo das Ergebnis sicher falsch ist (Textur mit Scale 0, Mapping ohne Eingang oder mit Scale (0, 0, 0), Division durch 0, Principled BSDF mit Alpha 0 direkt am Output); animierte Werte und Alpha 0 hinter einem Mix Shader gelten als Absicht. Eine zu hohe Emission Strength meldet sie nicht, weil kleine Leuchtkörper legitim Werte in den Tausendern brauchen.
- Poly Haven braucht Internet (`api.polyhaven.com`, `dl.polyhaven.org`). In der GUI gilt Blenders Einstellung *System → Netzwerk → Online-Zugriff erlauben*; `VIBEBLEND_OFFLINE=1` sperrt Downloads überall (bereits geladene Assets im Cache funktionieren weiter). Ein Download blockiert die GUI für die Dauer des Ladens (die Dateien eines Assets laden parallel, jede wird gegen Größe und MD5 geprüft). Die Assets sind CC0; über eine Unterstützung von Poly Haven freuen sich die Macher.

## Entwicklung

| Werkzeug | Zweck |
|---|---|
| `tools/rna_dump.py`, `tools/rna_diff.py` | API einer Blender-Version dumpen und zwei Versionen vergleichen (Grundlage der Änderungsliste) |
| `tools/gen_docs.py` | `vb-helpers.md` und `node-dsl.md` aus dem Code erzeugen |
| `tools/benchmark.py` | Token- und Latenzmessung |
| `tools/run_tests.py` | Testsuite parallel: ein Prozess je Testklasse, längste zuerst (`-j`, `--failed`) |
| `tools/count_mcp_tools.py` | Tools und Beschreibungslänge anderer MCP-Server statisch zählen |
| `claude plugin validate .` | Plugin und Marketplace prüfen |

## Roadmap und Mitmachen

- [ROADMAP.md](ROADMAP.md): was fertig ist, was noch auf echter Hardware geprüft werden muss und was als Nächstes kommt.
- [CONTRIBUTING.md](CONTRIBUTING.md): Einrichtung, Tests, Konventionen.
- Sicherheitslücken bitte nicht öffentlich melden: [SECURITY.md](SECURITY.md).

## Lizenz

GPL-3.0-or-later (wie Blender selbst; Add-ons, die `bpy` importieren, müssen GPL-kompatibel sein). Siehe [LICENSE](LICENSE).
