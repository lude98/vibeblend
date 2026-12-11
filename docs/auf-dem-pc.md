# Läufe für den eigenen Rechner

Diese Läufe dauern in der Cloud-Umgebung (4 CPUs, keine GPU, keine Engines) Stunden oder gehen dort gar nicht. Mit
Blender und GPU auf dem eigenen Rechner sind sie ein Vielfaches schneller. Alle Befehle laufen im Repo-Ordner
(PowerShell; findet VibeBlend Blender nicht, vorher `$env:VIBEBLEND_BLENDER = "D:\Blender\...\blender.exe"`).

| # | Lauf | Befehl | Dauer hier (CPU) | Was zurückkommen soll |
|---|---|---|---|---|
| 1 | Nachbau der Referenzkiste mit dem Stand von heute | `python scripts/ref_abgleich.py --save look5.blend` | 60 min | erledigt in der Cloud (look5) |
| 2 | Nachbau mit 4096 px (Abnahme-Ziel) | `python scripts/ref_abgleich.py --res 4096 --out look5_4k --save look5_4k.blend` | 36 min | erledigt in der Cloud (look5_4k) |
| 3 | Volle Test-Suite | `python tools/run_tests.py` (parallel, ein Prozess je Testklasse; `test_godot_scripts` braucht `pip install gdtoolkit`, sonst übersprungen) | 20 min mit `-j 3` (seriell 91 min) | erledigt in der Cloud (658 Tests, 7 übersprungen ohne Engines) und unter Windows (siehe unten) |
| 4 | Engine-Läufe | `$env:VIBEBLEND_UE = "C:\Program Files\Epic Games\UE_5.9"; $env:VIBEBLEND_GODOT = "…\Godot.exe"; python -m unittest tests.test_engines_live -v` | geht hier nicht | die Testausgabe |
| 5 | Benchmarks Spiel-Assets | `python tools/benchmark.py --section game --out docs/benchmark-game.md` | misst AO-Bake GPU gegen CPU, braucht die GPU | die erzeugte Datei |
| 6 | Undo im Fenster | im Blender-Fenster `vb.finalize('#Crate')`, dann mehrmals Strg+Z | geht hier nicht | ob jeder Schritt einzeln zurückgeht („VibeBlend export“, „VibeBlend lod“ …) und `vb.status` die Schritte danach `stale` meldet |
| 7 | Ansichten mit GPU (Workbench/EEVEE) | die Befehle unter „7 – GPU-Ansichten“ (etwa 2 min) | geht hier nicht (ohne GPU rendert alles mit Cycles) | die drei Bilder und die Textausgabe |
| 8 | Rechte im Blender-Fenster | Einstellungen > Add-ons > VibeBlend: „Permission tier“ auf Read, dann `vb.mesh('cube', 'X')` über die Bridge (`vibeblend py` oder MCP, nicht die Python-Konsole von Blender: der Wächter sieht nur Code der Bridge); danach auf Scene, dann `vb.save('D:\\nein\\x.blend')`; danach auf Files mit „Allowed folders“ `D:\nein`, dasselbe nochmal | geht hier nicht (nur im Fenster sichtbar) | ob Read das Objekt zurücknimmt („read-only: changes undone“), Scene das Speichern mit „refused: write …“ ablehnt und Files mit dieser Erlaubnis speichert; ob `ping` den Zusatz „tier …“ zeigt |
| 9 | Lightmap in Unreal | `CrateUnreal` mit `lightmap=True`: `vb.merge`, `vb.export_game(engine='unreal')`, `vb.engine_verify` | geht hier nicht | `meta pass`, `uvs` 2, Lightmap-Index 1 (Index und Auflösung in `meta` sind die gesetzten Werte, nicht zurückgelesen: im Static-Mesh-Editor nachsehen). Dazu: LOD1 und höher bekommen keine Lightmap-Einstellungen (`generate_lightmap_u_vs` kann an bleiben): in den LOD-Quell-Modellen prüfen, ob Unreal dort eine eigene Lightmap-UV erzeugt. Bei Fehlern die Ausgabe von `vb.engine_verify`. |
| 10 | Lightmap in Godot | dasselbe mit `engine='godot'` | geht hier nicht | `meta pass`, `uvs` 2. Dazu: ob `meshes/light_baking=1` ohne neue UV2 importiert, und die Größe der gebackenen Lightmap (`LightmapGI` backen, Größe des Atlas): `vb_post_import.gd` setzt `lightmap_size_hint` je Mesh aus dem Manifest, ohne den Hinweis wären es 64x64. |
| 11 | Transparenz | Laterne mit `glass` (Material `Glass`: `{'preset': 'glass'}`, eigenes Set per `texsets=`) und ein Gitter mit `alpha_mode` `mask`: `vb.finalize`, `vb.engine_verify` in Unreal und Godot, dazu der Blick auf die Szene | geht hier nicht | `meta pass` mit `blend_modes` Translucent bzw. Masked (Unreal) und `transparency` ALPHA_DEPTH_PRE_PASS (4; ALPHA gilt auch) bzw. ALPHA_SCISSOR mit Schwelle 0,5 (Godot). Welchen Wert Godot für Blend wirklich setzt, bitte notieren. Im Bild: Glas durchscheinend, Gitterlöcher offen. Bei Fehlern die Ausgabe von `vb.engine_verify`. |
| 12 | ACMR in Godot | `CrateGodot` exportieren (`vb.export_game(engine='godot')`), dann `vb.engine_verify`; `values[<Mesh>]["acmr"]` aus `meta.json` gegen den dritten Wert `datei` von `checks.acmr` im Manifest (nicht gegen `nachher`) | geht hier nicht | Gleich: Godot behält die Reihenfolge. Kleiner: Godot sortiert selbst. Größer: Godot zerstört die Reihenfolge, Befund fürs Protokoll. |
| 13 | Kompression | `vb.asset('#Crate', compress={'ORM': 'high'})`, `vb.export_game` für Unreal und Godot, `vb.engine_verify`. In Unreal die Textur `T_Crate_ORM` öffnen, in Godot `Crate_T_Crate_ORM.png.import` ansehen. Dazu `platform='mobile'` mit Godot. | geht hier nicht | Unreal: `TC_BC7` auf ORM, `TC_NORMALMAP` auf Normal. Godot: `compress/mode=2`, `compress/high_quality=true` auf ORM. Mobile: `import_etc2_astc=true` im Prüfprojekt; der erste mobile Lauf in einem schon gefüllten Prüfprojekt importiert einmal alles neu. Unreal: ORM bei `high` ist `TC_BC7` mit sRGB aus (Sampler Linear Color); prüfen, ob die Material-Instanz „Sampler type is Masks, should be Linear Color“ zeigt (das Master hat einen Masks-Sampler). Bei Fehlern die Ausgabe von `vb.engine_verify`. Idee: .png.import vor dem ersten Import mit [params] vorbelegen (spart den zweiten Import) — am PC prüfen, ob Godot die Werte übernimmt (compress/mode=2). |
| 14 | Gelenk-Prop in Unreal 5.9 | `VIBEBLEND_UE` auf den Unreal-Ordner und `VIBEBLEND_BLENDER` setzen. Testkiste als Gelenk-Prop (`kind='jointed'`, Clip `Crate_Open`), `vb.finalize('#Crate', engine='unreal')`, `vb.engine_verify('#Crate')`; oder `python -m unittest tests.test_engines_live.JointedLive -v` | geht hier nicht | `meta pass`. Skelett genau `root` → `lid`, ohne Zusatz-Root `Armature`. Wurzelskalierung 1 (`SK_`/`AS_` in Zentimetern). `AS_Crate_Open` liegt am Skelett, Länge 1,208 s (29/24). Physics Asset vorhanden. Sockets `SOCKET_Handle`/`SOCKET_Hinge` am Skeletal Mesh. Dreiecke über `get_num_triangles` (fehlt es: eigener `warn:`-Befund). Dazu `values.SK_Crate.poses`: `checked` oder `unavailable`, also ob Unreal-Python Posen liest (`AnimPoseExtensions`); bei `unavailable` kommt `meta warn`, der Lauf bleibt Exit 0. |
| 15 | Gelenk-Prop in Godot 4.7.2 | dasselbe mit `engine='godot'` | geht hier nicht | `meta pass`. `Skeleton3D` mit `root`, `lid`. `AnimationPlayer` mit `Crate_Open`, Loop aus, mit `loop=True` an. Pose bei 1,2083 s: Deckelkante oben. Marker an `BoneAttachment3D`. Notieren (für 13.2): ob Godot 8 Einflüsse aus `JOINTS_1` liest. |
| 16 | Clip, dessen erstes Bild nicht die Ruhepose ist | Clip `Crate_Open` mit Deckel schon offen im ersten Bild (Key bei Frame 1 auf -90°), Export und `vb.engine_verify` in beiden Engines | geht hier nicht | Unreal: `AS_Crate_Open` startet offen (Pose bei 0 s offen, nicht Ruhe); Godot: Pose bei 0 s offen. Zeigt eine Engine die Ruhepose, ist der Clip-Start dort verloren: Befund fürs Protokoll. |
| 17 | Undo im Fenster | Gelenk-Prop fertig bauen, dann im Blender-Fenster `vb.rig('#Crate', force=['SKEL_Crate'])` (baut das Skelett neu), danach Strg+Z | geht hier nicht | Bestanden, wenn ein Strg+Z „VibeBlend rig“ zurücknimmt, `SKEL_Crate` wie vorher dasteht und kein `Armature` oder `Armature.001` in der Szene bleibt (das temporäre Objekt geht durch den Edit Mode). Sonst: die Ausgabe von `vb.status` und die Objektliste notieren. |
| 18 | Eigener KI-Korpus | 5–10 eigene Generator-Ausgaben (TRELLIS.2, Meshy …) in einen Ordner legen: `$env:VIBEBLEND_INTAKE_CORPUS = "D:\…"; python -m unittest tests.test_intake_corpus.Own -v` | geht hier nicht (keine eigenen Dateien) | je Datei die Zeilen `intake` und `clean` und die `intake.*`-Befunde, Fehlalarme markiert |
| 19 | Rückprojektion mit GPU, 2048 und 4096 px | `vb.intake(...)`, `vb.asset('#Name', res=4096)`, `vb.finalize('#Name')` | Bake auf der CPU: sehr lang | Bake-Zeit, Spitzenspeicher, ob `MAX_TRIS` 400000 schnell genug ist |
| 20 | Look-Abnahme KI-Asset | Ansichten des Assets neben dem rohen Import, mit `delight='auto'` und mit `vb.bake('#Name', delight=None)` | geht hier nicht (Fenster, GPU) | die Bilder und ob echte Farbe fehlt |
| 21 | Engine-Läufe mit KI-Asset | wie Lauf 4, zusätzlich `vb.engine_verify` auf einem KI-Asset | geht hier nicht | die Testausgabe |

## Ergebnis unter Windows (9. Dezember 2026)

Die volle Suite lief auf einem Windows-Rechner (Windows 11, Blender 5.2.2, ohne GPU):
637 Tests in 119 Klassen, 47 Minuten, 11 übersprungen (Engines). Was dabei auffiel und behoben ist:

- **numpy fehlte im Host-Python.** Sieben Testmodule (`test_texgen`, `test_chancheck`, `test_uvpack` …) rechnen
  außerhalb von Blender mit numpy und brachen beim Import ab. Abhilfe: `py -3 -m pip install numpy`.
- **Steam-Bibliothek auf einem anderen Laufwerk:** der Test las die echten Laufwerke des Rechners statt der
  vorgetäuschten; er täuscht sie jetzt mit vor.
- **Verwaiste Worker-Sitzung blieb liegen:** Windows löscht keine offene Datei, und der Worker schrieb noch in sein
  Log im Sitzungsordner. Er lenkt seine Ausgabe vor dem Aufräumen ins Nichts um (Schließen ließ Blender abstürzen).
- **Nahttest:** das Windows-Unwrap legt Nahtpartner weiter auseinander; der Testfehler (Rauschen auf den UVs) ist
  jetzt groß genug, dass der Bruch erkannt wird. Am Prüfer selbst war nichts falsch.
- **Vollbild-Erkennung:** Tests mit vorgetäuschten Engines lasen den echten Desktop („user busy (fullscreen game)“,
  sobald ein Vollbildprogramm lief); vorgetäuschte Engines fragen ihn nicht mehr ab.

Danach liefen alle zuvor roten Klassen grün durch. Offen bleiben die Läufe 4–6 (Engines, GPU, Fenster).

## Ergebnis der PC-Läufe (11. Dezember 2026)

Windows 11, Blender 5.2.2 mit Desktop-GPU (Cycles auf der GPU), Unreal 5.9, Godot 4.7.2. Die Fenster-Läufe öffneten
Blender mit einem eigenen Profil (die Einstellungen des Rechners blieben unberührt) und steuerten es über die Bridge,
ohne Maus und Tastatur; Strg+Z ist dabei der Bridge-Befehl `undo` (`bpy.ops.ed.undo` im Fenster).

**4, 14, 15 – Engine-Läufe.** Die ersten echten Läufe fanden dreizehn Fehler, alle behoben:

- Godot: `vb_meta.gd` brach mit „Cannot infer the type“ ab (gdtoolkit sieht das nicht; Godot `--check-only` schon).
- Godot: `get_bone_global_pose` liefert nach `seek` die Ruhepose; die Clip-Proben verketten jetzt die lokalen Posen.
- Unreal: ein Master ohne Emissive wurde in einem Lauf ohne Renderer umgebaut („this editor has no renderer“); eine
  Revisionsnotiz neben dem Master erzwingt den Umbau jetzt mit Renderer.
- Unreal 5.9 hat im Commandlet keine Instanz des `StaticMeshEditorSubsystem` (LOD-Import, Nanite): Rückfall auf den
  Klassen-Default; `post_edit_change` fehlt in Python.
- Unreal 5.9: mit Nanite ist LOD 0 der reduzierte Fallback (256 statt 296 Dreiecke); gezählt wird jetzt Nanite.
- Unreal 5.9 lässt LOD-Bildschirmgrößen (`auto_compute_lod_screen_size`, `source_models`) und Socket-Namen am
  Skeletal Mesh (`socket_name` read-only) nicht mehr aus Python setzen: beides ist jetzt `warn` mit Anleitung statt
  `fail`. Die LODs selbst kommen an (Dreiecke je LOD stimmen).
- Godot: Gelenk-Props standen in den Prüfbildern 0,25 m zu tief (Szene ohne Install-Transformation); nur der
  Silhouettenvergleich der Kanalpässe sah es, der Materialvergleich prüft keine Silhouette.
- Unreal: `read_render_target_raw` teilt ein Bild, dessen hellster Pixel über 1 liegt, durch diesen Wert. Das
  Metall-Glanzlicht (14-fach unter dem Licht `spec`) dunkelte so das ganze Bild ab, und Unreal wirkte matter als
  Blender. Jetzt `normalize=False`: alle 36 Bilder (Ansicht × Licht) liegen bei 0,96–1,03 des gemeinsamen Faktors,
  Roughness 0,65 log2 0,396 (Blender) gegen 0,395–0,398, Metall 4,0 gegen 4,0.
- Unreal 5.9: das Prüfprojekt rendert mit Shader-Modell 5, also immer den Nanite-Fallback, und den baut Unreal bei
  Explicit Tangents ohne Tangenten (keine Normal-Map). Für die Prüfbilder entsteht der Fallback jetzt aus dem vollen
  Mesh; offen bleibt der echte Import (Roadmap).
- Unreal: ein Mesh ohne `UCX_` bekam beim Import eine eigene 18-DOP-Hülle (`fallback_collision_type`); jetzt keine.
- Unreal 5.9: `get_reference_pose` nimmt das Skelett, nicht eine Pose; die Posenprüfung lief deshalb nie.
- Unreal: `SK_`/`AS_` waren in Metern geschrieben. Unreal legt den Faktor 100 dann als Skalierung auf den
  Wurzelknochen, und ein reiner Animationsimport verliert ihn: der Deckel stand im Clip 0,387 m daneben. Beide Dateien
  sind jetzt in Zentimetern (Knochen, Skin und Positions-Keys mal 100 auf Kopien), und die Wurzelskalierung wird
  wirklich geprüft (`transform_matrix` warf die Skalierung weg).
- Kanalprüfung: der gekippte Grünkanal fiel in Unreal nicht auf, weil das Detail der Kiste fast nur waagerecht liegt;
  die Korrelation wird jetzt auch je Achse geprüft.

Grün: `UnrealLive`, `GodotLive`, `JointedLive` (Unreal und Godot), `LodUnreal`, `LodGodot`, `CrateGodot` und
`CrateUnreal` (alle 8 Tests, Nanite: `meta pass, material pass, channels pass`; die Fehlerfälle `flip_green` und
`no_normal` fallen wie gewollt durch).

**Godot-Zeilen 10–13, 16, 21** (Testkiste bzw. KI-Kiste, `vb.engine_verify` mit `forward_plus` und `mobile`):

| # | Lauf | Ergebnis |
|---|---|---|
| 10 | Lightmap | `meta pass` (UV2 wie im Manifest), material und channels pass |
| 11 | Glas (`blend`) und Gitter (`mask`) | `meta pass` (Transparenz-Modi stimmen), material und channels pass, nachdem Alpha-Materialien aus dem Bildvergleich genommen werden (vorher Fehlalarm: die Blender-Referenz rendert alles deckend) |
| 12 | ACMR | pass; Manifest `checks.acmr` je Mesh vorher/nachher/Datei: 2,01/0,67/1,07 und 1,88/0,68/1,16 |
| 13 | Kompression `ORM: high`, dazu `platform='mobile'` | pass; `Crate_T_Crate_ORM.png.import`: `compress/mode=2`, `compress/high_quality=true`; Normal `compress/normal_map=1`; mobile setzt `import_etc2_astc=true` im Prüfprojekt |
| 16 | Clip startet offen | `meta pass`: Godot behält das erste Bild des Clips. material und channels pass, nachdem `vb_render.gd` Gelenk-Props an ihre Install-Transformation stellt (vorher stand die Kiste in den Godot-Bildern 0,25 m zu tief; die Datei hält das Skinned Mesh im Ursprung, Blender und Unreal setzen es an `install`) |
| 21 | KI-Kiste (`vb.intake` → `vb.finalize` → `vb.engine_verify`) | finalize 32 s (GPU-Bake 15 s bei 1024 px), meta, material und channels pass |

**Unreal-Zeilen 9–13, 16, 21:**

| # | Lauf | Ergebnis |
|---|---|---|
| 9 | Lightmap | `meta pass` (Lightmap-UV aus der Datei), material und channels pass |
| 11 | Glas (`blend`) und Gitter (`mask`) | meta, material und channels pass |
| 13 | Kompression `ORM: high` | meta, material und channels pass |
| 16 | Clip startet offen | `meta warn`: Dreiecke und Socket-Namen sind in Unreal 5.9 nicht aus Python lesbar bzw. setzbar. Die Posen blieben ungeprüft, weil `get_reference_pose` in Unreal 5.9 ein Skelett statt einer Pose nimmt; behoben. Danach zeigten sie einen echten Fehler: die Translationen der Animation kamen um den Faktor 100 zu klein an (Deckel 0,387 m daneben). Behoben mit `SK_`/`AS_` in Zentimetern; jetzt `poses: checked` ohne Befund, `meta warn` nur noch für Dreiecke und Sockets |
| 21 | KI-Kiste | finalize 38 s, material und channels pass; meta fiel zuerst durch: Unreal erzeugte beim Import selbst eine konvexe Hülle, obwohl das Asset keine Kollision hat. Behoben (`fallback_collision_type` NONE), danach meta pass |

**20 – Look eines KI-Assets.** KI-Kiste mit 60 000 Dreiecken und eingebackenem Licht, Blätter (oben Material, unten
Clay) vom rohen Import, nach `vb.finalize` mit `delight='auto'` und nach `vb.bake(delight=None)`. finalize 113 s
(Auflösung aus der Texeldichte 4096×2048, GPU-Bake 46 s). Holzfarbe und Stahlschiene bleiben erhalten; `auto` hellt den
eingebackenen Schatten unter der Schiene auf, ohne die Grundfarbe zu verschieben, `None` lässt ihn wie im Import
(Rotkanal im Blatt direkt unter der Schiene 118 statt 110, auf der freien Fläche 127 in beiden Fällen).
Befund: das Loch, das `clean` schließt, wurde in beiden Fällen ein schwarzer Fleck. Die Rückprojektion schoss durch
das Loch im Import und traf die Innenwand von hinten. Behoben: solche Texel der Farb-Maps nehmen die Farbe ihrer
Umgebung an (`docs/bake.md`, Test `test_filled_hole_takes_the_surrounding_colour`).

**5 – Benchmarks: gelaufen** ([benchmark-game.md](benchmark-game.md)). Testkiste von der Grobform bis zum geprüften
Export in 7,3 s und 249 Tokens; alle Budgets aus Spec 20 eingehalten. AO-Bake 2048² mit GPU 58 s, mit CPU 114 s; bei
512² sind beide etwa gleich schnell (5 gegen 7 s, die Übergabe an den Worker überwiegt). Befund: das Skript rief
`pivot` nicht auf, `merge` und `export` liefen nie, und `vb.finalize` meldete „unverändert“ mit sieben Zeilen. Behoben.

**19 – Große KI-Importe.** 200 000 Dreiecke bei 2048 px: finalize 176 s (GPU-Bake 90 s bei Supersampling 2),
Spitzenspeicher des Bake-Workers 5,4 GB; `lowpoly` halbiert auf 96 000 Dreiecke. 1 Mio. Dreiecke lief nach 15 Minuten
in den Timeout, 500 000 nach 90 Minuten. Die Schrittmessung bei 500 000 Dreiecken: `clean` kappt in 20 s auf 400 000,
`lowpoly` reduziert nicht weiter, und `unwrap` hing an zwei Stellen. Beide sind behoben:

- der eigene UV-Packer: etwa kubisch in der Inselzahl. Ab 400 Inseln bleibt jetzt Blenders Layout.
- Blenders `mesh_linked_uv_islands`: quadratisch in der Inselgröße, über 20 Minuten. Ersetzt durch Union-Find.

Danach braucht `unwrap` auf dem Low mit 400 000 Dreiecken 75 s (608 Inseln, davon 56 s Blenders Minimum-Stretch-Unwrap).
Offen:

- `lowpoly` reduziert nicht, weil schon die Halbierung die Silhouettengrenze von 0,5 px reißt. Das liegt am Maximum
  über alle Messpunkte: Nur 6 von 337 000 Punkten liegen darüber, das 99,9-%-Quantil liegt bei 0,41 px.
- Die unwrap-Zeile meldet auf diesem Low eine UV-Nutzung von 107 %, also überlappende UVs. Der 1-Mio.-Lauf
  hängt nicht mehr (Bau 81 s, Intake 14 s, finalize 156 s), endet aber bei `unwrap` mit „UVs outside the 0-1
  tile“, zurückgerollt. Blenders Layout für über 400 Inseln passt hier also nicht in die Kachel; noch nicht
  untersucht. Danach den Bake bei 2048 und 4096 px messen.

`MAX_TRIS` bleibt bei 400 000.

**6 – Undo im Fenster: bestanden.** Jeder Schritt, der etwas tat, ist ein eigener Undo-Schritt; Schritte mit
`: unchanged` legen keinen an. Nach `vb.finalize` (lief: plan, pivot, unwrap, export, qa) nimmt Strg+Z der Reihe nach
qa, export und unwrap zurück; ab unwrap meldet `vb.status` `unwrap stale (the file holds another run: undo or an
older save)` und alles danach `stale`. Exportierte Dateien liegen außerhalb von Undo und bleiben `done`. Schritte ohne
sichtbare Änderung (plan, pivot, qa) brauchen trotzdem ein Strg+Z.
Befund aus dem ersten Durchgang, behoben: jeder Bridge-Aufruf legte im Fenster den Undo-Punkt „VibeBlend exec“ an,
auch reine Abfragen wie `vb.status`. Das erste Strg+Z traf dann nur die letzte Abfrage, und viele Abfragen schoben
echte Schritte aus Blenders Undo-Verlauf (32 Schritte). Jetzt bekommt ein Aufruf nur dann einen eigenen Undo-Schritt,
wenn er nach seinem letzten Schritt noch etwas geändert hat (Szenen-Diff, Custom Properties, Depsgraph-Update).

**7 – GPU-Ansichten: bestanden.** Blatt oben rot, unten grau; id-Ansicht einfarbig mit `Box #e63939 @(50%,50%)`;
`photo_compare` gegen sich selbst: IoU 0,99, Bänder 0,97–0,99, `lum`, `sat`, `spread` 1,00. Einziger Hinweis war
`detail 0.52x`: Rauschen des Cycles-Fotos auf einer glatten Fläche (beide Werte unter 0,003). Hinweise auf `detail`
kommen jetzt erst ab einem Wert von 0,005 auf einer der beiden Seiten.

**8 – Rechte im Fenster: bestanden.** `ping` zeigt `tier read`, `tier scene`, `tier files allow 1 dirs`. Read:
`vb.mesh` meldet `read-only: changes undone`, das Objekt ist weg. Scene: `vb.save` wird mit `refused: write … (tier
scene)` abgelehnt. Files mit erlaubtem Ordner: Speichern im Ordner geht, außerhalb `refused: write … (tier files)`.
Der Temp-Ordner gilt immer als erlaubt (Ledger, Caches): ein Test dieser Zeile braucht ein Ziel außerhalb davon.

**17 – Undo nach `vb.rig(force=…)`: bestanden.** Ein Strg+Z („VibeBlend rig“), auch mit Status-Abfragen dazwischen:
`SKEL_Crate` steht wie vorher da, ohne `Armature`; die Sicherung `~vbhist~…~SKEL_Crate`, die der Schritt anlegt,
verschwindet mit. `vb.status` meldet danach `rig stale` und für skin und animation `rig not done`.

## Was die Läufe zeigen sollen

**1 – Nachbau mit dem Stand von heute.** Lief in der Cloud (look5, `docs/referenz.md`, Look-Abnahme 3): 6 statt 25
offene Befunde, Bauzeit 3605 s. Offen sind 2 `bake.compare` am Seil, die auch frontal abweichen (einer davon error),
2 weitere als Parallaxe, `pbr.albedo` (Eisen, referenztreu) und `uv.density` (2048 statt 4096 px).

**2 – 4096 px.** Lief in der Cloud (look5_4k, `docs/referenz.md`, Look-Abnahme 4): nur noch `pbr.albedo` am Eisen
(Ruling), Texeldichte 1,07×, Bauzeit 2142 s. Die Abnahme ist erfüllt.

**3 – Volle Suite.** Lief in der Cloud auf 6126d60: 523 OK, 8 übersprungen (7 Engine-Live-Tests, Kalibrier-Korpus).
Danach geändert nur der Bake-Vergleich (v7); `test_game_qa` und `test_game_bake` dazu: 100 OK.

**4 – Engine-Läufe.** Die Live-Tests prüfen Meta, Material und LODs am Testkasten (BaseColor, Normal, ORM). Neu seit
den optionalen Maps (Emissive, Height) und noch nie in einer Engine gelaufen: Das Unreal-Skript rüstet einen vorhandenen
Master um (Parameter `Emissive` und `EmissiveStrength`, Default-Textur `T_VB_Default_Black`) und importiert `_Height`
als Graustufen (`TC_GRAYSCALE`). Ebenfalls neu: `CrateUnreal.test_nanite_explicit_tangents` (Nanite mit Explicit
Tangents, Profil `nanite=True`) das Glanzverhalten in `material` (sechstes Licht `spec`) und die Kanalpässe (`channels`, Ersatzmaterial `M_VB_Channels` in Unreal bzw. Ersatz-Shader in Godot). Für `channels` erwarten die Live-Tests `pass` beim guten Export und `fail` bei gekipptem Grünkanal und linearer BaseColor; die Schwellen in `game/chancheck.py` sind geschätzt. Schlägt dabei etwas fehl, bitte die Ausgabe von `vb.engine_verify` mitbringen. Ein
Asset mit Leuchten zum Ausprobieren: beim Testkasten `vb.texture('#Crate', materials={'Body': {'preset': 'plastic',
'emission': (1.0, 0.4, 0.1), 'emission_strength': 4.0}}, height=True)`, dann `vb.finalize('#Crate')`.

**5 – Benchmarks.** `--out` auf eine neue Datei, damit `docs/benchmark.md` (Blender 5.2.2, VibeBlend 1.2.0) nicht
überschrieben wird.

**14 und 15 – Gelenk-Props.** Beide Läufe sind neu (13.1), die Engine-Aufrufe in `ue_verify.py` und `vb_meta.gd`
sind ohne Engine geschrieben und ungeprüft. Besonders: die Unreal-Pose-API (`AnimPoseExtensions`:
`get_reference_pose`, `get_bone_pose`, `get_bone_names`), der Rückfall über `bone_tree`, `get_num_triangles` am
Skeletal Mesh, die Property-Namen des Interchange-Imports und `add_socket`. Fehlt eine, ist `meta warn` das erwartete
Ergebnis, kein Fehler: bitte notieren, welche. Bei `fail` die Ausgabe von `vb.engine_verify` mitbringen.

**16 und 17 – Clip-Start und Undo.** Der Clip-Start prüft, ob die Engine das erste Bild eines Clips behält (Proben bei
Start, Mitte, Ende). Undo ist nur im Fenster sichtbar.

**7 – GPU-Ansichten.** Die Tests laufen ohne GPU; diese Pfade sind nur mit Attrappe geprüft. Im Repo-Ordner:

```powershell
$env:PYTHONPATH = "$PWD\src"
"vb.clear(); vb.mesh('cube','Box',size=1,loc=(0,0,0.5),mat=vb.mat('Red',color='#d01010',rough=0.2)); vb.camera(loc=(3,-3,2.2),target=(0,0,0.5)); vb.light('SUN',energy=3); vb.render(r'$env:TEMP\vb_foto.png',res=(320,240))" | py -3 -m vibeblend py
py -3 -m vibeblend view -v sheet -s 1024 -o "$env:TEMP\vb_sheet.jpg"
py -3 -m vibeblend view -v front --shading id -o "$env:TEMP\vb_id.jpg"
"print(vb.photo_compare(r'$env:TEMP\vb_foto.png'))" | py -3 -m vibeblend py
py -3 -m vibeblend stop
```

Erwartet: im Blatt oben die rote Kiste, unten dieselben Ansichten in einem Grau (vorher auch unten rot). Die
id-Ansicht ist einfarbig, darunter die Zeile `Box #… @(50%,…)`. `photo_compare` vergleicht die Kiste mit sich selbst:
IoU ab 0,97 und in der Zeile `colour (ours/photo)` alle Faktoren zwischen 0,85 und 1,18, keine Farb-Hinweise (vorher
kam das eigene Farbbild aus Workbench ohne Glanz und Szenenlicht).

**18 bis 21 – KI-Eingang** (`docs/intake.md`). Der CC0-Korpus (`tests/corpus/manifest.json`, `tests.test_intake_corpus.CC0`) läuft
ohne den PC auf den zwischengespeicherten Dateien und misst die Fehlalarme der Prüfungen. Was nur eigene Dateien, die GPU und ein Fenster zeigen, steht hier. Lauf 18
kalibriert `KEEP_MARGIN`, `FRAG_GAP`, `HOLE_AUTO` und `LIGHT_R` an echten Dateien (nichts
neu geladen). Lauf 19 entscheidet, ob `MAX_TRIS` bleibt. Lauf 20 beantwortet, ob die Entbeleuchtung echte Farbe in Mulden
schont.

## Windows-Schnelltest (etwa 10 Minuten)

VibeBlend lief bisher nur unter Linux. Dieser Durchgang prüft, was unter Windows anders ist: Blender finden,
Headless-Start, Sonderzeichen durch eine Pipe (so liest Claude Code die Ausgabe), das Skript `vb` in Git Bash, ein
zweiter Server auf demselben Port, die Prozessprüfung ohne `os.kill` und das Ledger beim ersten Speichern auf einem
anderen Laufwerk. Alles in PowerShell im Repo-Ordner; `py -3` ist der Python-Starter von python.org (ohne ihn `python`).
Kommt etwas anderes heraus als erwartet: die Ausgabe und `$env:TEMP\vibeblend_headless_9878.log` mitbringen.

**1 – Unit-Tests für Windows** (etwa 1 min, startet Blender viermal kurz):

```powershell
$env:PYTHONPATH = "$PWD\src"
py -3 -m unittest tests.test_platform -v
```

Erwartet: `Ran 20 tests`, `OK (skipped=4)` (die vier `Wrapper`-Tests brauchen ein POSIX-Python mit `sh`; das
Skript selbst prüft Schritt 4).

**2 – Blender finden und Headless starten:**

```powershell
py -3 -m vibeblend doctor
py -3 -m vibeblend start
py -3 -m vibeblend py -c "import bpy; print(bpy.app.version_string, len(bpy.data.objects))"
```

Erwartet: `vibeblend 1.2.0 | python 3.… | win32`, `blender: D:\…\blender.exe (5.…)`, zweimal `not running`, dann
`headless Blender ready on :9878` (der erste Start prüft die GPU, bis etwa eine Minute) und z. B. `5.2.2 LTS 3`.
Findet `doctor` Blender nicht: `$env:VIBEBLEND_BLENDER = "D:\Blender"` (der Ordner genügt; eine Steam-Installation
wird nach dem Versionsordner neben `blender.exe` einsortiert, nicht mehr hinter jede ältere Installation).
Optional: das PowerShell-Fenster schließen, ein neues öffnen, `$env:PYTHONPATH` wieder setzen und
`py -3 -m vibeblend status` – der Server läuft weiter (eigene, unsichtbare Konsole).

**3 – Ansicht als Bild:**

```powershell
py -3 -m vibeblend view -v persp -s 256 -o "$env:TEMP\vb_view.jpg"
```

Erwartet: `persp 256x144 ~49 img-tokens … file:C:/Users/…/vb_view.jpg`; die Datei lässt sich öffnen.

**4 – Sonderzeichen durch die Pipe und `vb` in Git Bash** (so ruft Claude Code VibeBlend auf):

```powershell
Set-Content -Encoding UTF8 "$env:TEMP\vb_smoke.py" "print('Größe → ≈ ✓')"
$t = $env:TEMP -replace '\\', '/'
& "$env:ProgramFiles\Git\bin\bash.exe" -c "skills/blender/scripts/vb py '$t/vb_smoke.py' > '$t/vb_smoke.txt'; echo rc=`$?"
Get-Content -Encoding UTF8 "$env:TEMP\vb_smoke.txt"
```

Erwartet: `rc=0` und `Größe → ≈ ✓`. Vorher kamen hier `bad interpreter` (Skript mit CRLF ausgecheckt),
`Python was not found` (der Store-Platzhalter `python3`) oder `UnicodeEncodeError: 'charmap' codec can't encode`.
Meldet Git Bash noch `bad interpreter`, ist `vb` vor diesem Stand mit CRLF ausgecheckt worden:
`Remove-Item skills\blender\scripts\vb; git checkout -- skills/blender/scripts/vb`.

**5 – Zweiter Server auf demselben Port muss scheitern:**

```powershell
py -3 -c "from vibeblend.launcher import start_headless; start_headless(port=9878, log=r'$env:TEMP\vb_zweiter.log')"
Select-String 10048 "$env:TEMP\vb_zweiter.log"
```

Erwartet: nach wenigen Sekunden `RuntimeError: headless Blender exited (…)` und im Log `[WinError 10048]` (Adresse
schon belegt). Kommt keine Fehlermeldung, teilen sich zwei Blender den Port (der Fehler, den dieser Stand behebt):
`Get-Process blender` zeigt dann zwei; den jüngeren im Task-Manager beenden.

**6 – Prozessprüfung und Ledger auf einem anderen Laufwerk** (Temp liegt auf C:, gespeichert wird auf D:):

```powershell
@'
import os, sys, tempfile, importlib
P = vb.__name__.rpartition('.')[0]
G = sys.modules[P + '.game']
pids = importlib.import_module(P + '.pids')
print('pids:', pids.alive(os.getpid()), pids.alive(4000000))
p = os.path.join(tempfile.gettempdir(), 'vb_smoke.bin')
with open(p, 'wb') as f:
    f.write(b'smoke')
L = G.ledger.current()
L.store.put_file(p)
L.save()
print('vorher:', L.root)
os.makedirs(r'D:\vb_smoke', exist_ok=True)
bpy.ops.wm.save_as_mainfile(filepath=r'D:\vb_smoke\t.blend')
print('nachher:', G.ledger.current().root, os.path.exists(L.root))
'@ | py -3 -m vibeblend py
```

Erwartet: `pids: True False` (Blender läuft danach weiter; `os.kill(pid, 0)` hätte ihn beendet),
`vorher: C:\Users\…\Temp\vibeblend\unsaved_…`, `Info: Saved as "t.blend"` und `nachher: D:\vb_smoke\t.vibeblend False`
(der Ordner unter Temp ist weg; vorher blieb er mit einem `PermissionError` im Log stehen). Liegt Temp ebenfalls auf D:,
prüft der Schritt nur das Umbenennen.

**7 – Aufräumen:**

```powershell
py -3 -m vibeblend stop
Remove-Item -Recurse -Force D:\vb_smoke, "$env:TEMP\vb_*"
```

Erwartet: `bye`.
