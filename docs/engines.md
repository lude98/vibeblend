# Engine-Prüfung und Engine-Import (Etappe 1b)

VibeBlend prüft einen veröffentlichten Spiel-Export in der echten Engine: Unreal Engine 5.9 und Godot 4.7.2. Die Prüfung läuft im Hintergrund und ohne sichtbares Fenster. Dieselben Skripte importieren den Export auf Wunsch in ein eigenes Projekt.

```python
vb.export_game('#Crate', engine='unreal', out='D:/Exports/Crate')
vb.engine_verify('#Crate')          # engine_verify Crate: unreal meta pass, material pass, channels pass
```

```
vibeblend ue-import D:/Exports/Crate --project D:/Game/Game.uproject [--dest /Game/Props/Crate]
vibeblend godot-import D:/Exports/Crate --project D:/GodotGame [--dest res://props/crate]
```

## Engines finden

- `VIBEBLEND_UE`: Engine-Ordner (z. B. `C:/Program Files/Epic Games/UE_5.9`) oder direkt `UnrealEditor-Cmd.exe`.
- `VIBEBLEND_GODOT`: die Godot-Programmdatei.
- Ohne Variable durchsucht VibeBlend die üblichen Installationsorte auf allen Laufwerken und nimmt die neueste Version.
- Fehlt die Engine, antwortet `engine_verify` mit einer Zeile wie `unreal not found (set VIBEBLEND_UE)`, und der Schritt steht auf `failed`.

## Testprojekte

Der Arbeitsordner ist `VIBEBLEND_ENGINE_HOME`, sonst `%LOCALAPPDATA%\vibeblend\engines` bzw. `~/.local/share/vibeblend/engines`.

- **Unreal:** `ue-<M.m>/VBVerify/VBVerify.uproject` mit Python-Plugin, D3D12 und festen Render-Einstellungen: kein Lumen, keine Auto-Belichtung, kein Anti-Aliasing, keine virtuellen Schatten, virtuelle Texturen an (UDIM). Die Prüfkarte `Content/VibeBlend/VerifyMap.umap` wird vor jedem Lauf gelöscht.
- **Godot:** `godot-<M.m.p>/` enthält eine Kopie der Programmdatei mit `._sc_` und das Projekt `project/`. Die Kopie hat eigene Editor-Daten, deshalb bleiben die Einstellungen einer self-contained Godot-Installation des Nutzers unberührt. Die VibeBlend-Skripte liegen unter `res://vibeblend/`, Importe unter `res://vb/<Asset>`.

Beide Projekte bleiben erhalten. Shader und importierte Daten liegen danach im Cache.

Pro Projekt läuft immer nur ein Engine-Lauf, auch über zwei Blender-Sitzungen oder Blender und die Kommandozeile
hinweg (`ue-import`, `godot-import` in Nutzerprojekte genauso). Der Lauf legt `.vibeblend.lock` mit Prozess-Id und
Rechnername in den Projektordner. Ein zweiter Lauf wartet bis zu 30 min darauf; Abbrechen beendet das Warten. Danach
meldet er `engine project busy: another VibeBlend run (pid …) holds …`. Gehört die Sperre einem Prozess dieses Rechners,
der nicht mehr läuft, oder ist sie älter als einen Tag, übernimmt der neue Lauf sie.

## Störungsfreiheit

- Unter Windows startet jeder Engine-Prozess auf einem eigenen, unsichtbaren Desktop (`vibeblend_render`), mit niedriger Priorität und ohne Konsole. Das Fenster bekommt nie den Fokus. In allen Testläufen blieb das Vordergrundfenster unverändert (`fg_changes 0`).
- Läuft beim Nutzer eine Vollbild-Anwendung, ein Spiel oder eine Präsentation (`SHQueryUserNotificationState` ∉ {1, 5, 6}), rendert VibeBlend nicht. `material` meldet dann `skipped (user busy)`, `meta` läuft trotzdem. Der nächste Aufruf rendert nach, sobald der Nutzer frei ist (kein `unchanged`). Der erste Unreal-Lauf im Testprojekt kompiliert minutenlang Shader und wartet deshalb ganz (`meta skipped (user busy; first run compiles shaders)`). VibeBlend prüft das vor jeder Ansicht und vor dem Engine-Render erneut: Wer mitten im Auftrag ein Spiel startet, bekommt keine weiteren Renders. Testhook: `VIBEBLEND_TEST_BUSY=1` (oder `after:N`: frei für die ersten N Prüfungen). Läufe mit einer Test-Engine (`fake=`) lesen nur den Hook, nicht den Desktop: Die Tests laufen auch, während ein Vollbildprogramm läuft.
- Ein Zeitlimit beendet den ganzen Prozessbaum des Desktops. Der Schritt meldet dann `failed` mit einer Zeile und dem Logpfad, und der nächste Aufruf startet neu. `vb.cancel` und ein ersetzender Auftrag beenden einen laufenden Engine-Prozess sofort.

## Ablauf von `engine_verify`

Der Bake-Worker führt einen Auftrag pro Aufruf aus. `budget_s` (Standard 25 s) begrenzt das Warten. Ein weiterer Aufruf holt das Ergebnis ab.

1. **Blender-Referenzen** (Cycles, nur direktes Licht, schwarze Welt, scharfe Sonne) je Ansicht:
   - die sechs Lichter key, h+, h−, v+, v− und spec;
   - dieselben Lichter mit Normal-Map-Stärke 0 (`*_flat`);
   - die Albedo;
   - die Kanalpässe `one`, `basecolor`, `normal`, `normal_flat`, `roughness`, `metallic`, `ao` (Emission, siehe `channels`; `basecolor` nur mit BaseColor-Map, die ORM-Pässe nur mit ORM-Map).
2. **Engine-Lauf:** Import mit dem regulären Import-Skript, Metadaten-Prüfung (`meta`), Offscreen-Render derselben Ansichten und danach die Kanalpässe mit einem Ersatzmaterial.
   Jede Aufnahme zeigt wie Blenders Referenzen die Export-Meshes selbst (LOD0): Unreal erzwingt LOD0
   (`ForcedLodModel`), Godot schaltet die Sichtbereiche ab, blendet die LOD-Stufen des Auftrags aus und nutzt keine
   automatischen Mesh-LODs (`mesh_lod_threshold` 0). Die Kamera steht Ansichtsgröße · 4 + 2 m entfernt, beim Props
   also 5,7 m; Godot zeigte dort sonst `SM_Props_LOD1` (LOD0 nur bis 2,4 m).
3. **Vergleich** je Renderer und Ansicht: Licht-Bilder mit `lightcheck.py`, Kanalpässe mit `chancheck.py`.
4. **Ergebnis:** Das Ergebnis geht in den Ledger und in den Manifest-Eintrag (`verify`). Es gilt nur, solange der Export-Digest stimmt. Ein neuer Export macht die Prüfung `stale`.

### `meta`

Geprüft werden:

- Lage (Einbautransformation), Maße und Dreiecke;
- UV-Kanäle, Tangenten und Material-Slots;
- Texturen: sRGB nur für BaseColor, Normal-Kompression, ORM-Kanäle (Roughness G, Metallic B);
- Kollision: Unreal schießt Strahlen durch die Mitte jedes Körpers gegen alle Körper, Godot vergleicht die Grenzen
  der Körperpunkte. Der Unreal-Import nimmt nur die `UCX_`-Körper der Datei; eine eigene Hülle für ein Mesh ohne
  Kollision erzeugt er nicht (`fallback_collision_type` NONE, Unreals Vorgabe wäre ein 18-DOP);
- Sockets bzw. Marker;
- ACMR (nur Godot, nur Information, kein Befund): `values[<Mesh>]["acmr"]` ist die ACMR der importierten Flächen (FIFO 16),
  zum Vergleich mit dem dritten Wert (`datei`) von `checks.acmr` im Manifest (nicht mit `nachher`: der zählt Blender-Vertices);
- Pose: Teile einer späteren Baugruppe werden um 90° um die X-Achse ihres Pivots gedreht, und ihre Sockets müssen folgen.
- Nanite (nur Unreal, Profil `nanite=True`): Der Import baut Nanite und schaltet **Explicit Tangents** ein, damit
  Nanite mit den MikkTSpace-Tangenten der Datei schattiert, gegen die die Normal-Map gebacken ist, statt eigene
  abzuleiten. `meta` liest beides zurück (`Nanite without explicit tangents: ...`). Das Manifest trägt
  `"nanite": true`; ein Umschalten macht Export und `engine_verify` `stale`.

### `material`

**Streiflicht-Test (Normal-Map).** Vier Streiflichter treffen die Fläche jeweils 20° über der Oberfläche; dazu kommt ein Schlüssellicht 30° neben der Kamera. Je Streiflicht L wird das Bild durch das Schlüssellicht-Bild desselben Renderers geteilt. Albedo und Texturfilterung kürzen sich dadurch heraus. Anschließend wird durch Blenders Verhältnis ohne Normal-Map geteilt, damit die geometrische Schattierung wegfällt. Ein Hochpass (Fenster 6 px) entfernt konstante Neigungen je Fläche. Übrig bleibt der Beitrag der Normal-Map. Er muss im Engine-Bild mit gleichem Vorzeichen wieder auftauchen.

- Korrelation ≥ 0,5 je Licht, sonst `fail`.
- Amplitude unter 10 % der Blender-Amplitude bedeutet „Engine zeigt kein Detail“, ebenfalls `fail`.
- Ohne Normal-Map-Detail lautet das Ergebnis `skipped (no normal detail)`.

Ausgeschlossen sind:

- Pixel ±3 px um geometrische Kanten und Schattengrenzen. Dort schattieren Engines anders.
- Detail, das nur von einem Licht eines Paares beleuchtet wird. Es wird mit diesem einen Licht geprüft.

**Helligkeitsverhältnisse (Farbraum).** Die Albedo-Regionen werden unter dem Schlüssellicht miteinander verglichen. Abweichung > 0,5 in log2 bedeutet `fail`, etwa bei BaseColor ohne sRGB. Regionen mit Albedo 0 (Metall) zählen nicht mit.

**Glanzverhalten (Rauheit, Metallic).** Das sechste Licht `spec` kommt genau aus Kamerarichtung, also aus der Spiegelrichtung der zugewandten Fläche. Sein Glanzpunkt wächst, je glatter die Fläche ist, und bei Metall. Beim Schlüssellicht liegt der Glanzpunkt 15° daneben.

- Je Region aus Blenders Kanalpässen `roughness` und `metallic` wird der Median von log2(I_spec / I_key) verglichen. Ohne diese Pässe gelten die Albedo-Regionen.
- Innerhalb eines Renderers kürzen sich Belichtung und Albedo heraus. Pixel im Schatten des Schlüssellichts zählen nicht.
- Weicht eine Region um mehr als 1,0 ab (Faktor 2), lautet das Ergebnis `fail`. Glänzender heißt „roughness not wired or too low?“, matter heißt „roughness too high or metallic not wired?“.
- Sehr glatte Regionen werden bei 16-fach gekappt, weil die Spitzenhöhe von der Lichtgröße abhängt.

Für die Testkiste gilt nach GGX mit F0 0,04: Holz (Rauheit 0,65) liegt bei 2^0,27, Stahl (Metall, 0,35) bei 2^4,9. Ohne Metallic-Eingang fällt Stahl auf 2^1,2, ohne Rauheit-Eingang (0,5) auf 2^2,0. Beides bedeutet `fail`.

Die Spezifikation verlangt das „Glanzverhalten unter einer Umgebung“. Eine Umgebungs-Map wird aber in Cycles, Unreal (Sky Light) und Godot (Radiance-Map) verschieden gefiltert und integriert. Deshalb prüft VibeBlend den Glanz mit einem gerichteten Licht aus der Spiegelrichtung; alle drei Renderer rechnen dafür dasselbe GGX.

Gemessen mit der Testkiste (Vorderansicht; Korrelation je Achse):

| Fall | Unreal (deferred) | Godot (Forward+ / Mobile) |
|------|-------------------|---------------------------|
| korrekt, Layout A | h 0,989, v 0,989 | 0,997 / 0,994 |
| korrekt, Layout B | h 0,995, v 0,990 | 0,997 / 0,997 |
| Grünkanal gekippt | v −0,86 → fail | v −0,86 → fail |
| ohne Normal-Map | Amplitude ≤ 0,03 → fail | Amplitude ≤ 0,003 → fail |
| BaseColor linear | Verhältnisse log2 0,84 / 1,36 → fail | – |

Das Glanzverhalten ist in dieser Tabelle noch nicht gemessen; es kam nach den Engine-Läufen dazu.

### `channels`

Die Engine rendert jede Ansicht noch einmal mit einem unbeleuchteten Ersatzmaterial auf jedem Slot. Es liest die importierten Texturen und Tangenten und gibt je Pass genau einen Kanal aus:

| Pass | Inhalt |
|------|--------|
| `one` | Konstante 1: Abdeckung (Silhouette) und Belichtungsfaktor der Engine |
| `basecolor` | BaseColor, linear |
| `normal` | Weltnormale mit Normal-Map als n · 0,5 + 0,5, in den Achsen der Engine |
| `roughness`, `metallic`, `ao` | die ORM-Kanäle G, B, R |

Blender rendert dieselben Pässe aus den Arbeits-Maps (Emission, Cycles) und zusätzlich `normal_flat`, die Schattierungsnormale ohne Normal-Map. Unreal nutzt dafür das Master-Material `/Game/VibeBlend/M_VB_Channels` (unlit, Gewichte je Pass) mit einer Instanz je Slot. Godot nutzt einen Shader, der aus jedem `BaseMaterial3D` Texturen, Kanalwahl und Faktoren übernimmt.

Die Engines rendern immer alle sechs Pässe, Blender `basecolor` nur, wenn ein Material eine BaseColor-Map hat, und
`roughness`, `metallic`, `ao` nur mit ORM-Map. Ohne Map zeigt die Engine bloß den Standardwert ihres Ersatzmaterials
für eine fehlende Textur; ein Vergleich sagte nichts über den Export. Solche Pässe werden nicht verglichen.
`result.json` führt sie je Ansicht als `skipped` mit Grund (`no BaseColor map in Blender`, `no ORM map in Blender`).
Fehlt dagegen ein Pass, den Blender hat, im Engine-Ergebnis, lautet das Ergebnis `fail`
(`engine channel images missing (basecolor)`).

Verglichen werden nur innere Pixel. Beide Masken werden um 3 px erodiert. Geometrische Kanten (Normalenknick > 10° in `normal_flat`, ±2 px) fallen heraus.

- **Silhouette:** Pixel, die mehr als 2 px neben der anderen Maske liegen. Mehr als 0,5 % der Asset-Fläche (mindestens 20 px) bedeutet `fail` („silhouette off by …“).
- **BaseColor:** Vergleich sRGB-kodiert. Median ≤ 0,04 und 90 % ≤ 0,12. Passt das Engine-Bild zu Blenders sRGB-kodierten Werten, lautet der Hinweis „read as linear: sRGB off?“.
- **Roughness, Metallic, AO:** Median ≤ 0,05 und 90 % ≤ 0,15. Gleicht ein falscher Kanal einem anderen ORM-Kanal, lautet der Hinweis „looks like metallic: ORM channels swapped?“.
- **Normal:** Winkel zwischen den Weltnormalen, Median ≤ 6° und 90 % ≤ 20°. Dazu kommt das Detail der Normal-Map, also die Abweichung von `normal_flat` an Pixeln mit mehr als 3° Neigung. Korrelation < 0 bedeutet „mirrored … green channel flipped?“, < 0,5 bedeutet „lost“. Eine Amplitude außerhalb 0,5–2 bedeutet „x as strong as in Blender“.

Die Pässe sind linear und ohne Tonemapping. Die Belichtung der Engine kürzt sich heraus, weil jeder Pass durch den 90-%-Wert von `one` geteilt wird. Achsen: Unreal (x, −y, z), Godot (x, −z, y), jeweils in Blender-Achsen umgerechnet. Ist das Asset in einer Ansicht kleiner als 50 innere Pixel, lautet das Ergebnis `skipped`.

`material` und `channels` ergänzen sich:

- `material` sieht, was beim Licht ankommt (Shader-Verdrahtung, Tangenten-Basis).
- `channels` sieht, was die Engine aus den Texturen liest (Kanalbelegung, sRGB, Grünkanal, Silhouette).

Ein Unreal-Master ohne Normal-Eingang fällt deshalb nur in `material` durch. In Godot verliert dabei das importierte Material selbst die Normal-Map, also fallen beide Prüfungen durch. Ein vollständig geprüfter Export braucht `meta`, `material` und `channels` mit `pass`.

## UDIM in Unreal

Ein UDIM-Export (`vb.unwrap(udim=True)`) liefert je Map die Kacheln `T_<Asset>_<Map>.1001.png`, `.1002.png`, … Das
Manifest nennt sie je Texturset (`"udim": {"main": 3}`), der Auftrag gibt Unreal die Datei der Kachel 1001. Unreal
findet die übrigen über den Namen und legt eine virtuelle Textur `T_<Asset>_<Map>` an. Virtuelle Texturen brauchen
virtuelle Sampler. Deshalb nehmen die Slots eines UDIM-Sets `M_VB_Master_VT` und für die Kanalpässe
`M_VB_Channels_VT`, mit eigenen Standardtexturen `T_VB_Default_*_VT`.

- Das Testprojekt hat `r.VirtualTextures=True` in `DefaultEngine.ini`. Nach dem Update kompiliert Unreal die Shader
  einmal neu.
- `vibeblend ue-import` in ein eigenes Projekt: Sind virtuelle Texturen dort aus, meldet `meta` den Befund `UDIM
  needs virtual textures: Project Settings > Engine > Rendering > Virtual Textures …`. Eine UDIM-Textur, die nicht
  virtuell ankommt, meldet `<Map>: UDIM texture is not virtual: its tiles are lost`.
- Godot kennt kein UDIM. `vb.unwrap(udim=True)` lehnt dort ab.

## Transparenz

Ein Slot mit `expect.alpha` (Modus `mask` oder `blend`, siehe `docs/texturierung.md`) bekommt in Unreal eine eigene
Master-Variante. Opake Slots bleiben bei `M_VB_Master`.

| Modus | Unreal | Godot |
|---|---|---|
| `mask` | `M_VB_Master_Masked`: Blend-Modus Masked, Alpha von BaseColor an Opacity Mask, Clip 0,5. Ein anderer Cutoff steht als `base_property_overrides` (`opacity_mask_clip_value`) in der Instanz | `transparency` = `TRANSPARENCY_ALPHA_SCISSOR`, `alpha_scissor_threshold` höchstens 0,01 neben dem Cutoff |
| `blend` | `M_VB_Master_Translucent`: Blend-Modus Translucent, Alpha an Opacity | `transparency` = `TRANSPARENCY_ALPHA_DEPTH_PRE_PASS` (so importiert Godot `alphaMode` BLEND) oder `TRANSPARENCY_ALPHA` |

UDIM-Sets nehmen die `_VT`-Varianten (`M_VB_Master_Masked_VT`, `M_VB_Master_Translucent_VT`). `meta` prüft in Unreal den
Blend-Modus des Eltern-Materials je Alpha-Slot (`<Mesh>: slot <Slot> blend mode <ist>, expected <soll>`) und hält ihn
unter `values.<Mesh>.blend_modes`. Godot meldet `<Mesh>: <Material> transparency <n>, expected alpha scissor (mask)`
bzw. `alpha scissor threshold`, `expected alpha (blend)`; die Werte stehen unter `values.<Mesh>.alpha`.

## Lightmap

Mit `lightmap=` am Asset (`docs/geometrie.md`) trägt jedes Export-Mesh eine zweite UV-Ebene `UVLightmap`. Das Manifest
nennt sie je Eintrag: `"lightmap": {"SM_Crate_Body": 64}` (Auflösung je Mesh; ohne `lightmap=` fehlt der Schlüssel) und
erwartet `uvs` = 2.

| Engine | Was der Import tut |
|---|---|
| Unreal | nutzt die eigene UV2: `generate_lightmap_u_vs` aus, Lightmap-Koordinatenindex 1, Lightmap-Auflösung aus dem Manifest. Der Befund `<Mesh>: not loaded, lightmap settings not set` heißt: das Mesh kam nicht an. `meta.values.<Mesh>.lightmap` hält Index und Auflösung, die das Skript gesetzt hat (nicht zurückgelesen). LOD1 und höher bekommen keine Lightmap-Einstellungen. |
| Godot | `.glb.import` bekommt `meshes/light_baking=1` (Static, nutzt die vorhandene UV2; Godots Vorgabe, hier ausdrücklich gesetzt). `lightmap_texel_size` gilt nur bei `light_baking=2` (neue UV2) und fehlt deshalb. `vb_post_import.gd` setzt je Mesh `ArrayMesh.lightmap_size_hint` = Auflösung aus dem Manifest; ohne den Hinweis backt `LightmapGI` mit 64x64. |

Ohne `lightmap=` bleibt der Import unverändert: Unreal erzeugt die Lightmap-UV wie bisher selbst, Godot setzt nichts.
Ein bestehender Import in einem eigenen Projekt behält seine übrigen Einstellungen.

## Texturkompression

Der Asset-Schlüssel `compress` setzt die Kompression je Map: `vb.asset('#Crate', compress={'ORM': 'high'})`. Maps:
`BaseColor`, `Normal`, `ORM`, `Emissive`, `Height`. Stufen: `normal` (Standard) und `high`. Das Manifest nennt sie je
Eintrag (`"compress": {Map: Stufe}`, `"platform"`). Eine unbekannte Map oder Stufe bricht den Export mit einem Vorschlag ab.

Bei KI-Assets (`vb.intake`) trägt jeder Eintrag `"provenance": {file, sha256, tool, license}` (Datei, SHA-256, Werkzeug, Lizenz); eine Änderung am Eintrag exportiert neu. Sonst fehlt der Schlüssel.

| Map | Unreal `normal` | Unreal `high` | Godot (beide) | Godot `high` |
|---|---|---|---|---|
| BaseColor | `TC_DEFAULT` | `TC_BC7` | `compress/mode=2`, `compress/normal_map=2` | `compress/high_quality=true` |
| Normal | `TC_NORMALMAP` | `TC_NORMALMAP` | `compress/mode=2`, `compress/normal_map=1` | `compress/high_quality=true` |
| ORM | `TC_MASKS` | `TC_BC7` | `compress/mode=2`, `compress/normal_map=2` | `compress/high_quality=true` |
| Emissive | `TC_DEFAULT` | `TC_BC7` | wie BaseColor | wie BaseColor |
| Height | `TC_GRAYSCALE` | `TC_GRAYSCALE` | `compress/mode=2`, `compress/normal_map=2` | `compress/high_quality=true` |

Alle Godot-Maps bekommen `mipmaps/generate=true`.

`compress` führt nur den Export neu aus. `platform` und andere Profilschlüssel führen die ganze Pipeline neu aus: `vb.finalize`.

| Thema | Verhalten |
|---|---|
| Unreal | `ue_verify.py` setzt `compression_settings` aus `JOB["compress"]["unreal"]` und prüft denselben Wert. Ohne `compress` im Job gelten die bisherigen Werte. |
| Godot | Nach dem ersten Import setzt VibeBlend die Werte in die `.png.import` der ausgepackten Texturen und importiert einmal neu. |
| Android | `platform='mobile'` schaltet im Prüfprojekt `rendering/textures/vram_compression/import_etc2_astc=true` ein. Unreal wählt ASTC/ETC2 beim Kochen aus denselben `TC_*`-Werten. |
| Eigenes Projekt | `project.godot` bleibt unberührt. In `.png.import` ändert VibeBlend nur Dateien, die der erste Import neu angelegt hat. Bestehende Textur-Einstellungen bleiben. |
| Verify-Projekt | Das gemeinsame Prüfprojekt legt seine Texturen bei jedem Lauf neu an: es importiert zweimal je Lauf (etwa 7 s). |
| Erster Import | In einem eigenen Projekt gilt `compress` nur für Texturen, die zum ersten Mal importiert werden. Schon importierte Texturen behalten die Einstellungen des Nutzers. |
| Schätzung | `tex.compress:<Set>` schätzt den Fehler von BC1 (ORM bei `normal`) und BC5 (Normal) auf bis zu 4096 Blöcken. BC1 ist eine Näherung mit 5:6:5-Endpunkten und Floor/Ceil-Verfeinerung. Bei `high` (BC7) entfällt die ORM-Schätzung. |

## Socket-Benennung

In Blender heißen Sockets `SOCKET_<Name>`, mit einem je Mesh eindeutigen Namen, etwa `SOCKET_Hinge`.

- **Unreal:** Die FBX enthält die Sockets als Kinder des Meshes. Unreal bildet den Socket-Namen aus dem Teil hinter `SOCKET_`, hier also `Hinge`.
- **Godot:** Das Post-Import-Skript macht aus jedem `SOCKET_*` einen `Marker3D` ohne Präfix. `-convcolonly` (UCX) ergibt `StaticBody3D/CollisionShape3D` mit konvexer Hülle als Kind des Meshes, `-colonly` (verfasste UBX, USP, UCP) dasselbe mit den Dreiecken des Körpers.
- **Achsen:** Unreal `(x, −y, z)·100`, Godot `(x, z, −y)`. Auftrag und Manifest rechnen in Blender-Welt, Meter, Z oben.

## Namen nach der Bereinigung

Die Namen bleiben auch nach der Bereinigung durch die Engine eindeutig (Spezifikation §17). Unreal-FNames und
Dateinamen unter Windows unterscheiden keine Groß- und Kleinschreibung. Andere Zeichen als Buchstaben, Ziffern, `_` und
`-` werden zu `_`. `plan` vergleicht in dieser Form:

- Export-Meshes, Texture-Sets und die Sockets je Mesh. Zwei gleiche Namen sind ein Fehler, etwa
  `export meshes SM_Crate and sm crate: one name in the engine (sm_crate; …)`.
- Ein Name mit anderen Zeichen warnt: `SM Crate: becomes SM_Crate in the engine`.

## Offscreen-Render

- **Unreal:** Der Render läuft im Commandlet (`-AllowCommandletRendering -dx12`) mit einem orthografischen `SceneCapture2D` (`SCS_SCENE_COLOR_HDR`, `RTF_RGBA32F`), nachdem die Shader fertig geladen sind. Ausgelesen wird über `read_render_target_raw` mit `normalize=False`: Sonst teilt Unreal ein Bild, dessen hellster
Pixel über 1 liegt, durch diesen Wert, und ein einzelnes Glanzlicht dunkelt das ganze Bild ab. Reine Metadaten-Läufe in einem vorbereiteten Projekt starten mit `-nullrhi`. Imports und der erste Lauf in einem Projekt brauchen ein RHI, weil sie Materialien kompilieren.
- **Godot:** `SubViewport` mit HDR-2D, schwarzer Umgebung und linearem Tonemapping, `DirectionalLight3D`, je Renderer ein Lauf (`--rendering-method forward_plus|mobile`).
- **Bildformat `.f32`:** `b"VBF1"` + `uint32` Breite, Höhe, Kanäle (little-endian) + float32-Daten, oberste Zeile zuerst, linear.

## CLI-Importe

`ue-import` und `godot-import` importieren jedes Asset des Manifests für die Engine in das angegebene Projekt und speichern es dort. Dabei läuft die Metadaten-Prüfung mit, aber kein Render. Die Ausgabe ist eine Zeile je Asset, z. B. `ue-import Crate: meta pass -> /Game/VibeBlend/Crate (16.6 s)`. Bei einem Fehler endet der Befehl mit Exit-Code 1 und nennt Log oder Bericht.

- Das Projekt muss zur gefundenen Engine passen (Unreal `EngineAssociation`, Godot `config/features`), sonst bricht der Befehl ab: `project is for Unreal 5.8, found 5.9.0 (set VIBEBLEND_UE)`. Ohne Versionsangabe (Quell-Build, eigene Zuordnung) wird nicht geprüft.
- Während einer Vollbild-Anwendung importiert der Befehl nichts, weil Importe Materialien und Shader kompilieren.
- Ein erneuter Import setzt Material-Instanzen auf die Werte von VibeBlend zurück; eigene Änderungen an ihnen gehen verloren.

- **Unreal:**
  - Das Projekt braucht das Plugin „Python Editor Script Plugin“.
  - Ablage: Meshes, Texturen und Material-Instanzen unter `--dest` (Standard `/Game/VibeBlend/<Asset>`), das Master-Material `M_VB_Master` unter `/Game/VibeBlend`.
  - Der Editor sollte das Projekt währenddessen nicht geöffnet haben (nicht geprüft).
- **Godot:**
  - Ablage: Die GLB liegt unter `--dest` (Standard `res://vb/<Asset>`).
  - Ein vorhandenes `.import` behält seine Einstellungen und bekommt nur das Post-Import-Skript.
  - `res://vibeblend/` erhält `vb_post_import.gd` und das Prüfskript `vb_meta.gd`.

## Gemessene Zeiten

Testkiste, Windows 11, Desktop-GPU:

| Vorgang | Zeit |
|---------|------|
| `engine_verify` Unreal, warm | 23,5 s gesamt (Blender-Referenzen ~7 s, Engine 15,5 s) |
| `engine_verify` Godot, warm | 15 s gesamt (Engine 6,7 s für beide Renderer) |
| `ue-import` in ein frisches Projekt | 16,6 s |
| `godot-import` in ein frisches Projekt | 6,7 s |
| erster Unreal-Lauf auf einem Rechner (Shader in den gemeinsamen Cache) | 5–6,5 min, einmalig |

## Gelenk-Props

Props mit `kind='jointed'` (Deckel, Türen, Hebel) gehen als Skeletal Mesh in die Engine. Jede starre Gruppe ist ein Knochen. Regeln und Aufrufe stehen in `skills/blender/reference/rigs.md`.

| Datei | Engine | Inhalt |
|---|---|---|
| `SK_<Asset>.fbx` | Unreal | Skelett (`root`, Kinder) und das gewichtete Mesh in der Ruhepose |
| `AS_<Asset>_<Clip>.fbx` | Unreal | ein Clip je Datei, am Skelett des `SK_` |
| `<Asset>.glb` | Godot | Mesh mit Skin und alle Clips als Animationen |
| `manifest.json` | beide | `skeleton` (Knochen, Ruhepose, Sockets) und `animations` (Länge, Loop, Proben) |

**Warum `Armature` und Zentimeter.** Unreal macht aus einem FBX-Armature-Knoten mit anderem Namen einen
zusätzlichen Wurzelknochen. Der Export benennt das Armature deshalb `Armature` (die Spec nennt das Risiko Zusatz-Root).
`SK_` und `AS_` stehen in Zentimetern: Einheit 1, jeder Knoten mit Skalierung 1, Ruhepose der Knochen, Skin und
Positions-Keys der Clips auf Kopien mit 100 skaliert. Eine Datei in Metern rechnet Unreal beim Import über eine
Skalierung am obersten Knoten um. Interchange legt sie als Faktor 100 auf den Wurzelknochen, die Knochen bleiben in
Metern. Der reine Animations-Import verliert den Faktor, der Clip bewegt die Knochen dann um Meter, gelesen als
Zentimeter (UE 5.9: Deckel in der Ruhepose bei 30 cm, im Clip bei 0,3 cm). Der Export prüft Einheit 1 und Skalierung 1
in beiden Dateien. `engine_verify` prüft den Zusatz-Root, die Skalierung der Wurzel (`scale`) und die Posen der Clips.

**Sockets nur im Manifest.** Unreal liest Sockets von Skelett-Knochen nicht aus der FBX. `ue_verify.py` legt sie beim
Import aus dem Manifest an und prüft ihre Lage. Für Godot sind es Marker an einem `BoneAttachment3D`.

**Rückfall ohne Pose-API.** Liest Unreal-Python keine Posen (`AnimPoseExtensions` fehlt oder wirft), prüft der Lauf nur
die Knochenzahl, die dennoch lesbaren Dreiecks- und Slot-Zahlen der Ruhepose und die Clip-Länge. Das Ergebnis ist `meta warn (poses unavailable: only bone count checked)`, kein
Fehler. Fehlt `get_num_triangles` am Skeletal Mesh, steht dazu ein eigener `warn:`-Befund. `vibeblend ue-import` und
`godot-import` beenden einen `warn`-Lauf mit Code 0 und drucken die Befunde, nur `fail` gibt 1.

**Godot.** Das Post-Import-Skript hängt jeden Marker an einen `BoneAttachment3D` und setzt den Loop je Clip aus dem
Auftrag (Godot importiert Loop sonst aus). Unreal-Läufe mit Skelett prüfen nur die Metadaten, es gibt keine Ansichten.

## Offene Punkte

- `ue_verify.py` läuft ohne Unreal gegen ein Stand-in-Modul (`tests/test_engine_scripts.py`): Alle Engine-Aufrufe liefern Platzhalter, der Auftrag stammt aus einem echten Kisten-Export. Das prüft den eigenen Code bis zum Bericht (Lichter, Kanalpässe, LOD0 in den Aufnahmen, Nanite, Fehler-Varianten, Import-Modus), nicht die Unreal-API.
- Die Godot-Skripte prüft `tests/test_godot_scripts.py` ohne Godot, mit gdtoolkit (GDScript-4-Parser und -Linter in
  Python): Syntax und gdlint, dazu der Vertrag mit `hosts.py` und `godot.py`. Aus den Syntaxbäumen liest der Test,
  welche Auftragsschlüssel, Umgebungsvariablen und Node-Extras die Skripte lesen und welche Berichte sie wohin
  schreiben. Dagegen stehen echte Aufträge aus `make_job` (Manifeste echter Godot-Exporte: Kiste mit Sockets, Props
  mit zwei LODs) und `run_godot` mit einem Stand-in-Godot, das die Berichte mit den Schlüsseln der Skripte schreibt.
  Geprüft werden beide Richtungen, außerdem Socket-Präfix, Kollisions-Suffixe, Kanalpässe, dass `vb_render.gd` nur
  LOD0 zeigt und dass alte Berichte vor dem Lauf verschwinden. Ob Godot die Skripte so ausführt und was die
  Engine-API liefert, zeigt der Test nicht.
  gdtoolkit: `pip install gdtoolkit` oder `VIBEBLEND_GDTOOLKIT` auf ein Python damit (auch dessen venv-Ordner oder
  `gdparse`); ohne gdtoolkit wird der Test übersprungen.
- Glanzverhalten (`gloss` in `material`) ist mit synthetischen GGX-Bildern, der Fake-Engine (`no_specular`) und in
  Unreal 5.9 und Godot 4.7.2 gelaufen. Erster Lauf in Unreal: Roughness 0,65 log2 0,396 (Blender) gegen 0,395–0,398,
  Metall bei Roughness 0,35 4,0 gegen 4,0. Die Toleranz (Faktor 2) und die Kappung (16-fach) blieben.
- `channels` ist mit Fake-Engine-Läufen und synthetischen Bildern getestet (vertauschte ORM-Kanäle, BaseColor
  linear, Grünkanal gekippt, Normal-Map fehlt, falsche Achsen, verschobene Silhouette, Kompressionsrauschen, Asset
  ohne BaseColor- und ORM-Map). Hat nur ein Teil der Materialien eine Map, rendert Blender die übrigen Slots in
  diesem Pass weiß, die Engine ihren Standardwert: Das fällt durch und ist noch nicht gelöst. In Unreal 5.9 und
  Godot 4.7.2 ist die Prüfung gelaufen (`docs/auf-dem-pc.md`); die Schwellen blieben.
- LODs und Umschaltgrößen beschreibt [lod-kollision.md](lod-kollision.md).
- Nanite mit Explicit Tangents ist in Unreal 5.9 gelaufen. Die Eigenschaft heißt in Python `explicit_tangents`
  (`FMeshNaniteSettings`); fehlt sie in einer Engine-Version, meldet `meta` das als Befund. Das Prüfprojekt rendert
  mit Shader-Modell 5, also ohne Nanite: Die Bilder zeigen das Fallback-Mesh. Unreal 5.9 baut den reduzierten
  Fallback eines Meshes mit Explicit Tangents ohne Tangenten, dann fehlt die Normal-Map. Für die Prüfbilder (nur im
  Prüfprojekt, nichts wird gespeichert) wird der Fallback deshalb aus dem vollen Mesh mit den Tangenten der Datei
  gebaut; `notes` im Bericht sagt das. Beim echten Import (`ue-import`) bleibt der reduzierte Fallback: Plattformen
  ohne Nanite zeigen dort keine Normal-Map.
- Bei der Testkiste trägt nur die Vorderansicht Normal-Map-Detail. Die übrigen Ansichten prüfen nur die Verhältnisse.
- Detail innerhalb von 3 px um geometrische Kanten und Schattengrenzen wird nicht geprüft.
- Der Pose-Test bewegt bei der Testkiste nur einen Socket auf der Drehachse (`Hinge`). Dass Sockets abseits der Achse der Drehung folgen, prüft die Testkiste nicht.
- Unsichtbarer Desktop und Ruhezustandserkennung gibt es nur unter Windows. Auf anderen Systemen rendert Godot nicht (`material skipped (no hidden desktop)`); Unreal rendert dort im Commandlet ohne Fenster.
- Mehrere Textursets je Asset: Unreal bekommt eine Materialinstanz je Slot mit den Texturen ihres Sets (Slot
  `M_<Asset>_<Set>`), Godot übernimmt sie über die GLB-Materialien. Der Unreal-Lauf dazu steht noch aus.
- Das Testprojekt behält Master-Material und Standardtexturen. Ändert eine spätere VibeBlend-Version das Master-Material, muss `Content/VibeBlend` im Testprojekt gelöscht werden.
- UDIM (virtuelle Textur, `M_VB_Master_VT`) ist nur mit dem Stand-in-Modul und der Fake-Engine getestet. Ob Unreal
  die Kacheln beim automatisierten Import (Interchange) als eine Textur zusammenfasst, zeigt erst der erste Lauf auf
  dem PC.
