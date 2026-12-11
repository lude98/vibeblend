# Changelog

## 2.0.0 (noch nicht veröffentlicht): Spiel-Assets

Die Etappen 1 bis 6 unten bilden zusammen Version 2.0.0: eine Pipeline für Spiel-Props von der Grobform bis zum
geprüften Export für Unreal und Godot (`vb.finalize`).

- **Update von 1.x:** `vibeblend install-addon` erneut ausführen und Blender neu starten. Antwortet ein Add-on mit
  anderer Version, hängt die Bridge an die erste Antwort `add-on X in this Blender, bridge 2.0.0: … vibeblend
  install-addon …` an; `vibeblend doctor` zeigt dasselbe.
- Ein Test hält alle Versionsangaben gleich (Paket, Add-on, Manifest, Plugin, Marketplace).
- **Erste Läufe am PC** (Windows, Unreal 5.9, Godot 4.7.2; Ergebnisse in `docs/auf-dem-pc.md`): `vb_meta.gd` parst
  in Godot 4.7.2 (typisierte Variablen) und liest Clip-Posen aus den lokalen Bone-Posen; Unreal baut ein veraltetes
  Master nur mit Renderer um (`vb_master_rev.txt`), findet die Static-Mesh-Funktionen auch im Commandlet, zählt bei
  Nanite die Nanite-Dreiecke und meldet nicht setzbare LOD-Bildschirmgrößen und Socket-Namen als `warn`; die
  Kanalprüfung erkennt einen gekippten Grünkanal auch bei waagerechtem Detail; `photo_compare` meldet `detail` erst
  über dem Rauschen einer glatten Fläche; ungespeicherte Ledger toter Sitzungen werden nach einem Tag aufgeräumt.
- **Gelenk-Props in Godot:** `vb_render.gd` stellt die Szene an die Install-Transformation des Meshes; die Kiste
  stand in den Prüfbildern 0,25 m zu tief, und die Kanalpässe fielen mit Silhouettenversatz durch.
- **Unreal-Prüfbilder:** ausgelesen mit `normalize=False` (Unreal teilte jedes Bild mit einem Glanzlicht über 1
  durch dessen Helligkeit, die Glanzprüfung sah ein mattes Unreal); mit `nanite=True` zeigen die Prüfbilder einen
  Fallback aus dem vollen Mesh mit den Tangenten der Datei (der reduzierte Fallback von Unreal 5.9 hat bei Explicit
  Tangents keine).
- **Unreal-Import:** keine eigene Kollisionshülle mehr für Meshes ohne `UCX_` (Unreal erzeugte ein 18-DOP, und
  `meta` meldete einen Körper zu viel); die Posen eines Gelenk-Props werden in Unreal 5.9 wirklich geprüft
  (`get_reference_pose` nimmt dort das Skelett).
- **Gelenk-Props für Unreal in Zentimetern:** `SK_`- und `AS_`-Dateien waren in Metern geschrieben; Unreal legte den
  Faktor 100 als Skalierung auf den Wurzelknochen, und ein reiner Animationsimport verlor ihn (der Deckel stand im
  Clip 0,387 m daneben). Knochen, Skin und Positions-Keys werden jetzt auf Kopien mal 100 geschrieben, die Datei sagt
  Zentimeter; die Exportprüfung erwartet Einheit 1,0, `engine_verify` prüft die Wurzelskalierung wirklich. Ein
  schon gemachter Export wird neu gebaut (Adapter-Version 3).
- **Löcher im KI-Import:** Texel der Farb-Maps, deren Strahl die Rückseite des Highs traf oder nichts fand, nehmen die
  Farbe ihrer Umgebung an. Vorher wurde ein von `clean` geschlossenes Loch ein schwarzer Fleck.
- **UV-Packer bei vielen Inseln:** ab 400 Inseln bleibt das Layout von Blenders Packer. Der eigene Packer
  (MaxRects) wächst etwa kubisch mit der Inselzahl (256 Inseln 3 s, 1024 Inseln 212 s); ein KI-Import mit 500 000
  oder 1 Mio. Dreiecken (Low mit 400 000 Dreiecken, Tausende Inseln) blieb deshalb über eine Stunde in `unwrap`.
  Die UV-Inseln findet VibeBlend jetzt selbst in linearer Zeit (Union-Find); Blenders
  `mesh_linked_uv_islands` durchläuft jede Insel erneut, bis nichts mehr dazukommt, und brauchte auf demselben
  Low über 20 Minuten.
- **Benchmark:** `tools/benchmark.py --section game` ruft `pivot` mit auf; ohne liefen `merge` und `export` nie, und
  `vb.finalize` meldete „unverändert“ mit sieben Zeilen.
- **Undo im Fenster:** ein Bridge-Aufruf bekommt nur noch dann den Undo-Punkt „VibeBlend exec“, wenn er nach seinem
  letzten Schritt etwas geändert hat. Abfragen wie `vb.status` füllen Blenders Undo-Verlauf nicht mehr, und das erste
  Strg+Z nach `vb.finalize` nimmt den letzten Schritt zurück.
- **Aus der Recherche übernommen** (Quellen und Lizenzen: `docs/uebernahmen.md`;
  fremder Code wurde nur gelesen, übernommen sind Ideen):
  - `view='sheet'`: Review-Blatt mit 4 × 2 Kacheln, oben Material, unten Clay, Spalten 3/4 vorn, 3/4 hinten, vorn,
    oben (blender-kiln `review_sheet.py`, MIT).
  - `shading='id'` färbt jedes Teil eigen und liefert eine Legende mit Bildposition, `vb.pick(x, y)` nennt das Objekt
    unter einem Bildpunkt, beides nur nach einer Einzelansicht (rust-blender-mcp `look.rs`, Apache-2.0).
  - `view='frames'` bzw. `'frames:N'`: Kontaktbogen einer Animation, mit `mode='text'` ein Bewegungsbericht
    (mcp-for-blender `look(mode="frames")`, GPL-3).
  - Szenen-Doktor mit Kontakt über den Flächenabstand: Teile, die nichts berühren, lose Teilstücke in einem Mesh,
    gleich gerichtete koplanare Flächen (Z-Fighting). Ohne Boden meldet ein Hocker unter einem Tisch „touches
    nothing“. Lose Teilstücke zählt der Doktor in Meshes bis 20 000 Polygone, der Schnellcheck nach jedem Aufruf
    höchstens 20 000 Polygone je Aufruf (blender-claude-skill `assembly.py`, blender-skills `qa_check`, MIT).
  - `vb.photo_compare(image, target=None, camera=None, bands=5, out=None)`: Silhouette (IoU), Versatz, Breite je
    Höhenband, Farbstatistik der ganzen Silhouette und ein Überlagerungsbild gegen ein Foto oder Konzeptbild
    (blender-kiln `fidelity_check.py`, blender-game-skills `compose_review.py`, MIT).
  - MCP-Ressourcen `blender://scene`, `blender://object/{name}`, `blender://material/{name}`,
    `blender://collection/{name}` zum @-Erwähnen (unbekannte Ressource: Fehler -32002, Blender beschäftigt oder
    abgestürzt: -32603 mit dem Grund), dazu ein Budget-Test für die
    festen Tokens (mcp-for-blender `server.py`, GPL-3).
  - Agent `blender-reviewer` (frischer Reviewer je Runde, nur Brief, Referenz und Bilder), Review-Runden mit Stopp-Regel
    im `blender-builder`, im Skill Bestandsliste vor dem Bau, Detailbudget in Pixeln und Regeln für den
    Fotoabgleich (blender-kiln `review-rounds.md`, character-factory-skills `character-review`, concept-target-visual-gate,
    MIT).
- **Formwerkzeuge für echte Kanten und Pressdetails:** `vb.mesh(..., bevel=0.01)` rundet alle Kanten über 30°
  gleich im Mesh (Maße bleiben, glatt schattiert), `vb.tube(points, r, fillet=)` baut Griffe, Bügel, Rohre,
  Schweißnähte und Rollränder als Mesh mit gebogenen Ecken. Für den `<Part>_high`: `vb.stamp(o, '+Y -Y', 'panel' |
  'x' | 'ribs')` presst Felder, X-Sicken oder Wülste mit weichen Schultern in Blechseiten (zu grobe Meshes werden
  vorher per Voxel neu vernetzt), `vb.knurl` rändelt Kappen und Knöpfe, `vb.rivets` setzt Nietköpfe als Floater.
  Die drei Beispiel-Assets sind damit neu gebaut: Benzinkanister mit X-Prägung, Schweißnaht, Dreifachgriff und
  gerändelter Kappe (25 statt 170 Zeilen), Werkzeugkiste mit Sicken, erhabenem Deckelfeld, Bügelgriff mit
  Gummigriff, Spannverschlüssen mit Nieten und Scharnier, Munitionskiste mit gepressten Seitenfeldern, Dichtung,
  Klappgriff, Verschlusshebel und Scharnier. `vb.tube` verschweißt die Deckel mit dem Rohr (offene Nähte gaben
  beim Fasen Flachschattierung und Flächen ohne Inhalt), `vb.mesh(bevel=)` rundet mit 4 statt 3 Segmenten (Kanten an
  der 30°-Grenze wurden sonst doppelt gefast), `vb.rivets` knickt die Kuppel an keinem Ring um 26° oder mehr.
- **Neue Props ohne Vorlagemodell:** `vb.loft(path, sizes, shape=)` zieht einen Querschnitt (Superellipse, rund bis
  fast eckig) an einem Pfad entlang, der Breite, Höhe und Form ändert: Hammerstiel mit Daumenwulst und schlanker
  Taille, runder Hals, der in kantige Wangen übergeht, gebogene Klaue, gerade Pfade als Drehteil. Monotone
  Interpolation (kein Überschwingen über die Stationen), Spannen ohne Änderung ohne Zwischenringe, Rahmen ohne
  Verdrehung. Beide Enden sind standardmäßig gerundet (ein Zehntel der kleineren Endseite, 0,5–5 mm), und zwar nach
  ihrer Neigung: Eine gewölbte Schlagfläche, deren Seite schon in den Deckel läuft, bekommt nur den Rest bis zum
  Deckel, sodass hardsurface dort nichts mehr fast. `skills/blender/reference/real-props.md` gibt der KI, was sonst
  ein Vorlagemodell liefert: reale Maße von 25 Gegenständen und der Hand, und wie die Herstellung (geschmiedet,
  gedreht, gegossen, gepresst, gespritzt, gesägt) Radien, Werkzeug und Abnutzung bestimmt. Viertes Beispiel-Asset
  daraus: ein Klauenhammer (330 mm) mit Hickorystiel, geschmiedetem Kopf in schwarzem Lack, blanker gewölbter
  Schlagfläche und zwei gebogenen Klauenzinken, ohne Vorlage gebaut.
- **Realismus-Prüfung (`look.*`):** `vb.qa` misst je Material des fertigen Assets, was eine Fläche echt statt wie
  Spielzeug wirken lässt: gleichmäßigen Glanz auf kleiner Skala (`look.gloss`), flache Farbe (`look.color`),
  unsichtbare Kantenabnutzung 0,5–2 px neben den Kanten (`look.edges`) und saubere Vertiefungen (`look.cavity`),
  wo das Preset Abnutzung bzw. Schmutz will, sowie Formkanten ohne 1 px Rundung an der Entwurfskamera, aus Fasen
  und Normal-Map (`look.sharp`). Am CC0-Korpus geeicht (kein Fehlalarm auf zwölf Assets, `docs/kalibrierung.md`);
  jeder Befund nennt Messwert, Korpusbereich und den Preset-Schlüssel oder die Fase als Abhilfe, `warn` ohne Aktion.
  Die drei Beispiele sind damit nicht mehr `clean`: Toolbox 7 Befunde (gleichmäßiger Lack, flache Farbe, keine
  Kantenabnutzung, 100 % scharfe Kanten), Munitionskiste 5 (Glanz, Farbe, Kanten; ihre Fasen reichen),
  Benzinkanister 6 (Glanz, Farbe, Kanten an Deckel und Gummi). Mit den Formwerkzeugen, den Materialien unten und
  den Fasen v3 sind Munitionskiste, Benzinkanister und Hammer wieder `clean`, die Werkzeugkiste mit `wear=0.7` am
  Stahl ebenfalls (`docs/beispiel-assets.md`).
- **Materialien näher an Fotoscans** (Texgen-Version 6, Textur-Schritt-Version 2; vorhandene Texturen laufen einmal
  neu): Rauheit und Farbe der Presets sind an Poly-Haven-Scans gemessen (`docs/texturierung.md`, Kalibrierung) und
  variieren jetzt in drei Maßstäben statt als feines Rauschen; Lack ist matter (0,52 statt 0,45). Der Kantenabrieb
  folgt den Kanten des Meshes selbst, in Metern (`wear_width`, Standard 5 mm) statt nur dem wenige Texel breiten
  Curvature-Band (das bei 1024 px kaum sichtbar war): Abplatzer von ein, zwei Zentimetern wechseln mit heilem Lack,
  manche Kanten sind stärker abgerieben, Ecken am stärksten; Lack platzt mit hartem Rand bis aufs Metall ab, Holz und
  Kunststoff werden zur Kante hin heller und glatter. Kratzer liegen in Gruppen und ändern vor allem den Glanz. Neu:
  Schmutz entlang von Innenkanten (`dirt_width`), Staub auf Oberseiten (`dust`), Griff- und Wasserflecken
  (`smudges`), Ausbleichen nach oben (`fade`), Bürststrich (`brushed`, Stahl), Maskeneingabe `edge`. Griffstellen
  ohne Lack polieren weich statt mit Rand; Schmutz auf blankem Metall ist ein Film, Metallic bleibt 0 oder 1.
  Eine weich schattierte Rundung aus Fasensegmenten zählt bis etwa 2 cm Radius als Kante (gepresstes Blech ist
  5–15 mm gerundet; die 14-mm-Fase des Benzinkanisters blieb sonst fast ohne Abrieb). Lack streut stärker in der
  Farbe (`color_var` 0,18), Gummi 0,2, Stahl poliert an den Kanten (`wear` 0,5); `look.color` beurteilt blankes
  Metall nicht mehr (der Korpus hat keines). Rechenzeit: Die Texturen der AmmoBox (1024 px) brauchen 6,8 statt
  6,2 s CPU; der Textur-Schritt der Beispiel-Assets dauerte 8,6 / 9,6 / 5,4 s statt 10,5 / 8,5 / 5,0 s (AmmoBox /
  Toolbox / GasCanister, Wandzeit auf einem geteilten Rechner).
- **Fasen lesbar breit** (hardsurface Version 6, highpoly 3, unwrap 4, bake 7; vorhandene Assets laufen ab
  `hardsurface` neu): Die Breite ist die größere von 4 px an der Entwurfskamera und 1,5 % der mittleren Kante,
  höchstens 30 % der dünnsten Seite und der kürzesten scharfen Kante zwischen zwei Ecken (sonst trafen sich die
  Fasen beider Seiten einer 6 mm dünnen Platte in der Mitte), 1 bis 25 mm. Vorher 6 mm bei 0,5 m kleinster
  Kante, 2 bis 20 mm: an der First-Person-Kamera oft 2 px, die Kanten wirkten rasiermesserscharf. Damit die
  breiten Fasen sauber bleiben:
  - Weighted Normals mit Face Strength: Ebene Flächen behalten exakt ebene Normalen, nur die Fase schattiert rund
    (nach Fläche allein kippte eine 3,9-mm-Fase die Seiten einer 40 × 80 mm-Leiste um 1,9°).
  - `unwrap` wickelt Midpoly-Teile in jeder Blender-Version winkelbasiert ab. Minimum Stretch verteilte den Fehler
    der Eckflicken über die langen, schmalen Dreiecke: Fasenstreifen im Median 4:1 verzerrt, die 42 mm hohen Seiten
    des Kistendeckels 3:2 (jetzt 1,04:1 und 1,05:1). `bevelbake` und `highlow` (ohne Fasen im Bake-Mesh) bleiben bei
    Minimum Stretch.
  - `freeze(uv='transfer')` rechnet die UV jeder Ecke einmal je Vertex und Insel. Beim Wechsel auf schmalere Fasen
    zerfielen die Inseln sonst in einzelne, sich überlappende Dreiecke (133 statt 10 Inseln, `uv.overlap`).
  - Curvature (`bake` Version 7) misst die Flächen einer Fase gegen die nächste Originalfläche statt gegen ihre
    eigene Facette. Bei 3 Segmenten las sich die Kantenmitte sonst eben (0,51; die Abnutzung fehlte genau dort),
    jetzt ist sie am hellsten (0,96).
- Behoben: LOD-Stufen (`lod` Version 2) verwerfen Dreiecke ohne Fläche. Die Reduktion setzte ihre Normalen auf
  null, der GLB-Reimport sah 90° Abweichung und rollte den Godot-Export zurück. `shade.flat` zählt schmale Streifen
  (Facetten eines Rohrs) nicht mehr als Flachstücke. `topo.degenerate` rät bei Teilen mit Fase zu einer schmaleren
  `VB_Bevel`-Breite statt zu „merge by distance“. `look.sharp` übergeht Kanten, die in einem anderen Teil stecken
  (ein Strahl entlang ihrer Normalen trifft zuerst eine Rückseite): Die verdeckte Endrundung der Schlagfläche im
  Hammerkopf meldete 100 % scharfe Kanten. `uv.use` rundet ab (44,7 % stand als „45% < 45%“ da).
- **Ausschnittsbericht mit Verdeckung:** `vb.frame()` bzw. `view` mit `mode='text'` meldet Objekte, die mindestens
  zur Hälfte hinter anderen liegen (`Lamp: 80% hidden behind Wall`, ganz verdeckt `Lamp: hidden behind Wall`), mit
  Korrektur; ganz verdeckte zählen nicht mehr als „im Bild“. Höchstens 8 × 8 Strahlen je Objekt und 30 ms je Bericht
  (40 Objekte: rund 10 ms mehr); Glas, Alpha, Volumen und Teile desselben Modells verdecken nichts.
- **Bake auf der CPU gut doppelt so schnell** (Bake-Version 6; vorhandene Bakes laufen einmal neu): AO backt mit
  einem Emissions- statt des Principled-Materials (der AO-Pass liest nur die Normale), `samples` steht auf 64 statt
  128 (Cycles' adaptives Sampling hielt AO ohnehin nach 80 Samples an). Curvature rechnet das Vorzeichen nur
  entlang der Kanten und mit 8 statt 16 Samples; Thickness von der eigenen Fläche backt bei `ss 2` einfach mit
  64 Samples statt über vier Teilpixel. AmmoBox (1024 px): Bake 108 statt 232 s, CPU-Zeit 367 statt 825 s; im
  Inneren der Inseln weicht das Ergebnis nur im Rauschen ab (RMS 0,2–1,3/255).
- Behoben: Pixel, die Blenders Bake-Rasterung auf UV-Kanten auslässt, dunkelten ihr Texel ab, und die
  Randpolsterung zog sie zu dunklen Streifen aus.
- **Poly Haven lädt parallel:** Die Maps einer Textur und die Dateien eines Modells kommen gleichzeitig (4 Verbindungen,
  Sessel plus 2k-Holz hier 1,4 statt 2,8 s). Jede Datei wird gestreamt und gegen Größe und MD5 aus der Poly-Haven-Liste
  geprüft; eine abgebrochene oder verfälschte Datei (z. B. eine Proxy-Seite) landet nicht mehr dauerhaft im Cache, eine
  zu kurze Cache-Datei wird neu geladen. Tests ohne Netz: `tests/test_assets.py`.
- **Materialprüfung des Szenen-Doktors** folgt Bildtexturen durch verschachtelte Node-Gruppen (Farbraum, fehlende
  UVs; Meldung mit Gruppenpfad wie `group Bark > image 'bark_nor.png' is sRGB but drives the normal map`, nur was über
  einen genutzten Gruppenausgang den Output erreicht) und erkennt sichere prozedurale Fehler: Textur mit Scale 0,
  Mapping ohne Eingang oder mit Scale (0, 0, 0), Division durch 0, Principled BSDF mit Alpha 0 direkt am Output.
  Geänderte Node-Gruppen lösen die automatische Prüfung ihrer Materialien aus. Nebenbei 8× schneller (300 Materialien
  an 1500 Objekten: 0,30 → 0,04 s).
- **Godot-Skripte ohne Godot geprüft** (`tests/test_godot_scripts.py`, braucht gdtoolkit: `pip install gdtoolkit`
  oder `VIBEBLEND_GDTOOLKIT`): Syntax und gdlint, dazu der Vertrag mit `hosts.py` und `godot.py` in beide Richtungen
  (Auftragsschlüssel, Umgebungsvariablen, Berichtsdateien und -schlüssel, Node-Extras, Socket-Präfix,
  Kollisions-Suffixe, Kanalpässe), gegen echte Aufträge aus Manifesten von Godot-Exporten (Kiste, Props mit LODs).
  Behoben dabei: `vb_meta.gd` las nur konvexe Kollisionsformen. Verfasste `UBX_`/`USP_`/`UCP_`-Körper gehen mit
  `-colonly` nach Godot und werden dort eine Dreiecksform; `meta` meldete sie deshalb als fehlend.
- **`engine_verify` vergleicht LOD0 mit LOD0:** Godot zeigte in den Aufnahmen die Stufe zum Kameraabstand (Props:
  `SM_Props_LOD1`), Blenders Referenz aber LOD0, also verglichen `material` und `channels` verschiedene Meshes.
  `vb_render.gd` schaltet jetzt die Sichtbereiche ab, blendet die LOD-Stufen des Auftrags aus und nutzt keine
  automatischen Mesh-LODs; Unreal erzwingt LOD0 (`ForcedLodModel`), statt nach Screen Size zu wählen.
- Behoben: Assets ohne BaseColor- oder ORM-Map fielen in `channels` mit `engine channel images missing` durch. Die
  Engines rendern alle Pässe, Blender nur die mit Map; Pässe ohne Blender-Map werden jetzt nicht verglichen und stehen
  in `result.json` als `skipped` mit Grund. Die Fake-Engine rendert wie die Engines alle Pässe.
- **Windows und macOS** (vorbereitet und simuliert getestet, `tests/test_platform.py`; noch kein echter Lauf):
  - Das Skript `vb` startet unter Git Bash (so ruft Claude Code VibeBlend auf) jetzt zuverlässig. Es nimmt den ersten
    Interpreter, der wirklich Python 3.9+ ausführt (`python3`, `python`, `py -3`), statt des Store-Platzhalters
    `python3`, und gibt einem Windows-Python den `PYTHONPATH` im Windows-Format. Dank `.gitattributes` behält es auch
    bei einem CRLF-Checkout seine LF-Zeilenenden; vorher brach es mit „bad interpreter“ ab.
  - Die CLI schreibt UTF-8, auch wenn Windows einer Pipe cp1252 gibt. Vorher kam ein `UnicodeEncodeError` bei `→`,
    `≈` oder `✓`, nachdem der Code schon gelaufen war. Code aus stdin und aus Dateien liest sie als UTF-8, ein BOM
    stört nicht mehr.
  - Der Server setzt `SO_REUSEADDR` nur noch unter POSIX. Unter Windows teilten sich sonst ein zweiter Blender mit
    Add-on oder ein neuer Headless-Server neben einem übrig gebliebenen stillschweigend den Port.
  - Das Ledger zieht beim ersten Speichern auch auf ein anderes Laufwerk um (Temp auf C:, .blend auf D:) und wartet
    kurz, wenn OneDrive oder ein Virenscanner `ledger.json` offen hält.
  - Undo-Snapshots abgestürzter Instanzen werden unter Windows aufgeräumt, mit einer Prozessprüfung ohne `os.kill`
    (das beendet dort den Prozess).
  - Eine Steam-Installation von Blender wird nach ihrer Version einsortiert. `VIBEBLEND_BLENDER` darf auch ein
    Ordner oder eine `.app` sein. Steam unter macOS wird gefunden. Headless-Blender bekommt unter Windows eine eigene,
    unsichtbare Konsole und überlebt das Schließen von PowerShell.
  - Ein zehnminütiger Windows-Schnelltest steht in `docs/auf-dem-pc.md`.

## Unveröffentlicht – Runde 3c-1 (KI-Eingang)

Neu (Details in `docs/intake.md`, Agenten-Referenz `skills/blender/reference/intake.md`):
- **`vb.intake(path, ...)`** liest GLB, OBJ und FBX aus KI-Generatoren: ein Teil in Metern, Z oben, Pivot
  unten in der Mitte (vorne -Y nur mit `front=`). Größe aus `dims=` oder `height_m=`, sonst aus der Datei, sonst aus der Größentabelle für
  Einheitswürfel. `auto` dreht nie um 180°. Werkzeug und Lizenz werden festgehalten (`tool=`, `license=`). Es liest nur
  Dateien und startet keinen Generator.
- **Schritt `clean`** (`vb.clean`): verschweißt, entfernt lose Splitter und verdeckte Flächen (BVH-Strahlen), schließt
  kleine Löcher, richtet Normalen nach außen, kappt auf 400 000 Dreiecke und remesht per Voxel, wenn Kanten mit mehr
  als zwei Flächen bleiben. Der Import bleibt unverändert.
- **Bake für KI-Assets:** Normal und AO vom gesäuberten Mesh (`highpoly` Methode `intake`, `lowpoly` reduziert),
  Basisfarbe, Rauheit und Metall vom Import, Käfig über das 99,5-%-Quantil.
- **Entbeleuchtung** (`delight='auto'` bei KI-Assets, auch Zahl oder `None`): teilt eingebackenes Licht (Helligkeit ≈
  Albedo × AO^k) aus der Basisfarbe. Das Bild davor bleibt als `lit:<Bild>` im Bake-Eintrag.
- **Neun Prüfungen `intake.*`** in `vb.qa`, nur für KI-Assets: `scale`, `orient`, `source`, `fragments`, `internal`,
  `holes` (Info), `manifold`, `light`, `texel`. Der Rückprojektions-Test misst Farbe und Normal gegen die Wahrheit.
- **CC0-Korpus** `tests/corpus/manifest.json` mit `tests.test_intake_corpus` (Fehlalarme der Prüfungen).
- Läufe 18 bis 21 in `docs/auf-dem-pc.md`: eigene KI-Dateien, GPU-Bake mit 2048 und 4096 px, Look-Abnahme, Engines.
- Grenzen: keine Generator-Anbindung, keine gespiegelte Rückseite; scharfe Kanten und Quads kommen in 16.4.

## Unveröffentlicht – Runde 3c-2: Gelenk-Props (13.1)

- **Gelenk-Props (13.1):** `vb.asset('#Crate', kind='jointed', joints={...})` baut aus den starren Gruppen ein Skelett
  `SKEL_<Asset>` (`vb.rig`, `mode='rigid'`). `vb.skin` gewichtet jedes Teil starr auf den Knochen seiner Gruppe.
  `vb.animate(..., action='<Asset>_<Clip>')` legt eine Aktion je Clip an, `vb.animation` macht aus den Aktionen `<Asset>_<Clip>` Clips. Neue Prüfungen: `rig.root`, `rig.names`,
  `skin.unweighted`, `skin.normalized`, `skin.rigid`, `anim.range`, `anim.loop`. Dateien: Unreal `SK_<Asset>.fbx` und
  `AS_<Asset>_<Clip>.fbx`, Godot ein GLB mit Skin und Animationen, im Manifest `skeleton` und `animations`. Der
  Reimport prüft Knochen, Posen, Clip-Namen und Skalierung. `engine_verify` vergleicht das Skelett als Meta (Knochen,
  Ruhe- und Clip-Posen, Dreiecke, Slots); fehlt Unreal die Pose-API, ist das Ergebnis `meta warn`. Die Beispielkiste
  hat einen Deckel. Statische Props bleiben unverändert (kein Versions-Sprung). Agenten-Doku:
  `skills/blender/reference/rigs.md`; Engines: `docs/engines.md`, Abschnitt „Gelenk-Props“. Offen: `authored` (13.2),
  `influences_4` (13.3), `root_motion` (13.4) und die Läufe 14 bis 17 in `docs/auf-dem-pc.md`.
- `ue-import`/`godot-import`: ein `warn`-Ergebnis druckt die Befunde und endet mit Code 0.

## Unveröffentlicht – Runde 3a (klein)

Neu:
- **`vibeblend config codex|gemini|opencode|cline`** schreibt die MCP-Konfiguration für Codex CLI (TOML), Gemini CLI,
  OpenCode und Cline, auch mit `--http`. Die Zieldatei steht auf stderr. Die Formate folgen der
  Dokumentation der jeweiligen Clients.
- **Asset-Lint in `vb.qa`:** vier neue Prüfungen, zusammen mit `gltf.valid` 32 statt 27, mit `materials` 42:
  `name.engine` (Zeichen in Asset-, Texturset- und Socket-Namen, `SM_` als Info), `units.scene` (Einheitenmaßstab ≠ 1),
  `budget.res` (Textur über dem Plattform-Maximum oder keine Zweierpotenz) und `xform.pivot_tilt` (Pivot gekippt).
  Siehe `docs/qa.md`.
- **glTF Validator:** `vb.qa` lässt den Khronos glTF Validator über das veröffentlichte Godot-GLB laufen, wenn er
  installiert ist (`VIBEBLEND_GLTF_VALIDATOR` oder `PATH`; nie heruntergeladen). Neue Prüfung `gltf.valid`.
- **Absicht am Objekt:** `vb.intend(objs, 'overlap'|'float'|'inside')` setzt `vb_ok` (Kinder erben). Der Doktor meldet
  dann gewollte Überlappungen, Schweben und Verborgenes nicht mehr, der volle Check nennt sie in einer Notiz
  `intended (vb_ok), not reported: …`; die Warnzeilen tragen den passenden `vb.intend`-Hinweis.
- **`vb.measure(a, b)`** misst auf den ausgewerteten Oberflächen genau und antwortet in einer Zeile: Abstand mit den nächsten
  Punkten, Berührung, Überlappungstiefe (mit der Strecke, die die Boxen trennt) oder Enthaltensein. `vb.measure(a)`
  nennt Maße, Volumen, Fläche und Box.

## Unveröffentlicht – Etappe 6 (Abschluss: `vb.finalize`)

Neu:
- **`vb.finalize('#Asset', budget_s=None, atomic=False, dry_run=False)`** führt die ganze Pipeline aus, also jeden
  Schritt, der für das Asset gilt, von `plan` bis `export`.
  - Fertige Schritte antworten `unchanged` und kosten nichts. Ohne Änderung kommt eine Zeile zurück, nach einem
    vollen Lauf höchstens 15 Zeilen (≤ 1200 Zeichen) mit einer Zeile je gelaufenem Schritt und dem `qa`-Ergebnis.
  - **Wartebudget** (Standard 60 s): Bake und Texture bekommen den Rest des Budgets. Danach kommt die Auftragszeile
    zurück, der Lauf bleibt im Ledger offen, und derselbe Aufruf setzt ihn mit demselben Auftrag fort. Nach dem Budget
    startet kein Blender-Schritt mehr; jeder Aufruf erledigt aber mindestens einen. Wird der Auftrag mit
    `vb.cancel` abgebrochen, endet der Lauf.
  - **`atomic=True`**: alles oder nichts. Ein gescheiterter oder widersprüchlicher Schritt oder ein abgebrochener
    Auftrag nimmt den ganzen Lauf zurück: Schritt-Läufe, Ledger-Einträge, Bilder, laufende Aufträge. `export` läuft
    zuletzt, also bleibt der letzte Export der veröffentlichte Stand.
    - Ein offener Lauf übersteht Speichern und Laden. `vb.status` zeigt ihn, `vb.rollback` verwirft ihn.
    - Ein Aufruf mit anderem Modus meldet `conflict`.
  - `dry_run=True` nennt die Schritte, die sicher laufen, und die, die nur laufen, wenn sich frühere Ausgaben ändern.
- Referenz für das Modell: **`skills/blender/reference/game-assets.md`**. Sie enthält Ablauf, Bake-Wege, Zustände,
  gewollte Stopps, Engine-Konventionen, Checkliste und typische Befunde. Ihre Tabellen (Schritte, Budgets, Kameras,
  Presets) erzeugt `tools/gen_docs.py` aus dem Code.
- Neu in `vb-helpers.md`: der Abschnitt „Game assets“.
- **Beispiel-Assets** in `examples/game_assets/`, je eines pro Bake-Weg:
  - Munitionskiste (midpoly);
  - Werkzeugkasten (bevelbake);
  - Kanister (highlow).
- `scripts/beispiel_assets.py` baut alle drei bis zum geprüften Export für Unreal und Godot und zählt die Tokens
  (Ziel ≤ 3000 je Asset). Ergebnisse: `docs/beispiel-assets.md`.
- **UDIM durchgängig** (Spezifikation: „UDIM (Unreal) möglich“): Nach `vb.unwrap(udim=True)` arbeiten `vb.texture`,
  `merge`, der Unreal-Export und `vb.engine_verify` je Kachel.
  - `texture` rechnet jede Kachel für sich (Store `<set>.<Map>.<1001+k>`), die Zeile nennt `x3 UDIM tiles`.
  - `merge` baut je Map ein gekacheltes Bild (Tiled Image). Fingerabdruck und atomarer Rollback lesen die Kacheln.
  - Export: `T_<Asset>_<Map>.1001.png`, … und `_Normal_DX` je Kachel, das Manifest nennt `udim`.
  - `ue_verify.py` importiert die Kacheln als virtuelle Textur, mit `M_VB_Master_VT` und `M_VB_Channels_VT`
    (virtuelle Sampler). Das Testprojekt hat virtuelle Texturen an. In einem Projekt ohne sie meldet `meta` den
    Befund.
  - `vb.qa` prüft alle Kacheln (vorher nur die erste), auch `bake.compare`. Von Hand gesetzte Maps lässt `merge`
    mit `authored_udim` weg.
  - Malschichten je Kachel: `vb.paint(..., tile=1002)`. `paint='transfer'` folgt den bemalten Dreiecken auf ihre
    neuen Kacheln und teilt eine Schicht, wenn sie auf mehreren landen.
- **Gestaltungs-Hinweise am Prüfbogen** (Spezifikation §16 „Gestaltung“): Der Prüfbogen hat eine letzte Zeile
  `design: …` mit messbaren Hilfsgrößen für die Checkliste. Sie nennt die Größe, den Maßstab der Designkamera
  (1 px = N mm), Teile mit stark abweichender Detaildichte (Dreiecke je m²) und den Anteil scharfer Formkanten ohne
  Fase. Die Gestaltungs-Checkliste in der Referenz ist um Proportionen, Formsprache, Detailverteilung und
  Abnutzungslogik erweitert und wird am Prüfbogen abgearbeitet.
- **Reduktion aus dem High** (Spezifikation §9 `lowpoly`): Liegt nur ein dichtes Modell vor (Skulptur, Scan), nimmt
  `vb.highpoly(method='source')` die Quelle als High (auch je Teil: `method={'Rock': 'source'}`). `vb.lowpoly`
  reduziert es dann per Kollaps zu `<Teil>_reduced`. Ohne Zahl ist das die gröbste Stufe innerhalb des
  Silhouettenfehlers an der Designkamera (`max_px`), mit `reduce={'Rock': 2000}` eine feste Dreieckszahl.
  `reduce=True` reduziert auch verfasste Highs. `freeze` backt auf den reduzierten Low. `sil.facets` schlägt an
  reduzierten Teilen ein kleineres `max_px` vor statt Bevel-Segmente. Eine ganz flach schattierte Quelle wird als
  High glatt nach Winkel, damit keine Facetten in die Normal-Map kommen.
- **Status mit Grund, Abfragen je Schritt und Befund** (Spezifikation §7, §8, §15):
  - `vb.status` nennt bei `stale` den Grund: `params changed: res`, `profile changed`, `defaults changed: margin_px`
    (eine Vorgabe hat sich mit einem Update geändert), `step updated v1->v2`, `freeze changed` oder
    `inputs changed`.
  - Bei `edited` nennt es das Objekt und wer es geändert hat: `Body_bake by hand` oder `by AI code`.
  - `inspect pipeline:Crate/bake` zeigt je Schlüssel Zustand mit Grund, Laufzeit, Zusammenfassung, die Parameter
    für die Wiederholung und die Ausgaben.
  - `inspect qa:Crate` listet alle offenen Befunde des letzten `vb.qa` mit Korrektur, dazu die akzeptierten.
    Vorher antwortete es mit dem Pipeline-Status, obwohl `vb.qa` bei mehr als 11 Befunden darauf verwies.
  - Unbekannte Schrittparameter und Konfigurationsschlüssel werden mit „did you mean“ abgelehnt. Vorher speicherte
    zum Beispiel `vb.unwrap(texle=600)` den Tippfehler still als Parameter. `vb.help('unwrap')` listet die
    Parameter mit Vorgaben aus dem Schrittregister.
  - Ein akzeptierter Befund zählt nicht mehr als `fixed`.
  - Auftragszeilen nennen Teile statt Hash-IDs: `bake/curvature/Body` statt `bake/curvature/72b7ecb9414f`. Die
    Mitschnitte in `docs/beispiel-assets.md` stammen von vorher.
- **Godot-Namen für verfasste Kollision** (Spezifikation §15): `<Teil>-col`, `-colonly` und `-convcolonly` gelten
  wie `UCX_…` als verfasste Kollision des Export-Meshes. Vorher wurde so ein Mesh als Bauteil ins Render-Mesh
  gemischt.
- **Blender in allen Steam-Bibliotheken finden** (Spezifikation §19): Der Start sucht zusätzlich in jeder Bibliothek
  aus Steams `libraryfolders.vdf` (alte und neue Form). Den Steam-Ordner findet er über die Registry und die
  Standardordner, unter Linux über `~/.local/share/Steam`. Vorher kannte er nur feste Pfade wie `X:\SteamLibrary`.
- `dry_run=True` gibt es jetzt auch bei `vb.pivot`, `vb.freeze` und `vb.export_game` (Spezifikation §7).
- Die Planzeile nennt Zieldichte und Auflösung: `target 1024 px/m, res auto` (Spezifikation §9).
- **Neue PBR-Prüfungen** (Spezifikation §16 „Rauheit nicht einheitlich“, „Farbräume“):
  - `pbr.rough` meldet ein Material mit einer einzigen Rauheit überall.
  - `pbr.colorspace` meldet Bilder in Quellmaterialien mit falschem Farbraum, zum Beispiel eine Rauheits- oder
    Normal-Map in sRGB (auch über Normal Map oder Separate Color) oder eine Grundfarbe als Non-Color. Der
    Korrekturvorschlag ist die Zeile, die den Farbraum setzt.
- **Malschichten bei neuer Auflösung** (Spezifikation §11): Eine andere Auflösung bei gleichem UV-Layout hält
  `unwrap` mit `conflict` an. `paint='transfer'` tastet die Schichten dann neu ab. Vorher tastete `merge` sie still
  neu ab.
- **Nicht erfassbare Eingaben** (Spezifikation §13): Hasht ein Schritt ein Bild, dessen Datei fehlt, nennt seine Zeile
  das: `| untracked input: image 'Wood': //wood.png not found: changes to it are not seen`.
- **Instanzen werden gebacken und exportiert** (Spezifikation §8: „Instanzen … werden für Bake und Export
  realisiert“, `game/realize.py`):
  - Geometry-Nodes-Instanzen: `freeze`, `highpoly` und der Bake-Worker hängen `VB_Realize` an ihre eigene Kopie.
  - Collection-Instanzen unter einem Teil werden an der Stelle eingefügt, die das Viewport zeigt, auch mit
    Scherung. Ein Empty unter keinem Teil meldet `plan` mit einem Fix, der es an das nächste Teil hängt.
  - Vorher fehlten per „Instance on Points“ verteilte Schrauben im Bake-Mesh, im Export und in den Dreieckszahlen.
  - Objekte, die ein Modifier liest (Boolean-Schneider, „Object Info“, „Collection Info“), hashen jetzt mit Form und
    Lage statt nur mit ihrer ID. Eine geänderte Schraube macht den Schritt veraltet.
- **Namen nach der Bereinigung eindeutig** (Spezifikation §17): `plan` vergleicht Export-Meshes, Texture-Sets und
  Sockets je Mesh so, wie Unreal und Godot sie bereinigen (ohne Groß- und Kleinschreibung, andere Zeichen als `_`).
  Gleiche Namen sind ein Fehler, fremde Zeichen eine Warnung.
- **Transformationsprüfungen** (Spezifikation §16 „Transformationen und Pivot“): `xform.scale` (auf null skaliertes
  Teil, Fehler) und `xform.socket` (skalierter oder gespiegelter Socket). `vb.qa` zählt jetzt 27 Prüfungen, mit
  Texturen 32.
- **Rundungsverlust gemessen** (Spezifikation §9): `highpoly` misst den Abstand der Quelle zum automatischen High.
  `remesh` meldet ihn in mm und px. `subd` warnt, wenn fehlende Stützkanten die Form zerlaufen lassen.
- **Belichtung und Lesbarkeit am Prüfbogen** (Spezifikation §16): eine `look:`-Zeile mit dem Helligkeitsbereich der
  Asset-Pixel im Beauty-Render und Hinweisen (`reads dark`, `flat values`, geclippt).
- **Kosten an der Fix-Zeile** (Spezifikation §16 „Konvergenz … mit Kostenschätzung“): Eine Korrektur, die fertige
  Schritte mit zusammen mindestens 10 s Laufzeit neu anstößt, nennt sie: `(redoes unwrap, bake, texture: ~2 min)`.
- **`adopt` nennt `lowpoly`**: Test und Doku nannten noch nur `highpoly`, `freeze` und `unwrap`.
- **Token-Budgets als Test** (Spezifikation §20, „im Benchmark gemessen“): `tests/test_game_budgets.py` führt das
  Beispiel-Asset von der Grobform bis zum geprüften Export und prüft jede Ausgabe gegen die Ziele. Eine
  Schrittzeile hat höchstens 40 Tokens, `inspect pipeline` höchstens 250, `vb.finalize` nach einer Änderung
  höchstens 15 Zeilen und 300 Tokens, `vb.qa` höchstens 12 Zeilen und 350 Tokens, alles zusammen höchstens 3000.
  Gefunden und behoben: Die `texture`-Zeile hatte 52 Tokens. Ihre Hinweise sind jetzt kurz
  (`missing bakes: curvature`, `Wood: wood colour, own (0.45, 0.3, 0.18) needs 'color'`), und die Zeile endet
  nach 160 Zeichen. `tools/benchmark.py` schreibt dazu eine Tabelle Soll/Ist.
- **Abnutzung an Griffstellen** (Spezifikation §11: „Abnutzungslogik (Kanten und Griffstellen …)“): `vb.texture`
  poliert die Fläche um Leerobjekte namens `*Handle*` oder `*Grip*` (etwa `SOCKET_Handle`). Dort wird sie glatter,
  das Material unter dem Lack kommt durch, und Schmutz bleibt nicht. `grip`, `grip_radius` und `grips=[...]`
  (Objektnamen oder Weltpunkte) steuern die Schicht je Preset. `texgen.VERSION` 4: Bestehende Texturen werden
  einmal neu berechnet.
- **Eigene Schichten in Presets** (Spezifikation §11 „optional eigene … Schichten“): `'layers': [{'mask':
  'smoothstep(0.7, 0.9, up) * noise(8)', 'color': ..., 'roughness': ...}]`. Die Maske ist ein Ausdruck über die
  Texel-Eingaben (`ao`, `cavity`, `convex`, `height`, `up`, `x`/`y`/`z`, `wear`, `grip` …) mit `noise`,
  `smoothstep`, `step`, `clip`, `mix` und Vergleichen. `vb.texture` prüft ihn vorab per Syntaxbaum, ohne `eval`, und
  meldet Tippfehler mit Vorschlag. Abweichung: Ausdrücke statt Shader-Node-Graphen, weil ein Graph je Schicht einen
  eigenen Cycles-Bake bräuchte.
- **In eine fertige Map gemalt** (Spezifikation §11: „Wurde direkt in eine fertige Map gemalt, sichert VibeBlend das
  Bild und meldet `edited`, bis die Bearbeitung als Ebene übernommen wurde“):
  - Der Status nennt die bemalte Map: `merge edited (SM_Crate_Body by hand: painted T_Crate_BaseColor)`.
  - `merge` sichert die Pixel im Store, bevor es stoppt oder mit `force` überschreibt. Die Sicherung überlebt ein
    ungespeichertes Bild, ein Undo und einen erzwungenen Lauf.
  - `vb.paint('#Crate', adopt=True)` macht daraus Malschichten. Jede Schicht enthält nur die geänderten Texel,
    Normal-Maps über die inverse RNM-Drehung. Danach läuft `merge` neu und ergibt wieder die bemalte Map (8 bit
    exakt, Normalen unter 0,5°).
  - Gespeicherte Dateien im Store sind schreibgeschützt. „Image > Save“ kann so kein Original unter seinem Hash mehr
    ändern. Gelingt es trotzdem (als Administrator), nimmt VibeBlend das Original aus dem Store, und die Schicht
    deckt die ganze Map.
- **Engine-Läufe sperren ihr Projekt**: `.vibeblend.lock` im Test- oder Nutzerprojekt. Ein zweiter Lauf (zweite
  Blender-Sitzung, Kommandozeile) wartet bis zu 30 min, abbrechbar, und meldet dann `engine project busy`. Eine
  Sperre eines beendeten Prozesses (oder älter als ein Tag) wird übernommen.
- **`collision='decompose'`**: konvexe Stücke eines konkaven Meshes, höchstens 8 (Spezifikation §9 „Box, konvexe
  Hülle oder Zerlegung“). Voxel für das Volumen, Schnitte an Achsenebenen nach exakten Hüllvolumen, danach
  verschmelzen Stücke ohne zusätzliche Luft wieder. Ein Tisch aus einem Mesh ergibt 5 Stücke (Platte, 4 Beine) statt
  einer Hülle mit über 90 % Luft. `auto` wählt die Zerlegung, wenn die Körper sonst weniger als 60 % massiv sind.
  Offene Meshes fallen auf `parts` zurück.
- **Emissive- und Height-Maps** (Spezifikation §11, „optional `Emissive`, `Height`“):
  - Presets können leuchten, mit `emission` (Farbe, linear) und `emission_strength`. Schmutz, Rost, Abnutzung und
    Kratzer decken das Leuchten ab. Slots ohne Preset übernehmen die Emission ihres Materials.
  - `vb.texture` schreibt dann `T_<Asset>_Emissive`: sRGB, Farbe geteilt durch die höchste Stärke. `merge`
    verdrahtet es mit „Emission Color“, die Stärke geht in „Emission Strength“ und damit über glTF
    `KHR_materials_emissive_strength` nach Godot.
  - `vb.texture(..., height=True)` schreibt `T_<Asset>_Height`. Es enthält das Relief des Highs aus der neuen
    Bake-Map `height` und die Detail-Höhe der Presets. 16 Bit, 0,5 ist die Oberfläche des Lows, 0 und 1 stehen für
    ∓`height_m`.
  - Die Bake-Map `height` backt die Trefferpunkte des Highs, die Startpunkte und die Normale des Lows. Daraus wird der
    Abstand je Pixel, ±25 cm in 16 Bit.
  - Export:
    - Unreal bekommt beide PNGs. Der Master-Material-Graph erhält einen Emissive-Parameter mit `EmissiveStrength`,
      auch in einem bestehenden Projekt.
    - Godot bekommt Height neben der GLB.
    - `manifest.json` nennt die Skalen unter `texture_scales`.
  - Beide Maps lassen sich auch von Hand vorgeben (`texset.set_authored`).
  - Bilder eines früheren Laufs, die es nicht mehr gibt, verschwinden aus dem Spielmaterial.
- **Poly-Haven-Texturen als Grundschicht** (Spezifikation §11):
  - `{'preset': 'wood', 'texture': 'wood_planks_dirt'}` ersetzt die prozedurale Grundschicht eines Presets durch eine
    fotografierte CC0-Textur: Farbe, Rauheit, Metallic und Displacement (`texture_depth`).
  - Die Schichten darüber bleiben: Abnutzung, Schmutz, Rost, Kratzer, Ton je Stück, Leuchten.
  - Projektion triplanar über die Weltposition in echter Kachelgröße (`texture_scale`), also ohne Bruch an UV-Nähten.
  - Geladen wird die kleinste Auflösung, die die Texeldichte erreicht (Cache). Der Worker filtert auf höchstens
    2 Pixel je Texel herunter.
- **`merge='material'` und `merge='collection'`** (Spezifikation §12):
  - `'material'`: ein Export-Mesh je Slot-Material (das mit den meisten Flächen des Teils), `SM_<Asset>_<Material>`.
  - `'collection'`: eines je Unter-Collection des Assets.
  - Reicht ein Material oder eine Collection über mehrere starre Baugruppen, entsteht je Gruppe ein Mesh
    (`SM_Crate_Wood_body`, `SM_Crate_Wood_lid`). `vb.asset` nennt die Namen.
  - Ein anderes Slot-Material macht `plan` `stale`.
  - `plan` meldet `pivots` und `texsets` mit unbekanntem Mesh als Fehler mit Vorschlag. Vorher galt ein Tippfehler
    still als „kein Pivot“.
  - Unbekannte `merge`-Werte meldet die Profilprüfung (`unknown merge 'materials' (did you mean: material)`).
- **Nanite mit Explicit Tangents** (Spezifikation §17): Mit `nanite=True` im Profil baut der Unreal-Import
  (`engine_verify`, `vibeblend ue-import`) Nanite und schaltet Explicit Tangents ein. `meta` prüft beides. Vorher
  galt der Profilschlüssel nur für die `lod.missing`-Prüfung. Noch nicht in Unreal gelaufen.
  - Umschalten macht nur Export und `engine_verify` neu: `plan`, `pivot`, `unwrap` und `lowpoly` hashen
    Export-Schlüssel wie `nanite` mit ihrem Standardwert (vorher liefen sie nach jeder Profiländerung erneut).
- **`tests/test_engine_scripts.py`**: `ue_verify.py` läuft ohne Unreal gegen ein Stand-in-Modul bis zum Bericht (echter Kisten-Auftrag, sechs Lichter, Kanalpässe, Nanite, Fehler-Varianten, `ue-import`-Modus). Ein eingebauter NameError in `render_channels` fällt dabei auf.
- **Patch-Wechsel von Blender** (Spezifikation §13): Jeder Schritt-Eintrag im Ledger merkt sich die Blender-Version. Eingabeschlüssel enthalten weiter nur Haupt- und Nebenversion. Ergebnisse aus einer anderen Patch-Version bleiben also `done`, und `vb.status` meldet das einmal: `made with Blender 5.2.2, now 5.2.5: patch change, results kept`.
- **`engine_verify`: Glanzverhalten in `material`** (Spezifikation §17, „Glanzverhalten (Rauheit, Metallic)“).
  - Ein sechstes Licht `spec` kommt aus Kamerarichtung. Je Region aus Blenders Rauheit- und Metallic-Pass muss der
    Glanzpunkt relativ zum Schlüssellicht bis auf Faktor 2 stimmen.
  - Befund etwa `gloss: roughness 0.35, metal (2485 px) highlight 1.8x the key light, Blender 16.0x (engine duller:
    roughness too high or metallic not wired?)`.
  - Damit fallen Spielmaterialien auf, deren Rauheit- oder Metallic-Eingang nicht verdrahtet ist; `channels` sieht
    das nicht, weil es ein Ersatzmaterial rendert.
  - Getestet mit `tests/test_lightcheck_gloss.py` (synthetische GGX-Bilder) und dem Fake-Fehler `no_specular`. In
    einer Engine ist es noch nicht gelaufen.
- **`engine_verify`: Kanalpässe `channels`** (Spezifikation §17). Bisher stand dort immer `not_run`.
  - Die Engine rendert jede Ansicht zusätzlich mit einem unbeleuchteten Ersatzmaterial, das die importierten Texturen
    liest. Je Pass gibt es einen Kanal: `one`, `basecolor`, `normal` (Weltnormale), `roughness`, `metallic`, `ao`.
    Blender rendert dieselben Pässe aus den Arbeits-Maps.
  - `chancheck.py` vergleicht nur innere Pixel und prüft die Silhouette getrennt. Die Belichtung der Engine kürzt
    sich über den Pass `one` heraus.
  - Der Befund nennt die wahrscheinliche Ursache: „ORM channels swapped?“, „read as linear: sRGB off?“, „green
    channel flipped?“, „normal-map detail lost“, „silhouette off by … px“.
  - Vollständig geprüft heißt jetzt: `meta`, `material` und `channels` bestehen. Der Manifest-Eintrag führt
    `checks.channels`.
  - Unreal: Master `M_VB_Channels` mit einer Instanz je Slot. Godot: Ersatz-Shader aus jedem `BaseMaterial3D`. Beides
    ist noch nicht in einer Engine gelaufen. Getestet ist es mit der Fake-Engine (Spiegel, vertauschte
    ORM-Kanäle, lineare BaseColor) und mit synthetischen Bildern (`tests/test_chancheck.py`).

Neu:
- **`tools/run_tests.py`** führt die Testsuite parallel aus: ein Prozess je Testklasse (jede startet ihr eigenes
  Blender), die längsten zuerst nach den Laufzeiten des letzten Laufs (`.test_times.json`). `--failed` wiederholt nur
  die gescheiterten Klassen; die Zusammenfassung zeigt das Ende ihrer Logs.

Geändert:
- **PBR-Prüfungen am CC0-Korpus geeicht** (Spezifikation §16; `docs/kalibrierung.md`): Die Kalibrierung prüft jetzt
  auch `pbr.albedo`, `pbr.metal`, `pbr.rough` und `tex.normal`, und zwar auf den Maps der Autoren (ARM-Kanäle,
  Normal-Map; Glas und Ausstanzungen ohne Alpha ausgenommen).
  - `tex.normal` meldete 11 von 12 Profi-Assets. Der Grund waren JPEG-verkürzte Normalen, die jeder Shader
    normalisiert. Einzelne Texel zählen jetzt nur noch, wenn sie in die Fläche zeigen (z < 0) oder wenn eine Engine
    ihr z nicht aus Rot und Grün rekonstruieren kann (x² + y² > 1). Die Länge zählt nur noch als Median der ganzen
    Map, das fängt sRGB-kodierte Maps ab. `qa_view` markiert dieselben Texel.
  - `pbr.albedo` (7 von 12, dunkles Metall) und `pbr.metal` (3 von 12, Patina über Metallic) sind echte Abweichungen
    und stehen mit Messwerten unter `known`. `pbr.rough` hat einen Fehlalarm (polierte Glaskugel, 8 %).
- `SKILL.md` stellt im Abschnitt „Game assets“ `vb.finalize` an den Anfang. Die Beschreibung nennt Spiele-Props.
- Agent `blender-builder` hat einen eigenen Abschnitt zu Spiele-Assets:
  - Ablauf mit `finalize`;
  - Fortsetzen von Aufträgen;
  - QA bis sauber oder bis zu einem gewollten Stopp;
  - Prüfbögen nur an Meilensteinen;
  - Bericht mit Exportordnern und offenen Prüfungen je Engine.
- README: Der Abschnitt Spiel-Assets zeigt `vb.finalize`.
- **`vb.qa(fix='safe')`**:
  - Eine Runde, die die Befundsumme nicht senkt, wird wie ein atomarer `finalize`-Lauf verworfen: Historie,
    Ledger-Schnappschuss vom Rundenbeginn, Bilder. Es läuft nichts neu. Vorher ließ das Zurücksetzen Unwrap, Bake und
    Texture noch einmal laufen; am Nachbau waren das 30 Minuten für bitgleich dieselben Bilder.
  - Die Stillstandsmeldung nennt, was die Runde neu ausgelöst hat:
    `…, restored unwrap res; it raised 4 bake.compare, 2 tex.seam`.
  - Wartet der Fix auf einen Auftrag, kommt nur die Kopfzeile zurück. `new`/`fixed`/`left` zählen am Ende gegen den
    Stand vor dem Fix, nicht mehr gegen einen halb gelaufenen Zwischenstand.
- Holz-Preset:
  - Auf Flächen quer zur Faserachse (Stirnseiten eines als ein Teil gebauten Kastens) folgen die Farbstreifen der
    zweiten Achse. Vorher wirkten sie wolkig.
  - Neuer Schlüssel `scratch_len` (längster Kratzer; Holz 8 cm, sonst 12 cm statt bisher 35 cm, die als Haarlinien
    über ganze Flächen liefen).
- `scripts/ref_abgleich.py`: `qa.txt` mit allen offenen Befunden, `--no-render`, `--save`; Eisen metallisch wie die
  Referenz.
- Im GUI ist jeder Pipeline-Schritt, der etwas ändert, ein eigener Undo-Schritt („VibeBlend bake“ …), auch innerhalb
  von `vb.finalize` (Spezifikation §23). Vorher war ein Aufruf ein Undo-Schritt. Im Fenster noch ungeprüft.
- `vb.texture` nennt Slot-Materialien, deren eigene Grundfarbe ein bloßer Preset-Name ersetzt
  (`Cap takes plastic's colour, not its own (...)`). Am Gas-Kanister wurde so ein schwarzer Deckel grau.
- `vb.mesh(..., dims=(x, y, z))` schreibt die Maße ins Mesh, die Skalierung bleibt wie angegeben (sonst 1). Vorher
  wurde `dims` zur Objekt-Skalierung, und Bevel, Solidify & Co. arbeiteten in verzerrten lokalen Einheiten
  (`vb.check`: „non-uniform scale with BEVEL“).
- **Verschachtelte Assets als Eingabe** (Spezifikation §8): `vb.asset('#Shelf', inputs=['#Bolts'])` nimmt die
  Objekte eines Unter-Assets als Teile auf. Beide teilen sie ohne Mitgliedschaftskonflikt. Ohne `inputs` bleibt
  ein Unter-Asset draußen. Ein falscher Name wird mit Vorschlag abgelehnt.
- **Malen in fertige UDIM-Maps** (Spezifikation §11): Striche auf jeder Kachel, ungespeichert oder per „Image > Save“
  über die Kachelkopie gespeichert, sichert `merge` je Kachel. `vb.paint(..., adopt=True)` macht daraus Schichten auf
  ihren Kacheln. Vorher wurde ein UDIM-Bild nur als ungespeichert erkannt und nicht übernommen.
- **LODs je Stufe fortsetzbar** (Spezifikation §13): Jede Reduktion mit ihrer Messung liegt sofort im Store. Ein
  abgebrochener Lauf setzt bei seiner Stufe fort. Mehr Stufen, andere Umschaltgrößen und ein erneuter Lauf nach
  Rollback übernehmen die fertigen.

Behoben:
- **`vb.rollback` nimmt jetzt jeden Schritt zurück** (Spezifikation §2, §14):
  - Bake und Texture: Der Lauf kommt in die Historie, sobald seine Maps freigegeben sind. Rollback stellt die
    vorherigen Einträge und Bilder wieder her und bricht einen noch laufenden Auftrag des Schritts ab.
  - Export: Vor dem Veröffentlichen sichert der Schritt jede Datei, die er überschreibt oder entfernt, im Store.
    Rollback schreibt sie samt Manifest-Eintrag zurück; Dateien des ersten Exports verschwinden wieder.
  - Vorher sprang `vb.rollback` über Bake- und Texture-Läufe hinweg und ließ exportierte Dateien liegen.
- **Prüfbogen zeigt nur das Asset** (Spezifikation §16): Beauty und Drahtgitter renderten die Arbeitsszene, also auch
  Quellteile, LODs und fremde Objekte am selben Ort. Jetzt sind während der beiden Renders nur die Prüf-Meshes und
  die Lichter sichtbar (`capture._render_view(..., only=True)`), danach ist `hide_render` wie vorher.
- **Nicht erfassbare Eingabe macht den Schritt `stale`** (Spezifikation §13): Eine fehlende Bilddatei stand bisher nur
  in der Laufzeile, `vb.status` meldete `done`. Jetzt meldet er `stale (untracked input: image 'X': … not found)`,
  ein erneuter Lauf antwortet `unchanged | untracked input: …`, und die folgenden Schritte warten. Ist die Datei
  wieder da, läuft der Schritt neu.
- **`texture` prüft seine Maps** (Spezifikation, Schritttabelle: `PBR valid`): Nach der Freigabe laufen `pbr.albedo`,
  `pbr.metal`, `pbr.rough` und `tex.normal` auf den neuen Maps. Die Laufzeile endet mit `PBR valid` oder dem ersten
  Befund samt Anzahl (`PBR warn: pbr.albedo:Lid … (+1, vb.qa)`).
- **Schutz ohne Ledger-Ordner** (Spezifikation §13: Herkunft in Datei und Ledger): Fehlte der Ledger-Eintrag eines
  Schritts (eine .blend ohne ihren `.vibeblend/`-Ordner kopiert), ersetzte der nächste Lauf ein von Hand bearbeitetes
  Ergebnis stillschweigend. Jetzt gelten die Herkunftsstempel in der Datei als seine Ausgaben: `vb.status` meldet
  `edited (Body_bake by hand, no ledger record)`, der Lauf antwortet `edited by hand: Body_bake (protected)`, und
  `force=['Body_bake']` ersetzt es.
- **Unbekannte Herkunft sichtbar** (Spezifikation §15): Eine Änderung, die VibeBlend in dieser Sitzung nicht gesehen
  hat (vor dem Laden oder in einer anderen Blender-Instanz), gilt weiter als menschlich und geschützt. `vb.status`
  sagt das jetzt: `freeze edited (Body_bake by hand (origin unknown))`. Ungesicherte Pixel in einem Bild des Objekts
  stammen aus dieser Sitzung (Texture Paint meldet keine Depsgraph-Änderung) und heißen weiter `by hand`.
- `vb.status` kürzt eine lange Laufzeile an einer ganzen Notiz (`… missing bakes: curvature …`) statt mitten darin
  (`; Wood: `).
- **Kostenschätzung einer Auflösungs-Korrektur** (Spezifikation §16): `uv.density` schlägt `unwrap res=` vor, etwa
  256 → 4096 px. Die Zeile schätzte die Kosten aus den Laufzeiten bei 256 px (`~1 min`), der Lauf dauerte auf der
  CPU über 40 Minuten. Bake, Texture und Merge zählen jetzt mit dem Pixelfaktor:
  `(redoes unwrap, bake at 16x the pixels: ~8 min)`.
- Die Schnelltests von `look_etappe3.py` und `ref_abgleich.py` (`--quick`) setzen ein zu 256 px passendes
  Texelziel. Vorher hob `vb.qa(fix='safe')` die Auflösung auf 4096 px, und die Tests liefen in ihre Zeitgrenze.
- Tests: Eine Zeitüberschreitung in den Skript-Tests und in `tools/run_tests.py` beendet auch den gestarteten
  Blender samt Bake-Worker; vorher rechneten sie weiter.
- Eine von „Image > Save“ überschriebene UDIM-Kachelkopie blieb liegen: Ein `merge` mit demselben Ergebnis lud die
  bemalte Kopie statt des Originals. Abweichende Kopien werden jetzt neu aus dem Store kopiert.
- **Texturen in Weltlage**: Der Worker hängt die Bake-Meshes an, ohne dass Blender sie auswertet. Ab Blender 4.1
  liegt `matrix_world` aber nur noch zur Laufzeit vor. Der Textur-Auftrag rechnete deshalb jedes Teil in seiner
  eigenen Lage. Betroffen waren Höhe über dem Boden, „oben“, Griffstellen, eigene Masken und Muster über Teilgrenzen.
  Der Worker setzt jetzt jedes Objekt auf seine Weltlage, aus der eigenen Transformation und der seiner Eltern.
  Gefunden hat das der neue Test der eigenen Schichten (`z > 0.45` traf nur den Deckel in Weltlage).
- Blender 4.2 speichert UV-Nähte als internes Attribut `.uv_seam`. Der Form-Fingerabdruck ohne Nähte zählte es
  mit, sodass eine neue Naht `pivot` und `hardsurface` veralten ließ.
- `freeze` platziert ein nur gedrehtes Teil wieder neu, statt es neu zu bauen. Der Rest der Formmatrix (1 ± 1e-7)
  wird nicht mehr auf das Mesh angewandt. Blender 4.2 rundete dabei anders, die Bake-Meshes wurden neu gebaut, und
  `unwrap` und `bake` liefen nach dem Öffnen des Deckels neu.
- Die Fix-Kosten nennen auch Schritte, die in nicht messbarer Zeit liefen. Sie laufen trotzdem neu.
- Blender 4.2: Der glTF-Exporter lässt an jedem exportierten Bildknoten die Eigenschaft `used` stehen. Das Material
  galt danach als von Hand geändert, und `vb.finalize` hielt nach `vb.export_game(engine='godot')` bei `merge` an.
  Der Fingerabdruck übergeht diese Markierung jetzt.
- Blender 4.2: Der Testfehler `flip_green` (andere Grünkanal-Konvention) blieb im `bake.compare`-Render ohne
  Wirkung, weil Cycles dort die Bilddatei rendert, nicht die geänderten Pixel. Der Worker schreibt die umgedrehte
  Map jetzt und lädt sie neu.
- Tests unter Blender 4.2: Einige Zahlenwerte weichen dort ab. Eigene Normalen werden komprimiert (1,06°), die
  Bevel-Krümmung ist schwächer, UV-Inseln werden anders gepackt. Die betroffenen Schranken hängen jetzt von der
  Version ab, jeweils mit dem gemessenen Wert kommentiert.
- `vb.ref_compare` und die qa-Ansichten zählten die LOD-Stufen mit (Nachbau: tris 2,07× statt 1,38×).
- Reimport-Prüfung:
  - Ecken ohne Tangente auf beiden Seiten (Splitterdreiecke einer LOD-Stufe) galten als 90° verdreht.
  - GLB: Ecken mit gleicher Normale, aber verschiedener Tangente verglich die Prüfung mit der falschen Ecke, bis zu
    144° Fehlalarm. Beide Fehler ließen den Export der Beispiele scheitern.
- Teile mit Objekt-Skalierung (z. B. `vb.mesh(..., dims=...)`): `freeze` und `highpoly` werteten Bevel und gewichtete
  Normalen in lokalen Einheiten aus. Der 2-mm-Bevel schrumpfte auf Bruchteile, die Normalen kippten auf den Flächen
  (`shade.flat` auf 56–100 % der Fläche). Jetzt laufen die VibeBlend-Modifier nach der Skalierung, in Metern.
- `tex.seam` meldete feine Muster (Lack, Stahl, Kunststoff) als Nahtbruch: Über drei Texel Abstand korrelieren sie
  auch ohne Naht kaum. Die Prüfung vergleicht jetzt mit zwei Profilen auf derselben Seite im selben Abstand und tastet
  senkrecht zur Naht ab statt zur Dreiecksmitte. Gemeldet wird erst ab 2,5 sRGB-Stufen Variation entlang der Nähte
  (vorher 1). Darunter ist ein Bruch nicht zu sehen; das Seil des Nachbaus mit 1,2–1,8 Stufen wurde gemeldet.
  Nähte, an denen Holz absichtlich die Faser dreht (Stirnseite gegen Längsseite), zählen nicht mehr: Der Korpus des
  Nachbaus wurde an genau diesen Ecken gemeldet. Normalensprünge zählen erst 10° über der Drehung, die die Map
  innerhalb einer Seite zeigt (Seil: 46 % → 33 % der Nahtlänge).
- **`unwrap` verlor Nähte an harten Kanten** (`uv.hard_seam` am Kanister): Der Entfalter legte mit Abstand 0 die
  Seite eines Quaders genau an seine Front (gleiche Höhe). Gleiche UVs auf der Naht machten aus beiden Inseln eine,
  und das Packen behielt sie so. Jetzt bleibt beim Entfalten ein Abstand. `unwrap` Version 3, `freeze` Version 2 (der
  Skalierungs-Fix oben): Bestehende Dateien laufen ab dort neu.
- `bake.miss` schlug als Cage das 1,5-Fache der automatischen Extrusion vor, auch wenn schon ein größerer Cage
  gesetzt war (Kanister-Deckel: 2,3 mm vorgeschlagen bei 3 mm). Jetzt das 1,5-Fache der im Bake verwendeten.
- **Fehlstrahlen an harten Kanten** (`bake.miss` am Kanister, Deckel 3,5 %, Korpus 0,4 %): Die Strahlen laufen entlang
  der geteilten Normalen des Lows; an einer harten Kante laufen die Strahlen beider Flächen auseinander und treffen
  die gerundete Kante des Highs nicht. Ein größerer Käfig half kaum (doppelt: 1,9 %). Die Flächen um die
  Fehlstellen backen jetzt ein zweites Mal mit gemittelten Normalen (Blenders Käfig ohne Objekt), und nur diese
  Pixel werden gefüllt; der Rest behält die gerade Projektion ohne Verzerrung. Das gilt für alle Maps eines Paares
  und für die projizierte AO des Highs, deren verfehlte Pixel vorher leer blieben. Ein Käfig-Objekt lenkt die
  Strahlen weiter selbst. `bake` Version 4: Bestehende Bakes laufen neu. Der Kanister ist damit `qa clean` und
  braucht keinen eigenen Käfig für den Deckel mehr.
- `vb.qa_view` zeigte bei weit verteilten Markierungen den ganzen Atlas auf 256 px, die Stellen waren nicht zu
  sehen (Nahtbrüche auf 2048 px). Jetzt zeigt der Ausschnitt das dichteste Achtel, die Unterschrift sagt
  `(the densest spot)`.
- **Seilknoten im Nachbau** (14 `bake.compare` am Knoten in Look-Abnahme 2): Das Low war ein an den Knoten
  geschmiegter Ikosaeder. Er überbrückte die Rinnen zwischen den Windungen, und weil eine Normal-Map keine Parallaxe
  hat, wichen die gerenderten Normalen dort ab. Jetzt läuft das Low als Rohr durch den Knoten, mit sich selbst
  vereinigt (exakte Boolean-Union, die verdeckten Innenteile fallen weg), mit 15 statt 16 Seiten. Laut der Formel von
  `sil.facets` hält das 0,5 px ein (Schlaufe 0,42 px, Knoten 0,47 px). Die Dreiecke steigen von 9068 auf 9662 (1,47×
  der Referenz, Grenze 1,5×), nicht um Tausende wie befürchtet. Den Kern im High brauchte nur der Ikosaeder; er ist
  weg. Kiste bei 2048 px, nur Normal-Map, gleicher Code: 7 statt 14 `bake.compare` (3 statt 9 error), Abweichung je
  Seil 1,0–1,2 % statt 3,0–3,1 %.
- **`tex.seam`, Normalensprünge**: Die Prüfung verglich je Abtastpunkt den Sprung über die Naht mit der Drehung
  innerhalb einer Seite. Bei einem stark wechselnden Muster wie den Seillitzen unterscheiden sich zwei solche Werte
  oft zufällig: Am Seil des Nachbaus sprang die Normale über die Naht genauso oft um mehr als 20° wie innerhalb
  einer Seite (34,6 % gegen 34,7 %), gemeldet wurden trotzdem 27–35 % der Nahtlänge. Jetzt zählt der Überschuss der
  Verteilung über die Naht (Seil: 0 %; ein Drittel gebrochener Nähte auf demselben Muster: über 25 %). Die
  Weltnormalen entstehen dabei im MikkTSpace-Tangentenraum, in dem Blender gebacken hat, statt aus den
  UV-Ableitungen je Dreieck.
- **Krampe im Nachbau** (`shade.flat` 99 %, `topo.degenerate` in Look-Abnahme 2, auch mit `freeze` v2): Der
  elliptische Ring hatte seine 13 Segmente gleichmäßig im Parameter verteilt. An den engen Enden knickte er bis 49°,
  `hardsurface` setzte dort die 2-mm-Fase auf einen Draht mit 2 mm Radius (Flächen ohne Fläche). Jetzt drehen die
  Segmente die Tangente um gleiche Winkel (16 Segmente: höchstens 29°, Facetten 0,42 px). Bei 13 Seiten lagen außerdem
  die zur Ringachse zeigenden Facetten aller Segmente in einer Ebene; diesen 1 mm breiten Streifen las `shade.flat`
  als ebene Fläche. Die Seiten sind jetzt um eine Viertel-Teilung gedreht. Die Krampe hat 416 statt 550 Dreiecke, die
  Kiste 9528 (1,45× der Referenz). Geometrie-qa der Kiste: nur noch `lod.missing` (ohne LOD-Schritt erwartet).
- **Rückseitentreffer im Normal-Bake**: Startet ein Strahl in einer engen Innenecke schon im High (zwischen den
  Windungen des Seilknotens), trifft er dessen Rückseite, und die Normal-Map zeigt dort in die Fläche (`tex.normal`
  1,3 % am Seil des Nachbaus). Diese Pixel bekommen jetzt die Normale des Lows. Seil allein mit allen Maps (1024 px,
  2100 px/m wie in der Kiste): `tex.normal` weg, 3 statt 4 `bake.compare` error, Abweichung 2,2 % statt 2,4 %.
  `bake` Version 5: Bestehende Bakes laufen neu.
- **`bake.compare` misst die Parallaxe je Pixel**: Eine Normal-Map hat keine Parallaxe. Ein Pixel des Lows zeigt die
  Normale des Punkts, den sein Bake-Strahl im High traf. Wo das Low Relief des Highs überbrückt (Rinnen, Kreuzungen im
  Seilknoten), sieht die Kamera diesen Punkt schräg einige Pixel daneben, und der Vergleich stellte zwei verschiedene
  Stellen des Highs gegeneinander. Der Hinweis lautete „Glättung oder UV-Verzerrung prüfen“; ein Agent hätte daran
  gedreht, ohne dass es hilft. Ein erster Ansatz zählte die fast frontalen Pixel getrennt (Facing ab 0,9) und nannte
  bestandene Inseln Parallaxe. Die 3 error-Inseln am Knoten wichen aber auch frontal ab, weil die Rinnen dort bis 4 mm
  tief sind. Jetzt schießt der Vergleich je Pixel den Bake-Strahl noch einmal (vom Low-Punkt entlang seiner Normale,
  Extrusion wie beim Bake) und misst, wie weit die Kamera den Treffer versetzt sieht. Pixel mit mehr als 1 px Versatz
  zählen nicht. An der Seilprobe (1024 px) weichen an den Knoteninseln Pixel bis 1 px Versatz zu 0–1,7 % ab; die
  abweichenden lagen im Median 3–13 px versetzt. Ergebnis: 0 statt 29 `bake.compare` (davon 3 error), Abweichung
  0,3 % statt 2,2 %, ein Viertel der Pixel fällt weg. Teile mit Käfig-Objekt zählen wie bisher; dort nennt der Hinweis
  Parallaxe, wenn die Insel fast frontal besteht (mindestens 50 Pixel, unter 3 % abweichend). Ein gespiegelter
  Grünkanal fällt weiter auf. `bake_compare` rechnet neu (Vergleich Version 7).
- **`lod_uv` maß Scheinwerte bis 263 mm**: Für eine LOD-Dreiecksmitte, deren UV in einer Lücke zwischen den Inseln
  von LOD0 liegt, rechnete die Messung baryzentrisch über das nächste UV-Dreieck hinaus. Die abgeschnittenen Gewichte
  ergaben zusammen nicht 1, und weil sie Weltpositionen gewichten, wanderte der Punkt zum Ursprung hin oder von ihm
  weg. Am Nachbau (look5) meldete der Deckel-LOD1 „texture swims up to 187 mm“ (look4: 16 mm), der Korpus-LOD2 hatte
  263 mm. Jetzt gilt der nächste Punkt im UV-Dreieck, und die Gewichte sind normiert: 11 und 8 mm. Die Warnung am
  Deckel bleibt (3,9 % der Dreiecke über `2 e`, an den Brettecken).
- **`bake.cage` zählte das Innere des Highs mit**: Bei einem expliziten Käfig als Zahl warnte die Prüfung vor jedem
  High-Vertex, der weiter als der Käfig vom Low entfernt liegt, auch innen. Am Seil liegen die Litzen bis 10 mm im
  Low, außerhalb zu 99 % höchstens 1 mm (einzelne bis 8,6 mm). Ein Käfig von 7 mm backte dort sogar etwas besser als
  der automatische (14,5 mm; Abweichung 2,09 % statt 2,20 %), trotzdem meldete `bake.cage` 2104 Vertices und hätte
  über `vb.qa(fix='safe')` den Käfig hochgesetzt und neu gebacken. Jetzt zählt nur, was weiter außerhalb des Lows
  liegt (am Seil 7 Vertices); was die Strahlen innen verfehlen, meldet `bake.miss`.
- **Referenzabgleich bei 4096 px erfüllt die Abnahme** (`docs/referenz.md`, Look-Abnahme 4): silhouette 0,98,
  tris 1,45×, texel 1,07×, normal 1,42×, albedo 0,90×/0,92×, rough 0,99×. `vb.qa` lässt nur `pbr.albedo` am Eisen
  offen (Ruling: referenztreu). Vorher (look5, 2048 px) waren es 6 Befunde. Bauzeit 2142 s auf 4 CPUs.

## Unveröffentlicht – Etappe 5 (Engine-Adapter: LODs und Kollision)

Neu:
- **`vb.lod('#Asset', lods='auto'|n)`**: LOD-Stufen je Export-Mesh, jede etwa halb so groß wie die vorige.
  - Ecken an UV-Nähten, harten Kanten und offenen Rändern bleiben unverändert. Die Normalen kommen vom LOD0, so passt
    die gebackene Normal-Map weiter.
  - Der gemessene Fehler ergibt die Unreal-Screen-Size (`2 r · sil_px / (e · image_px)`) und den Godot-Sichtabstand.
  - Schwimmt die Textur, meldet der Schritt `lod_uv`.
  - Verfasste `<Mesh>_LOD1…` ersetzen die Automatik und sind keine Teile mehr.
- **`vb.collision('#Asset', 'auto'|'box'|'convex'|'parts')`**: Kollisionskörper je Export-Mesh.
  - Formen: kleinster Quader, konvexe Hülle mit höchstens 32 Ecken (Fehler in der Zeile) oder eine Hülle je Teil.
  - Verfasste `UCX_…` gewinnen.
- **Export:**
  - Unreal: `SM_X_LOD<n>.fbx` je Stufe.
  - Godot: LOD-Knoten mit Sichtbereichen als Node-Extras, nur bei perspektivischer Kamera.
  - Der Reimport prüft jede Stufe (Dreiecke, Slots, UVs, Lage, Normalen, Tangenten).
  - Das Manifest trägt `lods` mit Screen Size und Abstand.
- **Import-Skripte:**
  - `ue_verify` importiert die Stufen in die LOD-Slots und setzt die Screen Sizes.
  - Das Godot-Post-Import-Skript setzt `visibility_range_begin/end`.
  - Unreal nimmt mehrere Textursets je Asset: eine Materialinstanz je Slot mit den Texturen ihres Sets. Bisher lehnte
    der Import das ab.
  - `meta` prüft LODs und Textursets. Die Engine-Läufe stehen noch aus.
- **qa:** `lod.missing` (Unreal ohne Nanite, über 2000 Dreiecke ohne LODs). `coll.missing` nennt jetzt
  `vb.collision`.
- Doku: `docs/lod-kollision.md`.

Geändert (Look-Abnahme 2):
- **Holz** (`vb.texture`, Preset `wood`): Das Holz war zu gleichmäßig (Helligkeits-Streuung 0,42x der Referenz), die
  Jahresringe wirkten wie Höhenlinien und die Kratzer wie helle Schraffur.
  - Die Farbe streut jetzt in Bändern entlang der Fasern. Dazu kommen ein eigener Ton je Brett (`piece_var`),
    Schmutz an den Kanten (`edge_dirt`) und feine dunkle Faserlinien. Die Maserung schwankt um ihr Mittel.
  - Kratzer sind dünn gesäte, gerade Einzellinien statt der Nullstellen eines Rauschens, dazu wenige kurze Macken.
  - Wer `color` überschreibt, bekommt Abnutzungs- und Kratzerfarbe im selben Verhältnis mit, solange sie dasselbe
    Material zeigen.
  - Am Nachbau bei 1024 px: Helligkeits-Streuung 0,42x → etwa 0,85x der Referenz.
- `scripts/ref_abgleich.py` schreibt den ganzen qa-Bericht nach `qa.txt`.

Behoben:
- **GLB-Reimport-Prüfung:** Datei-Ecken wurden über auf 4 Stellen gerundete Position und UV zugeordnet. Lag ein Wert an
  einer Rundungsgrenze (das `1 - v` des Exporters in float32), fand die Ecke kein Gegenstück, und der Export wurde
  zurückgerollt (`1 file vertices match no corner`), je nach Mesh zufällig. Die Zuordnung sucht jetzt mit Toleranz
  1e-4.

## Unveröffentlicht – Etappe 4 (Texturierung)

Neu:
- **`vb.texture('#Asset', materials={...})`**: Materialschritt zwischen Bake und Merge. Presets (`wood`,
  `painted_metal`, `steel`, `iron`, `rope`, `plastic`, `rubber`) je Slot-Material oder Teil, mit
  Überschreibungen; prozedurale Schichten (Grundfarbe, Maserung, Kantenabnutzung aus Curvature, Schmutz aus AO,
  Rost, Kratzer, Detail-Höhe per RNM auf die gebackene Normal-Map) als 3D-Rauschen über die Weltposition, daher
  ohne Brüche an UV-Nähten. Läuft im Hintergrund-Worker; `merge` nimmt die Maps nach authored und vor gebacken.
  Doku: `docs/texturierung.md`.
- **Malschichten mit Übertragung**: `vb.paint('#Asset', png, map=...)` bindet ein Bild an das aktuelle UV-Layout;
  `vb.unwrap(..., paint='transfer')` überträgt die Schichten durch die Oberfläche auf ein neues Layout (Normal-xy
  mit der UV-Drehung gedreht) und prüft vorher Form, Platz und gestapelte Inseln.
- **Texturprüfungen** in `vb.qa`: `pbr.albedo`, `pbr.metal`, `tex.normal` (error), `tex.seam` (Korrelation der
  Farbverläufe beiderseits der UV-Nähte), mit `qa_view`-Ausschnitten im UV-Raum. Nur bei Assets mit `materials`;
  sonst warten sie nicht.

Geändert:
- **`texgen`**: Rauschen über eine Permutationstabelle (2,75× schneller), Kacheln in bis zu 4 Threads mit
  identischem Ergebnis.
- **Schritte mit bedingten Vorgängern**: `Step.requires(asset)` ergänzt `after`; `merge` hängt an `texture`, wenn
  Materialien gesetzt sind.

Behoben:
- **Verwaiste Worker**: Endete Blender während eines Auftrags, rechnete der Worker ihn zu Ende (ein Bake noch
  Minuten lang), obwohl ihn niemand mehr freigeben kann. Er beendet sich jetzt sofort, sobald sein Blender weg ist.
- **`vb.rollback` nach `unwrap`** löschte die Bake-Meshes, die `unwrap` an Ort und Stelle ändert, und ließ die
  Aufrufparameter stehen (Schritt danach `stale`). Rollback stellt jetzt UVs, Herkunftsstempel, Malschichten und
  Parameter wieder her.

## Unveröffentlicht – Etappe 3c (Spiel-Assets, Referenzabgleich)

Neu:
- **`vb.ref_compare('#Asset', 'wooden_crate_01')`**: misst ein Asset gegen ein Referenz-Prop (Poly-Haven-Id oder
  .glb/.gltf/.fbx/.obj) ohne Render und antwortet mit einer Zeile: Silhouetten-IoU vorn/seitlich/oben, Maße,
  Dreiecke, Texeldichte und Normal-Detail (Struktur/fein), alles als Verhältnis zur Referenz. Die Referenz wird nur
  für die Messung importiert und danach vollständig entfernt. Für die Silhouette wird sie auf das Asset geschoben
  (Mitte in x/y, Unterkante in z); beide müssen nach −Y schauen.
- **Ungespeicherte Dateien** legen ihr Ledger unter `unsaved_<pid>_<zufall>_<n>` ab: Windows vergibt Prozess-Ids neu,
  und eine neue Sitzung erbte sonst Assets und Waiver einer alten.
- **Nachbau der AAA-Referenz** `wooden_crate_01` (CC0, 4k) in `tests/fixtures/ref_crate.py` und
  **`scripts/ref_abgleich.py [--quick]`**: Bake, Merge, `qa(fix='safe')`, `ref_compare` und Bildpaare (Nachbau |
  Referenz) in Clay, Clay + Normal-Map und Material. Doku: `docs/referenz.md`.
- **`bake.high_flat`**: meldet Highs, die Rundungen flach schattiert zeigen; deren Facetten landen sonst in der
  Normal-Map. Zusammen 23 Prüfungen.

Geändert:
- **Bake-Vergleich**: Ein Pixel zählt als Abweichung erst, wenn im Umkreis keine passende Normale liegt, und zwar in
  beide Richtungen. Der Umkreis ist 1 px plus die Parallaxe des Reliefs (High-Abstand × tan Blickwinkel), höchstens
  3 px. Seillitzen und Fugen melden keine Scheinfehler mehr; fehlende Details fallen weiter auf.
- **Curvature**: Das Vorzeichen kommt aus der Eigenverdeckung des Teils über der echten Fläche statt aus der
  Vertex-Pointiness. Konkave Kanten, die an konvexen Ecken enden, und weiche Midpoly-Hohlkehlen sind jetzt dunkel,
  konvexe Midpoly-Fasen bleiben hell. Der Bake-Schritt hat Version 3, alte Maps backen neu.
- **`uv.density`**: Die Korrektur wählt die kleinste Zweierpotenz (quadratisch oder 2:1), die 90 % des Ziels
  erreicht, statt beide Seiten zu verdoppeln: 2048 bei 74 % wird 4096×2048 statt 4096². Bei geändertem
  Seitenverhältnis gilt 10 % Reserve; reicht auch das Plattform-Maximum nicht, gibt es keine Aktion mehr.
- **`unwrap` packt dichter**: Nach Blenders AABB-Packer läuft ein eigener Rechteck-Packer (`game/uvpack.py`:
  kleinstes umschließendes Rechteck je Insel, MaxRects, größter gemeinsamer Maßstab), das bessere Layout gewinnt.
  Rohre (Seile, Drähte, Griffe) bekommen eine Längsnaht statt Box-Charts, Charts schmaler als zwei Ränder hängen über
  eine gerade Knickkante am Nachbarn. Am Nachbau der Referenz: 151 statt 338 Inseln, 74 % statt 51 % UV-Nutzung,
  2445 statt 2027 px/m bei 4096².
- **Bake-Vergleich je Ansicht**: Ein Pixel einer Insel zählt in jeder Ansicht, die seine Fläche zu mindestens 0,75
  frontal sieht, statt die ganze Insel in einer Ansicht zu werten. Ein Rohr, das als ein Streifen abgewickelt ist,
  zeigt jeder Ansicht nur einen Teil und lag sonst zur Hälfte streifend im Bild. `qa_view` färbt nur gezählte Pixel.

Behoben:
- **`unwrap` war nicht deterministisch**: Das Anhängen dünner Charts durchlief Mengen von BMesh-Flächen, deren
  Reihenfolge von Speicheradressen abhängt; bei symmetrischen Teilen gewann je Lauf eine andere Knickkante (14, 16
  oder 18 Inseln an derselben Kiste). Charts und Kanten laufen jetzt nach Index, Gleichstände entscheidet der Index.
- **Bake-Vergleich über fremde Teile**: Ein Pixel zählt nicht mehr, wenn die Referenz dort ein anderes Teil zeigt
  (eigener Render-Pass mit der Teil-Id der Referenz). Innenliegende Seilknoten-Inseln wurden sonst gegen die
  Kistenwand verglichen. `bakecompare` Version 5.
- **„Kopie speichern“ einer ungespeicherten Datei** bog die Bildpfade auf den Store der Kopie um, ohne ihn
  anzulegen: Die Texturen fehlten, `merge` meldete `edited`, und `qa(fix='safe')` hielt an. Die Kopie bekommt jetzt
  ihr eigenes Ledger samt Store, die laufende Sitzung behält ihre Pfade.
- **Worker unter Linux**: Die Prüfung, ob der Prozess einer alten Worker-Sitzung noch läuft, warf bei Prozess-Ids
  über 2³¹ einen `OverflowError`. Dann scheiterte jeder weitere Worker-Start der Sitzung.
- **Nachbau `wooden_crate_01`**: Wo das Seil aus der Leistenbohrung kommt und wo die Knotenenden ansetzen, bog der
  Pfad enger als der Seilradius. Das Low hatte 85 gefaltete Kanten je Seil, das ergab Scheinbefunde im
  Bake-Vergleich. Engere Bögen werden jetzt ausgerundet (`_unkink`), das kurze Low-Stück läuft gerade in den Knoten.
- **Knoten im Nachbau**: Das Low war ein Ellipsoid um den offenen Kleeblattknoten, die Bake-Strahlen brauchten bis
  zum High im Mittel 14 mm, und `bake.compare` schlug am Knoten fehl. Jetzt schmiegt sich ein Ikosaeder (320 Dreiecke)
  an die Litzen: geschlossene Lücken, keine Kante über 30°, Strahlweg im Mittel 4,7 mm. Ein Kern im High schließt die
  Lücken des offenen Knotens, durch die sonst Strahlen ins Leere liefen.

## Unveröffentlicht – Etappe 3b (Spiel-Assets, Qualitätskontrolle)

Neu:
- **`vb.qa(fix='safe', max_iter=3, budget_s=)`**: Befunde tragen Korrekturen als Parameteränderungen (Käfig, Rand, Auflösung, Pivot, Bevel-Segmente, Glättungswinkel). Die Schleife wendet die Aktionen des frühesten Schritts an, rechnet nur Betroffenes neu und behält eine Runde nur, wenn die gewichtete Befundsumme sinkt; sonst stellt sie die alten Werte wieder her. Geschützte Schritte (edited, locked, frozen) stoppen sie, ein laufender Bake pausiert sie.
- **Bake-Vergleich per Render** (`bake.compare:<Teil>#<Insel>`): Ein Hintergrundauftrag rendert die Lows mit ihrer Normal-Map gegen das High bzw. den Bevel-Shader in acht Ansichten, mit ID-Pass für Teil und Insel. Gemeldet werden Inseln mit mehr als 3 % Pixeln über 15° Abweichung (ab 15 %: error). Zusammen 22 Prüfungen.
- **`qa_view(id)`** und `view mode='qa'`: markierter 256-px-Ausschnitt zu einem Befund (~90 Tokens). `target='#Asset'` liefert den **Prüfbogen**: Beauty, Drahtgitter, UV-Dichte, Bake-Abweichung, 600 px (~480 Tokens). Kommandozeile: `vibeblend view --qa ID|#Asset`.
- **Kalibrierung** an zwölf CC0-Props von Poly Haven (`tests/test_calibration.py`, `docs/kalibrierung.md`): Jede Topologie-, Schattierungs- und UV-Prüfung (`topo.*`, `shade.*`, `uv.*`) liegt bei höchstens 10 % Fehlalarmen. `sil.*`, `size.plausible`, `xform.pivot` und `budget.tris` sind nicht am Korpus geeicht (`docs/qa.md`).
- **Look-Renders**: `scripts/look_etappe3.py [--quick]` baut die Testkiste mit allen drei Wegen und rendert Beauty, Nahaufnahmen und Map-Ausschnitte mit einer Frage je Bild.
- **Doku**: `docs/qa.md`, `docs/kalibrierung.md`.

Geändert:
- **Schwellen nach der Kalibrierung**:
  - `topo.degenerate` misst die Form statt der absoluten Fläche.
  - `shade.faceted` läuft nicht auf `highlow`.
  - `uv.margin` meldet erst unter 2,5 px, über 1024 px Auflösung entsprechend mehr (Packziel `margin_px` unverändert).
  - `uv.density` streut 0,6–1,67 und zählt erst ab 2 % Flächenanteil.
  - Kollabierte Inseln zählen bei Rand und Dichte nicht.
  - `uv.outside` meldet Inseln auf der Kachelgrenze nicht mehr als „kreuzt UDIM-Grenze“.
- **Korrekturschleife nach dem Abschluss-Review**: Ein laufender Bake-Vergleich pausiert die Schleife, statt als
  „keine Befunde“ zu zählen. Ein Stopp in den Folgeläufen setzt die Werte der Runde zurück. Hat jemand einen
  Parameter der pausierten Runde geändert, bricht sie ab. Ein Käfig als Zahl gilt für die übrigen Teile weiter.
- **Bake-Vergleich**: Ein fehlgeschlagener Vergleich meldet `bake.compare:render` und wird je Eingabe einmal
  wiederholt. Inseln außerhalb der ersten UDIM-Kachel werden wirklich übersprungen.
- **`uv.density`**: Die Aktion schlägt wieder die nächste Zweierpotenz vor (256 → 512).
- **`vb.status` bei dichten Highs**: Digests von Meshes ab 200 000 Vertices werden je Änderung einmal berechnet (zweiter Status bei 1,2 Mio. Vertices: 7,6 s → unter 1,5 s).

## Unveröffentlicht – Etappe 3b-2 (Presets, Mehrfach-Finalize, Rechte)

Neu:
- **Material-Presets**: `stone`, `concrete`, `plaster`, `fabric`, `leather`, `ceramic`, an Fotoscans gemessen (Glanzband, Farbe, Rauheit).
- **Muster**: `weave` (Gewebe, stetig) und `pores` (Poren, spärlich) in `vb.texgen`.
- **Set-Prüfungen**: `set.texel`, `set.scale`, `set.pivot`, `set.naming` über mehrere Assets (`docs/qa.md`).
- **`vb.finalize_all(targets=None, budget_s=None)`**: mehrere Assets mit gemeinsamem Budget, danach die Set-Prüfungen; höchstens 15 Zeilen. Eine verweigerte Schrittantwort („refused“) zählt als gestoppt, nicht als geändert.
- **Rechte** (`docs/rechte.md`): Stufen `read`, `scene`, `files` (`VIBEBLEND_TIER`, `--tier`, Add-on-Einstellung) und eine Erlaubnisliste für Schreibordner (`VIBEBLEND_ALLOW`). Der Standard (`files`, `*`) ändert nichts.
- **Wächter**: Audit-Hook für Nutzer-Code (Schreiben, Löschen, Umbenennen, Prozessstarts), Datei-Operatoren, `export`/`engine_verify` brauchen `files`, `vb.rollback` eines Exports prüft die Erlaubnis vor dem Rückgängigmachen. Bei `read` werden Szenenänderungen zurückgenommen und gemeldet. Eine Leitplanke, keine Sandbox.
- **Protokoll**: jeder `exec` und `inspect` schreibt eine Zeile nach `exec-JJJJMMTT.jsonl`, standardmäßig an, Code unverändert, 14 Tage aufbewahrt; `VIBEBLEND_LOG=0` schaltet es aus (beim Start festgehalten).

## Unveröffentlicht – Etappe 3a (Spiel-Assets, Bakes)

Neu:
- **`vb.bake(maps=…)`**: neun Maps, Standard `normal`, `ao`, `curvature`, `thickness`, `position`, `id`; auf Wunsch `basecolor`, `metallic`, `roughness` aus den Principled-Eingängen. Tippfehler werden mit Vorschlag gemeldet.
- **Je Weg**:
  - `midpoly` bleibt flach im selben Atlas.
  - `bevelbake` bekommt gerundete Kanten aus dem Bevel-Shader.
  - `highlow` projiziert vom High samt Floatern.
  - Der Käfig ist automatisch, `cage=` (Zahl je Teil) oder ein `<Teil>_cage`-Objekt.
  - Fehlstrahlen erscheinen als `miss x.x%` in der Zeile.
- **AO je Baugruppe**: `rigid_groups` legt fest, was sich gegenseitig verschattet; bei `highlow` verschattet das High mit.
- **Einheiten**: Jede Map eines Teils und jede AO-Gruppe hat einen eigenen Schlüssel. Nur Geändertes wird neu gebacken; ein geöffneter Deckel backt nur seine Gruppe. Der Status fasst zusammen (`bake 9/14 done, todo: …`).
- **Supersampling**: automatisch 2× bis 2048 px, `supersample=` bis 8192 px; Normalen werden renormiert.
- **Textursets und UDIM**: eigene Bilder je Texturset und je Kachel (`.1001`, …).
- **Spielmaterial**: `merge` nimmt Normal und BaseColor aus verfassten, sonst gebackenen Maps. ORM bekommt R aus der gebackenen AO, G/B aus verfasstem ORM, sonst aus gebackener Roughness/Metallic. `merge` geht jetzt auch ganz ohne verfasste Maps.
- **`vb.qa`**: `bake.miss` (je Insel), `bake.overlap` (je Map, Spiegel-Stapel bei Position ausgenommen), `bake.cage`; zusammen 21 Prüfungen.
- **Doku**: `docs/bake.md`.

Geändert:
- **Bildnamen**: Gebackene Normal- und BaseColor-Maps heißen `T_<Asset>_Normal_Baked` / `_BaseColor_Baked`; die Namen ohne Zusatz gehören dem Spielmaterial von `merge`.
- **UDIM**: `bake` lehnt UDIM nicht mehr ab. Stattdessen lehnt `merge` UDIM bis Etappe 5 ab (Spielmaterial und Export).
- **Hilfsobjekte** (`_high`, `_cage`) zählen nicht mehr zur Anordnung: Sie zu verschieben macht `pivot`, `freeze` und `unwrap` nicht stale.

## Unveröffentlicht – Etappe 2 (Spiel-Assets, Geometrie)

Neu:
- **Profile**: `camera` (first_person 1024 px/m, third_person 512, topdown 217, ortho_2_5d 180, eigene Werte oder `camera_object`), `platform` (pc_high, console, mobile) und `importance` bestimmen Zieldichte, Bevel-Segmente, Texturgröße und die Dreiecks-Empfehlung. Unbekannte Namen werden mit Vorschlag gemeldet.
- **Drei Wege je Teil** (`part_workflows`): `midpoly`, `bevelbake` (nur Glättung, Radius für den Bake vermerkt) und `highlow`. **Paarung** über `_high`, `_high_<x>` (Floater), `_cage`, `_low` oder `pairs=`; verwaiste Highs mit Vorschlag.
- **`vb.pivot`**: Pivots `origin`, `base`, `center` oder ein Empty als eigener Schritt. `merge` und `export` lesen ihn.
- **`vb.highpoly`**: Verfasste Highs werden registriert und geprüft (Abstand, Floater). Automatische Highs entstehen per Stützkanten plus Subdivision oder per Voxel-Remesh (mit Warnung). **`vb.lowpoly`**: registriert das Low und vergleicht es mit dem Budget. Beide Schritte erscheinen im Status nur bei highlow-Teilen.
- **`unwrap`**:
  - Die Zieldichte kommt aus dem Profil.
  - `res='auto'` wählt die Texturgröße mit Kappung und nennt dabei die Auswege.
  - Nicht-quadratische Texturen bekommen isotrope Texel.
  - `udim=True` gibt es für Unreal.
  - `bake` liest die erreichte Auflösung.
- **`vb.qa` / `vb.qa_waive`**: 18 Prüfungen ohne Render mit stabilen IDs. Die Antwort ist eine Zeile bei sauberem Stand, sonst höchstens 12 Zeilen; Folgeläufe melden nur die Änderungen.
  - Topologie, Pivot, Shading, Silhouette, Budget, Benennung, Kollision, Größe.
  - UVs: Überlappung außer exakt gestapelter Spiegelung, Kacheln, Rand, Füllung, Dichte und Streuung, harte Kanten ohne Naht.
- **Schutz**:
  - `vb.adopt(name)` behält ein von Hand geändertes Ergebnis. Der Status zeigt dann `locked` bzw. `frozen`; `force=[name]` hebt die Adoption auf.
  - Kein Schritt tauscht ein Objekt aus, dessen Stempel anderer Schritte Handänderungen zeigen. Die Meldung nennt die Wege `uv='transfer'`, `adopt` und `force`.
  - `vb.freeze(uv='transfer')` überträgt UVs über die Oberfläche und stoppt sicher bei Mehrdeutigkeit.
  - Adoptierte Objekte tauscht kein anderer Schritt still aus. `unwrap` veröffentlicht kein Layout mit UVs außerhalb der Kachel.
  - Bei einem Profil-Tippfehler antwortet `vb.qa` mit einer Zeile statt mit einem Traceback.
- **Doku**: `docs/geometrie.md`.

Geändert:
- **midpoly**: kein Harden Normals und keine harten Kanten vor dem Bevel mehr. Blender 5.2 markierte sonst die Bevel-Ränder als hart, was einen Schattierungssprung von etwa 16° ergab. Die Weighted Normals halten ebene Flächen eben. Das Abwickeln trennt Inseln jetzt in der Bevel-Mitte (Kiste: 18 statt 36 Inseln).
- **Standardwerte**: `texel` und `res` sind jetzt `"auto"`. Die Kiste bekommt 4096×2048 statt 2048×2048.

Offen:
- **Etappe 3**: Bevel-Bake, Bake vom High, Reduktion aus dem High, Kalibrierung am Korpus.
- **Etappe 4**: PBR- und Nahtprüfung.
- **Etappe 5**: LOD-Prüfung, `merge='material'`/`'collection'`.

## Unveröffentlicht – Etappe 1b (Spiel-Assets, Engine-Seite)

Neu:
- **`vb.engine_verify`**: Der veröffentlichte Export wird in einem dauerhaften Testprojekt von Unreal Engine 5.9 oder Godot 4.7.2 geprüft (Hintergrundauftrag, `budget_s`). Die Antwort ist eine Zeile, etwa `engine_verify Crate: unreal meta pass, material pass, channels not_run`. (`channels` kam in Etappe 6 dazu.) Das Ergebnis steht im Ledger und im Manifest und gilt nur für die geprüften Dateien. Ein neuer Export macht die Prüfung `stale`.
- **`meta`**: Lage, Maße, Dreiecke, UV-Kanäle, Tangenten, Slots, Texturen (sRGB, Kompression, ORM-Kanäle), Kollision per Strahl je Körper, Sockets bzw. Marker sowie die 90°-Pose beweglicher Baugruppen.
- **`material`**:
  - Render in der Engine gegen Cycles-Referenzen unter vier Streiflichtern und einem Schlüssellicht. Der Normal-Map-Beitrag muss mit gleichem Vorzeichen auftauchen; ein gekippter Grünkanal oder eine fehlende Normal-Map fallen durch.
  - Die Helligkeitsverhältnisse der Albedo-Regionen erkennen BaseColor ohne sRGB.
  - Godot prüft Forward+ und Mobile.
  - Testkiste: Korrelation ≥ 0,989 bei korrektem Material, −0,86 bei gekipptem Grünkanal.
- **Störungsfrei**:
  - Engines laufen unter Windows auf einem unsichtbaren Desktop, mit niedriger Priorität, ohne Konsole und ohne Fokuswechsel.
  - Bei Vollbild-Anwendungen oder Spielen wird nichts gerendert (`material skipped (user busy)`); `meta` läuft trotzdem.
  - Hänger beendet ein Zeitlimit samt Prozessbaum.
- **`vibeblend ue-import` und `vibeblend godot-import`**: importieren einen Export samt Master-Material, Material-Instanzen bzw. Post-Import-Skript in ein eigenes Projekt und speichern ihn dort (mit Metadaten-Prüfung, ohne Render).
- **Engines finden** über `VIBEBLEND_UE` und `VIBEBLEND_GODOT`, sonst per Suche. Die Godot-Programmdatei wird kopiert, damit fremde Editor-Daten unberührt bleiben.
- **Doku**: `docs/engines.md` beschreibt Testprojekte, Prüfmethode, Socket-Benennung, gemessene Zeiten (Unreal 23,5 s, Godot 15 s je Prüfung) und offene Punkte.

## Unveröffentlicht – Etappe 1a (Spiel-Assets, Blender-Seite)

Neu:
- **Spiel-Asset-Pipeline** `vb.asset`, `vb.game_profile`, `vb.plan`, `vb.hardsurface`, `vb.freeze`, `vb.unwrap`, `vb.bake`, `vb.merge`, `vb.export_game`, `vb.status`, `vb.rollback`, `vb.cancel` (Entwurf: `docs/entwurf.md`). Jeder Schritt läuft in einer Schattenbau-Transaktion mit Rollback, prüft sein Ergebnis, stempelt die Herkunft und antwortet mit einer Zeile, etwa `bake Crate: ao 512x512, 2 groups, 1.1s HIP`. Unveränderte Schritte laufen nicht neu (`unchanged`), `inspect pipeline:<Asset>` zeigt je Schritt `done`, `stale`, `edited`, `conflict`, `missing` oder `failed`.
- **Schutz manueller Änderungen**: Von Hand oder per KI-Code geänderte Schritt-Ergebnisse (Geometrie, UVs, Spielmaterial samt ungespeicherter Pixel, Modifier) melden `edited` und werden nur mit `force` ersetzt. Von Hand gesetzte Modifier-Werte übernimmt der nächste Lauf.
- **Ledger und Store** neben der .blend-Datei (bzw. im Temp-Ordner bei ungespeicherter Datei): Schritt-Status, Eingabeschlüssel aus Facetten-Fingerabdrücken, Dateien nach Inhalts-Hash.
- **`plan`**: Teile, Baugruppen, Export-Meshes, Pivot, Kollision, Sockets und Textursets mit Konfliktmeldungen (gemischte Baugruppen, verwaiste Kollision). **`hardsurface`**: Glättung nach Winkel, größenabhängiger Bevel, Weighted Normals als Modifier. **`freeze`**: triangulierte Bake-Meshes mit starrer Transformation; reine Verschiebungen behalten Geometrie und UVs.
- **`unwrap`**: Nähte aus Kanten, Winkeln und Box-Charts, AABB-Packen mit einheitlicher Texeldichte, eigene Layouts als Funktion, Rand nach Auflösung. Die UV-Version bindet Malschichten; ein neues Layout unter gebundenen Ebenen ist ein `conflict`.
- **Bake-Worker**: dauerhafter Hintergrundprozess je Sitzung mit Aufträgen, Budget und Fortsetzen (`budget_s`), Abbruch (`vb.cancel`), Ausfall-Erkennung und Neustart. **AO je starrer Baugruppe** auf der GPU (HIP/CUDA/OptiX/oneAPI/Metal, sonst CPU), Zusammensetzen mit Dilation zu `T_<Asset>_AO`; nur geänderte Baugruppen werden neu gebacken (`2 groups (1 baked)`).
- **`merge`**: Export-Meshes je Baugruppe ohne Verschweißen mit exakten Normalen, Pivot aus Empty oder erstem Teil, Spielmaterial `M_<Asset>_<Texset>` mit BaseColor, Normal und ORM (AO aus dem Bake).
- **`export_game`**: Unreal mit einer FBX je Export-Mesh samt `UCX_`-Kollision, `SOCKET_`-Empties und `T_*_Normal_DX.png`; Godot mit einer GLB (Y-up, eingebettete Texturen, `-convcolonly`, Socket-Empties). Vor der Veröffentlichung importiert der Bake-Worker jede Datei in eine frische Szene (Maße, Dreiecke, Slots, UV-Kanäle, Kollision, Sockets), und Normalen, Tangenten und Bitangenten-Vorzeichen werden je Dreiecksecke direkt aus FBX und GLB mit dem Mesh verglichen. Ein Fehler veröffentlicht nichts. `manifest.json` je Ziel.
- **GPU automatisch**: bestes Cycles-Backend auch headless (`VIBEBLEND_GPU=0` erzwingt CPU). **Windows**: Blender auf allen Laufwerken und per Registry finden, Plugin-Start mit `vibeblend setup` als Rückfall, portabler Absturz-Test.
- **Benchmark** `tools/benchmark.py --section game`: Testkiste vom Fixture bis zum geprüften Export beider Engines in 2,3 s mit 200 Tokens Ausgabe; ein Lauf ohne Änderung 0,1 s; Transaktions-Overhead unter 0,5 ms auch neben 1M-Quad-Mesh und 4K-Bild; AO 2048² 5,4 s HIP gegen 14,6 s CPU (`docs/benchmark.md`).

## 1.2.0

Neu:
- **Szenen-Doktor** `inspect check` / `vb.check()`: schwebende, eingesunkene und sich durchdringende Objekte (dreiecksgenau per BVH), Objekte in anderen Objekten, negative oder nicht-uniforme Skalierung unter BEVEL & Co., fehlendes Licht, fehlende Kamera, Kamera in Geometrie, Einheitenfehler, schwere SUBSURF-Stufen, BOOLEAN ohne Objekt – jeweils mit Korrekturvorschlag. Höhen per Raycast, daher funktioniert er auch auf Gelände, Bühnen und Tischen. Sich berührende Teile zählen als ein Modell (ein schwebendes Auto wird als Ganzes gemeldet), Wandbilder und Deckenlampen sind kein „Schweben“, offene Schalen und Räume kein „Objekt versteckt“, kleine Überlappungen zwischen Teilen eines Modells (Tischbein in Platte) nur eine Notiz, überlappende Streukopien eine Zeile. 1500 Objekte auf 65 000-Polygon-Gelände in ~0,13 s.
- **Absturz- und Hänger-Wiederherstellung** (MCP-Bridge, headless): Stürzt Blender ab (z. B. Segfault durch freigegebene Mesh-Daten) oder antwortet es nicht innerhalb von `VIBEBLEND_TIMEOUT` Sekunden (Standard 600, z. B. Endlosschleife), startet die Bridge es neu, lädt den Schnappschuss vom Stand vor dem Aufruf und gibt der KI einen kurzen Bericht. Stirbt Blender zwischen zwei Aufrufen, wird der letzte Stand verlustfrei wiederhergestellt. Eine GUI-Instanz wird nie beendet; dort meldet die Bridge nur, dass Blender noch beschäftigt ist. Verwaiste Undo-Dateien abgestürzter Instanzen tauchen nicht mehr in `checkpoint list` auf und werden nach 12 h gelöscht.
- **Automatische Prüfung**: Nach jedem `python`-Aufruf werden neue oder verschobene Objekte geprüft (Szenen bis 500 Objekte, ~1 ms bei kleinen Szenen). Eine `check:`-Zeile erscheint nur bei Problemen, etwa „Ball floats 0.7m above Floor“. Abschaltbar mit `VIBEBLEND_AUTOCHECK=0`. Exakte Duplikate (Z-Fighting) meldet der volle Check. Instanz-Vorlagen von Geometry Nodes und Partikeln sowie nicht gerenderte Objekte werden ignoriert.
- **Licht-Abschätzung ohne Render** im vollen Check: Beleuchtungsstärke am Motiv aus Lampen und Welt, kalibriert an Cycles-Renders (Sonne, Punkt, Spot, Fläche, Welt, HDRI, Himmel; identisch in 4.2 und 5.3). Meldet zu dunkel oder überbelichtet mit Korrekturfaktor, Spots, die das Motiv verfehlen, abgewandte Flächenlichter, Lampen in geschlossenen Objekten und Sonnen von unten.
- **Materialprüfung ohne Render** (voller Check und automatisch nach Aufrufen, die Materialien anlegen, ändern oder zuweisen): fehlende Bilddateien und leere Bildknoten (rendern magenta), nichts am Material-Output (schwarz), Bildtexturen auf Meshes ohne UVs (eine flache Farbe), Daten-Maps (Roughness, Normal) in sRGB, Farbbilder in Non-Color, Bilder direkt am Normal-Eingang ohne Normal-Map-Knoten. Fehlende Bilder der Welt (HDRI) ebenso.
- **Normalen und Boolean-Cutter**: Der Doktor (auch automatisch für neue Objekte) meldet geschlossene Meshes, die innen-außen stehen oder gemischte Flächenrichtungen haben (typisch für `from_pydata`; bricht Glas, Volumen, Booleans, Backface-Culling), sowie offene oder umgedrehte Boolean-Cutter. Neuer Helfer **`vb.fix_normals(objs)`**.
- **Animationsbereich**: Der volle Check meldet Keyframes nach dem Szenenende oder vor dem Start (im Render abgeschnitten) und als Notiz lange Standbild-Strecken nach dem Animationsende (Standard-`frame_end` 250).
- **`vb.uv(objs, size=1)`**: UVs per Box-Projektion in Weltmaßstab (1 UV-Einheit = `size` Meter, gleiche Texturgröße auf allen Objekten, 65 000 Polygone in 0,2 s), `method='smart'` für Smart UV Project.
- **`vb.ground(o, on='Terrain')`** setzt Objekte per Raycast auf beliebige Flächen, `group=True` verschiebt mehrteilige Modelle gemeinsam.
- **`vb.scatter(..., spacing=)`**: Mindestabstand zwischen Kopien (Poisson-artig).

Korrigiert:
- `vb.scatter`: `ground_it` war wirkungslos, jetzt sitzen die Unterseiten der Kopien auf der Fläche (nicht ihre Ursprünge, sonst steckten z. B. Würfel halb im Boden). Gestreut wird nur auf nach oben zeigende Flächen, und die Dreiecksauswahl ist O(log n) statt O(n): 1500 Kopien auf 65 000 Polygonen in 0,12 s.
- `vb.apply(o, 'transforms')` drehte Meshes mit negativer Skalierung innen-außen (`Mesh.transform` invertiert dabei die Flächen) – ausgerechnet der Fix, den der Doktor für negative Skalierung vorschlägt. Die Flächen werden jetzt mitgedreht.
- `vb.studio()` legte immer einen neuen Boden an, auch wenn schon einer unter dem Motiv lag oder `studio()` erneut lief: koplanare Böden mit Z-Fighting. Ein vorhandener Boden auf Motivhöhe wird jetzt wiederverwendet. Ohne `target` zählen Bodenplatten nicht mehr zum Motiv (Lichter und Boden waren sonst auf die Bodenplatte statt auf das Objekt skaliert).
- `vb.frame_camera()` brach ohne Szenenkamera ab (genau das schlug der Szenen-Doktor bei „no scene camera“ vor). Jetzt legt es eine Kamera mit Dreiviertelansicht an.
- Szenen-Doktor in großen Szenen doppelt so schnell: Blenders `Object.users_collection` ist reines Python und durchsucht bei jedem Aufruf alle Collections (O(n²) über die Szene). Die Zuordnung wird jetzt einmal pro Prüfung aufgebaut. Gleiches gilt für den `#Collection`-Filter der Szenenübersicht.
- Diffs lassen Datenzeilen weg, die sich aus gelöschten Objekten ergeben (`-meshes:Cube` neben `-Cube`), z. B. nach `vb.clear()`.
- `vb.studio()` hatte feste Lichtstärken: kleine Objekte waren überbelichtet (mittlere Helligkeit 0,92 bei 0,2 m), große zu dunkel (0,05 bei 20 m). Die Energie skaliert jetzt mit der Motivgröße: 0,54 bis 0,58 von 0,2 m bis 20 m.
- `vb.world(sky=True)` setzt die Stärke standardmäßig auf 0,25. Blenders physikalischer Himmel überbelichtet bei 1.
- Nach einem zweiten unabhängigen Review: Boolean-Cutter werden nach ihren Modifiern geprüft (ein Plane mit SOLIDIFY ist geschlossen); lose Kanten machen kein Mesh „offen“; nicht angeschlossene Bildknoten, Node-Gruppen mit eigenem Normal-Map-Knoten und lineare Farbräume (EXR) lösen keine Materialwarnung mehr aus; absichtlich nach innen zeigende Räume und Himmelskuppeln um Kamera oder Objekte gelten nicht als „innen-außen“; `vb.fix_normals` und `vb.apply` erhalten Custom Normals (vorher bis zu 180° falsch); `vb.apply` transformiert Shape Keys mit; `vb.camera`/`vb.frame_camera` übernehmen nie die Kamera einer anderen Szene; `vb.uv` bildet geteilte Meshes nur einmal ab; der `#Collection`-Filter braucht auf 20 000 Objekten 0,04 s statt 11 s und findet `#Scene Collection` wieder.
- Ein Timeout wird nicht erneut an Blender gesendet (der Code lief sonst doppelt).
- Szenen-Doktor nach unabhängigem Review: gleich große, nur entlang einer Achse versetzte Quader (koplanare Flächen) werden als Durchdringung erkannt; die Standard-Collection gilt nicht mehr als „ein Modell“; an den Boden geparentete Objekte bleiben eigenständig; ein Gelände, auf das Geometry Nodes streuen, bleibt Boden; Gruppenkorrekturen nennen die Wurzelobjekte, und `vb.ground` misst den tiefsten Punkt inklusive Kindern; verschobene Empties prüfen ihre Kinder mit.
- Wiederherstellung: Schnappschüsse laufender Instanzen werden nie weggeräumt, ein benanntes `restore` ist der Wiederherstellungspunkt, bei abgeschalteten Schnappschüssen wird kein veralteter Stand zurückgeholt, der ganze Prozessbaum wird beendet (auch hinter einem Wrapper-Skript), und eine fehlgeschlagene Wiederherstellung löscht ihre Quelle nicht.
- Eine beschäftigte GUI-Instanz wird nie durch ein leeres headless Blender ersetzt; `VIBEBLEND_TIMEOUT` gilt auch für GUI-Verbindungen.

## 1.1.0

Neu:
- **Ausschnitt als Text**: `view` mit `mode='text'` bzw. `vb.frame()` meldet, welche Objekte im Bild, abgeschnitten (mit Kante) oder außerhalb sind, dazu Füllgrad, Zentrierung, Ränder und konkrete Korrekturen. Bei Kameraansichten, Renders und Material-Ansichten wird der Bericht automatisch angehängt, bei Renders und Material-Ansichten zusätzlich eine Belichtungszeile (zu dunkel, überbelichtet, Clipping).
- **`view target=`**: Ansichten auf bestimmte Objekte rahmen (`Name`, `A,B`, `Baum*`, `selected`), mit Namensvorschlägen bei Tippfehlern.
- **Poly Haven (CC0)**: `vb.ph_search`, `vb.ph_texture` (PBR-Material in echter Kachelgröße, Box-Projektion ohne UVs, korrekte Farbräume), `vb.ph_hdri`, `vb.ph_model`. Downloads werden gecacht. Blenders Einstellung „Online-Zugriff erlauben“ wird in der GUI respektiert.
- **Undo/Redo headless**: ein Schnappschuss vor jedem `python`-Aufruf (~2 ms bei 45 Objekten). Nur Aufrufe, die wirklich etwas ändern, werden zu Undo-Schritten (erkannt über Blenders Depsgraph). `checkpoint` akzeptiert `steps`.
- **`vb.reload_addon(name)`**: Add-on oder Extension nach Dateiänderungen neu laden (inkl. veraltetem Bytecode).
- Fehler melden die **schon erfolgten Teiländerungen**. Neue Objekte, die exakt auf einem bestehenden liegen, werden mit `!overlaps` markiert (typisch nach erneutem Ausführen).
- „Did you mean“ für unbekannte `vb`-Helfer. Importer-Geplapper (glTF/FBX `INFO`-Zeilen) wird ausgeblendet.

Korrigiert:
- Der Regex zum Kürzen von Tracebacks konnte bei abgeschnittenen Tracebacks exponentiell backtracken und Blender einfrieren. Er läuft jetzt in linearer Zeit; abgeschnittene Tracebacks werden auf ihren letzten Frame reduziert.
- Checkpoints verloren unbenutzte Datenblöcke (z. B. ein noch nicht zugewiesenes Material), Texte und Fake-User-Markierungen.
- `vb.frame_camera()` und der Ausschnittsbericht behandeln Bodenplatten zuverlässiger als Hintergrund.
- Automatische Ansichten (`persp`, `front`, `top`, `quad` …) rahmen exakt über die projizierten Eckpunkte statt über eine Bounding-Kugel und ignorieren Bodenplatten: Die Objekte füllen das Bild, statt winzig auf einer großen Fläche zu liegen.
- GPU-lose Vorschau: schnelles Entrauschen (gleiches Bild, ~35 % schneller), Szenenlichter werden in der Solid-Emulation ausgeblendet (wie Blenders Studio-Licht).
- `vb.shader()` lässt sich direkt an `vb.assign()` übergeben. `vb.help()` listete `shade` doppelt.
- Extension-Manifest: Berechtigungstexte halten die 64-Zeichen-Grenze des strikten Validators ein.
- CLI: kein BrokenPipe-Traceback mehr bei `vibeblend … | head`.

## 1.0.0

Erste Version: Add-on mit JSON- und MCP-HTTP-Server, Headless-Autostart, MCP-stdio-Bridge, CLI, `vb`-Helfer, Node-DSL, Szenen-Diffs, Live-API-Hinweise, Versions-Autofix, Checkpoints, Claude-Code-Plugin mit Skill und Subagent.
